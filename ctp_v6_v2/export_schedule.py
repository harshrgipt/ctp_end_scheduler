"""
export_schedule.py -- write the final schedule to a clean, shareable folder.

Produces:
    CTP_SCHEDULE_<lead>/
        01_CURING_SCHEDULE.xlsx        <- the answer: what each press cures, when
        02_COMPONENT_SCHEDULE.xlsx     <- what each machine makes, when
        03_MACHINE_LOAD.xlsx           <- utilisation per machine
        04_SUMMARY.xlsx                <- the KPIs, and the honest caveats
        05_KIT_SHORTFALL.csv           <- tyres cured with NO green tyre (the declared hole)
        06_EXPIRED_OPENING_WIP.csv     <- stock already dead at t=0
        README.txt

Run:  python export_schedule.py [--lead 0|24]
"""
import os, sys, shutil, subprocess, collections
import pandas as pd
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
H0 = pd.Timestamp("2026-06-01 07:00")
H1 = pd.Timestamp("2026-07-01 07:00")
PLAN_TYRES = 366902

lead = 0
if "--lead" in sys.argv:
    lead = int(sys.argv[sys.argv.index("--lead") + 1])

OUT = os.path.join(os.path.dirname(HERE), f"CTP_SCHEDULE_lead{lead}h")


def _p(*a):
    return os.path.join(HERE, *a)


# ---------------------------------------------------------------- run
cfg = open(_p("config.yaml"), encoding="utf-8").read()
import re
cfg2 = re.sub(r"^schedule_open_h\s*:.*$", f"schedule_open_h:         {lead}",
              cfg, flags=re.M)
open(_p("config.yaml"), "w", encoding="utf-8").write(cfg2)
print(f"  running the pipeline at schedule_open_h = {lead} ...")
env = dict(os.environ, PYTHONIOENCODING="utf-8")
r = subprocess.run([sys.executable, "run_pipeline.py"],   # FULL run -- must match export_phasewise
                   cwd=HERE, capture_output=True, text=True, encoding="utf-8", env=env)
if r.returncode != 0:
    print(r.stdout[-2000:])
    sys.exit("pipeline FAILED")
log = r.stdout

os.makedirs(OUT, exist_ok=True)

# ---------------------------------------------------------------- load
cure = pd.read_csv(_p("outputs2", "phase6_curing_revision_updated.csv"),
                   parse_dates=["startTime", "endTime"])
sched = pd.read_csv(_p("outputs2", "phase5_schedule_updated.csv"),
                    parse_dates=["scheduled_start", "scheduled_finish"])
lots = pd.read_csv(_p("outputs2", "phase2_lots_updated.csv"))
util = pd.read_csv(_p("outputs2", "phase5_machine_utilization_updated.csv"))
plan = pd.read_csv(_p("inputs", "plan.csv"), parse_dates=["startTime", "endTime"])

# ---------------------------------------------------------------- 01 CURING
c = cure.copy()
c["day"] = ((c["endTime"] - H0).dt.total_seconds() / 86400).round(2)
c["late_vs_plan_h"] = np.nan
keep = ["pressNo", "skuCode", "date", "shift", "startTime", "endTime", "qty",
        "cycleTime", "day"]
for extra in ["kit_status", "kit_short_qty", "green_age_h", "past_horizon", "remarks"]:
    if extra in c.columns:
        keep.append(extra)
cur_out = c[keep].sort_values(["startTime", "pressNo"])

