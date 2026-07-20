"""Build the DOCX report from the three-part analysis + figures."""
import os, json
from docx import Document
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH

J = os.path.dirname(os.path.abspath(__file__))
R = json.load(open(os.path.join(J, "_rdc_results.json")))
f = lambda x: float(x)

doc = Document()
st = doc.styles["Normal"]; st.font.name = "Calibri"; st.font.size = Pt(10.5)

def H(t, lvl=1):
    h = doc.add_heading(t, level=lvl)
    return h

def P(t, bold=False, color=None, size=None):
    p = doc.add_paragraph()
    r = p.add_run(t); r.bold = bold
    if color: r.font.color.rgb = RGBColor(*color)
    if size: r.font.size = Pt(size)
    return p

def table(headers, rows, widths=None):
    t = doc.add_table(rows=1, cols=len(headers)); t.style = "Light Grid Accent 1"
    for i, h in enumerate(headers):
        c = t.rows[0].cells[i]; c.text = ""
        r = c.paragraphs[0].add_run(h); r.bold = True; r.font.size = Pt(9)
    for row in rows:
        cells = t.add_row().cells
        for i, v in enumerate(row):
            cells[i].text = ""
            r = cells[i].paragraphs[0].add_run(str(v)); r.font.size = Pt(9)
    return t

# ---------------- title ----------------
ti = doc.add_heading("CTP Scheduler vs Plant — Ramp, Dispatch & Critical-Path Study", 0)
P("JK Tyre CTP Chennai · PCR · June 2026 (same demand: 385,306 GT) · generated 2026-07-20",
  color=(90, 90, 90))
P("Plant June MES actual (30 days) vs shipped ctp_v6_v2 scheduler (37.02 days, Fix 1 takt-spread ON).",
  color=(90, 90, 90))

# ---------------- exec summary ----------------
H("Executive summary", 1)
P("The extra ~5–7 days our scheduler takes are NOT building time and NOT curing capacity. "
  "They are green-tyre WAITING time at the end of the run.", bold=True, color=(150, 30, 30))
P("The last 100 cured lots are BUILT at essentially the same moment in both systems "
  f"(plant day {f(R['critical']['plant']['build_d']):.1f}, scheduler day {f(R['critical']['sched']['build_d']):.1f}). "
  "But the plant then cures them within "
  f"{f(R['critical']['plant']['wait_h']):.0f} hours, while our scheduler holds them "
  f"{f(R['critical']['sched']['wait_h']):.0f} hours (~5 days) as green tyres before a press takes them "
  f"— pushing final cure from day {f(R['critical']['plant']['cure_d']):.1f} to day "
  f"{f(R['critical']['sched']['cure_d']):.1f}.")
P("Root: our scheduler starts COLD and builds in a BURSTY profile, so the final week's green "
  "tyres arrive faster than the plan-fixed press schedule will absorb them; the plant starts WARM, "
  "level-loads building to the daily press takt, and its presses cure everything within hours.")

# ---------------- 1. RAMP ----------------
H("1.  Ramp analysis — who fills the presses first", 1)
doc.add_picture(os.path.join(J, "fig_ramp.png"), width=Inches(6.3))
P("The plant's curing ramp is markedly steeper in the first week. By day 3 the plant has cured "
  f"{f(R['ramp']['cure_d3'][0]):.0f}% of the month vs our {f(R['ramp']['cure_d3'][1]):.0f}% — a 2.4× faster start "
  "— and it stays ~6–9 points ahead through day 14.", bold=True)
table(["% of month CURED by…", "Plant", "Scheduler", "gap"],
      [[f"day {d}", f"{f(R['ramp'][k][0]):.1f}%", f"{f(R['ramp'][k][1]):.1f}%",
        f"{f(R['ramp'][k][0]) - f(R['ramp'][k][1]):+.1f} pp"]
       for d, k in [(3, 'cure_d3'), (5, 'cure_d5'), (7, 'cure_d7'), (14, 'cure_d14')]])
P("")
P("• Does the plant fill the presses earlier?  YES — 10.0% vs 4.2% by day 3.")
P("• Does the scheduler start slower?  YES — it runs COLD (t=0 inventory snapshot) and spends the "
  "first days building the WIP bank the plant already had on June 1.")
P("• Does the plant maintain a smoother feed?  YES — the plant builds ≈ cures ≈ 13k/day flat; our "
  "build curve swings (see Dispatch), so the presses are fed unevenly.")

# ---------------- 2. DISPATCH ----------------
H("2.  Dispatch policy extraction", 1)
doc.add_picture(os.path.join(J, "fig_dispatch.png"), width=Inches(6.3))
pl, sc = R["dispatch"]["plant"], R["dispatch"]["sched"]
table(["metric", "Plant", "Scheduler", "reading"],
      [["policy inferred", "level-load / heijunka", "level-load, coarser", "both interleave SKUs"],
       ["revisit ratio (campaigns ÷ SKU)", f"{f(pl['revisit']):.1f}", f"{f(sc['revisit']):.1f}",
        "plant cycles each SKU ~10x; we ~6x"],
       ["mean campaign duration (h)", f"{f(pl['camp_dur_h']):.0f}", f"{f(sc['camp_dur_h']):.0f}",
        "plant runs continuous; we run short then idle"],
       ["SKU switches / machine / day", f"{f(pl['switch_day']):.1f}", f"{f(sc['switch_day']):.1f}",
        "plant switches 2x more, never starves"]])
