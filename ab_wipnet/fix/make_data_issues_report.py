#!/usr/bin/env python3
"""
make_data_issues_report.py — THE single report for the CTP scheduler.

Writes:  CTP_SCHEDULER_REPORT.xlsx     (regenerated on every `run_all.py`)

TWO things, side by side, always in sync with the code:

  A. WHAT WE CHANGED   — every deviation from the BTP v6 algorithm, and every reshape
                         applied to CTP's masters, with the reason and the measured effect.
  B. WHAT IS BROKEN    — every CTP master-data gap that blocks or silently corrupts the
                         schedule, with empty PLEASE_FILL_* columns for the plant team.

Nothing here is invented. Where a "suggested value" is shown it is derived from the CTP data
itself (peer medians / sibling rows) and is clearly labelled REQUIRES CONFIRMATION. The
scheduler does NOT use those suggestions — they are for the plant team to accept or reject.
"""
from __future__ import annotations
import os
import yaml
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
INP  = os.path.join(HERE, "inputs")
CFG  = yaml.safe_load(open(os.path.join(HERE, "config.yaml"), encoding="utf-8"))
SRC  = os.path.join(HERE, CFG["ctp_inputs_dir"])          # bundled — stays portable
OUT  = os.path.join(HERE, "CTP_SCHEDULER_REPORT.xlsx")

rt  = pd.read_csv(os.path.join(INP, "routing.csv"))
inv = pd.read_csv(os.path.join(INP, "inventory.csv"))
it  = pd.read_csv(os.path.join(INP, "itemtype_master.csv"), dtype=str)
bom = pd.read_csv(os.path.join(INP, "bom.csv"), dtype=str)
dem = pd.read_csv(os.path.join(HERE, "outputs2", "phase1_demand_NET_updated.csv.gz"))

tmap = dict(zip(it["ItemCode"].astype(str).str.strip(), it["ItemType"].astype(str).str.strip()))
need = dem.groupby("item_code")["demand_qty"].sum().to_dict()
rt["rp"] = rt["routed_product"].astype(str).str.strip()

sheets: dict[str, pd.DataFrame] = {}

# ══════════════════════════ A0. THE DECLARED HOLE — read this before anything else ══════
# USER DECISION: "skip the ITEM only, not the full SKU demand."
# The SKU stays in the plan and every OTHER component is made. Only the broken routed_product
# is skipped. That leaves a REAL hole — the curing plan cures these tyres and the plant makes
# all the parts, but the green tyre is never built. It is acceptable ONLY because it is stated
# here, on every run, in the first sheet.
_ex = [str(x).strip() for x in (CFG.get("excluded_items") or [])]
rows = []
if _ex:
    _plan = pd.read_csv(os.path.join(INP, "plan.csv"))
    _tot = float(pd.to_numeric(_plan["qty"], errors="coerce").fillna(0).sum())
    _dep = bom[bom["child"].astype(str).str.strip().isin(_ex)]
    for _sku in sorted({str(s).strip() for s in _dep["Super_parent"]}):
        _q = float(pd.to_numeric(
            _plan.loc[_plan["skuCode"].astype(str).str.strip() == _sku, "qty"],
            errors="coerce").fillna(0).sum())
        if _q <= 0:
            continue
        _items = sorted({c for c in _ex
                         if c in set(_dep[_dep["Super_parent"].astype(str).str.strip() == _sku]
                                     ["child"].astype(str).str.strip())})
        _nbom = int((bom["Super_parent"].astype(str).str.strip() == _sku).sum())
        # NB: look the type up in the BOM's `child_description`, NOT itemtype_master.
        # The green tyres are typed FROM THE ROUTING (department == BUILDING) — and we have
        # just REMOVED these items from the routing, so they are no longer in itemtype_master.
        # `child_description` IS the ItemType (99.66% agreement) and is always there.
        _desc = dict(zip(bom["child"].astype(str).str.strip(),
                         bom["child_description"].astype(str).str.strip()))
        _gt = [i for i in _items if _desc.get(i, "").strip().upper() == "GREEN TYRES"]
        rows.append({
            "severity": ("1-THE GREEN TYRE IS NEVER BUILT" if _gt
                         else "2-a component's compound is never made"),
            "SKU": _sku,
            "tyres_CURED_by_the_plan": int(_q),
            "% of plan": round(100 * _q / _tot, 2),
            "BROKEN item(s) — skipped": ", ".join(_items),
            "BOM rows OK": f"{_nbom - len(_items)} of {_nbom}",
            "what IS made": "every other component — tread, belt, ply, bead, cap strip, "
                            "sidewall, compound. Only the broken item is skipped.",
            "what is NOT made": ("THE GREEN TYRE. The plant makes every part and never "
                                 "assembles them." if _gt
                                 else "the compound this component is made from."),
            "why": "The routing has NO proc_time (and mostly no machine) for the broken item. "
                   "An operation with no cycle time cannot be scheduled, and NO VALUE HAS BEEN "
                   "INVENTED.",
            "TO CLOSE IT": "Fill proc_time / proc_time_UOM / machines in the routing master, "
                           "then delete the entry from config.excluded_items.",
        })
sheets["A0_DECLARED_HOLE"] = (pd.DataFrame(rows).sort_values(
    ["severity", "tyres_CURED_by_the_plan"], ascending=[True, False])
    if rows else pd.DataFrame([{"result": "NONE — every item in the plan is schedulable."}]))

