#!/usr/bin/env python3
"""
MRP-style cascading WIP regenerator for JK Tyre BTP V6_wave.

Pragmatic implementation:
  1. Load actual phase1 demand (per-item, per-block) — this already has the
     BOM-explosion done by phase1b with the BOM's "flat per-tyre" convention.
  2. Aggregate to per-item total demand.
  3. Apply per-SKU GT WIP first: reduce per-SKU effective tyres
     proportionally to GT WIP share. Re-scale all downstream demand.
  4. Cascade FC, IL, SW, Tread, Carcass WIP: each item's WIP "absorbs"
     some of its demand and propagates the absorbed fraction downward
     through the BOM tree.
  5. Allocate plant-anchored WIP totals proportional to cum demand at each
     item-type's net level.

Plant anchors (GROUND TRUTH):
  GT=8000 NOS, Carcass=3000 NOS, FC=463000 KG, IL=25.29M MM,
  SW=19.882M MM, Tread=14.69M MM, FRC=52.614M MM,
  MC=100x demand (min 1M KG/item) → effectively infinite,
  Bead/Apex/Ply/CapStrip/etc = 1 day of supply (24h/31days).

Output: outputs2/WIP_simulation_May2026.csv
        outputs2/wip_mrp_cascade_audit.csv
"""
from __future__ import annotations
import pandas as pd
import numpy as np
import math
import pathlib
from collections import defaultdict, deque

ROOT = pathlib.Path(__file__).resolve().parent
INPUTS = ROOT / "inputs"
OUTPUTS = ROOT / "outputs"
OUTPUTS2 = ROOT / "outputs2"
OUTPUTS2.mkdir(exist_ok=True)

PLAN_START = pd.Timestamp("2026-05-01 07:00:00")

# Plant-anchored WIP totals (GROUND TRUTH from user)
GT_TOTAL          = 8_000.0          # NOS
CARCASS_TOTAL     = 3_000.0          # NOS
FC_TOTAL_KG       = 463_000.0        # KG
INNER_LINER_MM    = 25_290_000.0     # MM
SIDEWALL_MM       = 19_882_000.0     # MM
TREAD_MM          = 14_690_000.0     # MM
FRC_TOTAL_MM      = 52_614_000.0     # MM
MC_INFINITE_FACTOR = 100.0
MC_MIN_PER_ITEM_KG = 1_000_000.0
OTHER_DAYS_OF_SUPPLY = 1.0
PLAN_DAYS = 31.0

FRC_PREFIXES = (
    "CPJ", "CAP", "BJNYL", "EHT", "UNIHT", "NYLRAD",
    "ECOPOLY", "NYLFLIPPER", "WPJ", "HTPOLY",
    "TLCHAFER", "HIRAD", "HT1330",
)

# Item-types that get 1-day-of-supply WIP
OTHER_TYPES_1DAY = {
    "Bead Bundle", "Bead Apex", "Bead Wire", "Bead wire",
    "Cap Strip", "Chaffer", "Apex", "Ply",
    "Steel Belt Edge Strip", "Steel Belt",
    "CALANDARED ROLL", "PRE CUT ROLL MATERIAL",
    "Pre Cap Strip",
    "Rubberized Ply", "Rubberized Steel Belt",
    "Sidewall Edge Strip",
}

DRUM_CAP_PER_ITEM = 50


def is_frc(item: str) -> bool:
    s = str(item).upper()
    return any(s.startswith(p) for p in FRC_PREFIXES)


def classify(item: str, itype_map: dict, sku_set: set) -> str:
    """Return canonical category for WIP allocation."""
    if is_frc(item):
        return "FRC"
    if item in sku_set:
        return "Green Tyres"
    t = itype_map.get(item, "")
    if t == "FINAL COMPOUND":  return "FINAL COMPOUND"
    if t == "MASTER COMPOUND": return "MASTER COMPOUND"
    if t == "Green Tyres":     return "GT Intermediate"
    if t == "Carcass":         return "Carcass"
    if t == "Inner Liner":     return "Inner Liner"
    if t == "SideWall":        return "SideWall"
    if t == "Tread":           return "Tread"
    if t in OTHER_TYPES_1DAY:  return t
    return t  # uncategorized → no WIP


