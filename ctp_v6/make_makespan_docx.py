"""
CTP_MAKESPAN_61_DAYS.docx
=========================
Why a 30-day plan produces a 61-day schedule.

Sources: three independent expert investigations (a hostile code auditor, Arvind Rao
[bottleneck architect], Vikram Iyer [CTP Chennai plant]) plus direct measurement.
All three re-implemented Phase 6 from scratch and independently reproduced the same
counterfactual. Every number here was computed from files in ctp_v6/.

Claims that were TESTED AND FOUND FALSE are listed, not deleted -- including one
raised by an expert which turned out to be an echo of a false premise I gave him.

Run:  python make_makespan_docx.py
"""
import os
from docx import Document
from docx.shared import Pt, RGBColor, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "CTP_MAKESPAN_61_DAYS.docx")

RED = RGBColor(0xC0, 0x00, 0x00)
AMBER = RGBColor(0xB4, 0x6A, 0x00)
GREEN = RGBColor(0x1E, 0x7A, 0x3C)
GREY = RGBColor(0x59, 0x59, 0x59)
BLUE = RGBColor(0x1F, 0x3F, 0x77)

doc = Document()
for s in doc.sections:
    s.left_margin = s.right_margin = Inches(0.6)
    s.top_margin = s.bottom_margin = Inches(0.55)

st = doc.styles["Normal"]
st.font.name = "Calibri"
st.font.size = Pt(10)
st.element.rPr.rFonts.set(qn("w:eastAsia"), "Calibri")


def shade(cell, hexcolor):
    tcPr = cell._tc.get_or_add_tcPr()
    sh = OxmlElement("w:shd")
    sh.set(qn("w:val"), "clear")
    sh.set(qn("w:fill"), hexcolor)
    tcPr.append(sh)


def H(text, level=1, color=BLUE):
    p = doc.add_heading(text, level=level)
    for r in p.runs:
        r.font.color.rgb = color
        r.font.name = "Calibri"
    return p


def P(text="", bold=False, color=None, size=10, italic=False, after=4):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(after)
    r = p.add_run(text)
    r.bold, r.italic = bold, italic
    r.font.size = Pt(size)
    if color:
        r.font.color.rgb = color
    return p


def CODE(text):
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Inches(0.22)
    p.paragraph_format.space_after = Pt(6)
    r = p.add_run(text)
    r.font.name = "Consolas"
    r.font.size = Pt(8)
    r.element.rPr.rFonts.set(qn("w:eastAsia"), "Consolas")
    return p


def BULLET(text, bold_prefix=None):
    p = doc.add_paragraph(style="List Bullet")
    p.paragraph_format.space_after = Pt(2)
    if bold_prefix:
        p.add_run(bold_prefix).bold = True
    p.add_run(text)
    return p


def TABLE(headers, rows, widths=None):
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.LEFT
    for i, h in enumerate(headers):
        c = t.rows[0].cells[i]
        c.text = ""
        r = c.paragraphs[0].add_run(h)
        r.bold = True
        r.font.size = Pt(8.5)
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
            r.font.size = Pt(8.5)
            r.bold = bold
            if txt.startswith("CODE") or txt.startswith("FALSE") or txt.startswith("RETRACT"):
                r.font.color.rgb = RED
                r.bold = True
            elif txt.startswith("PLANT") or txt.startswith("DATA"):
                r.font.color.rgb = AMBER
                r.bold = True
    if widths:
        for i, w in enumerate(widths):
            for row in t.rows:
                row.cells[i].width = Inches(w)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)
    return t


# ═══════════════════════════════════════════════════════════════ TITLE
tp = doc.add_paragraph()
tp.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = tp.add_run("WHY A 30-DAY PLAN TAKES 61 DAYS")
r.bold = True
r.font.size = Pt(24)
r.font.color.rgb = BLUE

sp = doc.add_paragraph()
sp.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = sp.add_run("CTP Chennai (PCR)  |  ctp_v6 scheduler  |  Makespan root-cause analysis")
r.font.size = Pt(11)
r.font.color.rgb = GREY

sp = doc.add_paragraph()
sp.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = sp.add_run("Plan: 2026-06-01 07:00 -> 2026-07-01 07:00 (720 h)   |   366,902 tyres   |   "
               "6,975 press blocks   |   86 presses   |   34 SKUs\n"
               "Three independent expert investigations. Generated 2026-07-13.")
r.font.size = Pt(9)
r.font.color.rgb = GREY
doc.add_paragraph()

# ═══════════════════════════════════════════════════════════════ ANSWER
H("THE ANSWER, IN ONE SENTENCE", 1, RED)