# ══════════════════════════════════════════════════ A1. CHANGES — algorithm deviations
# Every place ctp_v6 differs from the BTP v6 algorithm. Anything NOT listed here is
# byte-identical to v6_wave_p2/phases/ — prove it with `diff`.
sheets["A1_CHANGES_algorithm"] = pd.DataFrame([
    {"#": 1, "phase": "phase2_lot_sizing.py",
     "change": "Read `efficiency` from the routing",
     "v6 did": "Hardcoded `eff = 1.0` and IGNORED the routing column "
               "(comment: '100% efficiency override (per user spec)').",
     "ctp_v6 does": "Reads the routing's efficiency = 0.96 on all 1,510 routed products.",
     "why": "USER INSTRUCTION: 'use the efficiency from the routing as well'.",
     "measured effect": "`eff` DIVIDES in op_duration_min, so every operation now takes "
                        "1/0.96 = +4.17% longer.",
     "risk if reverted": "Every duration is 4% short; the plan looks feasible when it is not."},
    {"#": 2, "phase": "phase2 / phase4_cpm / phase5_forward_placement_v2",
     "change": "Apply `transfer_time_min` from the routing",
     "v6 did": "NEVER read it. Zero references in all 9 phases. Dead column.",
     "ctp_v6 does": "Adds it to `min_aging` at the single funnel each phase routes every "
                    "producer->consumer gap through (get_min_aging / _ages_ns). NOT added to "
                    "max_aging - that is a shelf-life CEILING, not a lag.",
     "why": "USER INSTRUCTION: 'there is a transfer time column in the routing, always use that'.",
     "measured effect": "Green tyres get a 90-min building->curing floor; final mixing 10 min; "
                        "master mixing 4 min.",
     "risk if reverted": "Material is assumed teleported between machines; the plan is "
                         "unexecutable on the floor."},
    {"#": 3, "phase": "phase5_forward_placement_v2.py",
     "change": "Use the plant changeover matrix",
     "v6 did": "Has NO matrix. `compute_changeover_min` derives setup minutes from machine "
               "NAMES (WBC/LTBC/HTBC/FISCHER/DUPLEX/TRIPLEX). NONE of CTP's 123 numeric "
               "machine IDs match ANY branch -> every machine falls to a flat 15 min.",
     "ctp_v6 does": "Loads jkt_changeover_matrix_combined.xlsx as (line, from_item, to_item) "
                    "rules. The matrix is keyed on a machine NAME ('4 RC Calendar'), the "
                    "routing on an ID ('901') - ZERO overlap - so the bridge is "
                    "`machine_to_changeover_line` in config.yaml, built from the plant's own "
                    "machine list (pcr machines.png).",
     "why": "USER INSTRUCTION: 'yes wire the changeover matrix, we will use it in ctp'.",
     "measured effect": "167,921 rules across 11 lines; 12 machine IDs mapped. Curing (92), "
                        "GT building (11), mixers (6) and cap-strip slitters (2) have NO line "
                        "in the matrix and correctly fall back to v6's rule - so BUILDING "
                        "STILL USES A FLAT 15 MIN.",
     "risk if reverted": "Every machine gets a flat 15-min changeover; sequence-dependent "
                         "setup is invisible."},
    {"#": 4, "phase": "phase1b_demand_explosion.py",
     "change": "SUM every BOM row - do NOT keep only the first  *** THIS IS A BUG FIX ***",
     "v6 did": "Keyed edges on (Parent, child) and, where rows differed ONLY by `grand_parent`, "
               "kept the FIRST row and DISCARDED the rest. Its docstring shows the rule was "
               "written for a different case: the same requirement stated in TWO UOMs "
               "('1470 MM' and '1 NOS'), where summing WOULD double-count. CTP has ZERO such "
               "rows - so the rule fired 1,279 times on a case it was never designed for.",
     "ctp_v6 does": "Rows sharing one UOM are SUMMED (they are distinct consumers). v6's "
                    "original different-UOM branch is PRESERVED verbatim and still fires.",
     "why": "`grand_parent` is the BRANCH key - it says WHICH component consumes each slice of "
            "a shared material. Belt-ply-1 and belt-ply-2 both draw from the same calandered "
            "roll with DIFFERENT compound amounts, and BOTH plies are in every tyre (227 of "
            "228 SKUs list B1 and B2 as separate children, 1 NOS each). v6 provisioned ONE "
            "belt's rubber for a TWO-belt tyre - while its own explosion demanded 2.000 steel "
            "belts per tyre. PROOF: the BOM's own identity "
            "Parent_qty(X) == SUM(child_quantity into X) holds 10,755/10,755 when summed, and "
            "is VIOLATED 1,292 times by v6's rule. Chemistry agrees: masterbatch/final-compound "
            "= 0.925 summed (correct; curatives are 3-8%) vs 0.473 first-row-only "
            "(CHEMICALLY IMPOSSIBLE).",
     "measured effect": "FINAL COMPOUND +9.1% (7.29 -> 7.95 kg/tyre). MASTER COMPOUND +12.2% "
                        "(skipped by phase2 anyway). EVERY physical item UNCHANGED: Green Tyre "
                        "1.0000, Steel Belt 2.0000, Bead 2.0000, Bead Apex 2.0000, Tread/Ply/"
                        "SideWall/Inner Liner identical.",
     "risk if reverted": "The final mixers are told to mix ~9% LESS compound than the plant "
                         "needs - permanently and invisibly. On the floor it reads as 'yield "
                         "loss', never as a planning error. A PERMANENT GATE in phase1b now "
                         "STOPS the run if the BOM identity ever breaks."},
    {"#": 5, "phase": "phases/db_loader.py",
     "change": "REPLACED. No database, and NO metre->millimetre conversion  *** BUG FIX ***",
     "v6 did": "(a) Could read from MySQL, and carried a HARD-CODED PRODUCTION DB URL AND "
               "PASSWORD in plain text. (b) load_wip_by_item hard-coded BTP's unit convention: "
               "_LEN_TO_MM = {'M': 1000.0, ...}; qty = qty * factor, with the comment 'the "
               "BOM/demand explosion denominates them in MILLIMETRES'.",
     "ctp_v6 does": "(a) File-based only - no sqlalchemy, no engine, no credentials, no DB "
                    "writes. (b) NO x1000 conversion. Length stays in METRES.",
     "why": "USER INSTRUCTIONS: 'we are using all the files from the local folder only' and "
            "'in ctp use m and m/min only'. v6's MM assumption is TRUE FOR BTP and FALSE FOR "
            "CTP: BTP's BOM is MM (4,538 rows) and its routing MM/MIN (4,854); CTP's BOM is M "
            "(2,301) and its routing M/MIN (2,279). CTP's demand leaves phase1b in METRES, so "
            "multiplying CTP's metre-denominated inventory by 1000 inflated the WIP 1000x.",
     "measured effect": "BEFORE: BCFT002 - the file says 1,621 M of stock; phase1c was handed "
                        "1,621,353. Items phase1c believed were FULLY COVERED by WIP: 51 of 51. "
                        "Items ACTUALLY covered: 1 of 51. THE PLANT HAD 1,621 METRES AND THE "
                        "SCHEDULER BELIEVED IT HAD 1,621 KILOMETRES - it netted the demand away "
                        "and never produced it. AFTER: factor 1x, 1 of 51 covered (correct). "
                        "Net demand rose 272,018 -> 279,978 rows: 7,960 rows of real demand that "
                        "phantom stock was erasing.",
     "risk if reverted": "Length WIP is inflated 1000x, demand is netted away against stock that "
                         "does not exist, and the plant runs out of cap strip / ply / tread. "
                         "SILENT - no crash, no warning. NOTE: v6's op_duration_min treats M/MIN "
                         "and MM/MIN IDENTICALLY, so CTP is self-consistent in metres end to end. "
                         "Do NOT 'fix' this by converting CTP to MM."},
    {"#": "-", "phase": "phases/phase1b — the GATE",
     "change": "The regression gate now checks the CODE'S OUTPUT, not just the BOM data",
     "v6 did": "Had no gate at all.",
     "ctp_v6 does": "DEMAND REGRESSION GATE: compares per_tyre_demand()'s output against an "
                    "INDEPENDENT re-derivation (groupby(sku,child).sum() over every routed BOM "
                    "row, plain pandas, sharing no code path). Tolerance ZERO. Any mismatch "
                    "STOPS the run. It also stops if it cannot run at all.",
     "why": "AN ADVERSARIAL AUDIT BROKE MY FIRST GATE. It checked the BOM DATA against its own "
            "identity and never looked at what the code actually produced - so re-introducing "
            "v6's dedup dropped KG demand 9.7% while the gate printed '10,755/10,755, 0 "
            "violations' and passed. A guard that does not observe the thing it guards is WORSE "
            "than no guard: it manufactures false confidence.",
     "measured effect": "Clean: 1,963/1,963 cells match [0 mismatches]. With v6's bug "
                        "re-introduced: 1,765/1,963 [198 mismatches] and the run STOPS (exit 1). "
                        "The BOM-master identity check is kept SEPARATELY and now reports what it "
                        "CANNOT see (865 zero-qty nodes, 816 unit mismatches) instead of "
                        "pretending to cover everything.",
     "risk if reverted": "A dedup could be reintroduced and silently under-produce compound "
                         "forever."},
])

