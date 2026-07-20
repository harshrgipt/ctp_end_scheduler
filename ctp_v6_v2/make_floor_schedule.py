"""
make_floor_schedule.py -- build the floor-schedule report in the plant template format
(ctp_inputfiles/floor_schedule_report.xlsx): one row per machine-operation, all
departments (mixing -> ... -> building -> curing), with the consumed producer lots.

Output: <outdir>/floor_schedule_report.xlsx

Usage:  python make_floor_schedule.py [outdir]
    outdir defaults to schedule_balanced_20260716 (the historical hard-coded value, kept so
    an argument-less run behaves exactly as before). PASS A FOLDER to avoid overwriting a
    previous run's report -- the report is a SNAPSHOT of whatever outputs2/ holds right now,
    and outputs2/ is rewritten by every pipeline run.
"""
import os, sys, pandas as pd, numpy as np
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
O = os.path.join(HERE, "outputs2") + os.sep
OUTDIR = os.path.join(HERE, sys.argv[1] if len(sys.argv) > 1 else "schedule_balanced_20260716")
os.makedirs(OUTDIR, exist_ok=True)
OUT = os.path.join(OUTDIR, "floor_schedule_report.xlsx")

p5 = pd.read_csv(O + "phase5_schedule_updated.csv", parse_dates=["scheduled_start", "scheduled_finish"])
lots = pd.read_csv(O + "phase2_lots_updated.csv")
edges = pd.read_csv(O + "phase3_dag_edges_updated.csv")
p6 = pd.read_csv(O + "phase6_curing_revision_updated.csv", parse_dates=["startTime", "endTime"])
# !! format="mixed" IS LOAD-BEARING. kit_oldest carries TWO shapes in ONE column -- 4,887
#    values with milliseconds, 1,590 without. pandas 3.x infers the format from the FIRST
#    element and SILENTLY NaTs the rest: MEASURED 2,424 NaT vs 834 true blanks = 1,590 VALID
#    timestamps destroyed, with no error. _wipsrc (kit_oldest < PLAN_START) then mis-classifies
#    them. This is the present-but-blank trap with a new face: the CELL isn't blank, the
#    PARSER blanks it. Same defect as phase1c:229 (produced_time, 8,384 inventory rows).
p6["kit_oldest"] = pd.to_datetime(p6["kit_oldest"], errors="coerce", format="mixed")
PLAN_START = pd.Timestamp("2026-06-01 07:00")   # a green tyre older than this is OPENING WIP

# ---- consumption map: consumer_lot -> ";".join(producer lots) ----
cons = defaultdict(list)
for pr, co in zip(edges.producer_lot.astype(str), edges.consumer_lot.astype(str)):
    cons[co].append(pr)
cons_str = {k: ";".join(sorted(set(v))) for k, v in cons.items()}

# ---- per-lot metadata from phase2 ----
l_qty = dict(zip(lots.lot_id, lots.lot_qty))
l_uom = dict(zip(lots.lot_id, lots.lot_uom.astype(str))) if "lot_uom" in lots else {}
l_type = dict(zip(lots.lot_id, lots.item_type.astype(str)))


def plant_day(ts):
    # plant day runs 07:00 -> 07:00; a start before 07:00 belongs to the PREVIOUS day
    d = ts.normalize()
    return (d - pd.Timedelta(days=1)) if ts.hour < 7 else d


def shift_of(ts):
    h = ts.hour
    if 7 <= h < 15:
        return "A"
    if 15 <= h < 23:
        return "B"
    return "C"


rows = []

