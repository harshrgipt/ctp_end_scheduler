"""
CTP_FIX_PLAN.docx
=================
How to fix every issue in CTP_SCHEDULER_ISSUES.docx + CTP_MAKESPAN_61_DAYS.docx
WITHOUT changing the algorithm.

    User's constraint, verbatim: "we dont want to change the algorithm, the LOGIC SHOULD BE THE SAME"

THE CLASSIFICATION TEST (applied mechanically to every fix):
    (A) DEFECT   -- the code contains a rule it FAILS TO EXECUTE. Restore the rule.
    (B) POLICY   -- the code executes its rule CORRECTLY; we want a DIFFERENT rule. User approves.
    (C) ALGORITHM-- the fix needs machinery that does not exist. OUT OF BOUNDS.

    The question that does the work:  "is the rule STATED-AND-BROKEN, or EXECUTED-AND-DISLIKED?"

NOTE: this document contains three CORRECTIONS to an earlier draft of this same fix plan.
An adversarial review caught them. They are marked, not hidden.

Run:  python make_fix_plan_docx.py
"""
import os
from docx import Document
from docx.shared import Pt, RGBColor, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "CTP_FIX_PLAN.docx")

RED = RGBColor(0xC0, 0x00, 0x00)
AMBER = RGBColor(0xB4, 0x6A, 0x00)
GREEN = RGBColor(0x1E, 0x7A, 0x3C)
GREY = RGBColor(0x59, 0x59, 0x59)
BLUE = RGBColor(0x1F, 0x3F, 0x77)

doc = Document()
for s in doc.sections:
    s.left_margin = s.right_margin = Inches(0.55)
    s.top_margin = s.bottom_margin = Inches(0.5)
st = doc.styles["Normal"]
st.font.name = "Calibri"
st.font.size = Pt(9.5)
st.element.rPr.rFonts.set(qn("w:eastAsia"), "Calibri")


def shade(cell, hexc):
    tcPr = cell._tc.get_or_add_tcPr()
    sh = OxmlElement("w:shd")
    sh.set(qn("w:val"), "clear")
    sh.set(qn("w:fill"), hexc)
    tcPr.append(sh)


def H(t, lvl=1, c=BLUE):
    p = doc.add_heading(t, level=lvl)
    for r in p.runs:
        r.font.color.rgb = c
        r.font.name = "Calibri"
    return p


def P(t="", bold=False, color=None, size=9.5, italic=False, after=4):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(after)
    r = p.add_run(t)
    r.bold, r.italic = bold, italic
    r.font.size = Pt(size)
    if color:
        r.font.color.rgb = color
    return p


def CODE(t):
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Inches(0.2)
    p.paragraph_format.space_after = Pt(6)
    r = p.add_run(t)
    r.font.name = "Consolas"
    r.font.size = Pt(7.8)
    r.element.rPr.rFonts.set(qn("w:eastAsia"), "Consolas")
    return p


def BULLET(t, bp=None):
    p = doc.add_paragraph(style="List Bullet")
    p.paragraph_format.space_after = Pt(2)
    if bp:
        p.add_run(bp).bold = True
    p.add_run(t)
    return p


def TABLE(headers, rows, widths=None, fs=8):
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.LEFT
    for i, h in enumerate(headers):
        c = t.rows[0].cells[i]
        c.text = ""
        r = c.paragraphs[0].add_run(h)
        r.bold = True
        r.font.size = Pt(fs)
        r.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
        shade(c, "1F3F77")
    for row in rows:
        cells = t.add_row().cells
        for i, v in enumerate(row):
            cells[i].text = ""
            txt = str(v)
            bold = txt.startswith("**")
            txt = txt.replace("**", "")
            r = cells[i].paragraphs[0].add_run(txt)
            r.font.size = Pt(fs)
            r.bold = bold
            if txt.startswith("(A)") or txt.startswith("DO"):
                r.font.color.rgb = GREEN
                r.bold = True
            elif txt.startswith("(B)") or txt.startswith("ASK"):
                r.font.color.rgb = AMBER
                r.bold = True
            elif txt.startswith("(C)") or txt.startswith("DECLINE") or txt.startswith("PLANT"):
                r.font.color.rgb = RED
                r.bold = True
    if widths:
        for i, w in enumerate(widths):
            for row in t.rows:
                row.cells[i].width = Inches(w)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)
    return t


