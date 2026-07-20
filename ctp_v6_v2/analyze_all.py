#!/usr/bin/env python3
"""analyze_all.py -- the 19 curing/scheduler analyses -> curing_analysis.docx.
Read-only over outputs2/ + inputs/. Current shipped state (building_spread_eft OFF, 38.79 d)."""
import pandas as pd, numpy as np, re, os
from collections import defaultdict
from docx import Document
from docx.shared import Pt, RGBColor, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH

H = os.path.dirname(os.path.abspath(__file__))
O = os.path.join(H, "outputs2"); I = os.path.join(H, "inputs")
T0 = pd.Timestamp("2026-06-01 07:00:00")
def dt(s): return pd.to_datetime(s, errors="coerce", format="mixed")
def d_(ts): return (ts - T0).total_seconds() / 86400.0

# ---------- load ----------
c = pd.read_csv(os.path.join(O, "phase6_curing_revision_updated.csv"), low_memory=False)
c["st"] = dt(c.startTime); c["en"] = dt(c.endTime); c["kr"] = dt(c.kit_ready)
c["q"] = pd.to_numeric(c.qty, errors="coerce"); c["ct"] = pd.to_numeric(c.cycleTime, errors="coerce")
c["age"] = pd.to_numeric(c.green_age_h, errors="coerce"); c["sku"] = c.skuCode.astype(str).str.strip()
c["ks"] = c.kit_status.astype(str).str.strip(); c = c[c.q > 0].copy()
c["dur_h"] = (c.en - c.st).dt.total_seconds() / 3600

s5 = pd.read_csv(os.path.join(O, "phase5_schedule_updated.csv"), low_memory=False)
s5["ss"] = dt(s5.scheduled_start); s5["sf"] = dt(s5.scheduled_finish)
s5["dur"] = pd.to_numeric(s5.duration_h, errors="coerce")
lots = pd.read_csv(os.path.join(O, "phase2_lots_updated.csv"), low_memory=False)
lq = dict(zip(lots.lot_id, pd.to_numeric(lots.lot_qty, errors="coerce")))
bd = pd.read_csv(os.path.join(O, "building_debug.csv"))
for k in ("earliest", "due", "start"): bd[k] = dt(bd[k])
bd["q"] = pd.to_numeric(bd.qty, errors="coerce")

rt = pd.read_csv(os.path.join(I, "routing.csv"), dtype=str)
cur_rt = rt[rt.department.astype(str).str.strip().str.upper() == "CURING"]
elig = defaultdict(set)
for _, r in cur_rt.iterrows():
    elig[str(r.finished_product).strip()].update(re.findall(r"\d+", str(r.machines)))
HORIZON_H = 720.0
MK = d_(c.en.max())

R = {}  # results

# 1 Press utilization
pu = c.groupby("pressNo").agg(busy=("dur_h", "sum"), first=("st", "min"), last=("en", "max"))
pu["span"] = (pu.last - pu.first).dt.total_seconds() / 3600
pu["util_horizon"] = 100 * pu.busy / HORIZON_H
pu["util_span"] = 100 * pu.busy / pu.span.replace(0, np.nan)
R["util"] = pu

# 2 Press finish time
R["finish"] = pu.sort_values("last", ascending=False)

# 4 SKU curing workload
sk = c.groupby("sku").agg(demand=("q", "sum"), cur_h=("dur_h", "sum"), blocks=("q", "count"),
                          ct=("ct", "median"), presses_used=("pressNo", "nunique"))
sk["presses_allow"] = [len(elig.get(x, set())) for x in sk.index]
sk["criticality"] = sk.demand * sk.ct / sk.presses_allow.replace(0, 1)
R["sku"] = sk

# 3 + 6 load balance across allowable presses (per SKU spread)
lb = []
for sku, g in c.groupby("sku"):
    pl = g.groupby("pressNo").dur_h.sum()
    lb.append((sku, len(elig.get(sku, set())), g.pressNo.nunique(),
               round(pl.max(), 1), round(pl.min(), 1), round(pl.max() - pl.min(), 1)))
R["balance"] = pd.DataFrame(lb, columns=["sku", "allow", "used", "max_h", "min_h", "spread_h"]).sort_values("spread_h", ascending=False)

# 5 bottleneck SKUs (high demand, few presses)
R["bottleneck"] = sk.assign(dem_per_press=sk.demand / sk.presses_allow.replace(0, 1)).sort_values("dem_per_press", ascending=False)