with pd.ExcelWriter(os.path.join(OUT, "01_CURING_SCHEDULE.xlsx"), engine="openpyxl") as w:
    cur_out.to_excel(w, sheet_name="CURING_SCHEDULE", index=False)
    # per press
    pp = c.groupby("pressNo").agg(
        blocks=("qty", "size"), tyres=("qty", "sum"),
        start=("startTime", "min"), finish=("endTime", "max"))
    pp["busy_h"] = c.groupby("pressNo").apply(
        lambda g: (g.endTime - g.startTime).dt.total_seconds().sum() / 3600,
        include_groups=False)
    pp["span_h"] = (pp["finish"] - pp["start"]).dt.total_seconds() / 3600
    pp["STARVED_h"] = (pp["span_h"] - pp["busy_h"]).round(1)
    pp["finish_day"] = ((pp["finish"] - H0).dt.total_seconds() / 86400).round(2)
    pp.sort_values("finish_day", ascending=False).to_excel(w, sheet_name="PER_PRESS")
    # per day
    dd = c.set_index("endTime").resample("D")["qty"].sum().to_frame("tyres_cured")
    dd["cumulative"] = dd["tyres_cured"].cumsum()
    dd["cum_%"] = (100 * dd["cumulative"] / PLAN_TYRES).round(2)
    dd.to_excel(w, sheet_name="DAILY_OUTPUT")
print("  01_CURING_SCHEDULE.xlsx")

# ---------------------------------------------------------------- 02 COMPONENTS
s = sched.merge(lots[["lot_id", "item_type", "lot_qty", "lot_uom", "last_need"]],
                on="lot_id", how="left")
s["day_start"] = ((s["scheduled_start"] - H0).dt.total_seconds() / 86400).round(2)
s["day_finish"] = ((s["scheduled_finish"] - H0).dt.total_seconds() / 86400).round(2)
comp = s[["lot_id", "item", "item_type", "machine", "operation", "department",
          "lot_qty", "lot_uom", "scheduled_start", "scheduled_finish",
          "duration_h", "day_start", "day_finish", "last_need"]].sort_values("scheduled_start")

with pd.ExcelWriter(os.path.join(OUT, "02_COMPONENT_SCHEDULE.xlsx"), engine="openpyxl") as w:
    comp.to_excel(w, sheet_name="ALL_COMPONENTS", index=False)
    for t in ["Green Tyres", "Steel Belt", "Ply", "Tread", "Cap Strip",
              "FINAL COMPOUND", "Bead Apex"]:
        d = comp[comp["item_type"] == t]
        if len(d):
            d.to_excel(w, sheet_name=t.replace(" ", "_")[:30], index=False)
print("  02_COMPONENT_SCHEDULE.xlsx")

# ---------------------------------------------------------------- 03 MACHINE LOAD
u = util.copy()
u["TRUE_util_%"] = (100 * u["busy_hours"] / 720).round(1)
dept = s.groupby("machine")["department"].first()
u["department"] = u["machine"].astype(str).map(dept.astype(str))
u = u[["machine", "department", "n_lots", "busy_hours", "TRUE_util_%",
       "first_start", "last_finish"]].sort_values("TRUE_util_%", ascending=False)
with pd.ExcelWriter(os.path.join(OUT, "03_MACHINE_LOAD.xlsx"), engine="openpyxl") as w:
    u.to_excel(w, sheet_name="MACHINE_LOAD", index=False)
    d = u.groupby("department").agg(machines=("machine", "size"),
                                    busy_h=("busy_hours", "sum"),
                                    peak=("TRUE_util_%", "max"),
                                    lowest=("TRUE_util_%", "min"))
    d["avg_%"] = (100 * d["busy_h"] / (720 * d["machines"])).round(1)
    d.sort_values("busy_h", ascending=False).to_excel(w, sheet_name="BY_DEPARTMENT")
print("  03_MACHINE_LOAD.xlsx")

# ---------------------------------------------------------------- KPIs
last = cure["endTime"].max()
mk = (last - H0).total_seconds() / 86400
cured = {d: int(cure.loc[cure["endTime"] <= H0 + pd.Timedelta(days=d), "qty"].sum())
         for d in (28, 30, 31, 32, 33, 35)}
starve = []
for pr, g in cure.groupby("pressNo"):
    b = (g.endTime - g.startTime).dt.total_seconds().sum() / 3600
    sp = (g.endTime.max() - g.startTime.min()).total_seconds() / 3600
    starve.append(sp - b)