# ══════════════════════════════════════════ TITLE
tp = doc.add_paragraph()
tp.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = tp.add_run("HOW TO FIX IT -- WITHOUT CHANGING THE ALGORITHM")
r.bold = True
r.font.size = Pt(20)
r.font.color.rgb = BLUE
sp = doc.add_paragraph()
sp.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = sp.add_run("CTP Chennai (PCR)  |  ctp_v6\n"
               "Fix plan for CTP_SCHEDULER_ISSUES.docx + CTP_MAKESPAN_61_DAYS.docx  |  2026-07-14")
r.font.size = Pt(9)
r.font.color.rgb = GREY
doc.add_paragraph()

# ══════════════════════════════════════════ HEADLINE
H("THE HEADLINE", 1, RED)
P("Exactly ONE of the three headline fixes is a true defect fix. It alone buys 20.9 of the 31 excess "
  "days AND collapses the aging catastrophe (median green-tyre age at the press: 218 h -> 14 h). "
  "The other two headline fixes are, respectively, A TRAP THAT WOULD DESTROY THE MOULD CAMPAIGN, and "
  "A FIX AIMED AT THE WRONG LINE OF CODE THAT MAKES THE PROBLEM WORSE WHEN APPLIED AS WRITTEN.",
  bold=True, size=11, color=RED)

P()
P("An adversarial review of this plan's own first draft caught THREE errors in it. They are corrected "
  "below and marked CORRECTION -- not quietly deleted.", italic=True, color=GREY)

doc.add_paragraph()

# ══════════════════════════════════════════ THE TEST
H("THE CLASSIFICATION TEST", 1, GREEN)
P('Your constraint: "we do not want to change the algorithm -- the logic should be the same."',
  italic=True, color=GREY)
TABLE(["Class", "Definition", "Approval?"],
      [["(A) DEFECT", "The code contains a rule it FAILS TO EXECUTE. Restore the rule.", "**NO -- just fix it"],
       ["(B) POLICY", "The code executes its rule CORRECTLY. We want a DIFFERENT rule. Same machinery.",
        "**YES -- flag, default OFF"],
       ["(C) ALGORITHM", "The fix needs machinery that does not exist.", "**OUT OF BOUNDS"]],
      [1.1, 4.5, 1.7])
P('The question that does the work:  "Is the rule STATED-AND-BROKEN, or EXECUTED-AND-DISLIKED?"',
  bold=True, size=11)
P()
P("THE FACT THAT REFRAMES EVERYTHING: phase6_curing_revision.py is BYTE-IDENTICAL between ctp_v6 and "
  "v6_wave_p2. So are BUILDING_MONTH_CAP_H, AGE_OVERRIDE_H, RESPECT_LFT, and the MASTER COMPOUND skip. "
  "THE ALGORITHM YOU ARE PROTECTING IS BTP v6. Nothing in the defect list was written by us -- it was "
  "ported. That cuts both ways: we cannot excuse a phase6 change as 'CTP tuning' (it changes BTP too), "
  "but v6 carries its OWN WRITTEN SPEC in phase6's docstring, and where the code contradicts its own "
  "spec, restoring the spec IS the algorithm.", bold=True)

doc.add_page_break()

# ══════════════════════════════════════════ FIX 1
H("FIX 1 -- phase6:333 -- (A) DEFECT -- 20.9 DAYS", 1, GREEN)
P("Drain the kit pool in GLOBAL TIME order, not alphabetical press order.", bold=True, size=11)

P()
P("The steelman for calling this (B): the pool is global, mutable and scarce -- consumption order IS "
  "allocation, so changing who gets the early kit IS changing a decision. That argument was attacked "
  "and it FAILS, on four pieces of evidence from the file itself:", italic=True)

BULLET('phase6:10 -- "For each press INDEPENDENTLY." A shared mutable FIFO makes them COUPLED. '
       'The code contradicts its own normative spec. If the presses truly were independent, this fix '
       'would change nothing -- the 21 days ARE THE PROOF that the code violates its spec.',
       "1. THE SPEC SAYS INDEPENDENT. ")
BULLET('phase6:280 -- the KitPool docstring cites Rule "CONSUME THEM CHRONOLOGICALLY." The code sorts '
       'the SUPPLY chronologically (:288) then consumes it in ARBITRARY REQUESTER order. A FIFO served '
       'in arbitrary requester order is not a FIFO. It is a lottery.',
       "2. THE SPEC SAYS FIFO. ")
BULLET('nobody wrote sort_values("pressNo"). pandas groupby sorts keys BY DEFAULT. This is a LIBRARY '
       'DEFAULT, not a design decision. There is no comment anywhere justifying press-number priority.',
       "3. NOBODY AUTHORED THE ORDER. ")