# ---------------------- LOAD ----------------------
def load_data():
    plan = pd.read_csv(INPUTS / "curing_schedule_may2026(in).csv", encoding="latin-1")
    plan["qty"] = pd.to_numeric(plan["qty"], errors="coerce").fillna(0)
    per_sku_qty = plan.groupby("skuCode")["qty"].sum().to_dict()

    bom = pd.read_csv(INPUTS / "bom_updatedV7.csv", encoding="latin-1")
    for c in ("Super_parent", "Equipment", "Parent", "child", "child_Unit"):
        bom[c] = bom[c].astype(str).str.strip()
    bom["child_quantity"] = pd.to_numeric(bom["child_quantity"], errors="coerce").fillna(0.0)

    itype = pd.read_csv(INPUTS / "itemtype_master.csv", encoding="latin-1")
    itype["ItemCode"] = itype["ItemCode"].astype(str).str.strip()
    itype["ItemType"] = itype["ItemType"].astype(str).str.strip()
    itype_map = dict(zip(itype["ItemCode"], itype["ItemType"]))

    mga = pd.read_csv(OUTPUTS / "mg_assignment.csv")
    mga["sku"] = mga["sku"].astype(str).str.strip()
    mga["MG"] = mga["MG"].astype(str).str.strip()
    sku_to_mg = dict(zip(mga["sku"], mga["MG"]))

    mpq = pd.read_csv(INPUTS / "mpq_v3.csv", dtype=str)
    mpq_map = {}
    for _, r in mpq.iterrows():
        t = str(r["Item Type"]).strip()
        if not t:
            continue
        try:
            mx = float(r["Maximum Run Qty"])
        except Exception:
            mx = None
        uom = str(r.get("UOM", "")).strip().upper()
        mpq_map[t] = (mx, uom)

    aging = pd.read_csv(INPUTS / "aging_masterV4.csv", dtype=str)

    def to_hours(v, u):
        try:
            v = float(v)
        except Exception:
            return 0.0
        u = str(u or "").strip().upper()
        if u.startswith("DAY"):
            return v * 24.0
        if u.startswith("MIN"):
            return v / 60.0
        return v
    aging_map = {}
    for _, r in aging.iterrows():
        code = str(r["ItemCode"]).strip()
        aging_map[code] = (
            to_hours(r["MinAging"], r["MinAgingUnit"]),
            to_hours(r["MaxAging"], r["MaxAgingUnit"]),
        )

    lots = pd.read_csv(OUTPUTS2 / "phase2_lots_updated.csv", low_memory=False)
    phase1 = pd.read_csv(OUTPUTS2 / "phase1_demand_updated.csv.gz")
    phase1["item_code"] = phase1["item_code"].astype(str).str.strip()
    phase1["sku"] = phase1["sku"].astype(str).str.strip()

    return per_sku_qty, bom, itype_map, sku_to_mg, mpq_map, aging_map, lots, phase1


