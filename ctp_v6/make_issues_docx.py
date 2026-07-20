#!/usr/bin/env python3
"""
make_issues_docx.py — the full issue register for the CTP scheduler, as a Word document.

    python make_issues_docx.py     ->  CTP_SCHEDULER_ISSUES.docx

Every number in here was measured on this repo's own output, not asserted. Where a claim was
later found to be WRONG it is kept and marked RETRACTED — a register you can trust is one that
records its own mistakes.
"""
from __future__ import annotations

import os

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

HERE = os.path.dirname(os.path.abspath(__file__))
OUT  = os.path.join(HERE, "CTP_SCHEDULER_ISSUES.docx")

RED   = RGBColor(0xC0, 0x00, 0x00)
AMBER = RGBColor(0xB0, 0x6A, 0x00)
GREEN = RGBColor(0x1E, 0x6B, 0x2E)
GREY  = RGBColor(0x60, 0x60, 0x60)


def _mono(run):
    run.font.name = "Consolas"
    run._element.rPr.rFonts.set(qn("w:eastAsia"), "Consolas")


def h(doc, text, level=1):
    doc.add_heading(text, level=level)


def p(doc, text="", bold=False, color=None, size=None, mono=False, italic=False):
    par = doc.add_paragraph()
    r = par.add_run(text)
    r.bold = bold
    r.italic = italic
    if color:
        r.font.color.rgb = color
    if size:
        r.font.size = Pt(size)
    if mono:
        _mono(r)
        r.font.size = Pt(8.5)
    return par


def code(doc, text):
    par = doc.add_paragraph()
    par.paragraph_format.left_indent = Pt(14)
    par.paragraph_format.space_after = Pt(6)
    r = par.add_run(text)
    _mono(r)
    r.font.size = Pt(8.5)
    return par


def bullets(doc, items):
    for it in items:
        doc.add_paragraph(it, style="List Bullet")


def table(doc, headers, rows, widths=None):
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Light Grid Accent 1"
    t.alignment = WD_TABLE_ALIGNMENT.LEFT
    for i, hd in enumerate(headers):
        c = t.rows[0].cells[i]
        c.text = ""
        r = c.paragraphs[0].add_run(str(hd))
        r.bold = True
        r.font.size = Pt(9)
    for row in rows:
        cells = t.add_row().cells
        for i, v in enumerate(row):
            cells[i].text = ""
            r = cells[i].paragraphs[0].add_run(str(v))
            r.font.size = Pt(9)
    doc.add_paragraph()
    return t


def issue(doc, ident, title, severity, owner, what, number, floor, fix):
    """One issue block. `owner` = DATA (plant fixes) or CODE (we fix)."""
    col = {"BLOCKER": RED, "HIGH": RED, "MEDIUM": AMBER, "LOW": GREY,
           "RETRACTED": GREY, "FIXED": GREEN}[severity]
    par = doc.add_paragraph()
    r = par.add_run(f"{ident}  {title}")
    r.bold = True
    r.font.size = Pt(12)
    r.font.color.rgb = col
    par = doc.add_paragraph()
    r = par.add_run(f"{severity}   ·   owner: {owner}")
    r.bold = True
    r.font.size = Pt(9)
    r.font.color.rgb = col
    for label, text in (("What", what), ("Measured", number),
                        ("On the floor", floor), ("Fix", fix)):
        if not text:
            continue
        pp = doc.add_paragraph()
        pp.paragraph_format.left_indent = Pt(10)
        pp.paragraph_format.space_after = Pt(3)
        rr = pp.add_run(f"{label}: ")
        rr.bold = True
        rr.font.size = Pt(9.5)
        r2 = pp.add_run(text)
        r2.font.size = Pt(9.5)
    doc.add_paragraph()


# ══════════════════════════════════════════════════════════════════════════════════════
doc = Document()
for s in doc.styles:
    if s.name == "Normal":
        s.font.name = "Calibri"
        s.font.size = Pt(10.5)

# ---------------------------------------------------------------- title
t = doc.add_heading("CTP PCR Scheduler — Issue Register", 0)
p(doc, "JK Tyre CTP Chennai · June 2026 plan · 366,902 tyres · 34 SKUs", size=12, color=GREY)
p(doc, "Every number here was measured on this repo's own output. Nothing is asserted.",
  italic=True, size=9.5, color=GREY)
doc.add_paragraph()

# ---------------------------------------------------------------- verdict
h(doc, "Verdict", 1)
p(doc, "The scheduler RUNS. The schedule is NOT executable.", bold=True, size=13, color=RED)
doc.add_paragraph()
p(doc, "All 9 phases complete in ~70 s. 6,740 lots are created and 6,740 are placed. "
       "No machine exceeds 100%. Phase 5 reports infeas: 0 and aging_violations: 0.")
