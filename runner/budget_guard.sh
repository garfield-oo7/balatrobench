#!/bin/bash
# Stop starting new games once a model's spend reaches a budget; games in
# progress finish, then their prefixes are shut down and the ledger reconciled.
# Usage: budget_guard.sh <model> <budget_usd>
# Start the runner with the model as its first argument; that is how it is found.
if [ $# -ne 2 ] || [ "$1" = "--help" ] || [ "$1" = "-h" ]; then
  echo "Usage: budget_guard.sh <model> <budget_usd>"; [ "$1" = "--help" ] || [ "$1" = "-h" ]; exit
fi
MODEL=$1; BUDGET=$2
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="${BALATRO_BENCH_ROOT:-$HOME/balatro-bench}"
G="$ROOT/output/$MODEL/games"
W="${WINESERVER:-$HOME/.local/share/Steam/steamapps/common/Proton - Experimental/files/bin/wineserver}"
spend() { cat "$G"/*/runs/v*/*/*/*/*/responses.jsonl 2>/dev/null | python3 -I -c "
import json,sys
t=0
for l in sys.stdin:
    try: t+=(json.loads(l)['response']['body'].get('usage') or {}).get('cost') or 0
    except Exception: pass
print(f'{t:.2f}')"; }
running() { pgrep -f "run_benchmark[.]py $MODEL" >/dev/null; }
until running; do sleep 30; done
echo "$(date -Is) guard armed for $MODEL at \$$BUDGET"
while running; do
  s=$(spend)
  if python3 -I -c "import sys; sys.exit(0 if $s>=$BUDGET else 1)"; then
    pkill -9 -f "run_benchmark[.]py $MODEL"
    echo "$(date -Is) budget reached (\$$s); no new games, letting in-flight games finish"
    while pgrep -f "bin/[b]alatrollm .*[.]yaml --seed" >/dev/null; do sleep 15; done
    for p in p2 p3; do WINEPREFIX="$ROOT/prefixes/$p/pfx" "$W" -k; done
    python3 "$HERE/reconcile.py" "$MODEL"
    echo "$(date -Is) BUDGET STOP done; total \$$(spend)"
    exit 0
  fi
  sleep 30
done
echo "$(date -Is) runner finished normally; total \$$(spend)"
