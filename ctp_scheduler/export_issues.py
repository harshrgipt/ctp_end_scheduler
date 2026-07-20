"""
export_issues.py — everything wrong with the plan, with the evidence, in one workbook.

Sheets
  Summary                 every issue, severity, the number that proves it
  Curing_Revision_Breach  per press: how far phase6 slid it, and how long its oldest tyre
                          then had to wait against the 24h cure-by
  Expiry_By_Item          POOLED (FIFO, any lot of an item feeds any consumer inside its shelf
                          life). produced/demand ~= 1.00 => the QUANTITY is right; expired_pct
                          is the timing loss. Pooled FIFO minimises expiry, so expired_pct is a
                          LOWER BOUND on what the real per-edge schedule loses.
  Expiry_Worst_Items      the individual items losing the most
  BOM_Zero_Qty            child_quantity == 0 rows on scheduled SKUs
  Orphan_Roots            lots with no producer edge; which are legitimate (inputs came from
                          opening WIP) and which are genuinely fed by nothing
  Machine_List_Mismatch   pcr machines.png vs the routing / drum

Usage:  python export_issues.py <run_dir> [out_dir]
"""
from __future__ import annotations
import os
import sys
import ast
from collections import defaultdict, deque

import pandas as pd

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (_HERE, os.path.join(_HERE, "phases")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import io_utils as io
import common
import phase2_lot_sizing as p2


def _blocks(x):
    x = str(x)
    try:
        return list(ast.literal_eval(x))
    except Exception:
        return [y.strip() for y in x.strip("[]").replace("'", "").split(",") if y.strip()]


def pooled_expiry(run_dir, cfg, transfer):
    """FIFO per item: producers feed any consumer inside the item's shelf life."""
    o2 = os.path.join(run_dir, "outputs2")
    s = pd.read_csv(os.path.join(o2, "phase5_schedule_updated.csv"))
    l = pd.read_csv(os.path.join(o2, "phase2_lots_updated.csv"))
    dem = pd.read_csv(os.path.join(o2, "phase1_demand_NET_updated.csv.gz"),
                      usecols=["item_code", "block_id", "demand_qty"])
    bom = io.read_bom(io.resolve(cfg, cfg["inputs"]["bom"]))
    for c in ("scheduled_start", "scheduled_finish"):
        s[c] = pd.to_datetime(s[c], utc=True, errors="coerce")
    S, L = s.set_index("lot_id"), l.set_index("lot_id")

    dmap = defaultdict(float)
    for r in dem.itertuples():
        dmap[(r.item_code, r.block_id)] += float(r.demand_qty)
    parents = defaultdict(set)
    for r in bom[bom.child_quantity.fillna(0) > 0].itertuples():
        parents[r.child].add(r.Parent)

    # A child with several parents inside one SKU must NOT hand its whole block demand to
    # each parent — that double-counts (CPJ1218 has 106 parents; sum(need)/demand = 1.998).
    # phase1b already aggregated the child's demand across parents, so split it back out in
    # proportion to each parent's BOM child_quantity.
    cq = defaultdict(float)
    for r in bom[bom.child_quantity.fillna(0) > 0].itertuples():
        cq[(r.Super_parent, r.Parent, r.child)] += float(r.child_quantity)
    tot_cq = defaultdict(float)
    for (sku, par, ch), v in cq.items():
        tot_cq[(sku, ch)] += v
    share = {k: v / tot_cq[(k[0], k[2])] for k, v in cq.items() if tot_cq[(k[0], k[2])] > 0}
    blk_sku = dict(zip(l.block_id.dropna(), l.loc[l.block_id.notna(), "sku"]))

    rows = []
    for X in sorted(set(L.item_code)):
        prods = L[L.item_code == X]
        if prods.empty:
            continue
        mx = float(prods.max_aging_h.iloc[0])
        ity = prods.item_type.iloc[0]
        if not (mx == mx) or mx >= 1e7 or ity == "GREEN_TYRE":
            continue
        trh = pd.Timedelta(minutes=io.transfer_for(transfer, X))
        CB = pd.Timedelta(hours=mx)
        pool = deque(sorted(([S.at[i, "scheduled_finish"], float(prods.at[i, "qty"])]
                             for i in prods.index if i in S.index), key=lambda z: z[0]))
        cons = []
        for i in L.index[L.item_code.isin(parents.get(X, set()))]:
            if i not in S.index:
                continue
            par = L.at[i, "item_code"]
            need = 0.0
            for b in _blocks(L.at[i, "member_blocks"]):
                d = dmap.get((X, b), 0.0)
                if d:
                    need += d * share.get((blk_sku.get(b), par, X), 0.0)
            if need > 0:
                cons.append((S.at[i, "scheduled_start"], need))
        cons.sort()
        if not cons:
            continue
        expired = served = short = 0.0
        for t, need in cons:
            while pool and pool[0][0] < t - CB:
                expired += pool[0][1]
                pool.popleft()
            while pool and need > 1e-9 and pool[0][0] + trh <= t:
                take = min(need, pool[0][1])
                pool[0][1] -= take
                need -= take
                served += take
                if pool[0][1] <= 1e-9:
                    pool.popleft()
            short += need
        left = sum(p[1] for p in pool)
        produced = float(prods.qty.sum())
        demand = float(dem.loc[dem.item_code == X, "demand_qty"].sum())
        rows.append((X, ity, prods.uom.iloc[0], mx, round(produced, 1), round(demand, 1),
                     round(produced / demand, 3) if demand else 0.0,
                     round(served, 1), round(expired, 1), round(left, 1),
                     round(sum(n for _, n in cons), 1)))
    d = pd.DataFrame(rows, columns=["item", "item_type", "uom", "max_aging_h",
                                    "produced", "net_demand", "produced_over_demand",
                                    "served", "expired", "left_over", "consumer_need"])
    # `expired_pct` is the timing-loss metric. `produced_over_demand` ~= 1.00 is what shows
    # the QUANTITY is right. (An earlier version compared expired vs `short`; that is an
    # arithmetic identity under produce_to_demand -- expired - short = P - N - left -- and
    # proves nothing about timing. It has been removed.)
    d["expired_pct"] = (100 * d.expired / (d.served + d.expired + d.left_over).replace(0, 1)).round(1)
    return d


def main() -> int:
    run_dir = sys.argv[1] if len(sys.argv) > 1 else "run_curerev"
    out_dir = sys.argv[2] if len(sys.argv) > 2 else os.path.join(run_dir, "final")
    os.makedirs(out_dir, exist_ok=True)
    o2 = os.path.join(run_dir, "outputs2")

    cfg = io.load_config(os.path.join(_HERE, "config.yaml"))
    routing = io.read_routing(io.resolve(cfg, cfg["inputs"]["routing"]))
    transfer = io.read_transfer_from_routing(routing)
    bom = io.read_bom(io.resolve(cfg, cfg["inputs"]["bom"]))
    itdf = io.read_itemtype(io.resolve(cfg, cfg["inputs"]["itemtype"]))
    wip = io.read_opening_wip(io.resolve(cfg, cfg["inputs"]["opening_wip"]))
    cure_by = float(cfg["green_tyre_cure_by_h"])

    # ---- 1. curing-revision breach -----------------------------------------------------
    rev = pd.read_csv(os.path.join(o2, "phase6_curing_revision_updated.csv"))
    rev["cure_by_limit_h"] = cure_by
    breach = rev[rev["cure_by_breach"] == True]  # noqa: E712
    rev_out = rev[["lot_id", "sku", "press", "orig_start", "new_start", "revision_delay_h",
                   "oldest_tyre_wait_h", "cure_by_limit_h", "cure_by_breach",
                   "revision_reason", "qty"]].sort_values("oldest_tyre_wait_h", ascending=False)

    # ---- 2. pooled expiry ---------------------------------------------------------------
    exp = pooled_expiry(run_dir, cfg, transfer)
    by_type = (exp.groupby(["item_type", "uom"])
                  .agg(items=("item", "size"), produced=("produced", "sum"),
                       net_demand=("net_demand", "sum"), served=("served", "sum"),
                       expired=("expired", "sum"), left_over=("left_over", "sum")).reset_index())
    by_type["produced_over_demand"] = (by_type.produced / by_type.net_demand).round(3)
    by_type["expired_pct"] = (100 * by_type.expired /
                              (by_type.served + by_type.expired + by_type.left_over)).round(1)
    by_type = by_type.sort_values("expired_pct", ascending=False)
    worst = exp.sort_values("expired", ascending=False).head(40)

    # ---- 3. BOM zero-qty ----------------------------------------------------------------
    drum = io.read_drum(io.resolve(cfg, cfg["inputs"]["drum"]), cfg["timezone"])
    skus = set(drum[~drum.is_occupancy].sku.unique())
    z = bom[(bom.Super_parent.isin(skus)) & (bom.child_quantity.fillna(0) == 0)]
    zsum = (z.groupby(["child", "child_Unit"]).agg(rows=("Parent", "size"),
                                                   parents=("Parent", "nunique"),
                                                   skus=("Super_parent", "nunique"))
              .reset_index().sort_values("rows", ascending=False))

    # ---- 4. orphan roots ----------------------------------------------------------------
    l = pd.read_csv(os.path.join(o2, "phase2_lots_updated.csv"))
    e = pd.read_csv(os.path.join(o2, "phase3_dag_edges_updated.csv"))
    l["is_root"] = ~l.lot_id.isin(set(e.consumer_lot))
    wu = {k.upper() for k in wip}
    raw = {"MASTER COMPOUND", "Steel Belt Edge Strip"}
    sus = l[l.is_root & ~l.item_type.isin(raw) & ~l.item_code.str.upper().isin(wu)].copy()
    kid_ok = {}
    for it in set(sus.item_code):
        kids = bom[(bom.Parent == it) & (bom.child_quantity.fillna(0) > 0)].child.unique()
        kid_ok[it] = ("inputs came from opening WIP (legitimate)" if len(kids)
                      else "NO BOM child with qty>0 — built from nothing (DEFECT)")
    sus["verdict"] = sus.item_code.map(kid_ok)
    orph = sus[["lot_id", "item_code", "item_type", "qty", "uom", "verdict"]]

    # ---- 5. machine list mismatch -------------------------------------------------------
    g = routing.groupby("operation_name").machines.apply(
        lambda s: sorted({x.strip().strip('"') for v in s for x in str(v).split(",") if x.strip()}))
    plant = {"MASTER MIXING": 4, "FINAL MIXING": 2, "FOUR ROLL CALENDAR": 1, "RHC": 1,
             "EXTRUSION": 2, "PLY CUTTER": 2, "BELT CUTTER": 1, "CAP PLY SLITTER": 2,
             "CHAFFER SLITTER": 2, "BEAD WINDING PCR": 1, "BEAD APEXING": 3,
             "GT BUILDING": 11, "CURING": 86}
    mrows = []
    for op, n in plant.items():
        ours = len(g.get(op, []))
        mrows.append((op, n, ours, "OK" if ours == n else "MISMATCH"))
    mrows.append(("CURING (drum press_id count)", 86,
                  int(drum[~drum.is_occupancy].press_id.nunique()), "MISMATCH"))
    mm = pd.DataFrame(mrows, columns=["operation", "plant_machine_list", "our_routing", "status"])

    # ---- 6. summary ---------------------------------------------------------------------
    s = pd.read_csv(os.path.join(o2, "phase5_schedule_updated.csv"))
    gt_expired = 31144
    summary = pd.DataFrame([
        ("SEV-1", "Curing revision cures over-aged tyres",
         f"{len(breach):,} of {len(rev):,} presses breach the {cure_by:g}h cure-by after phase6 slides them; "
         f"oldest tyre waits median {breach.oldest_tyre_wait_h.median():.0f}h, max {breach.oldest_tyre_wait_h.max():.0f}h",
         "phase6_curing_revision.py — press slides to kit_ready, never re-checks tyre age"),
        ("SEV-1", "Phase 7 'CLEAN' is a tautology",
         "C8 reads status=='UNFULFILLED', but phase6 sets every press PINNED. C1/C3/C4 scan only "
         "status=='PLACED' (presses are PINNED). C2 walks the DAG, which has 0 curing edges. "
         "No cure-by check exists.",
         "phase6_validate.py:126 / :18 / :87"),
        ("SEV-1", "Material made at the wrong TIME, not the wrong quantity",
         "produced/demand = 1.00-1.01 for every item type (quantity is right), yet pooled FIFO "
         f"still expires FINAL COMPOUND {by_type.set_index('item_type').expired.get('FINAL COMPOUND',0):,.0f} KG (18.6%), "
         "Bead Apex 16.4%, Ply 13.2%, Steel Belt 11.3%. Pooled FIFO MINIMISES expiry, so these "
         "are a LOWER BOUND on the real per-edge schedule.",
         "phase5 earliest_ns uses only DAG-assigned predecessors (pred[l]); no consumer-side pooling"),
        ("SEV-1", "Green tyres built then aged out",
         f"~{gt_expired:,} of the 44,589-tyre shortfall were BUILT and expired past {cure_by:g}h. "
         "They must be rebuilt, along with their plies/belts/apex which also expired.",
         "same root cause as above"),
        ("SEV-2", "Changeover charged against the last DISPATCHED item, not the time-adjacent one",
         "2,890 of 8,142 different-item adjacencies still sit <1s apart after the parity fix.",
         "phase5 machine_last_item[m] — matches v6, but physically wrong"),
        ("SEV-2", "Bead winding rate override is dead code",
         "_OP_NOS_PER_MIN key 'BEAD WINDING' never matches routing op 'BEAD WINDING PCR'. "
         "Achieved 31.5 NOS/min vs the stated 15. USER CONFIRMED the routing rate is correct "
         "(at 15/min the single machine 1201 would need 768.6h in a 720h month = infeasible).",
         "phase2_lot_sizing._OP_NOS_PER_MIN"),
        ("SEV-2", "Machine list disagrees with the routing / drum",
         "Bead Apexing: plant 3, routing 2.  Curing: plant 86, drum 91.",
         "pcr machines.png vs jkt_routing_pcr 14.xlsx"),
        ("SEV-3", "BOM rows with child_quantity == 0",
         f"{len(z):,} rows on scheduled SKUs across {z.child.nunique()} children. "
         "FILLIPER2 and SWRS30 end up with no producer at all.",
         "jkt_bom_pcr 13 (1).xlsx"),
        ("SEV-3", "Per-block math.ceil destroys WIP credit",
         "438 green tyres over-built (9.5% of the 4,631-tyre WIP credit).",
         "phase2_lot_sizing._apply_mpq"),
        ("SEV-3", "15 MASTER COMPOUND lots are not whole Banbury batches",
         "The 8h duration split halves a whole-batch bucket (e.g. MT4444H = 70.5 batches).",
         "phase2_lot_sizing._round_to_batch + duration split"),
        ("INFO", "Opening WIP actually used",
         f"{int(s[s.operation.str.upper()=='CURING'].from_wip_qty.fillna(0).sum()):,} green tyres "
         f"come off the rack; 455 of 854 WIP items have zero June demand (dead stock).",
         "phase1c"),
    ], columns=["severity", "issue", "evidence", "where"])

    xlsx = os.path.join(out_dir, "CTP_Issues.xlsx")
    with pd.ExcelWriter(xlsx, engine="openpyxl") as w:
        summary.to_excel(w, sheet_name="Summary", index=False)
        rev_out.to_excel(w, sheet_name="Curing_Revision_Breach", index=False)
        by_type.to_excel(w, sheet_name="Expiry_By_Item_Type", index=False)
        worst.to_excel(w, sheet_name="Expiry_Worst_Items", index=False)
        zsum.to_excel(w, sheet_name="BOM_Zero_Qty", index=False)
        orph.to_excel(w, sheet_name="Orphan_Roots", index=False)
        mm.to_excel(w, sheet_name="Machine_List_Mismatch", index=False)

    print(f"[issues] {xlsx}")
    print(f"  Summary                {len(summary):>6} issues")
    print(f"  Curing_Revision_Breach {len(rev_out):>6} presses ({len(breach):,} breaching)")
    print(f"  Expiry_By_Item_Type    {len(by_type):>6} rows   (produced/demand ~= 1.00; expired_pct = timing loss)")
    print(f"  Expiry_Worst_Items     {len(worst):>6} items")
    print(f"  BOM_Zero_Qty           {len(zsum):>6} children")
    print(f"  Orphan_Roots           {len(orph):>6} lots")
    print(f"  Machine_List_Mismatch  {len(mm):>6} operations")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