p(doc, "None of that means what it appears to mean.", bold=True)
doc.add_paragraph()
table(doc,
      ["What the run says", "What is actually true"],
      [["0 lots dropped", "True — but only because the calendar was allowed to grow. "
                          "Phase 5 spans 1,005 h against a 720 h horizon."],
       ["0 machines over 100%", "True against a 1,005 h span. Compressed into the real month "
                                "it is not feasible."],
       ["0 aging violations", "8,555 producer→consumer links are EXPIRED and 6,196 are "
                              "physically impossible (consumer starts before producer finishes)."],
       ["366,902 tyres planned", "Only 242,211 (66%) are cured inside the horizon. "
                                 "124,691 tyres do not get made in June."],
       ["329,069 green tyres built", "88% of them are older than their 24 h shelf life when "
                                     "they reach the press."]])

p(doc, "The three zeros are artefacts of the checks pointing at the wrong denominator, "
       "the wrong shelf life, and the wrong phase.", bold=True)
doc.add_page_break()

# ---------------------------------------------------------------- how to read
h(doc, "How to read this register", 1)
bullets(doc, [
    "OWNER: DATA  — the plant must fix a master file. No code change will help.",
    "OWNER: CODE  — we must fix the scheduler. The data is fine.",
    "Severity BLOCKER means the schedule is wrong in a way that costs money on the floor.",
    "RETRACTED entries are claims I made that turned out to be FALSE. They are kept on "
    "purpose — a register that hides its own errors cannot be trusted.",
])
doc.add_paragraph()
p(doc, "A note on how these were found", bold=True)
p(doc, "Three independent expert agents audited the code and the schedule. In an earlier round "
       "I briefed them with my own unverified claims presented as fact — and they echoed them "
       "straight back with confident justifications, one costing a phantom defect at "
       "“~30 tonnes of compound”. Two of those claims were wrong. This round they were "
       "told to derive everything themselves and to contradict me. They did — including finding "
       "bugs in my own fixes (C1, C2 below).", size=9.5, color=GREY)
doc.add_page_break()

# ══════════════════════════════════════════════════ BLOCKERS
h(doc, "Part 1 — Blockers", 1)
p(doc, "Fix these three and the majority of the damage goes away.", italic=True, color=GREY)
doc.add_paragraph()

issue(doc, "B0", "THE 34% LATENESS — root cause found, and it was NOT what I guessed",
      "FIXED", "CODE",
      "I blamed phase 4's CPM (EST > LFT). I was WRONG. The auditor proved the real culprit is "
      "`resync_short_life_components()` (phase5:2055-2148) — a v6 pass, not a CTP deviation. "
      "It pulls short-shelf-life components toward consumption so they do not expire. Good "
      "intent, two fatal defects: (a) it is a ONE-WAY LATE-ONLY RATCHET — line 2110, “only ever "
      "move LATER” — with no counterbalancing pass; (b) it aims each lot at a POOLED QUANTILE "
      "of the item's consumers, never at successors[lot], the consumers that lot ACTUALLY "
      "feeds. With cap strip's consumers spanning 1 Jun → 5 Jul, producer lot #136 gets aimed "
      "at a consumer in JULY.",
      "Measured three ways.  v6 as-shipped: 34.2% late, Cap Strip 136/136, last finish 12 Jul, "
      "2,688 impossible edges.  Fixed + LFT brake: 28.8%, 47/136, 6 Jul, 2,688 impossible.  "
      "DISABLED: 14.3% late, Cap Strip 2/136, 5 Jul, 62 impossible edges.  The pass buys 2.2 "
      "PERCENTAGE POINTS of expiry and pays with 2,626 PHYSICALLY IMPOSSIBLE edges — a consumer "
      "starting before its producer finishes. That is not a trade. It is a bug wearing a "
      "justification.",
      "The dispatcher had already placed CAP 66 - CAPSTRIP_L0001 correctly at 1 Jun 05:17. "
      "This pass shoved it to 5 Jun, and kept shoving — the slitter finished on 12 JULY for a "
      "JUNE plan while sitting HALF IDLE. The cutters and extruders idle 16–32 h between lots "
      "while material needed on 1 June is made on 13 June.",
      "FIXED — disabled behind `enable_short_life_resync: false` in config.yaml (the fixed "
      "version with the LFT brake is kept in the code and runs if you re-enable it). "
      "Result: impossible edges 2,688 → 60. Late (fair metric) 18.7% → 12.0%.")

