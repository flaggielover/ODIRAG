#!/usr/bin/env bash
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
trial="$(cd "${1:?path to the isolated excerpt checkout}" && pwd)"
output="${2:?absolute path for new output directory}"
[[ "$output" == /* ]]
test ! -e "$output"
test "$(git -C "$trial" rev-parse HEAD)" = 0d3b927eab57029e3bd2a440d9b70f9137a46651
git -C "$trial" diff --exit-code HEAD -- scripts/eval/ocr_excerpt_trial.py
git -C "$root" diff --exit-code 62ff53be0947e6affa00e3efaecbe5cb7dd76133 -- backend
export OMP_THREAD_LIMIT=1
export PYTHONPATH="$root/backend:$trial/scripts/eval"
mkdir "$output"
cd "$root/scripts/eval/visible_pages"
python -m pytest -q test_physical.py --tb=short --show-capture=no >"$output/tests.log" 2>&1
python matrix.py >"$output/pages.jsonl" 2>"$output/pages.log"
python - "$output/pages.jsonl" <<'PY' | tee "$output/stats.log"
import sys
from score import score

score(sys.argv[1], True)
PY
