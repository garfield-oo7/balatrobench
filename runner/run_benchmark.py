"""Run the BalatroBench main-leaderboard protocol for one model on real Balatro.

Protocol (BalatroBench main leaderboard): default strategy, RED deck, WHITE
stake, 5 seeds x 3 runs = 15 games, medium reasoning.

Each game is a separate `balatrollm` process with a fresh Balatro instance,
so no game state can leak between runs (coder/balatrobot#232). Games run on
N workers; each worker has its own Proton prefix and Balatro profile (with
the whole collection unlocked by the local `balatrobench_profiles` mod), so
parallel games never share save files.

After every game the worker's own Wine prefix is shut down with
`wineserver -k`: balatrobot's Linux cleanup ignores a custom
STEAM_COMPAT_DATA_PATH and targets the default prefix instead, which would
leave the bot's game running (and could close a game the user is playing).

Finished games are recorded in a ledger, so an interrupted benchmark resumes
where it stopped. Games that end for infrastructure reasons (connection
abort, crash, no stats) are retried; games the model ends (won, lost, LLM
failures) are results and are kept.

Paths come from environment variables: BALATRO_BENCH_ROOT, BALATROLLM_BIN,
BALATROLLM_ENV_FILE and WINESERVER (see README.md).

Usage:
    python run_benchmark.py claude-haiku-5-5 [--workers 2] [--repeats 3] [--dry-run]
"""

import argparse
import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

RUNNER_DIR = Path(__file__).resolve().parent
BENCH_ROOT = (
    Path(os.environ.get("BALATRO_BENCH_ROOT", Path.home() / "balatro-bench"))
    .expanduser()
    .resolve()
)
PREFIXES_DIR = BENCH_ROOT / "prefixes"
OUTPUT_DIR = BENCH_ROOT / "output"
BALATROLLM_BIN = os.environ.get("BALATROLLM_BIN") or shutil.which("balatrollm")
ENV_FILE = Path(os.environ.get("BALATROLLM_ENV_FILE", RUNNER_DIR / ".env")).expanduser()
WINESERVER = Path(
    os.environ.get(
        "WINESERVER",
        Path.home()
        / ".local/share/Steam/steamapps/common/Proton - Experimental/files/bin/wineserver",
    )
).expanduser()

# Public seeds of the BalatroBench main-leaderboard protocol
SEEDS = ["AAAAAAA", "BBBBBBB", "CCCCCCC", "DDDDDDD", "EEEEEEE"]
REPEATS = 3
MAX_ATTEMPTS = 3  # per game, for infrastructure failures only
INFRA_FINISH_REASONS = {"connection_abort", "unexpected_error"}
GAME_TIMEOUT_S = 4 * 60 * 60

# (profile, port, prefix) per worker
WORKERS = [(2, 12346, "p2"), (3, 12347, "p3")]


@dataclass(frozen=True)
class Game:
    model: str  # config name, e.g. "claude-haiku-5-5"
    seed: str
    repeat: int  # 1..REPEATS

    @property
    def key(self) -> str:
        return f"{self.model}/{self.seed}#{self.repeat}"


