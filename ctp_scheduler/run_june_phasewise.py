"""
run_june_phasewise.py — full 9-phase CTP run on the JUNE curing plan, writing every
phase's artifacts into a dedicated folder.

  drum        : ctp_inputfiles/CTP_PCR_Curing_Schedule_2026-07-03 1 (1).xlsx
                (June plan: 2026-06-01 07:00 -> 2026-07-01 07:00, 7,123 blocks, 375,098 tyres)
  opening_wip : ctp_inputfiles/opening_wip.csv   (phase1c nets demand against it)
  outputs     : run_june_phasewise/outputs/   -> phase0, phase1.5
                run_june_phasewise/outputs2/  -> phase1b .. phase6

Usage:  python run_june_phasewise.py [output_folder]
        (default output folder: run_june_phasewise)
"""
from __future__ import annotations
import os
import sys
import time
import pipeline as P

RUN_DIR = "run_june_phasewise"


def main() -> int:
    global RUN_DIR
    if len(sys.argv) > 1:
        RUN_DIR = sys.argv[1]
    cfg = P.load_config()
    cfg["inputs"]["drum"] = "../ctp_inputfiles/CTP_PCR_Curing_Schedule_2026-07-03 1 (1).xlsx"
    cfg["inputs"]["opening_wip"] = "../ctp_inputfiles/opening_wip.csv"
    cfg["outputs_dir"] = f"{RUN_DIR}/outputs"
    cfg["outputs2_dir"] = f"{RUN_DIR}/outputs2"

    ctx = P.load_context(cfg)
    ctx["slice_skus"] = P.select_slice_skus(ctx, cfg)
    prod = ctx["drum"][~ctx["drum"]["is_occupancy"]]
    print("=" * 74)
    print("  CTP FULL PHASE-WISE RUN  —  JUNE CURING PLAN")
    print("=" * 74)
    print(f"  drum        : {os.path.basename(ctx['drum_path'])}")
    print(f"  horizon     : {prod['start_ts'].min()}  ->  {prod['end_ts'].max()}")
    print(f"  curing blocks: {len(prod):,}   tyres: {prod['qty'].sum():,.0f}   SKUs: {len(ctx['slice_skus'])}")
    print(f"  opening WIP : {cfg['inputs']['opening_wip']}")
    print(f"  outputs     : {RUN_DIR}/outputs, {RUN_DIR}/outputs2\n")

    t_all = time.time()
    for key, title, module in P.PHASES:
        print(f"\n{'='*74}\n  {title}\n{'='*74}")
        t0 = time.time()
        ok, out, tb = P.run_phase(ctx, cfg, module)
        if out:
            print(out, end="")
        if not ok:
            print(f"\n[run] ABORT — {key} failed:\n{tb}")
            return 1
        print(f"  [{key}] done in {time.time()-t0:.1f}s")

    print("\n================ KPI BLOCK (honest) ================")
    for k, v in P.kpis(ctx, cfg).items():
        print(f"  {k:22s}: {v}")
    print(f"  {'total runtime':22s}: {time.time()-t_all:.0f}s")
    print(f"  {'artifacts':22s}: {os.path.abspath(ctx['outputs2_dir'])}")
    print("====================================================\n")

    # phase-wise artifact listing
    print("PHASE-WISE ARTIFACTS")
    for d in (ctx["outputs_dir"], ctx["outputs2_dir"]):
        sub = os.path.basename(d)
        for f in sorted(os.listdir(d)):
            size_kb = os.path.getsize(os.path.join(d, f)) / 1024
            print(f"  {RUN_DIR}/{sub}/{f:<40s} {size_kb:>10,.0f} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
