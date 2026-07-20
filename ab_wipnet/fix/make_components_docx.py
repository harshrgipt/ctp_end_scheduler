"""
CTP_COMPONENTS_REPORT.docx

Every component: how much machine-time it takes, which proc_time / aging values are WRONG,
how long the whole component set takes, and how much the curing revision adds on top.

Sources: Vikram Iyer (CTP plant), an independent routing/aging data auditor, Arvind Rao
(bottleneck architect), plus direct measurement. Every number computed from ctp_v6_v2/.

NOTHING HERE IS INVENTED. Where the plant has not supplied a value, it says ASK THE PLANT.

Run:  python make_components_docx.py
"""
import os
from docx import Document
from docx.shared import Pt, RGBColor, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "CTP_COMPONENTS_REPORT.docx")

RED = RGBColor(0xC0, 0x00, 0x00)
AMBER = RGBColor(0xB4, 0x6A, 0x00)
GREEN = RGBColor(0x1E, 0x7A, 0x3C)
GREY = RGBColor(0x59, 0x59, 0x59)
BLUE = RGBColor(0x1F, 0x3F, 0x77)

doc = Document()
for s in doc.sections:
    s.left_margin = s.right_margin = Inches(0.5)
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
    p.paragraph_format.left_indent = Inches(0.18)
    p.paragraph_format.space_after = Pt(6)
    r = p.add_run(t)
    r.font.name = "Consolas"
    r.font.size = Pt(7.6)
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
            if txt.startswith("WRONG") or txt.startswith("MISSING") or txt.startswith("ASK"):
                r.font.color.rgb = RED
                r.bold = True
            elif txt.startswith("CORRECT") or txt.startswith("OK"):
                r.font.color.rgb = GREEN
                r.bold = True
            elif txt.startswith("SUSPECT") or txt.startswith("CANNOT"):
                r.font.color.rgb = AMBER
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
r = tp.add_run("CTP COMPONENTS -- TIME, RATES, AGING")
r.bold = True
r.font.size = Pt(21)
r.font.color.rgb = BLUE
sp = doc.add_paragraph()
sp.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = sp.add_run("Which components take the time. Which proc_time / aging values are WRONG.\n"
               "How long the whole component set takes, and what the curing revision adds.\n"
               "366,902 tyres  |  June 2026  |  2026-07-14")
r.font.size = Pt(9)
r.font.color.rgb = GREY
doc.add_paragraph()

# ══════════════════════════════════════════ HEADLINE
H("THE THREE THINGS THAT MATTER", 1, RED)
P("1. GREEN TYRE BUILDING is 51% of ALL component machine-time -- and it is the ONLY component that "
  "is LATE. Everything else is built HOURS EARLY and rots waiting for it.", bold=True, size=11)
P("2. 92% of the rotting is a SCHEDULER DISPATCH BUG, not a plant capacity limit. The machine was "
  "FREE in the correct window and the scheduler built early anyway.", bold=True, size=11, color=RED)
P("3. The CAP PLY SLITTER story is NOT over. The BOM says the mother roll expands 154.44x. Our "
  "override says 12 bobbins. 154.44 / 12 = 12.87 -- and the plant's machine list shows a WHOLE "
  "OPERATION (601, seq 120) that the routing does not have.", bold=True, size=11, color=RED)

doc.add_paragraph()

# ══════════════════════════════════════════ 1. TIME
H("1. WHERE THE COMPONENT TIME GOES", 1)
P("Total: 10,928 machine-hours across 28 machines. Components finish on DAY 33.9 (2026-07-05) "
  "against a 30-day plan.", bold=True)
