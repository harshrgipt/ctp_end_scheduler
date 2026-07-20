"""verify_diag2.py -- ACTUAL scheduled load vs last_need demand; starvation anatomy."""
import pandas as pd, numpy as np
from collections import defaultdict
R = "outputs2/"
H0 = pd.Timestamp("2026-06-01 07:00")

lots = pd.read_csv(R + "phase2_lots_updated.csv")
sch = pd.read_csv(R + "phase5_schedule_updated.csv",
                  parse_dates=["scheduled_start", "scheduled_finish"])
cure = pd.read_csv(R + "phase6_curing_revision_updated.csv",
                   parse_dates=["startTime", "endTime"])
b = sch[sch["department"].astype(str).str.upper().str.contains("BUILD")].copy()
b["machine"] = b["machine"].astype(str)

print("=" * 78)
print("A. ACTUAL SCHEDULED building hours per machine per week (where work REALLY ran)")
print("=" * 78)
b["wk"] = ((b["scheduled_start"] - H0).dt.total_seconds() // (7 * 86400)).astype(int)
p = b.pivot_table(index="machine", columns="wk", values="duration_h", aggfunc="sum").fillna(0)
p["TOT"] = p.sum(axis=1)
print(p.round(1).to_string())
print("\n  Last building finish per machine:")
lastf = b.groupby("machine")["scheduled_finish"].max()
firsts = b.groupby("machine")["scheduled_start"].min()
for m in sorted(p.index):
    span = (lastf[m] - firsts[m]).total_seconds() / 3600
    print(f"    {m}: first {firsts[m]}  last {lastf[m]}  span {span:.0f} h  "
          f"work {p.loc[m,'TOT']:.0f} h  IDLE-IN-SPAN {span-p.loc[m,'TOT']:.0f} h")

print()
print("=" * 78)
print("B. PRESS IDLE-GAP ANATOMY (gaps between consecutive cure jobs on a press)")
print("=" * 78)
cure["pressNo"] = cure["pressNo"].astype(str)
gaps = []
for pn, g in cure.sort_values("startTime").groupby("pressNo"):
    g = g.sort_values("startTime")
    prev_end = None
    for _, r in g.iterrows():
        if prev_end is not None and r["startTime"] > prev_end:
            gaps.append({"press": pn, "gap_h": (r["startTime"] - prev_end).total_seconds() / 3600,
                         "from": prev_end, "to": r["startTime"], "next_sku": r["skuCode"]})
        prev_end = max(prev_end, r["endTime"]) if prev_end is not None else r["endTime"]
G = pd.DataFrame(gaps)
print(f"  total idle gaps: {len(G)}   total idle hours: {G['gap_h'].sum():.1f}")
print(f"  gap size distribution:")
for lo, hi in [(0, 1), (1, 6), (6, 24), (24, 72), (72, 1e9)]:
    s = G[(G["gap_h"] >= lo) & (G["gap_h"] < hi)]
    print(f"    {lo:>3.0f}-{hi if hi<1e9 else 'inf':>4} h : {len(s):>4} gaps, {s['gap_h'].sum():>7.1f} h")
print("\n  TOP 12 single gaps:")
print(G.sort_values("gap_h", ascending=False).head(12).to_string(index=False))

print()
print("=" * 78)
print("C. THE BINDING PRESS 3613 -- what does its makespan consist of?")
print("=" * 78)
g = cure[cure["pressNo"] == "3613"].sort_values("startTime")
work = (g["endTime"] - g["startTime"]).dt.total_seconds().sum() / 3600
print(f"  work {work:.1f} h | first {g['startTime'].min()} | last {g['endTime'].max()}")
print(f"  makespan contribution = {(g['endTime'].max()-H0).total_seconds()/3600:.1f} h")
g3 = G[G["press"] == "3613"].sort_values("gap_h", ascending=False)
print(f"  its idle gaps ({len(g3)}), top 6:")
print(g3.head(6).to_string(index=False))

print()
print("=" * 78)
print("D. FLOOR IF STARVATION WERE ZERO: max press WORK hours")
print("=" * 78)
w = cure.groupby("pressNo").apply(
    lambda x: (x["endTime"] - x["startTime"]).dt.total_seconds().sum() / 3600,
    include_groups=False).sort_values(ascending=False)
print(w.head(8).round(1).to_string())
print(f"\n  MAX PRESS WORK = {w.max():.1f} h = {w.max()/24:.2f} d  <-- makespan floor if")
print(f"  starvation -> 0 AND press->SKU assignment unchanged.")
print(f"  n presses {cure['pressNo'].nunique()}, total press work {w.sum():.0f} h, "
      f"mean {w.mean():.1f} h")
print(f"  If press work were PERFECTLY balanced: {w.sum()/cure['pressNo'].nunique():.1f} h "
      f"= {w.sum()/cure['pressNo'].nunique()/24:.2f} d")