# ---------------------- BOM TREE (item-level) ----------------------
def build_global_bom_graph(bom: pd.DataFrame, sku_to_mg: dict, plan_skus: set):
    """Build a per-SKU (item -> children) graph at item granularity, restricted
    to MG-filtered BOM rows for each SKU. Returns merged parents/children dicts
    annotated with each parent's *total per-tyre child_qty across all SKUs*.

    For the cascading we need: which items consume which other items.
    Aggregate: per_tyre_via_edge[parent][child] = sum across SKUs of (sku_qty × child_qty).
    """
    parents_of = defaultdict(set)
    children_of = defaultdict(set)
    # contribution[parent][child] = sum across SKUs of (sku_plan_qty × child_qty)
    # = total raw consumption of `child` that flows through `parent`.
    contribution = defaultdict(lambda: defaultdict(float))

    # Plan qty per SKU
    plan_qty_per_sku = {s: 0.0 for s in plan_skus}

    bom_in_plan = bom[bom["Super_parent"].isin(plan_skus)]
    for sku, group in bom_in_plan.groupby("Super_parent"):
        mg = sku_to_mg.get(sku, "")
        if mg and mg != "UNASSIGNED":
            mask = (group["Equipment"] == mg) | (group["Equipment"] == "") | group["Equipment"].isna()
            sg = group[mask]
            if sg.empty:
                sg = group
        else:
            sg = group
        for _, r in sg.iterrows():
            par = r["Parent"]
            ch = r["child"]
            q = float(r["child_quantity"])
            if q == 0:
                continue
            parents_of[ch].add(par)
            children_of[par].add(ch)
            # contribution will be filled by caller using SKU qty
    # Build per-SKU edge list for proper cascade
    sku_edges = defaultdict(list)  # sku -> [(parent, child, child_qty)]
    for sku, group in bom_in_plan.groupby("Super_parent"):
        mg = sku_to_mg.get(sku, "")
        if mg and mg != "UNASSIGNED":
            mask = (group["Equipment"] == mg) | (group["Equipment"] == "") | group["Equipment"].isna()
            sg = group[mask]
            if sg.empty:
                sg = group
        else:
            sg = group
        for _, r in sg.iterrows():
            q = float(r["child_quantity"])
            if q == 0:
                continue
            sku_edges[sku].append((r["Parent"], r["child"], q))
    return parents_of, children_of, sku_edges


def topo_order(parents_of, children_of, sources):
    in_deg = {}
    nodes = set()
    for c, ps in parents_of.items():
        nodes.add(c)
        nodes.update(ps)
    for p, cs in children_of.items():
        nodes.add(p)
        nodes.update(cs)
    nodes.update(sources)
    for n in nodes:
        in_deg[n] = len(parents_of.get(n, ()))
    q = deque([n for n in nodes if in_deg[n] == 0])
    out = []
    while q:
        n = q.popleft()
        out.append(n)
        for ch in children_of.get(n, ()):
            in_deg[ch] -= 1
            if in_deg[ch] == 0:
                q.append(ch)
    # Append cycles (shouldn't exist)
    for n in nodes:
        if n not in out:
            out.append(n)
    return out


# ---------------------- CASCADE ----------------------
def compute_raw_demand(phase1: pd.DataFrame, per_sku_qty: dict):
    """Aggregate phase1 demand to per-item totals. This is the RAW (no-WIP)
    demand baseline. Also return per-SKU per-item demand for proportional
    GT WIP scaling."""
    per_item_total = phase1.groupby("item_code")["demand_qty"].sum().to_dict()
    per_sku_item = (phase1.groupby(["sku", "item_code"])["demand_qty"]
                    .sum().reset_index())
    return per_item_total, per_sku_item


def compute_per_item_demand_after_gt_wip(per_sku_item, per_sku_qty, gt_wip_by_sku):
    """Reduce per-item demand by per-SKU GT WIP ratio."""
    ratio = {}
    for sku, qty in per_sku_qty.items():
        wip = gt_wip_by_sku.get(sku, 0.0)
        if qty > 0:
            ratio[sku] = max(0.0, 1.0 - wip / qty)
        else:
            ratio[sku] = 0.0
    psi = per_sku_item.copy()
    psi["ratio"] = psi["sku"].map(ratio).fillna(1.0)
    psi["eff_qty"] = psi["demand_qty"] * psi["ratio"]
    per_item = psi.groupby("item_code")["eff_qty"].sum().to_dict()
    return per_item


