"""Record games that finished after the runner was stopped (no ledger entry yet).

Usage:
    python reconcile.py claude-haiku-5-5
"""

import argparse
import json
from datetime import UTC, datetime

import run_benchmark as rb

STATS_FIELDS = (
    "run_won",
    "final_ante",
    "final_round",
    "calls_total",
    "calls_error",
    "calls_failed",
    "cost_total",
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("model", help="config name in configs/, e.g. claude-haiku-5-5")
    model = parser.parse_args().model

    runner = rb.Runner(model, 2)
    done = {(e["game"], e.get("attempt")) for e in rb.read_ledger(model)}
    for game_dir in sorted((rb.OUTPUT_DIR / model / "games").glob("*-try*")):
        if "aborted" in game_dir.name:
            continue
        seed, repeat, attempt = game_dir.name.split("-")
        key = f"{model}/{seed}#{repeat}"
        attempt = int(attempt.removeprefix("try"))
        if (key, attempt) in done:
            continue
        run_dir = rb.find_run_dir(game_dir)
        stats = {}
        if run_dir and (run_dir / "stats.json").exists():
            stats = json.loads((run_dir / "stats.json").read_text())
        reason = stats.get("finish_reason")
        is_result = bool(stats) and reason not in rb.INFRA_FINISH_REASONS
        entry = {
            "game": key,
            "attempt": attempt,
            "status": "result" if is_result else "infra_failure",
            "ended": datetime.now(UTC).isoformat(),
            "run_dir": str(run_dir) if run_dir else None,
            "finish_reason": reason,
            "reconciled": True,
            **{k: stats.get(k) for k in STATS_FIELDS},
        }
        runner.record(entry)
        print(
            f"recorded {key} try{attempt}: {entry['status']} {reason} "
            f"round={entry['final_round']} cost=${entry['cost_total'] or 0:.2f}"
        )


if __name__ == "__main__":
    main()
