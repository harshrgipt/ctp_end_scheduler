"""TRUE head-to-head on the SAME June demand:
PLANT June actual (MES)  vs  our ctp_v6_v2 shipped June schedule.

Demand parity: plan.csv = 385,306 PCR GT ; plant cured 386,823. Same month, same plan.
"""
import os
import numpy as np
import pandas as pd

J = os.path.dirname(os.path.abspath(__file__))
V2 = r"c:\Users\91810\Downloads\v6_wave_p2_updated\ctp_v6_v2\outputs2"

# ---------- OUR schedule ----------
c6 = pd.read_csv(os.path.join(V2, "phase6_curing_revision_updated.csv"),
                 parse_dates=["startTime", "endTime"])
our_start = c6["startTime"].min()
our_end = c6["endTime"].max()
our_make_d = (our_end - our_start).total_seconds() / 86400
q = c6["qty"].clip(lower=0)


def wq(x, w, p):
    x = np.asarray(x, float); w = np.asarray(w, float)
    m = np.isfinite(x) & np.isfinite(w) & (w > 0)
    x, w = x[m], w[m]
    o = np.argsort(x); x, w = x[o], w[o]
    cw = np.cumsum(w) - 0.5 * w
    return np.interp(p * w.sum(), cw, x)


def pct_over(x, w, thr):
    x = np.asarray(x, float); w = np.asarray(w, float)
    m = np.isfinite(x) & (w > 0)
    return 100 * w[m][x[m] > thr].sum() / w[m].sum()


# our green-tyre freshness: green_age_newest_h = press_start - last-component-ready
# (an UPPER bound on green-tyre build->press dwell); green_age_h = oldest kit component
for fld, label in [("green_age_newest_h", "newest-kit→press (≈GT dwell upper bound)"),
                   ("green_age_h", "oldest-kit→press")]:
    a = c6[fld]
    print(f"OUR {label}: median {wq(a,q,.5):.2f}h  p90 {wq(a,q,.9):.2f}h  "
          f">24h {pct_over(a,q,24):.1f}%  >48h {pct_over(a,q,48):.1f}%")

# our daily build curve (phase5 building)
p5 = pd.read_csv(os.path.join(V2, "phase5_floor_schedule_updated.csv"),
                 parse_dates=["start_time", "end_time"])
bld = p5[p5["item"].str.match(r"^GT", na=False)].copy()
bld["day"] = (bld["start_time"] - pd.Timedelta(hours=7)).dt.floor("D")
our_daily = bld.groupby("day")["produce_qty"].sum()
our_build_span = (bld["end_time"].max() - bld["start_time"].min()).total_seconds() / 86400
our_steady = our_daily.sort_values(ascending=False).head(10).mean()
our_ramp = int((our_daily < 0.9 * our_steady).cumprod().sum())

# ---------- PLANT June ----------
cure_press = pd.read_csv(os.path.join(J, "press_summary_june.csv"))
daily = pd.read_csv(os.path.join(J, "daily_output_june.csv"), parse_dates=["plant_day"]).set_index("plant_day")
gt = pd.read_csv(os.path.join(J, "gt_build_to_cure_june.csv"))
ms = pd.read_csv(os.path.join(J, "machine_summary_june.csv"))
tbm2 = ms[ms.work_center == "tbmpcrstage2"]

# plant span: first build to last cure
plant_daily = daily["tbmpcrstage2"].dropna()
# steady = median of full days (exclude partial edges = first & last)
full = plant_daily.iloc[1:-1]
plant_steady = full.median()
plant_ramp = int((plant_daily.iloc[1:] < 0.9 * plant_steady).cumprod().sum())
plant_make_d = 30.0            # whole plan executed within June (30-day month)
plant_press_busy = 100 * 386823 / (180 * (1440/17.3) * 29.7)   # cured / cavity-capacity

rows = [
    ("demand executed (PCR GT)", "386,823 cured", "385,306 planned / ~337k net"),
    ("makespan for the June plan", "~30 d (within June)", f"{our_make_d:.1f} d"),
    ("building span", "30 d flat", f"{our_build_span:.1f} d"),
    ("steady build rate (GT/day)", f"{plant_steady:,.0f}", f"{our_steady:,.0f}"),
    ("ramp: leading days <90% steady", plant_ramp, our_ramp),
    ("GT build→press dwell median", "4.34 h", f"{wq(c6['green_age_newest_h'],q,.5):.1f} h (newest-kit UB)"),
    ("GT dwell p90", "20.4 h", f"{wq(c6['green_age_newest_h'],q,.9):.1f} h"),
    ("GT % aged >24h before cure", "7.1%", f"{pct_over(c6['green_age_newest_h'],q,24):.1f}% (UB) / 55% (FEFO KPI)"),
    ("press bank", "90 presses / 180 cavities", "≈91 presses (model)"),
    ("press cavity cycle (median)", "17.3 min", "plan cycleTime 22 min/2-mould"),
    ("press utilization", f"~{plant_press_busy:.0f}% flat", "88.2% booked, but rampy"),
]
out = pd.DataFrame(rows, columns=["metric", "PLANT June actual", "OUR ctp_v6_v2 June"])
out.to_csv(os.path.join(J, "headtohead_june.csv"), index=False)
pd.set_option("display.width", 200)
print("\n=== TRUE HEAD-TO-HEAD (same June demand) ===")
print(out.to_string(index=False))

print("\nOUR daily build (first 14 days) — note ramp/troughs:")
print(our_daily.head(14).round(0).to_string())
print(f"\nOUR makespan {our_make_d:.1f}d vs PLANT ~30d  => overrun +{our_make_d-30:.1f}d ({100*(our_make_d-30)/30:.0f}%)")
print("PLANT is BOTH faster (30 vs 38.8d) AND fresher (7% vs 55% GT>24h) on identical demand.")
