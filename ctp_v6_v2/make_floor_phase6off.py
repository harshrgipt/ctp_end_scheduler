#!/usr/bin/env python3
"""make_floor_phase6off.py -- floor schedule with PHASE-6 CURING REVISION OFF.

Curing = inputs/plan.csv VERBATIM (unrevised, its native 30-day span) instead of the
phase6-revised times. Building/production = the shipped phase5 schedule. This shows the
plan.csv curing plan as-issued, before phase6 slides cures to when their green tyre exists.

IMPORTANT -- this schedule is INFEASIBLE by construction (that is the point of showing it):
plan.csv books cures from day 0, but building cannot deliver the green tyres that early, so
many cures here are scheduled BEFORE (or WITHOUT) the green tyre that feeds them. phase6
exists precisely to fix that. A separate sheet quantifies how many.

Usage: python make_floor_phase6off.py <outdir>
"""
import os, sys
import pandas as pd, re
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, sys.argv[1] if len(sys.argv) > 1 else "schedule_phase6off")
os.makedirs(OUT, exist_ok=True)
PLAN_START = pd.Timestamp("2026-06-01 07:00")


def plant_day(ts):
    d = ts.normalize()
    return (d - pd.Timedelta(days=1)) if ts.hour < 7 else d

def shift_of(ts):
    h = ts.hour
    return "A" if 7 <= h < 15 else ("B" if 15 <= h < 23 else "C")

# ---- PRODUCTION (building + all upstream) from the shipped phase5 schedule ----
p5 = pd.read_csv(os.path.join(HERE, "outputs2", "phase5_schedule_updated.csv"), low_memory=False)
p5["ss"] = pd.to_datetime(p5["scheduled_start"], errors="coerce", format="mixed")
p5["sf"] = pd.to_datetime(p5["scheduled_finish"], errors="coerce", format="mixed")
lots = pd.read_csv(os.path.join(HERE, "outputs2", "phase2_lots_updated.csv"), low_memory=False)
l_qty = dict(zip(lots.lot_id, pd.to_numeric(lots.lot_qty, errors="coerce")))

prod_rows = []
for _, r in p5.iterrows():
    if pd.isna(r.ss):
        continue
    prod_rows.append({
        "date": plant_day(r.ss).date(), "machine": r.machine, "shift": shift_of(r.ss),
        "item": r.item, "item_type": "", "process": r.operation, "department": r.department,
        "start_time": r.ss, "end_time": r.sf,
        "produce_qty": round(float(l_qty.get(r.lot_id, 0) or 0), 1), "UOM": "", "lot_id": r.lot_id,
    })

# ---- CURING = plan.csv VERBATIM (phase6 revision OFF) ----
plan = pd.read_csv(os.path.join(HERE, "inputs", "plan.csv"), dtype=str)
plan["q"] = pd.to_numeric(plan["qty"], errors="coerce")
plan["st"] = pd.to_datetime(plan["startTime"], errors="coerce", format="mixed")
plan["en"] = pd.to_datetime(plan["endTime"], errors="coerce", format="mixed")
plan = plan[plan["q"] > 0].copy()

# which SKUs have a real GT build route (machine + proc_time)? the rest are PHANTOM cures.
rt = pd.read_csv(os.path.join(HERE, "inputs", "routing.csv"), dtype=str)
rb = rt[rt.department.astype(str).str.strip().str.upper() == "BUILDING"]
buildable = set()
for _, row in rb.iterrows():
    try:
        if re.search(r"\d", str(row.machines)) and float(row.proc_time) > 0:
            buildable.add(str(row.finished_product).strip())
    except Exception:
        pass

# CORRECT cure-before-built check: per SKU, does CUMULATIVE built(+WIP) cover CUMULATIVE
# cure demand at each cure time? (comparing to the SKU's LAST build over-counts massively.)
gt_of = {}
for _, row in rb.iterrows():
    gt_of[str(row.finished_product).strip()] = str(row.routed_product).strip()
bld = p5[p5.department.astype(str).str.upper().str.strip() == "BUILDING"].copy()
bld["it"] = bld.item.astype(str).str.strip()
bld["bq"] = pd.to_numeric(bld.lot_id.map(l_qty), errors="coerce")
# per green-tyre item: sorted (finish_time, cum_qty)
build_curve = {}
for gt, g in bld.groupby("it"):
    gg = g.sort_values("sf")
    build_curve[gt] = (gg["sf"].values, gg["bq"].cumsum().values)