BULLET('pressNo is cast to STRING at :139. A month of green tyres is allocated by a LEXICOGRAPHIC SORT '
       'OF AN EQUIPMENT ID. We renamed the presses -- same machines, same work -- and the makespan went '
       '61.2 -> 57.0 days. No RULE can depend on an asset naming convention.',
       "4. THE ORDER IS SEMANTICALLY EMPTY. ")

P()
P("DECISIVE: the formula max(orig_start, kit_ready, prev_end) at :347-352 is UNTOUCHED. Press "
  "assignment, block sequence, qty, duration -- all invariant. MEASURED: SKU-transitions on presses = "
  "56 before, 56 after. THE MOULD CAMPAIGN IS PRESERVED EXACTLY. FIX 1 changes no decision the "
  "algorithm makes about a press. It only arbitrates a shared resource the spec never gave an "
  "arbitration rule for.", bold=True, color=GREEN)

CODE('  # BEFORE (:333-336)\n'
     '  for press, g in plan.groupby("pressNo"):            # alphabetical\n'
     '      g = g.sort_values("startTime"); prev_end = None\n'
     '      for _, r in g.iterrows(): ...\n\n'
     '  # AFTER -- ONE global pass in startTime order; prev_end kept PER PRESS\n'
     '  prev_end = {}\n'
     '  for _, r in plan.sort_values(["startTime", "pressNo"]).iterrows():\n'
     '      press = r["pressNo"]\n'
     '      kit_ready = pool.take(sku, qty)                             # UNCHANGED\n'
     '      candidate_start = orig_start                                # UNCHANGED\n'
     '      if kit_ready is not None and kit_ready > candidate_start: candidate_start = kit_ready\n'
     '      pe = prev_end.get(press)                                    # was: a scalar\n'
     '      if pe is not None and pe > candidate_start: candidate_start = pe\n'
     '      prev_end[press] = candidate_start + duration                # UNCHANGED')

TABLE(["What FIX 1 must move", "as-is", "FIX 1"],
      [["**Makespan", "**60.96 d", "**40.08 d"],
       ["Cured in-window", "241,860  (65.9%)", "**331,079  (90.2%)"],
       ["Blocks past horizon", "2,361", "677"],
       ["**MEDIAN green-tyre age at the press  (shelf life 24 h)", "**218.1 h", "**13.9 h"],
       ["Tyres cured from an EXPIRED green tyre", "92.2%", "38.2%"],
       ["**SKU-transitions on presses (= mould changes)", "**56", "**56  -- UNCHANGED"]],
      [3.4, 1.7, 1.9])

P("60% OF THE AGING CATASTROPHE IS A SYMPTOM OF THIS ONE BUG. Do not spend a rupee on aging machinery "
  "until FIX 1 has landed and you have re-measured.", bold=True, size=10.5, color=GREEN)
P("BLAST RADIUS: every press start time moves -- the largest schedule delta in the plan, even though it "
  "is not an algorithm change. Say that plainly. prev_end becomes a dict: verify no press "
  "double-booking. And clear outputs2/ first -- phase6 APPENDS to phase5_floor_schedule_updated.csv "
  "(:454-466) and ACCUMULATES on every re-run.", color=AMBER)

doc.add_page_break()

# ══════════════════════════════════════════ REST OF A
H("THE OTHER (A) DEFECT FIXES -- DO THESE. NO APPROVAL NEEDED.", 1, GREEN)

