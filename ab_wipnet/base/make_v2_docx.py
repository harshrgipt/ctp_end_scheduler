"""
CTP_V2_AUDIT.docx  --  everything wrong with v2, everything fixed, everything left.

Sources: four independent expert investigations (a hostile code auditor, Arvind Rao x2,
plus direct measurement). Every number computed from ctp_v6_v2/.

The most important thing in this document is NOT the improvement. It is the section
"CHECKS THAT CANNOT FAIL" -- two of v2's own headline safety numbers are decorations.

Run:  python make_v2_docx.py
"""
import os
from docx import Document
from docx.shared import Pt, RGBColor, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "CTP_V2_AUDIT.docx")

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


def shade(c, h):
    tcPr = c._tc.get_or_add_tcPr()
    sh = OxmlElement("w:shd")
    sh.set(qn("w:val"), "clear")
    sh.set(qn("w:fill"), h)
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
            txt = str(v).replace("**", "")
            bold = str(v).startswith("**")
            r = cells[i].paragraphs[0].add_run(txt)
            r.font.size = Pt(fs)
            r.bold = bold
            if txt.startswith("BLOCKER") or txt.startswith("BROKEN"):
                r.font.color.rgb = RED
                r.bold = True
            elif txt.startswith("HIGH"):
                r.font.color.rgb = RED
            elif txt.startswith("MEDIUM"):
                r.font.color.rgb = AMBER
            elif txt.startswith("FIXED") or txt.startswith("OK"):
                r.font.color.rgb = GREEN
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
r = tp.add_run("CTP SCHEDULER v2 -- FULL AUDIT")
r.bold = True
r.font.size = Pt(22)
r.font.color.rgb = BLUE
sp = doc.add_paragraph()
sp.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = sp.add_run("Every flaw, every error, every suggestion.\n"
               "Four independent expert investigations + direct measurement.  |  2026-07-14")
r.font.size = Pt(9)
r.font.color.rgb = GREY
doc.add_paragraph()

# ══════════════════════════════════════════ THE RESULT
H("WHAT v2 ACTUALLY DELIVERS", 1, GREEN)
TABLE(["", "v1", "v2  (v6 defaults)", "v2 + balance_building_load"],
      [["**Makespan", "**61.0 d", "**36.2 d", "**35.5 d"],
       ["Cured in 30 days", "65.9%", "93.9%", "94.5%"],
       ["**Cured in 35 days", "**78.8%", "**99.6%", "**99.9%"],
       ["Cured in 40 days", "88.3%", "100%", "100%"],
       ["Green-tyre age at press (median)", "224.8 h", "17.6 h", "17.6 h"],
       ["Building peak", "690.4 h (96%)", "637.2 h (88.5%)", "**543.3 h (75.5%)"],
       ["Building spread", "--", "49.1 points", "**13.9 points"],
       ["Machine 3409", "--", "39.4%", "**67.4%"],
       ["Building changeovers", "--", "530", "**470  (FEWER)"],
       ["Press starvation over budget", "--", "198.2 h / 9 presses", "**46.5 h / 5 presses"],
       ["Green-tyre expiry", "87.4%", "**28.9%", "**31.1%  -- WORSE"]],
      [2.5, 1.3, 1.7, 1.9])
P("Deterministic: three consecutive runs are byte-identical in both modes.", size=8, color=GREY)

doc.add_paragraph()

# ══════════════════════════════════════════ THE HEADLINE
H("THE MOST IMPORTANT THING IN THIS DOCUMENT", 1, RED)
P("Two of v2's own headline SAFETY numbers are checks that CANNOT FAIL. I quoted both of them to "
  "you as evidence the schedule was safe. They are not evidence of anything.",
  bold=True, size=12, color=RED)

P()
H("FLAW 1 (BLOCKER) -- \"MATERIAL STARVATION = 0\" IS A TAUTOLOGY", 2, RED)
P("phase5_forward_placement_v2.py:1113-1145", color=GREY, size=8)
P("The POOLED-MHE PREDECESSOR MODEL treats same-item predecessors as ALTERNATIVES -- \"any 1 MHE "
  "supplies\" -- so a consumer may start when the EARLIEST same-item producer finishes. IT NEVER "
  "SUMS QUANTITY. Its only justification is MHE sub-lots. Measured:")