issue(doc, "B0b", "`CAP 66-MOTHERROLL` had NO aging row → phase 5 gave it a 365-DAY shelf life",
      "FIXED", "CODE",
      "phase5:886 — DEFAULT_MAX_AGE_H = 365 * 24. An item MISSING from the aging master "
      "silently becomes IMMORTAL. This is the present-but-blank trap from our own MEMORY.md, "
      "one level worse: an ABSENT ROW.",
      "phase 2 gave the same item 72 h (via the config fallback). phase 5 gave it 8,760 h. "
      "The two phases disagreed about ONE ITEM by 121×. The 8,760 h then DISABLED the only "
      "brake in the resync ratchet (phase5:2100, `_pred_cap = predecessor_finish + "
      "predecessor_max_age`). 1,376 other lots WERE held back by that guard. Cap strip never "
      "was — so it smeared 500 h.",
      "This is why cap strip alone escaped every safety net.",
      "FIXED — `Capstrip Mother Roll` added to aging_fallback_by_itemtype (72 h — NOT a "
      "plant-confirmed number; ASK THEM). And phase 5 now REPORTS every item with no aging row. "
      "It found 26 more, all BEAD BUNDLE, all currently immortal.")

issue(doc, "B1", "Phase 6 re-times curing AFTER phase 5 has already built the green tyres — "
                 "and nothing re-ages them", "BLOCKER", "CODE",
      "Phase 5 places every green tyre against the ORIGINAL curing dates in plan.csv. "
      "Phase 6 then MOVES the presses. Nobody re-checks the green tyre against the revised "
      "press time. Phase 5's target was honest when it was set; phase 6 invalidated it and "
      "told no one.",
      "Phase 6 pushes 2,612 curing blocks past 30 June, out to 29 JULY. The median SKU's first "
      "cure slips 45.6 h; the worst slips 559 h. Median green-tyre age at the press: 216.8 h "
      "(9.0 days) against a 24 h shelf life. Peak green-tyre WIP: 85,238 tyres = 13.5 days of "
      "cover against a 1-day limit. There is nowhere at CTP to physically put 85,000 green tyres.",
      "322,232 of 366,902 tyres (88%) would be cured from green tyres that are already scrap by "
      "the plant's own aging table. The TBMs build 10,000–13,000/day from 3 June while the "
      "presses cure 3,600–7,000/day — building outruns curing by 2–3× for three weeks.",
      "Make curing a CONSTRAINT INSIDE placement, not a post-hoc revision. If the kit is late, "
      "the press block must move AND the green tyre must move with it. Re-run the aging check "
      "after every re-time.")

issue(doc, "B2", "Green-tyre shelf life is hard-coded to 72 h — the plant's table says 24 h",
      "BLOCKER", "CODE",
      "phase5_forward_placement_v2.py:896 — AGE_OVERRIDE_H = {\"GREEN TYRES\": (0.0, 72.0)}. "
      "It overrides the aging master. The comment at line 62 says “48h max_aging” — a "
      "THIRD number. Three different green-tyre shelf lives in one file, and none of them is 24.",
      "The plant's own table (aging_table_pcr.png) is unambiguous: GREEN_TYRE min 15 min, "
      "max 1 DAY. The override legalises 3× that, and drops the 15-minute minimum rest to zero.",
      "A green tyre older than a day is scrap. This override is what allows the scheduler to "
      "believe the 9-day-old green tyres in B1 are acceptable.",
      "Delete the override. Read 24 h / 15 min from aging_master.csv, where adapt_inputs.py has "
      "already written the plant's real values.")

issue(doc, "B3", "MASTER MIXING is skipped entirely — the plant's four Banburys get no work order",
      "BLOCKER", "CODE",
      "phase2_lot_sizing.py:1005 — a ported v6 assumption: “MASTER COMPOUND is treated as "
      "always available — never produced”. So phase 2 creates ZERO lots for it.",
      "3,608,766 kg of NET master-compound demand after netting. 0 lots. 4 master mixers "
      "(F270 M, F440 M, K430-1 M, K430-2 M) receive no work for the entire month. The routing "
      "carries 6,972 fully-populated MASTER MIXING rows. Opening WIP is 2,726,048 kg — only "
      "75% cover, an 882,718 kg hole. And it is not a capacity problem: the work is 663 h "
      "across 4 mixers = 166 h each = 23% utilisation. The mixers can absorb it comfortably.",
      "The compounding room's four largest assets have no work order. The two final mixers are "
      "charged from a master batch that nobody makes. The 4 h master→final rest is absent from "
      "the model entirely.",
      "Remove the skip. It is cheap. Also restores the master→final minimum rest.")

doc.add_page_break()

# ══════════════════════════════════════════════════ MY OWN BUGS
h(doc, "Part 2 — Bugs in my own fixes (found by audit)", 1)
p(doc, "I introduced these while fixing v6. The auditors caught them. They are the most "
       "important entries in this document, because a wrong fix is worse than no fix — it "
       "carries a comment explaining why it is right.", italic=True, color=GREY)
doc.add_paragraph()

