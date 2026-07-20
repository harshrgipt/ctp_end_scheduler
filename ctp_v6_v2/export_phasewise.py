"""
export_phasewise.py -- write EVERY phase's output into the schedule folder.

Adds to CTP_SCHEDULE_<lead>h/:
    PHASEWISE/
        00_INPUTS/            the exact inputs the run consumed
        PHASE0_VALIDATE/      input gate + findings
        PHASE1B_DEMAND/       BOM explosion -> gross demand
        PHASE1_5_WAVES/       the wave buckets
        PHASE1C_NETTING/      WIP netting -> NET demand
        PHASE2_LOTS/          lot sizing
        PHASE3_DAG/           the precedence graph
        PHASE4_CPM/           earliest/latest times per lot
        PHASE5_PLACEMENT/     the component schedule + machine load
        PHASE6_CURING/        the final curing schedule
        RUN_LOG.txt           the full console output of the run
        00_READ_ME_FIRST.txt  what each phase does and what to look at

Run AFTER export_schedule.py (it reuses that run's outputs2/).
    python export_phasewise.py [--lead 0|24]
"""
import os, sys, shutil, subprocess
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
lead = 0
if "--lead" in sys.argv:
    lead = int(sys.argv[sys.argv.index("--lead") + 1])
ROOT = os.path.join(os.path.dirname(HERE), f"CTP_SCHEDULE_lead{lead}h")
OUT = os.path.join(ROOT, "PHASEWISE")

if not os.path.isdir(ROOT):
    sys.exit(f"{ROOT} not found -- run export_schedule.py --lead {lead} first")


def _p(*a):
    return os.path.join(HERE, *a)


# ---- re-run at this lead so the phase outputs match the schedule we exported ----
import re
cfg = open(_p("config.yaml"), encoding="utf-8").read()
open(_p("config.yaml"), "w", encoding="utf-8").write(
    re.sub(r"^schedule_open_h\s*:.*$", f"schedule_open_h:         {lead}", cfg, flags=re.M))
print(f"  re-running the full pipeline at schedule_open_h = {lead} ...")
env = dict(os.environ, PYTHONIOENCODING="utf-8")
r = subprocess.run([sys.executable, "run_pipeline.py"], cwd=HERE,
                   capture_output=True, text=True, encoding="utf-8", env=env)
open(_p("config.yaml"), "w", encoding="utf-8").write(cfg)      # restore
if r.returncode != 0:
    print(r.stdout[-3000:])
    sys.exit("pipeline FAILED")

os.makedirs(OUT, exist_ok=True)
open(os.path.join(OUT, "RUN_LOG.txt"), "w", encoding="utf-8").write(r.stdout)

# --------------------------------------------------------------- the map
PHASES = [
    ("00_INPUTS", "The exact inputs this run consumed", "inputs", [
        ("plan.csv",             "THE DRUM. The curing plan we must hit: press, SKU, shift, qty, cycle time."),
        ("bom.csv",              "What each tyre is made of. `grand_parent` says WHICH component consumes each slice -- rows differing only by it must be SUMMED."),
        ("routing.csv",          "How each item is made: machine, proc_time, UOM, efficiency, transfer time. ONE operation per item."),
        ("aging_master.csv",     "MinAging / MaxAging (shelf life) per item code."),
        ("itemtype_master.csv",  "ItemCode -> ItemType."),
        ("inventory.csv",        "Opening WIP on the floor, with produced_time (so we can age-check it)."),
        ("mpq.csv",              "Minimum run quantities. CTP has NO maximum."),
        ("changeover_matrix.csv","Plant changeover times, keyed on the matrix's LINE NAME (bridged to machine IDs in config)."),
    ]),
    ("PHASE0_VALIDATE", "Validate the inputs. REPORT ONLY -- it changes nothing.",
     "outputs", [
        ("phase0_data_validation.xlsx", "EVERY data-quality finding. Read this FIRST -- it names the missing proc_times, the blank cells, and the items with no aging row."),
        ("mg_assignment.csv",           "Machine-group assignment. CTP has a single-variant BOM, so v6's MG filter is a NO-OP here."),
     ]),
    ("PHASE1B_DEMAND", "Explode the BOM: 366,902 tyres -> component demand, per block.",
     "outputs2", [
        ("phase1_demand_updated.csv.gz", "GROSS demand. Every component, every curing block. THE DEMAND GATE guards this -- it now FAILS on a halved demand, a broken SKU, or a blank child_quantity."),
     ]),
    ("PHASE1_5_WAVES", "Slice the horizon into waves. Every lot belongs to one.",
     "outputs", [
        ("phase1_5_waves.csv",         "The wave buckets."),
        ("phase1_5_block_to_wave.csv", "Which wave each curing block falls in."),
     ]),
    ("PHASE1C_NETTING", "Net the opening WIP out of the demand. NOW CHRONOLOGICAL (earliest need first) and AGE-CHECKED.",
     "outputs2", [
        ("phase1_demand_NET_updated.csv.gz", "NET demand = gross - usable WIP. This is what the plant must actually make."),
     ]),
    ("PHASE2_LOTS", "Turn net demand into LOTS: batch sizes, durations, aging windows, eligible machines.",
     "outputs2", [
        ("phase2_lots_updated.csv",       "THE LOT TABLE. Every row is a job. min/max aging, first/last need, eligible machines."),
        ("phase2_lot_blocks_updated.csv.gz", "Which curing blocks each lot serves."),
        ("phase2_lot_skus_updated.csv",   "Which SKUs each lot serves."),
     ]),
    ("PHASE3_DAG", "Build the precedence graph. Producer -> consumer.",
     "outputs2", [
        ("phase3_dag_edges_updated.csv",   "EVERY EDGE. A consumer cannot start before its producers finish. NOTE: the edge carries NO QUANTITY -- that is a known limitation."),
        ("phase3_lot_degrees_updated.csv", "In/out degree per lot."),
     ]),
    ("PHASE4_CPM", "Critical path. Earliest and latest each lot may start/finish. CAPACITY-BLIND by design.",
     "outputs2", [
        ("phase4_lot_times_updated.csv",           "EST / EFT / LST / LFT / slack per lot. LFT is what the dispatcher now sorts on."),
        ("phase4_aging_violations_updated.csv",    "Lots whose aging window is infeasible on the CPM times."),
        ("phase4_aest_window_by_itype_updated.csv","The AEST window per item type."),
     ]),
    ("PHASE5_PLACEMENT", "Place every lot on a real machine at a real time. THE SCHEDULER.",
     "outputs2", [
        ("phase5_schedule_updated.csv",            "THE COMPONENT SCHEDULE. lot -> machine -> start -> finish."),
        ("phase5_machine_utilization_updated.csv", "Busy hours per machine. Use `true_utilisation_%` -- the old `utilisation_%` divides by itself."),
        ("phase5_floor_schedule_updated.csv",      "The floor view (components + curing)."),
        ("building_debug.csv",                     "Green-tyre building: which lot went to which TBM, and why."),
     ]),
    ("PHASE6_CURING", "Re-time the presses against the kit that actually exists. THE ANSWER.",
     "outputs2", [
        ("phase6_curing_revision_updated.csv", "THE CURING SCHEDULE. + kit_status (READY/SHORT), green_age_h, past_horizon."),
        ("phase6_changeover_windows.csv",      "The 105 mould-change / cleaning blocks (356 h) the plan reserves -- and that phase6 DELETES."),
        ("phase6_expired_opening_wip.csv",     "Opening green tyres already past their 24 h shelf life at t=0. Real scrap."),
        ("phase6_wip_reconciliation.csv",      "phase1c vs phase6: who netted what, and the 6 genuinely double-counted tyres."),
     ]),
]

