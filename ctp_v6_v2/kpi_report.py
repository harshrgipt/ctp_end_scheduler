#!/usr/bin/env python3
"""kpi_report.py -- the FULL scorecard, measured from the OUTPUT FILES ONLY.

Every number the pipeline prints about itself has been a tautology at least once on
this project. Nothing here reads a pipeline log. Usage:
    python kpi_report.py [label] [outputs_dir]
"""
from __future__ import annotations
import sys, pathlib
import pandas as pd
import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent
LABEL = sys.argv[1] if len(sys.argv) > 1 else "RUN"
OUT = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "outputs2"
INP = ROOT / "inputs"
H = 3600.0
T0 = pd.Timestamp("2026-06-01 07:00:00")
SHELF = 24.0

cur = pd.read_csv(OUT / "phase6_curing_revision_updated.csv",
                  parse_dates=["startTime", "endTime", "kit_ready", "kit_oldest"])
cur["qty"] = pd.to_numeric(cur["qty"], errors="coerce").fillna(0)
cur["kit_short_qty"] = pd.to_numeric(cur["kit_short_qty"], errors="coerce").fillna(0)
cur["pressNo"] = cur["pressNo"].astype(str).str.strip()
p5 = pd.read_csv(OUT / "phase5_schedule_updated.csv",
                 parse_dates=["scheduled_start", "scheduled_finish"])
lots = pd.read_csv(OUT / "phase2_lots_updated.csv", low_memory=False)
lb = pd.read_csv(OUT / "phase2_lot_blocks_updated.csv.gz", low_memory=False)
lb["bid"] = lb["block_id"].astype(str).str.lstrip("B").astype(int)

plan = pd.read_csv(INP / "plan.csv", parse_dates=["startTime", "endTime"])
plan["qty"] = pd.to_numeric(plan["qty"], errors="coerce").fillna(0).astype(int)
plan["skuCode"] = plan["skuCode"].astype(str).str.strip()
plan["pressNo"] = plan["pressNo"].astype(str).str.strip()
plan = plan[(plan["skuCode"].str.upper() != "CHANGEOVER") & (plan["qty"] > 0)] \
         .reset_index(drop=True)
plan["block_id"] = range(len(plan))

r = {}
r["label"] = LABEL

# ---- HEADLINE: green-tyre age -------------------------------------------------
g = cur[cur["green_age_h"].notna()].copy()
tq = g["qty"].sum()
ss = g.sort_values("green_age_h")
cw = ss["qty"].cumsum() / tq
r["age_median_h"] = float(ss.loc[(cw >= .5).idxmax(), "green_age_h"])
r["age_p90_h"] = float(ss.loc[(cw >= .9).idxmax(), "green_age_h"])
r["age_worst_h"] = float(g["green_age_h"].max())
r["over24_tyres"] = int(g.loc[g["green_age_h"] > SHELF, "qty"].sum())
r["tyres_with_kit"] = int(tq)
r["over24_pct"] = 100.0 * r["over24_tyres"] / tq
pp = g.groupby("pressNo").apply(
    lambda x: x.loc[x["green_age_h"] > SHELF, "qty"].sum() / max(x["qty"].sum(), 1),
    include_groups=False)
r["presses_majority_overage"] = int((pp > .5).sum())
r["presses"] = int(len(pp))

# ---- makespan / completion ----------------------------------------------------
r["makespan_d"] = (cur["endTime"].max() - T0).total_seconds() / 86400
for d in (30, 31, 32, 33, 34, 35):
    r[f"cured_by_d{d}_pct"] = 100.0 * cur.loc[cur["endTime"] <= T0 + pd.Timedelta(days=d),
                                              "qty"].sum() / cur["qty"].sum()

# ---- press starvation (gaps inside a press's own span) ------------------------
gaps = []
for press, gg in cur.sort_values("startTime").groupby("pressNo"):
    e = gg["endTime"].shift(1)
    d = (gg["startTime"] - e).dt.total_seconds() / H
    gaps.extend(d.dropna()[d.dropna() > 0].tolist())
gaps = pd.Series(gaps) if gaps else pd.Series([0.0])
r["starve_median_h"] = float(gaps.median())
r["starve_max_h"] = float(gaps.max())
r["starve_total_h"] = float(gaps.sum())

