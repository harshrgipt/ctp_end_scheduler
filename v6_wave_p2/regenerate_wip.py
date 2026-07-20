#!/usr/bin/env python3
"""
Regenerate outputs2/WIP_simulation_May2026.csv with mpq_max drum splitting.
Each "WIP lot" is one MHE drum's worth (<= mpq_max), provided the item's
lot UOM matches mpq UOM. Otherwise a single aggregated row is emitted so
downstream Phase 5 consumption (which compares to lot_qty) still works.
"""
from __future__ import annotations
import pandas as pd
import numpy as np
import math
import pathlib
from collections import defaultdict

ROOT = pathlib.Path(__file__).resolve().parent
INPUTS = ROOT / "inputs"
OUTPUTS2 = ROOT / "outputs2"

PLAN_START = pd.Timestamp("2026-05-01 07:00:00")

FRC_TOTAL_MM = 52_614_000.0
INNER_LINER_MM = 25_290_000.0
SIDEWALL_MM = 19_882_000.0
TREAD_MM = 14_690_000.0
CARCASS_NOS = 3_000.0
GREEN_TYRE_NOS = 8_000.0

HOURS_OF_SUPPLY = {
    "MASTER COMPOUND": 36,
    "FINAL COMPOUND":  12,
    "Bead Bundle":     8,
    "Bead Apex":       8,
    "Cap Strip":       8,
    "Pre Cap Strip":   8,
    "Bead Wire":       48,
    "Apex":            8,
    "Ply":             8,
    "PRE CUT ROLL MATERIAL": 8,
    "CALANDARED ROLL": 8,
    "Steel Belt Edge Strip": 8,
    "Steel Belt":      8,
    "Rubberized Ply":  8,
    "Rubberized Steel Belt": 8,
}

FRC_PREFIXES = (
    "CPJ", "CAP", "BJNYL", "EHT", "UNIHT", "NYLRAD",
    "ECOPOLY", "NYLFLIPPER", "WPJ", "HTPOLY",
    "TLCHAFER", "HIRAD", "HT1330"
)


def is_frc(item):
    s = str(item).upper()
    return any(s.startswith(p) for p in FRC_PREFIXES)


def load_inputs():
    mpq = pd.read_csv(INPUTS / "mpq_v3.csv", dtype=str)
    lots = pd.read_csv(OUTPUTS2 / "phase2_lots_updated.csv", low_memory=False)
    aging = pd.read_csv(INPUTS / "aging_masterV4.csv", dtype=str)
    plan = pd.read_csv(INPUTS / "curing_schedule_may2026(in).csv")

    mpq_map = {}  # itype -> (mpq_max, mpq_uom)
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
    return mpq_map, lots, aging_map, plan


def get_aging(item, aging_map):
    if item in aging_map:
        mn, mx = aging_map[item]
        if mx <= 0 or mx > 4320:
            mx = 72.0
        if mn < 0:
            mn = 0.0
        return mn, mx
    return 0.0, 72.0


def split_into_drums(qty, mpq_max):
    if mpq_max is None or mpq_max <= 0:
        return [qty]
    N = max(1, int(math.ceil(qty / mpq_max)))
    # Sanity: cap at 5000 drums per item to avoid explosion when UOM mismatch
    # makes the divisor unrealistically tiny.
    if N > 5000:
        N = 5000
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


def build_item_pool(lots, plan):
    items = lots[["item_code", "item_type", "lot_uom"]].drop_duplicates()
    items = items.rename(columns={"item_code": "itemcode", "lot_uom": "uom"})
    if "skuCode" in plan.columns:
        gt_skus = pd.DataFrame({
            "itemcode": plan["skuCode"].astype(str).unique(),
            "item_type": "Green Tyres",
            "uom": "NOS",
        })
        items = pd.concat([items, gt_skus], ignore_index=True)
    items = items.drop_duplicates(subset=["itemcode"], keep="first").reset_index(drop=True)
    return items