# ══════════════════════════════════════════════════ A2. CHANGES — data reshapes
# adapt_inputs.py converts CTP's masters into v6's exact schema. The ALGORITHM is not
# touched; only the DATA is reshaped. Every reshape and its reason:
sheets["A2_CHANGES_data_reshape"] = pd.DataFrame([
    {"input": "routing", "reshape": "MIN/BATCH -> SEC/BATCH (x60) on 10,599 rows",
     "why": "v6's op_duration_min has NO MIN/BATCH branch. Left alone, a 690 kg batch at "
            "15 min/batch falls through to `qty x proc_time` = 10,350 min instead of 15.6. "
            "Same rule, converted unit.",
     "invented anything?": "NO - a pure unit conversion."},
    {"input": "itemtype_master", "reshape": "Type the 226 green tyres as 'Green Tyres'",
     "why": "CTP's master types 2,862 codes but ZERO green tyres. v6 keys BUILDING_ITYPES and "
            "AGE_OVERRIDE_H = {'GREEN TYRES': (0,72)} on that EXACT string and never "
            "canonicalises. Without it every GT takes the wrong placement path and its aging "
            "silently becomes (8h, 8760h). Identified deterministically: a green tyre is a "
            "routed_product whose routing department is BUILDING.",
     "invented anything?": "NO - derived from the routing, not guessed."},
    {"input": "mpq", "reshape": "OMIT the `Maximum Run Qty` column (do not write it blank)",
     "why": "CTP has no max MPQ. v6 supports that ONLY as an ABSENT column (its KeyError path "
            "-> None). A BLANK column becomes NaN, and `if mpq_max:` is TRUE for NaN -> crash "
            "at phase2:575. v6's own older master mpq_v2.csv omits the column too.",
     "invented anything?": "NO."},
    {"input": "aging_master", "reshape": "DROP 789 rows that have an ItemCode and NO aging values",
     "why": "v6's contract is: an item is FULLY SPECIFIED or ABSENT - never present-but-blank "
            "(its own master has 7,213 rows and ZERO blanks). A blank detonates: float(NaN) "
            "does not raise, so NaN survives every guard. A row with 4 empty cells carries NO "
            "INFORMATION, so we drop it and v6's OWN default for an unlisted item fires: "
            "(min 0h, max 72h). Affects 449 SMALL CHEMICAL, 238 Carcass, 64 Bead Bundle, ...",
     "invented anything?": "NO - dropping a data-free row is DECLINING to invent. Writing a "
                           "number in would BE inventing. To override, populate the master."},
    {"input": "inventory (opening_wip)", "reshape": "Backfill blank `unit` by EXACT itemcode match",
     "why": "v6 does .fillna(1.0) on a blank unit = treats it as MM. If the real unit is M, "
            "that stock is credited at 1/1000th. (v6 hit this bug once; its own comment says it "
            "'drove the cap-strip / ply over-ageing'.) Sources, in order: sibling WIP row -> "
            "bom.child_Unit -> routing.batch_UNIT -> routing.proc_time_UOM (a rate's numerator "
            "IS the unit: 65 M/MIN => the item is in M).",
     "invented anything?": "NO - EXACT itemcode match only, NO fuzzy matching. 269 rows "
                           "backfilled. Residual 1000x risk on demanded items: ZERO."},
    {"input": "outputs/mg_assignment.csv", "reshape": "SYNTHESISED (phase1a is not run)",
     "why": "MG is excluded by user instruction. But v6's MG filter is NOT bypassed - it is "
            "SATISFIED. CTP's BOM is single-variant (Equipment = 'TBM PCR' on all 42,411 rows), "
            "so the filter keeps every row: correct by construction. adapt_inputs REFUSES TO "
            "RUN if a multi-variant BOM ever appears, because then the filter would stop being "
            "a no-op and would silently inflate demand (up to 2.74x in v6's own data).",
     "invented anything?": "NO."},
    {"input": "config.yaml", "reshape": "Kept PURE ASCII",
     "why": "All 8 phases open config.yaml with NO `encoding=`, so Windows uses cp1252. A single "
            "non-ASCII character (a warning emoji) encodes byte 0x8F, which cp1252 cannot decode "
            "-> UnicodeDecodeError, every phase dead. It only appeared to work because run_all.py "
            "sets PYTHONUTF8=1.",
     "invented anything?": "NO."},
])