TABLE(["Component", "machine-h", "% of all", "per tyre", "uom", "achieved rate", "shelf life", "machines"],
      [["**Green Tyres", "**5,573", "**51.0%", "0.897", "NOS", "1.0/min", "24 h", "3401-3411 (11 TBM)"],
       ["Cap Strip", "851", "7.8%", "**42.97", "M", "308.9 M/min", "24 h", "701, 702"],
       ["Bead Apex", "819", "7.5%", "1.985", "NOS", "14.8/min", "72 h", "201, 202"],
       ["Ply", "721", "6.6%", "1.698", "NOS", "14.4/min", "24 h", "1103, 1104"],
       ["Tread", "456", "4.2%", "1.819", "M", "24.4 M/min", "72 h", "1002 Quintoplex"],
       ["FINAL COMPOUND", "441", "4.0%", "7.105", "KG", "98.5 kg/min", "120 h", "310, F270"],
       ["Steel Belt", "414", "3.8%", "1.948", "NOS", "28.8/min", "24 h", "**801 (ONE cutter, 81%)"],
       ["Inner Liner", "395", "3.6%", "1.114", "M", "17.3 M/min", "72 h", "1101 (ONE, RHC)"],
       ["Bead Bundle", "370", "3.4%", "1.910", "NOS", "31.5/min", "**NO ROW", "1201 (ONE winder)"],
       ["SideWall", "359", "3.3%", "1.293", "M", "22.0 M/min", "72 h", "1001 Triplex"],
       ["CALANDARED ROLL", "205", "1.9%", "1.286", "M", "38.3 M/min", "72 h", "901 4-roll calender"],
       ["Steel Belt Edge Strip", "135", "1.2%", "0.638", "M", "28.8 M/min", "24 h", "601"],
       ["SLITTED MATERIAL", "116", "1.1%", "0.399", "M", "21.1 M/min", "24 h", "2401, 2402"],
       ["Capstrip Mother Roll", "57", "0.5%", "0.278", "M", "29.8 M/min", "24 h", "901"],
       ["PRE CUT ROLL MATERIAL", "16", "0.2%", "0.057", "M", "21.1 M/min", "24 h", "2401, 2402"],
       ["**TOTAL", "**10,928", "**100%", "", "", "", "", "**28 machines"]],
      [1.3, 0.7, 0.6, 0.6, 0.4, 0.9, 0.6, 1.6])

P("BUT 10,928 h IS UNDERSTATED BY AT LEAST 15%. These are missing entirely:", bold=True, color=RED)
CODE('  modelled today                          10,928 h   (28 machines)\n'
     '  + MASTER MIXING (4 Banburys)             1,030 h   policy OFF (declared)\n'
     '  + missing GT BUILDING (2 SKUs)             571 h   ROUTING HOLE\n'
     '  + 601 seq-120 CAP PLY CUTTING            UNKNOWN   NOT IN ROUTING\n'
     '  + 2001 BIAS CUTTER (chafer)              UNKNOWN   NOT IN ROUTING\n'
     '  + 2501/2502 CHAFER DOUBLING              UNKNOWN   NOT IN ROUTING\n'
     '  + 1102 EDGE GUM CALENDER                 UNKNOWN   NOT IN ROUTING\n'
     '  ---------------------------------------------------------------\n'
     '  KNOWN SUBTOTAL                          12,529 h')

doc.add_page_break()

# ══════════════════════════════════════════ 2. THE ROT
H("2. ONLY GREEN TYRES ARE LATE. EVERYTHING ELSE IS BUILT EARLY AND ROTS.", 1, RED)
TABLE(["Component", "% of lots LATE", "median finish vs need", "shelf life", "=> what happens"],
      [["**Green Tyres", "**57%", "**+7 h LATE", "24 h", "**THE CONSTRAINT (51% of all machine-time)"],
       ["Steel Belt", "5%", "-30 h EARLY", "24 h", "**EXPIRES"],
       ["Tread", "2%", "-74 h EARLY", "72 h", "**EXPIRES"],
       ["Bead Apex", "1%", "-66 h EARLY", "72 h", "borderline"],
       ["Ply", "1%", "-29 h EARLY", "24 h", "**EXPIRES"],
       ["SideWall", "0%", "-78 h EARLY", "72 h", "**EXPIRES"],
       ["Inner Liner", "0%", "-76 h EARLY", "72 h", "**EXPIRES"],
       ["CALANDARED ROLL", "0%", "**-131 h EARLY", "72 h", "**EXPIRES"],
       ["FINAL COMPOUND", "0%", "**-190 h EARLY", "120 h", "**EXPIRES"],
       ["Cap Strip", "0%", "-33 h EARLY", "24 h", "only 1.5% of LOTS die (28x fan-out)"]],
      [1.4, 1.0, 1.4, 0.8, 2.7])