CODE('  lots with mhe_total == 1 : 6,780 / 6,780   (100.0%)\n'
     '  lots with mhe_total  > 1 :     0\n\n'
     '  THERE ARE NO MHE SUB-LOTS ON CTP. phase2 ITSELF PRINTS "MHE MODEL INERT".')
P("So same-item producers are DISTINCT, QUANTITY-CARRYING LOTS -- not interchangeable drums. "
  "The real test, run properly:")
CODE('  (consumer,item) groups where NOT ALL producer qty was finished at consumer start : 44\n'
     '     median material actually present : 64.5%\n'
     '     WORST                            : 33.3%\n\n'
     '  e.g. GT 1513 XPC1 MSIL_L0001 starts building with ONE THIRD of its bead apex.')
P("\"STARVED = 0\" is a property of the model, not evidence that material exists. Every "
  "\"artefact\" verdict downstream inherits this -- including my claim that the 52 negative-gap "
  "edges were harmless.", bold=True, color=RED)

P()
H("FLAW 2 (MEDIUM) -- \"ALL INVARIANTS HOLD\" IS ALSO A TAUTOLOGY", 2, RED)
P("phase6_curing_revision.py:1046-1105", color=GREY, size=8)
P("All four F1 invariants are consequences of the loop that produced the data:")
BULLET("candidate_start = max(orig_start, ...) >= orig_start, so \"blocks pulled EARLIER: 0\" can "
       "NEVER be non-zero.")
BULLET("prev_end[press] = new_end, and blocks are visited in original-startTime order, so \"press "
       "double-booking: 0\" and \"sequence changed: 0\" can NEVER be non-zero.")
BULLET("SKU-transitions follow from the sequence, so \"56 -> 56\" proves nothing.")
P("This is the SAME defect we just fixed in phase1b's demand gate -- \"a gate that cannot fail is "
  "not a gate, it is a decoration that costs you vigilance\" -- reintroduced in phase6, printing "
  "ALL INVARIANTS HOLD.", bold=True, color=RED)
P("(The invariants are still TRUE. They are just not TESTED. An independent re-walk of the output "
  "confirms 0 machine overlaps and 0 press-sequence breaks -- but that check must be written "
  "against the OUTPUT, not derived from the loop.)", italic=True, size=9)

doc.add_page_break()

# ══════════════════════════════════════════ THE FICTION
H("THE 99.9% COUNTS 34,303 TYRES THAT HAVE NO GREEN TYRE", 1, RED)
P("phase6_curing_revision.py -- kit_status", color=GREY, size=8)
CODE('  kit_status   blocks    tyres\n'
     '  READY         6,356  332,599\n'
     '  SHORT           619   34,303   <-- CURED ANYWAY. No green tyre was ever built.\n\n'
     '  34,303 tyres = 9.3% of the plan, across 18 SKUs\n'
     '  top:  1325225518111HRHB0  18,877     (= GT 2568 HT2, no routing proc_time)\n'
     '        1325214812074TUHL0  14,670     (= GT 1482 UHL, no routing proc_time)')
P("These are exactly the config's own `excluded_items` -- the DECLARED HOLE. Their green tyres are "
  "never built, yet phase6 still schedules the blocks AND THE KPI COUNTS THEM AS CURED.",
  bold=True, color=RED)
P("So \"99.9% cured inside 35 days\" is measuring a PARTIAL FICTION. The honest number is:",
  bold=True)
TABLE(["", "Tyres", "% of plan"],
      [["Plan", "366,902", "100%"],
       ["**Green tyres actually BUILT", "**332,599", "**90.7%"],
       ["**Cured from a green tyre that does not exist", "**34,303", "**9.3%"]],
      [3.4, 1.6, 1.6])
P("THIS MUST BE ON THE FACE OF ANY REPORT THAT GOES TO THE PLANT. It is not a new bug -- it is the "
  "known routing hole -- but the headline number hides it.", bold=True, color=RED)