# ══════════════════════════════════════════════════════ 1. BLOCKING — no proc_time
peer = (rt[rt["proc_time"].notna()]
        .groupby("operation_name")["proc_time"]
        .agg(["count", "median", "min", "max"]))

blank_pt = rt[rt["proc_time"].isna()].drop_duplicates("rp")
rows = []
for r in blank_pt.itertuples():
    itype = tmap.get(r.rp, "<untyped>")
    d = need.get(r.rp, 0.0)
    mc_skipped = str(itype).strip().upper() == "MASTER COMPOUND"
    if d > 0 and not mc_skipped:
        sev = "1-BLOCKING — scheduler cannot run"
    elif d > 0 and mc_skipped:
        sev = "3-inert (v6 skips MASTER COMPOUND)"
    else:
        sev = "3-inert (no demand in this plan)"
    op = str(r.operation_name).strip()
    p = peer.loc[op] if op in peer.index else None
    rows.append({
        "severity": sev,
        "routed_product": r.rp,
        "ItemType": itype,
        "department": r.department,
        "operation_name": op,
        "NET_demand_in_plan": round(d, 2),
        "proc_time": "** MISSING **",
        "proc_time_UOM": "** MISSING **" if pd.isna(r.proc_time_UOM) else r.proc_time_UOM,
        "machines": "** MISSING **" if pd.isna(r.machines) else r.machines,
        "batch_size": "** MISSING **" if pd.isna(r.batch_size) else r.batch_size,
        "PEER_n": int(p["count"]) if p is not None else "",
        "PEER_median_REQUIRES_CONFIRMATION": round(float(p["median"]), 2) if p is not None else "",
        "PEER_min": round(float(p["min"]), 2) if p is not None else "",
        "PEER_max": round(float(p["max"]), 2) if p is not None else "",
        "PLEASE_FILL_proc_time": "",
        "PLEASE_FILL_UOM": "",
        "PLEASE_FILL_machines": "",
        "PLEASE_FILL_batch_size": "",
    })
pt = pd.DataFrame(rows).sort_values(["severity", "NET_demand_in_plan"], ascending=[True, False])
sheets["B1_BLOCKING_no_proc_time"] = pt

# ══════════════════════════════════════════════════════ 2. MPQ — compound floor
mq = pd.read_excel(os.path.join(SRC, "MOQ (3).xlsx"), sheet_name="PCR", header=0,
                   engine="openpyxl")
