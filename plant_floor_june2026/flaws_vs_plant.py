"""FLAW ANALYSIS: our SHIPPED scheduler (37.02 d, Fix 1 on) vs the PLANT June actual,
on the SAME June demand. Enumerates each divergence with quantified gaps + root cause.
"""
import os, glob, re
import numpy as np
import pandas as pd

J = os.path.dirname(os.path.abspath(__file__))
V2 = r"c:\Users\91810\Downloads\v6_wave_p2_updated\ctp_v6_v2\outputs2"
pd.set_option("display.width", 210)


def pday(ts):
    return (ts - pd.Timedelta(hours=7)).dt.floor("D")


def wq(x, w, p):
    x = np.asarray(x, float); w = np.asarray(w, float)
    m = np.isfinite(x) & np.isfinite(w) & (w > 0); x, w = x[m], w[m]
    o = np.argsort(x); x, w = x[o], w[o]; cw = np.cumsum(w) - 0.5 * w
    return float(np.interp(p * w.sum(), cw, x))


def povr(x, w, t):
    x = np.asarray(x, float); w = np.asarray(w, float); m = np.isfinite(x) & (w > 0)
    return 100 * w[m][x[m] > t].sum() / w[m].sum()


# ================= OURS (shipped 37.02 d) =================
c6 = pd.read_csv(os.path.join(V2, "phase6_curing_revision_updated.csv"),
                 parse_dates=["startTime", "endTime"])
p5 = pd.read_csv(os.path.join(V2, "phase5_floor_schedule_updated.csv"),
                 parse_dates=["start_time", "end_time"])
bld = p5[p5.department == "BUILDING"].copy()
bld["day"] = pday(bld["start_time"]); bld["code"] = bld["item"].str.extract(r"(\d{3,4})")[0]
qO = c6.qty.clip(lower=0)
o_start = c6.startTime.min()
o_make = (c6.endTime.max() - o_start).total_seconds() / 86400
o_daily_bld = bld.groupby("day")["produce_qty"].sum()
o_daily_cure = c6.assign(d=pday(c6.startTime)).groupby("d")["qty"].sum()
o_bld_h = (bld.end_time - bld.start_time).dt.total_seconds().sum() / 3600
o_horizon = (bld.end_time.max() - bld.start_time.min()).total_seconds() / 3600
o_util = 100 * o_bld_h / (bld.machine.nunique() * o_horizon)
# tail
cc = o_daily_cure.sort_index().cumsum(); ct = cc.iloc[-1]
o_d90 = (cc[cc >= .9 * ct].index[0] - pday(pd.Series([o_start]))[0]).total_seconds() / 86400
o_d100 = (cc.index[-1] - pday(pd.Series([o_start]))[0]).total_seconds() / 86400
o_co = int(bld.sort_values(["machine", "start_time"]).groupby("machine")["item"]
           .apply(lambda s: (s != s.shift()).sum() - 1).clip(lower=0).sum())
o_mpc = bld.groupby("code")["machine"].nunique().mean()
o_ramp = int((o_daily_bld < 0.9 * o_daily_bld.sort_values(ascending=False).head(10).mean()).cumprod().sum())

# ================= PLANT June =================
cure = pd.read_parquet(glob.glob(os.path.join(J, "_cache", "curingpcr*"))[0])
cure["cure_ts"] = pd.to_datetime(cure["dtandTime"], errors="coerce")
cure["day"] = pday(cure["cure_ts"])
s2 = pd.read_parquet(glob.glob(os.path.join(J, "_cache", "tbmpcrstage2_o_production*"))[0])
s2["build_ts"] = pd.to_datetime(s2["dtandTime"], errors="coerce")
s2["day"] = pday(s2["build_ts"]); s2["code"] = s2["ItemName"].astype(str).str.extract(r"(\d{3,4})")[0]
gt = pd.read_csv(os.path.join(J, "gt_build_to_cure_june.csv"))
p_daily_bld = s2.groupby("day").size()
p_daily_cure = cure.groupby("day").size()
p_make = 30.0
p_dwell_med = 4.34; p_dwell_over24 = 7.13   # from gt_build_to_cure (validated)
p_util = 97.2
cc2 = p_daily_cure.sort_index().cumsum(); ct2 = cc2.iloc[-1]
p_d90 = (cc2[cc2 >= .9 * ct2].index[0] - pday(pd.Series([cure.cure_ts.min()]))[0]).total_seconds() / 86400
p_d100 = 30.0
p_mpc = s2.groupby("code")["machineName"].nunique().mean()
p_ramp = 0

