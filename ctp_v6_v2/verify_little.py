#!/usr/bin/env python3
"""verify_little.py -- settle the ONE contradiction in the diagnosis.

MEASURED age at the press ~45 h.  Little's Law then DEMANDS stock ~= 45 * 463 = 20,800.
The claim is that stock is only 3-14 h worth.  BOTH CANNOT BE TRUE.

The naive stock series goes to -33,146 because the press consumes 366,902 tyres while
building only makes ~333,000 -- 594 blocks are cured SHORT, from tyres that do not
exist.  Consuming phantom tyres corrupts the balance.  Here we consume ONLY what phase6
actually drew from the pool:  qty - kit_short_qty.
"""
from __future__ import annotations
import pathlib
import pandas as pd
import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "outputs2"
H = 3600.0

cur = pd.read_csv(OUT / "phase6_curing_revision_updated.csv",
                  parse_dates=["startTime", "endTime", "kit_ready", "kit_oldest"])
cur["qty"] = pd.to_numeric(cur["qty"], errors="coerce").fillna(0)
cur["kit_short_qty"] = pd.to_numeric(cur["kit_short_qty"], errors="coerce").fillna(0)
cur["drawn"] = cur["qty"] - cur["kit_short_qty"]

p5 = pd.read_csv(OUT / "phase5_schedule_updated.csv",
                 parse_dates=["scheduled_start", "scheduled_finish"])
lots = pd.read_csv(OUT / "phase2_lots_updated.csv", low_memory=False)
wr = pd.read_csv(OUT / "phase6_wip_reconciliation.csv")

BUILD = p5["department"].astype(str).str.upper().str.contains("BUILD|TBM", na=False)
gtl = p5[BUILD].copy()
lot_q = lots.set_index("lot_id")["lot_qty"].to_dict()
built = gtl.drop_duplicates("lot_id")
seed = float(pd.to_numeric(wr["f5_seeded"], errors="coerce").fillna(0).sum())
tot_built = sum(float(lot_q.get(l, 0)) for l in built["lot_id"])

print("=" * 74)
print("  MATERIAL BALANCE")
print("=" * 74)
print(f"  press plan wants        : {cur['qty'].sum():>12,.0f} tyres")
print(f"  building lots produce   : {tot_built:>12,.0f} tyres  ({built['lot_id'].nunique():,} lots)")
print(f"  opening WIP seeded      : {seed:>12,.0f} tyres")
print(f"  supply total            : {tot_built + seed:>12,.0f}")
print(f"  SHORT (cured from air)  : {cur['kit_short_qty'].sum():>12,.0f} tyres in "
      f"{(cur['kit_short_qty']>0).sum():,} blocks")
print(f"  actually drawn from pool: {cur['drawn'].sum():>12,.0f}")

print()
print("=" * 74)
print("  STOCK SERIES -- consuming ONLY what was actually drawn")
print("=" * 74)
ev = [(cur["startTime"].min() - pd.Timedelta(hours=2), seed)]
ev += [(f, float(lot_q.get(l, 0))) for l, f in zip(built["lot_id"], built["scheduled_finish"])]
ev += [(t, -float(q)) for t, q in zip(cur["startTime"], cur["drawn"])]
e = pd.DataFrame(ev, columns=["t", "dq"]).dropna().sort_values("t").reset_index(drop=True)
e["stock"] = e["dq"].cumsum()
# TIME-WEIGHTED average stock -- the only average Little's Law accepts
e["dt"] = e["t"].shift(-1).sub(e["t"]).dt.total_seconds().div(H).fillna(0)
tw = float((e["stock"] * e["dt"]).sum() / e["dt"].sum())
span_h = (cur["endTime"].max() - cur["startTime"].min()).total_seconds() / H
thru = cur["drawn"].sum() / span_h

print(f"  stock: min {e['stock'].min():>9,.0f}   median {e['stock'].median():>9,.0f}   "
      f"p90 {e['stock'].quantile(.9):>9,.0f}   max {e['stock'].max():>9,.0f}")
print(f"  TIME-WEIGHTED mean stock : {tw:,.0f} tyres")
print(f"  throughput (drawn/h)     : {thru:,.1f} tyres/h  over {span_h:.0f} h")
print(f"  LITTLE'S LAW residence   : {tw:,.0f} / {thru:,.1f} = {tw/thru:.1f} h")

g = cur[cur["green_age_h"].notna()]
wmean_old = float((g["green_age_h"] * g["drawn"]).sum() / g["drawn"].sum())
wmean_new = float((g["green_age_newest_h"] * g["drawn"]).sum() / g["drawn"].sum())
print(f"  MEASURED qty-wtd mean age (oldest-in-kit): {wmean_old:.1f} h")
print(f"  MEASURED qty-wtd mean age (newest-in-kit): {wmean_new:.1f} h")
print()
print(f"  >>> Little's Law says {tw/thru:.1f} h.  phase6's own stamp says {wmean_new:.1f} h.")
if abs(tw / thru - wmean_new) < 5:
    print("  >>> THEY AGREE. The age IS a real residence time and the stock IS that big.")
else:
    print("  >>> THEY DISAGREE. One of the two is measuring something it does not think "
          "it is.")

print()
print("=" * 74)
print("  WHY?  Reconcile by rebuilding phase6's FIFO pool independently")
print("=" * 74)
# Independent re-simulation of the per-SKU FIFO kit pool, from phase5 + the plan only.
# If MY pool reproduces phase6's green_age, phase6's stamp is trustworthy.
lot_sku = {}
lb = pd.read_csv(OUT / "phase2_lot_blocks_updated.csv.gz", low_memory=False)
for l, s in zip(lb["lot_id"], lb["sku"]):
    lot_sku.setdefault(l, s)
from collections import defaultdict, deque
pool = defaultdict(deque)
prod = []
for l, f in zip(built["lot_id"], built["scheduled_finish"]):
    s = lot_sku.get(l)
    if s is None or pd.isna(f):
        continue
    prod.append((f, s, float(lot_q.get(l, 0))))
prod.sort()
n_unmapped = built["lot_id"].nunique() - len({p[1] for p in prod} and [p for p in prod])
ages, wts = [], []
pi = 0
for _, r in cur.sort_values("startTime").iterrows():
    t, sku, need = r["startTime"], r["skuCode"], float(r["drawn"])
    while pi < len(prod) and prod[pi][0] <= t:
        f, s, q = prod[pi]
        pool[s].append([f, q])
        pi += 1
    while need > 0 and pool[sku]:
        f, q = pool[sku][0]
        take = min(q, need)
        ages.append((t - f).total_seconds() / H)
        wts.append(take)
        need -= take
        q -= take
        if q <= 1e-9:
            pool[sku].popleft()
        else:
            pool[sku][0][1] = q
ages = np.array(ages)
wts = np.array(wts)
o = np.argsort(ages)
cwt = np.cumsum(wts[o]) / wts.sum()
print(f"  independent FIFO re-sim: {wts.sum():,.0f} tyres matched")
print(f"    qty-wtd mean age   : {(ages*wts).sum()/wts.sum():.1f} h")
print(f"    qty-wtd median age : {ages[o][np.searchsorted(cwt, .5)]:.1f} h")
print(f"    over 24 h          : {100*wts[ages>24].sum()/wts.sum():.1f}%")
print("  (phase6 stamps green_age_h = start - OLDEST lot in the kit; this re-sim ages"
      " EVERY tyre individually, which is the physically correct measure.)")