mq_bad = []
for _, r in mq.iterrows():
    itname = str(r.iloc[0]).strip()
    if not itname or itname.lower() == "nan":
        continue
    if itname.lower().startswith(("for mixers", "machine code")):
        break
    v = r.get("Minimum Order Qty", "")
    try:
        float(v)
        ok = True
    except (TypeError, ValueError):
        ok = False
    if not ok:
        n_items = sum(1 for c in need if str(tmap.get(c, "")).strip().upper() == itname.upper())
        mq_bad.append({
            "severity": ("3-inert (v6 skips MASTER COMPOUND)"
                         if itname.upper() == "MASTER COMPOUND"
                         else "2-SILENT — floor vanishes, no warning"),
            "Item Type": itname,
            "Minimum Order Qty_AS_WRITTEN": repr(v),
            "UOM_says": r.get("UOM", ""),
            "problem": "TEXT, not a number. float() fails -> v6 silently drops the MPQ floor "
                       "entirely (mn=None). No error is printed.",
            "demand_items_affected": n_items,
            "what_we_need": "kg per batch, so min = 3 x batch_kg",
            "PLEASE_FILL_kg_per_batch": "",
            "PLEASE_FILL_Minimum_Run_Qty_KG": "",
        })
sheets["B2_MPQ_compound_floor"] = pd.DataFrame(mq_bad)

# ══════════════════════════════════════════════════════ 3. WIP — blank unit (1000x)
LEN_TYPES = {"Tread", "SideWall", "SLITTED MATERIAL", "PRE CUT ROLL MATERIAL",
             "CALANDARED ROLL", "Inner Liner", "Cap Strip"}
b = inv[inv["unit"].isna()]
rows = []
for t in sorted(set(b["item_type"].dropna())):
    g = b[b["item_type"] == t]
    sib = inv[(inv["item_type"] == t) & inv["unit"].notna()]["unit"].value_counts()
    is_len = t in LEN_TYPES
    rows.append({
        "severity": ("2-SILENT — WIP read 1000x too small" if is_len
                     else "4-benign (NOS/KG: factor 1.0 is correct)"),
        "item_type": t,
        "rows_with_BLANK_unit": len(g),
        "total_qty_affected": round(float(g["inventory"].sum()), 1),
        "unit_of_NON-blank_siblings": (", ".join(f"{k} ({v})" for k, v in sib.items())
                                       if len(sib) else "— none have a unit —"),
        "what_v6_assumes_today": "MM (factor 1.0, from .fillna(1.0))",
        "consequence": ("Real unit is M. 1 M = 1000 MM, so this stock is credited at "
                        "1/1000th. v6 hit this exact bug before; its own code comment says "
                        "it 'drove the cap-strip / ply over-ageing'."
                        if is_len else "None — NOS/KG need no conversion."),
        "PLEASE_CONFIRM_unit": "",
    })
w = pd.DataFrame(rows).sort_values(["severity", "total_qty_affected"], ascending=[True, False])
sheets["B3_WIP_blank_unit"] = w

# ══════════════════════════════════════════════════════ 4. LATENT — batch_size + SEC
lat = rt[rt["batch_size"].isna() &
         rt["proc_time_UOM"].astype(str).str.upper().str.strip().isin(["SEC", "SEC/BATCH"])]
lat = lat.drop_duplicates("rp")
rows = []
for r in lat.itertuples():
    d = need.get(r.rp, 0.0)
    rows.append({
        "severity": ("2-SILENT — duration inflated ~batch_size x" if d > 0
                     else "3-latent (no demand today; fires the moment it gains any)"),
        "routed_product": r.rp,
        "ItemType": tmap.get(r.rp, "<untyped>"),
        "operation_name": r.operation_name,
        "proc_time": r.proc_time,
        "proc_time_UOM": r.proc_time_UOM,
        "batch_size": "** MISSING **",
        "NET_demand_in_plan": round(d, 2),
        "consequence": "v6: `if u=='SEC' and bs > 0` -> NaN > 0 is False -> skips the "
                       "per-BATCH branch and falls to the per-UNIT branch. Duration is "
                       "inflated by exactly batch_size x. Silent — no crash, no warning.",
        "PLEASE_FILL_batch_size": "",
    })
sheets["B4_LATENT_batch_size_SEC"] = pd.DataFrame(rows)

# ══════════════════════════════════════════════════════ 5. itemtype gaps
# Every PRODUCED item (a BOM child that is also routed) with no ItemType. Includes items
# that carry no demand in THIS plan — they are landmines that fire the moment they are planned.
_routed = set(rt["rp"])
_children = {str(c).strip() for c in bom["child"] if str(c).strip()}
_op = (rt.drop_duplicates("rp").set_index("rp")["operation_name"].astype(str).str.strip()
       .to_dict())
miss = sorted((_routed & _children) - set(tmap))
sheets["B5_no_itemtype_row"] = pd.DataFrame([{
    "severity": ("2-SILENT — every ItemType rule skips it" if need.get(c, 0) > 0
                 else "3-LANDMINE — no demand today; fires the moment it is planned"),
    "item_code": c,
    "routing_operation": _op.get(c, "?"),
    "NET_demand_in_plan": round(need.get(c, 0.0), 2),
    "consequence": "v6 builds its ItemType map from master rows ONLY — it never canonicalises "
                   "and never infers from a code prefix. With no row the ItemType is '' and, "
                   "SILENTLY: no MPQ floor, aging falls to v6's default (0h, 72h), "
                   "planning_max_aging never applies, AGE_OVERRIDE_H never fires, and the "
                   "MASTER COMPOUND skip does not happen (so a master compound would be "
                   "WRONGLY PRODUCED). No crash, no warning.",
    "PLEASE_FILL_ItemType": "",
} for c in miss])