def cascade_item_wip(per_item_demand: dict,
                     children_of: dict,
                     parents_of: dict,
                     itype_map: dict,
                     sku_set: set,
                     iters: int = 3):
    """Iteratively allocate per-item-type WIP and propagate cascade reductions
    through BOM tree.

    At each iteration:
      a) Compute WIP per item from plant-anchored totals proportional to
         current demand within each category.
      b) For each item (in topo order), compute its absorption_fraction:
            abs_f = wip[i] / demand[i] (if demand>0)
         and apply to all children consuming via parent i:
            demand_via_i_to_child = demand[child] × (fraction_from_i)
            new_demand[child] = sum_over_parents( old_demand_via_p × (1 - abs_f_p) )
         For simplicity, assume each item's demand splits proportionally to
         each parent's share of the item's total upstream contribution.
    """
    # We don't have per-edge contributions directly. Approximate: for each
    # child, distribute its demand uniformly across parents (or by parents'
    # demands as a proxy).
    cur = dict(per_item_demand)
    wip = {}
    # Topo
    topo = topo_order(parents_of, children_of, list(sku_set))

    for it_n in range(iters):
        # Allocate WIP
        wip = compute_wip_per_item(cur, itype_map, sku_set)
        # For each item in topo, propagate absorption to children.
        # We compute a per-item "effective demand" = max(0, demand - wip).
        # Then for each child, scale its demand by (sum_parent_eff / sum_parent_demand).
        eff = {i: max(0.0, cur[i] - wip.get(i, 0.0)) for i in cur}
        # Build parent_eff_ratio per child = sum_p eff[p] / sum_p demand[p]
        new_cur = dict(cur)
        for ch in cur:
            ps = parents_of.get(ch, ())
            if not ps:
                continue
            # Only consider parents that are themselves consumed downstream
            # (i.e., real BOM intermediate items)
            sum_dem = sum(cur.get(p, 0.0) for p in ps)
            if sum_dem <= 0:
                continue
            sum_eff = sum(eff.get(p, 0.0) for p in ps)
            ratio = sum_eff / sum_dem
            # Reduce this child's demand to reflect parents' WIP absorption
            new_cur[ch] = cur[ch] * ratio if ratio < 1 else cur[ch]
        cur = new_cur

    return cur, wip


def compute_wip_per_item(cum_demand, itype_map, sku_set):
    by_cat = defaultdict(list)
    for it in cum_demand:
        cat = classify(it, itype_map, sku_set)
        by_cat[cat].append(it)

    wip = {}

    def alloc(items, weights, total):
        ws = {i: max(0.0, float(weights.get(i, 0.0))) for i in items}
        s = sum(ws.values())
        if s <= 0 or not items:
            return
        for i, w in ws.items():
            if w > 0:
                wip[i] = total * (w / s)

    alloc(by_cat.get("Green Tyres", []), cum_demand, GT_TOTAL)
    alloc(by_cat.get("Carcass", []), cum_demand, CARCASS_TOTAL)
    alloc(by_cat.get("FINAL COMPOUND", []), cum_demand, FC_TOTAL_KG)
    alloc(by_cat.get("Inner Liner", []), cum_demand, INNER_LINER_MM)
    alloc(by_cat.get("SideWall", []), cum_demand, SIDEWALL_MM)
    alloc(by_cat.get("Tread", []), cum_demand, TREAD_MM)
    alloc(by_cat.get("FRC", []), cum_demand, FRC_TOTAL_MM)
    # MC: effectively infinite per item
    for it in by_cat.get("MASTER COMPOUND", []):
        d = cum_demand.get(it, 0.0)
        wip[it] = max(MC_MIN_PER_ITEM_KG, d * MC_INFINITE_FACTOR)
    # Other 1-day-of-supply
    for cat in OTHER_TYPES_1DAY:
        for it in by_cat.get(cat, []):
            d = cum_demand.get(it, 0.0)
            wip[it] = d * (OTHER_DAYS_OF_SUPPLY / PLAN_DAYS)
    return wip


# ---------------------- DRUM SPLIT / WRITE ----------------------
def get_aging(item, aging_map):
    if item in aging_map:
        mn, mx = aging_map[item]
        if mx <= 0 or mx > 4320:
            mx = 72.0
        if mn < 0:
            mn = 0.0
        return mn, mx
    return 0.0, 72.0


def split_into_drums(qty, mpq_max, drum_cap=DRUM_CAP_PER_ITEM):
    if mpq_max is None or mpq_max <= 0:
        return [qty]
    N = max(1, int(math.ceil(qty / mpq_max)))
    if N > drum_cap:
        N = drum_cap
    per = qty / N
    return [per] * N


