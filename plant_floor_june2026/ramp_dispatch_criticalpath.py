"""Three-part study: PLANT June actual vs OUR shipped scheduler (37.02 d), same demand.
  1. RAMP        -- cumulative building & curing, who fills the presses earlier
  2. DISPATCH    -- per-machine SKU sequence -> infer the lot-selection policy
  3. CRITICALPATH-- last 100 cured lots, backward trace, where the extra days are made
Writes PNG charts + a DOCX report into this folder.
"""
import os, glob, re
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

J = os.path.dirname(os.path.abspath(__file__))
V2 = r"c:\Users\91810\Downloads\v6_wave_p2_updated\ctp_v6_v2\outputs2"
H0 = pd.Timestamp("2026-06-01 07:00")
PLANT = "#c0392b"; SCHED = "#2c6fbb"


def days_from(ts, origin):
    return (ts - origin).dt.total_seconds() / 86400.0


# ============================== LOAD =====================================
# scheduler
c6 = pd.read_csv(os.path.join(V2, "phase6_curing_revision_updated.csv"),
                 parse_dates=["startTime", "endTime"])
p5 = pd.read_csv(os.path.join(V2, "phase5_floor_schedule_updated.csv"),
                 parse_dates=["start_time", "end_time"])
sb = p5[p5.department == "BUILDING"].copy()
sb["code"] = sb["item"].str.extract(r"(\d{3,4})")[0]
s_origin = min(sb.start_time.min(), c6.startTime.min())
# plant
cure = pd.read_parquet(glob.glob(os.path.join(J, "_cache", "curingpcr*"))[0])
cure["cure_ts"] = pd.to_datetime(cure["dtandTime"], errors="coerce")
cure = cure.dropna(subset=["cure_ts"])
cure["gt"] = pd.to_numeric(cure["gtbarCode"], errors="coerce")
s2 = pd.read_parquet(glob.glob(os.path.join(J, "_cache", "tbmpcrstage2_o_production*"))[0])
s2["build_ts"] = pd.to_datetime(s2["dtandTime"], errors="coerce")
s2["pid"] = pd.to_numeric(s2["productionID"], errors="coerce")
s2["code"] = s2["ItemName"].astype(str).str.extract(r"(\d{3,4})")[0]
p_origin = min(s2.build_ts.min(), cure.cure_ts.min())

R = {}   # results dict for the report

# ============================== 1. RAMP ==================================
def cum_curve(times, qty, origin, npts=400):
    d = days_from(pd.Series(times), origin).values
    q = np.asarray(qty, float)
    o = np.argsort(d); d, q = d[o], q[o]
    cq = np.cumsum(q)
    cq = 100 * cq / cq[-1]
    grid = np.linspace(0, max(d.max(), 1), npts)
    return grid, np.interp(grid, d, cq)

# plant: 1 unit per event
pg_b, pc_b = cum_curve(s2.build_ts, np.ones(len(s2)), p_origin)
pg_c, pc_c = cum_curve(cure.cure_ts, np.ones(len(cure)), p_origin)
# scheduler
sg_b, sc_b = cum_curve(sb.start_time, sb.produce_qty, s_origin)
sg_c, sc_c = cum_curve(c6.startTime, c6.qty.clip(lower=0), s_origin)

def at_day(grid, cum, day):
    return float(np.interp(day, grid, cum))
R["ramp"] = {
    "cure_d3":  (at_day(pg_c, pc_c, 3),  at_day(sg_c, sc_c, 3)),
    "cure_d5":  (at_day(pg_c, pc_c, 5),  at_day(sg_c, sc_c, 5)),
    "cure_d7":  (at_day(pg_c, pc_c, 7),  at_day(sg_c, sc_c, 7)),
    "cure_d14": (at_day(pg_c, pc_c, 14), at_day(sg_c, sc_c, 14)),
    "bld_d3":   (at_day(pg_b, pc_b, 3),  at_day(sg_b, sc_b, 3)),
    "bld_d7":   (at_day(pg_b, pc_b, 7),  at_day(sg_b, sc_b, 7)),
    "cure_d90_day": (float(np.interp(90, pc_c, pg_c)), float(np.interp(90, sc_c, sg_c))),
    "cure_d100_day": (pg_c[-1], sg_c[-1]),
}