issue(doc, "C1", "My phase1c cascade AVERAGED the grand_parent branches instead of SUMMING them "
                 "— re-introducing the exact bug my own deviation #4 exists to fix",
      "FIXED", "CODE",
      "phase1c_mrp_netting.py — I wrote mean(child_quantity / Parent_qty) over every BOM ROW. "
      "That silently AVERAGES the grand_parent branches (belt-ply-1 and belt-ply-2) instead of "
      "summing them. It is right only when a (parent, child) pair has ONE row per SKU. It is "
      "WRONG whenever the same edge appears k times inside ONE SKU.",
      "97 of 4,534 pairs carried a wrong weight, error up to 2.93×, injecting +102,356 units of "
      "phantom net demand (MASTER COMPOUND +88 t, FINAL COMPOUND +14 t). THE ORACLE that settles "
      "it is the pipeline's own gross demand: gross(B186)/gross(CWBHTCP100) = 1.780061. "
      "My weight: 0.920672 (WRONG). Correct: 1.779967 (matches).",
      "The Banburys would be told to mix ~88 tonnes of compound that is already sitting in "
      "opening WIP.",
      "FIXED: sum within a SKU, then average across SKUs. The “ratio varies >5%” WARN "
      "dropped from 99 pairs to 4. A cascade weight MUST reproduce the gross demand ratio — "
      "that is the invariant, and it is now asserted.")

issue(doc, "C2", "My “DEMAND REGRESSION GATE” is hollow — it cannot catch the things it "
                 "claims to guard", "HIGH", "CODE",
      "The gate reads per_sku (the per-tyre RATE TABLE from Stage 1). It NEVER touches `demand` "
      "— the DataFrame it prints, writes, and hands to phase 1c. It also derives its own SKU set "
      "from its own output, and re-implements the code's NaN→0 coercion on both sides.",
      "Proved three ways by the auditor, each with the gate still printing a clean pass and "
      "returning 0:  (a) halve every curing block's Qty → demand is 50% wrong → gate says "
      "“1,960/1,960 match”;  (b) break one SKU's MG so 59,730 demand rows vanish "
      "(14.7% of the plan) → gate says “1,905/1,905 match”;  (c) BLANK the "
      "child_quantity on CAP 66 - CAPSTRIP → 15,935,634 metres (86% of all metre demand) "
      "silently become ZERO → gate STILL passes.",
      "This is the present-but-blank NaN trap from our own MEMORY.md — still open, INSIDE the "
      "gate that was written to catch it. Every downstream phase runs on the corrupt demand.",
      "NOT YET FIXED. The gate must validate the DEMAND dataframe, derive its SKU set from the "
      "PLAN (not from its own output), and must NOT coerce NaN→0 on the expected side. The BOM "
      "master identity check must also GATE (it currently only prints).")

doc.add_page_break()

# ══════════════════════════════════════════════════ CODE
h(doc, "Part 3 — Scheduler problems (owner: CODE)", 1)

issue(doc, "S1", "No post-placement aging validation — phase 5 uses aging as a TARGET, never as "
                 "a CHECK", "HIGH", "CODE",
      "Phase 5 aims a lot at its aging window and then, when machine contention pushes the "
      "consumer later, NOTHING re-validates the gap. There is no post-placement audit anywhere.",
      "Re-walking all 21,791 DAG edges on the PLACED schedule: 8,555 edges (39.3%) are EXPIRED "
      "and 6,291 (28.9%) are TOO FRESH — of which 6,196 have a NEGATIVE GAP, i.e. the consumer "
      "starts before the producer finishes. Phase 4 reports 221. Phase 5 reports 0. "
      "Worst: Capstrip Mother Roll 100% expired (median 434 h against a 72 h limit); "
      "CALANDARED ROLL 72.6%; FINAL COMPOUND 60.7% (1,549 edges); Ply 54.1%; Steel Belt 45.6%.",
      "2,270 producer lots expire on the rack, including 264 FINAL COMPOUND lots (1,906,445 kg). "
      "Cap strip is slit, on average, 335 hours AFTER the tyre it belongs to was built — that is "
      "not an aging violation, it is a causality violation.",
      "Add a hard gate: after placement, re-walk every DAG edge and FAIL the run on any negative "
      "gap. Report expiries by item type.")

issue(doc, "S2", "The horizon is not enforced — “0 dropped” is bought by growing the "
                 "calendar", "HIGH", "CODE",
      "Nothing stops a lot being placed past the plan's end. The schedule simply expands until "
      "everything fits.",
      "Plan horizon: 720 h (1 Jun 07:00 → 1 Jul 07:00). Phase 5 span: 1,005 h (to 12 July). "
      "Phase 6 curing: 1,406 h (to 29 JULY). Only 242,211 of 366,902 tyres (66%) are cured "
      "inside the horizon.",
      "You are 124,691 tyres short of the month and the scheduler does not say so. "
      "“Placed: 6,740/6,740” is technically true and completely misleading.",
      "Hard-stop at the horizon. Report the unplaceable remainder as a first-class number.")