P("The mechanism: every upstream machine is 32-81% loaded and therefore FREE. The scheduler builds "
  "on it as soon as it can. The material then sits waiting for the ONE constrained station -- green "
  "tyre building -- and dies on the rack.", bold=True)

P()
P("AND HERE IS THE PART THAT MAKES IT A BUG, NOT A FACT OF LIFE:", bold=True, size=11, color=RED)
CODE('  LOTS that die before their FIRST consumer : 1,543\n\n'
     '  Was the machine FREE in the correct window\n'
     '  ( [first_consumer - shelf_life, first_consumer] ) ?\n\n'
     '     DISPATCH BUG   (machine WAS free)  : 1,420   (92%)\n'
     '     CAPACITY LIMIT (machine was full)  :   123   ( 8%)')
TABLE(["Component", "lots that die", "AVOIDABLE (machine was free)", "FORCED (machine full)"],
      [["**Steel Belt", "870", "**763  (88%)", "107"],
       ["**Ply", "506", "**499  (99%)", "7"],
       ["SLITTED MATERIAL", "41", "**41  (100%)", "0"],
       ["**FINAL COMPOUND", "26", "**26  (100%)", "0"],
       ["SideWall", "23", "**23  (100%)", "0"],
       ["Bead Apex", "19", "**19  (100%)", "0"],
       ["Inner Liner", "22", "20  (91%)", "2"],
       ["Tread", "25", "21  (84%)", "4"],
       ["Cap Strip", "3", "0  (0%)", "3"]],
      [1.5, 1.2, 2.0, 1.6])
P("Even the BELT CUTTER -- one machine at 81% -- had a free slot for 88% of its dying lots. "
  "FINAL COMPOUND is built 126 h early against a 120 h shelf life on mixers that are only 32% loaded. "
  "100% avoidable.", bold=True, color=RED)
P("Earlier in this project I told the user that Steel Belt's expiry was 'a plant capacity truth, not "
  "a scheduler bug'. THAT WAS WRONG. It is 88% a scheduler bug.", italic=True, color=RED)

doc.add_page_break()

# ══════════════════════════════════════════ 3. THE SLITTER
H("3. THE CAP PLY SLITTER -- THE STORY IS NOT OVER", 1, RED)
P("We already fixed this once: the routing said 60 M/MIN, but 60 was the WEB speed, not the strip "
  "output. We overrode it to 396 M/MIN (33 MPM x 12 bobbins). THAT OVERRIDE IS STILL RIGHT -- but it "
  "revealed something bigger.", bold=True)

P()
P("THE BOM's OWN NUMBER (median over 45,513 rows, sigma = 0.017 across all 224 SKUs):", bold=True)
CODE('     1 m of MOTHER ROLL  -->  154.441 m of CAP STRIP')
P("An independent MASS check closes it exactly:", bold=True)
CODE('  mother roll = 1.383 kg/m (B616M compound + nylon)\n'
     '  at 0.78 mm gauge, rho 1150   ->  web width   = 1,542 mm\n'
     '  1,542 mm / 154.44            ->  strip width =    10.0 mm   <- textbook JLB cap strip\n'
     '  nylon fraction = 0.0371 / 0.2307 = 16%                      <- textbook cap ply')

P()
P("BUT OUR OVERRIDE SAYS 12 BOBBINS. AND 154.44 / 12 = 12.87.", bold=True, size=11, color=RED)

P()
P("TWO EXPERTS FOUND THE SAME THING FROM OPPOSITE DIRECTIONS -- AND IT RESOLVES:", bold=True, color=GREEN)
TABLE(["", "The plant's OWN machine list says", "The routing says"],
      [["**Machine 601", "**Cap Ply Cutter. SEQUENCE 120. Calender roll -> CAP PLY.", "**NOT PRESENT. Seq 120 does not exist."],
       ["**Machine 701/702", "Cap Strip Slitter. Seq 140, SUB-SEQUENCE 120. CAP PLY -> Capstrip.",
        "Seq 140. Its input is given as seq 30 (the calender)."]],
      [1.3, 3.2, 2.2])