# opening WIP of green tyres
inv = pd.read_csv(os.path.join(HERE, "inputs", "inventory.csv"), dtype=str)
inv["q"] = pd.to_numeric(inv["inventory"], errors="coerce")
wip_gt = inv.groupby(inv.itemcode.astype(str).str.strip())["q"].sum().to_dict()

def built_by(gt, t):
    """cumulative green tyres of `gt` built (+ opening WIP) by time t."""
    w = wip_gt.get(gt, 0.0); w = w if w == w else 0.0
    if gt not in build_curve:
        return w
    times, cums = build_curve[gt]
    import numpy as np
    i = int(np.searchsorted(times, pd.Timestamp(t).to_datetime64(), side="right"))
    return w + (cums[i - 1] if i > 0 else 0.0)

cure_rows = []
n_before = n_phantom = q_before = q_phantom = 0
cum_cured = defaultdict(float)   # per SKU, running cured qty at plan times (plan is time-sorted per press; sort globally)
for _, r in plan.sort_values("st").iterrows():
    sku = str(r.skuCode).strip()
    if sku in ("CHANGEOVER", "MOULD_CLEAN"):
        continue
    gt = gt_of.get(sku, "")
    if sku not in buildable:
        flag = "NO GREEN TYRE (no build routing)"; n_phantom += 1; q_phantom += r.q
    else:
        cum_cured[sku] += r.q
        avail = built_by(gt, r.st)
        if cum_cured[sku] > avail + 1:      # this block's cumulative cure exceeds cumulative supply
            flag = "CURED BEFORE built"; n_before += 1; q_before += r.q
        else:
            flag = ""
    cure_rows.append({
        "date": plant_day(r.st).date(), "machine": r.pressNo, "shift": shift_of(r.st),
        "item": sku, "item_type": "PCR TYRE", "process": "CURING", "department": "CURING",
        "start_time": r.st, "end_time": r.en, "produce_qty": r.q, "UOM": "NOS",
        "lot_id": "", "feasibility_flag": flag,
    })

floor = pd.DataFrame(prod_rows + cure_rows).sort_values(["start_time", "machine"])
cure_df = pd.DataFrame(cure_rows)

# ---- makespan of this (unrevised) schedule ----
cure_end = plan.en.max()
mk = (cure_end - PLAN_START).total_seconds() / 86400.0

notes = pd.DataFrame({"PHASE-6 CURING REVISION OFF — READ THIS": [
    "Curing here = inputs/plan.csv VERBATIM (the plant's issued curing plan, NOT revised).",
    f"Curing span: {plan.st.min():%Y-%m-%d %H:%M} -> {cure_end:%Y-%m-%d %H:%M}  =  {mk:.2f} days.",
    "Building/production = the shipped phase5 schedule (building_spread_eft ON, finishes ~day 29.3).",
    "",
    "*** THIS SCHEDULE IS INFEASIBLE BY CONSTRUCTION — that is why phase6 exists. ***",
    f"  {n_phantom} cure blocks / {int(q_phantom):,} tyres have NO GREEN TYRE (no build routing) — "
    "the 7 no-routing SKUs.",
    f"  {n_before} cure blocks / {int(q_before):,} tyres are scheduled to CURE BEFORE their green "
    "tyre is built.",
    f"  Together, {int(q_phantom + q_before):,} tyres "
    f"({100*(q_phantom+q_before)/plan.q.sum():.1f}% of the {int(plan.q.sum()):,}-tyre plan) cannot "
    "physically run at the time shown.",
    "",
    "So the 30-day curing span is a booking, not an achievable schedule. phase6 slides these cures "
    "to when the green tyre actually exists, which is what makes the real makespan 35.85 d.",
    "Filter the Floor Schedule sheet on feasibility_flag to see every impossible cure.",
]})

with pd.ExcelWriter(os.path.join(OUT, "floor_schedule_phase6off.xlsx"), engine="openpyxl") as xw:
    floor.to_excel(xw, sheet_name="Floor Schedule", index=False)
    cure_df[cure_df.feasibility_flag != ""].to_excel(xw, sheet_name="Infeasible Cures", index=False)
    notes.to_excel(xw, sheet_name="Notes", index=False)

print("-> ", os.path.join(OUT, "floor_schedule_phase6off.xlsx"))
print(f"   Floor Schedule rows: {len(floor):,}  (production {len(prod_rows):,} + curing {len(cure_rows):,})")
print(f"   curing span (phase6 OFF): {mk:.2f} d")
print(f"   infeasible cures: {n_phantom} phantom blocks ({int(q_phantom):,}) + "
      f"{n_before} cure-before-built blocks ({int(q_before):,})")