fig, ax = plt.subplots(1, 2, figsize=(11, 4.2))
ax[0].plot(pg_c, pc_c, color=PLANT, lw=2.4, label="Plant curing")
ax[0].plot(sg_c, sc_c, color=SCHED, lw=2.4, label="Scheduler curing")
ax[0].plot(pg_b, pc_b, color=PLANT, lw=1.2, ls="--", alpha=.6, label="Plant building")
ax[0].plot(sg_b, sc_b, color=SCHED, lw=1.2, ls="--", alpha=.6, label="Scheduler building")
for d in (7,): ax[0].axvline(d, color="#999", lw=.8, ls=":")
ax[0].set_title("Cumulative build & cure (% of total)"); ax[0].set_xlabel("days from start")
ax[0].set_ylabel("% complete"); ax[0].legend(fontsize=8); ax[0].grid(alpha=.25)
# first-week zoom
ax[1].plot(pg_c, pc_c, color=PLANT, lw=2.4, label="Plant curing")
ax[1].plot(sg_c, sc_c, color=SCHED, lw=2.4, label="Scheduler curing")
ax[1].set_xlim(0, 7); ax[1].set_ylim(0, at_day(pg_c, pc_c, 7) * 1.25)
ax[1].set_title("First week — curing ramp"); ax[1].set_xlabel("days from start")
ax[1].set_ylabel("% cured"); ax[1].legend(fontsize=8); ax[1].grid(alpha=.25)
fig.tight_layout(); fig.savefig(os.path.join(J, "fig_ramp.png"), dpi=130); plt.close(fig)

# ============================== 2. DISPATCH ==============================
def campaigns(df, mcol, icol, tcol):
    """per machine: ordered SKU campaign runs; return per-machine stats + a sample seq.
    Campaign length is measured in HOURS (span of each same-SKU run) so plant (per-tyre)
    and scheduler (per-lot) are COMPARABLE; revisit_ratio = campaigns/distinct is unit-free.
    """
    rows = []; seqs = {}
    span_h = (df[tcol].max() - df[tcol].min()).total_seconds() / 3600.0
    for m, g in df.sort_values(tcol).groupby(mcol):
        g = g.reset_index(drop=True)
        codes = g[icol].astype(str).str.extract(r"(\d{3,4})")[0].fillna(g[icol].astype(str))
        ts = g[tcol]
        runs = [codes.iloc[0]] if len(codes) else []
        run_start = [ts.iloc[0]] if len(ts) else []; run_end = [ts.iloc[0]] if len(ts) else []
        for i in range(1, len(codes)):
            if codes.iloc[i] != runs[-1]:
                runs.append(codes.iloc[i]); run_start.append(ts.iloc[i]); run_end.append(ts.iloc[i])
            else:
                run_end[-1] = ts.iloc[i]
        n_camp = len(runs); n_sku = len(set(runs))
        durs = [(e - s).total_seconds() / 3600.0 for s, e in zip(run_start, run_end)]
        rows.append({"machine": str(m), "events": len(codes), "campaigns": n_camp,
                     "distinct_sku": n_sku, "returns": n_camp - n_sku,
                     "revisit_ratio": n_camp / max(n_sku, 1),
                     "camp_dur_h": float(np.mean(durs)) if durs else 0.0,
                     "switch_per_day": n_camp / max(span_h / 24, 1e-9)})
        seqs[str(m)] = runs
    return pd.DataFrame(rows), seqs

pdisp, pseq = campaigns(s2, "machineName", "ItemName", "build_ts")
sdisp, sseq = campaigns(sb, "machine", "item", "start_time")

