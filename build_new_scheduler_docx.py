#!/usr/bin/env python3
"""Build NEW_SCHEDULER_DESIGN.docx from the arvind (architecture) + vikram (plant-data) designs.
Read-only synthesis; writes one .docx. Run: python build_new_scheduler_docx.py"""
import datetime
from docx import Document
from docx.shared import Pt, RGBColor, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT

NAVY = RGBColor(0x1F, 0x2D, 0x5A)
RED = RGBColor(0xB0, 0x22, 0x22)
GREEN = RGBColor(0x1B, 0x5E, 0x20)
GREY = RGBColor(0x55, 0x55, 0x55)

doc = Document()
st = doc.styles["Normal"]; st.font.name = "Calibri"; st.font.size = Pt(10.5)


def h1(t):
    p = doc.add_heading(t, level=1)
    for r in p.runs: r.font.color.rgb = NAVY
    return p

def h2(t):
    p = doc.add_heading(t, level=2)
    for r in p.runs: r.font.color.rgb = NAVY
    return p

def para(t="", bold=False, italic=False, color=None, size=None, after=6):
    p = doc.add_paragraph()
    r = p.add_run(t); r.bold = bold; r.italic = italic
    if color: r.font.color.rgb = color
    if size: r.font.size = Pt(size)
    p.paragraph_format.space_after = Pt(after)
    return p

def bullet(t, bold_lead=None):
    p = doc.add_paragraph(style="List Bullet")
    if bold_lead:
        r = p.add_run(bold_lead + " "); r.bold = True
    p.add_run(t)
    p.paragraph_format.space_after = Pt(2)
    return p

def table(headers, rows, widths=None):
    tb = doc.add_table(rows=1, cols=len(headers)); tb.style = "Light Grid Accent 1"
    tb.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, hh in enumerate(headers):
        c = tb.rows[0].cells[i]; c.text = ""
        r = c.paragraphs[0].add_run(hh); r.bold = True; r.font.size = Pt(9); r.font.color.rgb = NAVY
    for row in rows:
        cells = tb.add_row().cells
        for i, val in enumerate(row):
            cells[i].text = ""
            r = cells[i].paragraphs[0].add_run(str(val)); r.font.size = Pt(8.5)
    if widths:
        for row in tb.rows:
            for i, w in enumerate(widths):
                row.cells[i].width = Inches(w)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)
    return tb

# ============================ COVER ============================
t = doc.add_paragraph(); t.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = t.add_run("CTP Chennai PCR — Next-Generation Scheduler"); r.bold = True; r.font.size = Pt(22); r.font.color.rgb = NAVY
s = doc.add_paragraph(); s.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = s.add_run("Architecture, Data Requirements, and Migration Design"); r.font.size = Pt(13); r.font.color.rgb = GREY
d = doc.add_paragraph(); d.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = d.add_run("Design basis: full measured diagnosis of the current ctp_v6_v2 scheduler, 2026-07-18")
r.italic = True; r.font.size = Pt(10); r.font.color.rgb = GREY
d2 = doc.add_paragraph(); d2.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = d2.add_run("Scheduling architecture: Arvind Rao  ·  CTP plant-reality & data: Vikram Iyer")
r.font.size = Pt(10); r.font.color.rgb = GREY
doc.add_paragraph()

# ============================ EXEC SUMMARY ============================
h1("Executive Summary")
para("The current CTP PCR scheduler is a faithful port of the BTP “v6_wave_p2” 9-phase "
     "pipeline. A full day of measured diagnosis established that it works, but is architecturally "
     "the wrong instrument for this plant: it is infinite-capacity MRP back-scheduling wearing a "
     "forward-placement costume. Its final phase replays the plant’s plan.csv press booking "
     "(61 of 91 presses at ~99% from day 0, first physically-possible green tyre at day ~3.3) and "
     "slides each cure later only far enough to find a kit — while nothing re-times building.")
para("Every one of the ten defects we measured is a symptom of that single choice. The redesign "
     "inverts it into a finite-capacity Drum-Buffer-Rope (DBR) architecture: the constraint is "
     "scheduled forward under real, finite machine capacity, and everything upstream is roped to "
     "its true beat.", after=6)
para("The honest goal is not a smaller number — it is a schedule the shift supervisor can "
     "actually run.", bold=True, color=NAVY)