P("TO FIX: the plant must supply proc_time for GT 2568 HT2 (machine 3409 is already there -- it "
  "needs ONE NUMBER; peers run 39.5-82 SEC, median 65) and GT 1482 UHL.", bold=True, color=GREEN)

doc.add_paragraph()

# ══════════════════════════════════════════ THE MISLEADING NUMBER
H("THE \"46% EXPIRED\" NUMBER IS A FAN-OUT ARTEFACT -- HERE IS THE REAL ONE", 1, AMBER)
P("v2 reports 10,122 of 21,831 DAG edges (46.4%) as EXPIRED. That number mixes two different things.")
TABLE(["Item", "Producer lots", "Fan-out (consumers/lot)", "% EDGES expired", "% LOTS dead before their FIRST consumer"],
      [["Cap Strip", "136", "**28", "68.9%", "**0.0%"],
       ["CALANDARED ROLL", "101", "30", "57%", "1.0%"],
       ["Tread", "212", "5", "41%", "10.4%"],
       ["**Steel Belt", "1,804", "**1", "53.5%", "**45.4%   <-- REAL"],
       ["**Ply", "1,231", "**1", "53.8%", "**40.4%   <-- REAL"]],
      [1.3, 1.1, 1.4, 1.2, 2.2])
P("A Cap Strip lot feeds ~28 consumers spread across the month. The lot is consumed FRESH (8.4 h "
  "after it is made) -- but its 28th EDGE is weeks away and scores \"expired\". ZERO cap-strip lots "
  "die before their first consumer.")
P("Steel Belt has fan-out 1, so a dead edge IS a dead lot. Its 45.4% is PHYSICAL AND REAL.",
  bold=True, color=RED)
P("\"% of EDGES expired\" is a fan-out artefact. \"% of LOTS dead before first consumer\" is the "
  "physical number. They were being quoted interchangeably -- by me.", bold=True)

P()
P("THE REAL AGING PROBLEM, stated correctly:", bold=True, color=RED)
CODE('  Steel Belt : 45.4% of 1,804 lots die before their FIRST consumer.\n'
     '               Shelf life 24 h. Made 21.4 h early (p90: 69 h).\n'
     '               BELT CUTTER 801 is a SINGLE machine at 80.7% -- no alternate exists.\n'
     '               It CANNOT deliver 1,804 lots JIT inside a 24 h shelf life. It must batch ahead.\n\n'
     '  Ply        : 40.4% of 1,231 lots. TWO cutters (1103/1104) at 50% each. NOT capacity -- dispatch.')
P("The Steel Belt number is a PLANT CAPACITY TRUTH, not a scheduler bug. The Ply number is a "
  "scheduler dispatch problem and IS fixable.", bold=True)

doc.add_page_break()

# ══════════════════════════════════════════ PROMISE
H("PROMISES WE BROKE", 1, RED)
TABLE(["#", "What", "Why it is a breach", "Fix"],
      [["**B1", "**seed_kitpool_from_inventory defaults to TRUE",
        "config.yaml states IN ITS OWN WORDS that this is \"(B), not (A), because v6's rule ('the pool "
        "starts empty') is executed correctly\". An admitted (B) POLICY must default to v6's behaviour. "
        "It does not. AND it moves the makespan by 21.7 HOURS (2026-07-08 09:42 -> 2026-07-07 12:03).",
        "**Set the default to FALSE. Turn it on deliberately."],
       ["B2", "A 125-tyre double-count",
        "phase1c nets 4,127 green tyres out of building demand. F5 seeds 4,252. The two phases read the "
        "SAME WIP file with DIFFERENT rules (phase1c: no age check; F5: age check + BOM join). 125 tyres "
        "are counted twice -- phantom kit, in the direction that flatters the schedule.",
        "Make ONE phase own the opening WIP."],
       ["B3", "config ships building_month_cap_h: 480",
        "The CODE default is 669.6 (= v6) as promised. But the SHIPPED PIPELINE is not v6. 480 is a value "
        "nothing measured or documented. Same for green_tyre_max_age_h: 24.",
        "Both are properly flagged -- just do not call the shipped run \"v6 default\"."]],
      [0.35, 2.0, 3.4, 1.6])

doc.add_paragraph()