P("Phase 6 hands out green tyres to the presses in ALPHABETICAL PRESS ORDER instead of "
  "TIME ORDER. So the press that needs tyres last is served first, and press 5205 -- whose "
  "block starts at 07:00 on 1 June, the very first hour of the plan -- is left waiting for "
  "tyres that are not built until 2 July.",
  bold=True, size=13, color=RED)
P()
P("It is one line.", bold=True, size=12)
CODE('phases/phase6_curing_revision.py\n\n'
     '  329      pool = KitPool(build_df)                    # ONE global FIFO queue of green tyres\n'
     '  333      for press, g in plan.groupby("pressNo"):    # <<<<<<  BUG: alphabetical press order\n'
     '  334          g = g.sort_values("startTime")          #         time order only WITHIN one press\n'
     '  336          for _, r in g.iterrows():\n'
     '  345              kit_ready = pool.take(sku, qty)     #         but it drains the GLOBAL pool')

P("pandas groupby() visits presses in sorted key order. So the first press alphabetically walks "
  "through its ENTIRE MONTH of blocks and eats every early green tyre, before the second press is "
  "even looked at. By the time the loop reaches the last press, only July's tyres are left.")

P()
P("MEASURED -- SKU 1325217515084HURL2, built on 6 presses:", bold=True)
TABLE(["Press", "Its first block starts", "The kit Phase 6 handed it", "Head delay"],
      [["4826  (early in sort)", "2026-06-20 05:21", "2026-06-02 12:26", "kit was 18 days EARLY"],
       ["**5205  (last in sort)", "**2026-06-01 07:00", "**2026-07-02 11:13", "**748.2 h  =  31 DAYS LATE"]],
      [1.5, 1.7, 1.7, 2.2])

P("Correlation between a press's position in that alphabetical loop and its head delay: "
  "0.999 within a SKU. That is not physics. That is groupby.", bold=True, color=RED)

P()
P("And it is arithmetic:   720 h (plan)  +  748 h (worst head delay)  =  1,468 h.   "
  "You observed 1,463 h.", bold=True, size=11)

doc.add_page_break()

# ═══════════════════════════════════════════════════════════════ PROOF
H("THE PROOF -- WE RE-RAN PHASE 6 THREE TIMES, INDEPENDENTLY", 1, GREEN)

P("Phase 6 was re-implemented from scratch three separate times. All three reproduce today's "
  "output exactly (last cure 2026-08-01 06:04:47, to the second). Phase 5's component schedule "
  "was then held COMPLETELY FIXED -- not one green tyre re-built, not one machine touched -- and "
  "only the ORDER in which Phase 6 drains the kit pool was changed.")
P()
TABLE(["What changed inside Phase 6", "Auditor", "Arvind Rao", "Our own check", "Cured in 30 d"],
      [["Nothing (today's code)", "60.96 d", "61.0 d", "61.2 d", "**66%"],
       ["**FIX 1 -- drain the kit pool in global TIME order", "**40.08 d", "**40.1 d", "**40.3 d", "**90%"],
       ["FIX 1 + 2 -- also re-sequence each press's own queue", "36.97 d", "--", "37.3 d", "91%"],
       ["FIX 1 + 2 + 3 -- also balance Phase 5's building machines", "~30-31 d", "~35 d", "--", "**97-100%"]],
      [3.1, 0.9, 0.9, 1.0, 1.0])

P("Three people who did not talk to each other got 40.08, 40.1 and 40.3 days for the same "
  "one-line change. Twenty-one of the thirty-one excess days are bought back by fixing one loop.",
  bold=True, size=11, color=GREEN)

doc.add_paragraph()

# ═══════════════════════════════════════════════════════════════ COMPOUND
H("WHY A HEAD DELAY BECOMES A 31-DAY TAIL", 1)

P("A bad kit hand-out at the head of a press would be survivable if the press had idle time to "
  "catch up in. It has none.")

TABLE(["The INPUT curing plan (plan.csv)", "Value"],
      [["Presses", "86"],
       ["**Presses at exactly 100.000% occupancy", "**51 of 86"],
       ["**Presses with ZERO mid-horizon gap", "**82 of 86"],
       ["**Total mid-horizon idle time across the WHOLE press fleet, for a MONTH", "**19.8 hours"],
       ["Planned non-productive time (56 changeovers + 48 mould cleans)", "356 h = 0.64% of busy time"]],
      [4.8, 2.4])

P("A press that is 100% booked cannot recover a single lost hour. Whatever delay lands on its "
  "first block rides untouched to its last. The data proves it precisely:")
BULLET("of a delayed block's delay is INHERITED from the previous block on the same press -- not "
       "caused by its own missing kit. It is a queue, not a bad item.", "89.6% ")
BULLET("of 86 presses have a delayed HEAD block, binding reason = KIT. Median head delay 255.6 h "
       "(10.6 days).", "79 ")
