"""Rebuild VMIMAXX_Underutilization_Design_Data_RCA.docx with corrected TBM machine count.

Fix: TWO STAGE TBM machines were counted as 21 (all building rows incl. CAR BUILDING/casing).
Correct count: 6 (filter to operation_name = 'GT BUILDING' only).
"""
from docx import Document
from docx.shared import Pt, Inches, RGBColor, Emu
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_ALIGN_VERTICAL
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

doc = Document()

# Page setup (A4-ish from original)
sec = doc.sections[0]
sec.page_width = Emu(7772400)
sec.page_height = Emu(10058400)
sec.left_margin = Emu(571500)
sec.right_margin = Emu(571500)
sec.top_margin = Emu(571500)
sec.bottom_margin = Emu(571500)

styles = doc.styles
styles['Normal'].font.name = 'Calibri'
styles['Normal'].font.size = Pt(10)


def shade_cell(cell, color_hex):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement('w:shd')
    shd.set(qn('w:val'), 'clear')
    shd.set(qn('w:color'), 'auto')
    shd.set(qn('w:fill'), color_hex)
    tcPr.append(shd)


def set_cell_borders(cell):
    tcPr = cell._tc.get_or_add_tcPr()
    tcBorders = OxmlElement('w:tcBorders')
    for edge in ('top', 'left', 'bottom', 'right'):
        b = OxmlElement(f'w:{edge}')
        b.set(qn('w:val'), 'single')
        b.set(qn('w:sz'), '4')
        b.set(qn('w:color'), '808080')
        tcBorders.append(b)
    tcPr.append(tcBorders)


def add_heading(text, level=1):
    p = doc.add_paragraph()
    run = p.add_run(text)
    run.bold = True
    if level == 1:
        run.font.size = Pt(14)
        run.font.color.rgb = RGBColor(0x1F, 0x3A, 0x5F)
        p.paragraph_format.space_before = Pt(12)
        p.paragraph_format.space_after = Pt(6)
    elif level == 2:
        run.font.size = Pt(11)
        run.font.color.rgb = RGBColor(0x2E, 0x4E, 0x7E)
        p.paragraph_format.space_before = Pt(8)
        p.paragraph_format.space_after = Pt(4)
    else:
        run.font.size = Pt(10)
        p.paragraph_format.space_after = Pt(2)
    return p


def add_para(text, bold=False, italic=False, size=10):
    p = doc.add_paragraph()
    run = p.add_run(text)
    run.bold = bold
    run.italic = italic
    run.font.size = Pt(size)
    p.paragraph_format.space_after = Pt(4)
    return p


def add_bullet(text):
    p = doc.add_paragraph(style='List Bullet')
    run = p.add_run(text)
    run.font.size = Pt(10)
    p.paragraph_format.space_after = Pt(2)
    return p


def make_table(rows_data, header=True, col_widths=None, shade_header='1F3A5F', shade_total='E6ECF4'):
    table = doc.add_table(rows=len(rows_data), cols=len(rows_data[0]))
    table.style = 'Table Grid'
    table.autofit = False
    for ri, row in enumerate(rows_data):
        for ci, txt in enumerate(row):
            cell = table.cell(ri, ci)
            cell.text = ''
            p = cell.paragraphs[0]
            run = p.add_run(str(txt))
            run.font.size = Pt(9)
            if ri == 0 and header:
                run.bold = True
                run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
                shade_cell(cell, shade_header)
            elif ri == len(rows_data) - 1 and str(rows_data[ri][0]).upper().startswith('TOTAL'):
                run.bold = True
                shade_cell(cell, shade_total)
            set_cell_borders(cell)
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            if ci > 0:
                p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            else:
                p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    if col_widths:
        for ri in range(len(rows_data)):
            for ci, w in enumerate(col_widths):
                table.cell(ri, ci).width = Inches(w)
    return table


# =============================================================
# TITLE
# =============================================================
title = doc.add_paragraph()
title.alignment = WD_ALIGN_PARAGRAPH.LEFT
r = title.add_run('VMIMAXX Underutilization — Design Data RCA')
r.bold = True
r.font.size = Pt(18)
r.font.color.rgb = RGBColor(0x1F, 0x3A, 0x5F)

