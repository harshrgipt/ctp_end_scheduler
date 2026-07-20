"""Is the 8-day tail BUILDING-starved? Check our phase5 building for the tail SKUs:
are the big high-volume SKUs built steadily from day 1, or deferred/trickled to the end?
Also: press idle in the tail (proof presses wait for kits, not vice-versa).
"""
import os, re
import numpy as np
import pandas as pd

J = os.path.dirname(os.path.abspath(__file__))
V2 = r"c:\Users\91810\Downloads\v6_wave_p2_updated\ctp_v6_v2\outputs2"
pd.set_option("display.width", 220)


def pday(ts):
    return (ts - pd.Timedelta(hours=7)).dt.floor("D")


p5 = pd.read_csv(os.path.join(V2, "phase5_floor_schedule_updated.csv"),
                 parse_dates=["start_time", "end_time"])
bld = p5[p5["item"].str.match(r"^GT", na=False)].copy()
bld["day"] = pday(bld["start_time"])
start = bld["day"].min()
bld["d"] = (bld["day"] - start).dt.total_seconds() / 86400
bld["code"] = bld["item"].str.extract(r"(\d{3,4})")[0]

# biggest GT codes by built qty, and their build timing
top = bld.groupby("code")["produce_qty"].sum().sort_values(ascending=False).head(12)
print("=== our BUILDING timing for the biggest GT codes ===")
print(f"{'code':6s}{'built':>9s}{'TBMs':>6s}{'1st_d':>7s}{'last_d':>7s}{'span':>6s}{'d0-15%':>8s}{'d15-30%':>9s}{'d30+%':>7s}")
for code in top.index:
    s = bld[bld["code"] == code]
    q = s["produce_qty"].sum()
    tbm = s["machine"].nunique()
    d1, dl = s["d"].min(), s["d"].max()
    early = 100 * s[s["d"] <= 15]["produce_qty"].sum() / q
    mid = 100 * s[(s["d"] > 15) & (s["d"] <= 30)]["produce_qty"].sum() / q
    late = 100 * s[s["d"] > 30]["produce_qty"].sum() / q
    print(f"{code:6s}{q:>9,.0f}{tbm:>6d}{d1:>7.0f}{dl:>7.0f}{dl-d1:>6.0f}{early:>7.0f}%{mid:>8.0f}%{late:>6.0f}%")

# building daily total vs curing daily total — where does building fall behind?
c6 = pd.read_csv(os.path.join(V2, "phase6_curing_revision_updated.csv"), parse_dates=["startTime"])
c6["d"] = ((pday(c6["startTime"]) - start).dt.total_seconds() / 86400).astype(int)
bld["di"] = bld["d"].astype(int)
bd = bld.groupby("di")["produce_qty"].sum()
cd = c6.groupby("d")["qty"].sum()
comp = pd.DataFrame({"built": bd, "cured": cd}).fillna(0)
comp["build_cum"] = comp["built"].cumsum()
comp["cure_cum"] = comp["cured"].cumsum()
comp["build_ahead"] = comp["build_cum"] - comp["cure_cum"]
print("\n=== daily built vs cured (our schedule), by day-from-start ===")
print(comp.round(0).to_string())

# machine utilization in tail vs steady (building)
tot_tbm = bld["machine"].nunique()
for lbl, lo, hi in [("steady d3-25", 3, 25), ("tail d30-38", 30, 39)]:
    w = bld[(bld["d"] >= lo) & (bld["d"] < hi)]
    busy = (w["end_time"] - w["start_time"]).dt.total_seconds().sum() / 3600
    cap = tot_tbm * (hi - lo) * 24
    print(f"building {lbl}: {100*busy/cap:4.0f}% busy over {tot_tbm} TBMs   ({w['produce_qty'].sum():,.0f} built)")