issue(doc, "S3", "Cap strip is two weeks late on half-idle machines — a placement failure, not "
                 "a capacity failure", "HIGH", "CODE",
      "The 136 cap-strip lots total 850.8 h across two slitters = 425 h/machine against 720 h "
      "= 59% load. The machines are HALF IDLE and the material is still late.",
      "136 of 136 lots late even against their LAST need (median +347 h ≈ 14.5 days), finishing "
      "12 July. 3,592 negative-gap edges (99.8% of cap strip's edges). The 10 mother-roll lots "
      "are calendered ON TIME and then sit 434 h before the slitter touches them.",
      "Building stops on Day 1 once the 3,005 m of cap-strip WIP runs out. Between 1 and 4 June "
      "the schedule builds 31,591 green tyres with no cap strip on site. The slitter operator "
      "sits with an empty queue while Building screams for capstrip.",
      "Debug the dispatch order. Something is GATING the slitter, not feeding it.")

issue(doc, "S2b", "My deviation #8 (orphans_FORCED) is now force-placing PHANTOM WORK",
      "HIGH", "CODE",
      "I added #8 to stop v6 silently deleting cap-strip lots that phase 3's F1 aging filter "
      "had orphaned. That rationale WAS true when I wrote it. It is NOT true now.",
      "Measured today: F1 severs only 301 edges (block-alignment skips 456,743 — 1,500× more), "
      "and there are ZERO cap-strip orphans. But 411 of the 444 forced orphans (92.6%) serve "
      "ONLY the 3 excluded SKUs. That is 283.5 machine-hours of belt-cutter, ply-cutter, "
      "calender and extruder time burned making tread, ply, belt, sidewall, liner and bead apex "
      "for 33,706 tyres that are NEVER BUILT.",
      "The plant makes components for tyres that do not exist, on machines that are needed "
      "elsewhere.",
      "The fix is not to revert #8 — a lot with real demand must never be silently deleted. "
      "The fix is that a lot serving ONLY excluded SKUs should not be created in the first "
      "place. That belongs in phase 2, not phase 5.")

issue(doc, "S2c", "RESPECT_LFT = False — 41.8% of lots finish after their deadline and it still "
                  "reports zero violations", "HIGH", "CODE",
      "phase5:45. Phase 5 never treats the CPM's LFT as a constraint.",
      "2,818 lots (41.8%) finish after their LFT. Phase 5 prints aging_violations: 0. Phase 4 "
      "separately reports 221 EXPIRED. The two contradict each other and NEITHER surfaces as a "
      "failure.",
      "The deadline the whole CPM exists to compute is then ignored.",
      "Either respect it, or stop computing it. Do not do both.")

issue(doc, "S2d", "The MHE sub-lot model is entirely inert — silently", "MEDIUM", "CODE",
      "phase2's MHE model splits a lot into cart-sized sub-lots. It is keyed on MPQ's "
      "`Maximum Run Qty` column — which CTP's MPQ file does not have (correctly: CTP has no "
      "max MPQ).",
      "mpq_max = None for every item type → mhe_total == 1 for all 6,740 lots → the MHE "
      "sub-lot model (phase2:646-671) and phase 5's pooled-MHE “first drum ready” model "
      "(:1066-1069) are COMPLETELY DISABLED. Nothing warns.",
      "Two whole tuning mechanisms are dead and the run looks healthy.",
      "Either implement an MHE capacity from the plant, or delete the model and say so.")

issue(doc, "S4", "utilisation_% is busy/SPAN, not busy/HORIZON", "MEDIUM", "CODE",
      "phase5_machine_utilization_updated.csv divides busy hours by the machine's own span — "
      "which for a busy machine equals its busy time, so it divides by itself.",
      "TBM 3407 shows utilisation_% = 100.0 while its true load is 674.7/720 = 93.7%. "
      "The column is meaningless for 28 of 28 machines.",
      "Nobody can see the real load.",
      "Change the denominator to the horizon.")

issue(doc, "S5", "No TBM load balancing — 3.4× spread while green tyres run 62% late",
      "MEDIUM", "CODE",
      "Eleven identical building machines carry wildly different loads and nothing rebalances "
      "them.",
      "TBM 3407 at 93.7%, 3408 at 93.4%, 3406 at 93.4% — but TBM 3409 at 27.7%. "
      "475 idle TBM-hours sit on 3409. (Partly a routing eligibility DATA problem — see D6.)",
      "Green tyres run 62% late while a building machine sits at a quarter load.",
      "Balance across eligible TBMs.")