short = cure[cure.get("kit_status", pd.Series(dtype=str)).isin(["SHORT", "UNKNOWN"])] \
    if "kit_status" in cure.columns else cure.iloc[0:0]

# transitions (mould campaign)
def _trans(df, tcol):
    n = 0
    for _, g in df.sort_values(tcol).groupby("pressNo"):
        sk = list(g["skuCode"])
        n += sum(1 for a, b in zip(sk, sk[1:]) if a != b)
    return n
p_ok = plan[(plan.skuCode.astype(str).str.upper() != "CHANGEOVER") & (plan.qty > 0)]


# ---------------------------------------------------------------- MEASURE the safety numbers
# !! THESE WERE HARD-CODED STRING LITERALS. Nothing computed them. If every press had been
#    double-booked, this file would still have printed "0". That is the exact "check that
#    cannot fail" defect this project documented -- and then committed again, here.
#    They are now MEASURED from the written output.
import collections as _co
_e = pd.read_csv(_p("outputs2", "phase3_dag_edges_updated.csv"))
_fin = dict(zip(sched.lot_id, sched.scheduled_finish))
_srt = dict(zip(sched.lot_id, sched.scheduled_start))
_item = dict(zip(lots.lot_id, lots.item_code))
_qty = dict(zip(lots.lot_id, lots.lot_qty))

def _ov(df, key, a, b):
    n = 0
    for _, g in df.sort_values(a).groupby(key):
        pe = None
        for _, r in g.iterrows():
            if pe is not None and r[a] < pe - pd.Timedelta(seconds=1):
                n += 1
            pe = max(pe, r[b]) if pe is not None else r[b]
    return n

_neg = sum(1 for pr, co in zip(_e.producer_lot, _e.consumer_lot)
           if pr in _fin and co in _srt and (_srt[co] - _fin[pr]).total_seconds() < -1e-6)
_grp = _co.defaultdict(list)
for pr, co in zip(_e.producer_lot, _e.consumer_lot):
    _grp[(co, _item.get(pr))].append(pr)
_inc = 0
for (co, it), prods in _grp.items():
    if co not in _srt:
        continue
    tot = sum(_qty.get(x, 0) or 0 for x in prods)
    rdy = sum((_qty.get(x, 0) or 0) for x in prods
              if _fin.get(x) is not None and _fin[x] <= _srt[co])
    if tot > 0 and rdy < tot - 1e-6:
        _inc += 1
_M = {
    "mc_overlap":   _ov(sched, "machine", "scheduled_start", "scheduled_finish"),
    "press_overlap": _ov(cure, "pressNo", "startTime", "endTime"),
    "neg_gap":      _neg,
    "edges":        len(_e),
    "incomplete":   _inc,
    "seq_broken":   sum(1 for _, g in cure.groupby("pressNo")
                        if not g.sort_values("startTime")["startTime"].is_monotonic_increasing),
    "presses":      cure.pressNo.nunique(),
    "bad_dur":      int((sched.duration_h <= 0).sum()),
    "before_open":  int((sched.scheduled_start < H0).sum()),
}
print(f"  SAFETY (measured): overlap {_M['mc_overlap']}/{_M['press_overlap']} | "
      f"neg-gap {_M['neg_gap']} | incomplete {_M['incomplete']} | seq {_M['seq_broken']}")