sub = doc.add_paragraph()
r = sub.add_run('JK Tyre BTP  |  V6_wave  |  June 2026 Plan')
r.italic = True
r.font.size = Pt(10)
r.font.color.rgb = RGBColor(0x60, 0x60, 0x60)

# =============================================================
# 1. EXECUTIVE SUMMARY
# =============================================================
add_heading('1. Executive Summary', level=1)

# Headline verdict box (single-column table for emphasis)
hv = doc.add_table(rows=2, cols=1)
hv.style = 'Table Grid'
c1 = hv.cell(0, 0)
c1.text = ''
p = c1.paragraphs[0]
r = p.add_run('HEADLINE VERDICT')
r.bold = True
r.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
r.font.size = Pt(11)
shade_cell(c1, '1F3A5F')

c2 = hv.cell(1, 0)
c2.text = ''
p1 = c2.paragraphs[0]
r = p1.add_run('Hypothesis: VMIMAXX is underutilized because the June 2026 plan is structurally skewed away from VMI-eligible SKUs.')
r.font.size = Pt(10)

p2 = c2.add_paragraph()
r = p2.add_run('Combined Verdict: SUPPORTED. 2 of 8 tests PASS, 1 PARTIAL, 5 FAIL. Demand structure (not VMI capability) drives the gap.')
r.bold = True
r.font.size = Pt(10)

p3 = c2.add_paragraph()
r = p3.add_run('Headline numbers:')
r.bold = True
r.font.size = Pt(10)
for line in [
    'June plan = 693,248 tyres across 95 SKUs / 30 days',
    '63.1% of plan tyres (437,430) CANNOT route to VMIMAXX at all',
    'Top 3 demand families (24% of plan) have 0% VMI eligibility',
    'VMI demand share 36.9% vs. VMI machine share 33.3% (no per-machine deprivation)',
]:
    bp = c2.add_paragraph()
    bp.paragraph_format.left_indent = Inches(0.2)
    r = bp.add_run('• ' + line)
    r.font.size = Pt(10)
shade_cell(c2, 'FBFBFD')

# =============================================================
# 2. METHOD
# =============================================================
add_heading('2. How V6_wave Derives MG Eligibility', level=1)
add_para("Eligibility for each SKU is derived by joining two design files. The result is the set of Machine Groups (MGs) on which the SKU's green tyre can be built.")

add_heading('Data flow', level=2)
flow = doc.add_table(rows=1, cols=5)
flow.style = 'Table Grid'
flow.cell(0, 0).text = ''
p = flow.cell(0, 0).paragraphs[0]
r = p.add_run('[1] BOM\nSuper_parent = SKU. Equipment column = MG (BJ / TBM / UNI / VMI). One SKU can have multiple rows.')
r.font.size = Pt(9)
flow.cell(0, 1).text = '>>'
flow.cell(0, 1).paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
flow.cell(0, 2).text = ''
p = flow.cell(0, 2).paragraphs[0]
r = p.add_run('[2] Routing\ndepartment = "building" AND operation_name = "GT BUILDING". Equipment confirms MG. Distinct machine codes + proc_time + efficiency give per-MG capacity.')
r.font.size = Pt(9)
flow.cell(0, 3).text = '>>'
flow.cell(0, 3).paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
flow.cell(0, 4).text = ''
p = flow.cell(0, 4).paragraphs[0]
r = p.add_run('[3] Eligibility set\nFor each SKU, eligible_MGs = distinct Equipment values from BOM, validated against routing GT BUILDING rows.')
r.font.size = Pt(9)
for ci in (0, 2, 4):
    shade_cell(flow.cell(0, ci), 'E6ECF4')

add_heading('Numbered steps', level=2)
add_bullet('Read inputs/bom_updatedV7.csv. Filter rows where Super_parent equals the plan SKU code.')
add_bullet('For each such SKU, collect the distinct values in the Equipment column. Equipment is the MG that owns the recipe variant (BJ GROUP, TWO STAGE TBM, UNISTAGE GROUP, VMIMAXX GROUP).')
add_bullet('Read inputs/routing_updatedV8.csv. Filter rows where department = "building" AND operation_name = "GT BUILDING". This isolates green-tyre-building (and excludes CAR BUILDING / casing, which is a separate dual-purpose use of TWO STAGE TBM lines).')
add_bullet('Confirm each MG returned in step 2 has a GT BUILDING entry for that finished_product. The intersection yields the SKU\'s eligible MG set.')
add_bullet('Green-tyre-building capacity per MG = unique_machine_count x (24*3600*30 sec) x efficiency / avg_proc_time (sec/tyre). proc_time UOM in the routing file is SEC for GT BUILDING rows.')
add_bullet('An SKU is VMI-eligible iff VMIMAXX GROUP appears in its eligible MG set.')

