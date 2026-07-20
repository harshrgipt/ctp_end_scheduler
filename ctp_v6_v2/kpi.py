"""kpi.py -- the full scoreboard the ask demands. Hides nothing."""
import sys, json
import pandas as pd, numpy as np
from collections import defaultdict
R = "outputs2/"
H0 = pd.Timestamp("2026-06-01 07:00")
TAG = sys.argv[1] if len(sys.argv) > 1 else "run"

sch = pd.read_csv(R + "phase5_schedule_updated.csv", parse_dates=["scheduled_start", "scheduled_finish"])
cure = pd.read_csv(R + "phase6_curing_revision_updated.csv", parse_dates=["startTime", "endTime"])
lots = pd.read_csv(R + "phase2_lots_updated.csv")
edges = pd.read_csv(R + "phase3_dag_edges_updated.csv")

K = {"tag": TAG}
# ---- makespan -------------------------------------------------------------
mk = (cure["endTime"].max() - H0).total_seconds() / 3600
K["makespan_d"] = round(mk / 24, 2)
# ---- % cured in 30 / 35 d --------------------------------------------------
q = pd.to_numeric(cure["qty"], errors="coerce").fillna(0)
tot = q.sum()
K["pct_30d"] = round(100 * q[cure["endTime"] <= H0 + pd.Timedelta(days=30)].sum() / tot, 2)
K["pct_35d"] = round(100 * q[cure["endTime"] <= H0 + pd.Timedelta(days=35)].sum() / tot, 2)
# ---- building peak & spread ------------------------------------------------
b = sch[sch["department"].astype(str).str.upper().str.contains("BUILD")].copy()
bl = b.groupby("machine")["duration_h"].sum()
K["bld_peak_h"] = round(bl.max(), 1)
K["bld_min_h"] = round(bl.min(), 1)
K["bld_spread_pts"] = round(100 * (bl.max() - bl.min()) / 720, 1)
K["bld_total_h"] = round(bl.sum(), 1)
# ---- changeovers (building) ------------------------------------------------
co = 0
for m, g in b.sort_values("scheduled_start").groupby("machine"):
    codes = g["item"].tolist()
    co += sum(1 for i in range(1, len(codes)) if codes[i] != codes[i - 1])
K["bld_changeovers"] = co
# machine-switches per item code (the time-phasing cost)
K["items_split_over_machines"] = int((b.groupby("item")["machine"].nunique() > 1).sum())
K["avg_machines_per_item"] = round(b.groupby("item")["machine"].nunique().mean(), 2)
# ---- lot-level aging: dead before first consumer ---------------------------
fin = dict(zip(sch["lot_id"], sch["scheduled_finish"]))
srt = dict(zip(sch["lot_id"], sch["scheduled_start"]))
maxage = dict(zip(lots["lot_id"], pd.to_numeric(lots["max_aging_h"], errors="coerce")))
first_cons = {}
for r in edges.itertuples():
    p, s = r.producer_lot, r.consumer_lot
    if s in srt:
        t = srt[s]
        if p not in first_cons or t < first_cons[p]:
            first_cons[p] = t
dead = n = 0
for l, f in fin.items():
    ma = maxage.get(l)
    if ma is None or pd.isna(ma) or ma <= 0:
        continue
    fc = first_cons.get(l)
    if fc is None:
        continue
    n += 1
    if fc > f + pd.Timedelta(hours=float(ma)):
        dead += 1
K["lots_dead_pct"] = round(100 * dead / n, 1) if n else 0.0
# ---- negative-gap edges (successor starts before predecessor finishes) ------
neg = 0
for r in edges.itertuples():
    p, s = r.producer_lot, r.consumer_lot
    if p in fin and s in srt and srt[s] < fin[p] - pd.Timedelta(seconds=1):
        neg += 1
K["negative_gap_edges"] = neg
# ---- incomplete material (a lot starting before ALL preds finished) ---------
K["lots_incomplete_material"] = int(len({r.consumer_lot for r in edges.itertuples()
    if r.producer_lot in fin and r.consumer_lot in srt
    and srt[r.consumer_lot] < fin[r.producer_lot] - pd.Timedelta(seconds=1)}))
# ---- press starvation ------------------------------------------------------
cure["pressNo"] = cure["pressNo"].astype(str)
rows = []
for p, g in cure.groupby("pressNo"):
    w = (g["endTime"] - g["startTime"]).dt.total_seconds().sum() / 3600
    sp = (g["endTime"].max() - H0).total_seconds() / 3600
    rows.append(sp - w)
sv = pd.Series(rows)
K["starve_median_h"] = round(sv.median(), 1)
K["starve_max_h"] = round(sv.max(), 1)
K["starve_over120_h"] = round(np.maximum(sv - 120, 0).sum(), 1)
K["presses_over_30d"] = int((cure.groupby("pressNo")["endTime"].max() > H0 + pd.Timedelta(days=30)).sum())
print(json.dumps(K, indent=1))
with open(f"kpi_{TAG}.json", "w") as fh:
    json.dump(K, fh, indent=1)
