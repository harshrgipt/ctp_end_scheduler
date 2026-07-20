"""
CTP_ERROR_TRACE.docx — where does the schedule first go wrong?

Traces 3 real SKUs (each >20k tyres) through all 9 phases and pins the exact phase
where the output first becomes harmful, and why.

Sources: two independent expert traces (scheduling-logic + data-correctness) + direct
measurement. Every number computed from ctp_v6_v2/. Nothing assumed.

Run:  python make_error_trace_docx.py
"""
import os
from docx import Document
from docx.shared import Pt, RGBColor, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "CTP_ERROR_TRACE.docx")
RED = RGBColor(0xC0, 0x00, 0x00); AMBER = RGBColor(0xB4, 0x6A, 0x00)
GREEN = RGBColor(0x1E, 0x7A, 0x3C); GREY = RGBColor(0x59, 0x59, 0x59); BLUE = RGBColor(0x1F, 0x3F, 0x77)

doc = Document()
for s in doc.sections:
    s.left_margin = s.right_margin = Inches(0.55); s.top_margin = s.bottom_margin = Inches(0.5)
st = doc.styles["Normal"]; st.font.name = "Calibri"; st.font.size = Pt(9.5)
st.element.rPr.rFonts.set(qn("w:eastAsia"), "Calibri")


def shade(c, h):
    tcPr = c._tc.get_or_add_tcPr(); sh = OxmlElement("w:shd")
    sh.set(qn("w:val"), "clear"); sh.set(qn("w:fill"), h); tcPr.append(sh)


def H(t, lvl=1, c=BLUE):
    p = doc.add_heading(t, level=lvl)
    for r in p.runs:
        r.font.color.rgb = c; r.font.name = "Calibri"
    return p


def P(t="", bold=False, color=None, size=9.5, italic=False, after=4):
    p = doc.add_paragraph(); p.paragraph_format.space_after = Pt(after)
    r = p.add_run(t); r.bold, r.italic = bold, italic; r.font.size = Pt(size)
    if color:
        r.font.color.rgb = color
    return p


def CODE(t):
    p = doc.add_paragraph(); p.paragraph_format.left_indent = Inches(0.2)
    p.paragraph_format.space_after = Pt(6)
    r = p.add_run(t); r.font.name = "Consolas"; r.font.size = Pt(8)
    r.element.rPr.rFonts.set(qn("w:eastAsia"), "Consolas")
    return p


def BUL(t, bp=None):
    p = doc.add_paragraph(style="List Bullet"); p.paragraph_format.space_after = Pt(2)
    if bp:
        p.add_run(bp).bold = True
    p.add_run(t); return p


def TABLE(headers, rows, widths=None, fs=8):
    t = doc.add_table(rows=1, cols=len(headers)); t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.LEFT
    for i, h in enumerate(headers):
        c = t.rows[0].cells[i]; c.text = ""
        r = c.paragraphs[0].add_run(h); r.bold = True; r.font.size = Pt(fs)
        r.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF); shade(c, "1F3F77")
    for row in rows:
        cells = t.add_row().cells
        for i, v in enumerate(row):
            cells[i].text = ""; txt = str(v).replace("**", ""); bold = str(v).startswith("**")
            r = cells[i].paragraphs[0].add_run(txt); r.font.size = Pt(fs); r.bold = bold
            if txt.startswith("OK") or txt.startswith("CORRECT") or txt.startswith("YES"):
                r.font.color.rgb = GREEN; r.bold = True
            elif txt.startswith("HARM") or txt.startswith("WRONG") or txt.startswith("ROT"):
                r.font.color.rgb = RED; r.bold = True
            elif txt.startswith("SEED") or txt.startswith("anchor") or txt.startswith("ANCHOR"):
                r.font.color.rgb = AMBER; r.bold = True
    if widths:
        for i, w in enumerate(widths):
            for row in t.rows:
                row.cells[i].width = Inches(w)
    doc.add_paragraph().paragraph_format.space_after = Pt(2); return t


# ═══ TITLE
tp = doc.add_paragraph(); tp.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = tp.add_run("WHERE DOES THE SCHEDULE FIRST GO WRONG?"); r.bold = True
r.font.size = Pt(20); r.font.color.rgb = BLUE
sp = doc.add_paragraph(); sp.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = sp.add_run("CTP Chennai (PCR) | 3 real SKUs traced through all 9 phases\n"
               "Two independent expert traces + direct measurement | 2026-07-15")
r.font.size = Pt(9); r.font.color.rgb = GREY
doc.add_paragraph()