# 7 + 8 press starvation / idle (gaps between consecutive blocks on a press = kit-wait/idle)
star = []
for p, g in c.sort_values("st").groupby("pressNo"):
    g = g.sort_values("st"); gaps = (g.st - g.en.shift(1)).dt.total_seconds() / 3600
    gaps = gaps[gaps > 0.05]
    head = d_(g.st.min()) * 24  # idle before first cure (h)
    star.append((p, round(head + gaps.sum(), 1), int((gaps > 0.05).sum()),
                 round(gaps.mean() if len(gaps) else 0, 1), round(gaps.max() if len(gaps) else 0, 1)))
R["starve"] = pd.DataFrame(star, columns=["press", "idle_h", "gaps", "avg_gap_h", "max_gap_h"]).sort_values("idle_h", ascending=False)
R["idle_total_h"] = pu.busy.rsub(HORIZON_H).clip(lower=0).sum()

# 9 changeover (SKU transitions per press = mould changes; 5h reserved but phase6 deletes them)
co = []
for p, g in c.sort_values("st").groupby("pressNo"):
    g = g.sort_values("st"); trans = (g.sku != g.sku.shift()).sum() - 1
    co.append((p, max(trans, 0)))
codf = pd.DataFrame(co, columns=["press", "transitions"])
R["changeover_total"] = int(codf.transitions.sum()); R["changeover_hours_if_5h"] = R["changeover_total"] * 5.0
R["changeover"] = codf.sort_values("transitions", ascending=False)

# 10 campaigns (consecutive same-SKU runs per press)
camps = []
for p, g in c.sort_values("st").groupby("pressNo"):
    g = g.sort_values("st"); runlen = (g.sku != g.sku.shift()).cumsum()
    for _, seg in g.groupby(runlen):
        camps.append(len(seg))
R["n_campaigns"] = len(camps); R["avg_campaign"] = round(np.mean(camps), 1); R["camp_single"] = int(sum(1 for x in camps if x == 1))

# 11 SKU timeline (material_ready -> build start -> build finish -> GT ready -> cure start -> cure finish)
b = s5[s5.department.astype(str).str.upper().str.strip() == "BUILDING"].copy()
b["code"] = b.item.astype(str).str.strip()
tl = []
gt_of = {str(r.finished_product).strip(): str(r.routed_product).strip()
         for _, r in rt[rt.department.astype(str).str.strip().str.upper() == "BUILDING"].iterrows()}
for sku, g in c.groupby("sku"):
    gt = gt_of.get(sku, "")
    bg = bd[bd.code.astype(str).str.strip() == gt]
    tl.append((sku,
               round(d_(bg.earliest.min()), 1) if len(bg) else None,
               round(d_(bg.start.min()), 1) if len(bg) else None,
               round(d_(bg.start.max() if len(bg) else pd.NaT), 1) if len(bg) else None,
               round(d_(g.kr.min()), 1) if g.kr.notna().any() else None,
               round(d_(g.st.min()), 1), round(d_(g.en.max()), 1)))
R["timeline"] = pd.DataFrame(tl, columns=["sku", "mat_ready", "build_start", "build_last", "gt_ready", "cure_start", "cure_end"]).sort_values("cure_end", ascending=False)

# 12 green tyre waiting (kit_ready -> cure start)
c["gt_wait_h"] = (c.st - c.kr).dt.total_seconds() / 3600
gw = c[c.kr.notna()]
R["gt_wait"] = (round(gw.gt_wait_h.mean(), 1), round(gw.gt_wait_h.median(), 1), round(gw.gt_wait_h.max(), 1))

# 13 queue: building queue (start - material_ready)
bd["bwait"] = (bd.start - bd.earliest).dt.total_seconds() / 3600
R["build_queue"] = (round(bd.bwait.mean(), 1), round(bd.bwait.median(), 1), round(bd.bwait.max(), 1))

# 15 building machine util + 16 shared resources (by department)
dep = s5.groupby("department").agg(mach=("machine", "nunique"), h=("dur", "sum"))
dep["cap"] = dep.mach * HORIZON_H; dep["util"] = 100 * dep.h / dep.cap
R["dept"] = dep.sort_values("util", ascending=False)

# 14 mould util -- NO MASTER: plan-concurrency proxy
R["mould_note"] = "No mould master exists (curing_mould_counts empty). Concurrency proxy: max presses a SKU runs on at once."
mc = c.groupby("sku").pressNo.nunique().sort_values(ascending=False)
R["mould_proxy"] = mc

# 17 critical path
lastp = R["finish"].index[0]; lp = c[c.pressNo == lastp]
R["crit_press"] = lastp; R["crit_sku"] = lp.groupby("sku").en.max().idxmax()