para("A better scheduler makes the plan HONEST and EXECUTABLE (no phantom tyres, no zero-minute "
     "mould changes, gates that catch defects, aging enforced) more than it makes the makespan "
     "dramatically smaller. The ~30-day work-content floor is physical; the honest target is "
     "~34–35 days for this volume. Chasing 30–32 days is exactly what produced the current "
     "schedule’s 64% green-tyre over-age.", after=10)

# ============================ WHY REDESIGN ============================
h1("1. Why Redesign — the Ten Measured Defects")
para("Each was measured, not asserted. Together they are the design brief.", italic=True, color=GREY)
table(
  ["#", "Defect (measured)", "Consequence"],
  [
   ["1", "plan.csv is infinite-capacity back-scheduling: 61/91 presses booked ~99% from day 0",
        "6.54-day infeasible curing tail; curing is a follower of an impossible plan"],
   ["2", "FOUR “checks that cannot fail” — material gate is a tautology; aging only reports; "
        "phase4 revision loop provably empty; press gate blind to mould changes",
        "Every gate passed while real defects shipped; the worst bug was found by the USER, by eye"],
   ["3", "phase2 double-allocation — demand allocated twice (slice vs cross-product), both written",
        "604/832 green-tyre deadlines pulled 24–64h early; 43.6% of “critical” flags are fiction"],
   ["4", "MPQ over-production does not cascade down the BOM",
        "73,023 bead assemblies scheduled from bundles that do not exist (since fixed as CTP #30)"],
   ["5", "phase6 slides cures through the reserved 5h mould-change windows",
        "68 of 78 SKU transitions have ZERO-minute mould changes — physically impossible; 340h lost"],
   ["6", "7 SKUs have curing demand but NO building routing",
        "~48,000 tyres (12.4–12.5% of the month) are “cured” with no green tyre ever built"],
   ["7", "Plant runs warm (inventory is a t=0 snapshot); the model cold-starts",
        "Half the ramp is a modelling artifact; opening WIP is never credited to building’s gate"],
   ["8", "Single/shared machine bottlenecks unmodelled (1 belt cutter; GT 1995 = 9 presses / 3 TBMs)",
        "A naive rope MEASURED WORSE (35.85→37.03d) — finite per-machine capacity is missing"],
   ["9", "64% of cured green tyres are over 24h (median 35h) vs an UNSIGNED 48h aging master",
        "The schedule cures scrap; aging is tunable, not enforced"],
   ["10","The reporting layer was never audited; stale hard-coded literals in a plant-facing document",
        "A report that disagrees with the schedule it describes"],
  ],
  widths=[0.3, 3.4, 3.0])

# ============================ NEW ARCHITECTURE ============================
h1("2. The New Architecture — 12-Phase Drum-Buffer-Rope")
para("Legend: NEW = did not exist  ·  REPLACES = same slot, new engine  ·  KEPT = survives intact  "
     "·  DIES = removed.", italic=True, color=GREY)
table(
  ["Phase", "Purpose", "Status"],
  [
   ["P0  Feasibility gate & validation", "Validate inputs AND block on structural holes (a hard PASS/FAIL, not a report)", "REPLACES phase0"],
   ["P1  Demand explosion + BOM", "Explode plan demand through the BOM to component gross demand", "KEPT (BOM-SUM dedup retained)"],
   ["P2  Warm-start / WIP seeding", "Load the t=0 floor snapshot as in-progress WIP for every stage, age-stamped", "NEW"],
   ["P3  MRP netting (age-aware)", "Net gross demand against alive WIP; one normalized join, one disposition", "REPLACES phase1c"],
   ["P4  Lot sizing (single-alloc + MPQ cascade)", "Batch demand ONCE; cascade MPQ round-up down the BOM", "REPLACES phase2"],
   ["P5  Resource model + drum detection", "Finite per-machine calendars; derive the drum + constrained resources from data", "NEW"],
   ["P6  DRUM schedule (curing, finite, mould-aware)", "Forward-sequence the presses under finite capacity, mould families, real changeovers", "REPLACES phase6 (was a REPLAY)"],
   ["P7  Buffer sizing + rope release", "Size the time buffer from measured feeder variability; release upstream to the drum beat", "NEW"],
   ["P8  Subordinated finite forward pass", "Place mixing→components→building under finite capacity + a real material gate", "REPLACES phase5"],
   ["P9  Drum re-anchor / convergence", "If building provably cannot feed a drum slot, ratchet it later — both sides finite", "NEW (replaces one-sided converge)"],
   ["P10 Validation + reporting (gates that CAN FAIL)", "Re-derive every invariant from written outputs; block release on any breach", "REPLACES the export/verify layer"],
   ["P11 Reactive rescheduling policy", "Hybrid periodic + event-driven maintenance of the live schedule", "NEW (was implicit)"],
  ],
  widths=[2.7, 3.4, 1.6])