issue(doc, "S6", "No campaigning, and no Banbury changeover model", "MEDIUM", "CODE",
      "campaign_id is EMPTY on all 6,740 lots. The changeover matrix contains 22 machines and "
      "NOT ONE is a mixer, so the mixers fall back to a flat MIXING_CHANGEOVER_MIN = 2 minutes.",
      "F270 runs 38 distinct compounds with 200 compound changes at a 2-minute median gap. "
      "The Quintoplex (tread) takes 212 changeovers where the matrix runs to 60 min.",
      "A Banbury final mixer needs sweep/purge between compound families — 10–30 min, often a "
      "discarded purge batch. See D2 for the halobutyl case, which is far worse.",
      "Implement campaigns. Add a family-based mixer changeover rule.")

issue(doc, "S7", "The wave-balance pass is dead code, and is one-sided", "LOW", "CODE",
      "phase1_5:142 tests only t > cap. An UNDERLOADED wave can never be rebalanced.",
      "10 waves, average 36,690, cap = 1.20 × avg = 44,028, max wave = 41,014 → 0 waves "
      "overloaded, 0 splits, 0 passes executed. The real imbalance is on the underload side: "
      "W10 = 28,019 = 76% of average. Spread 1.46×.",
      "Harmless today. The pass simply does nothing.",
      "Make the test two-sided, or delete the pass and say so.")

issue(doc, "S8", "The per-tyre summary loops (“KG”, “MM”, “NOS”) — "
                 "CTP has ZERO MM items", "LOW", "CODE",
      "phase1b:559. The M family — 18,546,027 units, 50.55 m/tyre, the LARGEST demand family — "
      "is never printed per-tyre. The phase prints “MM per tyre: 0.00” instead.",
      "In the C2 attack, metre demand collapsed 86% and this summary still read "
      "“KG 22.38 / MM 0.00 / NOS 8.53”.",
      "The one summary a human actually reads cannot show a metre regression.",
      "Loop over the UOMs actually present.")

doc.add_page_break()

# ══════════════════════════════════════════════════ DATA
h(doc, "Part 4 — Data problems (owner: PLANT)", 1)
p(doc, "No code change will fix these. The master files must be corrected.",
  italic=True, color=GREY)
doc.add_paragraph()

issue(doc, "D1", "GT 1482 UHL and GT 2568 HT2 have NO GT BUILDING row in the routing",
      "BLOCKER", "DATA",
      "This is not a missing cycle time — it is a MISSING OPERATION. The green tyre for these "
      "SKUs cannot be built at all.",
      "593 curing blocks, 33,706 tyres, 7 presses. Both are in the BOM correctly "
      "(1 NOS, Green Tyres, zero rows: 0). Only the routing is short. GT 2568 HT2 already has "
      "its machine (“3409”) — it needs ONE NUMBER.",
      "These tyres are cured from nothing. This is the DECLARED HOLE — it is printed on every "
      "run and is the first sheet of CTP_SCHEDULER_REPORT.xlsx.",
      "Add proc_time / proc_time_UOM / machines to the routing. Peer green tyres run 39.5–82 SEC "
      "(median 65). DO NOT let us invent these.")

issue(doc, "D2", "No Banbury/mixer line in the changeover matrix — including the halobutyl "
                 "clean-out", "BLOCKER", "DATA",
      "The changeover matrix covers 22 machines and NOT ONE is a mixer. So compound changeover "
      "on the Banburys cannot be modelled at all.",
      "F270 sequences B616M → IL3 (halobutyl inner liner) with a 2.0-MINUTE gap, and IL5 → PCRT2 "
      "(tread) with a 2.0-minute gap. 30 transitions in and out of halobutyl on F270 with no "
      "clean-out.",
      "Butyl carryover into an NR/SBR tread or belt-coat compound is a CURE POISON — under-cure, "
      "porosity, belt-edge separation, sidewall blisters. Real plants run halobutyl on a "
      "dedicated line or force a full chamber clean plus sweep batches. This schedule does "
      "neither. This is the single entry here that could cost a month of production.",
      "Provide mixer changeover times, including the halobutyl clean-out rule.")

issue(doc, "D3", "No compound-family (silica / carbon black) flag anywhere", "HIGH", "DATA",
      "buffer_master.csv KNOWS silica exists — it carries “Master compound Silica (24 h)” "
      "and “Final Compound Silica (16 h)” rows. But no routing or itemtype field says "
      "which compound is which.",
      "CTP is the silica plant. The aging table's own footnote says “silica tread 1 day / "
      "carbon tread 3 days” — a 3× difference we cannot apply, because nothing tells us "
      "which tread is which.",
      "Cannot model silanization passes, dedicated mixers, or Tamil-Nadu-summer shelf-life "
      "compression. Tread is left at 3 days for everything.",
      "Add a silica/CB flag to the itemtype or routing master.")