rows = [
    ("PLAN", "", ""),
    ("  tyres", f"{PLAN_TYRES:,}", ""),
    ("  horizon", "720 h (30 days)", "2026-06-01 07:00 -> 2026-07-01 07:00"),
    ("  presses", f"{plan.pressNo.nunique()}", ""),
    ("  LEAD TIME TAKEN", f"{lead} h", "components may start this long before the plan"),
    ("", "", ""),
    ("RESULT", "", ""),
    ("  LAST TYRE CURED", str(last), ""),
    ("  MAKESPAN (100% cured)", f"{mk:.2f} days", f"{mk - 30:+.2f} days vs the 30-day plan"),
    ("", "", ""),
    ("CURE RAMP", "", ""),
] + [(f"  by day {d}", f"{100*cured[d]/PLAN_TYRES:.2f}%", f"{cured[d]:,} tyres")
     for d in (28, 30, 31, 32, 33, 35)] + [
    ("", "", ""),
    ("PRESS BEHAVIOUR", "", ""),
    ("  starvation (median)", f"{np.median(starve):.1f} h", "idle mid-month, waiting for kit"),
    ("  starvation (max)", f"{max(starve):.1f} h", ""),
    ("  mould changes (plan)", f"{_trans(p_ok, 'startTime')}", "SKU transitions on a press"),
    ("  mould changes (ours)", f"{_trans(cure, 'startTime')}", "MUST equal the plan"),
    ("", "", ""),
    ("SAFETY -- EVERY NUMBER BELOW IS MEASURED FROM THE OUTPUT FILES, NOT TYPED", "", ""),
    ("  machine double-booking", f"{_M['mc_overlap']}", "component machines running 2 lots at once"),
    ("  press double-booking", f"{_M['press_overlap']}", ""),
    ("  DAG negative-gap edges", f"{_M['neg_gap']} of {_M['edges']:,}",
     "a consumer starting BEFORE its producer finishes -- ON THE SURVIVING EDGES ONLY. "
     "SEE THE SEVERED-EDGE CAVEAT BELOW."),
    ("  lots w/ incomplete material", f"{_M['incomplete']}",
     "quantity-SUMMED, not 'did one producer finish'"),
    ("  press block re-sequenced", f"{_M['seq_broken']} of {_M['presses']}", ""),
    ("  zero/negative duration lots", f"{_M['bad_dur']}", ""),
    ("  lots starting before the plan opens", f"{_M['before_open']}", f"lead time = {lead} h"),
    ("", "", ""),
    ("!! BLOCKERS -- READ BEFORE QUOTING ANY NUMBER ABOVE", "", ""),
]
# --- measured caveats -------------------------------------------------------
_g = cure[cure["green_age_h"].notna()] if "green_age_h" in cure.columns else cure.iloc[0:0]
if len(_g):
    _over = _g[_g["green_age_h"] > 24]
    rows += [("  1. GREEN TYRES CURED PAST THEIR 24 h SHELF LIFE",
              f"{int(_over['qty'].sum()):,} of {int(_g['qty'].sum()):,}  "
              f"({100*_over['qty'].sum()/_g['qty'].sum():.1f}%)",
              f"median age {_g['green_age_h'].median():.1f} h, worst {_g['green_age_h'].max():.1f} h, "
              f"against a 24 h shelf life. By the plant's own rule these go to QA HOLD and are "
              f"SCRAPPED. THIS IS THE BIGGEST DEFECT IN THE SCHEDULE.")]
# mould-change windows eaten
_cw_p = _p("outputs2", "phase6_changeover_windows.csv")
if os.path.exists(_cw_p):
    _cw = pd.read_csv(_cw_p, parse_dates=["startTime", "endTime"])
    _cw["h"] = (_cw.endTime - _cw.startTime).dt.total_seconds() / 3600
    _idx = collections.defaultdict(list)
    for _, r in _cw.iterrows():
        _idx[str(r.pressNo)].append((r.startTime, r.endTime))
    _eaten = 0.0
    for _, r in cure.iterrows():
        for a, b in _idx.get(str(r.pressNo), []):
            o = (min(r.endTime, b) - max(r.startTime, a)).total_seconds() / 3600
            if o > 0.01:
                _eaten += o
    rows += [("  2. MOULD-CHANGE PRESS TIME IS DOUBLE-PROMISED",
              f"{_eaten:.0f} h of {_cw['h'].sum():.0f} h  ({100*_eaten/_cw['h'].sum():.0f}%)",
              f"The plan reserves {len(_cw)} blocks for mould changes and cleaning. The scheduler "
              f"DELETES them and cures tyres inside those windows. The press cannot do both.")]