BULLET("of 86 presses show ZERO delay growth after the head. The delay does not accumulate -- it is "
       "a level shift. Week 0 median delay 247 h; week 4 median delay 263 h.", "80 ")
BULLET("-- correlation between a press's head delay and its total overrun.", "0.806 ")
P()
P("So:     makespan  =  720 h  +  the worst head delay.     Nothing else is happening.",
  bold=True, size=11, color=RED)

P()
P("And there is almost no green-tyre buffer to absorb a head delay:", bold=True)
TABLE(["Opening WIP", "Value"],
      [["Green tyres on the floor at 1 June 07:00 (inventory.csv)", "6,139"],
       ["...already older than their 24 h shelf life at t=0", "727"],
       ["...that actually match a SKU in the plan", "4,541"],
       ["Press consumption rate", "12,230 tyres/day  (510/hour)"],
       ["**Hours of press cover the green-tyre WIP buys you", "**8.9 - 10.6 hours"]],
      [4.8, 2.4])

P("One shift. That is the entire cushion in the system. And -- critically -- it can NEVER be "
  "increased, because a green tyre's shelf life is 24 hours. You cannot stockpile green tyres. "
  "'Buy more WIP' is not available as a remedy here.", italic=True, color=RED)

doc.add_page_break()

# ═══════════════════════════════════════════════════════════════ SPLIT
H("THE 31 EXCESS DAYS -- WHERE EACH ONE COMES FROM", 1, RED)

P("Produced by holding everything else fixed and toggling one cause at a time. It adds up.")
TABLE(["#", "Cause", "File : line", "Days", "Owner"],
      [["1", "**Phase 6 drains the global kit pool in ALPHABETICAL press order, not time order",
        "phase6_curing_revision.py:333", "**20.9", "CODE"],
       ["2", "**Phase 6 never re-sequences a press's own queue -- one late block blocks every block "
             "behind it, even when their green tyres are already on the rack",
        "phase6_curing_revision.py:334, 377", "**3.1", "CODE"],
       ["3", "**Phase 5 fills building machines up to a 90%-of-month CAP instead of balancing them "
             "(3403 = 690 h; 3409 = 241 h)",
        "phase5_forward_placement_v2.py:750, 1878, 1250", "**7.0", "CODE"],
       ["", "**TOTAL", "", "**31.0", "**= the observed 31 days"]],
      [0.3, 3.5, 1.9, 0.6, 0.8])

P("Every one of the 31 days is CODE. Not one is a capacity shortage.",
  bold=True, size=12, color=GREEN)
P()
P("The capacity is genuinely there. Two independent capacity models agree:", bold=True)
TABLE(["Capacity check", "Value", "Verdict"],
      [["Phase 5 machines above 100% utilisation", "0 of 28", "OK"],
       ["Median machine utilisation", "63.8%", "OK"],
       ["Green-tyre BUILDING -- total load (11 machines x 720 h)", "5,573 h of 7,920 h = 70.4%", "OK"],
       ["Building incl. changeover (Arvind's model)", "87.4%", "TIGHT but OK"],
       ["LP-optimal peak building load, respecting real routing eligibility", "507 - 639 h of 720 h", "FEASIBLE"],
       ["**What Phase 5 actually put on the hottest building machine", "**690.4 h = 95.9%", "**AVOIDABLE"],
       ["Cold-start pipeline fill (compound -> first cured tyre)", "8 - 17 hours", "NOT the problem"]],
      [3.7, 2.4, 1.0])

P("An LP was solved over the true routing eligibility sets. The best achievable peak building "
  "load is ~507 h. Phase 5 put 690 h on machine 3403. Eligibility does NOT force this imbalance -- "
  "SKU 1325224716111SELS0 (594 h of work) is routing-eligible on 3408/3409/3410/3411, and Phase 5 "
  "put 100% of it on 3408 alone.", size=9, italic=True, color=GREY)

doc.add_page_break()

# ═══════════════════════════════════════════════════════════════ BUGS
H("THE THREE CODE BUGS, IN DETAIL", 1)

H("BUG 1 -- the kit pool is drained in alphabetical press order    [20.9 days]", 2, RED)
CODE('phase6_curing_revision.py\n\n'
     '  325  def revise_curing_schedule(plan, build_df):\n'
     '  329      pool = KitPool(build_df)                    # ONE global per-SKU FIFO\n'
     '  333      for press, g in plan.groupby("pressNo"):    # <<< alphabetical\n'
     '  334          g = g.sort_values("startTime")\n'
     '  335          prev_end = None\n'
     '  336          for _, r in g.iterrows():\n'
     '  345              kit_ready = pool.take(sku, qty)     # drains the GLOBAL pool\n'
     '  348              candidate_start = orig_start\n'
     '  349              if kit_ready is not None and kit_ready > candidate_start:\n'
     '  350                  candidate_start = kit_ready\n'
     '  351              if prev_end is not None and prev_end > candidate_start:\n'
     '  352                  candidate_start = prev_end')