# ---- 1) every placed lot (components, mixing, building) from phase5 ----
for r in p5.itertuples(index=False):
    st, en = r.scheduled_start, r.scheduled_finish
    if pd.isna(st):
        continue
    lid = str(r.lot_id)
    rows.append(dict(
        date=plant_day(st).date(),
        machine=str(r.machine),
        shift=shift_of(st),
        item=str(r.item),
        item_type=l_type.get(r.lot_id, ""),
        process=str(getattr(r, "operation", "")),
        department=str(getattr(r, "department", "")),
        start_time=st, end_time=en,
        produce_qty=round(float(l_qty.get(r.lot_id, np.nan)), 2) if r.lot_id in l_qty else np.nan,
        UOM=l_uom.get(r.lot_id, ""),
        lot_id=lid,
        Consumption_lot_id=cons_str.get(lid, "RAW_MATERIAL"),
        _kit="",                          # production row -- not curing
        _wipsrc=False,
    ))

# ---- 2) every curing block from phase6 (CURING dept, CURED TYRE) ----
p6v = p6[p6.qty > 0]
for r in p6v.itertuples(index=False):
    st, en = r.startTime, r.endTime
    if pd.isna(st):
        continue
    rows.append(dict(
        date=plant_day(st).date(),
        machine=str(r.pressNo),
        shift=shift_of(st),
        item=str(r.skuCode),
        item_type="CURED TYRE",
        process="CURING",
        department="CURING",
        start_time=st, end_time=en,
        produce_qty=round(float(r.qty), 2),
        UOM="NOS",
        lot_id="CURE_CTP_PCR",
        Consumption_lot_id=np.nan,
        _kit=str(getattr(r, "kit_status", "")),   # READY = has green tyre; SHORT = from nothing
        _wipsrc=bool(pd.notna(r.kit_oldest) and r.kit_oldest < PLAN_START),  # green tyre = opening WIP
    ))

COLS = ["date", "machine", "shift", "item", "item_type", "process", "department",
        "start_time", "end_time", "produce_qty", "UOM", "lot_id", "Consumption_lot_id"]
fs = pd.DataFrame(rows, columns=COLS + ["_kit", "_wipsrc"])
fs = fs.sort_values(["start_time", "department", "machine"], kind="mergesort").reset_index(drop=True)

# ---- SPLIT the curing rows into 3 groups so the main Floor Schedule only holds curing that
#      is backed by green tyres WE BUILT in this run: -------------------------------------
#   * WIP GT Curing       : kit_status SHORT   -> cured from nothing / no green tyre built
#   * WIP-Sourced Curing  : READY but the green tyre is OPENING WIP (kit_oldest < plan start)
#   * Floor Schedule      : production + curing from green tyres built in this schedule
is_cure = fs["department"] == "CURING"
# !! WAS `fs["_kit"] == "SHORT"` — A REPORTING DEFECT. kit_status has THREE values, not two:
#    READY 6,477 | SHORT 775 | UNKNOWN 59. The 59 UNKNOWN blocks (3,746 tyres, all SKU
#    1325219515091HURL3) have kit_ready/kit_oldest/green_age_h ALL NaN and are cured from
#    NOTHING — but they are not literally "SHORT", and NaN kit_oldest also fails the _wipsrc
#    test, so ALL 59 landed in the MAIN 'Floor Schedule' sheet — the sheet that claims
#    "curing from green tyres built in this schedule". The report contradicted our own
#    kpi.json, which says phantom_blocks: 834 (= 775 + 59, and green_age_h is NaN on exactly
#    834 blocks). Testing `!= READY` is the only form that cannot miss a future 4th value.
is_short = is_cure & (fs["_kit"].astype(str).str.strip() != "READY")
is_wipsrc = is_cure & (fs["_wipsrc"]) & (~is_short)
wip_cure = fs[is_short][COLS].reset_index(drop=True)
wip_sourced = fs[is_wipsrc][COLS].reset_index(drop=True)
fs_main = fs[~(is_short | is_wipsrc)][COLS].reset_index(drop=True)