rows += [
    ("  3. TYRES CURED WITH NO GREEN TYRE",
     f"{int(short['qty'].sum()):,}" if len(short) else "0",
     "GT 2568 HT2 and GT 1482 UHL have NO proc_time in routing.csv. Their green tyres are NEVER "
     "BUILT -- but the presses cure them, and every '% cured' figure above INCLUDES them. "
     "SUBTRACT BEFORE QUOTING."),
    ("  4. MASTER MIXING IS NOT SCHEDULED", "~1,768,000 kg unsourced",
     "The scheduler assumes master compound is 'always available'. 4 Banburys (270M, 430-1, 430-2, "
     "440M) are idle all month. ~70% of the master compound the schedule consumes is never made. "
     "It CANNOT be switched on: MTCM313 and TBA827 have no proc_time in routing.csv."),
    ("  5. SEVERED DAG EDGES -- the '0 negative-gap' number is narrower than it looks",
     "463 orphan lots",
     "phase3's aging filter SEVERS producer->consumer edges whose window does not fit; phase5 then "
     "force-places the orphans. Those dependencies have NO EDGE, so they are invisible to the "
     "precedence and material gates. A CONSTRAINT DELETED IS NOT A CONSTRAINT SATISFIED."),
    ("  6. REWORK IS NOT CHARGED", "801 -> ~101% of 720 h",
     "Material that rots is never re-made. If the plant remade the Steel Belt that expires, BELT "
     "CUTTER 801 (ONE machine, no alternate) needs MORE than 720 h. The schedule only looks "
     "feasible because it never pays for the rework."),
    ("  7. PRESS OEE", "100% assumed",
     "The incoming curing plan implies a median of exactly 2.000 tyres per cycle on a 2-cavity "
     "press, and budgets 0.64% non-productive time. Real is 15-18%. At 85% OEE, 86 presses make "
     "~352,000 tyres, not 366,902."),
    ("  8. MACHINE HOURS: 02/04 EXCLUDE CHANGEOVER", "665 h gap",
     "03_MACHINE_LOAD uses busy_hours (WITH changeover). 02_COMPONENT_SCHEDULE and the "
     "COMPONENT_TIME tab sum duration_h (WITHOUT). Belt cutter 801: 572.7 h vs 413.3 h -- a 27.8% "
     "understatement. USE 03 FOR CAPACITY."),
]
_dead = []
rows += [
    ("  REWORK IS NOT CHARGED", "see 05/06",
     "Material that rots is never re-made in this schedule. If the plant actually remade "
     "the Steel Belt that expires, BELT CUTTER 801 (one machine, no alternate) needs MORE "
     "than 720 h. The plan only looks feasible because it never pays for rework."),
    ("  PRESS OEE", "100% assumed",
     "The incoming curing plan implies a median of 2.000 tyres per cycle on a 2-cavity "
     "press -- i.e. 100% OEE, 0.64% non-productive time. Real is 15-18%."),
]
summary = pd.DataFrame(rows, columns=["", "value", "note"])
with pd.ExcelWriter(os.path.join(OUT, "04_SUMMARY.xlsx"), engine="openpyxl") as w:
    summary.to_excel(w, sheet_name="SUMMARY", index=False)
    it = s.groupby("item_type").agg(lots=("lot_id", "size"),
                                    machine_h=("duration_h", "sum"),
                                    qty=("lot_qty", "sum"),
                                    uom=("lot_uom", "first"),
                                    first=("scheduled_start", "min"),
                                    last=("scheduled_finish", "max"))
    it["%_of_all_machine_h"] = (100 * it["machine_h"] / it["machine_h"].sum()).round(1)
    it.sort_values("machine_h", ascending=False).to_excel(w, sheet_name="COMPONENT_TIME")
print("  04_SUMMARY.xlsx")

