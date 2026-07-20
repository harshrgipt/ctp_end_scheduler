"""
export_final.py — the FINAL deliverable workbook: only tyres that are BUILT and CURED.

Everything the plant cannot actually make is removed. A curing block survives only if phase 5
marked it PINNED (its green tyre is at the press inside the cure-by band). Every upstream lot
survives only if it is an ANCESTOR of a surviving green tyre, walked through the phase-3 DAG.
Pooled lots that feed both cured and uncured tyres are kept once, and their `feeds_cured_lots`
column names exactly which cured consumers they serve.

Sheets
  Summary             what was kept vs dropped, and why
  Schedule_Cured      the executable schedule; every row carries produced/consumed lot ids
  Lot_Links           producer_lot -> consumer_lot for the surviving lots (the edge list)
  GT_from_WIP_Cured   green tyres drawn from OPENING WIP on presses that do cure
  Dropped_Presses     the curing blocks removed, with the reason and how late the tyre was

Usage:  python export_final.py <run_dir> [out_dir]
"""
from __future__ import annotations
import os
import sys
from collections import defaultdict, deque

import pandas as pd
import io_utils as io


def main() -> int:
    run_dir = sys.argv[1] if len(sys.argv) > 1 else "run_final"
    out_dir = sys.argv[2] if len(sys.argv) > 2 else os.path.join(run_dir, "final")
    o2 = os.path.join(run_dir, "outputs2")
    os.makedirs(out_dir, exist_ok=True)

    sched = pd.read_csv(os.path.join(o2, "phase5_schedule_updated.csv"))
    lots = pd.read_csv(os.path.join(o2, "phase2_lots_updated.csv"))
    edges = pd.read_csv(os.path.join(o2, "phase3_dag_edges_updated.csv"))

    here = os.path.dirname(os.path.abspath(__file__))
    cfg = io.load_config(os.path.join(here, "config.yaml"))
    wip = io.read_opening_wip(io.resolve(cfg, cfg["inputs"]["opening_wip"]))

    op = sched["operation"].astype(str).str.upper()
    cure = sched[op.eq("CURING")].copy()
    prod = sched[~op.eq("CURING")].copy()

    kept_press = cure[cure["status"] == "PINNED"].copy()
    drop_press = cure[cure["status"] != "PINNED"].copy()
    if not len(kept_press):
        print("[export] no press is fed — nothing to write.")
        return 1

    # ---- surviving lots = ancestors of the green tyres that actually cure ---------------
    preds = defaultdict(list)
    succs = defaultdict(list)
    for p, c in zip(edges["producer_lot"], edges["consumer_lot"]):
        preds[c].append(p)
        succs[p].append(c)

    cured_gt = set(kept_press["gt_lot"].dropna().astype(str)) - {""}
    keep, q = set(cured_gt), deque(cured_gt)
    while q:                                     # walk upstream through the BOM DAG
        n = q.popleft()
        for p in preds.get(n, ()):
            if p not in keep:
                keep.add(p)
                q.append(p)

    S = prod[prod["lot_id"].isin(keep)].copy()
    blk = lots.set_index("lot_id")["block_id"].to_dict()
    S["block_id"] = S["lot_id"].map(blk)

    # produced / consumed lot ids, restricted to the surviving set
    S["consumed_lot_ids"] = S["lot_id"].map(
        lambda l: ";".join(sorted(x for x in preds.get(l, ()) if x in keep)))
    S["feeds_cured_lots"] = S["lot_id"].map(
        lambda l: ";".join(sorted(x for x in succs.get(l, ()) if x in keep)))
    S["produced_lot_id"] = S["lot_id"]

    kept_press["produced_lot_id"] = kept_press["lot_id"]
    kept_press["consumed_lot_ids"] = kept_press["gt_lot"].fillna("")
    kept_press["feeds_cured_lots"] = ""
    kept_press["block_id"] = kept_press["lot_id"].str.replace("^CURE_", "", regex=True)

    cols = ["produced_lot_id", "lot_id", "item", "item_type", "sku", "block_id",
            "operation", "department", "machine",
            "scheduled_start", "scheduled_finish", "duration_h", "qty", "uom", "status",
            "consumed_lot_ids", "feeds_cured_lots"]
    for c in ("gt_lot", "gt_finish", "late_by_h", "curable_qty", "from_wip_qty"):
        if c in kept_press.columns:
            cols.append(c)

    final = pd.concat([S.reindex(columns=cols), kept_press.reindex(columns=cols)],
                      ignore_index=True)
    final = final.sort_values(["scheduled_start", "operation", "lot_id"], kind="stable")

    # ---- edge list among survivors ------------------------------------------------------
    links = edges[edges["producer_lot"].isin(keep) & edges["consumer_lot"].isin(keep)].copy()
    item = sched.set_index("lot_id")["item"].to_dict()
    opn = sched.set_index("lot_id")["operation"].to_dict()
    links["producer_item"] = links["producer_lot"].map(item)
    links["producer_operation"] = links["producer_lot"].map(opn)
    links["consumer_item"] = links["consumer_lot"].map(item)
    links["consumer_operation"] = links["consumer_lot"].map(opn)
    # the green tyre -> press edge is NOT in the phase-3 DAG; add it so the chain is complete
    gt_press = kept_press[["gt_lot", "lot_id", "sku"]].rename(
        columns={"gt_lot": "producer_lot", "lot_id": "consumer_lot"})
    gt_press["producer_item"] = gt_press["producer_lot"].map(item)
    gt_press["producer_operation"] = "GT BUILDING"
    gt_press["consumer_item"] = gt_press["sku"]
    gt_press["consumer_operation"] = "Curing"
    links = pd.concat([links, gt_press.drop(columns=["sku"])], ignore_index=True)

    # ---- green tyres taken from OPENING WIP that still get cured -------------------------
    # These sit on ANY press with from_wip_qty > 0 — including the "partly fed" ones whose
    # BUILT tyres arrive too late. Those WIP tyres are on the floor at t0, so they cure even
    # though the press is UNFULFILLED for its built balance. That partial cure is real output
    # and must not be lost just because the block was dropped from Schedule_Cured.
    gtw = cure[cure["from_wip_qty"].fillna(0) > 0].copy()
    gtw["block_id"] = gtw["lot_id"].str.replace("^CURE_", "", regex=True)
    gtw["gt_item_code"] = gtw["gt_lot"].map(item)
    gtw["opening_wip_qty_for_item"] = gtw["gt_item_code"].map(
        lambda k: wip.get(str(k).upper(), 0))
    gtw["press_status"] = gtw["status"]
    gtw = gtw[["block_id", "sku", "gt_item_code", "gt_lot", "machine", "scheduled_start",
               "qty", "gt_qty", "from_wip_qty", "curable_qty", "opening_wip_qty_for_item",
               "press_status"]] \
        .rename(columns={"scheduled_start": "press_start", "qty": "press_tyres",
                         "gt_qty": "built_tyres", "from_wip_qty": "tyres_from_opening_wip",
                         "machine": "press"}) \
        .sort_values("press_start", kind="stable")

    dp = drop_press.copy()
    dp["block_id"] = dp["lot_id"].str.replace("^CURE_", "", regex=True)
    dp["reason"] = dp["gt_lot"].astype(str).where(dp["gt_lot"].astype(str).ne(""),
                                                  "NO_GREEN_TYRE_LOT")
    dp["reason"] = dp["reason"].where(dp["reason"].eq("NO_GREEN_TYRE_LOT"),
                                      "GREEN_TYRE_LATE_FOR_PRESS")
    dp = dp[["block_id", "sku", "machine", "scheduled_start", "qty", "gt_lot", "gt_finish",
             "late_by_h", "curable_qty", "reason"]] \
        .rename(columns={"scheduled_start": "press_start", "qty": "press_tyres",
                         "machine": "press"})

    drum_t = float(cure["qty"].sum())
    built_cured = float(kept_press["curable_qty"].sum())
    wip_cured = float(gtw.loc[gtw["press_status"] != "PINNED",
                              "tyres_from_opening_wip"].sum()) if len(gtw) else 0.0
    cured_t = built_cured + wip_cured
    summary = pd.DataFrame([
        ("drum tyres (curing plan)", int(drum_t)),
        ("tyres BUILT and CURED (Schedule_Cured)", int(built_cured)),
        ("tyres cured from OPENING WIP on dropped presses", int(wip_cured)),
        ("tyres CURED in total", int(cured_t)),
        ("tyres NOT cured (removed)", int(drum_t - cured_t)),
        ("pct of drum cured", round(100.0 * cured_t / drum_t, 2)),
        ("presses that can run in full (PINNED)", len(kept_press)),
        ("presses removed (UNFULFILLED)", len(drop_press)),
        ("  ...of which partly cure from WIP",
         int((gtw["press_status"] != "PINNED").sum()) if len(gtw) else 0),
        ("green-tyre lots cured", len(cured_gt)),
        ("upstream lots retained", len(keep) - len(cured_gt)),
        ("total lots in workbook", len(final)),
        ("producer->consumer links", len(links)),
        ("presses drawing on opening WIP", len(gtw)),
        ("tyres from opening WIP (all presses)",
         int(gtw["tyres_from_opening_wip"].sum()) if len(gtw) else 0),
        ("ply cutter", 'machine "1103" only, 15 NOS/min'),
        ("bead apexing / winding", "15 NOS/min"),
        ("belt cutter", "1 cut = 1 tyre = 2 belts"),
        ("placement", "v6_wave_p2 logic: AEST for all lots, terminal build pulled early"),
    ], columns=["metric", "value"])

    xlsx = os.path.join(out_dir, "CTP_Final_Schedule_Cured.xlsx")
    with pd.ExcelWriter(xlsx, engine="openpyxl") as w:
        summary.to_excel(w, sheet_name="Summary", index=False)
        final.to_excel(w, sheet_name="Schedule_Cured", index=False)
        links.to_excel(w, sheet_name="Lot_Links", index=False)
        gtw.to_excel(w, sheet_name="GT_from_WIP_Cured", index=False)
        dp.to_excel(w, sheet_name="Dropped_Presses", index=False)

    final.to_csv(os.path.join(out_dir, "schedule_cured.csv"), index=False)
    links.to_csv(os.path.join(out_dir, "lot_links.csv"), index=False)

    print(f"[export] {xlsx}")
    print(f"  Schedule_Cured    {len(final):>6} rows  ({len(kept_press)} presses, "
          f"{len(cured_gt)} green tyres, {len(keep)-len(cured_gt)} upstream lots)")
    print(f"  Lot_Links         {len(links):>6} rows")
    print(f"  GT_from_WIP_Cured {len(gtw):>6} rows")
    print(f"  Dropped_Presses   {len(dp):>6} rows")
    print(f"  tyres cured {int(cured_t):,} of {int(drum_t):,} "
          f"({100.0*cured_t/drum_t:.2f}%)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