P("THE FIX: iterate every curing block in global startTime order across ALL presses, keeping "
  "prev_end in a per-press dict. Then the kit goes to whoever needs it first. Structurally a "
  "small change.", bold=True, color=GREEN)
P("Worst-affected presses -- 5205 (748 h), 5203 (736 h), 5204 (704 h): the LAST three in the "
  "alphabetical sort. Zero-delay presses -- 4502, 4603, 4806: the FIRST three.",
  size=9, color=GREY)

P()
H("BUG 2 -- Phase 6 only ever shifts a block RIGHT    [3.1 days]", 2, RED)
P("candidate_start = max(original, kit_ready, prev_end). There is no min() anywhere in the file. "
  "Phase 6 also preserves each press's original block SEQUENCE -- so one block whose kit lands late "
  "blocks every block behind it, even when those blocks' green tyres are already sitting on the "
  "rack. Dispatching each press's queue in kit-ready order recovers 74.7 h.")
P("THE FIX: within a press, dispatch in kit-ready order, not plan order.", bold=True, color=GREEN)

P()
H("BUG 3 -- Phase 5's building 'balancer' is a cap, not a balancer    [7.0 days]", 2, RED)
CODE('phase5_forward_placement_v2.py\n\n'
     '   750  BUILDING_MONTH_CAP_H = 31 * 24 * 0.90          # = 669.6 h  <-- a CEILING, not a TARGET\n'
     '  1878  avail = [m for m in chosen if machine_load[m] < MACHINE_CAP_NS]\n'
     '  1250  score = (expected_finish_ns, machine_busy_ns[m])   # load is only a TIE-BREAKER')
P("A SKU only opens a NEW building machine once EVERY machine it already uses hits 669.6 h. The "
  "cap is a ceiling, not a target, so cap-and-spill degenerates into first-fit: machines fill to "
  "~670 h before anything spills. Result:")
TABLE(["Machine", "3403", "3408", "3407", "3406", "...", "3409", "3401"],
      [["Load (h)", "**690.4", "688.1", "674.7", "669.9", "...", "**241.2", "**262.0"],
       ["Utilisation", "**95.9%", "95.6%", "93.7%", "93.0%", "...", "**53.1%", "**36.4%"]],
      [0.9, 0.75, 0.75, 0.75, 0.75, 0.4, 0.75, 0.75])
P("922 of 1,289 building lots finish after their CPM latest-finish-time (median 40 h late, max "
  "313 h). Machine 3408's last finish -- 2026-07-06 12:37 -- IS the 36.2-day component makespan.")
P("THE FIX: set the cap to the eligibility-aware balanced target (~507-571 h), not 90% of the "
  "month; and make machine load a PRIMARY sort key, not a tie-breaker.", bold=True, color=GREEN)

P()
P("IMPORTANT: 750 of the 761 late green-tyre lots were blocked because the BUILDING MACHINE WAS "
  "BUSY -- not because a component was late. The components had been ready, on median, 67 hours "
  "earlier. Only 11 lots were genuinely waiting on a component. The upstream plant is not the "
  "problem.", italic=True, color=BLUE)

doc.add_page_break()

# ═══════════════════════════════════════════════════════════════ LIES
H("BUGS THAT COST 0 DAYS BUT MAKE THE SCHEDULE A LIE", 1, RED)
P("These do not change the makespan. They change whether you can believe it.", italic=True)

H("L1 -- 33,706 tyres are cured out of thin air    [DATA hole wrapped in a CODE bug]", 2, RED)
P("GT 2568 HT2 and GT 1482 UHL (SKUs 1325225518111HRHB0, 1325214812074TUHL0) have NO GT BUILDING "
  "routing row. So no lots, no green tyres. Phase 6 cures them anyway:")
CODE('phase6_curing_revision.py -- KitPool.take()\n\n'
     '  301      if sku not in self.lots or qty <= 0:\n'
     '  302          return None          # SKU unknown          -> None\n'
     '  319      if need > 0:\n'
     '  320          return None          # NOT ENOUGH KIT       -> None\n'
     '  ...\n'
     '  349      if kit_ready is not None and kit_ready > candidate_start:\n'
     '                                    # None  =>  NO CONSTRAINT')
P("None means 'no constraint'. A TOTAL SHORTAGE and KIT-IS-READY-NOW are indistinguishable, and "
  "produce zero deferral and zero warning. It fails OPEN.", bold=True, color=RED)
P("Cross-check that closes the arithmetic: the press plan needs 366,902 green tyres. Phase 1b "
  "explodes only 333,196. The gap is 33,706 -- exactly 19,036 (GT 2568 HT2) + 14,670 (GT 1482 UHL).",
  size=9, color=GREY)
