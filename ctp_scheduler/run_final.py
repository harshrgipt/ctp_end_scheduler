"""
run_final.py — FINAL June schedule on v6_wave_p2's ACTUAL placement logic.

Why these settings: the CTP port kept a placement policy that v6_wave_p2 had already
abandoned. In `v6_wave_p2/phases/phase5_forward_placement.py`:

  line 206  NO_AEST_ITEM_TYPES = set()   # disabled - use capacity-aware AEST for everyone
  line ~790 "FIX 1: Building has 38% spare capacity but tail extends 11 days.
             Old: LFT-dur (JIT-late) made building wait -> upstream cascade stretched.
             New: pull building to AEST so the chain compresses upstream."
  line ~736 "Upstream dept (Mixing/Calendar/Cutter/etc.) -> ASAP (target = earliest)"
  line 701  SCHEDULE_OPEN_NS = PLAN_START_NS      (no lead time)

So v6 = AEST (aging-aware earliest) for EVERY lot, terminal build pulled to AEST too.
Phase 5 now implements that rule directly — there are NO policy switches, because v6 has
none. schedule_open = first_curing - schedule_open_h (v6 default 168 h); UPSTREAM_LEAD_H
comes from env JK_UPSTREAM_LEAD_H (v6 default 0).

Plant rate assumptions (phase2_lot_sizing._OP_NOS_PER_MIN / _PIECES_PER_CUT):
    BEAD APEXING / BEAD WINDING  15 NOS/min
    PLY CUTTER                   15 NOS/min, machine "1103" ONLY (no Fischer/1104)
    BELT CUTTER                  1 cut = 1 tyre = 2 belts

Usage:  python run_final.py [output_folder]
"""
from __future__ import annotations
import sys
import time
import pipeline as P


def main() -> int:
    run_dir = sys.argv[1] if len(sys.argv) > 1 else "run_final"

    cfg = P.load_config()                       # placement is v6's; nothing to override
    cfg["outputs_dir"] = f"{run_dir}/outputs"
    cfg["outputs2_dir"] = f"{run_dir}/outputs2"

    ctx = P.load_context(cfg)
    ctx["slice_skus"] = P.select_slice_skus(ctx, cfg)

    print("=" * 78)
    print(f"  FINAL JUNE SCHEDULE — v6_wave_p2 placement logic  ->  {run_dir}/")
    print(f"  placement = v6 AEST for every lot | schedule_open = first_curing - "
          f"{cfg['schedule_open_lead_h']:.0f}h")
    print("=" * 78)

    t0 = time.time()
    for key, title, module in P.PHASES:
        ok, out, tb = P.run_phase(ctx, cfg, module)
        if out:
            print(out, end="")
        if not ok:
            print(f"\n[run] ABORT — {key} failed:\n{tb}")
            return 1

    print("\n================ KPI BLOCK ================")
    for k, v in P.kpis(ctx, cfg).items():
        print(f"  {k:22s}: {v}")
    print(f"  {'runtime':22s}: {time.time()-t0:.0f}s")
    print("==========================================\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