def compute_per_item_qty(items, lots, plan):
    prod_qty = lots.groupby("item_code")["raw_demand"].sum().to_dict()
    plan_qty = {}
    if "skuCode" in plan.columns and "qty" in plan.columns:
        for _, r in plan.iterrows():
            sku = str(r["skuCode"]).strip()
            plan_qty[sku] = plan_qty.get(sku, 0.0) + float(r["qty"])

    qty_out = {}
    frc_items, inner_items, side_items, tread_items, carcass_items, gt_items = [], [], [], [], [], []
    other_by_type = defaultdict(list)

    for _, r in items.iterrows():
        item = str(r["itemcode"]).strip()
        itype = str(r["item_type"]).strip()
        if is_frc(item):
            frc_items.append(item); continue
        if itype == "Inner Liner":   inner_items.append(item)
        elif itype == "SideWall":    side_items.append(item)
        elif itype == "Tread":       tread_items.append(item)
        elif itype == "Carcass":     carcass_items.append(item)
        elif itype == "Green Tyres": gt_items.append(item)
        else:                        other_by_type[itype].append(item)

    def allocate_proportional(item_list, total, weight_map):
        weights = {it: max(0.0, float(weight_map.get(it, 0.0))) for it in item_list}
        s = sum(weights.values())
        if s <= 0:
            if not item_list:
                return
            per = total / len(item_list)
            for it in item_list:
                qty_out[it] = per
            return
        for it, w in weights.items():
            if w > 0:
                qty_out[it] = total * (w / s)

    allocate_proportional(frc_items, FRC_TOTAL_MM, prod_qty)
    allocate_proportional(inner_items, INNER_LINER_MM, prod_qty)
    allocate_proportional(side_items, SIDEWALL_MM, prod_qty)
    allocate_proportional(tread_items, TREAD_MM, prod_qty)
    allocate_proportional(carcass_items, CARCASS_NOS, prod_qty)
    allocate_proportional(gt_items, GREEN_TYRE_NOS, plan_qty)

    horizon_h = 31 * 24.0
    for itype, item_list in other_by_type.items():
        h = HOURS_OF_SUPPLY.get(itype)
        if h is None:
            continue
        for it in item_list:
            pq = float(prod_qty.get(it, 0.0))
            if pq > 0:
                qty_out[it] = pq * (h / horizon_h)
    return qty_out


def main():
    print("Regenerating WIP file with mpq_max drum splitting...")
    mpq_map, lots, aging_map, plan = load_inputs()
    items = build_item_pool(lots, plan)
    print(f"  Candidate items: {len(items):,}")

    per_item_qty = compute_per_item_qty(items, lots, plan)
    print(f"  Items with WIP qty: {len(per_item_qty):,}")

    itype_lookup = dict(zip(items["itemcode"], items["item_type"]))
    uom_lookup = dict(zip(items["itemcode"], items["uom"]))

    rows = []
    drum_counts = []
    skipped_mpq_uom = 0
    for item, qty in per_item_qty.items():
        if qty is None or qty <= 0:
            continue
        itype = itype_lookup.get(item, "")
        item_uom = (uom_lookup.get(item) or "NOS").strip().upper()
        mpq_max, mpq_uom = mpq_map.get(itype, (None, ""))
        # Only split by mpq_max if UOMs match. Otherwise leave as single row
        # so Phase 5 consumption (qty-vs-lot_qty in lot UOM) still works.
        if mpq_uom and mpq_uom != item_uom:
            mpq_max_use = None
            skipped_mpq_uom += 1
        else:
            mpq_max_use = mpq_max

        drums = split_into_drums(qty, mpq_max_use)
        N = len(drums)
        drum_counts.append(N)
        mn_age, mx_age = get_aging(item, aging_map)
        dates = stagger_dates(N, PLAN_START, mn_age, mx_age)
        for k, (dq, dt) in enumerate(zip(drums, dates), start=1):
            rows.append({
                "lot_id": f"WIP_{item}_{k:03d}",
                "itemcode": item,
                "productiondate": dt.strftime("%Y-%m-%d %H:%M:%S"),
                "availableinventory": round(dq, 2),
                "UOM": item_uom,
                "min_aging": round(mn_age, 1),
                "max_aging": round(mx_age, 1),
            })

    out = pd.DataFrame(rows, columns=[
        "lot_id", "itemcode", "productiondate",
        "availableinventory", "UOM", "min_aging", "max_aging"
    ])
    out_path = OUTPUTS2 / "WIP_simulation_May2026.csv"
    out.to_csv(out_path, index=False)
    print(f"  Wrote {out_path}")
    print(f"  Total drum rows: {len(out):,}")
    print(f"  Unique items: {out['itemcode'].nunique():,}")
    print(f"  Items where mpq UOM != item UOM (no split): {skipped_mpq_uom}")
    if drum_counts:
        print(f"  Drums/item: avg={np.mean(drum_counts):.2f}  max={max(drum_counts)}  median={int(np.median(drum_counts))}")
    print("\n  Totals by UOM:")
    print(out.groupby("UOM")["availableinventory"].agg(["sum", "count"]))


if __name__ == "__main__":
    main()
