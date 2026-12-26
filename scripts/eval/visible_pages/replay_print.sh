#!/usr/bin/env bash
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
trial="$(cd "${1:?path to the isolated excerpt checkout}" && pwd)"
output="${2:?absolute path for new output directory}"
dir="$root/scripts/eval/visible_pages"
# Always run the unchanged scorer and its original tests on the default observation.
bash "$dir/replay.sh" "$trial" "$output"
cd "$dir"
export OMP_THREAD_LIMIT=1
export PYTHONPATH="$root/backend:$trial/scripts/eval"
python -m pytest -q test_canonical_print.py --tb=short --show-capture=no >"$output/print-tests.log" 2>&1
python compare_print.py "$output/pages.jsonl" "$output/print.jsonl" | tee "$output/print.log"
