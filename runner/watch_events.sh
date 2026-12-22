#!/bin/bash
# Print one line per finished game, runner error and budget-guard action
# across the queued benchmarks; exit when nothing is running.
# Reads $BALATRO_BENCH_ROOT/output/<model>.runner.log and <model>.guard.log, so
# redirect the output of run_benchmark.py and budget_guard.sh there.
# Usage: watch_events.sh [model ...]
if [ "$1" = "--help" ] || [ "$1" = "-h" ]; then echo "Usage: watch_events.sh [model ...]"; exit 0; fi
ROOT="${BALATRO_BENCH_ROOT:-$HOME/balatro-bench}"
O="$ROOT/output"
M="${*:-gpt-6.1-sol gpt-6-luna claude-sonnet-5-5 claude-opus-5-5}"
spend() { cat "$O"/$1/games/*/runs/v*/*/*/*/*/responses.jsonl 2>/dev/null | python3 -I -c "
import json,sys
t=0
for l in sys.stdin:
    try: t+=(json.loads(l)['response']['body'].get('usage') or {}).get('cost') or 0
    except Exception: pass
print(f'{t:.2f}')"; }
declare -A prev errs
for m in $M; do prev[$m]=$(cat "$O"/$m/ledger.jsonl 2>/dev/null | wc -l); errs[$m]=$(grep -cE "ERROR|Traceback" "$O"/$m.runner.log 2>/dev/null || echo 0); done
declare -A gl
for m in $M; do gl[$m]=$(wc -l < "$O"/$m.guard.log 2>/dev/null || echo 0); done
while true; do
  for m in $M; do
    n=$(cat "$O"/$m/ledger.jsonl 2>/dev/null | wc -l)
    if [ "$n" != "${prev[$m]}" ]; then tail -n $((n-${prev[$m]})) "$O"/$m/ledger.jsonl | python3 -I -c "
import json,sys
for l in sys.stdin:
    e=json.loads(l); print(f\"END {e['game']} {e['status']} {e.get('finish_reason')} round={e.get('final_round')} cost=\${e.get('cost_total') or 0:.2f}\")"; echo "$m spend \$$(spend $m), ledger $n"; prev[$m]=$n; fi
    e=$(grep -cE "ERROR|Traceback" "$O"/$m.runner.log 2>/dev/null || echo 0); [ "$e" != "${errs[$m]}" ] && { echo "$m:"; grep -E "ERROR|Traceback" "$O"/$m.runner.log | tail -n $((e-${errs[$m]})); errs[$m]=$e; }
  done
  for m in $M; do g=$(wc -l < "$O"/$m.guard.log 2>/dev/null || echo 0); [ "$g" != "${gl[$m]}" ] && { tail -n $((g-${gl[$m]})) "$O"/$m.guard.log; gl[$m]=$g; }; done
  pgrep -f "run_benchmark|budget_guard" >/dev/null || { echo "ALL BENCHMARKS FINISHED"; exit 0; }
  sleep 30
done