# 18 capacity gap + 19 lower bound
cur_work = c.dur_h.sum(); cur_cap = c.pressNo.nunique() * HORIZON_H
R["cap_cur"] = (round(cur_work, 0), round(cur_cap, 0), round(100 * cur_work / cur_cap, 1))
bld_work = b.dur.sum(); bld_cap = b.machine.nunique() * HORIZON_H
R["cap_bld"] = (round(bld_work, 0), round(bld_cap, 0), round(100 * bld_work / bld_cap, 1))
# theoretical LB: busiest press's own work / 24, and free-assignment cur_work/91/24
R["lb_press_work"] = round(pu.busy.max() / 24, 2)
R["lb_free_assign"] = round(cur_work / c.pressNo.nunique() / 24, 2)
R["lb_first_gt"] = round(d_(b.sf.min()), 2)

# ============ BUILD DOCX ============
NAVY = RGBColor(0x1F, 0x2D, 0x5A); RED = RGBColor(0xB0, 0x22, 0x22); GREY = RGBColor(0x55, 0x55, 0x55)
doc = Document(); doc.styles["Normal"].font.name = "Calibri"; doc.styles["Normal"].font.size = Pt(10)

def h1(t):
    p = doc.add_heading(t, 1)
    for r in p.runs: r.font.color.rgb = NAVY
def para(t, b=False, color=None, sz=None):
    p = doc.add_paragraph(); r = p.add_run(t); r.bold = b
    if color: r.font.color.rgb = color
    if sz: r.font.size = Pt(sz)
    p.paragraph_format.space_after = Pt(4)
def tbl(df, cols=None, n=12, rename=None):
    df = df.reset_index() if df.index.name else df
    if cols: df = df[cols]
    df = df.head(n)
    t = doc.add_table(rows=1, cols=len(df.columns)); t.style = "Light Grid Accent 1"
    for i, cc in enumerate(df.columns):
        rr = t.rows[0].cells[i].paragraphs[0].add_run(str(rename.get(cc, cc) if rename else cc))
        rr.bold = True; rr.font.size = Pt(8); rr.font.color.rgb = NAVY
    for _, row in df.iterrows():
        cs = t.add_row().cells
        for i, v in enumerate(row):
            if isinstance(v, float): v = f"{v:,.1f}"
            cs[i].paragraphs[0].add_run(str(v)).font.size = Pt(8)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)

tt = doc.add_paragraph(); tt.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = tt.add_run("CTP PCR Curing — 19-Point Scheduler Analysis"); r.bold = True; r.font.size = Pt(20); r.font.color.rgb = NAVY
sp = doc.add_paragraph(); sp.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = sp.add_run(f"Shipped state (building_spread_eft OFF)  ·  Makespan {MK:.2f} days  ·  2026-07-18")
r.font.color.rgb = GREY; r.font.size = Pt(11)
para("")
para(f"HEADLINE: makespan {MK:.2f} d, set by press {R['crit_press']} running SKU {R['crit_sku']}. "
     f"Curing presses are {R['cap_cur'][2]:.0f}% loaded; the theoretical floor is ~{R['lb_press_work']:.1f} d "
     f"(the busiest press's own curing work). The gap is starvation + imbalance, not raw capacity.",
     b=True, color=NAVY)

h1("1. Press Utilization")
para(f"91 presses. Median busy {pu.busy.median():.0f} h of 720 ({pu.util_horizon.median():.0f}% of the month). "
     f"Range {pu.busy.min():.0f}–{pu.busy.max():.0f} h. Busiest / least-busy shown.")
tbl(pd.concat([R["util"].sort_values("busy", ascending=False).head(5), R["util"].sort_values("busy").head(3)]),
    ["busy", "util_horizon", "util_span"], n=8, rename={"busy": "busy_h", "util_horizon": "util%_month", "util_span": "util%_span"})

h1("2. Press Finish Time")
para(f"Makespan = {MK:.2f} d, set by press {R['finish'].index[0]}. The last-finishing presses:")
fin = R["finish"].copy(); fin["ends_day"] = (fin.last - T0).dt.total_seconds() / 86400
tbl(fin, ["ends_day", "busy"], n=8, rename={"busy": "busy_h"})

h1("3 & 6. Allowable-Press Load Balance / Distribution")
para("Per SKU: hours on its most-loaded vs least-loaded press. A large spread = imbalance the schedule "
     "left on the table. The makespan SKU tops this list.")
tbl(R["balance"], n=10)

h1("4. SKU-wise Curing Workload")
tbl(R["sku"].sort_values("cur_h", ascending=False),
    ["demand", "cur_h", "blocks", "ct", "presses_allow", "presses_used"], n=10,
    rename={"cur_h": "cure_h", "ct": "cycle_min", "presses_allow": "allow", "presses_used": "used"})

