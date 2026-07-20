"""
measure_gt_age.py -- one consistent green-tyre age + makespan readout.

Reads outputs2/phase6_curing_revision_updated.csv and reports, from the
phase6 per-SKU FIFO pool `green_age_h` column (the physical age of the OLDEST
tyre in each block's draw at the moment the press runs):

  * physical median green-tyre age at press
  * OVER-24h % and count  (plant-real aging_master shelf life)
  * OVER-48h % and count  (the user OPERATING value)
  * makespan (first press start -> last press end)
  * "cured from nothing" blocks/tyres (no measurable kit)

This is threshold-independent of config (it computes both 24 and 48), so
before/after is apples-to-apples regardless of green_tyre_max_age_h.

    python measure_gt_age.py
"""
import os, pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
O = os.path.join(HERE, "outputs2")

p6 = pd.read_csv(os.path.join(O, "phase6_curing_revision_updated.csv"),
                 parse_dates=["startTime", "endTime"])

g = p6[p6.green_age_h.notna()].copy()
g["age"] = pd.to_numeric(g.green_age_h, errors="coerce")
gg = g[g.age.notna()]
tot_q = gg.qty.sum()

def over(h):
    q = gg.loc[gg.age > h, "qty"].sum()
    return q, 100.0 * q / tot_q if tot_q else 0.0

o24, p24 = over(24)
o48, p48 = over(48)
noage = p6[(p6.green_age_h.isna()) & (p6.qty > 0)]

start = pd.to_datetime(p6.startTime, errors="coerce").min()
end = pd.to_datetime(p6.endTime, errors="coerce").max()
makespan_d = (end - start).total_seconds() / 86400.0

print("=" * 70)
print("GREEN-TYRE AGE + MAKESPAN  (phase6 per-SKU FIFO pool, physical age)")
print("=" * 70)
print(f"  blocks with measurable kit : {len(gg):,}   tyres: {tot_q:,.0f}")
print(f"  physical MEDIAN age at press: {gg.age.median():.1f} h")
print(f"  physical MEAN   age at press: {gg.age.mean():.1f} h")
print(f"  OVER 24h (plant-real)       : {o24:,.0f} tyres = {p24:.1f}%")
print(f"  OVER 48h (user operating)   : {o48:,.0f} tyres = {p48:.1f}%")
print(f"  cured from nothing (no kit) : {len(noage):,} blocks / {noage.qty.sum():,.0f} tyres")
print(f"  makespan                    : {start}  ->  {end}   ({makespan_d:.2f} d)")
print("=" * 70)