issue(doc, "D4", "MPQ holds the TEXT “3 Batches ” in a numeric field", "HIGH", "DATA",
      "MOQ (3).xlsx gives Minimum Run Qty as the string “3 Batches ” (with a trailing "
      "space) for MASTER and FINAL COMPOUND, with UOM = KG. float(\"3 Batches \") raises, is "
      "caught, and the floor becomes None.",
      "The MPQ floor for the two highest-volume compound types SILENTLY VANISHES. No warning. "
      "Also: CALANDARED ROLL has NO MPQ at all — the file's labels are “Calendar Roll "
      "(Spool)” / “(Dipped Cord)”, which match no ItemType. So the 4-Roll "
      "Calender has no minimum run length: the scheduler is free to plan a 3-metre run. "
      "And Ply = 217.39 NOS with Fraction Allowed = NO is nonsense as written.",
      "Undersized mixer lots and a changeover explosion on the two biggest item types.",
      "Give us kg-per-batch. Fix the CALANDARED ROLL label. Fix the Ply value.")

issue(doc, "D5", "Four real machines have no routing operation at all", "MEDIUM", "DATA",
      "The plant's machine list carries them; the routing does not.",
      "1102 Edge gum calender · 2001 Bias cutter (makes chafer) · 2501/2502 Chafer doubling. "
      "Consequence: the chafer chain runs only its MIDDLE step, which is why chafer slitters "
      "2401/2402 sit at 9% utilisation. Separately, EDGE GUM is routed to machine 601 — the Cap "
      "Ply Cutter — instead of 1102, so 601 is double-booked while 1102 carries zero load.",
      "Three machines idle; one double-booked; the chafer chain is incomplete.",
      "Add the missing routing operations. Confirm whether EDGE GUM belongs on 601 or 1102.")

issue(doc, "D6", "Routing TBM eligibility is uneven and restrictive", "MEDIUM", "DATA",
      "The routing restricts which green tyre may be built on which TBM, and the restriction is "
      "lopsided.",
      "TBM 3406 appears in only 23 routing rows yet carries 198 lots at 93%. 3402 appears in "
      "101. Five SKUs are locked to exactly ONE TBM. This forces the 3.4× imbalance in S5.",
      "Green tyres run late while TBM 3409 sits at 27.7%.",
      "Confirm the real eligibility. If a TBM can build a size, say so.")

issue(doc, "D7", "Six phantom press IDs in the routing", "MEDIUM", "DATA",
      "The plant has 86 curing presses. The routing lists 92.",
      "Phantom: 4812, 4813, 4816, 4837, 4838, 5206.",
      "Harmless TODAY only because curing is pinned to the plan. On any non-pinned operation, "
      "phantom machine IDs = phantom capacity.",
      "Remove them, or tell us they are real.")

issue(doc, "D8", "No mould-change time; no press OEE or PM windows", "MEDIUM", "DATA",
      "The curing plan allows 0 minutes for a mould change and assumes 100% press availability.",
      "56 SKU transitions across 86 presses, all placed back-to-back at 0 min. At 2–4 h per PCR "
      "mould change that is 5–9 press-days of unmodelled downtime. Press 4604 sits at 719.8 of "
      "720 h — no bladder change, no cleaning, no PM. At a realistic PCR press OEE of 82–85% "
      "the fleet is short 15,000–27,000 tyres.",
      "The incoming curing plan is itself ~10–24% over what 86 dual-cavity presses actually "
      "deliver.",
      "Provide mould-change time and a realistic press OEE.")

issue(doc, "D9", "Ply cutter changeover is all-zero in the matrix", "LOW", "DATA",
      "Ply Cutter PCR (23,104 rows) and Fisher Cutter PCR (23,716 rows) are entirely ZERO in the "
      "changeover master.",
      "710 item changes on 1103/1104 at zero cost.",
      "Free changeovers that do not exist on the floor.",
      "Provide real values.")

doc.add_page_break()

# ══════════════════════════════════════════════════ RETRACTED
h(doc, "Part 5 — RETRACTED claims (I was wrong)", 1)
p(doc, "These were reported as defects and are NOT. They are kept so nobody re-raises them, "
       "and so the register can be trusted.", italic=True, color=GREY)
doc.add_paragraph()

issue(doc, "R1", "“Duplicate BOM lines double-count demand”", "RETRACTED", "—",
      "Rows differing only by grand_parent are LEGITIMATE — they say WHICH component consumes "
      "each slice of a shared material (belt-ply-1 vs belt-ply-2). They must be SUMMED.",
      "The BOM's own identity — Parent_qty(X) == SUM(child_quantity into X) — holds "
      "10,755/10,755 when summed and is VIOLATED 1,292 times by v6's first-row rule.",
      "", "The bug was in the SCHEDULER, not the BOM. Fixed as deviation #4.")

