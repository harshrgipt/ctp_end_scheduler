"""
run_building_only.py — the plan up to GT BUILDING. No curing, no curing revision.

Question this answers: ignoring the presses entirely, how many green tyres can the plant
actually BUILD? Phases 0 -> 5 run unchanged; phase6 (v6 curing revision) is SKIPPED; the
validator still runs so precedence / overlap / aging are still proven.

Config as it stands: green tyre 15 min .. 24 h, schedule_open_lead_h = 0 (no pre-build),
ply cutter "1103"+"1104", placement = v6 AEST + first_fit_jit, fefo_matching false.

Usage:  python run_building_only.py [run_dir]
"""
from __future__ import annotations
import os
import sys
import time
import pipeline as P


def main() -> int:
    run_dir = sys.argv[1] if len(sys.argv) > 1 else "run_building_only"
    cfg = P.load_config()
    cfg["outputs_dir"] = f"{run_dir}/outputs"
    cfg["outputs2_dir"] = f"{run_dir}/outputs2"

    ctx = P.load_context(cfg)
    ctx["slice_skus"] = P.select_slice_skus(ctx, cfg)

    # everything except the curing revision
    phases = [(k, t, m) for k, t, m in P.PHASES if k != "phase6"]

    lines = []

    def emit(t=""):
        print(t)
        lines.append(t)

    emit("=" * 80)
    emit(f"CTP PCR — BUILDING ONLY (no curing revision)  -> {run_dir}/")
    emit(f"  green_tyre_cure_by_h {cfg['green_tyre_cure_by_h']} h | min age {cfg['green_tyre_min_age_h']} h"
         f" | lead {cfg['schedule_open_lead_h']} h")
    emit(f"  phases: {', '.join(k for k, _, _ in phases)}   (phase6 curing revision SKIPPED)")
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