def load_env_file(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE lines from a .env file (values are never printed)."""
    env: dict[str, str] = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def ledger_path(model: str) -> Path:
    return OUTPUT_DIR / model / "ledger.jsonl"


def read_ledger(model: str) -> list[dict]:
    path = ledger_path(model)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def shutdown_prefix(prefix: str, port: int) -> None:
    """Stop every Wine process in this worker's prefix and wait for the port."""
    subprocess.run(
        [str(WINESERVER), "-k"],
        env={"WINEPREFIX": str(PREFIXES_DIR / prefix / "pfx")},
        capture_output=True,
        check=False,
        timeout=30,
    )
    for _ in range(60):
        if not port_open(port):
            return
        time.sleep(1)
    raise RuntimeError(f"port {port} still in use after shutting down {prefix}")


def find_run_dir(game_dir: Path) -> Path | None:
    runs = sorted(game_dir.glob("runs/v*/*/*/*/*_RED_WHITE_*"))
    return runs[-1] if runs else None


class Runner:
    def __init__(
        self,
        model: str,
        workers: int,
        repeats: int = REPEATS,
        max_attempts: int = MAX_ATTEMPTS,
    ) -> None:
        self.model = model
        self.repeats = repeats
        self.max_attempts = max_attempts
        self.config = RUNNER_DIR / "configs" / f"{model}.yaml"
        if not self.config.exists():
            sys.exit(f"No config: {self.config}")
        self.workers = WORKERS[:workers]
        self.secrets = load_env_file(ENV_FILE)
        self.lock = threading.Lock()
        self.queue: queue.Queue[Game] = queue.Queue()

    def pending_games(self) -> list[Game]:
        done = {
            entry["game"]
            for entry in read_ledger(self.model)
            if entry["status"] == "result"
        }
        attempts: dict[str, int] = {}
        for entry in read_ledger(self.model):
            attempts[entry["game"]] = attempts.get(entry["game"], 0) + 1
        # Repeat-major order, so parallel workers play different seeds
        games = [
            Game(self.model, seed, repeat)
            for repeat in range(1, self.repeats + 1)
            for seed in SEEDS
        ]
        return [
            g
            for g in games
            if g.key not in done and attempts.get(g.key, 0) < self.max_attempts
        ]

    def record(self, entry: dict) -> None:
        with self.lock:
            path = ledger_path(self.model)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a") as f:
                f.write(json.dumps(entry) + "\n")

    def game_env(self, profile: int, port: int, prefix: str) -> dict[str, str]:
        env = dict(os.environ)
        env.update(
            {
                "ANTHROPIC_API_KEY": self.secrets.get("ANTHROPIC_API_KEY", ""),
                "STEAM_COMPAT_DATA_PATH": str(PREFIXES_DIR / prefix),
                "BALATROBENCH_PROFILE": str(profile),
                "BALATROBENCH_UNLOCK_ALL": "1",
                "BALATROBOT_FAST": "1",
                "BALATROBOT_PORT": str(port),
            }
        )
        if "OPENAI_API_KEY" in self.secrets:
            env["BALATROLLM_API_KEY"] = self.secrets["OPENAI_API_KEY"]
        if "api: anthropic" in self.config.read_text():
            env.pop("BALATROLLM_API_KEY", None)  # anthropic SDK reads its own key
        return env

    def play(self, game: Game, profile: int, port: int, prefix: str) -> None:
        attempt = 1 + sum(e["game"] == game.key for e in read_ledger(self.model))
        game_dir = (
            OUTPUT_DIR
            / self.model
            / "games"
            / f"{game.seed}-{game.repeat}-try{attempt}"
        )
        game_dir.mkdir(parents=True, exist_ok=True)
        env = self.game_env(profile, port, prefix)
        env["BALATROBOT_LOGS_PATH"] = str(game_dir / "balatrobot-logs")
        started = datetime.now(UTC).isoformat()
        print(f"[{prefix}] START {game.key} (attempt {attempt})", flush=True)

        exit_code: int | None = None
        try:
            with (game_dir / "balatrollm.log").open("w") as log:
                proc = subprocess.run(
                    [
                        str(BALATROLLM_BIN),
                        str(self.config),
                        "--seed",
                        game.seed,
                        "--port",
                        str(port),
                    ],
                    check=False,
                    cwd=game_dir,
                    env=env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=GAME_TIMEOUT_S,
                )
                exit_code = proc.returncode
        except subprocess.TimeoutExpired:
            exit_code = None
        finally:
            shutdown_prefix(prefix, port)

        run_dir = find_run_dir(game_dir)
        stats = {}
        if run_dir and (run_dir / "stats.json").exists():
            stats = json.loads((run_dir / "stats.json").read_text())
        finish_reason = stats.get("finish_reason")
        is_result = bool(stats) and finish_reason not in INFRA_FINISH_REASONS
        entry = {
            "game": game.key,
            "attempt": attempt,
            "status": "result" if is_result else "infra_failure",
            "worker": prefix,
            "profile": profile,
            "port": port,
            "started": started,
            "ended": datetime.now(UTC).isoformat(),
            "exit_code": exit_code,
            "run_dir": str(run_dir) if run_dir else None,
            "finish_reason": finish_reason,
            "run_won": stats.get("run_won"),
            "final_ante": stats.get("final_ante"),
            "final_round": stats.get("final_round"),
            "calls_total": stats.get("calls_total"),
            "calls_error": stats.get("calls_error"),
            "calls_failed": stats.get("calls_failed"),
            "cost_total": stats.get("cost_total"),
        }
        self.record(entry)
        print(
            f"[{prefix}] END   {game.key}: {entry['status']} "
            f"finish={finish_reason} ante={entry['final_ante']} "
            f"round={entry['final_round']} cost=${entry['cost_total'] or 0:.3f}",
            flush=True,
        )
        if not is_result and attempt < self.max_attempts:
            self.queue.put(game)

    def worker(self, profile: int, port: int, prefix: str) -> None:
        while True:
            try:
                game = self.queue.get_nowait()
            except queue.Empty:
                return
            try:
                self.play(game, profile, port, prefix)
            except Exception as e:  # noqa: BLE001 - keep the other games going
                print(f"[{prefix}] ERROR {game.key}: {e}", flush=True)
                self.record(
                    {"game": game.key, "status": "infra_failure", "error": str(e)}
                )

    def run(self, dry_run: bool) -> None:
        games = self.pending_games()
        print(
            f"{self.model}: {len(games)} games to play on {len(self.workers)} workers"
        )
        for g in games:
            print("  ", g.key)
        if dry_run or not games:
            return
        if not BALATROLLM_BIN:
            sys.exit("balatrollm not found: put it on PATH or set BALATROLLM_BIN")
        for _, port, prefix in self.workers:
            if port_open(port):
                shutdown_prefix(prefix, port)
        for g in games:
            self.queue.put(g)
        threads = [
            threading.Thread(target=self.worker, args=w, daemon=True)
            for w in self.workers
        ]
        for t in threads:
            t.start()
            time.sleep(20)  # stagger launches
        for t in threads:
            t.join()
        self.consolidate()
        self.summary()

    def consolidate(self) -> None:
        """Link every result run into one runs/ tree for balatrobench."""
        for entry in read_ledger(self.model):
            if entry["status"] != "result" or not entry.get("run_dir"):
                continue
            src = Path(entry["run_dir"])
            rel = src.relative_to(
                src.parents[4]
            )  # runs/<ver>/<strategy>/<vendor>/<model>/<run>
            dst = OUTPUT_DIR / "consolidated" / "runs" / rel
            if not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(src, dst)

    def summary(self) -> None:
        results = [e for e in read_ledger(self.model) if e["status"] == "result"]
        if not results:
            return
        rounds = [e["final_round"] or 0 for e in results]
        wins = sum(bool(e["run_won"]) for e in results)
        cost = sum(e["cost_total"] or 0 for e in results)
        print(
            f"{self.model}: {len(results)}/{len(SEEDS) * self.repeats} games, "
            f"avg round {sum(rounds) / len(rounds):.2f}, wins {wins}, "
            f"est. cost ${cost:.2f}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("model", help="config name in configs/, e.g. claude-haiku-5-5")
    parser.add_argument("--workers", type=int, default=2, choices=[1, 2])
    parser.add_argument("--repeats", type=int, default=REPEATS, help="runs per seed")
    parser.add_argument(
        "--max-attempts", type=int, default=MAX_ATTEMPTS, help="attempts per game"
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    Runner(args.model, args.workers, args.repeats, args.max_attempts).run(args.dry_run)


if __name__ == "__main__":
    main()
