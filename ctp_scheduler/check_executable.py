"""
check_executable.py — the KPI the pipeline does NOT report.

Phase 5 runs in BTP-MODE: it FORCE-PLACES every lot and logs breaches to a ledger.
`unplaced` is set only when a lot has no eligible machine (phase5_forward_placement.py:331),
so a green tyre that finishes AFTER its press has already fired is still reported as PLACED,
and `fulfillment_tyres` counts tyres BUILT, not tyres actually CURED. A plan can therefore
report `unplaced=0, fulfillment_tyres=370,905` while only a few percent of the presses can
physically run.

This script re-derives what the plant can actually make, from the placed schedule alone.

Each curing block B has exactly one green-tyre lot (per-block grain). A press can run iff
its green tyres are physically at the press in the cure-by band:

    curable(B)  <=>  gt_end + transfer(GT) <= press_start          (GT exists in time)
                and  press_start - gt_end  <= green_tyre_cure_by_h  (GT not stale)

Tyres a block draws from OPENING WIP (press qty > the qty phase 1c left on the GT lot) are
available at t0 and are always curable.

Usage:  python check_executable.py <run_dir> [<run_dir> ...]
"""
from __future__ import annotations
import os
import sys
import pandas as pd

import io_utils as io


def reconcile(run_dir: str, cure_by_h: float, transfer: dict) -> dict:
    o2 = os.path.join(run_dir, "outputs2")
    sched = pd.read_csv(os.path.join(o2, "phase5_schedule_updated.csv"))

    # Newer runs: phase5 itself decides PINNED vs UNFULFILLED per press and writes the
    # evidence columns. Read them straight rather than re-deriving the GT<->press pairing.
    if "curable_qty" in sched.columns:
        cure = sched[sched["operation"].astype(str).str.upper() == "CURING"]
        for c in ("scheduled_start", "scheduled_finish"):
            sched[c] = pd.to_datetime(sched[c], errors="coerce", utc=True)
        fed = cure["status"].eq("PINNED")
        wip = cure["from_wip_qty"].fillna(0)
        drum = float(cure["qty"].sum())
        curable = float(cure["curable_qty"].fillna(0).sum())
        span = sched["scheduled_finish"].max() - sched["scheduled_start"].min()
        return {"run": run_dir, "drum_tyres": int(drum), "presses": len(cure),
                "fully_fed": int(fed.sum()),
                "partly_fed": int(((~fed) & (wip > 0)).sum()),
                "not_fed": int(((~fed) & (wip <= 0)).sum()),
                "gt_late": int((~fed).sum()), "gt_stale": 0,
                "from_wip": int(wip.sum()), "tyres_curable": int(curable),
                "pct_curable": 100.0 * curable / max(drum, 1.0),
                "makespan_d": span.total_seconds() / 86400.0}

    lots = pd.read_csv(os.path.join(o2, "phase2_lots_updated.csv"))

    for c in ("scheduled_start", "scheduled_finish"):
        sched[c] = pd.to_datetime(sched[c], errors="coerce", utc=True)
    S = sched.set_index("lot_id")

    op = S["operation"].astype(str).str.upper()
    presses = S[op.eq("CURING")].copy()
    gts = S[op.eq("GT BUILDING")].copy()

    # GT lot -> curing block, via phase-2 lots (the schedule drops block_id)
    blk = lots.set_index("lot_id")["block_id"].to_dict()
    gts["block_id"] = [blk.get(i) for i in gts.index]
    gts = gts.dropna(subset=["block_id"]).set_index("block_id")

    presses["block_id"] = presses.index.str.replace("^CURE_", "", regex=True)
    presses = presses.set_index("block_id")

    cure_by = pd.Timedelta(hours=cure_by_h)

    j = presses.join(gts[["scheduled_finish", "qty", "item"]].add_prefix("gt_"), how="left")
    tr = j["gt_item"].fillna("").map(lambda k: pd.Timedelta(minutes=io.transfer_for(transfer, k)))

    has_gt = j["gt_scheduled_finish"].notna()
    ready = j["gt_scheduled_finish"] + tr
    gap = j["scheduled_start"] - j["gt_scheduled_finish"]

    on_time = has_gt & (ready <= j["scheduled_start"]) & (gap <= cure_by)
    late = has_gt & (ready > j["scheduled_start"])
    stale = has_gt & ~late & (gap > cure_by)

    press_qty = j["qty"].fillna(0)
    gt_qty = j["gt_qty"].fillna(0)
    wip_qty = (press_qty - gt_qty).clip(lower=0)          # covered by opening WIP -> always curable

    curable = wip_qty + gt_qty.where(on_time, 0)

    fully = int((on_time & (gt_qty > 0)).sum() + (~has_gt).sum())
    partly = int(((~on_time) & (wip_qty > 0) & has_gt).sum())
    not_fed = int(((~on_time) & (wip_qty <= 0) & has_gt).sum())

    span = S["scheduled_finish"].max() - S["scheduled_start"].min()
    drum = float(press_qty.sum())

    return {
        "run": run_dir,
        "drum_tyres": int(drum),
        "presses": len(presses),
        "fully_fed": fully,
        "partly_fed": partly,
        "not_fed": not_fed,
        "gt_late": int(late.sum()),
        "gt_stale": int(stale.sum()),
        "from_wip": int(wip_qty.sum()),
        "tyres_curable": int(curable.sum()),
        "pct_curable": 100.0 * curable.sum() / max(drum, 1.0),
        "makespan_d": span.total_seconds() / 86400.0,
    }


def main() -> int:
    runs = sys.argv[1:] or ["run_june_final"]
    here = os.path.dirname(os.path.abspath(__file__))
    cfg = io.load_config(os.path.join(here, "config.yaml"))
    routing = io.read_routing(io.resolve(cfg, cfg["inputs"]["routing"]))
    transfer = io.read_transfer_from_routing(routing)
    cure_by = float(cfg["green_tyre_cure_by_h"])

    df = pd.DataFrame([reconcile(r, cure_by, transfer) for r in runs])
    pd.set_option("display.width", 220)
    print(f"\nEXECUTABLE FULFILMENT   (cure_by = {cure_by:g} h, transfer from routing)")
    print("=" * 150)
    print(df.to_string(index=False, float_format=lambda v: f"{v:,.1f}"))
    print("=" * 150)
    print("fully_fed = press can run in full | partly_fed = only the opening-WIP part | "
          "not_fed = press has no tyres\ngt_late = GT finishes after press start | gt_stale = GT older than cure-by band")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
