"""
run_fixed_curing.py — the executable plan. Presses fire when the drum says.

Phases 0 -> 1b -> 1.5 -> 1c -> 2 -> 3 -> 4 -> 5 -> 7 (validate).
Phase 6 (v6 curing revision) is SKIPPED: it slides every press to `kit_ready` and thereby
cures green tyres up to 48 days past their 24h limit (6,523 of 6,975 presses breach it),
stretching the plan from 30 days to 57 for tyres the plant could not legally cure.

Here the press times stay exactly where the curing plan put them. A press that has no
green tyres in its cure-by window simply runs short — and the floor-schedule exporter drops
it rather than printing a job that cannot run.

Usage:  python run_fixed_curing.py [run_dir]
"""
from __future__ import annotations
import os
import sys
import time
import pipeline as P


def main() -> int:
    run_dir = sys.argv[1] if len(sys.argv) > 1 else "run_fixed_curing"
    cfg = P.load_config()
    cfg["outputs_dir"] = f"{run_dir}/outputs"
    cfg["outputs2_dir"] = f"{run_dir}/outputs2"

    ctx = P.load_context(cfg)
    ctx["slice_skus"] = P.select_slice_skus(ctx, cfg)

    phases = [(k, t, m) for k, t, m in P.PHASES if k != "phase6"]

    lines = []

    def emit(t=""):
        print(t)
        lines.append(t)

    emit("=" * 80)
    emit(f"CTP PCR — FIXED CURING (no phase-6 revision)  ->  {run_dir}/")
    emit(f"  drum                 : {os.path.basename(ctx['drum_path'])}")
    emit(f"  green_tyre_cure_by_h : {cfg['green_tyre_cure_by_h']} h   min age {cfg['green_tyre_min_age_h']} h")
    emit(f"  schedule_open_lead_h : {cfg['schedule_open_lead_h']} h   (no pre-build)")
    emit(f"  phases               : {', '.join(k for k, _, _ in phases)}")
    emit("=" * 80)

    t0 = time.time()
    for key, title, module in phases:
        emit("")
        emit(f"### {title}   [{key}]")
        ok, out, tb = P.run_phase(ctx, cfg, module)
        for ln in (out or "").rstrip("\n").splitlines():
            emit("  " + ln)
        if not ok:
            emit(f"  !! FAILED\n{tb}")
            return 1

    emit("")
    emit("=" * 80)
    for k, v in P.kpis(ctx, cfg).items():
        emit(f"  {k:22s}: {v}")
    emit(f"  {'runtime':22s}: {time.time()-t0:.0f}s")
    emit("=" * 80)

    os.makedirs(run_dir, exist_ok=True)
    with open(os.path.join(run_dir, "phase_log.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