TABLE(["#", "Fix", "File:line", "Class", "Buys"],
      [["A2", "**KitPool.take() must stop FAILING OPEN. It returns None for TWO OPPOSITE conditions -- "
              "'SKU unknown' (:301) and 'not enough kit' (:319) -- and :349 treats None as NO CONSTRAINT. "
              "An overloaded sentinel, not a decision. Nobody wrote 'if the kit is missing, cure anyway.'",
        "phase6:301,319,349", "(A)", "**37,833 tyres"],
       ["A3", "Report PAST_HORIZON in phase6. config.yaml:55 says 'flagged PAST_HORIZON (STILL PLACED)' "
              "-- phase5:1015 honours it exactly that way; phase6 ignores it. NOTE: making it a HARD STOP "
              "would be (C) and would contradict config's own comment. REPORT ONLY.",
        "phase6", "(A)", "correctness"],
       ["A4", "Post-move aging AUDIT (report-only). Re-walk every cured block; flag press_start - "
              "kit_ready > MaxAging. Changes no schedule.",
        "phase6", "(A)", "correctness"],
       ["A5", "**Make the DEMAND REGRESSION GATE actually validate the `demand` DataFrame. It reads "
              "`per_sku`, derives its SKU set from its own output, and coerces NaN->0 on BOTH sides. "
              "It passed while 86% of metre demand silently became ZERO.",
        "phase1b gate", "(A)", "**the only BOM guard"],
       ["A6", "Stop the contradiction: phase5 prints aging_violations: 0 while phase4 reports 221, and "
              "RESPECT_LFT=False lets 41.8% of lots finish after their LFT. Report honestly. (ENFORCING "
              "the LFT is (B) -- do not.)",
        "phase5:45", "(A)", "correctness"],
       ["A7", "utilisation_% is busy/SPAN, not busy/HORIZON -- it divides by itself. Meaningless on 28 of "
              "28 machines. Pure reporting bug.",
        "phase5 util", "(A)", "you can SEE the load"],
       ["A8", "The MHE model is entirely inert AND SILENT (mpq_max is always None -- CTP correctly has no "
              "Maximum Run Qty column). Two tuning mechanisms are dead while the run looks healthy. WARN.",
        "phase2:646, phase5:1066", "(A)", "correctness"],
       ["A9", "phase6 APPENDS to phase5_floor_schedule_updated.csv -- it ACCUMULATES on every re-run. "
              "Also plan_id is the constant 'CTP_PCR', so every curing lot is lot_id='CURE_CTP_PCR'.",
        "phase6:454-468", "(A)", "stops file corruption"],
       ["A10", "The per-tyre summary loops over KG/MM/NOS. CTP has ZERO 'MM' items -- the M family "
               "(18.5M units, the LARGEST demand family) is never printed. The one summary a human reads "
               "cannot show a metre regression.",
        "phase1b:559", "(A)", "correctness"],
       ["**A11", "**MY OWN MISTAKE: put `enable_short_life_resync` INTO config.yaml with an explicit "
                 "value. Today. I disabled a v6 pass and HID IT -- the key is not in config, so "
                 "cfg.get(...,False) silently defaults it OFF. A flag that changes the algorithm and "
                 "cannot be seen in config is indefensible whichever way it is set.",
        "config.yaml", "(A)", "**ends an invisible (C)"],
       ["**A12", "**MY OWN MISTAKE: DELETE planning_max_aging.csv. I invented it; the plant never supplied "
                 "one. Its own Notes column says 'from ctp_v6/config.yaml' -- it is CONFIG LAUNDERED INTO "
                 "A CSV TO LOOK LIKE A PLANT MASTER.",
        "adapt_inputs.py", "(A)", "**removes a landmine"]],
      [0.35, 3.5, 1.25, 0.5, 1.3])

P()
P("A2 -- THE SHORTFALL DECOMPOSES CLEANLY, AND ONE HALF IS NOT A BUG:", bold=True)
CODE('  TOTAL SHORTFALL              37,833 tyres\n'
     '    2 SKUs, ZERO building  ->  33,706   the known ROUTING HOLE (GT 2568 HT2, GT 1482 UHL)  [DATA]\n'
     '   17 SKUs, PARTIAL short  ->   4,127   <-- this is NOT a bug')
P("The 4,127 is EXACTLY the green-tyre opening WIP that phase1c correctly netted "
  "(gross 333,196 -> net 329,069; netted = 4,127.00, to the unit). Phase 1c did its job. "
  "But PHASE 6's KitPool NEVER READS inventory.csv -- so it sees a shortfall, and cures anyway, silently.",
  bold=True)
P("CONSEQUENCE: seeding KitPool from inventory.csv is NOT '0.3 days of polish'. It is what makes "
  "phase6's books close. Without it, 4,127 tyres are cured from nothing. (Age-check them first -- 727 "
  "of the 6,139 opening green tyres are ALREADY expired at t=0.)", bold=True, color=GREEN)

doc.add_page_break()

# ══════════════════════════════════════════ CORRECTIONS
H("THREE CORRECTIONS TO THIS PLAN'S OWN FIRST DRAFT", 1, RED)
P("An adversarial review caught these. They are the most important pages in this document, because two "
  "of them would have made things WORSE.", italic=True)

H("CORRECTION 1 -- 'Re-sequence each press's queue by kit-ready order' IS A TRAP. DECLINE IT.", 2, RED)
P("The first draft said 'try it, measure it -- 3 days.' That was wrong, and it is the most dangerous "
  "item on the list because it LOOKS FREE.", bold=True)
TABLE(["", "SKU-transitions on presses (= mould changes)"],
      [["The original pinned plan (the LP the plant signed)", "**56"],
       ["After FIX 1 (block order preserved)", "**56   -- safe"],
       ["**After re-sequencing by kit-ready", "**339   -- +283 EXTRA MOULD CHANGES"]],
      [3.6, 3.0])