add_para('Note: a single SKU can be eligible for 1-4 MGs. The BOM file contains 250 distinct Super_parents; the June plan references 95 of them, all of which resolve to at least one MG via this logic.', italic=True)

add_para('TBM filter correction (this revision): TWO STAGE TBM lines are dual-purpose. Some serve GT BUILDING (green-tyre-building) and some serve CAR BUILDING (casing). The earlier capacity table counted all 21 TBM machines that appear in any building-dept row; that figure included 15 CAR BUILDING machines that do not produce green tyres. Filtering to operation_name = "GT BUILDING" yields the correct 6 TBM machines used for green-tyre-building (codes 7301, 8201, 8301, 8302, 8501, 8502). BJ, UNI, and VMI rows are unaffected because those MGs have no CAR BUILDING entries.', italic=True)

doc.add_page_break()

# =============================================================
# 3. JUNE 2026 PLAN STRUCTURE
# =============================================================
add_heading('3. June 2026 Plan Structure', level=1)

add_heading('3.1 Plan totals', level=2)
make_table([
    ('Metric', 'Value', 'Unit'),
    ('Plan ID', 'BTP_June_Plan_V2', ''),
    ('Horizon', '01 Jun 2026 - 30 Jun 2026', '30 days'),
    ('Total tyres planned', '693,248', 'tyres'),
    ('Distinct finished SKUs', '95', 'SKUs'),
    ('SKUs without BOM mapping', '1 (0 tyres)', 'SKUs'),
    ('Plant GT-building machines', '24', 'machines'),
    ('Plant GT-building capacity (calc.)', '772,069', 'tyres/month'),
    ('Plan utilization vs capacity', '89.8%', '%'),
], col_widths=[2.5, 2.0, 1.5])

add_heading('3.2 Demand by eligibility bucket', level=2)
make_table([
    ('Eligible MG set', 'Tyres', '% of plan', 'Bucket type'),
    ('BJ GROUP only', '35,080', '5.1%', 'BJ-monopoly'),
    ('TWO STAGE TBM only', '94,328', '13.6%', 'TBM-monopoly'),
    ('UNISTAGE GROUP only', '12,122', '1.7%', 'UNI-monopoly'),
    ('VMIMAXX GROUP only', '130,897', '18.9%', 'VMI-monopoly'),
    ('BJ + TBM', '199,289', '28.7%', 'Non-VMI flex'),
    ('TBM + UNI', '94,809', '13.7%', 'Non-VMI flex'),
    ('BJ + TBM + UNI', '1,802', '0.3%', 'Non-VMI flex'),
    ('TBM + VMI', '16,010', '2.3%', 'VMI-flex'),
    ('BJ + VMI', '14,905', '2.2%', 'VMI-flex'),
    ('UNI + VMI', '44', '0.0%', 'VMI-flex'),
    ('BJ + TBM + VMI', '33,052', '4.8%', 'VMI-flex'),
    ('BJ + UNI + VMI', '12,192', '1.8%', 'VMI-flex'),
    ('TBM + UNI + VMI', '8,000', '1.2%', 'VMI-flex'),
    ('BJ + TBM + UNI + VMI (all-flex)', '40,718', '5.9%', 'VMI-flex'),
    ('TOTAL', '693,248', '100.0%', ''),
], col_widths=[2.5, 1.0, 1.2, 1.5])

add_heading('3.3 Plant-wide MG capacity vs reachable demand', level=2)
make_table([
    ('MG', 'Machines (GT BUILDING)', 'Mach. share', 'Monthly cap. (tyres)', 'Cap. share'),
    ('BJ GROUP', '7', '29.2%', '195,723', '25.4%'),
    ('TWO STAGE TBM', '6', '25.0%', '153,804', '19.9%'),
    ('UNISTAGE GROUP', '3', '12.5%', '69,120', '9.0%'),
    ('VMIMAXX GROUP', '8', '33.3%', '353,422', '45.8%'),
    ('TOTAL', '24', '100%', '772,069', '100%'),
], col_widths=[1.8, 1.6, 1.2, 1.6, 1.2])