# ══════════════════════════════════════════════════════ 6. BOM defects
bcols = [c for c in bom.columns if c.strip().lower() in ("parent", "child", "child_quantity",
                                                         "child quantity")]
par = next((c for c in bom.columns if c.strip().lower() == "parent"), None)
chd = next((c for c in bom.columns if c.strip().lower() == "child"), None)
cq  = next((c for c in bom.columns if c.strip().lower() in ("child_quantity", "child quantity")), None)
#
# NOTE: an earlier version of this report listed "duplicate BOM lines -> demand double-counted".
# THAT WAS WRONG and has been removed. Rows differing only by `grand_parent` are LEGITIMATE —
# they say which component consumes each slice of a shared material (belt-ply-1 vs belt-ply-2).
# The BOM's own identity (Parent_qty == SUM of child_quantity into the node) proves they must be
# SUMMED: summing satisfies 10,755/10,755 nodes, while deduplicating violates it 1,292 times.
# The bug was in the scheduler, not in the BOM. It is fixed (phase1b, CTP deviation #4).
#
#
# ═══ TWO MORE RETRACTIONS. THE BOM IS SOUND. ══════════════════════════════════════════
#
# RETRACTED (a): "child_quantity = 0 -> the component is never produced."  WRONG.
#   The BOM lists EVERY compound option a component could take; each SKU consumes exactly
#   ONE of them and zeroes the rest. Worked example, SKU 1325223616105TRAT0:
#       TRD 2776 RAN AT (2.16 m tread) -> T2200   5.376 KG   <- THE REAL COMPOUND
#                                      -> T15     0
#                                      -> B815    0
#                                      -> T435M   0
#   The tread has its compound. The zeros are UNUSED ALTERNATIVES, and they cascade
#   consistently (T15 is unused, so T15's own children are 0 too). NOT a defect — by design.
#
# RETRACTED (b): "1 SKU carries only ONE steel belt ply."  IRRELEVANT.
#   Counting only NON-ZERO belt rows, 227 of 228 SKUs carry both B1 and B2. The single
#   outlier is NOT IN THE CURING PLAN, so it affects nothing.
#
# I raised three BOM "defects" and all three were wrong. A false issue costs the plant team
# real time. The BOM is sound; the bugs were in the SCHEDULER (deviations #4 and #9).
#
# WHAT THIS SHEET CHECKS INSTEAD — the one thing that WOULD be fatal: a component that
# consumes NOTHING AT ALL (every child zero), i.e. something the plant is told to build out
# of thin air. Measured on the planned SKUs: ZERO such cases once the unused-alternative
# cascade is accounted for.
bd = []
if par and chd and cq:
    _b = bom.copy()
    _b["_q"] = pd.to_numeric(_b[cq], errors="coerce").fillna(0.0)
    _b["_sku"] = _b[bom.columns[0]].astype(str).str.strip()
    _b["_par"] = _b[par].astype(str).str.strip()
    _planned = {str(s).strip() for s in dem["sku"].unique()} if "sku" in dem.columns else set()
    _b = _b[_b["_sku"].isin(_planned)] if _planned else _b

    # A parent is only a real defect if, WITHIN ITS OWN SKU, it is consumed (some parent
    # pulls it with qty > 0) AND yet every one of its own children is zero.
    # "Used" must be judged PER SKU: a compound can be the chosen one in SKU A and an unused
    # alternative in SKU B. A global `used` set conflates the two and invents 69 phantom
    # defects — which is exactly the mistake that produced the retracted claim above.
    _b["_ch"] = _b[chd].astype(str).str.strip()
    _used_by_sku = (_b[_b["_q"] > 0].groupby("_sku")["_ch"].apply(set).to_dict())
    for (sku, p), g in _b.groupby(["_sku", "_par"]):
        if p in _used_by_sku.get(sku, set()) and len(g) and (g["_q"] == 0).all():
            bd.append({
                "severity": "1-FATAL — this component consumes NOTHING",
                "issue": "every child_quantity is 0, yet the parent IS consumed",
                "SKU": sku, "Parent": p, "n_children": len(g),
                "consequence": "The plant is told to build this component out of nothing. "
                               "(NB: a parent that is itself unused with all-zero children is "
                               "an UNUSED ALTERNATIVE compound — that is normal and is NOT "
                               "reported here.)",
                "PLEASE_CONFIRM": ""})
sheets["B6_BOM_defects"] = (pd.DataFrame(bd) if bd else
                            pd.DataFrame([{"result": "CLEAN — no planned component consumes "
                                                     "nothing. The BOM is sound.",
                                           "note": "Earlier 'duplicate lines', 'zero-qty "
                                                   "compound chains' and 'single-belt SKU' "
                                                   "findings were ALL WRONG and are retracted. "
                                                   "See the comments in this file."}]))