# ══════════════════════════════════════════ ERRORS
H("ERRORS FOUND IN v2", 1, RED)
TABLE(["#", "Severity", "The defect", "File:line", "Impact"],
      [["E1", "BLOCKER", "MATERIAL STARVATION = 0 is a tautology (pooled-MHE model; ZERO MHE sub-lots exist)",
        "phase5:1113-1145", "44 lots start with incomplete material; worst has 33.3%"],
       ["E2", "HIGH", "The 46%-expired and the 0-starvation metrics use CONTRADICTORY models -- 30 lines "
                      "apart in the same function. The pooled logic that makes 52 negative-gap edges "
                      "\"artefacts\" also makes 1,960 of the 10,122 expired edges artefacts.",
        "phase5:2227-2285", "you cannot have it both ways"],
       ["E3", "HIGH", "F4 measures the WRONG TYRE. KitPool.take() returns the finish of the LAST lot "
                      "consumed; FIFO consumes OLDEST first, so that is the NEWEST tyre. Shelf life is "
                      "decided by the OLDEST.",
        "phase6:849", "**reported 39.3% over-age; ACTUAL 42.7%. And F5's seeded WIP is always invisible to it."],
       ["E4", "MEDIUM", "\"ALL INVARIANTS HOLD\" cannot fail (see page 2)", "phase6:1046-1105", "false assurance"],
       ["E5", "MEDIUM", "run_pipeline.py --only is SINGLE-VALUED. `--only phase5 --only phase6` silently "
                        "runs phase6 ALONE. No warning. No staleness check between phases.",
        "run_pipeline.py:102", "**a stale outputs2/ was observed disagreeing by 3.9 DAYS of makespan"],
       ["E6", "MEDIUM", "phase3 IS NON-DETERMINISTIC. `parents` is a SET OF STRINGS iterated in hash order; "
                        "the first P wins the edge attribution. 4 runs -> 4 different md5s; 413 pairs get a "
                        "different via_sku every run.",
        "phase3:382-386, 426", "the PAIR SET is stable (21,831) and the schedule is unaffected -- but this is "
                               "EXACTLY the bug CTP #17 declared fixed, still live one phase upstream"],
       ["E7", "LOW", "phase5 defaults green_tyre_max_age_h to 72.0; phase6 defaults the SAME key to 24. "
                     "Remove the key from config and the two phases silently disagree.",
        "phase5:943 / phase6:560", "a 3x disagreement waiting to happen"],
       ["E8", "LOW", "The 627 green tyres already EXPIRED at t=0 are print()ed to stdout only -- never "
                     "written to any CSV. A planner will never see them.",
        "phase6", "real scrap exposure, invisible"],
       ["E9", "LOW", "Dead code confirmed, never read: BUILDING_SKU_MACHINE_MAX (:751), _pcap / "
                     "BUILDING_PORTFOLIO_MAX (:1771), machine_skus, sku_machines_used, and LOAD_CAP (:1770) "
                     "-- whose comment describes a fair-share spreader THAT DOES NOT EXIST in the executed rule.",
        "phase5", "the comments lie about what runs"]],
      [0.3, 0.7, 3.3, 1.1, 2.0])

doc.add_page_break()

# ══════════════════════════════════════════ LOAD BALANCING
H("YOUR QUESTION: WHY IS ONE MACHINE AT 94% AND OTHERS IDLE?", 1, GREEN)
P("You were RIGHT, and it is now FIXED (behind a flag).", bold=True, size=11, color=GREEN)

P("BUILDING is the ONLY unbalanced department. Every other one is fine:", bold=True)
CODE('  BUILDING     11 machines   peak 88.5%   min 39.4%   SPREAD 49 POINTS\n'
     '  CALENDERING   2 machines                            spread 22\n'
     '  EXTRUDER      2 machines                            spread 13\n'
     '  BEAD APEXING  2 machines                            spread  3\n'
     '  ...everything else <= 22 points')

P("WHY 3409 SAT AT 39%: nothing blocked it. It is legally eligible for 1,419.5 h of work and was "
  "given 283.4 h. The mechanism is v6's packing rule, traced:", bold=True)