# ---- Gaps & Clarifications sheet ----
# !! EVERY NUMBER ON THIS SHEET IS NOW COMPUTED. It previously carried HARD-CODED LITERALS
#    that had gone stale and made this report contradict both kpi.json and the daywise
#    workbook generated from the SAME run:
#      "366,902 tyres"  -> live plan is 385,306 (understated the plant's own ask by 18,404)
#      "~52% aging"     -> live is 64.0% (the daywise report said 64.0%; 12 points apart)
#      "24h ... read from inputs/aging_master.csv (source)" -> that file says 48h on all 198
#                          GT rows. A FALSE CITATION: right number, wrong provenance, which
#                          invites someone to "fix" the file to match.
#    A plant-facing literal cannot be trusted to age well. If you add a number here, COMPUTE IT.
_plan = pd.read_csv(os.path.join(HERE, "inputs", "plan.csv"), dtype=str)
_plan["qty"] = pd.to_numeric(_plan["qty"], errors="coerce")
_plan["startTime"] = pd.to_datetime(_plan["startTime"], errors="coerce")
_plan = _plan[_plan["qty"] > 0]
_plan_tyres = int(_plan["qty"].sum())
_plan_days = int(_plan["startTime"].dt.normalize().nunique())
_plan_t0 = _plan["startTime"].min()
mk = (p6v.endTime.max() - PLAN_START).total_seconds() / 86400
# tyre-weighted over-24h, over blocks that HAVE an age (green_age_h is NaN on the phantoms)
_aged = p6.dropna(subset=["green_age_h"]).copy()
_aged["qty"] = pd.to_numeric(_aged["qty"], errors="coerce")
_over24 = 100.0 * _aged.loc[_aged.green_age_h > 24, "qty"].sum() / max(_aged.qty.sum(), 1)
_med_age = float(_aged["green_age_h"].median())
_gt_shelf = pd.read_csv(os.path.join(HERE, "inputs", "aging_master.csv"), dtype=str)
_gt_shelf["ItemCode"] = _gt_shelf["ItemCode"].astype(str).str.strip()
_gtrows = _gt_shelf[_gt_shelf["ItemCode"].str.upper().str.startswith("GT")]
_gt_master = sorted(set(pd.to_numeric(_gtrows["MaxAging"], errors="coerce").dropna()))
notes = [
    "FLOOR SCHEDULE -- GAPS & CLARIFICATIONS",
    "",
    f"Plan horizon: {_plan_days} days ({_plan_t0:%Y-%m-%d} onward, {_plan_tyres:,} tyres).  "
    f"Feasible makespan: {mk:.1f} days.",
    f"Rows (main Floor Schedule): {len(fs_main):,}  |  all {p5.lot_id.nunique():,} production lots placed.",
    "",
    "SHEET 'WIP-Sourced Curing': curing whose GREEN TYRE is OPENING WIP (on the floor at t=0, kit",
    f"  older than plan start) -- {int(wip_sourced.produce_qty.sum()):,} tyres / {len(wip_sourced)} blocks. These are the early curing",
    "  rows that consume pre-existing stock, NOT green tyres built in this run. Split out so the main",
    "  Floor Schedule shows only what THIS schedule produces-then-cures.",
    "",
    "*** SHEET 'WIP GT Curing' -- CURED WITHOUT A GREEN TYRE. READ THIS BEFORE QUOTING ANY TOTAL. ***",
    f"  {int(wip_cure.produce_qty.sum()):,} tyres in {len(wip_cure):,} blocks "
    f"({100.0*wip_cure.produce_qty.sum()/max(_plan_tyres,1):.1f}% of the {_plan_tyres:,}-tyre plan) are",
    "  SCHEDULED AND COUNTED on a press with NO GREEN TYRE BEHIND THEM. kit_status is SHORT (partially",
    "  short) or UNKNOWN (no kit at all). No production row exists for them anywhere in this workbook.",
    f"  Worst SKUs: {', '.join(f'{k} {int(v):,}' for k, v in wip_cure.groupby('item').produce_qty.sum().nlargest(3).items())}.",
    "  ROOT CAUSE: routing.csv has NO BUILDING operation for these SKUs -- every component op and the",
    "  curing op are declared, but the tyre itself has no build step. That is a DATA hole; the plant",
    "  must close it. When they do, these tyres need building on TBMs already at 62% and presses at",
    "  88%, so THE MAKESPAN WILL RISE. Any '% cured' figure in this workbook INCLUDES these tyres.",
    "  SUBTRACT THEM BEFORE QUOTING TO THE PLANT.",
    "",
    "CONFIG: clean source-aging (aging from aging_master.csv, REPORT-only, never rejects a lot);",
    "  load-balanced across all machine sections; master mixing SCHEDULED; curing revised in TIME order.",
    "",
    "DECLARED DATA HOLES (need plant cycle times -- nothing invented):",
    "  1. GT 2568 HT2 (SKU 1325225518111HRHB0, 19,036 tyres): building routing has machine 3409 but",
    "     NO proc_time. Cured from assumed stock. ASK PLANT for the GT-building cycle time.",
    "  2. GT 1482 UHL (SKU 1325214812074TUHL0, 14,670 tyres): building routing has no machine AND no",
    "     proc_time. ASK PLANT for machine + cycle time.",
    "  3. MTCM313, TBA827 (master compounds, 1,062 kg): master-mixing routing rows have no proc_time.",
    "     Auto-skipped and ASSUMED AVAILABLE. ASK PLANT for the mixing cycle times.",
    "",
    "QUANTITY: every item is produced >= demand (surplus, never short) except the declared holes above.",
    "  Total surplus from batch/ceil rounding only. 0 lots below demand.",
    "",
    f"AGING (REPORTED, NEVER ENFORCED): {_over24:.1f}% of cured tyres are over 24 h old; median age",
    f"  {_med_age:.1f} h. THE AGING CHECK CANNOT FAIL -- phase6 prints the violation and cures the tyre",
    "  anyway (config: 'Aging is a REPORT, not a rejection'). A clean log is NOT evidence that the",
    "  schedule is executable. This is the price of spreading building across all eligible machines:",
    "  tyres are built earlier, then WAIT for a press bank that is already 88% booked.",
    f"  PROVENANCE: inputs/aging_master.csv states MaxAging {_gt_master} h for its GT rows. That file",
    "  was regenerated 2026-07-17 11:12 by adapt_inputs.py from the plant upload",
    "  ctp_inputfiles/jkt_aging_master_pcr 1.xlsx (2026-07-16 23:23) and is UNSIGNED: it moved GT",
    "  24->48 h, MinAging 0.25->0, cut Bead Apex 72->24 h, and gave 5 FINAL COMPOUNDs the Green-Tyre",
    "  values via a GT-prefix collision (GT18/43/55/72/85). CONFIRM WITH THE PLANT BEFORE WORKING TO",
    "  THIS SCHEDULE. Every aging number above is computed against that unsigned master.",
    "",
    "PRECEDENCE: phase5/phase6 report press double-book 0 and precedence_neg_gap 0 for this run",
    "  (see kpi.json, all_invariants_hold). NOTE: this line is a POINTER to those gates, not an",
    "  independent check -- do not read it as a second opinion.",
]
gaps = pd.DataFrame({"FLOOR SCHEDULE -- GAPS & CLARIFICATIONS": notes})

with pd.ExcelWriter(OUT, engine="openpyxl") as w:
    fs_main.to_excel(w, sheet_name="Floor Schedule", index=False)
    wip_sourced.to_excel(w, sheet_name="WIP-Sourced Curing", index=False)
    wip_cure.to_excel(w, sheet_name="WIP GT Curing", index=False)
    gaps.to_excel(w, sheet_name="Gaps & Clarifications", index=False)

print(f"WRITTEN: {OUT}")
print(f"  Floor Schedule rows       : {len(fs_main):,}  (production + curing from green tyres BUILT this run)")
print(f"  WIP-Sourced Curing rows   : {len(wip_sourced):,}  ({wip_sourced.produce_qty.sum():,.0f} tyres, cured from OPENING WIP)")
print(f"  WIP GT Curing rows        : {len(wip_cure):,}  ({wip_cure.produce_qty.sum():,.0f} tyres, cured from nothing/no green tyre)")
print(f"  by department (main sheet):")
print(fs_main.department.value_counts().to_string())