P("The slitter's DECLARED PREDECESSOR is operation 120. The routing gives it operation 30. "
  "A WHOLE STAGE IS MISSING -- on the plant's #1-volume item (15.9 MILLION metres of cap strip, "
  "43.4 m/tyre).", bold=True, color=RED)

P()
P("AND THE ARITHMETIC CLOSES:", bold=True, size=11, color=GREEN)
CODE('  601     (seq 120) : calender roll  ->  CAP PLY sub-rolls     ~12.87 x\n'
     '  701/702 (seq 140) : cap ply        ->  CAP STRIP (12 bobbins)   12 x\n'
     '                                                              ------------\n'
     '                                        12.87  x  12  =  154.44      = the BOM')

P()
P("WHAT THIS MEANS -- and I am NOT deciding it myself:", bold=True, size=11)
BULLET("Our 396 M/MIN override for 701/702 is CORRECT under this reading. Do not touch it.")
BULLET("What is MISSING is machine 601's seq-120 operation. Its hours are ABSENT from the plan "
       "entirely. 601 today carries only 3 edge-gum items at 24.5% utilisation.")
BULLET("IF the plant instead says the slitter cuts ~154 strips in one pass, then 33 x 154.44 = "
       "5,095 M/MIN, and Cap Strip collapses from 851 h to 66 h -- 785 PHANTOM MACHINE-HOURS, "
       "7.2% of the whole plant's load.")
P("ASK THE PLANT: how many knives/bobbins on 701/702 per pass -- and DOES 601 pre-slit the cap ply "
  "into sub-rolls? This one question decides whether Cap Strip is the plant's #2 component or its "
  "#12.", bold=True, size=11, color=RED)

doc.add_page_break()

# ══════════════════════════════════════════ 4. RATES
H("4. EVERY RATE, JUDGED", 1)
P("What I suspected vs what the data says. FOUR OF MY SIX SUSPICIONS WERE WRONG.", italic=True)

TABLE(["Component", "Routing says", "Verdict", "Why"],
      [["**Bead Bundle", "**8-63 NOS/MIN (a 7.9x spread!)",
        "**CORRECT -- DO NOT TOUCH",
        "**The item code carries the RIM DIAMETER (BW12001, BW13001...). rate x pi x D = a CONSTANT "
        "60.3 m/min wire speed. And proc_time x bead MASS is constant: 4.68-7.29 kg/min, CV 0.089, "
        "corr(log mass, log rate) = -0.993. The winder is WIRE-FEED-LIMITED. A 19-inch bead has 5x "
        "the wire of a 12-inch bead, so it takes 5x longer. This is what CORRECT data looks like."],
       ["Bead Apex", "14.75-16.07 NOS/MIN", "CORRECT",
        "Rate CV 0.023 -- essentially flat. PIECE-limited, not mass-limited. The opposite law from the "
        "bead winder, and equally coherent."],
       ["Steel Belt Edge Strip", "30 M/MIN on machine 601", "CORRECT",
        "The plant's OWN machine list, row 601: 'Cap Ply Cutter -- output: Cap ply, EDGE GUM -- "
        "Sequence 120, 130'. The routing runs EDGE GUM at seq 130 on 601. Verbatim match. 601 is NOT "
        "double-booked."],
       ["SideWall", "1.293 m/tyre (but a tyre has TWO sidewalls)", "CORRECT",
        "It is a TWIN PROFILE -- the Triplex extrudes both sidewalls in one strip and splits at the "
        "applicator. Mass check: 1.680 kg/m x 1.38 m = 2.32 kg/tyre = 1.16 kg per sidewall. Correct. "
        "(A single sidewall at 2.32 kg would be 63% of the tread mass -- impossible.)"],
       ["Capstrip Mother Roll", "31 M/MIN on 901 (the 4-roll calender)", "CORRECT",
        "The BOM's children are B616M (compound) + nylon fabric. Calendered nylon on the 4-roll "
        "calender. Right machine. What is missing is the NEXT step (601)."],
       ["Green Tyres", "0.897 NOS/tyre (should it not be 1.0?)", "CORRECT -- it is a SYMPTOM",
        "1 - 0.0919 = 0.9081. 33,706 of 366,902 tyres (9.19%) belong to the 2 SKUs with no GT "
        "BUILDING routing row. It is arithmetically exact, not a rate error."],
       ["Belt Cutter (pieces_per_cut = 2)", "15 CUTS/MIN", "**CORRECT -- and LOAD-BEARING",
        "**PROVEN BY CAPACITY ARITHMETIC, not by anyone's memory: 733,804 belts / 15 / 0.96 = 849 h "
        "on ONE 720-h machine = 118% -- IMPOSSIBLE. The plant IS making this plan on one cutter. "
        "Therefore 1 cut != 1 ply. WITHOUT this override, 801 goes to 161% and becomes THE bottleneck "
        "instead of GT building."],
       ["Extrusion 1001/1002, RHC 1101", "2.6x / 2.4x / 1.9x rate spreads", "**CANNOT TELL",
        "Unlike the bead winder, these do NOT reduce to a constant mass throughput (kg/min CV "
        "0.33-0.43; corr(mass, rate) only -0.26 to -0.39). They obey no single physical law we can "
        "point at. THAT IS NOT PROOF OF AN ERROR -- extruder line speed legitimately depends on "
        "profile geometry, not just mass. WHAT WOULD SETTLE IT: the plant's own kg/h rating for the "
        "Triplex and Quintoplex."]],
      [1.3, 1.5, 1.2, 3.7])