P("plan.csv carries EXACTLY 56 CHANGEOVER blocks -- one per transition. The other 283 have ZERO press "
  "time reserved. At 2-4 h per PCR mould change that is 566-1,132 press-hours -- against 19.8 h of "
  "total mid-horizon idle across the ENTIRE 86-press fleet. There is nowhere to put it.",
  bold=True, color=RED)
P("And it gets worse: phase6 DELETED the changeover rows (see CORRECTION 3), so it charges ZERO for a "
  "mould change. Re-sequencing would OPTIMISE THE MOULD SEQUENCE AGAINST A COST FUNCTION THAT IS BLIND "
  "TO MOULD CHANGES. Its '3 days' are an artefact of that blindness.", bold=True)
P("This is the textbook failure: exploiting the constraint against an objective blind to the "
  "constraint's own setup cost. The LP that produced plan.csv campaigned the presses down to 56 changes "
  "in a month -- that is GOOD drum sequencing. Do not let a scheduler with no changeover model tear it "
  "up to chase 3 days it will hand straight back.", italic=True)
P("WHAT YOU LOSE BY DECLINING: 3.1 days on paper. In reality, nothing.", bold=True, color=GREEN)

P()
H("CORRECTION 2 -- the building fix pointed at THE WRONG LINE, and would have made it WORSE.", 2, RED)
P("The first draft said: 'phase5:1250 -- make machine load a PRIMARY sort key, not a tie-breaker. "
  "Buys 7 days.' Both halves are wrong.", bold=True)
BULLET("Line 1250 is inside place_one_lot_jit() (:1036). GREEN-TYRE LOTS NEVER GO THROUGH IT. Building is "
       "placed by place_building_campaigns() (:1446), which selects at :1892 with "
       "m = min(avail, key=lambda x: machine_load[x]) -- WHERE LOAD IS ALREADY THE PRIMARY KEY. "
       "The proposed fix targeted code that does not run.", "WRONG LINE. ")
BULLET("The real mechanism is :1878 -- avail = [m for m in chosen if machine_load[m] < MACHINE_CAP_NS]. "
       "A SKU only ever considers machines it has ALREADY OPENED, and opens machine #2 only when every "
       "opened machine hits the 669.6 h cap. MEASURED: 29 of 32 building items run on exactly ONE "
       "machine. min(avail, ...) is nearly dead code -- avail almost always has one element.",
       "WRONG MECHANISM. ")
TABLE(["Variant", "PEAK building load", "Campaign frags", "Class"],
      [["v6 as-shipped (cap = 669.6 h)", "690.4 h", "34", "--"],
       ["**Lower the cap to 507 h (what the first draft proposed)", "**790.9 h -- WORSE BY 100 h", "35", "FAILS"],
       ["Repair the dead fallback at :1889 only", "690.4 h (no change)", "34", "(A), inert alone"],
       ["**Repair the fallback AND lower the cap", "**653.9 h", "36", "**(A)+(B) -- works, ~1.5 days"],
       ["Pure least-loaded-eligible every lot", "533.2 h", "56", "(C) -- OUT OF BOUNDS"]],
      [3.0, 1.6, 1.0, 1.4])
P("WHY LOWERING THE CAP BACKFIRES: the fallback at :1889 -- avail = chosen or sorted(elig, ...)[:1] -- "
  "IGNORES THE CAP when no eligible machine is under it. Lowering the cap makes that fallback fire "
  "EARLIER, and once it fires the cap gives no protection at all.")
P("THE (A) HIDING INSIDE IT: :1887's comment says 'no allowed machine has room -> LEAST-LOADED ELIGIBLE "
  "OVERALL'. But `chosen` is truthy after lot #1, so sorted(elig, ...) is UNREACHABLE. The comment's "
  "rule is not implemented. Repairing it is (A) -- but on its own it changes NOTHING (690.4 -> 690.4), "
  "because the cap never binds at 669.6.", bold=True)
P("WHY (C) AND NOT (A), WHEN PHASE6 WAS (A)? Because here the rule is STATED AND CORRECTLY EXECUTED. "
  ":1813 names it: 'CAP-AND-SPILL', and describes precisely what the code does. The comment's CLAIM "
  "that cap-and-spill 'levels toward average util' is a FALSE CLAIM ABOUT A CORRECTLY-IMPLEMENTED RULE "
  "-- cap-and-spill is first-fit-decreasing PACKING, and FFD does not balance, it packs. Replacing FFD "
  "with least-loaded REPLACES THE RULE. Contrast phase6, where FIFO is STATED AND BROKEN. "
  "Stated-and-broken = (A). Executed-and-disliked = (C). We will not bend that line to buy 5.5 days.",
  bold=True, color=RED)
