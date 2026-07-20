#!/usr/bin/env bash
# usage: ab.sh <tree> <open_h> <chrono true|false> <TAG>
set -e
TREE="$1"; OPEN="$2"; CHRONO="$3"; TAG="$4"
cd "/c/Users/91810/Downloads/v6_wave_p2_updated/ab_wipnet/$TREE"
python - "$OPEN" "$CHRONO" <<'PY'
import sys, re, io
open_h, chrono = sys.argv[1], sys.argv[2]
p = "config.yaml"
c = io.open(p, encoding="utf-8").read()
c = re.sub(r"(?m)^schedule_open_h:\s*\S+", f"schedule_open_h:         {open_h}", c)
if re.search(r"(?m)^wip_netting_chronological:", c):
    c = re.sub(r"(?m)^wip_netting_chronological:\s*\S+",
               f"wip_netting_chronological: {chrono}", c)
else:
    c = c.replace("schedule_open_h:", f"wip_netting_chronological: {chrono}\nschedule_open_h:", 1)
io.open(p, "w", encoding="utf-8").write(c)
print(f"  cfg: schedule_open_h={open_h}  wip_netting_chronological={chrono}")
PY
export PYTHONIOENCODING=utf-8 PYTHONUTF8=1
python run_pipeline.py > "run_${TAG}.log" 2>&1 || { echo "PIPELINE FAILED $TAG"; tail -25 "run_${TAG}.log"; exit 1; }
python kpi.py "$TAG" > "kpi_${TAG}.txt" 2>&1
python ../gtbank.py . "$TAG" > "gt_${TAG}.txt" 2>&1
echo "=== $TAG ==="; cat "kpi_${TAG}.txt"; cat "gt_${TAG}.txt"
