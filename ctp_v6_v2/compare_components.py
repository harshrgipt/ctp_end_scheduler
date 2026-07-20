#!/usr/bin/env python3
"""compare_components.py -- per-item component over-age for two edge/schedule sets,
compared on the COMMON verified-item set (apples-to-apples), so a changed
validation-gate membership can't flatter or penalise the headline.

Usage: python compare_components.py <dirA> <dirB>
  each dir must contain phase3_dag_edges_updated.csv, phase5_schedule_updated.csv.
  phase2_lots_updated.csv + inputs/bom.csv are taken from the live tree (phase2 is
  upstream of the lever flags, identical across runs).
"""
import os, sys, pandas as pd, numpy as np
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
lots = pd.read_csv(os.path.join(HERE, "outputs2", "phase2_lots_updated.csv"))
bom = pd.read_csv(os.path.join(HERE, "inputs", "bom.csv"))
lot_qty = dict(zip(lots.lot_id, lots.lot_qty))
item_max = lots.groupby("item_code")["max_aging_h"].median().to_dict()
item_min = lots.groupby("item_code")["min_aging_h"].median().to_dict()
item_type = lots.groupby("item_code")["item_type"].first().to_dict()
bom["Parent"] = bom["Parent"].astype(str).str.strip()
bom["child"] = bom["child"].astype(str).str.strip()
bomsum = bom.groupby(["Parent", "child"])["child_quantity"].sum().to_dict()


def per_item(d):
    edges = pd.read_csv(os.path.join(d, "phase3_dag_edges_updated.csv"))
    p5 = pd.read_csv(os.path.join(d, "phase5_schedule_updated.csv"),
                     parse_dates=["scheduled_start", "scheduled_finish"])
    p5start = dict(zip(p5.lot_id, p5.scheduled_start))
    p5fin = dict(zip(p5.lot_id, p5.scheduled_finish))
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
    out = {}
    for X in sorted(set(list(supply) + list(demand))):
        S = sorted(supply[X], key=lambda t: t[0]); D = sorted(demand[X], key=lambda t: t[0])
        ts = sum(q for _, q, _ in S); td = sum(q for _, q, _ in D)
        if ts <= 0 or td <= 0:
            continue
        verified = abs(ts - td) / max(ts, td) <= 0.03
        mx = item_max.get(X, np.nan)
        si = 0; s_rem = S[0][1] if S else 0.0; over = 0.0
        for (dt, dq, C) in D:
            need = dq
            while need > 1e-6 and si < len(S):
                take = min(need, s_rem)
                age = (dt - S[si][0]).total_seconds() / 3600.0
                if age >= -1e-6 and not np.isnan(mx) and age > mx:
                    over += take
                need -= take; s_rem -= take
                if s_rem <= 1e-6:
                    si += 1; s_rem = S[si][1] if si < len(S) else 0.0
        out[X] = dict(over=over, demand=td, verified=verified, itype=item_type.get(X, "?"))
    return out


A = per_item(sys.argv[1]); B = per_item(sys.argv[2])
common = [x for x in A if x in B and A[x]["verified"] and B[x]["verified"]]
oa = sum(A[x]["over"] for x in common); da = sum(A[x]["demand"] for x in common)
ob = sum(B[x]["over"] for x in common); db = sum(B[x]["demand"] for x in common)
print(f"A = {sys.argv[1]}")
print(f"B = {sys.argv[2]}")
print(f"items verified in A: {sum(v['verified'] for v in A.values())}   "
      f"in B: {sum(v['verified'] for v in B.values())}   common-verified: {len(common)}")
print(f"COMMON-VERIFIED over-age  A: {oa:,.0f}/{da:,.0f} = {100*oa/da:.2f}%   "
      f"B: {ob:,.0f}/{db:,.0f} = {100*ob/db:.2f}%")
worse = sorted(((B[x]["over"]/max(B[x]["demand"],1) - A[x]["over"]/max(A[x]["demand"],1), x)
                for x in common), reverse=True)[:8]
print("\nbiggest per-item %over WORSENED (B-A) on common items:")
for delta, x in worse:
    print(f"  {item_type.get(x,'?'):18s} {str(x)[:22]:22s} "
          f"A={100*A[x]['over']/max(A[x]['demand'],1):5.1f}%  B={100*B[x]['over']/max(B[x]['demand'],1):5.1f}%  (+{100*delta:.1f})")