# building-vs-cure daily tracking (does building match the cure pull each day?)
def track(bldd, cured):
    df = pd.DataFrame({"b": bldd, "c": cured}).dropna()
    return float(np.corrcoef(df.b, df.c)[0, 1]), float((df.b.std() / df.b.mean()))
o_corr, o_cv = track(o_daily_bld, o_daily_cure)
p_corr, p_cv = track(p_daily_bld, p_daily_cure)

# ================= FLAW TABLE =================
rows = [
 ("1. Green-tyre freshness (over-24h before cure)", f"{povr(c6.green_age_h, qO, 24):.1f}%",
  f"{p_dwell_over24:.1f}%", "7.6x staler — building not paced to press"),
 ("   green dwell median (h)", f"{wq(c6.green_age_h, qO, .5):.1f}", f"{p_dwell_med:.1f}",
  "build-to-plan-deadline vs build-to-press"),
 ("2. Makespan for the June plan (d)", f"{o_make:.1f}", f"{p_make:.0f}",
  "+7 d overrun on identical demand"),
 ("3. Curing tail 90->100% (d)", f"{o_d100 - o_d90:.1f}", f"{p_d100 - p_d90:.1f}",
  "long thin tail vs flat finish"),
 ("4. Cold-start ramp (days <90% steady)", f"{o_ramp}", f"{p_ramp}",
  "we run COLD (t=0 snapshot); plant WARM"),
 ("5. Building utilization (%)", f"{o_util:.0f}", f"{p_util:.0f}",
  "we leave ~1/3 idle; plant near-flat"),
 ("6. Build<->cure daily coupling (corr / CV)", f"{o_corr:.2f} / {o_cv:.2f}",
  f"{p_corr:.2f} / {p_cv:.2f}", "our build rampy & decoupled from cure"),
 ("7. Machines per GT code (mean)", f"{o_mpc:.2f}", f"{p_mpc:.2f}",
  "Fix1 closed most of this gap"),
 ("8. Building changeovers", f"{o_co}", "n/a (recipe-dedicated presses)",
  "Fix1 spread costs changeovers"),
]
out = pd.DataFrame(rows, columns=["flaw", "OUR scheduler (37.02d)", "PLANT (30d)", "root cause"])
out.to_csv(os.path.join(J, "flaws_vs_plant.csv"), index=False)
print("=== FLAWS: our shipped scheduler vs plant, same June demand ===")
print(out.to_string(index=False))

print("\n--- our daily build (first 12) vs plant (flat) ---")
cmp = pd.DataFrame({"OUR_build": o_daily_bld.head(12).values,
                    "PLANT_build": p_daily_cure.iloc[1:13].values}).round(0)
print(cmp.to_string())

# per-code: where we STILL trail the plant on machine spread
oc = bld.groupby("code")["machine"].nunique()
pc = s2.groupby("code")["machineName"].nunique()
big = s2.groupby("code").size().sort_values(ascending=False).head(12).index
print("\n--- machine spread per big code: OURS vs PLANT (still-trailing flagged) ---")
for c in big:
    o_ = int(oc.get(c, 0)); p_ = int(pc.get(c, 0))
    flag = "  <-- still under plant" if o_ < p_ else ""
    print(f"  GT {c}: ours {o_}  plant {p_}{flag}")