# ═══ THE ANSWER
H("THE ANSWER, IN ONE SENTENCE", 1, RED)
P("Every phase from 0 through 5 is COMPUTATIONALLY CORRECT — every quantity is right, every "
  "tyre is produced. The schedule first goes wrong at PHASE 4's ANCHOR: it pins each green-tyre "
  "building deadline to the ORIGINAL plan.csv press time — which PHASE 6 then slides +50 to +200 "
  "hours later — and NOTHING TELLS BUILDING. So the green tyre is built for a press slot that no "
  "longer exists, and rots on the rack.", bold=True, size=12, color=RED)
P()
P("Your two prime suspects are CLEARED: lot-sizing-on-3-day-waves (phase 2) is correct, and the "
  "CPM math (phase 4) is correct. The CPM's only sin is WHAT IT ANCHORS ON, not how it computes.",
  bold=True, color=GREEN)

doc.add_paragraph()
H("THE 3 SKUs TRACED", 1)
TABLE(["SKU", "tyres", "presses", "green tyre over 24h", "verdict"],
      [["1D25215013008SXC10", "53,914", "19 (spread)", "**0%", "OK -- building IS the bottleneck, stays fresh"],
       ["1325215813079TUNE3", "27,738", "**5 (concentrated)", "**75%", "ROT -- building outruns 5 presses"],
       ["1D25214012008QXPCT", "22,464", "10 (spread)", "6%", "mild"]],
      [2.0, 0.9, 1.3, 1.5, 2.3])
P("Same pipeline. Same code. One SKU is 0% over-age, another is 75%. THAT is the clue: the harm is "
  "SELECTIVE. It only bites when building can OUTRUN the press. See section 3.", bold=True)

doc.add_page_break()

# ═══ PHASE BY PHASE — the user's questions
H("PHASE BY PHASE -- IS EACH ONE CORRECT? (your exact questions, answered)", 1)

P("phase0 -- VALIDATE INPUTS: CORRECT.", bold=True, color=GREEN)
P("Report-only. Byte-identical to v6. Names the data holes; changes nothing.", size=9)

P("phase1_5 -- WAVES (\"use the curing schedule, make the waves\"): CORRECT.", bold=True, color=GREEN)
P("Every curing block is sliced into a 3-day wave on the 07:00 IST plant-day boundary. "
  "Verified: 0 blocks with no wave, 0 duplicate block-ids, across all 3 SKUs (1,086 / 412 / 520 "
  "blocks -> W01-W07 / W01-W10 / W01-W06). Byte-identical to v6.", size=9)

P("phase1b -- DEMAND EXPLOSION (\"use the BOM for demand\"): CORRECT.", bold=True, color=GREEN)
P("The BOM is exploded per block. Hand-checked against bom.csv for all 3 SKUs: green-tyre demand = "
  "plan EXACTLY (53,914 / 27,738 / 22,464); every component cell = child_quantity x block-qty to the "
  "unit; 0 mismatches across 55 / 54 / 62 components. The v6 SUM-not-first-row bug is fixed and holds. "
  "All 3 SKUs HAVE a green tyre in their BOM. UOMs match the routing (no M-vs-MM trap).", size=9)

P("phase1c -- MRP NETTING (\"use the correct WIP file\"): CORRECT WIP FILE, one SAFE imperfection.",
  bold=True, color=AMBER)
P("It uses inputs/inventory.csv (the right file). Green-tyre WIP is netted against real matched stock "
  "(273 / 540 / 267 units). Net never goes negative. ONE numeric imperfection: inner-liner and "
  "cap-strip opening stock is STRANDED by a code mismatch -- the BOM asks for IL0xx / "
  "'CAP 66 - CAPSTRIP', the inventory holds SQ-xxx / 'CAP 66' (ZERO overlap). 10,140 + 3,005 units of "
  "real stock are ignored, so their net demand is OVER-STATED. BUT THIS IS SAFE: it over-produces, it "
  "never short-ships. It does NOT corrupt the green-tyre count.", size=9)

P("phase2 -- LOT SIZING (\"how is lot sizing done on 3-day waves?\"): CORRECT.", bold=True, color=GREEN)
P("YOUR SPECIFIC QUESTION. The rule: a 3-day wave is sub-divided into ~12 h buckets, then capped by "
  "duration (~7 h) AND by the item's aging window. For green tyres that window is the 24 h shelf "
  "life. Verified for all 3 SKUs: lot quantities SUM EXACTLY to net demand (53,641 / 27,198 / 22,197), "
  "surplus = 0 (no over-build, no short-ship), aging window (0.25 h, 24 h) correct. 113 / 80 / 52 "
  "green-tyre lots. THE WAVE SIZING IS NOT THE PROBLEM.", size=9)