BULLET("v6's rule is CAP-AND-SPILL -- first-fit-decreasing PACKING. FFD packs; it does not balance.")
BULLET("A group's machine is chosen ONCE PER SPILL, not per lot. After a SKU opens a machine, every "
       "remaining lot goes there until the cap. `min(avail, key=load)` is effectively DEAD CODE -- "
       "`avail` almost always has ONE element.")
BULLET("Groups are packed LARGEST-FIRST. GT 2476 SUP MM (587.6 h) fills 3408 and SKIPS 3409. Then "
       "GT 1765 ROYL (318.7 h) arrives -- eligible on {3403, 3408} AND NOTHING ELSE. Both are at the "
       "cap. All 318.7 h go through the over-cap fallback, pushing both to 637 h. That is the peak, "
       "and it is 100% avoidable.")

P()
P("THE FIX -- `balance_building_load: true` (default FALSE = v6). Three changes INSIDE the existing "
  "loop:", bold=True, color=GREEN)
BULLET("group order becomes ASCENDING-ELIGIBILITY (fewest machines first). This is the one that does "
       "the work. (v6's own comment at :1950 explicitly rejected this ordering. On CTP data that note "
       "is WRONG.)", "phase5:1985-1990 -- ")
BULLET("the cap becomes the FAIR SHARE (LOAD_CAP x slack), not the month cap.", "phase5:1986 -- ")
BULLET("spill ranks by LOAD first; inch demoted to tie-break.", "phase5:2052-2057 -- ")

TABLE(["", "v6 (OFF)", "balanced (slack 1.06)"],
      [["Building peak", "637.2 h (88.5%)", "**543.3 h (75.5%)"],
       ["Spread", "49.1 points", "**13.9 points"],
       ["Machine 3409", "39.4%", "**67.4%"],
       ["**Changeovers", "**530  (447.1 h)", "**470  (412.5 h)  -- FEWER, not more"],
       ["Makespan", "36.21 d", "**35.45 d"],
       ["Cured in 35 days", "99.64%", "**99.91%   (100% at day 36.0)"],
       ["Press starvation over budget", "198.2 h / 9 presses", "**46.5 h / 5 presses"],
       ["**Green-tyre expiry", "**28.9%", "**31.1%   -- WORSE. This is the real cost."]],
      [2.6, 2.0, 2.4])
P("LP LOWER BOUND on the peak, respecting every lot's real routing eligibility (max-flow binary "
  "search): 506.7 h. Balanced mode lands 1.8% above the fractional optimum. Pure per-lot LPT -- the "
  "obvious approach -- is WORSE (533.2 h) and costs 782 changeovers.", size=9, color=GREY)

P()
P("HONEST WARNING: the BALANCE is causal and reproducible. The MAKESPAN gain is NOT -- the response "
  "is non-monotone in the slack knob (slack 1.00 gives the BEST balance and the WORST makespan, "
  "36.54 d, worse than v6). Only the 1.04-1.08 plateau lands at ~35.4 d. Re-measure after any data "
  "change. Do not let anyone sell you the makespan as a consequence of the balance.",
  bold=True, color=AMBER)

doc.add_page_break()

# ══════════════════════════════════════════ 35 DAYS
H("CAN WE GET 100% INSIDE 35 DAYS?", 1)
P("NO. Not by any scheduler change available inside your constraint. The best measured is 99.91%.",
  bold=True, size=11, color=RED)

P("THE FLOOR, computed:", bold=True)
CODE('  max press WORK                                  719.8 h  ->  day 29.99  (press 4604)\n'
     '  FLOOR if kit were always ready                             ->  day 30.0\n'
     '  + real cold-start head delays                  757.4 h  ->  day 31.56\n'
     '  v2 ACTUAL                                      851.0 h  ->  day 35.45\n'
     '  => MID-MONTH STARVATION COSTS                             ~3.9 days')

P("The presses are the drum and they have NO SLACK. 82 of 86 are at 100% in the plan as written. "
  "A press that starves mid-month can never catch up -- there is nowhere to catch up INTO.")

P()
P("THE CHEAPEST ROUTE TO 35 DAYS IS NOT A SCHEDULER CHANGE -- IT IS A DATA CHANGE:",
  bold=True, size=11, color=GREEN)