readme = ["CTP SCHEDULER -- PHASE BY PHASE",
          "=" * 60,
          f"Lead time taken: {lead} hours",
          "",
          "The pipeline runs in this order. Each phase reads the previous one's output.",
          ""]

for folder, what, src, files in PHASES:
    d = os.path.join(OUT, folder)
    os.makedirs(d, exist_ok=True)
    readme += [f"{folder}", f"    {what}"]
    lines = [f"{folder}", "=" * len(folder), "", what, "", "FILES", "-----"]
    n = 0
    for fn, desc in files:
        p = _p(src, fn)
        if os.path.exists(p):
            shutil.copy(p, os.path.join(d, fn))
            lines += [f"  {fn}", f"      {desc}", ""]
            readme += [f"      {fn}"]
            n += 1
    open(os.path.join(d, "README.txt"), "w", encoding="utf-8").write("\n".join(lines))
    print(f"  {folder:<22} {n} files")
    readme.append("")

readme += [
    "",
    "WHAT CHANGED FROM v6 -- AND WHY",
    "-" * 60,
    "  phase0, phase1_5   BYTE-IDENTICAL to BTP v6. Untouched.",
    "  phase1b            the demand gate was HOLLOW (it validated the wrong DataFrame and",
    "                     passed while a blank child_quantity zeroed 86% of metre demand).",
    "  phase1c            netted PRO-RATA instead of chronologically, and never age-checked",
    "                     the opening WIP (it under-built 441 tyres against DEAD stock).",
    "  phase2             efficiency + transfer time from the routing; BOM rows SUMMED (v6",
    "                     gave a 2-belt tyre 1 belt's rubber); an unknown UOM now RAISES.",
    "  phase3             was NON-DETERMINISTIC (a set of strings iterated in hash order).",
    "  phase5             the building line was laid out BY A COIN TOSS (same hash bug);",
    "                     the cold start dispatched ALPHABETICALLY; the predecessor model",
    "                     never summed quantity, so 44 lots started with material that did",
    "                     not exist. Building had NO TIME DIMENSION.",
    "  phase6             THE 21-DAY BUG: the kit pool was drained in ALPHABETICAL PRESS",
    "                     ORDER, not time order. v6's OWN docstring says 'consume them",
    "                     chronologically'. Renaming the presses used to change the makespan",
    "                     by 4.2 days. It no longer does.",
    "",
    "  FULL RECORD: ctp_v6_v2/CHANGELOG.md -- every change, why, what it cost, what it bought.",
    "",
    "RUN_LOG.txt holds the complete console output of this run, including every warning.",
]
open(os.path.join(OUT, "00_READ_ME_FIRST.txt"), "w", encoding="utf-8").write("\n".join(readme))
print(f"\n  WRITTEN -> {OUT}")
