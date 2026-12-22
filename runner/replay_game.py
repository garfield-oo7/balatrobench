"""Replay a recorded game's tool calls in a fresh Balatro instance, without an LLM.

Runs balatrollm's real Bot (same game loop, auto cash-out and blind select,
same pacing), but answers each LLM request with the next tool call from a
recorded run's responses.jsonl. Used to check whether a game freeze is
reproducible from the moves alone.

Run it with the Python environment that has balatrollm installed. Output goes to
$BALATRO_BENCH_ROOT/replays (default ~/balatro-bench/replays).

Usage:
    replay_game.py <recorded run dir> <seed> [--profile 2 --port 12346 --prefix p2]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from openai.types.chat import ChatCompletion

BENCH_ROOT = (
    Path(os.environ.get("BALATRO_BENCH_ROOT", Path.home() / "balatro-bench"))
    .expanduser()
    .resolve()
)


def load_responses(run_dir: Path) -> list[ChatCompletion]:
    from openai.types.chat import ChatCompletion

    responses = []
    for line in (run_dir / "responses.jsonl").read_text().splitlines():
        body = json.loads(line)["response"]["body"]
        responses.append(ChatCompletion.model_validate(body))
    return responses


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("seed")
    parser.add_argument("--profile", type=int, default=2)
    parser.add_argument("--port", type=int, default=12346)
    parser.add_argument("--prefix", default="p2")
    args = parser.parse_args()

    # Imported here so --help works without balatrollm installed
    from balatrobot import BalatroInstance
    from balatrobot.config import Config as BalatrobotConfig
    from balatrollm.bot import Bot, BotError
    from balatrollm.config import Config, Task

    out_dir = BENCH_ROOT / "replays" / f"{args.seed}-{int(time.time())}"
    out_dir.mkdir(parents=True)
    os.environ.update(
        {
            "STEAM_COMPAT_DATA_PATH": str(BENCH_ROOT / "prefixes" / args.prefix),
            "BALATROBENCH_PROFILE": str(args.profile),
            "BALATROBENCH_UNLOCK_ALL": "1",
            "BALATROBOT_FAST": "1",
            "BALATROBOT_PORT": str(args.port),
            "BALATROBOT_LOGS_PATH": str(out_dir / "balatrobot-logs"),
            # No LLM is called; make sure an accidental call can't spend money
            "ANTHROPIC_API_KEY": "replay-no-llm-calls",
            "BALATROLLM_API_KEY": "replay-no-llm-calls",
        }
    )
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
    )

    recorded = load_responses(args.run_dir)
    task_json = json.loads((args.run_dir / "task.json").read_text())
    print(f"Replaying {len(recorded)} recorded tool calls from {args.run_dir}")

    task = Task(
        model=task_json["model"]
        if isinstance(task_json["model"], str)
        else "replay/replay",
        seed=args.seed,
        deck="RED",
        stake="WHITE",
        strategy="default",
    )
    config = Config(model=[task.model], port=args.port, api="anthropic")
    calls = iter(enumerate(recorded, 1))

    async def replay_response(gamestate: dict) -> ChatCompletion:
        try:
            n, response = next(calls)
        except StopIteration:
            raise BotError("Replay exhausted: all recorded tool calls were sent")
        tool = response.choices[0].message.tool_calls[0].function  # type: ignore[index]
        print(
            f"[{n}/{len(recorded)}] {gamestate.get('state')} ante={gamestate.get('ante_num')} "
            f"round={gamestate.get('round_num')} -> {tool.name}({tool.arguments[:60]})",
            flush=True,
        )
        return response

    instance = BalatroInstance(BalatrobotConfig.from_env(), port=args.port)
    await instance.start()
    try:
        bot = Bot(task=task, config=config, port=args.port)
        bot._get_llm_response = replay_response  # type: ignore[method-assign]
        async with bot:
            try:
                stats = await bot.play(out_dir / "runs")
                print(
                    "Finished:",
                    stats.finish_reason if hasattr(stats, "finish_reason") else stats,
                )
            except BotError as e:
                print(f"Bot stopped: {e} (finish_reason={bot._finish_reason})")
    finally:
        await instance.stop()


if __name__ == "__main__":
    asyncio.run(main())