P("phase3 -- DAG (\"is the DAG built correctly?\"): CORRECT.", bold=True, color=GREEN)
P("Every green-tyre lot carries its full 9-component kit (113/113, 78/80, 52/52). The 2 'missing-belt' "
  "lots in TUNE3 are the DAY-1 lots (830 tyres) whose belts come from OPENING STOCK -- severing that "
  "edge is CORRECT WIP sourcing, not a bug. Now deterministic (v6's hash-order bug fixed).", size=9)

P("phase4 -- CPM WINDOW (\"this can make errors in placing\"): MATH CORRECT, ANCHOR HARMFUL.",
  bold=True, color=AMBER)
P("YOUR SUSPICION. The EST/EFT/LST/LFT math is CORRECT. But the terminal ANCHOR is the problem: "
  "LFT = original plan.csv press time - min_aging - buffer (phase4_cpm.py:423-427). It commits "
  "building to a press time that PHASE 6 WILL LATER MOVE. Result: 32/113, 18/80, 14/52 lots are "
  "already flagged 'infeasible' (EFT > LFT), one pair per wave -- a TRUE reflection of the "
  "plan-anchor vs building capacity, not a math error. THIS IS WHERE THE HARM IS SEEDED.", size=9)

P("phase5 -- FORWARD PLACEMENT (\"is placement done correctly?\"): CORRECT given its target.",
  bold=True, color=GREEN)
P("Every lot is placed on a routing-legal machine; all placed (113/113, 80/80, 52/52). It aims at "
  "phase4's LFT. For the big SKU, building is the bottleneck (19 presses to feed), so it lands 184 h "
  "LATE -- and therefore FRESH. For the mid SKU, building is NOT the bottleneck, so it finishes 14 h "
  "EARLY -- and the tyre then waits. Placement itself is correct; it faithfully hits a target that is "
  "the wrong target.", size=9)

P("phase6 -- CURING REVISION (\"how is this done? does it take care of everything?\"): "
  "the HARM MATERIALISES here.", bold=True, color=RED)
P("YOUR QUESTION. phase6 re-times each press: candidate_start = max(original, kit_ready, prev_end). "
  "It does NOT design a new curing plan -- it SLIDES the existing one to whenever the kit and the "
  "press queue allow. Measured slide: +200 h (big) / +50 h (mid) / +62 h (spread). AND IT DOES NOT "
  "TELL BUILDING. So the green tyre that phase5 built for the ORIGINAL press time now waits until the "
  "SLID press time. For the mid SKU: 92.7% of blocks are press-queue-bound, the tyre waits a median "
  "of 54 h in the FIFO pool, and rots (75% over the 24 h shelf life).", size=9)

doc.add_page_break()

# ═══ THE MECHANISM
H("WHY -- THE MECHANISM (and why it is SELECTIVE)", 1, RED)
CODE('  phase4:  building deadline (LFT) = ORIGINAL plan.csv press time\n'
     '              |\n'
     '              v\n'
     '  phase5:  build the green tyre to hit that deadline\n'
     '              |\n'
     '              v\n'
     '  phase6:  SLIDE the press +50 to +200 h (kit late / press queue)\n'
     '              |\n'
     '              X   <-- NO FEEDBACK ARROW. Building is never told.\n'
     '\n'
     '  RESULT: green tyre built for a press slot that moved. It waits. Shelf life = 24 h.')

P()
P("WHY ONE SKU IS 0% AND ANOTHER IS 75% -- this is the key correction to the simple story:",
  bold=True, size=11)
TABLE(["", "SXC10 (19 presses)", "TUNE3 (5 presses)"],
      [["Building vs press", "building IS the bottleneck", "**building OUTRUNS the presses"],
       ["Build finishes", "184 h LATE vs LFT", "14 h EARLY vs LFT"],
       ["Last GT built", "day 29.9", "day 25.9"],
       ["Last press block", "day 30.3", "**day 29.1"],
       ["So the tyre...", "cured almost immediately (FRESH)", "**waits 3+ days on the rack (ROTS)"],
       ["**Over 24h", "**0%", "**75%"]],
      [1.8, 2.3, 2.6])
P("It ONLY bites when building can outrun the press. A SKU pinned to FEW presses is consumed slowly, "
  "so building overshoots and the tail rots. A SKU on MANY presses is consumed fast, so building can't "
  "keep up and stays fresh. Plant-wide THIS run: 38.5% of tyres cured over 24 h old; makespan "
  "2026-07-12; 845 blocks past the horizon.", bold=True)

