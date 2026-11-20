#!/usr/bin/env bash
# demo.sh - the steps shown in the demo video, one screen each.
# Usage: bash tools/demo.sh [SEQUENCE]   (default MH_04_difficult; needs data/ from fetch_euroc.py)
set -euo pipefail
cd "$(dirname "$0")/.."
SEQ="${1:-MH_04_difficult}"
DEMO=data/demo && rm -rf "$DEMO" && mkdir -p "$DEMO/imu0"
cls() { clear 2>/dev/null || printf "\n"; }
pause() { printf "\n\033[2m-- press enter --\033[0m"; read -r _ || true; cls; }
cls

echo "1) Degrade a clean EuRoC flight with the organisers' script"
python3 tools/degrade_imu.py data/euroc/$SEQ/imu0.csv $DEMO/imu0/data.csv --meta $DEMO/meta.json
python3 -c "import json;m=json.load(open('$DEMO/meta.json'));print({k:m[k] for k in ('rows_in','rows_out','dropped_total','stuck_samples','spikes','duplicated_rows','failure_frames')})"
tail -3 $DEMO/imu0/data.csv
pause

echo "2) One command: degraded IMU -> 6-DoF trajectory (pure Python, no dependencies)"
time python3 src/main.py $DEMO/imu0/data.csv $DEMO/estimated_trajectory.txt --meta $DEMO/metadata.json -v
head -4 $DEMO/estimated_trajectory.txt
echo "input rows:  $(($(wc -l < $DEMO/imu0/data.csv) - 1))   output poses: $(($(wc -l < $DEMO/estimated_trajectory.txt) - 1))"
pause

echo "3) Score against EuRoC ground truth (SE(3)-aligned ATE, RPE, blind 5 s, dropouts)"
python3 tools/evaluate.py $DEMO/estimated_trajectory.txt data/euroc/$SEQ/gt.csv $DEMO/imu0/data.csv | tr ' ' '\n' | grep -E "rows_ok|^ate=|rpe1|^blind=|^drop=|trivial"
pause

echo "4) Robustness: 12 input-format variants"
python3 tools/test_inputs.py 2>/dev/null