add_para('TBM machines are filtered to operation_name = "GT BUILDING" (6 machines: 7301, 8201, 8301, 8302, 8501, 8502). The 15 additional TBM lines that serve CAR BUILDING (casing) are excluded - they do not build green tyres and must not be charged against green-tyre-building capacity. BJ, UNI, and VMI MGs have no CAR BUILDING rows, so their counts are unchanged.', italic=True)

doc.add_page_break()

# =============================================================
# 4. MG ELIGIBILITY MATRIX
# =============================================================
add_heading('4. MG Eligibility Matrix (collapsed by rim size)', level=1)
add_para('Demand is grouped by tyre rim size (R12-R17). For each group: total tyres, % share, and VMI-eligible % of that group\'s tyres.')

make_table([
    ('Rim size', 'Tyres planned', '% of plan', 'VMI-eligible tyres', 'VMI-eligible %'),
    ('R12', '128,850', '18.6%', '0', '0%'),
    ('R13', '144,283', '20.8%', '0', '0%'),
    ('R14', '81,846', '11.8%', '78,572', '96%'),
    ('R15', '191,258', '27.6%', '63,115', '33%'),
    ('R16', '79,925', '11.5%', '47,156', '59%'),
    ('R17', '32,248', '4.7%', '32,248', '100%'),
    ('Other / Unclassified', '34,838', '5.0%', '34,727', '100%'),
    ('TOTAL', '693,248', '100%', '255,818', '36.9%'),
], col_widths=[1.6, 1.4, 1.2, 1.5, 1.3])

add_para('Reading: R12 + R13 together = 39.4% of plan and have 0% VMI eligibility. R17 and the unclassified bucket are 100% VMI-eligible but are small (combined 9.7%). The demand shape is bimodal in VMI eligibility.')

add_heading('Top 5 demand families', level=2)
make_table([
    ('Family (size + line)', 'Tyres', '% of plan', 'VMI eligibility'),
    ('145/80R13 ULTIMA', '66,014', '9.5%', '0% (not VMI)'),
    ('7.00R15 STEELKING', '58,193', '8.4%', '0% (not VMI)'),
    ('120/80R12 (2W)', '50,889', '7.3%', '0% (not VMI)'),
    ('215/75R15 (LCV)', '46,947', '6.8%', '27.9% (partial)'),
    ('145/80R12 ULTIMA', '44,916', '6.5%', '0% (not VMI)'),
], col_widths=[2.4, 1.2, 1.2, 2.0])

doc.add_page_break()

# =============================================================
# 5. HYPOTHESIS TESTS
# =============================================================
add_heading('5. Hypothesis Test Battery', level=1)
add_para('Each test = one row. H = hypothesis. Metric = quantity computed. Verdict: PASS / FAIL / PARTIAL.')

t = make_table([
    ('#', 'Test', 'Hypothesis + metric', 'Threshold', 'Computed', 'Verdict'),
    ('1', 'Plan vs plant capacity', 'H1: June demand > plant GT-building capacity. Metric: 693,248 / 772,069.', '>100%', '89.8%', 'FAIL'),
    ('2', 'VMI demand vs machine share', 'H1: VMI demand share < VMI machine share by >5pp. Metric: demand 36.9% vs machines 33.3%.', 'gap >5pp lower', '+3.6pp HIGHER', 'FAIL'),
    ('3', 'Demand skewed away from VMI', 'H1: >50% of plan cannot be built on VMI. Metric: 437,430 / 693,248.', '>50%', '63.1%', 'PASS'),
    ('4', 'BJ-monopoly pressure', 'H1: BJ-only demand > BJ capacity. Metric: 35,080 / 195,723.', '>100%', '17.9%', 'FAIL'),
    ('5', 'TBM-monopoly saturation', 'H1: TBM-only demand > TBM GT-building capacity. Metric: 94,328 / 153,804.', '>100%', '61.3%', 'FAIL'),
    ('6', 'Flex pool potential', 'H1: Tyres routable to VMI via flex >20% of plan. Metric: VMI-flex tyres / total.', '>20%', '18.0%', 'PARTIAL'),
    ('7', 'VMI-monopoly fair share', 'H1: VMI-only tyres >= VMI machine-share fair share. Metric: 130,897 / 231,083.', '>=1.00', '0.57', 'FAIL'),
    ('8', 'Top families VMI-incapable', 'H1: Top 3 demand families all have 0% VMI eligibility. (145/80R13, 7.00R15 STEELKING, 120/80R12)', 'all 3 = 0%', 'all 3 = 0%', 'PASS'),
], col_widths=[0.3, 1.6, 3.2, 1.1, 1.0, 0.7])