def stagger_dates(N, plan_start, min_age_h, max_age_h):
    if N <= 0:
        return []
    oldest = plan_start - pd.Timedelta(hours=max(0.0, max_age_h - 6.0))
    newest = plan_start - pd.Timedelta(hours=max(0.0, min_age_h + 6.0))
    if N == 1:
        mid = oldest + (newest - oldest) / 2
        return [mid]
    out = []
    for k in range(N):
        frac = k / (N - 1)
        ts = oldest + (newest - oldest) * frac
        out.append(ts.round("min"))
    return out


def write_wip_file(wip_qty_by_item, itype_map, mpq_map, aging_map, lots,
                   per_sku_qty):
    uom_lookup = {}
    for _, r in lots[["item_code", "lot_uom"]].drop_duplicates().iterrows():
        uom_lookup[str(r["item_code"]).strip()] = str(r["lot_uom"]).strip().upper()
    for sku in per_sku_qty:
        uom_lookup.setdefault(sku, "NOS")

    rows = []
    drum_counts = []
    skipped_mpq_uom = 0
    for item, qty in wip_qty_by_item.items():
        if qty is None or qty <= 0:
            continue
        t = itype_map.get(item, "")
        if is_frc(item):
            default_uom = "MM"
        elif t in ("FINAL COMPOUND", "MASTER COMPOUND"):
            default_uom = "KG"
        elif t == "Green Tyres" or item in per_sku_qty:
            default_uom = "NOS"
        else:
            default_uom = "NOS"
        item_uom = (uom_lookup.get(item) or default_uom).upper()
        mpq_max, mpq_uom = mpq_map.get(t, (None, ""))
        if mpq_uom and mpq_uom != item_uom:
            mpq_max_use = None
            skipped_mpq_uom += 1
        else:
            mpq_max_use = mpq_max
        drums = split_into_drums(qty, mpq_max_use)
        N = len(drums)
        drum_counts.append(N)
        mn, mx = get_aging(item, aging_map)
        dates = stagger_dates(N, PLAN_START, mn, mx)
        for k, (dq, dt) in enumerate(zip(drums, dates), start=1):
            rows.append({
                "lot_id": f"WIP_{item}_{k:03d}",
                "itemcode": item,
                "productiondate": dt.strftime("%Y-%m-%d %H:%M:%S"),
                "availableinventory": round(dq, 2),
                "UOM": item_uom,
                "min_aging": round(mn, 1),
                "max_aging": round(mx, 1),
            })

    out = pd.DataFrame(rows, columns=[
        "lot_id", "itemcode", "productiondate",
        "availableinventory", "UOM", "min_aging", "max_aging"
    ])
    out_path = OUTPUTS2 / "WIP_simulation_May2026.csv"
    out.to_csv(out_path, index=False)
    print(f"  Wrote {out_path}: {len(out):,} drum rows, {out['itemcode'].nunique():,} unique items")
    print(f"  Items where mpq UOM != item UOM (no split): {skipped_mpq_uom}")
    if drum_counts:
        print(f"  Drums/item: avg={np.mean(drum_counts):.2f}  max={max(drum_counts)}  median={int(np.median(drum_counts))}")
    print("\n  Totals by UOM:")
    print(out.groupby("UOM")["availableinventory"].agg(["sum", "count"]))
    return out