para("What dies outright:", bold=True)
bullet("phase6-as-replay — the verbatim plan.csv press echo. plan.csv becomes demand + a warm "
       "reference, never the press schedule itself.")
bullet("The phase4 curing-revision loop (provably inspected only terminals — defect 2c).")
bullet("DAG edge-severing for aging — edges are never deleted, so “a constraint deleted is not "
       "a constraint satisfied” can no longer happen.")
bullet("phase1_5 wave builder as a mandatory stage — folds into P4 as optional lot-grouping.")
para("What is kept (proven correct, do not re-litigate):", bold=True)
bullet("The BOM-SUM dedup fix, the pieces-per-cut / routing-efficiency / transfer-time CTP data "
       "model, phase2’s MPQ free-text parser, phase3 determinism, the never-delete-work-with-"
       "quantity rule, and the “declared hole = skip the item, not the SKU” rule.")

# ============================ THE DRUM QUESTION ============================
h1("3. Where Is the Drum? — the One Open Design Decision")
para("The two experts converge on the architecture but frame the drum differently. This is the "
     "single most important design decision, so it is surfaced here rather than hidden.", after=6)
para("Arvind (scheduling): the drum is the curing press fleet.", bold=True)
bullet("It is the highest-utilization resource: presses 88% booked (61/91 at ~99%), curing 8.8× "
       "slower per tyre than building (8.92 vs 1.02 min). The kits-free replay finishes in 30.00 d "
       "— that is the drum’s own work-content beat. Everything above 30 d is the drum being STARVED.")
para("Vikram (plant): building + the single-machine walls are the true constraint; curing follows.",
     bold=True)
bullet("GT 1995 ROYL KIA is cure-eligible on 65 presses but buildable on only 3 TBMs. Steel belt, "
       "4-roll calender and bead winder are each ONE machine serving 228 SKUs. Booking curing at 99% "
       "first is backwards — the upstream walls are what actually starve the presses.")
para("Reconciliation (both are right, and it sets the architecture):", bold=True, color=NAVY)
para("Curing is the pacing drum by work-content — its own beat is 30 days. But it is starved by "
     "upstream Capacity-Constrained Resources (CCRs): the single belt cutter (machine 801), the "
     "single calender (901), the single bead winder (1201), and the 3 shared TBMs behind the big "
     "SKUs. In DBR terms the drum is curing, but those CCRs must be finite-capacity scheduled "
     "ALONGSIDE it, or they starve it — which is exactly what the current infinite-capacity plan "
     "ignores. The practical upshot is identical either way: schedule ALL of them under finite "
     "capacity and rope them together. The naive rope failed (35.85→37.03d) precisely because it "
     "flooded a single CCR (the belt cutter) instead of pacing it.", after=4)
para("DECISION TO CONFIRM WITH THE PLANT: does the floor treat curing or building as the pacing "
     "constraint, and does it re-assign a press to a ready SKU when the planned one is not kitted? "
     "That answer fixes the drum placement.", italic=True, color=RED)