doc.add_page_break()

# ══════════════════════════════════════════ 5. AGING
H("5. AGING -- THE MASTER IS RIGHT. THE HOLES ARE REAL.", 1)
P("The aging master MATCHES the plant's own table image on EVERY item type. Including Bead Apex "
  "0/72 h, which I doubted -- it is the plant's own number.", bold=True, color=GREEN)
CODE('  Green Tyre  0.25 / 24  OK    Tread        2 / 72  OK    SideWall   2 / 72  OK\n'
     '  Belt        0   / 24  OK    Ply          0 / 24  OK    Inner Liner 6 / 72  OK\n'
     '  Bead Apex   0   / 72  OK    Capstrip     0 / 24  OK    Chaffer     0 / 24  OK')

P()
H("HOLE 1 -- BEAD BUNDLE. The plant's own file has the rows, and they are BLANK.", 2, RED)
P("This is the PRESENT-BUT-BLANK trap -- in the PLANT'S OWN MASTER.", bold=True)
CODE('  ctp_inputfiles/jkt_aging_master_pcr.csv : 53 BW##### rows EXIST -- MinAging and MaxAging BLANK\n'
     '  inputs/aging_master.csv                :  0 BW rows  (adapt_inputs correctly refuses to invent)\n'
     '  config aging_fallback_by_itemtype      :  NO "Bead Bundle" key\n'
     '  the plant aging-table image            :  NO bead / bead-bundle row (only BEAD_APEX = 3 days)\n\n'
     '  => phase2 gives them  72 h   (v6 default)\n'
     '     phase5 gives them 8,760 h (DEFAULT_MAX_AGE_H = 365*24)     <-- 121.7x DISAGREEMENT, TODAY')
P("MEASURED on the placed schedule, bead-bundle median producer->consumer gap is 10.5 h:", bold=True)
TABLE(["If the real shelf life is...", "% of bead edges already EXPIRED"],
      [["72 h (what phase2 assumes today)", "0.8%"],
       ["48 h", "10.1%"],
       ["24 h", "26.5%"],
       ["12 h", "39.9%"],
       ["**8 h", "**100%"]],
      [2.6, 2.6])
P("A LATENT LANDMINE, NOT A LIVE FIRE. If the real shelf life is >= 24 h, today's schedule barely "
  "moves. If it is 8-12 h (bare bead-wire tack / brass oxidation is a genuine concern), 40-100% of "
  "bead lots are ALREADY DEAD. ASK THE PLANT. DO NOT GUESS.", bold=True, color=RED)