P("PLANT: add these two items to routing.csv and itemtype_master.csv.   CODE: KitPool.take() must "
  "distinguish MISSING from READY and fail LOUDLY.", bold=True, color=GREEN)
P("Honest note: fixing the data makes the makespan WORSE, not better -- it adds ~571 building "
  "hours. A balanced building assignment still absorbs it.", size=9, italic=True, color=GREY)

P()
H("L2 -- 87% of tyres are cured from EXPIRED green tyres    [CODE bug]", 2, RED)
P("Green tyre MaxAging = 24 h -- confirmed twice, in aging_master.csv AND in the plant's own aging "
  "table image. Phase 6 defers presses by up to 31 days and NEVER RE-AGES ANYTHING. It never "
  "imports aging_master, never re-runs Phase 5, never re-checks a shelf life.")
TABLE(["Measure", "Value"],
      [["**Tyres cured from a green tyre older than 24 h", "**320,576 of 366,902   (87%)"],
       ["**Worst green-tyre age at the press", "**736 h  =  30.7 DAYS   (shelf life: 1 day)"],
       ["Green tyres that would have to be standing on the floor to sustain this",
        "~121,000  (the plant's racks hold HOURS, not weeks)"]],
      [3.4, 3.6])
P("This is not merely a shelf-life violation -- it is a STORAGE IMPOSSIBILITY. CTP has AGV-served "
  "press-side racks holding hours of cover, not a green-tyre warehouse. The schedule requires a "
  "building that does not exist.", bold=True, color=RED)
P("What actually happens to a 9-day-old green tyre at CTP [plant]: FIFO is enforced by the "
  "barcode/AGV system; past 24 h it goes automatically to the QA hold cage. QA may release a "
  "marginal over-age (~36 h) for domestic non-critical SKUs. Export (DOT/E-mark) and OEM tyres get "
  "ZERO concession. Beyond that it is scrapped -- cut, and the rubber goes to reclaim. There is no "
  "rework path; the splices are internal. Failure modes: bloom kills green tack (ply-splice open, "
  "belt-edge separation), trapped air/blisters, creep off-round (RFV/conicity rejects), and -- the "
  "Chennai-specific one -- scorch: the compound's scorch reserve burns down at 35-40 C shop "
  "ambient, so after 9 days in a Tamil Nadu June the surface has pre-cured. The 24 h limit is not "
  "conservative at CTP. In summer it is barely adequate.", size=9)
P("Good news: this collapses when the makespan is fixed. It is a symptom of Bugs 1-3, not an "
  "independent defect.", bold=True, color=GREEN)

P()
H("L3 -- Phase 6 has no horizon at all    [CODE bug]", 2, RED)
P('config.yaml:60 sets  enforce_strict_horizon: true.  The word "horizon" appears ZERO times in '
  'phase6_curing_revision.py. Phase 6 scheduled into August without a single warning.')

P()
H("L4 -- Phase 6 never reads the opening WIP at all    [CODE bug]", 2, AMBER)
P("KitPool is built ONLY from Phase 5's building lots. inventory.csv is never loaded into it. So "
  "the 6,139 green tyres physically on the floor on 1 June are invisible to the press scheduler. "
  "(Seeding them buys ~0.3 days -- small, but it is free and it is correct.)")

P()
H("L5 -- the WIP's age is thrown away    [CODE bug]", 2, AMBER)
P("inventory.csv carries produced_time on every row. db_loader.py's load_wip_by_item groups by "
  "itemcode and sums inventory -- it never reads produced_time. All WIP is treated as available at "
  "t=0 with a FULL shelf life, though its median age at plan start is 71 h and its p90 is 314 h "
  "(some is 15 days old). Already dead at t=0: 727 green tyres, and 39,826 units of SLITTED "
  "MATERIAL (30% of that stock).")
P("This makes the schedule look BETTER than reality -- it over-credits the netting.", italic=True)

P()
H("L6 -- inventory.csv is NOT a floor snapshot    [DATA]", 2, AMBER)
P("Look at the oldest lot of each item type against that item's own MaxAging:")
TABLE(["Item type", "MaxAging", "Oldest lot on hand at 1 Jun 07:00"],
      [["MASTER COMPOUND", "360.0 h", "359.9 h"],
       ["FINAL COMPOUND", "120.0 h", "119.8 h"],
       ["CALANDARED ROLL", "72.0 h", "71.3 h"],
       ["Tread", "72.0 h", "71.9 h"],
       ["Bead Apex", "72.0 h", "71.7 h"],
       ["Steel Belt", "24.0 h", "23.5 h"],
       ["Ply", "24.0 h", "23.6 h"]],
      [2.4, 1.8, 2.8])