def infer(disp):
    rr = disp["revisit_ratio"].mean()        # campaigns per distinct SKU
    dur = disp["camp_dur_h"].mean()          # comparable (hours)
    sku = disp["distinct_sku"].mean()
    spd = disp["switch_per_day"].mean()
    if rr >= 6:
        pol = "LEVEL-LOAD / heijunka (each SKU revisited many times, fine rotation)"
    elif rr >= 2:
        pol = "MIXED — campaigns revisited a few times (due-date interleave)"
    else:
        pol = "CAMPAIGN — build a SKU to completion, rarely return"
    return pol, rr, dur, sku, spd

p_pol = infer(pdisp); s_pol = infer(sdisp)
R["dispatch"] = {
    "plant": {"pol": p_pol[0], "revisit": p_pol[1], "camp_dur_h": p_pol[2], "sku": p_pol[3],
              "switch_day": p_pol[4], "campaigns": int(pdisp.campaigns.sum())},
    "sched": {"pol": s_pol[0], "revisit": s_pol[1], "camp_dur_h": s_pol[2], "sku": s_pol[3],
              "switch_day": s_pol[4], "campaigns": int(sdisp.campaigns.sum())},
}
# sample: the busiest machine's first ~10 campaigns each
p_busy = pdisp.sort_values("events", ascending=False).iloc[0]["machine"]
s_busy = sdisp.sort_values("events", ascending=False).iloc[0]["machine"]
R["dispatch"]["plant_seq"] = (p_busy, pseq[p_busy][:12])
R["dispatch"]["sched_seq"] = (s_busy, sseq[s_busy][:12])

fig, ax = plt.subplots(1, 2, figsize=(11, 3.6))
for a, disp, col, ttl in ((ax[0], pdisp, PLANT, "Plant"), (ax[1], sdisp, SCHED, "Scheduler")):
    a.bar(disp["machine"], disp["campaigns"], color=col, alpha=.85)
    a.set_title(f"{ttl}: campaigns per building machine"); a.set_ylabel("# campaigns")
    a.tick_params(axis="x", rotation=90, labelsize=7); a.grid(alpha=.2, axis="y")
fig.tight_layout(); fig.savefig(os.path.join(J, "fig_dispatch.png"), dpi=130); plt.close(fig)

# ============================== 3. CRITICAL PATH ========================
# PLANT last 100 cured (individual tyres)
pc = cure.dropna(subset=["gt"]).merge(
    s2[["pid", "build_ts"]].dropna().rename(columns={"pid": "gt"}), on="gt", how="left")
pc = pc.dropna(subset=["build_ts"])
pc["build_d"] = days_from(pc.build_ts, p_origin)
pc["cure_d"] = days_from(pc.cure_ts, p_origin)
pc["wait_h"] = (pc.cure_ts - pc.build_ts).dt.total_seconds() / 3600
p_last = pc.sort_values("cure_ts").tail(100)
# SCHEDULER last 100 cured blocks
c6s = c6.sort_values("startTime").copy()
c6s["cure_d"] = days_from(c6s.startTime, s_origin)
c6s["wait_h"] = pd.to_numeric(c6s.green_age_newest_h, errors="coerce")
c6s["build_d"] = c6s["cure_d"] - c6s["wait_h"] / 24.0
s_last = c6s.tail(100)

R["critical"] = {
    "plant": {"build_d": p_last.build_d.mean(), "wait_h": p_last.wait_h.median(),
              "cure_d": p_last.cure_d.mean(), "cure_last": pc.cure_d.max()},
    "sched": {"build_d": s_last.build_d.mean(), "wait_h": s_last.wait_h.median(),
              "cure_d": s_last.cure_d.mean(), "cure_last": c6s.cure_d.max()},
}