P()
H("HOLE 2 -- SILICA TREAD. There is genuinely NO usable flag. And the absence is itself a contradiction.",
  2, RED)
BULLET("NO silica/carbon column in routing.csv, itemtype_master.csv, aging_master.csv or mpq.csv.")
BULLET("The BOM's 26 child_description values include 'Carbon black' and NEVER 'Silica' -- at a plant "
       "that demonstrably runs silica compounds.")
BULLET("changeover_matrix.csv names silica constantly (19,253 rows). BUT IT CANNOT BE INVERTED INTO AN "
       "ITEM FLAG: 224 of 265 treads are labelled BOTH carbon AND silica by different rows. It is a "
       "PAIR-level descriptor, not an item property.")
BULLET("buffer_master.csv HAS 'Master compound Silica' and 'Final Compound Silica' -- but "
       "itemtype_master has no such ItemType, so those rows are INERT and can never match an item. "
       "(And buffer_master.csv is dead code -- see below.)")
P("WHAT IT COSTS. Today ALL tread is held at 72 h and 42.8% of tread edges already expire. At the "
  "plant's own footnote value for silica (1 day):", bold=True)
TABLE(["Tread shelf life", "% of tread edges EXPIRED"],
      [["72 h (today, 'carbon')", "42.8%"],
       ["**24 h (silica)", "**86.2%  =  596,883 m of 667,253 m  =  89% of ALL June tread"]],
      [2.2, 4.4])
P("ASK THE PLANT: the silica/carbon list for the tread items. IT IS ONE COLUMN. It is the cheapest "
  "high-value data request in this document.", bold=True, size=11, color=RED)

doc.add_page_break()

# ══════════════════════════════════════════ 6. MISSING OPS
H("6. FOUR OPERATIONS ARE ABSENT FROM THE ROUTING. FOUR PLANT MACHINES CARRY ZERO LOAD.", 1, RED)
CODE('  Sequences PRESENT in routing.csv : 10, 20, 30, 40, 50, 70, 80, 90, 100, 130, 140, 150,\n'
     '                                     170, 180, 190, 200\n'
     '  MISSING                          : 60, 110, 120, 160')
TABLE(["seq", "machine", "operation (the plant's own words)", "status"],
      [["60", "**1102 Edge Gum Calender", "final batch compound -> edge gum", "**NEVER APPEARS in routing"],
       ["110", "**2001 Bias Cutter", "ply roll -> chafer", "**NEVER APPEARS"],
       ["**120", "**601 Cap Ply Cutter", "**calender roll -> CAP PLY", "**NEVER APPEARS  <- see section 3"],
       ["160", "**2501 / 2502 Chafer Doubling", "chafer -> double chafer", "**NEVER APPEARS"]],
      [0.4, 1.6, 2.6, 2.2])
P("AND: routing.csv says EDGE GUM's raw material is EG01/EG02/EG03. THOSE CODES DO NOT EXIST IN THE "
  "BOM -- not as a child, not as a parent, nowhere in 42,411 rows. So 150 lots / 172.7 h of edge gum "
  "are being made from a material that nothing produces and nothing mixes. FINAL MIXING is "
  "understated by the entire edge-gum compound demand -- UNQUANTIFIABLE, because the BOM row that "
  "would size it does not exist.", bold=True, color=RED)

doc.add_paragraph()

# ══════════════════════════════════════════ 7. WASTE
H("7. 543 MACHINE-HOURS (5.0% OF ALL WORK) BUILD PARTS FOR TYRES THAT ARE NEVER ASSEMBLED", 1, RED)
P("GT 2568 HT2 and GT 1482 UHL have no proc_time, so they are in excluded_items. But phase1 STILL "
  "RAISES FULL COMPONENT DEMAND for their SKUs. The plant makes every tread, belt, bead, ply, liner "
  "and cap strip -- and never assembles them.", bold=True)
