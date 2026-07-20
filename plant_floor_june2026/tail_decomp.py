"""WHERE do the extra ~5 days come from? Decompose OUR makespan tail vs the PLANT.

Hypothesis to test: the plant LEVEL-LOADS (every SKU progresses in parallel daily,
all finish ~day 30); our scheduler runs staggered CAMPAIGNS (SKUs drain one-by-one,
the last ones tail out to day 38). The tail = serialization, not cold start.

Measures for BOTH: daily cure curve, cum-% completion dates (50/90/95/99/100),
per-SKU first/last cure spread, and what's running in the tail (building- or
press-constrained).
"""
import os, glob, re
import numpy as np
import pandas as pd

J = os.path.dirname(os.path.abspath(__file__))
V2 = r"c:\Users\91810\Downloads\v6_wave_p2_updated\ctp_v6_v2\outputs2"
pd.set_option("display.width", 200)


def pday(ts):
    return (ts - pd.Timedelta(hours=7)).dt.floor("D")


def cum_dates(daily_qty, start):
    """days-from-start at which cum fraction crosses thresholds."""
    c = daily_qty.sort_index().cumsum()
    tot = c.iloc[-1]
    out = {}
    for f in (0.5, 0.9, 0.95, 0.99, 1.0):
        hit = c[c >= f * tot]
        d = (hit.index[0] - start).total_seconds() / 86400 if len(hit) else np.nan
        out[f] = round(d, 1)
    return out, tot


# ================================================================= OUR schedule
c6 = pd.read_csv(os.path.join(V2, "phase6_curing_revision_updated.csv"),
                 parse_dates=["startTime", "endTime"])
c6["day"] = pday(c6["startTime"])
our_start = c6["startTime"].min()
our_end = c6["endTime"].max()
our_make = (our_end - our_start).total_seconds() / 86400
our_daily = c6.groupby("day")["qty"].sum()
our_cd, our_tot = cum_dates(our_daily, pday(pd.Series([our_start]))[0])
print(f"OUR curing: {our_start} -> {our_end}  makespan {our_make:.1f} d  qty {int(our_tot):,}")
print(f"  days-to  50%:{our_cd[0.5]}  90%:{our_cd[0.9]}  95%:{our_cd[0.95]}  99%:{our_cd[0.99]}  100%:{our_cd[1.0]}")
print(f"  >>> TAIL (90%->100%) = {our_cd[1.0]-our_cd[0.9]:.1f} days for the last 10%")

# per-SKU completion spread
sku = c6.groupby("skuCode").agg(first=("day", "min"), last=("day", "max"),
    qty=("qty", "sum"), presses=("pressNo", "nunique")).reset_index()
sku["first_d"] = (sku["first"] - pday(pd.Series([our_start]))[0]).dt.total_seconds()/86400
sku["last_d"] = (sku["last"] - pday(pd.Series([our_start]))[0]).dt.total_seconds()/86400
sku["span_d"] = sku["last_d"] - sku["first_d"]
print(f"\n  per-SKU completion (last cure day) spread: "
      f"min {sku['last_d'].min():.0f}  median {sku['last_d'].median():.0f}  max {sku['last_d'].max():.0f}")
print(f"  SKUs finishing in the tail (last cure > day {our_cd[0.9]:.0f}):")
tail = sku[sku["last_d"] > our_cd[0.9]].sort_values("last_d", ascending=False)
print(tail[["skuCode", "first_d", "last_d", "span_d", "qty", "presses"]].head(15).to_string(index=False))

# what's binding in the tail window? presses busy vs building busy
tail_days = c6[c6["day"] > (our_start + pd.Timedelta(days=our_cd[0.9]))]
print(f"\n  in the tail: {tail_days['pressNo'].nunique()} presses active, "
      f"{tail_days['qty'].sum():,.0f} tyres, {tail_days['skuCode'].nunique()} SKUs, "
      f"mean {tail_days.groupby('day')['qty'].sum().mean():,.0f} tyres/day "
      f"(vs steady ~{our_daily.median():,.0f})")