P("HONEST VERDICT: ~1.5 days available in bounds (and the (B) half needs your sign-off). "
  "The other ~5.5 days DO NOT EXIST inside your constraint. If you want them, you must knowingly "
  "authorise an algorithm change -- and you should be ASKED, not led.", bold=True)

P()
H("CORRECTION 3 -- NEW, IN NOBODY'S REGISTER: phase6 DELETES the mould-change windows.", 2, RED)
CODE('  phase6_curing_revision.py:141\n'
     '      plan = plan[(plan["skuCode"].str.upper() != "CHANGEOVER") & (plan["qty"] > 0)]')
P("MEASURED: plan.csv contains 105 zero-qty rows -- 56 CHANGEOVER + 48 'Mould cleaning (continuity)' -- "
  "reserving 356 HOURS OF PRESS TIME. Phase 6 drops ALL of them at load and never re-inserts them. "
  "The revised curing schedule contains ZERO changeover blocks.", bold=True)
P("And the mechanism makes it worse: candidate_start = max(orig, kit, prev_end). When a block is NOT "
  "delayed, orig_start binds and the LP's mould-change gap survives. When a block IS delayed, prev_end "
  "binds -- the block starts EXACTLY at the previous block's end, CONSUMING THE MOULD-CHANGE WINDOW THE "
  "LP RESERVED. In today's 61-day run virtually every block is delayed, so essentially all 356 h is "
  "eaten.", bold=True, color=RED)
P("FIX 1 partially heals this (more blocks stay undelayed) but does not fix it. REPORT IT. "
  "A re-insertion fix is (B).", bold=True)

doc.add_page_break()

# ══════════════════════════════════════════ CLASS B
H("(B) POLICY -- YOUR CALL. FLAG, DEFAULT OFF.", 1, AMBER)
TABLE(["Flag (default OFF = v6 behaviour)", "What it changes", "My view"],
      [["**seed_kitpool_from_inventory",
        "phase6 never reads inventory.csv. The 4,127 'partial shortfall' IS the opening green-tyre WIP "
        "that phase1c correctly netted. Without this, 4,127 tyres are cured from nothing.",
        "**TURN ON -- it makes the books close. But AGE-CHECK first (727 of 6,139 are already expired at t=0)."],
       ["green_tyre_max_age_h: 24",
        "phase5:896 AGE_OVERRIDE_H hard-codes GREEN TYRES to (0, 72). A comment at :62 says 48 h. The "
        "plant says 24 h. THREE numbers in one file. It is a NAMED OVERRIDE with an authored value, so "
        "changing it is (B), not (A).",
        "**TURN ON -- but AFTER FIX 1. Today the median GT age is 218 h; whether the limit is 24 or 72 is "
        "academic when reality is 9 days. After FIX 1 the median is 13.9 h -- inside BOTH."],
       ["repair_building_fallback + lower BUILDING_MONTH_CAP_H",
        "Repair the unreachable fallback at :1889 (that half is (A)); THEN lower the cap. Peak building "
        "load 690.4 -> 653.9 h.",
        "~1.5 days. The cap is a PARAMETER, not machinery -- so this is (B), not (C). ASK FIRST."],
       ["reinsert_changeover_blocks",
        "Put back the 105 blocks / 356 h of mould-change and cleaning press time that phase6:141 deletes.",
        "ASK. It makes the schedule LONGER but TRUE."],
       ["schedule_master_mixing",
        "phase2:1005 -- a NAMED, DELIBERATE v6 assumption: 'MASTER COMPOUND is treated as always "
        "available -- never produced.' ZERO lots; 3.52M kg unscheduled; 4 Banburys absent entirely.",
        "**Makes the schedule LONGER. It is not an accident -- it is a modelling decision. DECIDE WITH THE PLANT."],
       ["wip_produced_time",
        "Use produced_time when netting WIP -- 15-day-old stock is currently treated as fresh.",
        "CAVEAT: inventory.csv is an UPPER BOUND, not a floor snapshot (every itemtype's oldest lot lands "
        "within ~1 h of its own shelf life). Fixing the code on top of a file that is already wrong may not "
        "yield truth. DATA PROBLEM FIRST."],
       ["no_lots_for_excluded_skus",
        "Deviation #8 force-places phantom work: 411 of 444 forced orphans (92.6%) serve ONLY the excluded "
        "SKUs = 283.5 wasted machine-hours.",
        "Do NOT revert #8 (a lot with real demand must never be silently deleted). Fix belongs in PHASE 2: "
        "never CREATE a lot that serves only excluded SKUs."]],
      [1.8, 3.1, 2.5])

doc.add_paragraph()