P("Every single one lands within ~1 hour of its shelf life. This file was produced by "
  "WHERE produced_time > T0 - MaxAging. It is 'everything ever made that has not expired yet' -- "
  "never netted for what May actually consumed. It is an UPPER BOUND, not a stock.",
  bold=True, color=AMBER)
P("Consequence: the COMPOUND figures are fantasy -- 2,726 t of master compound is ~8 days of the "
  "whole plant's output standing in the mixing store, and it is 16.7x the plant's OWN buffer target "
  "(buffer_master.csv says 24 h). The semi-finished and green-tyre numbers ARE realistic (1.1-3.3x "
  "the buffer standard). Trust those; do not trust the compound stock.")

P()
H("L7 -- MASTER MIXING is not scheduled at all    [CODE bug]", 2, RED)
P("routing.csv is unambiguous: operation_seq 10, department MASTER MIXING, 4 Banburys "
  "(270M, 430-1, 430-2, 440M), 6,972 rows. The inventory production_ids are Banbury lot IDs "
  "(BAN20260517044352_28). Master compound IS mixed in-house at CTP.")
TABLE(["Measure", "Value"],
      [["MASTER MIXING lots in phase5_schedule", "**0"],
       ["MASTER COMPOUND lots in phase2_lots", "**0"],
       ["Net MASTER COMPOUND demand after WIP netting", "**3,520,630 kg  --  UNSCHEDULED"],
       ["The 4 Banburys in phase5_machine_utilization", "**absent entirely"]],
      [4.2, 2.8])
P("FINAL MIXING, by contrast, works correctly (375 lots, 453 busy hours). So the netting logic is "
  "sound -- it is simply not wired to the master-mix stage.")
P("Capacity is NOT the issue: the unscheduled tonnage needs only ~14-19% of the 4 Banburys' month. "
  "But note -- fixing this makes the schedule LONGER, not shorter. Your 36.2-day component span "
  "currently EXCLUDES an entire upstream stage.", bold=True, color=AMBER)

P()
H("L8 -- plan_id is a constant    [CODE smell]", 2, AMBER)
P('plan_id == "CTP_PCR" on all 7,080 rows. It is not an ID. Every curing lot therefore gets '
  'lot_id = "CURE_CTP_PCR". Phase 6 also APPENDS its rows to phase5_floor_schedule_updated.csv, '
  'which accumulates on every re-run.')

doc.add_page_break()

# ═══════════════════════════════════════════════════════════════ PLANT
H("A SEPARATE PROBLEM: THE PLAN ITSELF ASSUMES 100% PRESS OEE", 1, AMBER)

P("This does NOT cause the 61 days -- the scheduler does not model OEE, and in the scheduler's own "
  "arithmetic 30 days is achievable. But it means that even a PERFECTLY fixed scheduler produces a "
  "30-day schedule the real plant cannot execute. Keep the two statements separate.",
  bold=True)

P()
P("MEASURED from plan.csv: the implied tyres-per-cycle is a median of 2.000 on a 2-cavity press. "
  "480 min / 22 min cycle = 21.8 cycles x 2 cavities = 43.6 -> qty 44. The LP took every single "
  "minute of every shift.", bold=True, color=RED)

TABLE(["86 presses at...", "Makeable in June", "Plan (366,902) is then..."],
      [["100% OEE  (what the plan assumed)", "414,035", "88.6% loaded"],
       ["**85% OEE  (realistic CTP PCR servo press)", "**351,930", "**104.3% loaded -- OVER"],
       ["82% OEE  (the plant's own planning value)", "339,509", "108.1% loaded -- OVER"]],
      [2.6, 2.0, 2.4])

P("At a realistic OEE, 366,902 tyres is ~4.3% ABOVE the physical ceiling of 86 presses -- before "
  "a single upstream constraint is considered. A real CTP curing plan loads presses to 82-85%: "
  "PM 2-3%, unplanned mould change 3-4%, breakdown 4-6%, bladder change + quality hold 2-3%. "
  "This plan budgets 0.64%.")

P()
P("THE FREE FIX -- there are 6 presses in routing.csv that the plan never uses:", bold=True, color=GREEN)
CODE('  4812    4813    4816    4837    4838    5206\n\n'
     '  routing.csv lists 92 curing presses.   plan.csv uses 86.')
TABLE(["Scenario", "Makeable", "Verdict"],
      [["86 presses @ 85% OEE", "351,930", "**NOT feasible (plan is 104% loaded)"],
       ["**92 presses @ 85% OEE", "**376,483", "**FEASIBLE (plan is 97.5% loaded)"]],
      [2.6, 1.8, 2.6])
P("Find out why those six are excluded. If they are down for overhaul, say so. If it is a data "
  "omission, that omission is worth 25,000-29,000 tyres a month.", bold=True)

