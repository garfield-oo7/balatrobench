# Benchmark runner

Scripts that played the v1.1.1 benchmark games in this fork: one `balatrollm` process and one fresh Balatro instance per game, with a ledger so an interrupted benchmark resumes. Linux with Steam's Proton only.

## What you need

- Balatro with the [BalatroBot](https://github.com/coder/balatrobot) mod installed in two Proton prefixes, `$BALATRO_BENCH_ROOT/prefixes/p2` and `p3`. Copy `mods/balatrobench_profiles` into each prefix's Mods folder; it selects the profile and unlocks the collection.
- BalatroLLM from the [`feat/responses-api`](https://github.com/garfield-oo7/balatrollm/tree/feat/responses-api) branch. The configs use its `api:` option, which upstream doesn't have yet.
- A `.env` file with `OPENAI_API_KEY` and/or `ANTHROPIC_API_KEY`. Don't commit it.

| Variable              | Default                                         |
| --------------------- | ----------------------------------------------- |
| `BALATRO_BENCH_ROOT`  | `~/balatro-bench` (prefixes, output, replays)   |
| `BALATROLLM_BIN`      | `balatrollm` on `PATH` (use an absolute path)   |
| `BALATROLLM_ENV_FILE` | `.env` next to the scripts                      |
| `WINESERVER`          | `wineserver` in Steam's "Proton - Experimental" |

## Scripts

- `run_benchmark.py MODEL [--workers N] [--repeats N] [--dry-run]`: plays 5 seeds x 3 games for `configs/MODEL.yaml`. Start with `--dry-run`, which lists the games and starts nothing. Real runs cost API money.
- `budget_guard.sh MODEL USD`: stops new games when spending reaches the limit, lets running games finish, then reconciles the ledger. Needs MODEL as the runner's first argument.
- `reconcile.py MODEL`: records games that finished after the runner stopped.
- `watch_events.sh [MODEL ...]`: prints finished games, errors and spending.
- `replay_game.py RUN_DIR SEED`: replays a recorded game's moves without calling a model, to check whether a freeze comes from the moves.

The seeds `AAAAAAA` to `EEEEEEE` are BalatroBench's public protocol seeds.