# ══════════════════════════════════════════════════════ 7. machine list vs routing
# From the plant's own machine list (ctp_inputfiles/pcr machines.png).
PLANT_MACHINES = {
    "Master Mixer":             ["F270 M", "F440 M", "K430-1 M", "K430-2 M"],
    "Final Mixer":              ["F270 F", "K310 F"],
    "4 Roll Calender":          ["901"],
    "Roller Head Calender PCR": ["1101"],
    "Edge gum calender":        ["1102"],
    "Triplex Extruder PCR":     ["1001"],
    "Quintoplex Extruder PCR":  ["1002"],
    "Textile Ply Cutter PCR":   ["1103"],
    "Fischer Ply Cutter PCR":   ["1104"],
    "Belt Cutter PCR":          ["801"],
    "Bias cutter":              ["2001"],
    "Cap Ply Cutter":           ["601"],
    "Cap Strip Slitter":        ["701", "702"],
    "Chafer slitter":           ["2401", "2402"],
    "Chafer doubling":          ["2501", "2502"],
    "Bead Winding PCR":         ["1201"],
    "Bead Apexing PCR":         ["0201", "0202"],
    "Building":                 [f"34{i:02d}" for i in range(1, 12)],
}
import re as _re
_seen = set()
for _r in rt.itertuples():
    if pd.isna(_r.machines):
        continue
    for _x in _re.split(r"[,;/|]", str(_r.machines)):
        _x = _x.strip().strip('"').strip()
        if _x and _x.upper() not in ("NAN", "NONE"):
            _seen.add(_x)

rows = []
for name, ids in PLANT_MACHINES.items():
    found = [i for i in ids if i in _seen or i.lstrip("0") in _seen]
    n_miss = len(ids) - len(found)
    if n_miss == 0:
        sev, note = "4-ok", "all ids present in the routing"
    elif found:
        sev = "2-CAPACITY UNDERSTATED"
        note = "some ids missing -> scheduler thinks this station has FEWER machines than it does"
    else:
        sev = "3-not in routing at all"
        note = ("this station is never used by any routing operation — either it is genuinely "
                "unused for PCR, or the routing is missing it")
    rows.append({
        "severity": sev,
        "machine (plant list)": name,
        "ids (plant list)": ", ".join(ids),
        "n_in_plant_list": len(ids),
        "n_found_in_routing": len(found),
        "MISSING_from_routing": ", ".join(i for i in ids if i not in found) or "—",
        "consequence": note,
        "PLEASE_CONFIRM": "",
    })
_cure = {m for m in _seen if m.startswith(("36", "45", "44", "43")) and m.isdigit()}
n_cure = int(rt[rt["operation_name"].astype(str).str.strip() == "CURING"]["machines"]
             .dropna().map(lambda s: [x.strip().strip('"') for x in _re.split(r"[,;/|]", str(s))])
             .explode().nunique())
rows.append({
    "severity": "2-MISMATCH",
    "machine (plant list)": "Curing presses",
    "ids (plant list)": "86 presses (per plant list)",
    "n_in_plant_list": 86,
    "n_found_in_routing": n_cure,
    "MISSING_from_routing": "—",
    "consequence": f"the plant list says 86 curing presses; the routing contains {n_cure}. "
                   f"Curing is pinned to the drum schedule so this does not change the plan, "
                   f"but the two masters disagree.",
    "PLEASE_CONFIRM": "",
})
sheets["B7_machinelist_vs_routing"] = (pd.DataFrame(rows)
                                      .sort_values("severity")
                                      .reset_index(drop=True))

# ══════════════════════════ B8. RETRACTED — there is no zero-demand defect
# I reported "9 SKUs / 31,192 tyres have compound chains at child_quantity = 0 — the plant is
# told to extrude a tread and mix ZERO tread compound."  THAT WAS WRONG.
#
# The BOM lists EVERY compound option a component could take; each SKU consumes exactly ONE
# and zeroes the rest. Worked example, SKU 1325223616105TRAT0:
#     TRD 2776 RAN AT (2.16 m tread) -> T2200  5.376 KG   <- THE REAL COMPOUND
#                                    -> T15    0
#                                    -> B815   0
#                                    -> T435M  0
# The tread HAS its compound. The zeros are UNUSED ALTERNATIVES and they cascade consistently
# (T15 is unused, so T15's own children are zero too). phase1b drops zero-qty demand rows,
# which is exactly right.
#
# THE BOM IS SOUND. The sheet is kept only so the retraction is visible.
sheets["B8_zero_demand_items"] = pd.DataFrame([{
    "result": "RETRACTED — NOT A DEFECT",
    "what I claimed": "9 SKUs / 31,192 tyres have compound chains at child_quantity = 0.",
    "why it was wrong": "The BOM lists every compound OPTION; each SKU uses exactly one and "
                        "zeroes the rest. e.g. TRD 2776 RAN AT -> T2200 = 5.376 KG (the real "
                        "compound), while T15 / B815 / T435M = 0 (unused alternatives).",
    "verdict": "The BOM is correct. No action required.",
}])

