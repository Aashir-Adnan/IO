#!/usr/bin/env bash
# Run the large set shard by shard, strictly one heavy job at a time (io-heavy), model unloaded between shards.
# usage: tests/golden/run_shards.sh [N=12] [FIRST=1] [LAST=N] [extra run.py args...]
set -u
N=${1:-12}; FIRST=${2:-1}; LAST=${3:-$N}; shift 3 2>/dev/null
OUT=tests/golden/results/large
DB=postgresql+psycopg://io:io@localhost:5432/io_golden_large
MODEL=${IO_GOLDEN_MODEL:-qwen3:4b-instruct-2507-q4_K_M}
for i in $(seq "$FIRST" "$LAST"); do
  free_gb=$(awk '/MemAvailable/{printf "%.1f",$2/1048576}' /proc/meminfo)
  echo "== shard $i/$N  $(date +%T)  MemAvailable ${free_gb}G  load $(cut -d' ' -f1 /proc/loadavg)"
  if awk "BEGIN{exit !($free_gb < 2.5)}"; then echo "ABORT: low memory before shard $i"; exit 3; fi
  io-heavy uv run python tests/golden/run.py --set large --shard "$i/$N" --resume --create-db --db-url "$DB" --out-dir "$OUT" "$@"
  rc=$?
  ollama stop "$MODEL" >/dev/null 2>&1
  if [ $rc -ne 0 ]; then echo "ABORT: shard $i exited $rc"; exit $rc; fi
done
