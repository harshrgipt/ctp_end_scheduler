#!/usr/bin/env python3
"""measure_levers.py -- one-shot measurement of every lever accept-criterion.

Reads outputs2/ (current run) and prints the exact numbers the lever task needs:
  green over-24h / over-48h / median, phantom (cured-from-nothing), component FEFO
  over-age, precedence-audit negative-gap + press double-book (from the run log),
  and makespan.

Usage:  python measure_levers.py [run_log_path]
"""
import os, sys, re, pandas as pd, numpy as np
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
O = os.path.join(HERE, "outputs2") + os.sep
import yaml
_cfg = yaml.safe_load(open(os.path.join(HERE, "config.yaml"), encoding="utf-8"))
GT_SHELF_H = (float(_cfg.get("green_tyre_max_age_h", 24) or 24)
              if _cfg.get("green_tyre_age_override_master")
              and float(_cfg.get("green_tyre_max_age_h", 0) or 0) > 0 else 24.0)

# ---- PART 1: green tyre from phase6 pool ----
p6 = pd.read_csv(O + "phase6_curing_revision_updated.csv", parse_dates=["startTime", "endTime"])
g = p6[p6.green_age_h.notna()].copy()
g["age"] = pd.to_numeric(g.green_age_h, errors="coerce")
gg = g[g.age.notna()]
tot = gg.qty.sum()
o24 = gg.loc[gg.age > GT_SHELF_H, "qty"].sum()
o48 = gg.loc[gg.age > 48, "qty"].sum()
noage = p6[(p6.green_age_h.isna()) & (p6.qty > 0)]

# makespan from phase6 press schedule
mk_start = p6.startTime.min()
mk_end = p6.endTime.max()
mk_days = (mk_end - mk_start).total_seconds() / 86400.0

# ---- PART 2: component FEFO (same logic as aging_audit_fefo.py) ----
edges = pd.read_csv(O + "phase3_dag_edges_updated.csv")
lots = pd.read_csv(O + "phase2_lots_updated.csv")
p5 = pd.read_csv(O + "phase5_schedule_updated.csv", parse_dates=["scheduled_start", "scheduled_finish"])
bom = pd.read_csv(os.path.join(HERE, "inputs", "bom.csv"))
p5start = dict(zip(p5.lot_id, p5.scheduled_start))
p5fin = dict(zip(p5.lot_id, p5.scheduled_finish))
lot_qty = dict(zip(lots.lot_id, lots.lot_qty))
item_max = lots.groupby("item_code")["max_aging_h"].median().to_dict()
item_min = lots.groupby("item_code")["min_aging_h"].median().to_dict()
item_type = lots.groupby("item_code")["item_type"].first().to_dict()
bom["Parent"] = bom["Parent"].astype(str).str.strip()
bom["child"] = bom["child"].astype(str).str.strip()
bomsum = bom.groupby(["Parent", "child"])["child_quantity"].sum().to_dict()

supply = defaultdict(list)
for P, X in edges[["producer_lot", "producer_item"]].drop_duplicates().itertuples(index=False):
    f = p5fin.get(P)
    if f is not None and pd.notna(f) and P in lot_qty:
        supply[X].append((f, float(lot_qty[P]), P))
demand = defaultdict(list)
for C, Y, X in edges[["consumer_lot", "consumer_item", "producer_item"]].drop_duplicates().itertuples(index=False):
    s = p5start.get(C)
    if s is None or pd.isna(s) or C not in lot_qty:
        continue
    cq = bomsum.get((str(Y).strip(), str(X).strip()))
    if cq is None or cq <= 0:
        continue
    demand[X].append((s, float(lot_qty[C]) * float(cq), C))

tot_over = tot_dem = 0.0
for X in sorted(set(list(supply) + list(demand))):
    S = sorted(supply[X], key=lambda t: t[0]); D = sorted(demand[X], key=lambda t: t[0])
    ts = sum(q for _, q, _ in S); td = sum(q for _, q, _ in D)
    if ts <= 0 or td <= 0:
        continue
    if abs(ts - td) / max(ts, td) > 0.03:      # validation gate
        continue
    mx = item_max.get(X, np.nan); mn = item_min.get(X, 0.0)
    tot_dem += td                              # full verified demand (matches official audit)
    si = 0; s_rem = S[0][1] if S else 0.0
    for (dt, dq, C) in D:
        need = dq
        while need > 1e-6 and si < len(S):
            sf = S[si][0]; take = min(need, s_rem)
            age = (dt - sf).total_seconds() / 3600.0
            if age >= -1e-6 and not np.isnan(mx) and age > mx:
                tot_over += take
            need -= take; s_rem -= take
            if s_rem <= 1e-6:
                si += 1; s_rem = S[si][1] if si < len(S) else 0.0

# ---- invariants from the run log (last occurrence = final pass) ----
neg_gap = dbl_book = "?"
if len(sys.argv) > 1 and os.path.exists(sys.argv[1]):
    txt = open(sys.argv[1], encoding="utf-8", errors="ignore").read()
    m = re.findall(r"PRECEDENCE AUDIT.*?negative-gap (\d+)", txt)
    if m:
        neg_gap = m[-1]
    m = re.findall(r"press double-bookings\s*:\s*(\d+)", txt)
    if m:
        dbl_book = m[-1]

print("=" * 70)
print("LEVER MEASUREMENT")
print("=" * 70)
print(f"  GREEN over-{GT_SHELF_H:.0f}h : {o24:,.0f} = {100*o24/tot:.2f}%   (median {gg.age.median():.1f}h)")
print(f"  GREEN over-48h : {o48:,.0f} = {100*o48/tot:.2f}%")
print(f"  PHANTOM (cured-from-nothing): {len(noage):,} blocks / {noage.qty.sum():,.0f} tyres")
print(f"  COMPONENT FEFO over-age     : {tot_over:,.0f} = {100*tot_over/tot_dem:.2f}%  (of {tot_dem:,.0f})")
print(f"  MAKESPAN : {mk_start} -> {mk_end}  = {mk_days:.2f} d")
print(f"  INVARIANTS (from log): negative-gap={neg_gap}  press double-book={dbl_book}")
print("=" * 70)