doc.add_paragraph()

# ═══ AMPLIFIER
H("AN AMPLIFIER THE CODE FLAGS ITSELF -- and it is a DATA fix you can make now", 1, AMBER)
P("phase5 builds green tyres against a 72 h window; the plant's real shelf life is 24 h. The code "
  "PRINTS this on every run:", bold=True)
CODE('  !! phase2 and phase5 DISAGREE: phase2=24 h, phase5=72.0 h.\n'
     '     Set green_tyre_max_age_h: 24 in config.yaml to reconcile them.')
P("Where the 24 comes from -- BOTH the plant's own aging_master.csv (Green Tyre MaxAging = 24.0) AND "
  "the plant's aging-table image say 24 h. The 72 is v6's hard-coded BTP override. This is the SAME "
  "class as efficiency 0.96, transfer time, and the 648 h cap: a v6 constant that should take CTP's "
  "own DATA value.", bold=True)
P("Setting it to 24 caps how early building may run (it can no longer build 72 h ahead of a 24 h "
  "part). It does NOT fully close the gap -- the +54 h press queue on concentrated SKUs still "
  "dominates -- but it is a correct, free, data-backed tightening.", size=9, italic=True)

doc.add_paragraph()

# ═══ WHAT IS CORRECT
H("SO: HOW FAR IS THE OUTPUT CORRECT?", 1, GREEN)
TABLE(["phase", "correct?", "the number that proves it"],
      [["0 validate", "**OK", "report only, byte-identical to v6"],
       ["1_5 waves", "**OK", "0 orphan blocks, 0 duplicate ids (all 3 SKUs)"],
       ["1b demand", "**OK", "green-tyre demand = plan EXACTLY; 0 component mismatches"],
       ["1c netting", "**OK (1 safe over-build)", "net never negative; inner-liner/cap-strip stranded -> OVER-produce"],
       ["2 lots", "**OK", "lot qty SUMS to net demand; surplus 0; 24h window"],
       ["3 DAG", "**OK", "full 9-component kit; the 'missing belt' is correct WIP sourcing"],
       ["4 CPM math", "**OK", "EST/EFT/LST/LFT computed correctly"],
       ["**4 CPM anchor", "**ANCHOR HARMFUL", "**LFT pinned to ORIGINAL plan press time -- phase6 moves it"],
       ["5 placement", "**OK given target", "all lots placed; hits phase4's LFT faithfully"],
       ["**6 curing", "**HARM MATERIALISES", "**press slid +50 to +200h; nothing re-plans building; tyre rots"]],
      [1.6, 1.9, 3.2])

doc.add_paragraph()

# ═══ WHAT TO FIX
H("WHAT ACTUALLY HAS TO CHANGE", 1)
P("The error is NOT in any single phase's calculation. It is a MISSING FEEDBACK LOOP between phase6 "
  "and building. Three levers, honestly ranked:", bold=True)
TABLE(["#", "fix", "what it does", "note"],
      [["1", "**CLOSE THE LOOP: re-plan building against phase6's REVISED press times",
        "build the green tyre for the slot the press ACTUALLY runs, not the plan slot",
        "This is the (C) `converge_building_to_press` you REMOVED. It is the real fix."],
       ["2", "green_tyre_max_age_h: 72 -> 24",
        "stop letting building run 72 h ahead of a 24 h part",
        "FREE, data-backed (plant says 24). Partial -- caps build-early, not the press queue."],
       ["3", "green-tyre WIP cap = 24 h x consumption rate",
        "physically forbid the green-tyre queue from exceeding one shelf life",
        "makes over-age STRUCTURALLY impossible. Pushes makespan out (now acceptable)."]],
      [0.3, 3.0, 3.0, 2.4])
P()
P("Everything upstream of phase6 -- the waves, the demand, the netting, the lot sizing, the DAG, the "
  "CPM math -- is correct and does not need changing. The single defect is that building aims at a "
  "press time that phase6 later moves, with no arrow back. Close that arrow and the rot goes away.",
  bold=True, color=GREEN)

doc.add_paragraph()
P("Every number here was computed from ctp_v6_v2/ outputs and can be reproduced. Two independent "
  "expert traces (scheduling-logic + data-correctness) reached the same verdict, and this author's "
  "own end-to-end measurement agrees. Nothing was assumed.",
  size=8, italic=True, color=GREY)

doc.save(OUT)
print(f"WRITTEN: {OUT}")
