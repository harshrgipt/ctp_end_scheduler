"""
verify_diag.py -- reproduce the parent's diagnosis table from REAL outputs.
Reads outputs2/. No invented numbers.
"""
import sys
import pandas as pd, numpy as np
from collections import defaultdict

R = "outputs2/"
H0 = pd.Timestamp("2026-06-01 07:00")

lots = pd.read_csv(R + "phase2_lots_updated.csv")
sch = pd.read_csv(R + "phase5_schedule_updated.csv",
                  parse_dates=["scheduled_start", "scheduled_finish"])
cure = pd.read_csv(R + "phase6_curing_revision_updated.csv",
                   parse_dates=["startTime", "endTime"])

bld = lots[lots["department"].astype(str).str.upper().str.contains("BUILD")].copy()
bld["last_need"] = pd.to_datetime(bld["last_need"], errors="coerce")
bld["dur"] = pd.to_numeric(bld["duration_hours"], errors="coerce").fillna(0.0)

# eligibility
def parse_m(x):
    if pd.isna(x): return []
    return [t.strip() for t in str(x).replace(";", ",").split(",") if t.strip()]
bld["elig"] = bld["machines"].map(parse_m)

# actual assignment from phase5
asg = sch[sch["department"].astype(str).str.upper().str.contains("BUILD")][
    ["lot_id", "machine", "scheduled_start", "scheduled_finish", "duration_h"]]
bld = bld.merge(asg, on="lot_id", how="left")
bld["machine"] = bld["machine"].astype(str)

print("=" * 78)
print("CLAIM 1: building demand per machine per WEEK, from last_need. cap 168 h/wk")
print("=" * 78)
bld["wk"] = ((bld["last_need"] - H0).dt.total_seconds() // (7 * 86400)).astype("Int64")
piv = bld.pivot_table(index="machine", columns="wk", values="dur", aggfunc="sum").fillna(0.0)
piv["TOTAL"] = piv.sum(axis=1)
piv = piv.sort_values("TOTAL", ascending=False)
over = 0
print(piv.round(1).to_string())
print()
for m, row in piv.iterrows():
    for w in [c for c in piv.columns if c != "TOTAL"]:
        if row[w] > 168.0:
            over += 1
            print(f"  OVER 168h: machine {m} week {w} = {row[w]:.1f} h")
print(f"  -> {over} over-capacity machine-weeks out of "
      f"{len(piv)*(len(piv.columns)-1)} machine-weeks")
print(f"  -> total building hours (by last_need) = {bld['dur'].sum():.1f} h "
      f"over {bld['machine'].nunique()} used machines")

print()
print("=" * 78)
print("CLAIM 2: press starvation / makespan equation")
print("=" * 78)
cure["pressNo"] = cure["pressNo"].astype(str)
rows = []
for p, g in cure.groupby("pressNo"):
    work = (g["endTime"] - g["startTime"]).dt.total_seconds().sum() / 3600
    span = (g["endTime"].max() - g["startTime"].min()).total_seconds() / 3600
    rows.append({"press": p, "work_h": work, "span_h": span, "starved_h": span - work,
                 "first": g["startTime"].min(), "last": g["endTime"].max()})
pr = pd.DataFrame(rows).sort_values("starved_h", ascending=False)
print(pr.head(8).round(1).to_string(index=False))
print(f"\n  press starvation: median {pr['starved_h'].median():.1f} h  "
      f"max {pr['starved_h'].max():.1f} h  "
      f"sum-over-120h-budget {np.maximum(pr['starved_h']-120,0).sum():.1f} h")
mk = (cure["endTime"].max() - H0).total_seconds() / 3600
print(f"  MAKESPAN {mk:.1f} h = {mk/24:.2f} d   (720 h + {mk-720:.1f} h)")

print()
print("=" * 78)
print("CLAIM 3: is the over-capacity work MOVEABLE? (routing eligibility)")
print("=" * 78)
bld["n_elig"] = bld["elig"].map(len)
sole = bld[bld["n_elig"] == 1]
print(f"  sole-eligible GT lots: {len(sole)}  hours {sole['dur'].sum():.1f}")
print("  sole-eligible hours by machine:")
se = sole.copy(); se["m1"] = se["elig"].map(lambda x: x[0])
print(se.groupby("m1")["dur"].agg(["sum", "count"]).round(1).to_string())
print(f"\n  eligibility histogram (lots / hours):")
print(bld.groupby("n_elig")["dur"].agg(["count", "sum"]).round(1).to_string())
