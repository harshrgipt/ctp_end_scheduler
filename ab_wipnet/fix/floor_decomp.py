"""floor_decomp.py -- WHY is earliest > due for 154 lots? kit_ready, or schedule-open?"""
import pandas as pd, numpy as np
R = "outputs2/"
dbg = pd.read_csv(R + "building_debug.csv", parse_dates=["earliest", "due", "start"])
lots = pd.read_csv(R + "phase2_lots_updated.csv")
dur = dict(zip(lots["lot_id"], pd.to_numeric(lots["duration_hours"], errors="coerce").fillna(0)))
dbg["dur_h"] = dbg["lid"].map(dur).fillna(0.0)

OPEN = dbg["earliest"].min()
print(f"SCHEDULE_OPEN (min earliest observed) = {OPEN}")
D = dbg.dropna(subset=["due"]).copy()
bad = D[D["due"] <= D["earliest"]].copy()
print(f"\nempty-window lots: {len(bad)}   hours {bad['dur_h'].sum():.1f}")

# is `earliest` == OPEN (i.e. driven by schedule-open) or later (driven by kit_ready)?
tol = pd.Timedelta("1h")
bad["earliest_is_open"] = (bad["earliest"] - OPEN).abs() < tol
print(f"\n  of those, earliest == SCHEDULE_OPEN (so it is the DUE DATE that is early,")
print(f"  i.e. the press wants it at/near t0 -- covered by opening GT WIP):")
print(f"     {bad['earliest_is_open'].sum()} lots, {bad[bad['earliest_is_open']]['dur_h'].sum():.1f} h")
print(f"\n  earliest > SCHEDULE_OPEN (so KIT_READY -- upstream material -- is the binder):")
k = bad[~bad["earliest_is_open"]]
print(f"     {len(k)} lots, {k['dur_h'].sum():.1f} h")
if len(k):
    k = k.copy()
    k["short_h"] = (k["earliest"] - k["due"]).dt.total_seconds() / 3600
    print(f"     how late is material vs the press need?  "
          f"median {k['short_h'].median():.1f} h, max {k['short_h'].max():.1f} h")
    print(k.nlargest(8, "short_h")[["lid", "code", "earliest", "due", "dur_h", "short_h"]].to_string(index=False))

print("\n" + "=" * 70)
print("DUE-DATE distribution of the empty-window lots (when does the press want them?)")
print("=" * 70)
bad["due_day"] = bad["due"].dt.floor("D")
print(bad.groupby("due_day")["dur_h"].agg(["count", "sum"]).round(1).head(12).to_string())