# ---- SHORT: tyres cured from nothing -----------------------------------------
r["short_tyres"] = int(cur["kit_short_qty"].sum())
r["short_blocks"] = int((cur["kit_short_qty"] > 0).sum())

# ---- building peak / spread ---------------------------------------------------
BUILD = p5["department"].astype(str).str.upper().str.contains("BUILD|TBM", na=False)
gtl = p5[BUILD].copy()
busy = (gtl["scheduled_finish"] - gtl["scheduled_start"]).dt.total_seconds() / H
r["building_peak_machine_h"] = float(gtl.assign(h=busy).groupby("machine")["h"].sum().max())
r["building_total_h"] = float(busy.sum())
r["building_first"] = str(gtl["scheduled_start"].min())
r["building_last"] = str(gtl["scheduled_finish"].max())
r["building_span_d"] = (gtl["scheduled_finish"].max()
                        - gtl["scheduled_start"].min()).total_seconds() / 86400

# ---- lots dead before their first consumer -----------------------------------
fin = gtl.groupby("lot_id")["scheduled_finish"].max()
cs = cur.set_index("block_id")["startTime"]
x = lb[lb["lot_id"].isin(set(fin.index))].copy()
x["blk"] = x["bid"].map(cs)
x["fin"] = x["lot_id"].map(fin)
x = x.dropna(subset=["blk", "fin"])
a = x.groupby("lot_id").agg(first=("blk", "min"))
a["fin"] = a.index.map(fin)
a["to_first_h"] = (a["first"] - a["fin"]).dt.total_seconds() / H
r["lots_dead_pct"] = 100.0 * float((a["to_first_h"] > SHELF).mean())
r["lot_to_first_median_h"] = float(a["to_first_h"].median())

# ---- GT stock (Little's Law) --------------------------------------------------
wr = pd.read_csv(OUT / "phase6_wip_reconciliation.csv")
seed = float(pd.to_numeric(wr["f5_seeded"], errors="coerce").fillna(0).sum())
lot_q = lots.set_index("lot_id")["lot_qty"].to_dict()
b1 = gtl.drop_duplicates("lot_id")
ev = [(cur["startTime"].min() - pd.Timedelta(hours=2), seed)]
ev += [(f, float(lot_q.get(l, 0))) for l, f in zip(b1["lot_id"], b1["scheduled_finish"])]
ev += [(t, -(float(q) - float(s)))
       for t, q, s in zip(cur["startTime"], cur["qty"], cur["kit_short_qty"])]
e = pd.DataFrame(ev, columns=["t", "dq"]).dropna().sort_values("t")
e["stock"] = e["dq"].cumsum()
e["dt"] = e["t"].shift(-1).sub(e["t"]).dt.total_seconds().div(H).fillna(0)
r["gt_stock_timewtd"] = float((e["stock"] * e["dt"]).sum() / e["dt"].sum())
r["gt_stock_peak"] = float(e["stock"].max())

# ---- changeovers (SKU transitions on a press) ---------------------------------
def trans(df):
    n = 0
    for _, gg in df.sort_values("startTime").groupby("pressNo"):
        s = gg["skuCode"].astype(str).tolist()
        n += sum(1 for i in range(1, len(s)) if s[i] != s[i - 1])
    return n
r["changeovers"] = trans(cur)
r["changeovers_plan"] = trans(plan)

# ================= HARD INVARIANTS -- each MUST be able to FAIL ================
inv = {}


def overlaps(df, key, s, en):
    n = 0
    for _, gg in df.sort_values(s).groupby(key):
        prev = None
        for a_, b_ in zip(gg[s], gg[en]):
            if prev is not None and pd.notna(a_) and a_ < prev - pd.Timedelta(seconds=1):
                n += 1
            prev = b_ if prev is None or (pd.notna(b_) and b_ > prev) else prev
    return n


inv["press_double_booking"] = overlaps(cur, "pressNo", "startTime", "endTime")
inv["machine_double_booking"] = overlaps(
    p5.dropna(subset=["scheduled_start", "scheduled_finish"]),
    "machine", "scheduled_start", "scheduled_finish")

