"""Compare the PLANT's actual floor behavior (May 15 - Jun 2 MES) against OUR
ctp_v6_v2 shipped schedule (June, eft-off, 38.79 d).

Structural comparison — same metrics computed both sides:
  daily build rate, ramp length, changeovers/machine-day, campaign length,
  machines used per GT code, building utilization.
Output: comparison_actual_vs_scheduler.csv + console report.
"""
import os
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.abspath(__file__))
OURS = r"c:\Users\91810\Downloads\v6_wave_p2_updated\ctp_v6_v2\outputs2\phase5_floor_schedule_updated.csv"

# ---------------- our schedule: building rows only ----------------
s = pd.read_csv(OURS, parse_dates=["start_time", "end_time"])
print("processes:", s["process"].unique(), "\ndepartments:", s["department"].unique())
bld = s[s["item"].str.match(r"^(GT|CAR)\b", na=False)].copy()
if bld.empty:  # fall back to department naming
    bld = s[s["department"].str.contains("BUILD|TBM", case=False, na=False)].copy()
print(f"our building rows: {len(bld):,}  machines: {sorted(bld['machine'].unique())}")

bld = bld.sort_values(["machine", "start_time"], kind="mergesort").reset_index(drop=True)
g = bld.groupby("machine", sort=False)
new_camp = (bld["item"] != g["item"].shift()) | g["item"].shift().isna()
bld["camp_id"] = new_camp.cumsum()
camp = bld.groupby("camp_id").agg(machine=("machine", "first"), item=("item", "first"),
                                  start=("start_time", "min"), end=("end_time", "max"),
                                  qty=("produce_qty", "sum")).reset_index(drop=True)
camp["hours"] = (camp["end"] - camp["start"]).dt.total_seconds() / 3600
camp = camp.sort_values(["machine", "start"], kind="mergesort")
camp["is_co"] = camp.groupby("machine")["item"].shift().notna() & \
                (camp["item"] != camp.groupby("machine")["item"].shift())

span_days = (bld["end_time"].max() - bld["start_time"].min()).total_seconds() / 86400
n_mach = bld["machine"].nunique()
ours_co_per_md = camp["is_co"].sum() / n_mach / span_days
ours_med_camp = camp["hours"].median()

code = bld["item"].str.extract(r"(\d{3,4})")[0]
ours_mach_per_code = bld.assign(code=code).groupby("code")["machine"].nunique()
w = bld.assign(code=code).groupby("code")["produce_qty"].sum()
ours_mpc_mean = ours_mach_per_code.mean()
ours_mpc_wmean = (ours_mach_per_code * w).sum() / w.sum()

bld["day"] = (bld["start_time"] - pd.Timedelta(hours=7)).dt.floor("D")
daily_ours = bld.groupby("day")["produce_qty"].sum()
steady_ours = daily_ours.sort_values(ascending=False).head(10).mean()
ramp_ours = int((daily_ours < 0.9 * steady_ours).cumprod().sum())  # leading sub-90% days

busy = (bld["end_time"] - bld["start_time"]).dt.total_seconds().sum() / 3600
ours_busy_pct = 100 * busy / (n_mach * span_days * 24)

# ---------------- plant actuals (computed by build_floor_schedule.py) --------
ms = pd.read_csv(os.path.join(BASE, "machine_summary_actual.csv"))
co = pd.read_csv(os.path.join(BASE, "changeover_stats_actual.csv"))
fs = pd.read_csv(os.path.join(BASE, "floor_schedule_actual.csv"), parse_dates=["start", "end"])
mtx = pd.read_csv(os.path.join(BASE, "sku_machine_matrix_actual.csv"))
d = pd.read_csv(os.path.join(BASE, "daily_output_actual.csv"), parse_dates=["plant_day"]).set_index("plant_day")

# our schedule is PCR-only (11 TBMs) -> compare against plant PCR only
tbm_s = ["TBMPCRStage1"]
p_ms = ms[ms.work_center.isin(["TBMPCRStage1", "TBMPCRStage2"])]
p_fs = fs[fs.work_center.isin(tbm_s)]
p_co_per_md = p_fs.groupby("work_center").apply(
    lambda x: x["is_changeover"].sum() / x["machine"].nunique() / 18.0, include_groups=False)
p_med_camp = p_fs["hours"].median()
p_daily = d["TBMPCRStage2"]
p_steady = p_daily.sort_values(ascending=False).head(10).mean()
p_ramp = int((p_daily < 0.9 * p_steady).cumprod().sum())
p_mpc = mtx[mtx.work_center.isin(tbm_s)].groupby(["work_center", "item"])["machine"].nunique()
p_units = mtx[mtx.work_center.isin(tbm_s)].groupby(["work_center", "item"])["units"].sum()
p_mpc_wmean = (p_mpc * p_units).sum() / p_units.sum()
p_busy = p_ms["busy_pct"].mean()

rows = [
    ("PCR daily build rate (tyres/day, steady)", f"{p_steady:,.0f}", f"{steady_ours:,.0f}"),
    ("ramp: leading days below 90% of steady", p_ramp, ramp_ours),
    ("changeovers per machine-day (PCR)", f"{p_co_per_md['TBMPCRStage1']:.2f}", f"{ours_co_per_md:.2f}"),
    ("median building campaign (h)", f"{p_med_camp:.1f}", f"{ours_med_camp:.1f}"),
    ("machines per GT code (mean)", f"{p_mpc.mean():.2f}", f"{ours_mpc_mean:.2f}"),
    ("machines per GT code (qty-weighted)", f"{p_mpc_wmean:.2f}", f"{ours_mpc_wmean:.2f}"),
    ("building busy % of window", f"{p_busy:.1f}", f"{ours_busy_pct:.1f}"),
    ("component age at building: median h / %>24h", "9.5 h / 15.9%", "n/a (we constrain, don't emit)"),
    ("final-compound age at consumption: median h / %>24h", "31.4 h / 67.7%", "<=24/48h enforced"),
]
cmp_df = pd.DataFrame(rows, columns=["metric", "PLANT actual (May15-Jun2)", "OUR schedule (June, eft-off)"])
cmp_df.to_csv(os.path.join(BASE, "comparison_actual_vs_scheduler.csv"), index=False)
print("\n=== PLANT vs SCHEDULER ===")
print(cmp_df.to_string(index=False))

print("\nour daily build curve (first 12 days):")
print(daily_ours.head(12).round(0).to_string())
print("\nplant top-SKU dedication (PCR stage1, top 8 by units):")
top = (mtx[mtx.work_center == "TBMPCRStage1"].groupby("item")["units"].sum()
       .sort_values(ascending=False).head(8))
for it in top.index:
    sub = mtx[(mtx.work_center == "TBMPCRStage1") & (mtx.item == it)].sort_values("units", ascending=False)
    shares = ", ".join(f"{r.machine.replace('TBMPCR','').replace('Stage1','')}:{r.share_pct:.0f}%"
                       for r in sub.itertuples() if r.share_pct >= 5)
    print(f"  {it:24s} {top[it]:>7,.0f} u  on {sub.shape[0]} machines  [{shares}]")