# ---------------------------------------------------------------- 05/06
if len(short):
    short.to_csv(os.path.join(OUT, "05_KIT_SHORTFALL.csv"), index=False)
    print("  05_KIT_SHORTFALL.csv")
for src, dst in [("phase6_expired_opening_wip.csv", "06_EXPIRED_OPENING_WIP.csv"),
                 ("phase6_wip_reconciliation.csv", "07_WIP_RECONCILIATION.csv")]:
    p = _p("outputs2", src)
    if os.path.exists(p):
        shutil.copy(p, os.path.join(OUT, dst))
        print(f"  {dst}")

# ---------------------------------------------------------------- README
open(os.path.join(OUT, "README.txt"), "w", encoding="utf-8").write(f"""\
CTP CHENNAI (PCR) -- PRODUCTION SCHEDULE
========================================
Generated from ctp_v6_v2 (the v6_wave_p2 algorithm, with its defects fixed).

  PLAN                366,902 tyres | 720 h (30 days) | {plan.pressNo.nunique()} presses
                      2026-06-01 07:00  ->  2026-07-01 07:00
  LEAD TIME TAKEN     {lead} hours
  LAST TYRE CURED     {last}
  MAKESPAN (100%)     {mk:.2f} days   ({mk-30:+.2f} vs the 30-day plan)

  by day 30           {100*cured[30]/PLAN_TYRES:.2f}%
  by day 31           {100*cured[31]/PLAN_TYRES:.2f}%
  by day 32           {100*cured[32]/PLAN_TYRES:.2f}%

FILES
  01_CURING_SCHEDULE.xlsx     what each press cures, and when. THE ANSWER.
                              + PER_PRESS (starvation per press)
                              + DAILY_OUTPUT (the cure ramp)
  02_COMPONENT_SCHEDULE.xlsx  what each machine makes, and when. One tab per key component.
  03_MACHINE_LOAD.xlsx        TRUE utilisation (busy / 720 h), by machine and by department.
  04_SUMMARY.xlsx             the KPIs -- AND THE CAVEATS. Read the caveats.
  05_KIT_SHORTFALL.csv        tyres cured with NO green tyre (the declared routing hole).
  06_EXPIRED_OPENING_WIP.csv  opening stock already past its shelf life at plan start.

!! THREE THINGS TO KNOW BEFORE YOU QUOTE ANY NUMBER

1. {int(short['qty'].sum()) if len(short) else 0:,} TYRES ARE CURED WITH NO GREEN TYRE.
   GT 2568 HT2 and GT 1482 UHL have NO proc_time in routing.csv. Their green tyres are
   never built -- but the presses still cure them, and the "% cured" figure INCLUDES them.
   SUBTRACT BEFORE QUOTING. To close it the plant must supply ONE number: GT 2568 HT2's
   cycle time (its machine 3409 is already in the file; peer green tyres run 39.5-82 SEC).

2. REWORK IS NOT CHARGED. Material that rots on the rack is never re-made in this schedule.
   If the plant actually remade the Steel Belt that expires, BELT CUTTER 801 -- ONE machine,
   no alternate -- needs MORE THAN 720 HOURS. The schedule only looks feasible because it
   never pays for the rework. This is real and it is not visible in any KPI.

3. THE INCOMING CURING PLAN ASSUMES 100% PRESS OEE. Its implied rate is a median of exactly
   2.000 tyres per cycle on a 2-cavity press, and it budgets 0.64% non-productive time.
   Real is 15-18%. At a realistic 85% OEE, 86 presses make ~352,000 tyres, not 366,902.
   Six presses (4812/4813/4816/4837/4838/5206) are in routing.csv but NOT in the plan.

FULL RECORD: ctp_v6_v2/CHANGELOG.md  (every change, why, what it cost, what it bought)
""")
print("  README.txt")

# restore config
open(_p("config.yaml"), "w", encoding="utf-8").write(cfg)
print(f"\n  WRITTEN -> {OUT}")
print(f"  MAKESPAN (100% cured): {mk:.2f} days   |   lead time: {lead} h")