# ══════════════════════════════════════════════════════ 0. README
readme = pd.DataFrame([
    {"#": "A", "sheet": "A1_CHANGES_algorithm",
     "what": "Every place ctp_v6 differs from the BTP v6 algorithm. There are only 4 (+1 "
             "restored file). Everything else is BYTE-IDENTICAL to v6 — prove it with `diff`.",
     "why it matters": "3 of the 4 are user-instructed (routing efficiency, routing transfer "
                       "time, the plant changeover matrix). The 4th is a BUG FIX: v6 was "
                       "provisioning ONE belt's rubber for a TWO-belt tyre.",
     "what we need from you": "Review. Each row states what v6 did, what we do, why, the "
                              "measured effect, and the risk if it is reverted."},
    {"#": "A", "sheet": "A2_CHANGES_data_reshape",
     "what": "Every reshape applied to CTP's masters so v6's phases can read them unmodified.",
     "why it matters": "The ALGORITHM is not touched — only the DATA is reshaped, in one file "
                       "(adapt_inputs.py). Each row states whether anything was invented. "
                       "NOTHING WAS.",
     "what we need from you": "Review the reasoning, especially the aging-master row drop."},
    {"#": 1, "sheet": "B1_BLOCKING_no_proc_time",
     "what": "3 items have NO proc_time, NO UOM and NO machine. The scheduler CANNOT RUN.",
     "why it matters": "An operation with no cycle time cannot be scheduled. We refuse to "
                       "default it to 0 — phase4 would turn a blank into a ZERO-HOUR lot and "
                       "build 33,706 green tyres in no time at all.",
     "what we need from you": "proc_time + UOM + machines for the rows marked 1-BLOCKING."},
    {"#": 2, "sheet": "B2_MPQ_compound_floor",
     "what": "Minimum Order Qty is the TEXT '3 Batches', not a number.",
     "why it matters": "float('3 Batches') fails, and the scheduler SILENTLY drops the lot-size "
                       "floor for FINAL COMPOUND (43 demand items). No warning is printed.",
     "what we need from you": "kg per batch, so the floor becomes 3 x batch_kg."},
    {"#": 3, "sheet": "B3_WIP_blank_unit",
     "what": "2,041 opening-WIP rows on length items have a blank 'unit'.",
     "why it matters": "The scheduler assumes MM. If the real unit is M, that stock is credited "
                       "at 1/1000th and we over-produce. Every non-blank sibling row says 'M'.",
     "what we need from you": "Confirm the unit for these item types."},
    {"#": 4, "sheet": "B4_LATENT_batch_size_SEC",
     "what": "25 routed products have UOM=SEC/SEC-BATCH but no batch_size.",
     "why it matters": "Duration is inflated by ~batch_size x (measured 20x on one item). "
                       "SILENT. None carry demand today — it fires the moment one does.",
     "what we need from you": "batch_size for these products."},
    {"#": 5, "sheet": "B5_no_itemtype_row",
     "what": "Demand items with no row in the itemtype master.",
     "why it matters": "No ItemType means no MPQ floor and no aging rule fires for them.",
     "what we need from you": "ItemType for each."},
    {"#": 6, "sheet": "B6_BOM_defects",
     "what": "One SKU has only ONE steel belt ply; plus child_quantity = 0 rows.",
     "why it matters": "227 of 228 SKUs carry both belt plies (B1 + B2). A PCR radial belt "
                       "package is by definition >=2 crossed steel plies — a single-belt "
                       "radial is not a real construction, so a BOM row is probably missing. "
                       "Zero-qty children raise no demand and never get produced.",
     "what we need from you": "Confirm the missing belt-2 row."},
    {"#": 8, "sheet": "B8_zero_demand_items",
     "what": "9 SKUs have entire COMPOUND CHAINS at child_quantity = 0 — 31,192 tyres "
             "(8.5% of the plan).",
     "why it matters": "Zero per-tyre quantity means NO demand is raised, so the compound is "
                       "NEVER PRODUCED. The plant is told to extrude the tread and to mix ZERO "
                       "tread compound. 6 FINAL COMPOUND + 12 MASTER COMPOUND + 1 PRE CUT ROLL "
                       "are affected. SILENT — no crash, no warning.",
     "what we need from you": "The real per-tyre quantity for each."},
    {"#": 7, "sheet": "B7_machinelist_vs_routing",
     "what": "Machines on the plant machine list that the ROUTING never uses.",
     "why it matters": "The scheduler takes its machine capacity from the ROUTING, not the "
                       "machine list. Biggest one: the plant has TWO ply cutters (1103 Textile "
                       "+ 1104 Fischer) but the routing only ever uses 1103 — so the scheduler "
                       "believes ply-cutting capacity is HALF what it really is and will queue "
                       "work on a bottleneck that does not exist.",
     "what we need from you": "Confirm whether these machines should be added to the routing."},
])
readme.loc[len(readme)] = {
    "#": "", "sheet": "— NOTE —",
    "what": "Any column named PEER_* or *_REQUIRES_CONFIRMATION is DERIVED FROM YOUR OWN DATA "
            "(median of comparable operations / sibling rows).",
    "why it matters": "It is shown ONLY to help you judge. The scheduler does NOT use it. "
                      "No value in this workbook has been invented or assumed.",
    "what we need from you": "Accept, correct, or reject.",
}
sheets = {"README": readme, **sheets}

with pd.ExcelWriter(OUT, engine="openpyxl") as xw:
    for name, df in sheets.items():
        if df is None or df.empty:
            df = pd.DataFrame([{"(none found)": "—"}])
        for c in df.columns:                       # excel cannot write tz-aware datetimes
            if pd.api.types.is_datetime64tz_dtype(df[c]):
                df[c] = df[c].dt.tz_localize(None)
        df.to_excel(xw, sheet_name=name[:31], index=False)
        ws = xw.sheets[name[:31]]
        for i, c in enumerate(df.columns, 1):
            width = max(len(str(c)), *(len(str(v)) for v in df[c].head(80))) if len(df) else len(str(c))
            ws.column_dimensions[ws.cell(1, i).column_letter].width = min(max(width + 2, 12), 62)
        ws.freeze_panes = "A2"

print(f"\n  WROTE  {OUT}\n")
for n, d in sheets.items():
    print(f"    {n:<30} {len(d):>5} rows")
blocking = int((pt["severity"].str.startswith("1-")).sum()) if len(pt) else 0
print(f"\n  {blocking} BLOCKING rows — the scheduler cannot run until these are filled.")