P()
P("The plant's recommendation: commit 355,000-360,000 tyres on 92 presses and hold the rest as "
  "upside. 366,902 on 86 presses is not a plan a CTP planner would sign -- at 97.5% loading, one "
  "bladder failure eats the whole margin.", italic=True, color=AMBER)

P()
P("ALSO FLAGGED: Belt cutter 801 is a SINGLE machine with no alternate, at ~82% scheduled load "
  "(~92% at real OEE), feeding the entire PCR plant. It is a single point of failure. If volume "
  "goes above ~370k/month, the next capex is a second belt cutter, not another press.",
  size=9, color=AMBER)

doc.add_page_break()

# ═══════════════════════════════════════════════════════════════ FALSE
H("HYPOTHESES WE TESTED AND FOUND FALSE", 1, GREY)

P("These were our own suspicions going in. Each was checked against the data and each was WRONG. "
  "They are recorded so nobody re-investigates them -- and because one of them shows how easily a "
  "bad premise propagates.", italic=True)

TABLE(["We suspected", "The data says", "Verdict"],
      [["Bead apex has a 72 h MINIMUM aging, which alone pushes everything 3 days right",
        "BA12001: MinAging = 0.0 h, MaxAging = 72.0 h. We had swapped MIN for MAX. Across all 2,108 "
        "aging rows the only MIN values are {0, 0.25, 2, 4, 6} h. ZERO items have a MIN aging >= 24 h. "
        "The largest is Inner Liner at 6 h.", "FALSE"],
       ["...and (raised by an expert, on the strength of OUR false premise) 'something in the code is "
        "reading MaxAging into the min-aging slot'",
        "WE CHECKED THE CODE. phase2_lots shows Bead Apex min_aging_h = 0.0, max_aging_h = 72.0. "
        "The code reads it CORRECTLY. This finding was an echo of the false premise we fed the expert.",
        "RETRACTED"],
       ["There is no green-tyre WIP at all",
        "6,139 green tyres, 54 codes (4,541 match plan SKUs). But that is only 8.9-10.6 h of press "
        "cover -- and a 24 h shelf life means it can never be larger.", "FALSE"],
       ["There is no bead WIP", "Bead Bundle 28,296 + Bead Apex 15,471 = 43,767 units.", "FALSE"],
       ["WIP netting is broken",
        "It works. Gross 29,888,497 -> net 27,438,930 (8.2% consumed); MASTER COMPOUND netted 33.5%.",
        "FALSE"],
       ["Aging minimums push the schedule right",
        "Summing MIN agings down the longest BOM chain costs HOURS, not days. Contribution to the "
        "31 days: approximately zero.", "FALSE"],
       ["Capacity is short somewhere",
        "No machine exceeds 100%. Median 63.8%. Building 70-87%. Cold-start pipeline fill is 8-17 "
        "HOURS. The plant can make these tyres in 30 days.", "FALSE"],
       ["'We are taking NO lead time'",
        "Phase 5 already starts components at 2026-05-31 07:00 -- 24 h BEFORE the plan. 156 lots run "
        "in that pre-build day. (This is correct behaviour; it is components only, no green tyres.)",
        "FALSE"],
       ["The plan is 213 SKUs",
        "plan.csv has 36 unique SKUs, 34 of them producing. (228 finished products in routing is the "
        "MASTER, not the plan.)", "FALSE"],
       ["The plan itself is infeasible / the scheduler cannot reach 30 days",
        "In the scheduler's own arithmetic it CAN. With the three code bugs fixed it lands at ~30-31 "
        "days. (The plan IS over the real-world OEE ceiling -- but that is a different problem, "
        "above.)", "FALSE"]],
      [1.8, 4.0, 0.8])

P("The second row is the important one. We gave an expert a wrong premise as if it were fact, and "
  "he reasoned correctly from it to a wrong conclusion -- flagging a code bug that does not exist. "
  "Every expert brief in this investigation opened with 'treat anything I say as a HYPOTHESIS TO "
  "TEST'. That instruction is what let us catch it.", italic=True, color=GREY, size=9)

doc.add_page_break()

# ═══════════════════════════════════════════════════════════════ INHERITED
H("THIS BUG IS INHERITED FROM BTP v6 -- BANMORE HAS IT TOO", 1, RED)

P("ctp_v6/phases/phase6_curing_revision.py is BYTE-IDENTICAL to "
  "v6_wave_p2/phases/phase6_curing_revision.py. We did not write this bug. We ported it.", bold=True)
CODE('$ diff -q v6_wave_p2/phases/phase6_curing_revision.py  ctp_v6/phases/phase6_curing_revision.py\n'
     '  (no output -- the files are identical)\n\n'
     '$ grep -n \'groupby("pressNo")\'  v6_wave_p2/phases/phase6_curing_revision.py\n'
     '  333:    for press, g in plan.groupby("pressNo"):')
