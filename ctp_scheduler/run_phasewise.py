"""
run_phasewise.py — run every phase in order, capturing each phase's output separately.

Config as it stands:
  green_tyre_cure_by_h : 24.0 h   (plant table: GREEN_TYRE 15 min .. 1 day)
  green_tyre_min_age_h : 0.25 h
  schedule_open_lead_h : 0.0      (no pre-build; floor opens at the first press)
  PLY CUTTER           : "1103" + "1104", 15 NOS/min
  placement            : v6_wave_p2 phase5_forward_placement_v2 (AEST, first_fit_jit)

Writes <run_dir>/phase_log.txt with the per-phase stdout, timings and artifacts, so a
reviewer can audit each phase independently.

Usage:  python run_phasewise.py [run_dir]
"""
from __future__ import annotations
import os
import sys
import time
import pipeline as P


def main() -> int:
    run_dir = sys.argv[1] if len(sys.argv) > 1 else "run_phasewise"
    cfg = P.load_config()
    cfg["outputs_dir"] = f"{run_dir}/outputs"
    cfg["outputs2_dir"] = f"{run_dir}/outputs2"

    ctx = P.load_context(cfg)
    ctx["slice_skus"] = P.select_slice_skus(ctx, cfg)

    lines = []

    def emit(t=""):
        print(t)
        lines.append(t)

    emit("=" * 84)
    emit(f"CTP PCR SCHEDULER — PHASE-WISE RUN  -> {run_dir}/")
    emit(f"  drum                 : {os.path.basename(ctx['drum_path'])}")
    emit(f"  green_tyre_cure_by_h : {cfg['green_tyre_cure_by_h']} h   (max aging of the built tyre)")
    emit(f"  green_tyre_min_age_h : {cfg['green_tyre_min_age_h']} h")
    emit(f"  schedule_open_lead_h : {cfg['schedule_open_lead_h']} h   (0 = no pre-build)")
    emit(f"  ply cutter           : {cfg['machine_overrides'].get('PLY CUTTER')}")
    emit("=" * 84)

    t_all = time.time()
    for key, title, module in P.PHASES:
        emit("")
        emit("-" * 84)
        emit(f"### {title}   [{key}]")
        emit("-" * 84)
        t0 = time.time()
        ok, out, tb = P.run_phase(ctx, cfg, module)
        dt = time.time() - t0
        for ln in (out or "").rstrip("\n").splitlines():
            emit("  " + ln)
        if not ok:
            emit(f"  !! FAILED after {dt:.1f}s")
            emit(tb)
            break
        emit(f"  [{key}] ok in {dt:.1f}s")
        arts = P.phase_artifacts(cfg, key)
        for name, path in sorted(arts.items()):
            try:
                sz = os.path.getsize(path)
                emit(f"     artifact: {name}  ({sz:,} bytes)")
            except OSError:
                pass

    emit("")
    emit("=" * 84)
    emit("KPI BLOCK")
    for k, v in P.kpis(ctx, cfg).items():
        emit(f"  {k:22s}: {v}")
    emit(f"  {'total runtime':22s}: {time.time()-t_all:.0f}s")
    emit("=" * 84)

    os.makedirs(run_dir, exist_ok=True)
    with open(os.path.join(run_dir, "phase_log.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"\n[run] phase log -> {run_dir}/phase_log.txt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