fig, ax = plt.subplots(figsize=(9, 3.8))
ax.scatter(p_last.build_d, p_last.cure_d, s=14, color=PLANT, alpha=.6, label="Plant (last 100)")
ax.scatter(s_last.build_d, s_last.cure_d, s=14, color=SCHED, alpha=.6, label="Scheduler (last 100)")
lim = [0, max(p_last.cure_d.max(), s_last.cure_d.max()) + 1]
ax.plot(lim, lim, color="#888", lw=.8, ls=":")   # build==cure (zero wait)
ax.set_xlabel("built on day"); ax.set_ylabel("cured on day")
ax.set_title("Last 100 cured lots: build day vs cure day (gap above line = green-tyre wait)")
ax.legend(fontsize=8); ax.grid(alpha=.25); fig.tight_layout()
fig.savefig(os.path.join(J, "fig_criticalpath.png"), dpi=130); plt.close(fig)

# dump a compact CSV
pd.DataFrame({
    "metric": ["cure %@day3", "cure %@day5", "cure %@day7", "cure %@day14",
               "dispatch policy", "revisit ratio (campaigns/SKU)", "mean campaign dur (h)",
               "last100 mean build-day", "last100 median wait-h", "last100 mean cure-day"],
    "plant": [f"{R['ramp']['cure_d3'][0]:.1f}", f"{R['ramp']['cure_d5'][0]:.1f}",
              f"{R['ramp']['cure_d7'][0]:.1f}", f"{R['ramp']['cure_d14'][0]:.1f}",
              R['dispatch']['plant']['pol'], f"{R['dispatch']['plant']['revisit']:.1f}",
              f"{R['dispatch']['plant']['camp_dur_h']:.1f}",
              f"{R['critical']['plant']['build_d']:.1f}", f"{R['critical']['plant']['wait_h']:.1f}",
              f"{R['critical']['plant']['cure_d']:.1f}"],
    "scheduler": [f"{R['ramp']['cure_d3'][1]:.1f}", f"{R['ramp']['cure_d5'][1]:.1f}",
              f"{R['ramp']['cure_d7'][1]:.1f}", f"{R['ramp']['cure_d14'][1]:.1f}",
              R['dispatch']['sched']['pol'], f"{R['dispatch']['sched']['revisit']:.1f}",
              f"{R['dispatch']['sched']['camp_dur_h']:.1f}",
              f"{R['critical']['sched']['build_d']:.1f}", f"{R['critical']['sched']['wait_h']:.1f}",
              f"{R['critical']['sched']['cure_d']:.1f}"],
}).to_csv(os.path.join(J, "ramp_dispatch_criticalpath.csv"), index=False)

import json
json.dump(R, open(os.path.join(J, "_rdc_results.json"), "w"), indent=1, default=str)
print("=== RAMP: % cured by day (plant / scheduler) ===")
for k in ("cure_d3", "cure_d5", "cure_d7", "cure_d14"):
    print(f"  {k}: plant {R['ramp'][k][0]:.1f}%   scheduler {R['ramp'][k][1]:.1f}%")
print("\n=== DISPATCH ===")
print(f"  plant    : {R['dispatch']['plant']['pol']}  (revisit {R['dispatch']['plant']['revisit']:.1f}, camp_dur {R['dispatch']['plant']['camp_dur_h']:.1f}h, switch/day {R['dispatch']['plant']['switch_day']:.1f})")
print(f"  scheduler: {R['dispatch']['sched']['pol']}  (revisit {R['dispatch']['sched']['revisit']:.1f}, camp_dur {R['dispatch']['sched']['camp_dur_h']:.1f}h, switch/day {R['dispatch']['sched']['switch_day']:.1f})")
print(f"  plant seq  [{R['dispatch']['plant_seq'][0]}]: {' -> '.join(R['dispatch']['plant_seq'][1])}")
print(f"  sched seq  [{R['dispatch']['sched_seq'][0]}]: {' -> '.join(R['dispatch']['sched_seq'][1])}")
print("\n=== CRITICAL PATH (last 100 cured) ===")
for w in ("plant", "sched"):
    r = R["critical"][w]
    print(f"  {w:6s}: built ~day {r['build_d']:.1f}, waited {r['wait_h']:.1f} h, cured ~day {r['cure_d']:.1f} (last {r['cure_last']:.1f})")
print("\nWrote fig_ramp.png, fig_dispatch.png, fig_criticalpath.png, ramp_dispatch_criticalpath.csv")