# ---------------------- MAIN ----------------------
def main():
    print("== MRP cascading WIP regenerator ==")
    per_sku_qty, bom, itype_map, sku_to_mg, mpq_map, aging_map, lots, phase1 = load_data()
    sku_set = set(per_sku_qty.keys())
    print(f"  Plan SKUs: {len(per_sku_qty)}, total qty: {sum(per_sku_qty.values()):,.0f}")

    # Step 1: aggregate phase1 demand per item
    per_item_raw, per_sku_item = compute_raw_demand(phase1, per_sku_qty)
    fc_raw = sum(v for k, v in per_item_raw.items() if itype_map.get(k) == "FINAL COMPOUND")
    print(f"  Raw demand: {len(per_item_raw)} items, FC total = {fc_raw:,.0f} KG")

    total_gt = sum(per_sku_qty.values())
    gt_wip_by_sku = {sku: (qty / total_gt) * GT_TOTAL for sku, qty in per_sku_qty.items()}
    print(f"  GT WIP: {sum(gt_wip_by_sku.values()):,.0f} NOS across {len(gt_wip_by_sku)} SKUs")

    per_item_after_gt = compute_per_item_demand_after_gt_wip(per_sku_item, per_sku_qty, gt_wip_by_sku)
    fc_after_gt = sum(v for k, v in per_item_after_gt.items() if itype_map.get(k) == "FINAL COMPOUND")
    print(f"  After GT WIP: FC = {fc_after_gt:,.0f} KG")

    parents_of, children_of, _sku_edges = build_global_bom_graph(bom, sku_to_mg, sku_set)
    print(f"  BOM graph: {len(parents_of)} children w/ parents, {len(children_of)} parents")

    per_item_cascaded, wip = cascade_item_wip(
        per_item_after_gt, children_of, parents_of, itype_map, sku_set, iters=3
    )

    for sku, q in per_sku_qty.items():
        wip[sku] = gt_wip_by_sku.get(sku, 0.0)

    print("\n-- Per item-type stats (final cascade) --")
    by_type_demand = defaultdict(float)
    by_type_wip = defaultdict(float)
    by_type_items = defaultdict(int)
    for it, d in per_item_cascaded.items():
        cat = classify(it, itype_map, sku_set)
        by_type_demand[cat] += d
        by_type_items[cat] += 1
    by_type_demand["Green Tyres"] += sum(per_sku_qty.values())
    by_type_items["Green Tyres"] += len(per_sku_qty)
    for it, w in wip.items():
        cat = classify(it, itype_map, sku_set)
        by_type_wip[cat] += w

    report_rows = []
    raw_by_type = defaultdict(float)
    for it, d in per_item_raw.items():
        cat = classify(it, itype_map, sku_set)
        raw_by_type[cat] += d
    raw_by_type["Green Tyres"] += sum(per_sku_qty.values())

    for t in sorted(set(list(by_type_demand) + list(by_type_wip) + list(raw_by_type))):
        rd = raw_by_type.get(t, 0.0)
        d = by_type_demand.get(t, 0.0)
        w = by_type_wip.get(t, 0.0)
        net = max(0.0, d - w)
        report_rows.append({
            "item_type": t,
            "n_items": by_type_items.get(t, 0),
            "raw_demand": round(rd, 1),
            "cascaded_demand": round(d, 1),
            "wip_applied": round(w, 1),
            "net_production": round(net, 1),
            "wip_pct_of_cascaded": round(100 * w / d, 2) if d > 0 else None,
        })
    rdf = pd.DataFrame(report_rows).sort_values("cascaded_demand", ascending=False)
    print(rdf.to_string(index=False))
    rdf.to_csv(OUTPUTS2 / "wip_mrp_cascade_audit.csv", index=False)

    fc_d = by_type_demand.get("FINAL COMPOUND", 0.0)
    fc_w = by_type_wip.get("FINAL COMPOUND", 0.0)
    print(f"\n  FC: cascaded_demand={fc_d:,.0f} KG, WIP={fc_w:,.0f} KG, net={fc_d-fc_w:,.0f} KG")
    print(f"  Target: ~5.87M demand -> 463K WIP -> ~5.41M net")

    print("\n-- Writing WIP file --")
    write_wip_file(wip, itype_map, mpq_map, aging_map, lots, per_sku_qty)


if __name__ == "__main__":
    main()
emand={fc_d:,.0f} KG, WIP={fc_w:,.0f} KG, net={fc_d-fc_w:,.0f} KG")
    print(f"  Target: ~5.87M demand → 463K WIP → ~5.41M net")

    print("\n-- Writing WIP file --")
    write_wip_file(wip, itype_map, mpq_map, aging_map, lots, per_sku_qty)


if __name__ == "__main__":
    main()