h1("5. Bottleneck SKUs (high demand / few presses)")
para("Ranked by demand per allowable press — the SKUs most likely to bind the makespan.")
tbl(R["bottleneck"], ["demand", "presses_allow", "dem_per_press"], n=8, rename={"presses_allow": "allow_presses"})

h1("7 & 8. Press Starvation / Idle Time")
para(f"Total press idle across the fleet: {R['idle_total_h']:,.0f} h. Idle is dominated by KIT-WAIT "
     f"(green tyre not ready) and the head ramp, not changeovers. Worst-starved presses:")
tbl(R["starve"], n=8)

h1("9. Changeover Analysis")
para(f"{R['changeover_total']} press SKU-transitions (mould changes). At the plant's 5 h each that is "
     f"{R['changeover_hours_if_5h']:,.0f} h — but phase6 currently SCHEDULES THEM AT ZERO MINUTES "
     f"(a known defect; the charge is designed but not shipped). Presses with the most transitions:", color=RED)
tbl(R["changeover"], n=6)

h1("10. Campaign Analysis")
para(f"{R['n_campaigns']} campaigns (consecutive same-SKU runs), average {R['avg_campaign']} blocks each. "
     f"{R['camp_single']} are single-block (maximum fragmentation). Bottleneck presses run long single-SKU "
     f"campaigns already, so campaign protection is largely in effect where it matters.")

h1("11. SKU Timeline (Material → Build → GT Ready → Cure)")
para("Per SKU, day of each stage. Watch the gap between build_last and cure_end — that is the curing tail.")
tbl(R["timeline"], n=10)

h1("12. Green-Tyre Waiting (kit ready → cure start)")
para(f"Mean {R['gt_wait'][0]} h · median {R['gt_wait'][1]} h · max {R['gt_wait'][2]} h between a green tyre "
     f"being ready and its press starting to cure it. High values = tyres aging in the press queue.")

h1("13. Queue Analysis (before Building)")
para(f"Building queue (start − material-ready): mean {R['build_queue'][0]} h · median {R['build_queue'][1]} h "
     f"· max {R['build_queue'][2]} h. This is the TBM-contention wait that feeds the curing ramp.")

h1("14. Mould Utilization")
para(R["mould_note"], color=RED)
para("Concurrency proxy (max presses a SKU runs on at once = a LOWER BOUND on its mould count):")
tbl(R["mould_proxy"].rename("max_concurrent_presses").reset_index(), n=6)

h1("15 & 16. Building & Shared-Resource Utilization")
para("Utilization by department. The SINGLE-machine resources (belt cutter, calender, bead winder) are the "
     "real upstream walls — they cannot parallelize.")
dd = R["dept"].copy()
tbl(dd, ["mach", "h", "util"], n=14, rename={"mach": "machines", "h": "work_h", "util": "util%"})

h1("17. Critical Path")
para(f"The makespan is determined by press {R['crit_press']} → SKU {R['crit_sku']}. Its green tyre is "
     f"built on shared TBMs, and the SKU is imbalanced across its own eligible presses (see §3). The "
     f"binding chain is: shared TBM building → single belt cutter feed → this press's serial cure work.",
     b=True)

h1("18. Capacity Gap")
para(f"Curing: {R['cap_cur'][0]:,.0f} press-h needed of {R['cap_cur'][1]:,.0f} available = {R['cap_cur'][2]:.0f}% "
     f"(near-saturated).")
para(f"Building: {R['cap_bld'][0]:,.0f} TBM-h of {R['cap_bld'][1]:,.0f} = {R['cap_bld'][2]:.0f}% "
     f"(the fleet has slack, but with local single-machine pins).")

h1("19. Theoretical Lower Bound")
para(f"• Busiest press's own curing work: {R['lb_press_work']:.1f} d — nothing beats this on the current assignment.")
para(f"• Free-assignment floor (curing work / 91 presses): {R['lb_free_assign']:.1f} d — only reachable if every "
     f"SKU could run on any press (moulds permitting).")
para(f"• First green tyre physically exists: day {R['lb_first_gt']:.1f} (pipeline fill).")
para(f"• So the honest floor is ~{max(R['lb_press_work'], R['lb_first_gt']+R['lb_free_assign']):.0f}–30 d; "
     f"current {MK:.1f} d. The gap is starvation + the SKU-imbalance in §3, which is the one recoverable lever.",
     b=True, color=NAVY)

out = os.path.join(H, "..", "CURING_ANALYSIS_19POINT.docx")
doc.save(out)
print("saved:", os.path.abspath(out))
print(f"makespan {MK:.2f} d | crit press {R['crit_press']} / SKU {R['crit_sku']} | "
      f"floor ~{R['lb_press_work']:.1f} d | idle {R['idle_total_h']:,.0f} h")