# ══════════════════════════════════════════ RESYNC
H("THE RESYNC -- THE (C) SITTING IN YOUR OWN CODEBASE", 1, RED)
P("I disabled v6's resync_short_life_components(). Under 'the logic should be the same', that is AN "
  "ALGORITHM CHANGE MADE WITHOUT AUTHORISATION -- and it is the single largest deviation in the port. "
  "Worse, the key is not in config.yaml, so it silently defaults OFF and you cannot see it.",
  bold=True, color=RED)
P()
P("DOES MY JUSTIFICATION HOLD? Half of it. And the half I got wrong is not the half I worried about.",
  bold=True)
BULLET("was 'it causes the 34% lateness'. That WAS a misattribution -- phase6:333 drove the makespan.",
       "My ORIGINAL reason ")
BULLET("is 2,688 -> 62 PHYSICALLY IMPOSSIBLE EDGES -- a consumer starting before its producer finishes. "
       "That is a CAUSALITY VIOLATION, not a KPI. And it is INDEPENDENT of phase6: the resync runs in "
       "PHASE 5 on component lots; phase6:333 runs on the CURING PLAN. Fixing phase6 removes NOT ONE of "
       "those impossible edges. So the justification survives -- on completely different grounds than I gave.",
       "The DURABLE reason ")
P()
P("THE TELL I MISSED: my own measurement recorded 'fixed + LFT brake: 28.8% late, 2,688 impossible.' "
  "The LFT brake reduced impossible edges by ZERO (2,688 -> 2,688). MY FIX NEVER TOUCHED THE ROOT CAUSE. "
  "THE REAL (A) FIX HAS NEVER BEEN TESTED.", bold=True, size=11, color=RED)
P("The root cause is an (A): the pass moves a PRODUCER later (one-way ratchet, :2110) and NEVER "
  "RE-PROPAGATES to that producer's successors. Moving a lot without re-propagating precedence violates "
  "the DAG's hard precedence invariant -- precedence is a CONSTRAINT, not a preference. It also aims at "
  "a POOLED QUANTILE of the item's consumers instead of successors[lot] -- the consumers that lot "
  "actually feeds.")
P()
P("WHAT TO DO:", bold=True, color=GREEN)
BULLET("Add enable_short_life_resync to config.yaml with an explicit value. TODAY. Non-negotiable.")
BULLET("Restore v6's default (ON) -- that is what your constraint demands.")
BULLET("Fix the (A) defects INSIDE the pass: aim at successors[lot]; re-propagate precedence after every move.")
BULLET("Re-measure impossible edges. If they go to ~0, the pass stays ON and no algorithm change was ever needed.")
BULLET("If not, escalate as an EXPLICIT (C) with the number: 'v6's pass creates N causality violations we "
       "cannot repair. May we disable it?'")
P("Do NOT leave it silently disabled. That is the current state and it is the worst of all worlds.",
  bold=True, color=RED)

doc.add_page_break()

# ══════════════════════════════════════════ THE OTHER TWO
H("MY OTHER TWO UNAUTHORISED CHANGES", 1, AMBER)

H("planning_max_aging.csv -- DELETE IT. My conclusion was right; MY REASONING WAS WRONG.", 2, RED)
P("I claimed: '9 of 10 values are a no-op, and the 10th (Cap Strip = 24) is inert because CAP30 produces "
  "no lots.' FALSE. CAP 66 - CAPSTRIP has ItemType 'Cap Strip' and produces 136 LOTS. I checked CAP30 "
  "and missed CAP 66.", bold=True, color=RED)
P("My conclusion survives BY LUCK: it IS 10-for-10 a no-op -- because CAP 66's chemistry MaxAging is "
  "ALSO 24.0 h. It is inert because CHEMISTRY == PLANNING, not because there are no lots.")
P("AND THE FILE IS LIVE. phase4_cpm.py:370-377 reads it and builds planning_max_map feeding AEST. It is "
  "harmless BY COINCIDENCE, not by construction -- which makes it a LANDMINE: CAP30 and CAP STRIP 28 "
  "already carry 72 h chemistry. The day the plant loosens CAP 66 to 72 h, my invented file silently "
  "cuts it back to 24 h on 136 lots and nobody will know why.", bold=True)
P("DELETE IT. v6 handles it missing gracefully (phase4:142). Deletion is (A) with a PROVABLE ZERO "
  "schedule delta.", bold=True, color=GREEN)

P()
H("CAP PLY SLITTER proc_time=396, efficiency=0.78 -- KEEP, but LABEL IT and CONFIRM IT.", 2, AMBER)
P("One rate for both 701/702 is STRUCTURALLY FORCED, not a modelling error: machine_cycle_sec "
  "(phase5:714) is populated ONLY for building MGs. Non-building departments hold exactly ONE proc_time "
  "per routed_product row. v6 genuinely CANNOT represent a per-machine rate here. That is a v6 "
  "data-model limit.")
