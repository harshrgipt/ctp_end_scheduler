#!/usr/bin/env python3
"""
phase3_resolve_lot_blocks.py — Resolve EXACT (lot, block, sku) mapping
by replaying Phase 2's lot-claim logic against the demand file.

WHY THIS EXISTS
  Phase 2's phase2_lots.csv only stores per-lot summaries (n_blocks, n_skus,
  first_need, last_need) — it does NOT preserve which exact blocks/SKUs each
  lot served. Phase 3 (DAG construction) needs that exact mapping to build
  precise edges. Approximating via "any demand row whose need_by falls in
  [first_need, last_need]" is wrong because a row may overlap multiple lots'
  windows — only ONE actually served it (whichever wasn't full at that time).

ALGORITHM (replay Phase 2 claim, exact)
  For each item:
    Sort demand rows by need_by ascending
    Sort lots by first_need ascending
    Walk demand sequentially; for each row r:
        Find the lot L such that
            L.first_need ≤ r.need_by ≤ L.last_need
        Assign r to L (record lot_id, block_id, sku, qty)
    A lot's set-of-skus is the union of skus from all its assigned demand rows.

OUTPUTS
  outputs2/phase3_lot_blocks.csv  — exact (lot_id, block_id, sku, item_code,
                                    need_by, demand_qty) mapping
  outputs2/phase3_lot_to_skus.csv — derived (lot_id, sku, n_blocks)
"""
from __future__ import annotations
import sys, pathlib, tempfile, shutil
import pandas as pd
import numpy as np
from collections import defaultdict

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUTPUTS = ROOT/"outputs"
OUTPUTS.mkdir(exist_ok=True)

STAGE = pathlib.Path("/tmp/v5_outputs")
STAGE.mkdir(exist_ok=True)


def _load_demand():
    for cand in (STAGE/"phase1_demand.csv",
                 OUTPUTS/"phase1_demand.csv",
                 OUTPUTS/"phase1_demand.csv.gz"):
        if cand.exists():
            try:
                d = pd.read_csv(cand, low_memory=False)
                print(f"  loaded demand from {cand.name}  rows={len(d):,}", flush=True)
                return d
            except Exception as e:
                print(f"  failed {cand}: {e}")
    raise FileNotFoundError("no usable phase1_demand.csv found")


def _load_lots():
    for cand in (OUTPUTS/"phase2_lots.csv", OUTPUTS/"phase2_lots.csv.gz"):
        if cand.exists():
            d = pd.read_csv(cand, low_memory=False)
            print(f"  loaded lots from {cand.name}  rows={len(d):,}", flush=True)
            return d
    raise FileNotFoundError("no phase2_lots.csv")


def main():
    print("\n" + "=" * 65)
    print("  Phase 3 helper — resolve EXACT lot ↔ block ↔ sku mapping")
    print("=" * 65)

    demand = _load_demand()
    lots   = _load_lots()

    # Prep types
    demand["need_by"] = pd.to_datetime(demand["need_by"], errors="coerce")
    demand["sku"]     = demand["sku"].astype(str).str.strip()
    demand            = demand.dropna(subset=["need_by"]).copy()
    lots["first_need"] = pd.to_datetime(lots["first_need"])
    lots["last_need"]  = pd.to_datetime(lots["last_need"])

    # Replay claim per item
    rows = []
    matched = 0
    unmatched = 0

    items = demand["item_code"].unique()
    print(f"\n  Replaying claim for {len(items):,} items…", flush=True)

    # Group demand by item once
    demand_grp = demand.groupby("item_code")
    lots_grp   = {item: g for item, g in lots.groupby("item_code")}

    for k, item in enumerate(items):
        if k % 100 == 0 and k > 0:
            print(f"    {k:,}/{len(items):,} items processed, {matched:,} matched", flush=True)
        try:
            item_demand = demand_grp.get_group(item)
        except KeyError:
            continue
        if item not in lots_grp:
            unmatched += len(item_demand); continue
        item_lots = lots_grp[item].sort_values("first_need").reset_index(drop=True)

        # Extract arrays
        item_demand = item_demand.sort_values("need_by")
        d_t   = item_demand["need_by"].values.astype("datetime64[ns]")
        d_sku = item_demand["sku"].values
        d_blk = item_demand["block_id"].values if "block_id" in item_demand.columns else np.array([""]*len(d_t))
        d_qty = item_demand["demand_qty"].values

        f_arr = item_lots["first_need"].values.astype("datetime64[ns]")
        l_arr = item_lots["last_need"].values.astype("datetime64[ns]")
        lid_arr = item_lots["lot_id"].values
        N = len(item_lots)

        # Two-pointer walk
        j = 0
        for i in range(len(d_t)):
            t = d_t[i]
            while j < N and l_arr[j] < t:
                j += 1
            if j >= N:
                unmatched += 1; continue
            if f_arr[j] <= t:
                rows.append((lid_arr[j], item, d_sku[i], d_blk[i], d_t[i], d_qty[i]))
                matched += 1
            else:
                unmatched += 1

    print(f"  Matched   demand rows: {matched:,}", flush=True)
    print(f"  Unmatched demand rows: {unmatched:,}", flush=True)
    print(f"  Total mappings:        {len(rows):,}")

    df = pd.DataFrame(rows, columns=["lot_id","item_code","sku","block_id","need_by","demand_qty"])
    n_lots_with_sku = df["lot_id"].nunique()
    print(f"  Distinct lots with ≥1 SKU: {n_lots_with_sku:,} / {len(lots):,} "
          f"({n_lots_with_sku/len(lots)*100:.1f}%)")

    # Derived: lot -> skus_served set
    lot_to_skus = df.groupby("lot_id").agg(
        n_blocks=("block_id","nunique"),
        n_skus=("sku","nunique"),
        skus_set=("sku", lambda s: ", ".join(sorted(set(s))))
    ).reset_index()
    print(f"  Avg SKUs per matched lot:  {lot_to_skus['n_skus'].mean():.2f}")
    print(f"  Avg blocks per matched lot: {lot_to_skus['n_blocks'].mean():.2f}")

    # Write to /tmp first (avoid OneDrive throttle) then mirror to outputs2
    blocks_tmp = STAGE/"phase3_lot_blocks.csv"
    skus_tmp   = STAGE/"phase3_lot_to_skus.csv"
    df.to_csv(blocks_tmp, index=False)
    lot_to_skus.to_csv(skus_tmp, index=False)
    print(f"\n[OK] /tmp: {blocks_tmp}")
    print(f"     /tmp: {skus_tmp}")

    # Mirror smaller skus file to OneDrive (blocks is big — keep gzip there)
    try:
        shutil.copy(str(skus_tmp), str(OUTPUTS/"phase3_lot_to_skus.csv"))
        df.to_csv(STAGE/"phase3_lot_blocks.csv.gz", index=False, compression="gzip")
        shutil.copy(str(STAGE/"phase3_lot_blocks.csv.gz"),
                    str(OUTPUTS/"phase3_lot_blocks.csv.gz"))
        print(f"     OneDrive: outputs2/phase3_lot_to_skus.csv + .csv.gz")
    except Exception as e:
        print(f"     OneDrive mirror skipped: {e}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