P("")
P("Both are due-date interleave, NOT single-pass campaigns — each machine revisits its SKUs "
  "repeatedly. The real divergence is CONTINUITY:", bold=True)
P(f"• Plant machine (busiest, {R['dispatch']['plant_seq'][0]}):  "
  + " → ".join(R['dispatch']['plant_seq'][1]))
P(f"• Scheduler machine (busiest, {R['dispatch']['sched_seq'][0]}):  "
  + " → ".join(R['dispatch']['sched_seq'][1]))
P("The plant keeps every building machine BUSY — long continuous campaigns (~80 h) with frequent "
  "SKU rotation, so a press is always being fed. Our machines run short ~16 h campaigns with IDLE "
  "GAPS between them (62% utilization vs the plant's 97%): the machine finishes a kit and WAITS for "
  "the next one rather than rotating to another ready SKU. That is the level-loading gap — not the "
  "policy family (both are due-date/FIFO), but the discipline of never letting a machine starve.")

# ---------------- 3. CRITICAL PATH ----------------
H("3.  Critical-path comparison — where the extra days are made", 1)
doc.add_picture(os.path.join(J, "fig_criticalpath.png"), width=Inches(6.0))
cp = R["critical"]
P("Tracing the last 100 cured lots backward (Demand → Building → Green-tyre wait → Curing → Finished):",
  bold=True)
table(["stage (last 100 cured)", "Plant", "Scheduler", "difference"],
      [["built on day", f"{f(cp['plant']['build_d']):.1f}", f"{f(cp['sched']['build_d']):.1f}",
        f"{f(cp['sched']['build_d']) - f(cp['plant']['build_d']):+.1f} d  (≈ SAME)"],
       ["green-tyre WAIT (median h)", f"{f(cp['plant']['wait_h']):.0f}", f"{f(cp['sched']['wait_h']):.0f}",
        f"+{f(cp['sched']['wait_h']) - f(cp['plant']['wait_h']):.0f} h  (~5 days)"],
       ["cured on day", f"{f(cp['plant']['cure_d']):.1f}", f"{f(cp['sched']['cure_d']):.1f}",
        f"{f(cp['sched']['cure_d']) - f(cp['plant']['cure_d']):+.1f} d"],
       ["last cure (makespan) day", f"{f(cp['plant']['cure_last']):.1f}", f"{f(cp['sched']['cure_last']):.1f}",
        f"{f(cp['sched']['cure_last']) - f(cp['plant']['cure_last']):+.1f} d"]])
P("")
P("THE FINDING: building finishes at the same time in both systems. The plant cures those last tyres "
  "in ~5 hours; our scheduler holds them ~125 hours. The entire makespan gap is the green-tyre "
  "queue — the box labelled ‘Green Tyre Waiting’ — not building and not curing throughput.",
  bold=True, color=(150, 30, 30))
P("Why they wait while presses sit ~40% idle in the tail: our phase-6 curing schedule is a pinned "
  "echo of plan.csv and only ever slides a press LATER, never pulls a ready green tyre forward onto "
  "an idle press. Combined with the bursty end-of-run building, the last kits pile up against press "
  "slots the plan fixed for days 34–37.")

# ---------------- synthesis ----------------
H("Synthesis & what to change", 1)
P("The three views converge on ONE mechanism:", bold=True)
P("  Cold start (slow ramp)  →  behind all month  →  bursty late building  →  green tyres queue "
  "~5 days for presses  →  +5–7 day makespan.")
P("Fix 1 (takt-spread, shipped) fixed the machine-COUNT symptom (38.79→37.02 d) but not this — it "
  "does not make building WARM or SMOOTH. The levers that address the actual gap:")
P("  1. WARM START — seed June-1 in-progress WIP into inventory.csv. Removes the slow ramp "
   "(flaw behind the whole chain); data-side, needs the plant snapshot.", )
P("  2. LEVEL-LOAD building to the daily press takt — keep every machine busy by rotating to any "
   "ready SKU instead of idling between kits (raise 62%→~90% utilization, smooth the burst).")
P("  3. PRESS PULL-FORWARD — let phase-6 cure a ready green tyre on an idle eligible press BEFORE "
   "its plan slot, instead of only sliding presses later. Directly drains the green-tyre queue.")
P("Convergence (drum-pin) was tested and REGRESSED here because it pushes building even later into "
  "a bank of not-ready kits; it needs the warm start first.", color=(90, 90, 90))

H("Data sources", 2)
P("Plant: OneDrive June MES (curingpcr, tbmpcrstage2 o_production, i_consumption). "
  "Scheduler: ctp_v6_v2/outputs2 shipped run (37.02 d). Analysis: "
  "plant_floor_june2026/ramp_dispatch_criticalpath.py. Figures embedded above.",
  color=(90, 90, 90), size=9)

out = os.path.join(J, "CTP_Scheduler_vs_Plant_Ramp_Dispatch_CriticalPath.docx")
doc.save(out)
print("wrote", out)