issue(doc, "R2", "“9 SKUs / 31,192 tyres are told to extrude a tread with ZERO compound”",
      "RETRACTED", "—",
      "WRONG. The BOM lists EVERY compound OPTION a component could take; each SKU consumes "
      "exactly ONE and zeroes the rest. TRD 2776 RAN AT → T2200 = 5.376 KG (the real compound), "
      "while T15 / B815 / T435M = 0 (unused alternatives). The zeros cascade consistently.",
      "PROVED BY MASS: a 1-compound tread carries 1.858 kg/m (92 treads); a 4-compound tread "
      "1.726; a 5-compound tread 1.860. Fleet median 1.779. THEY ARE THE SAME. The single "
      "compound carries the full mass. Nothing is missing.",
      "",
      "No action. THE BOM IS SOUND. I fed this false claim to two expert agents as established "
      "context and both echoed it back — one costed the phantom at “~30 tonnes of "
      "compound”. Feed an expert your own false premise and it returns wearing a lab coat.")

issue(doc, "R3", "“1 SKU has only one steel belt ply”", "RETRACTED", "—",
      "True in the master, but that SKU (1325221715100SBRU0) is NOT in the curing plan.",
      "All 34 planned SKUs carry exactly 2.000 steel belts, 2.000 beads and 2.000 bead apexes.",
      "", "Irrelevant to this run. (Note: do NOT assert Ply == 2 — 96 of 228 SKUs are "
          "legitimately 1-ply. The correct assertion is ply ∈ {1,2}.)")

doc.add_page_break()

# ══════════════════════════════════════════════════ WHAT IS CORRECT
h(doc, "Part 6 — Verified CORRECT", 1)
p(doc, "Honest credit. These were attacked and held.", italic=True, color=GREY)
doc.add_paragraph()
bullets(doc, [
    "Physical invariants are EXACT: Green Tyres 1.000/tyre, Steel Belt 2.000, Bead Bundle "
    "2.000, Bead Apex 2.000 — on all 34 planned SKUs.",
    "Wave builder is byte-identical to v6 and clean: 6,975 blocks → 10 waves, every block in "
    "exactly ONE wave, ZERO blocks outside their wave's window.",
    "The placement engine is mechanically sound: 6,740 lots placed, ZERO double-bookings across "
    "all 28 machines and all 86 presses, lots correctly capped at 8 h.",
    "Deviation #4 (SUM the BOM rows) is real, and its gate DOES catch the regression it names: "
    "restoring v6's first-row dedup makes phase 1b fail loudly (1,762/1,960, exit 1).",
    "Deviation #9's DIAGNOSIS of v6 checks out: v6 built 39,717 edges from 4,534 real pairs "
    "(8.8× inflation) and used a per-tyre quantity as a per-parent-unit ratio. The dedup and "
    "the / Parent_qty are both right. (The aggregation function was not — see C1.)",
    "The cap-strip slit chain now closes exactly: gross_ratio == net_ratio == 0.006475 == "
    "1/154.443.",
    "No negative net demand anywhere. No item netted beyond its own WIP without a parent that "
    "explains it (all 259 such items traced).",
    "The BOM is SOUND — see Part 5.",
])

doc.add_page_break()

# ══════════════════════════════════════════════════ ORDER
h(doc, "Part 7 — What to do, in order", 1)
table(doc,
      ["#", "Do this", "Owner", "Why first"],
      [["1", "B1 — make curing a constraint inside placement, and re-age after any re-time",
        "CODE", "It alone causes 88% of the scrap"],
       ["2", "B2 — delete the 72 h green-tyre override; use the plant's 24 h",
        "CODE", "One line. It legalises the scrap in B1"],
       ["3", "B3 — stop skipping MASTER MIXING",
        "CODE", "4 machines get their work back. 23% util — it fits easily"],
       ["4", "C2 — make the demand gate actually guard the demand",
        "CODE", "Today it passes while 86% of metre demand silently becomes zero"],
       ["5", "S1 — add a post-placement aging gate",
        "CODE", "So the next regression cannot hide"],
       ["6", "S2 — enforce the horizon and report the shortfall",
        "CODE", "You are 124,691 tyres short and the run says 'placed 6,740/6,740'"],
       ["7", "D1 — fill 5 routing cells",
        "PLANT", "33,706 tyres come back. GT 2568 HT2 needs ONE number"],
       ["8", "D2 — give us mixer changeover, incl. halobutyl clean-out",
        "PLANT", "Cure poisoning is the one item here that can cost a month"]])

doc.save(OUT)
print(f"\n  WROTE  {OUT}\n")