# ============================ HOW FLAWS PREVENTED ============================
h1("4. How Each Defect Is Structurally Prevented")
table(
  ["#", "Defect", "Structural prevention", "Phase"],
  [
   ["1","Infinite-capacity tail","Drum scheduled forward under finite capacity; no cure placed before its kit can physically finish","P6, P9"],
   ["2a","Tautological material gate","P10 re-derives material balance from the WRITTEN schedule (independent join), not the loop’s own variables","P10"],
   ["2b","Aging only reports","Aging is a hard scheduling constraint in P8 and a hard gate in P10; rejecting mode available","P8, P10"],
   ["2c","Empty revision loop","That loop dies; the drum inspects every press job, not just terminals","P6"],
   ["2d","Press gate blind to mould change","P6 reserves explicit mould-change windows; P10 checks cure-vs-mould-state","P6, P10"],
   ["3","Double-allocation","P4 allocates ONCE; one canonical demand table read by P6/P8/P10","P4"],
   ["4","MPQ non-cascade","P4 cascades MPQ down the BOM; P10 balance check can fail","P4, P10"],
   ["5","Deleted mould changes","P6 places mould changes as pinned busy windows the drum cannot run through","P6"],
   ["6","Phantom cures (no routing)","P0 flags at input; P8 cannot build without routing; P10 fails on any cure with no build","P0, P8, P10"],
   ["7","Cold-start artifact","P2 seeds the t=0 floor as in-progress WIP, credited to P8’s material gate","P2, P8"],
   ["8","Single-machine bottlenecks","P5 builds finite per-machine calendars; the rope (P7) is a finite-capacity pull, never a bulk flood","P5, P7, P8"],
   ["9","64% over-age","Green tyres released to arrive inside shelf life of their ACTUAL press slot; hard failing gate","P7, P10"],
   ["10","Unaudited reporting","P10 is first-class: every KPI recomputed from outputs; self-tests against a corrupted copy","P10"],
  ],
  widths=[0.3, 1.9, 3.4, 1.1])

# ============================ PLANT DATA ============================
h1("5. Plant Data the New Scheduler Requires")
para("The architecture is only as good as its inputs. These are the inputs CTP must supply that the "
     "current scheduler lacks or fakes. Provenance: PLANT FACT = in CTP’s files today; "
     "ASK-THE-PLANT = must be supplied, never invented.", italic=True, color=GREY)
table(
  ["Input", "Why it matters", "Availability"],
  [
   ["Per-SKU MOULD COUNTS (+ press class each fits)","The true cap on curing concurrency; curing_mould_counts is empty today","PLANT FACT (SAP) — HIGHEST VALUE"],
   ["TBM capability by size × construction class","Replaces 95 arbitrary per-SKU machine sets that are data artifacts, not limits","ASK-THE-PLANT (IE/process)"],
   ["Real mould-change / clean durations + CREW/CRANE limit","Changes queue on a finite crew; the 5h is a flat constant, not a distribution","PLANT FACT (duration) + ASK (crew)"],
   ["Real fleet OEE + PM + bladder-change calendar","Routing carries a flat 0.96 fake; there is no PM or bladder event in any input","PLANT FACT (MES/maintenance)"],
   ["SIGNED aging master with real MinAging","41% of rows have MinAging=0 (implausible); GT blanket 48h and Bead Apex 72→24h are unsigned","PLANT FACT (quality) — must be signed & frozen"],
   ["The 7 missing BUILDING routings","~48,000 tyres (12.5%) cannot be built; extract gap, not a real absence","PLANT FACT (SAP routing)"],
   ["COMPLETE warm-start snapshot (mid-cure, in-transit, mounted moulds)","inventory.csv has NO in-cure / AGV state, so all 91 presses cold-start empty","PLANT FACT (MES) + ASK (AGV SCADA)"],
  ],
  widths=[2.4, 3.1, 1.9])

h2("Process realities to MODEL — and ones to deliberately NOT model")
para("Vikram’s keep/cut filter prevents over-modelling a PCR scheduler with TBR physics.", italic=True, color=GREY)
table(
  ["Reality", "Verdict"],
  [
   ["Dual-cavity press coupling (2 tyres/cycle, same mould)", "MODEL — plant-fact, confirmed in data"],
   ["Green-tyre + component shelf lives (FEFO consume/scrap)", "MODEL — once the aging master is signed"],
   ["Single-machine walls (belt cutter 801, calender 901, bead winder 1201)", "MODEL — plant-fact, currently ignored; bigger than curing"],
   ["Building as a finite drum (TBM capability class)", "MODEL — plant-fact"],
   ["Mould-change crew/crane contention", "MODEL — plant-fact, currently unmodelled"],
   ["Fleet OEE + PM + bladder calendar", "MODEL — plant-fact"],
   ["Two-stage TBM S1/S2 coupling", "CUT for PCR — PCR routing is single-stage (TBR physics)"],
   ["Full AGV traffic/congestion simulation", "CUT unless plant confirms — fixed transfer-time already in routing"],
   ["ISCC chain-of-custody sequencing", "GATE — no CoC data exists; build only if a SKU is ISCC this month"],
   ["DOT/E-mark mould marking", "GATE on the mould master — real but un-modellable without marking codes"],
  ],
  widths=[4.0, 3.4])