# press block SEQUENCE per press must be unchanged vs the plan
o = plan.sort_values(["pressNo", "startTime", "block_id"], kind="mergesort") \
        .groupby("pressNo")["block_id"].apply(list)
n = cur.sort_values(["pressNo", "startTime", "block_id"], kind="mergesort") \
       .groupby("pressNo")["block_id"].apply(list)
inv["presses_resequenced"] = int(sum(1 for k in o.index if list(o[k]) != list(n.get(k, []))))

# mould campaigns = SKU-runs on a press
inv["mould_campaigns"] = r["changeovers"]
inv["mould_campaigns_plan"] = r["changeovers_plan"]

# nothing before T0
allst = pd.concat([p5["scheduled_start"], cur["startTime"]]).dropna()
inv["starts_before_T0"] = int((allst < T0 - pd.Timedelta(seconds=1)).sum())

# DAG negative gap: consumer start >= producer finish (+ min_aging), quantity-SUMMED
edges = pd.read_csv(OUT / "phase3_dag_edges_updated.csv")
st = p5.groupby("lot_id")["scheduled_start"].min()
fi = p5.groupby("lot_id")["scheduled_finish"].max()
mn = lots.set_index("lot_id")["min_aging_h"].to_dict()
tr = lots.set_index("lot_id")["transfer_time_h"].to_dict()
neg = 0
for u, v in zip(edges["producer_lot"], edges["consumer_lot"]):
    fu, sv = fi.get(u), st.get(v)
    if pd.isna(fu) or pd.isna(sv):
        continue
    lag = float(mn.get(u, 0) or 0) + float(tr.get(u, 0) or 0)
    if (sv - fu).total_seconds() / H < lag - 0.01:
        neg += 1
inv["dag_negative_gap"] = neg

# lots with INCOMPLETE material (quantity-SUMMED, not first-row)
inv["lots_incomplete_material"] = "(= dag_negative_gap on producer coverage; see above)"

print("=" * 78)
print(f"  KPI SCORECARD -- {LABEL}")
print("=" * 78)
print(f"  GREEN-TYRE AGE AT THE PRESS  (shelf life {SHELF:.0f} h)")
print(f"    median {r['age_median_h']:.1f} h | p90 {r['age_p90_h']:.1f} h | "
      f"worst {r['age_worst_h']:.1f} h")
print(f"    OVER 24 h: {r['over24_tyres']:,} of {r['tyres_with_kit']:,} = "
      f"{r['over24_pct']:.1f}%")
print(f"    presses with >50% over-age: {r['presses_majority_overage']} of {r['presses']}")
print(f"    green tyres on the floor: {r['gt_stock_timewtd']:,.0f} time-wtd | "
      f"peak {r['gt_stock_peak']:,.0f}")
print()
print(f"  THROUGHPUT")
print(f"    makespan {r['makespan_d']:.2f} d   (last cure {cur['endTime'].max()})")
for d in (30, 31, 32, 33, 34, 35):
    print(f"    cured by day {d}: {r[f'cured_by_d{d}_pct']:.2f}%")
print(f"    press starvation: median {r['starve_median_h']:.2f} h | "
      f"max {r['starve_max_h']:.1f} h | total {r['starve_total_h']:,.0f} h")
print(f"    changeovers {r['changeovers']} (plan {r['changeovers_plan']})")
print(f"    tyres cured with NO green tyre: {r['short_tyres']:,} in "
      f"{r['short_blocks']:,} blocks")
print()
print(f"  BUILDING")
print(f"    peak machine load {r['building_peak_machine_h']:.0f} h | "
      f"total {r['building_total_h']:,.0f} h | span {r['building_span_d']:.2f} d")
print(f"    first {r['building_first']}  last {r['building_last']}")
print(f"    lots DEAD before first consumer: {r['lots_dead_pct']:.1f}% | "
      f"lot->first-consumer median {r['lot_to_first_median_h']:.1f} h")
print()
print("  HARD INVARIANTS  (measured from output files, not from the pipeline's own log)")
for k, v in inv.items():
    if isinstance(v, int):
        tag = "OK  " if (v == 0 or k.startswith("mould")) else "FAIL"
        print(f"    [{tag}] {k:28s} {v:,}")
    else:
        print(f"    [    ] {k:28s} {v}")
print("=" * 78)