# ================================================================= PLANT June
cure = pd.read_parquet(glob.glob(os.path.join(J, "_cache", "curingpcr*"))[0])
cure["cure_ts"] = pd.to_datetime(cure["dtandTime"], errors="coerce")
cure["day"] = pday(cure["cure_ts"])
cure["press"] = cure["pressbarCode"].astype(str).str.extract(r"(\d+)")[0]
s2 = pd.read_parquet(glob.glob(os.path.join(J, "_cache", "tbmpcrstage2_o_production*"))[0])
s2map = s2.assign(pid=pd.to_numeric(s2["productionID"], errors="coerce"))[["pid", "ItemName"]].dropna()
cure["gt"] = pd.to_numeric(cure["gtbarCode"], errors="coerce")
cure = cure.merge(s2map.rename(columns={"pid": "gt"}), on="gt", how="left")

p_start = cure["cure_ts"].min()
p_daily = cure.groupby("day")["gt"].size()
# exclude the last partial day-boundary artifact for completion calc
p_cd, p_tot = cum_dates(p_daily, pday(pd.Series([p_start]))[0])
print(f"\nPLANT curing: {p_start} -> {cure['cure_ts'].max()}  qty {int(p_tot):,}")
print(f"  days-to  50%:{p_cd[0.5]}  90%:{p_cd[0.9]}  95%:{p_cd[0.95]}  99%:{p_cd[0.99]}  100%:{p_cd[1.0]}")
print(f"  >>> TAIL (90%->100%) = {p_cd[1.0]-p_cd[0.9]:.1f} days for the last 10%")

psku = cure.dropna(subset=["ItemName"]).groupby("ItemName").agg(
    first=("day", "min"), last=("day", "max"), qty=("gt", "size"),
    presses=("press", "nunique")).reset_index()
psku["last_d"] = (psku["last"] - pday(pd.Series([p_start]))[0]).dt.total_seconds()/86400
psku["first_d"] = (psku["first"] - pday(pd.Series([p_start]))[0]).dt.total_seconds()/86400
psku["span_d"] = psku["last_d"] - psku["first_d"]
print(f"\n  per-SKU completion spread: min {psku['last_d'].min():.0f}  "
      f"median {psku['last_d'].median():.0f}  max {psku['last_d'].max():.0f}")
print(f"  per-SKU ACTIVE span (first->last cure) median {psku['span_d'].median():.0f} d "
      f"(level-load => each SKU spans the WHOLE month)")

# ================================================================= SIDE BY SIDE
print("\n=== LEVEL-LOAD vs CAMPAIGN signature ===")
print(f"{'':22s}{'PLANT':>12s}{'OURS':>12s}")
print(f"{'makespan (d)':22s}{p_cd[1.0]:>12.1f}{our_make:>12.1f}")
print(f"{'tail 90->100% (d)':22s}{p_cd[1.0]-p_cd[0.9]:>12.1f}{our_cd[1.0]-our_cd[0.9]:>12.1f}")
print(f"{'SKU active span med(d)':22s}{psku['span_d'].median():>12.0f}{sku['span_d'].median():>12.0f}")
print(f"{'presses/SKU median':22s}{psku['presses'].median():>12.0f}{sku['presses'].median():>12.0f}")
print(f"{'presses/SKU max':22s}{psku['presses'].max():>12.0f}{sku['presses'].max():>12.0f}")

# join our tail SKUs to plant presses-used (are we under-spreading the tail SKUs?)
# map our long skuCode -> short via last 3-4 digit code where possible
print("\n=== the tail SKUs: how many presses do WE give them vs the PLANT ===")
def code(s):
    m = re.findall(r"(\d{3,4})", str(s)); return m[-1] if m else None
sku["code"] = sku["skuCode"].map(code)
psku["code"] = psku["ItemName"].map(code)
merged = tail.assign(code=tail["skuCode"].map(code)).merge(
    psku[["code", "presses", "qty", "span_d"]].rename(
        columns={"presses": "plant_presses", "qty": "plant_qty", "span_d": "plant_span_d"}),
    on="code", how="left")
print(merged[["skuCode", "code", "last_d", "qty", "presses", "plant_presses",
              "plant_qty", "plant_span_d"]].head(15).to_string(index=False))