# ============================ MAKESPAN REALITY ============================
h1("6. The Makespan Target — an Honest Number")
para("30 days / 385,306 tyres is a zero-PM, ~90%-OEE fantasy. The plan books the 62 continuity "
     "presses at ~99%, i.e. near-zero maintenance on the presses it actually uses. At realistic OEE "
     "the same 57,299 booked press-hours give:", after=4)
table(
  ["Effective press OEE", "Curing-limited makespan for 385,306 tyres"],
  [["0.85", "30.9 days"], ["0.82", "32.0 days"], ["0.75", "35.0 days"]],
  widths=[2.5, 4.0])
para("And curing is not even the binding constraint — the building drum, the three single-machine "
     "walls, and the cold-start ramp push the achievable number higher. The team’s shipped "
     "measurement lands at 35.85 d.", after=4)
para("Recommendation: treat 34–35 days as the honest makespan for this volume, OR hold 30 days "
     "and cut committed volume to ~330k–355k tyres so the plan is finite-feasible. Either way, "
     "stop tuning to protect a 30-day number that is a back-schedule artifact, not a plant "
     "commitment.", bold=True, color=NAVY)

# ============================ MIGRATION ============================
h1("7. Migration Path — Not a Big-Bang Rewrite")
para("Sequenced so each step is independently verifiable against the current baseline. The front "
     "half (P1–P4) is largely the current phases with scoped fixes; the back half (P6–P10) is the "
     "new engine.", after=4)
steps = [
 ("Step 1 — Build the validator FIRST (P10)",
  "An independent checker that re-derives aging, material balance, mould-change accounting, "
  "no-green-tyre, and double-booking from the CURRENT scheduler’s own outputs. It immediately "
  "red-flags the shipping defects without touching placement, and it self-tests against a corrupted "
  "copy. Every later step is then measured by a gate that CAN fail — the exact safeguard the "
  "current pipeline lacked. Standalone swap-in."),
 ("Step 2 — Warm-start seeding (P2) + age-aware netting (P3)",
  "Seed opening WIP for all stages; reconcile the seed/net disagreement. Verifiable: the cold-start "
  "ramp shrinks and the WIP reconciliation goes quiet. Swap-in."),
 ("Step 3 — Single-allocation lot sizing + MPQ cascade (P4)",
  "Fix the double-allocation and cascade MPQ. Verifiable: the 604 fictitious “critical” deadlines "
  "vanish; the balance check passes. Swap-in, replaces phase2."),
 ("Step 4 — Finite resource model + drum detection (P5)",
  "Build calendars for belt cutter 801, TBMs, presses, Banburys; run bottleneck detection. "
  "Verifiable: P5 independently reproduces the measured utilizations and names the constraint. "
  "New read-only phase."),
 ("Step 5 — The drum engine (P6)  [core rewrite]",
  "Replace the phase6 replay with a finite-capacity forward press schedule: mould families, "
  "Critical-Ratio sequencing, reserved mould-change windows. Run it in SHADOW / A-B mode against the "
  "current phase6 output before cutover. Verifiable: the 6.54d tail collapses, mould changes "
  "reappear, zero cures-ahead-of-feed."),
 ("Step 6 — Buffer + rope (P7) and subordinated forward pass (P8)",
  "Rope building/components to the drum with finite capacity; place the rest under a real material "
  "gate. Verifiable: over-age drops toward the buffer target; belt cutter 801 no longer flooded. "
  "Replaces phase5."),
 ("Step 7 — Convergence (P9) + reactive policy (P11)",
  "Close the drum↔building feedback loop finitely; wire the hybrid periodic + event-driven "
  "rescheduling policy."),
]
for title, body in steps:
    para(title, bold=True, color=NAVY, after=1)
    para(body, after=6)

