"""
export_floor_schedule.py — the final schedule in the BTP floor-schedule format.

Mirrors `ctp_inputfiles/phase5_floor_schedule_2026-07-07_115353.xlsx`:
  single sheet `in`, 12 columns
    date, machine, shift, item, item_type, process, department,
    start_time, end_time, produce_qty, UOM, lot_id
  and an explicit CHANGEOVER row between two consecutive DIFFERENT-item lots on the same
  machine:  process="Changeover", item="<from>_<to>", produce_qty=0, UOM/lot_id blank.

None of the diagnostic columns (gt_lot, gt_qty, from_wip_qty, curable_qty, gt_finish,
late_by_h, orig_start, revision_delay_h, revision_reason, oldest_tyre_wait_h,
cure_by_breach) appear here.

CURING ROWS use the drum's ORIGINAL press times, not the phase-6 slid times. Phase 6's
slide reaches 100% only by letting green tyres sit past their 24h cure-by (it warns so
itself). The executable plan is: presses fire as planned, and a press runs short when its
tyres are not there. Pass --revised to emit the slid times instead.

Shifts follow plant_day_start_hour (07:00): A 07-15, B 15-23, C 23-07.

Usage:  python export_floor_schedule.py <run_dir> [out_dir] [--revised]
"""
from __future__ import annotations
import os
import sys
from collections import defaultdict, deque
import pandas as pd

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (_HERE, os.path.join(_HERE, "phases")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import io_utils as io
import phase5_forward_placement as p5     # reuse phase5's own changeover resolution

COLS = ["date", "machine", "shift", "item", "item_type", "process", "department",
        "start_time", "end_time", "produce_qty", "from_wip", "UOM", "lot_id"]

# Plant process sequence (pcr machines.png, "Sequence" column). Used ONLY as a tie-break so
# that rows sharing a timestamp read mixing -> stock prep -> building -> curing, instead of
# curing surfacing at the top of 07:00 just because its machine id sorts first.
PROCESS_SEQ = {
    "MASTER MIXING": 10, "FINAL MIXING": 20, "FOUR ROLL CALENDAR": 30, "RHC": 50,
    "EDGE GUM": 60, "EXTRUSION": 70, "PLY CUTTER": 90, "BELT CUTTER": 100,
    "CAP PLY SLITTER": 120, "CHAFFER SLITTER": 150, "BEAD WINDING PCR": 170,
    "BEAD APEXING": 180, "GT BUILDING": 190, "CURING": 200,
}


def _shift(ts: pd.Timestamp, day_start: int) -> tuple:
    """Plant day + shift letter. Day rolls at `day_start` (07:00); 3 x 8h shifts."""
    plant_day = (ts - pd.Timedelta(hours=day_start)).normalize()
    hrs = (ts - (plant_day + pd.Timedelta(hours=day_start))) / pd.Timedelta(hours=1)
    return plant_day.date(), "ABC"[min(int(hrs // 8), 2)]


def curable_at_original_times(s: pd.DataFrame, cure_by_h: float, transfer: dict) -> dict:
    """How many tyres each press can ACTUALLY cure at its planned start.

    phase6 sets every press PINNED because it slides the press until the kit is ready — so
    `pinned_curing = 7123` says nothing about the planned schedule. Here the presses do NOT
    move: a press consumes green tyres of its own SKU that are physically usable, i.e. built
    in [press_start - cure_by, press_start - transfer]. Tyres older than that have aged out
    and can never feed any later press either, so they are discarded.

    Returns {curing lot_id -> curable qty}.
    """
    op = s["operation"].astype(str).str.upper()
    gt = s[op.eq("GT BUILDING")].sort_values("scheduled_finish")
    cure = s[op.eq("CURING")].sort_values("orig_start")
    CB = pd.Timedelta(hours=cure_by_h)

    # Each tyre carries its OWN routing transfer (GREEN_TYRE = 90 min). Looking up the
    # literal string "GT" hits no item and silently falls back to the 10-min default.
    pool = defaultdict(deque)
    for r in gt.itertuples():
        tr = pd.Timedelta(minutes=io.transfer_for(transfer, r.item))
        pool[r.sku].append([r.scheduled_finish, float(r.qty), tr, False])   # built
    t0 = cure["orig_start"].min()
    for r in cure.itertuples():                       # opening-WIP tyres are on the floor at t0
        w = float(getattr(r, "from_wip_qty", 0) or 0)
        if w > 0:
            pool[r.sku].appendleft([t0, w, pd.Timedelta(0), True])          # from opening WIP
    for k in pool:
        pool[k] = deque(sorted(pool[k], key=lambda x: x[0]))

    out, wip_out = {}, {}
    for r in cure.itertuples():
        ps = r.orig_start
        q = pool[r.sku]
        while q and q[0][0] < ps - CB:                # aged out — unusable by anyone
            q.popleft()
        need, got, from_wip = float(r.qty), 0.0, 0.0
        while q and need > 1e-9 and q[0][0] + q[0][2] <= ps:
            take = min(need, q[0][1])
            q[0][1] -= take
            need -= take
            got += take
            if q[0][3]:
                from_wip += take
            if q[0][1] <= 1e-9:
                q.popleft()
        out[r.lot_id] = got
        wip_out[r.lot_id] = from_wip
    return out, wip_out


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    revised = "--revised" in sys.argv
    no_curing = "--no-curing" in sys.argv     # stop the schedule at GT BUILDING
    run_dir = args[0] if args else "run_v6exact"
    out_dir = args[1] if len(args) > 1 else os.path.join(run_dir, "final")
    os.makedirs(out_dir, exist_ok=True)

    here = os.path.dirname(os.path.abspath(__file__))
    cfg = io.load_config(os.path.join(here, "config.yaml"))
    day_start = int(cfg.get("plant_day_start_hour", 7))
    tz = cfg["timezone"]

    co_matrix = io.read_changeover_matrix(io.resolve(cfg, cfg["inputs"]["changeover_matrix"])
                                          if cfg["inputs"].get("changeover_matrix") else None)

    s = pd.read_csv(os.path.join(run_dir, "outputs2", "phase5_schedule_updated.csv"))
    for c in ("scheduled_start", "scheduled_finish", "orig_start"):
        if c in s.columns:
            s[c] = pd.to_datetime(s[c], errors="coerce", utc=True).dt.tz_convert(tz)
    if "orig_start" not in s.columns:
        # phase6 (curing revision) did not run, so nothing moved the presses: the scheduled
        # start IS the planned start. Synthesising it lets the planned-times path below run
        # unchanged (drop presses with no tyres, credit from_wip).
        s["orig_start"] = s["scheduled_start"]

    is_cure = s["operation"].astype(str).str.upper() == "CURING"
    s["wip_qty"] = 0.0
    if no_curing:
        # BUILDING-ONLY view: the presses are dropped entirely. The green tyre is the last
        # operation, so nothing here depends on the drum or on the cure-by window.
        s = s[~is_cure]
        is_cure = pd.Series(False, index=s.index)
        print(f"  curing rows dropped: schedule ends at GT BUILDING")
    elif revised:
        # phase6's slid press times, full planned qty. `from_wip` is the block-level WIP
        # credit phase1c applied. NOTE: 93% of these presses cure tyres that are past the
        # 24h cure-by -- see the Issues workbook, sheet Curing_Revision_Breach.
        if "from_wip_qty" in s.columns:
            s.loc[is_cure, "wip_qty"] = s.loc[is_cure, "from_wip_qty"].fillna(0.0)
    if not revised and "orig_start" in s.columns:
        # Presses stay where the drum put them, and each carries only the tyres it can
        # actually cure. A press with none is dropped — it cannot run, and printing it at
        # full quantity is exactly the "pinned_curing = 7123" illusion phase6 creates.
        transfer = io.read_transfer_from_routing(
            io.read_routing(io.resolve(cfg, cfg["inputs"]["routing"])))
        curable, from_wip = curable_at_original_times(
            s, float(cfg["green_tyre_cure_by_h"]), transfer)
        dur = s.loc[is_cure, "scheduled_finish"] - s.loc[is_cure, "scheduled_start"]
        s.loc[is_cure, "scheduled_start"] = s.loc[is_cure, "orig_start"]
        s.loc[is_cure, "scheduled_finish"] = s.loc[is_cure, "orig_start"] + dur
        planned = float(s.loc[is_cure, "qty"].sum())
        s.loc[is_cure, "qty"] = s.loc[is_cure, "lot_id"].map(curable).fillna(0.0)
        s.loc[is_cure, "wip_qty"] = s.loc[is_cure, "lot_id"].map(from_wip).fillna(0.0)
        drop = is_cure & (s["qty"] <= 1e-9)
        n_drop, made = int(drop.sum()), float(s.loc[is_cure, "qty"].sum())
        s = s[~drop]
        print(f"  presses dropped (cannot run at their planned time): {n_drop:,}")
        print(f"  curing qty {made:,.0f} of {planned:,.0f} planned ({100*made/planned:.1f}%)")

    # the routing carries machine ids as quoted strings ('"430-2"'); the floor schedule
    # shows them bare, as the BTP reference does.
    s["machine"] = s["machine"].astype(str).str.strip().str.strip('"')

    rows = []
    for machine, g in s.sort_values(["machine", "scheduled_start"]).groupby("machine", sort=True):
        prev_item = prev_end = prev_dept = None
        for r in g.itertuples():
            # CHANGEOVER row between two different items on the same machine
            if prev_item is not None and r.item != prev_item and prev_end is not None:
                co_fn = p5._make_co_fn(r.operation, co_matrix, p5._changeover_ns(r.operation, cfg))
                co_ns = co_fn(prev_item, r.item) if callable(co_fn) else co_fn
                co = pd.Timedelta(pd.Timedelta(nanoseconds=int(co_ns)))
                co_end = min(prev_end + co, r.scheduled_start)
                if co_end > prev_end:
                    d, sh = _shift(prev_end, day_start)
                    rows.append({"date": d, "machine": machine, "shift": sh,
                                 "item": f"{prev_item}_{r.item}", "item_type": None,
                                 "process": "Changeover", "department": prev_dept or r.department,
                                 "start_time": prev_end, "end_time": co_end,
                                 "produce_qty": 0.0, "from_wip": 0.0,
                                 "UOM": None, "lot_id": None})
            d, sh = _shift(r.scheduled_start, day_start)
            rows.append({"date": d, "machine": machine, "shift": sh,
                         "item": r.item, "item_type": r.item_type,
                         "process": r.operation, "department": r.department,
                         "start_time": r.scheduled_start, "end_time": r.scheduled_finish,
                         "produce_qty": round(float(r.qty), 2),
                         "from_wip": round(float(getattr(r, "wip_qty", 0.0) or 0.0), 2),
                         "UOM": r.uom, "lot_id": r.lot_id})
            prev_item, prev_end, prev_dept = r.item, r.scheduled_finish, r.department

    out = pd.DataFrame(rows, columns=COLS)
    # a Changeover inherits the sequence of the process it precedes on that machine
    _seq = out["process"].astype(str).str.upper().map(PROCESS_SEQ)
    out["_seq"] = _seq.bfill().fillna(999)
    out = out.sort_values(["start_time", "_seq", "machine"], kind="stable").drop(columns="_seq")
    for c in ("start_time", "end_time"):
        out[c] = out[c].dt.tz_localize(None)          # Excel rejects tz-aware datetimes

    # Presses fed by OPENING-WIP green tyres are split out. They fire on day 1, before the
    # first tyre of this plan is even built, so leaving them in the main sheet made curing
    # look like it ran before building. They are real output — just not made by this plan.
    is_wip_cure = (out["process"] == "Curing") & (out["from_wip"] > 0)
    wip_sheet = out[is_wip_cure].copy()
    out = out[~is_wip_cure]

    stamp = pd.Timestamp(out["start_time"].min()).strftime("%Y-%m-%d")
    xlsx = os.path.join(out_dir, f"phase5_floor_schedule_{stamp}.xlsx")
    with pd.ExcelWriter(xlsx, engine="openpyxl") as w:
        out.to_excel(w, sheet_name="in", index=False)
        if len(wip_sheet):
            wip_sheet.to_excel(w, sheet_name="WIP_GT_Curing", index=False)
    out.to_csv(os.path.join(out_dir, "phase5_floor_schedule.csv"), index=False)
    if len(wip_sheet):
        wip_sheet.to_csv(os.path.join(out_dir, "wip_gt_curing.csv"), index=False)

    co_n = int((out["process"] == "Changeover").sum())
    print(f"[export] {xlsx}")
    print(f"  sheet 'in'      {len(out):>7,} rows   ({len(out)-co_n:,} lots + {co_n:,} changeovers)")
    if len(wip_sheet):
        print(f"  sheet 'WIP_GT_Curing' {len(wip_sheet):>4,} presses fed entirely by opening-WIP "
              f"green tyres ({wip_sheet['from_wip'].sum():,.0f} tyres) — moved out of 'in'")
    print(f"  columns         {list(out.columns)}")
    print(f"  span            {out['start_time'].min()}  ->  {out['end_time'].max()}")
    print(f"  curing times    {'n/a — building only' if no_curing else ('phase-6 REVISED (slid)' if revised else 'ORIGINAL drum (presses do not slide)')}")
    print(f"  machines        {out['machine'].nunique()}   processes {out['process'].nunique()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