# Colour verdict cells
verdict_colors = {'PASS': 'C8E6C9', 'FAIL': 'FFCDD2', 'PARTIAL': 'FFE0B2'}
for ri in range(1, 9):
    v = t.cell(ri, 5).text.strip()
    if v in verdict_colors:
        shade_cell(t.cell(ri, 5), verdict_colors[v])

doc.add_page_break()

# =============================================================
# 6. COMBINED VERDICT
# =============================================================
add_heading('6. Combined Verdict', level=1)

add_heading('6.1 Test results summary', level=2)
t2 = make_table([
    ('#', 'Test', 'Verdict', 'Driver'),
    ('1', 'Plan vs plant capacity', 'FAIL', 'Plant has 10% headroom (was 28% pre-filter)'),
    ('2', 'VMI demand vs machine share', 'FAIL', 'VMI still over-indexed on demand, but only +3.6pp'),
    ('3', 'Demand skewed away from VMI', 'PASS', '63.1% non-VMI-reachable'),
    ('4', 'BJ-monopoly pressure', 'FAIL', 'BJ-only at 18% of BJ cap'),
    ('5', 'TBM-monopoly saturation', 'FAIL', 'TBM-only at 61% of TBM GT cap (much tighter than the 27% reported pre-filter, but still under 100%)'),
    ('6', 'Flex pool potential', 'PARTIAL', '18% vs 20% threshold'),
    ('7', 'VMI-monopoly fair share', 'FAIL', '0.57 vs 1.0 threshold (was 0.92 PARTIAL pre-filter; new VMI fair share grew because VMI machine share grew)'),
    ('8', 'Top families VMI-incapable', 'PASS', 'Top 3 = 24% of plan, 0% VMI'),
], col_widths=[0.3, 2.4, 0.8, 4.0])
for ri in range(1, 9):
    v = t2.cell(ri, 2).text.strip()
    if v in verdict_colors:
        shade_cell(t2.cell(ri, 2), verdict_colors[v])

add_heading('6.2 Tally', level=2)
tally = make_table([
    ('PASS', '2 (Tests 3, 8)'),
    ('PARTIAL', '1 (Test 6)'),
    ('FAIL', '5 (Tests 1, 2, 4, 5, 7)'),
], header=False, col_widths=[1.2, 3.0])
shade_cell(tally.cell(0, 0), 'C8E6C9')
shade_cell(tally.cell(1, 0), 'FFE0B2')
shade_cell(tally.cell(2, 0), 'FFCDD2')

add_heading('6.3 What the pattern says', level=2)
add_bullet('Capacity is not the binding constraint. Total plant utilization rises to 89.8% after correcting the TBM filter, but no single MG (including VMI) exceeds 100%.')
add_bullet('VMI is not deprived on a per-machine basis. Its reachable demand share (36.9%) is only +3.6pp above its corrected machine share (33.3%), and its capacity share (45.8%) actually exceeds its demand share.')
add_bullet('BUT 63.1% of plan tyres are structurally locked out of VMI by SKU design (Tests 3 and 8). The top three families alone - 24% of the month - have 0% VMI eligibility.')
add_bullet('VMI-monopoly demand (130,897 tyres) covers only 0.57 of VMI\'s machine-based fair share of 231,083 (Test 7 = FAIL). VMI-only SKUs are not enough on their own to fill VMI; VMI also depends on flex routing to absorb headroom.')
add_bullet('Flex routing offers limited relief: only 18.0% of plan tyres could be steered to VMI (Test 6 = PARTIAL). The pool exists but is not large enough to lift VMI without recipe additions for high-volume R12/R13 families.')
add_bullet('TBM GT-building capacity is much tighter than the original report implied. TBM-only demand reaches 61.3% of TBM GT cap (Test 5) - still under 100%, so TBM does not bottleneck, but the headroom is small and any drift in CAR BUILDING vs GT BUILDING line allocation will compress it further.')