# ============================ OPEN QUESTIONS ============================
h1("8. Open Questions for the Plant (before building)")
para("Consolidated from both experts. These are the decisions and data the plant must resolve; the "
     "scheduler must never invent them.", italic=True, color=GREY)
qs = [
 "MOULD MASTER (highest priority): mould count per SKU / mould-family, and the press class each fits (also unlocks DOT/E-mark marking).",
 "TBM CAPABILITY: confirm build-machine capability as a size-band × construction-class rule for 3401–3411. Are the 95 per-SKU sets real limits or data entry? Which SKUs are genuinely single-pinned?",
 "MOULD-CHANGE LOGISTICS: how many moulds can change simultaneously (cranes + crews)? Real change/clean duration distributions per press class (not the flat 5h)?",
 "PRESS AVAILABILITY: real per-press/class OEE, the June PM calendar, and the bladder-change schedule. Are presses 4812/4813/4816/4837/4838/5206 available?",
 "AGING SIGN-OFF: is green-tyre shelf life 24h or 48h (does it shorten in TN summer / for silica)? Bead Apex 72h or 24h? Plausible MinAging per item? Who signs and freezes it?",
 "THE 7 MISSING BUILDING ROUTES: machine set + proc_time for the ~48,000-tyre gap (esp. 1325214812074TUHL0, 1325225518111HRHB0), or confirm they are cured from pure opening WIP.",
 "WARM START: can MES give a true t=0 snapshot including tyres in-press (cure-remaining + press ID), mounted mould per press, and AGV in-transit? Is 2026-06-01 07:00 a real shift boundary?",
 "SINGLE-MACHINE WALLS: are belt cutter 801, calender 901 and bead winder 1201 truly single, or are parallel units missing from routing? Their real OEE and changeover?",
 "PCR BUILDING TOPOLOGY: is PCR building genuinely single-stage (as routing says) or two-station (carcass → assembly)?",
 "EXPORT / ISCC: which of the 42 SKUs this month are DOT/E-mark export or ISCC-attributed, and what mould-marking / CoC constraints apply? If none, drop those constraints from the MVP.",
 "PRESS-LIST RECONCILIATION: are 3609–3614 real cure presses (in the plan, no curing routing) and is 5206 real (in routing, not the plan)? 91 vs 86 must reconcile.",
 "FLOOR BEHAVIOUR (sets the drum): when a press’s planned SKU is not kit-ready, does the floor idle it, mould-change to a ready SKU, or run late? This single answer decides drum placement and how much ramp is real.",
 "DISPATCH OBJECTIVE: at the drum, Critical-Ratio within mould-family (auto-re-prioritizes) vs pure EDD (on-time) — which objective wins?",
]
for i, q in enumerate(qs, 1):
    p = doc.add_paragraph(style="List Number")
    p.add_run(q); p.paragraph_format.space_after = Pt(3)

# ============================ HONEST LIMITS ============================
h1("9. Honest Limits — What a New Scheduler Cannot Do")
bullet("The ~30-day work-content floor stands. A correct finite-capacity schedule lands ~34–35 days "
       "honest (buffer + real ramp + real mould changes). No sequencing trick beats 30 days.")
bullet("Plant-data holes are inputs no scheduler can invent: the 7 no-routing SKUs, the unsigned "
       "aging master, absent mould counts, and single-pinned TBMs. The scheduler flags and "
       "quarantines them; it cannot manufacture a cycle time or a routing.")
bullet("The scheduler produces a SHORTER, TRUER schedule — not merely a shorter one. Re-inserting "
       "340h of mould changes and refusing to cure expired kit both make the number honestly larger "
       "before the rope makes it smaller. Net is ~34–35 days, and that is the point.")
para("")
para("Bottom line: the current 35.85-day schedule is close to what this plan and this machine set "
     "can honestly do. The redesign’s value is correctness and executability — a schedule that "
     "cures real tyres, changes moulds in real time, and whose gates catch the next defect before a "
     "human finds it by eye.", bold=True, color=NAVY)

fname = r"c:\Users\91810\Downloads\v6_wave_p2_updated\NEW_SCHEDULER_DESIGN.docx"
doc.save(fname)
print("saved:", fname)
print("sections:", sum(1 for p in doc.paragraphs if p.style.name.startswith("Heading 1")))
print("tables:", len(doc.tables), "| paragraphs:", len(doc.paragraphs))
