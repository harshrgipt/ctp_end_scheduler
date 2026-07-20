"""moveable.py -- Q2: is the over-capacity work legally moveable to an idle machine?"""
import pandas as pd, numpy as np
from collections import defaultdict
R = "outputs2/"
H0 = pd.Timestamp("2026-06-01 07:00")
dbg = pd.read_csv(R + "building_debug.csv", parse_dates=["earliest", "due", "start"])
lots = pd.read_csv(R + "phase2_lots_updated.csv")
dur = dict(zip(lots["lot_id"], pd.to_numeric(lots["duration_hours"], errors="coerce").fillna(0)))
def parse_m(x):
    if pd.isna(x): return []
    return [t.strip() for t in str(x).replace(";", ",").split(",") if t.strip()]
elig = {r.lot_id: parse_m(r.machines) for r in lots.itertuples()}
dbg["dur_h"] = dbg["lid"].map(dur).fillna(0.0)
dbg["elig"] = dbg["lid"].map(elig)
dbg["machine"] = dbg["machine"].astype(str)

print("=" * 78)
print("THE CRITICAL GROUP: GT 1543 XPC1  (8 presses wait on it)")
print("=" * 78)
g = dbg[dbg["code"] == "GT 1543 XPC1"]
print(f"  {len(g)} lots, {g['dur_h'].sum():.1f} h total")
print(f"  ALL assigned to machines: {sorted(g['machine'].unique())}")
print(f"  ELIGIBLE machines: {sorted(set(m for ms in g['elig'] for m in ms))}")
g2 = g.copy(); g2["late_h"] = (g2["start"] - g2["due"]).dt.total_seconds() / 3600
print(f"  build start vs press need: median {g2['late_h'].median():.1f} h LATE, "
      f"max {g2['late_h'].max():.1f} h LATE")

print()
print("=" * 78)
print("Q2: FOR EACH OVER-CAPACITY MACHINE-WEEK, where can the work legally go?")
print("=" * 78)
dbg["wk"] = ((dbg["due"] - H0).dt.total_seconds() // (7 * 86400)).astype("Int64")
# demand by (machine assigned, week)  -- the 5 over-cap cells
load = dbg.groupby(["machine", "wk"])["dur_h"].sum()
overs = [(m, w) for (m, w), v in load.items() if v > 168]
# capacity free per (machine, week) using ASSIGNED load
allm = sorted(set(m for ms in dbg["elig"] for m in ms))
free = {}
for m in allm:
    for w in range(5):
        free[(m, w)] = 168.0 - float(load.get((m, w), 0.0))
for (m, w) in sorted(overs):
    cell = dbg[(dbg["machine"] == m) & (dbg["wk"] == w)]
    exc = cell["dur_h"].sum() - 168.0
    print(f"\n  MACHINE {m} WEEK {w}: {cell['dur_h'].sum():.1f} h  (excess {exc:.1f} h)")
    # which other machines are eligible for this cell's lots AND free that week?
    dest = defaultdict(float)
    sole = 0.0
    for r in cell.itertuples():
        alt = [x for x in r.elig if x != m]
        if not alt:
            sole += r.dur_h; continue
        for x in alt:
            if free.get((x, w), 0) > 0:
                dest[x] += r.dur_h
    print(f"    hours LOCKED to {m} (sole-eligible): {sole:.1f} h")
    if dest:
        print(f"    eligible alternative machines with FREE capacity in week {w}:")
        for x, h in sorted(dest.items(), key=lambda kv: -free.get((kv[0], w), 0)):
            print(f"       -> {x}: {free[(x,w)]:>6.1f} h free   "
                  f"({h:.1f} h of this cell is eligible there)")
    else:
        print("    NO eligible alternative with free capacity -> NOT MOVEABLE")

print()
print("=" * 78)
print("SAME QUESTION AT DAY GRANULARITY -- because GT shelf life is <=22.5 h,")
print("work can only move ACROSS MACHINES, never ACROSS WEEKS.")
print("=" * 78)
dbg["day"] = (dbg["due"] - H0).dt.floor("D")
dl = dbg.groupby(["machine", "day"])["dur_h"].sum()
odays = [(m, d) for (m, d), v in dl.items() if v > 24.0]
print(f"  over-capacity MACHINE-DAYS (>24 h of work due in one day): {len(odays)}")
tot_exc = sum(dl[(m, d)] - 24.0 for m, d in odays)
print(f"  total excess hours in those cells: {tot_exc:.1f} h")
# how much of that excess is moveable to an eligible machine free that day?
dfree = {}
for m in allm:
    for d in dbg["day"].unique():
        dfree[(m, d)] = 24.0 - float(dl.get((m, d), 0.0))
movable = notmovable = 0.0
for (m, d) in odays:
    cell = dbg[(dbg["machine"] == m) & (dbg["day"] == d)]
    exc = dl[(m, d)] - 24.0
    cap = sum(max(0, dfree.get((x, d), 0)) for x in allm
              if x != m and any(x in r.elig for r in cell.itertuples()))
    mv = min(exc, cap)
    movable += mv; notmovable += exc - mv
print(f"  of that excess: {movable:.1f} h COULD move to an eligible machine free "
      f"that same day")
print(f"                  {notmovable:.1f} h could NOT (no eligible free machine)")
print(f"\n  total free machine-day capacity across the month: "
      f"{sum(max(0,v) for v in dfree.values()):.0f} h")