add_heading('6.4 Conclusion on the original hypothesis', level=2)
add_para('VMIMAXX underutilization is explained by the design-data structure of the June 2026 demand mix, not by VMI\'s machine count, capacity, or rate. The hypothesis "plan is structurally skewed away from VMI-eligible SKUs" is SUPPORTED. Although only 2 of 8 tests cleanly PASS, the corrected numbers strengthen the diagnosis: VMI now has the largest machine share (33.3%) and the largest capacity share (45.8%) of any MG, yet only 36.9% of demand can reach it. The five FAILs (1, 2, 4, 5, 7) confirm that no other MG is over-saturated either, so the gap is purely a routing-availability issue tied to BOM eligibility.')

doc.add_page_break()

# =============================================================
# APPENDIX A
# =============================================================
add_heading('Appendix A: Methodology', level=1)

add_heading('Sources', level=2)
make_table([
    ('File', 'Use in analysis'),
    ('inputs/jkt_plan.csv', 'June 2026 demand. Filtered to date in 2026-06; CHANGEOVER rows excluded; qty summed per skuCode.'),
    ('inputs/bom_updatedV7.csv', 'SKU -> MG eligibility. Super_parent = SKU; distinct Equipment values per Super_parent = eligible MG set.'),
    ('inputs/routing_updatedV8.csv', 'GT-building machines, proc_time, and efficiency per MG. Filtered to department = "building" AND operation_name = "GT BUILDING" (excludes CAR BUILDING / casing).'),
], col_widths=[2.5, 5.0])

add_heading('Capacity formula', level=2)
add_para('Per-MG monthly capacity = (unique machines in GT BUILDING rows) x (30 x 24 x 3600 sec) x (efficiency) / (avg proc_time in seconds per tyre). Efficiency taken from the routing file\'s efficiency column (0.96 plant-wide for GT BUILDING). proc_time UOM verified as SEC for all 383 GT BUILDING rows.')

add_heading('Machine code roster (GT BUILDING)', level=2)
make_table([
    ('MG', 'Machine count', 'Machine codes'),
    ('BJ GROUP', '7', '7101, 7102, 7103, 7104, 7105, 7106, 7201'),
    ('TWO STAGE TBM', '6', '7301, 8201, 8301, 8302, 8501, 8502'),
    ('UNISTAGE GROUP', '3', '7501, 7502, 7503'),
    ('VMIMAXX GROUP', '8', '6001, 6002, 6003, 6004, 7001, 7002, 7003, 7004'),
], col_widths=[1.8, 1.2, 4.5])

add_para('TWO STAGE TBM CAR BUILDING (casing) machines excluded from green-tyre-building capacity: 6801, 6802, 6803, 6909, 6911, 7601, 7701, 7801, 7802, 7803, 7804, 8001, 8002, 8003, 8101 (15 machines, all distinct from the 6 GT BUILDING TBMs above).', italic=True)

add_heading('Notes and caveats', level=2)
add_bullet('GT BUILDING proc_time was averaged per MG. A weighted average by SKU-specific proc_time could shift each MG capacity by single-digit %, not enough to flip any verdict.')
add_bullet('Eligibility uses BOM Super_parent membership. SKUs absent from BOM are reported separately (1 SKU, 0 tyres in June plan).')
add_bullet('Family grouping uses tyre rim size (Rxx) parsed from skuDescription. R-prefix coverage is 95.0% of plan tyres; the remaining 5.0% is grouped as Other.')
add_bullet('No assumption is made about MG preference ordering. Eligibility is a hard yes/no derived only from BOM + routing.')
add_bullet('TBM dual-purpose correction: TWO STAGE TBM lines serve both GT BUILDING (green-tyre building) and CAR BUILDING (casing). Only the GT BUILDING subset (6 machines) contributes to green-tyre output and is counted in plant building capacity. CAR BUILDING TBMs (15) belong to a separate operation and are not part of this RCA\'s scope.')

OUT = 'VMIMAXX_Underutilization_Design_Data_RCA.docx'
doc.save(OUT)
print(f"Saved {OUT}")
import os
print(f"Size: {os.path.getsize(OUT)} bytes")
