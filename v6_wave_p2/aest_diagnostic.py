#!/usr/bin/env python3
"""
aest_diagnostic.py — Full diagnostic of why AEST-bounded Phase 5 didn't compress
the schedule horizon as expected.

Run from V6_wave/:
    python aest_diagnostic.py

It prints six sections that together identify the root cause:
  1. Row-count sanity (Phase 4 vs Phase 5 vs Phase 2)
  2. AEST coverage (did AEST actually load? for what fraction of lots?)
  3. Per-department: scheduled_start gap from AEST and gap to LST
  4. Mixer 0205 deep-dive (the bottleneck from previous runs)
  5. Building first/last starts vs LST
  6. Aging violation breakdown
"""
import pandas as pd
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent
OUT  = ROOT/"outputs"

def line(c='='): print(c*92)

# ── 1. Row counts ───────────────────────────────────────────────────────
line()
print("1. ROW-COUNT SANITY")
line()
lots = pd.read_csv(OUT/"phase2_lots.csv", low_memory=False)
sched = pd.read_csv(OUT/"phase5_schedule.csv", low_memory=False)
times = pd.read_csv(OUT/"phase4_lot_times.csv", low_memory=False)
print(f"  Phase 2 lots:       {len(lots):,}")
print(f"  Phase 4 lot_times:  {len(times):,}")
print(f"  Phase 5 placements: {len(sched):,}")
print(f"  Phase 2 - Phase 5 = {len(lots) - len(sched):,} (should be 0)")

# ── 2. AEST coverage ────────────────────────────────────────────────────
line()
print("2. AEST COVERAGE")
line()
if "AEST" not in times.columns:
    print("  ERROR: AEST column not in phase4_lot_times.csv — Phase 4 not re-run with AEST.")
else:
    n_aest = times["AEST"].notna().sum()
    print(f"  AEST present:     {n_aest:,} / {len(times):,} ({100*n_aest/len(times):.1f}%)")
    times["planning_window_h"] = pd.to_numeric(times.get("planning_window_h", 0), errors="coerce").fillna(0)
    print(f"  Window distribution (hours):")
    print(times["planning_window_h"].describe().round(1).to_string())

# ── 3. Per-dept: gap from AEST and gap to LST ───────────────────────────
line()
print("3. PER-DEPARTMENT — scheduled_start vs AEST and LST")
line()
sched["scheduled_start"]  = pd.to_datetime(sched["scheduled_start"])
sched["scheduled_finish"] = pd.to_datetime(sched["scheduled_finish"])
times["AEST"] = pd.to_datetime(times["AEST"])
times["LST"]  = pd.to_datetime(times["LST"])
times["LFT"]  = pd.to_datetime(times["LFT"])
m = sched.merge(times[["lot_id","AEST","LST","LFT","planning_window_h"]], on="lot_id", how="left")
m["gap_from_AEST_h"] = (m["scheduled_start"] - m["AEST"]).dt.total_seconds()/3600
m["gap_to_LST_h"]    = (m["LST"] - m["scheduled_start"]).dt.total_seconds()/3600
agg = m.groupby("department").agg(
    n=("lot_id","count"),
    fs=("scheduled_start","min"),
    lf=("scheduled_finish","max"),
    median_gap_from_AEST=("gap_from_AEST_h","median"),
    median_gap_to_LST=("gap_to_LST_h","median"),
    median_window=("planning_window_h","median"),
).sort_values("fs")
print(agg.round(1).to_string())
print()
print("INTERPRETATION:")
print("  median_gap_from_AEST > 0   → lot starts AFTER AEST → AEST not the bottleneck")
print("  median_gap_to_LST    < 0   → lot starts AFTER LST  → structurally LATE, downstream slips")

# ── 4. Mixer 0205 deep-dive ─────────────────────────────────────────────
line()
print("4. MIXER 0205 DEEP-DIVE")
line()
m205 = m[m["machine"]=="0205"].sort_values("scheduled_start")
if len(m205) == 0:
    print("  No lots placed on mixer 0205")
else:
    print(f"  Lots on 0205:    {len(m205):,}")
    print(f"  First start:     {m205['scheduled_start'].min()}")
    print(f"  Last finish:     {m205['scheduled_finish'].max()}")
    busy_h = ((m205['scheduled_finish'] - m205['scheduled_start']).dt.total_seconds()/3600).sum()
    span_h = (m205['scheduled_finish'].max() - m205['scheduled_start'].min()).total_seconds()/3600
    print(f"  Busy hours:      {busy_h:.1f}  in span {span_h:.1f} h ({span_h/24:.1f} days)")
    print(f"  Utilisation:     {100*busy_h/max(span_h,1):.1f}%")
    print(f"  Median gap from AEST: {m205['gap_from_AEST_h'].median():.1f} h")
    print(f"  Median gap to LST:    {m205['gap_to_LST_h'].median():.1f} h")
    # Items competing
    print(f"\n  Top 10 items on 0205 by lot count:")
    print(m205.groupby("item").size().nlargest(10).to_string())

# ── 5. Building start ───────────────────────────────────────────────────
line()
print("5. BUILDING DEPT — first start / last finish vs LST")
line()
b = m[m["department"]=="building"].copy()
if len(b):
    print(f"  Lots:                {len(b):,}")
    print(f"  First start:         {b['scheduled_start'].min()}")
    print(f"  Last finish:         {b['scheduled_finish'].max()}")
    print(f"  Earliest LST:        {b['LST'].min()}")
    print(f"  Median gap to LST:   {b['gap_to_LST_h'].median():.1f} h (NEG = late)")

# ── 6. Aging violations ─────────────────────────────────────────────────
line()
print("6. AGING VIOLATIONS")
line()
try:
    av = pd.read_csv(OUT/"phase5_aging_violations.csv", low_memory=False)
    print(f"  Total: {len(av):,}")
    print(f"  By type:")
    print(av["type"].value_counts().to_string())
    if "EXPIRED" in av["type"].values:
        exp = av[av["type"]=="EXPIRED"]
        print(f"\n  EXPIRED top items:")
        print(exp.groupby("item").size().nlargest(10).to_string())
    if "TOO_FRESH" in av["type"].values:
        fr = av[av["type"]=="TOO_FRESH"]
        print(f"\n  TOO_FRESH count: {len(fr):,}, mean deficit: {fr['deficit_h'].mean():.2f} h, max: {fr['deficit_h'].max():.2f} h")
except FileNotFoundError:
    print("  phase5_aging_violations.csv not found")

line()
print("Diagnostic complete.")