TABLE(["Machine", "WASTED hours", "% of its load"],
      [["702 / 701 (cap slitter)", "56.5 / 56.0", "**13.2% each"],
       ["1002 (Quintoplex)", "44.9", "9.9%"],
       ["201 / 202 (bead apexing)", "41.3 / 34.4", "10.2% / 8.3%"],
       ["1101 (RHC)", "40.3", "10.2%"],
       ["**801 (belt cutter -- the 81% machine)", "**38.7", "**9.4%"],
       ["1001 (Triplex)", "38.4", "10.7%"],
       ["1201 (bead winder)", "31.0", "8.4%"],
       ["**TOTAL", "**543.4 h", "**5.0% of ALL scheduled work"]],
      [2.6, 1.6, 2.0])
P("AND at the same time, 571 machine-hours of GT BUILDING are MISSING from the plan. True TBM "
  "utilisation is 77.6%, not the 70.4% we report.", bold=True)
P("FIX: (DATA) one number -- GT 2568 HT2's proc_time; its machine 3409 is ALREADY in the file, and "
  "peer green tyres run 39.5-82 SEC. (CODE) a SKU whose green tyre cannot be built should not raise "
  "component demand.", bold=True, color=GREEN)

doc.add_paragraph()

# ══════════════════════════════════════════ 8. CURING
H("8. HOW MUCH DOES THE CURING REVISION ADD?", 1)
CODE('  Component build STARTS      2026-05-31 07:00     day  -1.0\n'
     '  Curing plan STARTS          2026-06-01 07:00     day   0.0\n'
     '  Curing plan SHOULD END      2026-07-01 07:00     day  30.0\n'
     '  LAST GREEN TYRE BUILT       2026-07-05 05:34     day  33.9\n'
     '  LAST TYRE CURED             2026-07-07 15:40     day  36.4\n'
     '                                                   ------------\n'
     '  THE CURING REVISION ADDS                          2.4 DAYS\n'
     '  (on top of components that are already 3.9 days late)')
TABLE(["Press behaviour", "Value"],
      [["Press delay vs plan", "median 1.9 d | p90 6.4 d | MAX 6.6 d"],
       ["**Presses that finish ON TIME", "**4 of 86"],
       ["**Press STARVATION (idle mid-month, waiting for kit)", "**median 31 h | MAX 152 h"]],
      [3.4, 3.0])
P("CURING IS NOT SLOW. The presses are STARVED. And the plan has ZERO SLACK -- 82 of 86 presses are "
  "100% booked -- so an hour lost mid-month is NEVER recovered.", bold=True, size=11, color=RED)

doc.add_page_break()

# ══════════════════════════════════════════ ASK THE PLANT
H("ASK THE PLANT -- IN VALUE ORDER. WE WILL NOT INVENT ANY OF THESE.", 1, RED)
TABLE(["#", "Question", "What it decides"],
      [["**1", "**CAP STRIP SLITTER: how many knives/bobbins on 701/702 per pass -- and does machine 601 "
               "PRE-SLIT the cap ply into sub-rolls (the plant's list says seq 120)?",
        "**Whether Cap Strip is the plant's #2 component (851 h) or its #12 (66 h). 785 machine-hours "
        "= 7.2% of the entire plant."],
       ["**2", "**SILICA vs CARBON: the flag for the tread items. ONE COLUMN.",
        "**Tread expiry: 42.8% (carbon) vs 86.2% (silica) = 596,883 m of tread."],
       ["**3", "**BEAD BUNDLE shelf life. Your own aging master HAS the 53 rows -- MinAging and MaxAging "
               "are BLANK.",
        "**phase2 says 72 h, phase5 says 8,760 h. At 8 h, 100% of bead lots are already dead."],
       ["**4", "**proc_time for GT 2568 HT2 and GT 1482 UHL. Machine 3409 is already in the file. "
               "Peer green tyres run 39.5-82 SEC.",
        "**33,706 real tyres (9.2% of the plan) + 543 wasted machine-hours."],
       ["5", "The FOUR missing operations: seq 60 (1102 edge gum calender), 110 (2001 bias cutter), "
             "120 (601 cap ply cutter), 160 (2501/2502 chafer doubling). Rates and machines.",
        "The plan is missing an unknown number of machine-hours. Four of your machines carry ZERO load."],
       ["6", "EDGE GUM's raw material EG01/EG02/EG03 does not exist in the BOM. What compound is it?",
        "FINAL MIXING is understated by the entire edge-gum demand."],
       ["7", "BEAD APEXING: your machine list says PCR = 3 machines. The routing has 2 (201, 202). "
             "Is there an 0203?",
        "Would take 201/202 from ~60% to ~40%."],
       ["8", "GT BUILDING eligibility: 4 green tyres are eligible on exactly ONE machine "
             "(GT 1402 XPC TATA and GT 1412 XPC MM both on 3404 = 406.7 h that CANNOT be moved).",
        "3404 must absorb 406.7 h of un-spillable work. This is why the building hall cannot be fully "
        "balanced."],
       ["9", "CONFIRM IN WRITING: 1 belt-cutter cut = B1 + B2.",
        "Arithmetic already proves it must be (849 h on a 720 h machine otherwise). But 801 at 80.7% "
        "on ONE machine deserves the confirmation."],
       ["10", "EXTRUSION: the plant's own kg/h rating for the Triplex (1001) and Quintoplex (1002).",
        "Their rate spreads (2.6x / 2.4x) obey no law we can verify. NOT proof of an error -- but we "
        "cannot rule one out."]],
      [0.3, 3.6, 3.1])