CODE('  GT 1543 XPC1     is eligible on machine 3410 ONLY.\n'
     '  GT 1402 XPC TATA is eligible on machine 3404 ONLY.\n\n'
     '  Give either of them a SECOND eligible building machine in routing.csv and the tail collapses.')
P("A sole-eligible green tyre CANNOT be balanced, CANNOT be spilled, and CANNOT be recovered if its "
  "one machine is busy. It is a single point of failure written into the routing master.",
  bold=True)

P()
P("Things that DO NOT help (all measured, not guessed):", bold=True)
TABLE(["Lever", "Result"],
      [["`building_level: true` (v6's takt mode)", "**CATASTROPHIC: 36.2 -> 64.6 days. v6's own note "
        "(\"naive takt-cap hurt throughput\") was RIGHT."],
       ["`enable_short_life_resync: false`", "ZERO effect. 36.21 d either way. Leave it ON."],
       ["`green_tyre_max_age_h` 24 -> 48 -> 72", "ZERO makespan effect. GT aging is NOT binding. "
        "Do not relax it."],
       ["`seed_kitpool_from_inventory: false`", "WORSE: 37.11 d. Seeding buys 0.9 days -- but see B1."],
       ["More capacity / more WIP / a pre-build week", "No station is over 100%. Cold-start fill is "
        "8-17 HOURS. A 24 h shelf life makes green-tyre stockpiling PHYSICALLY IMPOSSIBLE."]],
      [2.6, 4.4])

doc.add_paragraph()

# ══════════════════════════════════════════ CORRECT
H("WHAT IS VERIFIED CORRECT -- DO NOT RE-INVESTIGATE", 1, GREEN)
TABLE(["Check", "Result"],
      [["**DAG precedence -- is the SEQUENCE followed?", "**21,831 edges. 52 negative-gap, ALL with an "
        "earlier same-item sibling. BUT see E1 -- the model that clears them cannot fail. "
        "An honest re-check finds 44 lots starting with incomplete material."],
       ["Routing operation sequence", "N/A BY CONSTRUCTION -- every item has exactly ONE operation "
        "(1,507 routed_products, all nunique(operation_seq)==1). The process chain lives in the BOM, "
        "and the DAG enforces it."],
       ["**!! operation_seq is NOT a valid precedence source", "**1,226 DAG edges run BACKWARDS in "
        "operation_seq. EDGE GUM (seq 130) -> BELT CUTTER (seq 100), 1,044 edges. The routing "
        "CONTRADICTS ITSELF -- its own input_components_from_bom column confirms the BOM is right. "
        "DO NOT \"fix\" the DAG to follow operation_seq."],
       ["Machine non-overlap", "0 violations, all 28 machines, independently re-walked."],
       ["Press block sequence", "0 of 6,975 out of order. qty and SKU preserved."],
       ["Mould campaign", "56 -> 56 SKU transitions. The plant's own campaign is intact."],
       ["Determinism (phase5)", "FIXED. `elig` was a SET OF STRINGS iterated in hash order -- the "
        "building line was laid out BY A COIN TOSS (two runs: 47.9% vs 51.3% expired). Now sorted. "
        "Three full runs bit-identical."],
       ["F6 idempotency", "Floor schedule stable at 15,265 rows across 3 re-runs."],
       ["F5 join", "EXACT MATCH after whitespace collapse. NO FUZZY. The 1,260 unmatched rows are "
        "TBR sizes (11R22.5, 295/80R22.5...) in a shared inventory file -- correctly excluded from a "
        "PCR plan. NOT a data hole."],
       ["The demand regression gate", "REWRITTEN and now real. Fails all three attacks that used to "
        "pass (halved demand; a broken SKU; a blank child_quantity that silently zeroed 86% of metre "
        "demand)."]],
      [2.2, 4.8])

doc.add_page_break()