P("And the slower rate is conservative and NOT BINDING: 701 = 423.5 h (58.8%), 702 = 427.3 h (59.3%) -- "
  "both ~40% idle. Understating the fast slitter costs ZERO on today's critical path.")
P("BUT it is invented data sitting in an input file with NO PROVENANCE. The derivation (396 = 33 MPM x "
  "12 bobbins; 0.78 = 0.96 x 0.8125) is PLAUSIBLE ARITHMETIC -- and it is MINE, not the plant's. "
  "DO: (1) mark the provenance in the file; (2) send ONE LINE to the plant to confirm; (3) note that if "
  "the slitter ever becomes binding, the 2.4x understatement becomes a real error.", bold=True)

doc.add_paragraph()

# ══════════════════════════════════════════ ORDER
H("EXECUTION ORDER", 1, GREEN)
TABLE(["#", "Fix", "Class", "Buys"],
      [["0", "**Save today's output as the BASELINE (checksum every CSV). Clear outputs2/ before every run "
             "-- phase6 APPENDS and accumulates.", "--", "**the definition of 'logic is the same'"],
       ["1", "**phase6:333 -- global time-order drain", "(A)", "**20.9 d + the aging fix"],
       ["2", "phase6:301/319/349 -- take() fails LOUD", "(A)", "exposes 37,833 tyres"],
       ["3", "phase6 -- PAST_HORIZON report", "(A)", "correctness"],
       ["4", "phase6 -- post-move aging audit (report-only)", "(A)", "correctness"],
       ["5", "**enable_short_life_resync -> INTO config.yaml, explicit", "(A)", "**ends an invisible (C)"],
       ["6", "**DELETE planning_max_aging.csv", "(A)", "**removes a landmine, zero delta"],
       ["7", "A5-A10 -- the demand gate, the LFT contradiction, and the reporting bugs", "(A)", "correctness"],
       ["8", "repair the dead fallback at phase5:1889", "(A)", "inert alone -- enables #9"],
       ["9", "**resync: fix the (A) defects INSIDE it (aim at successors[lot]; re-propagate precedence), "
             "then RE-ENABLE and re-measure impossible edges", "(A)", "**2,626 impossible edges"],
       ["10", "lower BUILDING_MONTH_CAP_H", "(B)", "~1.5 d -- ASK"],
       ["11", "seed_kitpool_from_inventory; green_tyre_max_age_h: 24; master mixing; produced_time",
        "(B)", "correctness -- ASK"],
       ["--", "**DECLINED: re-sequence press queues (+283 mould changes); pure least-loaded building; "
              "'curing as a constraint inside placement'", "(B)/(C)", "**--"]],
      [0.35, 3.9, 0.6, 2.0])

P()
P("Steps 1-9 ship WITHOUT A SINGLE RULE, FORMULA, OR POLICY CHANGING. That is 20.9 days and the entire "
  "aging catastrophe. The remaining ~10 days require you to KNOWINGLY authorise a policy or an "
  "algorithm change -- and you should be asked, not led.", bold=True, size=11, color=GREEN)
P()
P("FINAL REGRESSION TEST: with all (B) flags OFF, the pipeline must reproduce the BASELINE byte-for-byte. "
  "That turns 'we did not change the algorithm' from a claim into a fact you can check yourself.",
  bold=True, size=10.5)

doc.add_paragraph()
P("THE HONEST WARNING: even fully fixed, this plan runs building at 94-96% on days 0-16, curing at 89%, "
  "82 of 86 presses at ZERO slack, and a 24 h green-tyre shelf life that forbids any buffer. It is "
  "arithmetically feasible and operationally brittle. It will work on paper and break on the floor the "
  "first time a press goes down. Once the bugs are fixed, the real conversation is putting ~5% slack "
  "into the drum.", italic=True, color=AMBER)
P("Separately, and NOT a scheduler problem: the incoming curing plan assumes 100.0% press OEE (implied "
  "median = 2.000 tyres/cycle on a 2-cavity press). At a realistic 85% OEE, 86 presses make ~352,000 "
  "tyres, not 366,902. Six presses (4812/4813/4816/4837/4838/5206) are in routing but not in the plan -- "
  "ASK THE PLANT WHY BEFORE TOUCHING routing.csv. At 92 presses the plan becomes feasible.",
  italic=True, color=AMBER)

doc.save(OUT)
print(f"WRITTEN: {OUT}")