P("Line 333 is the same line in both plants. Whatever BTP Banmore's Phase 6 is currently producing, "
  "it is handing out its kit in alphabetical press order too. This is worth an hour of somebody's "
  "time on the BTP side.", bold=True, color=RED)

doc.add_paragraph()

# ═══════════════════════════════════════════════════════════════ TODO
H("WHAT TO DO, IN ORDER", 1, GREEN)

TABLE(["#", "Action", "Where", "Buys", "Effort"],
      [["1", "**Drain the kit pool in global chronological order across all presses",
        "phase6:333", "**20.9 days", "Small"],
       ["2", "**Dispatch each press's queue in kit-ready order, not plan order",
        "phase6:334", "**3.1 days", "Small"],
       ["3", "**Balance building load to the LP target (~507-571 h), not a 90%-of-month cap; make "
             "machine load a PRIMARY sort key",
        "phase5:750, 1878, 1250", "**7.0 days", "Medium"],
       ["4", "**Make KitPool.take() distinguish MISSING kit from READY kit, and FAIL LOUD",
        "phase6:301, 319, 349", "**exposes a 33,706-tyre hole", "Small"],
       ["5", "Enforce the horizon in Phase 6 (config already asks for it)",
        "phase6", "correctness", "Small"],
       ["6", "Seed KitPool from inventory.csv (opening green tyres are currently invisible to it)",
        "phase6", "0.3 days", "Small"],
       ["7", "Re-age green tyres after Phase 6 moves a press; report every expiry",
        "phase6 / new phase7", "correctness", "Medium"],
       ["8", "Schedule MASTER MIXING (3.52M kg, 4 idle Banburys). Expect the schedule to get LONGER.",
        "phase2 / phase5", "correctness", "Medium"],
       ["9", "Use produced_time when netting WIP -- 15-day-old stock is not fresh",
        "db_loader.py", "correctness", "Small"],
       ["10", "**PLANT: supply routing + itemtype rows for GT 2568 HT2 and GT 1482 UHL",
        "routing.csv, itemtype_master.csv", "**33,706 real tyres", "PLANT"],
       ["11", "**PLANT: why are presses 4812/4813/4816/4837/4838/5206 not in the plan?",
        "plan.csv", "**~25-29k tyres/month", "PLANT"],
       ["12", "**PLANT: confirm Bead Bundle shelf life (26 BW##### items have NO aging row -> "
              "currently IMMORTAL at 365 days). Industry estimate is 168 h -- DO NOT ADOPT WITHOUT "
              "PLANT CONFIRMATION.",
        "aging_master", "correctness", "PLANT"],
       ["13", "**PLANT: re-run the curing LP at 82-85% press OEE, not 100%",
        "plan.csv", "**a schedule that survives the floor", "PLANT"]],
      [0.35, 3.3, 1.5, 1.2, 0.7])

P()
P("After steps 1-3, curing lands at ~30-31 days with essentially the whole plan cured in-window -- "
  "in the scheduler's arithmetic, and provided the plant supplies the two missing routings.",
  bold=True, size=11, color=GREEN)

P()
P("What we are explicitly NOT recommending:", bold=True)
BULLET("More capacity. No station is above 100%. There is no shortage.")
BULLET("More green-tyre WIP. A 24 h shelf life makes green-tyre stockpiling physically impossible. "
       "It is a buffer, never a bank.")
BULLET("A pre-build week. Cold-start pipeline fill is 8-17 HOURS, and Phase 5 already pre-builds 24 h.")
BULLET("De-rating the plan -- at least not for scheduler reasons. (The OEE ceiling is a separate, "
       "real argument for de-rating by ~4%.)")

P()
P("The honest warning, from the bottleneck architect: even fully fixed, this plan runs building at "
  "94-96% on days 0-16, curing at 89%, 82 of 86 presses at zero slack, and a 24 h green-tyre shelf "
  "life that forbids any buffer. It is arithmetically feasible and operationally brittle. It will "
  "work on paper and break on the floor the first time a press goes down. Once the bugs are fixed, "
  "the real conversation is putting ~5% slack into the drum.", italic=True, color=AMBER)

doc.add_paragraph()
P("Every figure was computed from ctp_v6/ inputs and outputs and can be reproduced. Three "
  "independent re-implementations of Phase 6 agree on the counterfactuals (40.08 / 40.1 / 40.3 days). "
  "Contributors: hostile code auditor; Arvind Rao (bottleneck architect); Vikram Iyer (CTP Chennai plant).",
  size=8, italic=True, color=GREY)

doc.save(OUT)
print(f"WRITTEN: {OUT}")