# ══════════════════════════════════════════ SUGGESTIONS
H("SUGGESTIONS -- WHAT TO DO, IN ORDER", 1, GREEN)
TABLE(["#", "Action", "Class", "Why"],
      [["**S1", "**Replace the pooled-MHE predecessor model with a QUANTITY-SUMMING one. There are ZERO "
                "MHE sub-lots on CTP -- the model's only justification does not exist here.",
        "(A) DEFECT", "**It is the difference between a safety check and a decoration."],
       ["S2", "Rewrite the phase6 invariant check to test the OUTPUT, not restate the loop.",
        "(A) DEFECT", "A gate that cannot fail costs you vigilance."],
       ["S3", "Fix F4 to age the OLDEST tyre in the kit, not the newest.",
        "(A) DEFECT", "The real over-age is 42.7%, not the 39.3% reported."],
       ["S4", "Report BOTH aging numbers separately: \"% of EDGES expired\" (fan-out-inflated) AND "
              "\"% of LOTS dead before their first consumer\" (physical).",
        "(A) DEFECT", "They are being quoted interchangeably. Only the second is real."],
       ["S5", "Put the kit_status SHORT/UNKNOWN tyre count ON THE FACE of every report.",
        "(A) DEFECT", "34,303 tyres (9.3%) are currently counted as cured with no green tyre."],
       ["S6", "Set seed_kitpool_from_inventory default to FALSE (= v6), then turn it on deliberately. "
              "And make ONE phase own the opening WIP (125 tyres are double-counted today).",
        "PROMISE", "An admitted (B) must default to v6."],
       ["S7", "Fix phase3's non-determinism (`parents` is a set of strings).",
        "(A) DEFECT", "Same bug class as CTP #17. Schedule unaffected TODAY -- but do not leave it."],
       ["S8", "Make run_pipeline.py --only accept a LIST, and add a staleness check between phases.",
        "(A) DEFECT", "A stale outputs2/ was observed disagreeing by 3.9 days of makespan."],
       ["S9", "Write the 627 already-expired opening green tyres to a CSV.",
        "(A) DEFECT", "Real scrap exposure, currently invisible."],
       ["**S10", "**Turn ON balance_building_load (slack 1.06) -- AFTER you have decided whether the "
                 "+2.2 points of green-tyre expiry is acceptable.",
        "(B) POLICY", "**peak 637 -> 543 h; 3409 39% -> 67%; FEWER changeovers; starvation 198 h -> 46 h"],
       ["**S11", "**PLANT: proc_time for GT 2568 HT2 (machine 3409 already there -- ONE number; peers "
                 "39.5-82 SEC) and GT 1482 UHL.",
        "DATA", "**34,303 real tyres"],
       ["**S12", "**PLANT: give GT 1543 XPC1 and GT 1402 XPC TATA a SECOND eligible building machine.",
        "DATA", "**a sole-eligible green tyre is a single point of failure. This is the cheapest route "
                "to 35 days."],
       ["S13", "PLANT: Bead Bundle shelf life (26 BW##### items, NO aging row -> phase2 gives 72 h, "
               "phase5 gives 8,760 h; the two disagree 121x TODAY).",
        "DATA", "DO NOT INVENT IT."],
       ["S14", "PLANT: why are presses 4812/4813/4816/4837/4838/5206 in routing but not in the plan?",
        "DATA", "25-29k tyres/month -- and it is what makes the plan feasible at a realistic OEE."]],
      [0.4, 3.3, 0.9, 2.4])

doc.add_paragraph()
P("CLOSED THIS SESSION: mixer changeover = 2 minutes, ANY mixer, ANY compound pair, including "
  "halobutyl. PLANT-CONFIRMED 2026-07-14. This is ALREADY what v6 does (the matrix has no mixer line, "
  "so the dept-MIXING branch fires). No code change, no matrix rows, no invented clean-out. "
  "The halobutyl cure-poison question is ANSWERED -- do not re-raise it.",
  bold=True, color=GREEN)

doc.add_paragraph()
P("Every number in this document was computed from ctp_v6_v2/ and can be reproduced. Both modes are "
  "deterministic across repeated runs. Contributors: a hostile code auditor; Arvind Rao (bottleneck "
  "architect, two investigations); direct measurement.",
  size=8, italic=True, color=GREY)

doc.save(OUT)
print(f"WRITTEN: {OUT}")