doc.add_paragraph()

# ══════════════════════════════════════════ CLEAN
H("WHAT CAME BACK CLEAN -- DO NOT RE-INVESTIGATE", 1, GREEN)
BULLET("0 of 1,507 routed_products carry conflicting proc_time / UOM / machines / efficiency / "
       "transfer_time / batch_size across their rows.", "ROUTING SELF-CONSISTENCY: PERFECT. ")
BULLET("11,620 / 11,620 hold. The 816 apparent violations are all legitimate M->NOS conversions at the "
       "cut boundary. Under a FIRST-ROW rule it would break 2,469 times -- the SUM rule is still right.",
       "BOM SUM RULE: ")
BULLET("ZERO across all 10 real columns x 42,411 rows.", "BOM BLANKS: ")
BULLET("2,108 rows, 0 duplicate ItemCodes, 0 blanks, 0 rows with MinAging > MaxAging, and it MATCHES "
       "the plant's table image on every item type.", "AGING MASTER STRUCTURE: ")
BULLET("ZERO disagreements across all 345 produced items. (child_description IS the ItemType.)",
       "ITEMTYPE vs bom.child_description: ")
BULLET("exactly two values -- 0.96 (1,505 items) and 0.78 (the 2 cap-strip items). No blanks, no "
       "zeros, none > 1.", "EFFICIENCY: ")
BULLET("0 blanks, 0 zeros, 6 values (4/5/7/10/15/90 min), uniform per operation. GT BUILDING = 90 min "
       "is the green-tyre-to-press move.", "TRANSFER TIMES: ")
BULLET("801, 1201 and 1101 are GENUINELY single machines -- the plant's own PCR column says 1, 1, 1. "
       "The routing is not failing to list a second one. There isn't one.", "SINGLE-MACHINE STATIONS: ")

P()
P("ONE MORE, AND IT IS DEAD CODE: buffer_master.csv is never read by any phase (load_buffer() is "
  "defined in db_loader.py and CALLED BY NOBODY). The plant's buffer policy -- Inner Liner 16 h, "
  "Tread 8 h, Belt 5 h, Cap strip 4 h, Bead 16 h -- is never applied. And even if it were wired up, "
  "9 of its 18 keys would silently MISS: it says 'Side wall' (master: SideWall), 'Belt' (master: "
  "Steel Belt), 'Bead' (master: Bead Bundle), 'Appex Bead' (master: Bead Apex).",
  bold=True, color=AMBER)

doc.add_paragraph()
P("Every number in this document was computed from ctp_v6_v2/ and can be reproduced. Where the plant "
  "has not supplied a value, this document says ASK THE PLANT and stops. Nothing has been invented. "
  "Contributors: Vikram Iyer (CTP Chennai plant), an independent routing/aging data auditor, "
  "Arvind Rao (bottleneck architect), and direct measurement.",
  size=8, italic=True, color=GREY)

doc.save(OUT)
print(f"WRITTEN: {OUT}")
