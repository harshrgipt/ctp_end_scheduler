"""trace.py -- what ACTUALLY drives the makespan? Trace the critical presses."""
import pandas as pd, numpy as np
R = "outputs2/"
H0 = pd.Timestamp("2026-06-01 07:00")
cure = pd.read_csv(R + "phase6_curing_revision_updated.csv", parse_dates=["startTime", "endTime"])
dbg = pd.read_csv(R + "building_debug.csv", parse_dates=["earliest", "due", "start"])
lots = pd.read_csv(R + "phase2_lots_updated.csv")
sch = pd.read_csv(R + "phase5_schedule_updated.csv", parse_dates=["scheduled_start", "scheduled_finish"])

cure["pressNo"] = cure["pressNo"].astype(str)
ends = cure.groupby("pressNo")["endTime"].max().sort_values(ascending=False)
work = cure.groupby("pressNo").apply(
    lambda x: (x["endTime"] - x["startTime"]).dt.total_seconds().sum() / 3600, include_groups=False)
print("=" * 78)
print("TOP 15 LATEST-FINISHING PRESSES  (these ARE the makespan)")
print("=" * 78)
t = pd.DataFrame({"end": ends, "work_h": work.reindex(ends.index)})
t["end_h"] = (t["end"] - H0).dt.total_seconds() / 3600
t["starve_h"] = t["end_h"] - t["work_h"]
t["end_d"] = t["end_h"] / 24
print(t.head(15).round(1).to_string())
print(f"\n  MAKESPAN = {t['end_h'].max():.1f} h = {t['end_h'].max()/24:.2f} d")
print(f"  FLOOR (max work, zero starve) = {work.max():.1f} h = {work.max()/24:.2f} d")
print(f"\n  How many presses finish after 30 d (720 h)? "
      f"{(t['end_h']>720).sum()} of {len(t)}")
print(f"  How many after 35 d (840 h)? {(t['end_h']>840).sum()}")

print()
print("=" * 78)
print("WHICH SKU do the late presses wait for? (last cure job on each late press)")
print("=" * 78)
late = t.head(12).index.tolist()
for p in late[:6]:
    g = cure[cure["pressNo"] == p].sort_values("startTime")
    lastj = g.iloc[-1]
    print(f"  press {p}: last job SKU {lastj['skuCode']} "
          f"{lastj['startTime']} -> {lastj['endTime']}")

print()
print("=" * 78)
print("THE TWO SKUs IN EVERY BIG GAP: 1D25215013008SXC1T / 1325217613082TUNE0")
print("=" * 78)
for sku in ["1D25215013008SXC1T", "1D25215013008SXC10", "1325217613082TUNE0"]:
    c = cure[cure["skuCode"].astype(str) == sku]
    if not len(c): continue
    print(f"\n  SKU {sku}: {len(c)} cure jobs on {c['pressNo'].nunique()} presses, "
          f"qty {c['qty'].sum():,.0f}")
    print(f"     cure window {c['startTime'].min()} -> {c['endTime'].max()}")
    # its GT lots
    g = dbg[dbg["code"].astype(str).str.contains(sku[:0] or "ZZZ", na=False)]

# map GT code -> sku via phase2 lot_skus
try:
    ls = pd.read_csv(R + "phase2_lot_skus_updated.csv")
    print("\n  phase2_lot_skus cols:", list(ls.columns))
    for sku in ["1D25215013008SXC1T", "1325217613082TUNE0"]:
        rows = ls[ls.astype(str).apply(lambda r: r.str.contains(sku, na=False)).any(axis=1)]
        lids = set(rows["lot_id"]) if "lot_id" in rows else set()
        d = dbg[dbg["lid"].isin(lids)]
        if len(d):
            print(f"\n  === GT lots for SKU {sku} ===")
            print(d[["lid", "code", "earliest", "due", "start", "machine"]].to_string(index=False))
            d2 = d.copy()
            d2["late_h"] = (d2["start"] - d2["due"]).dt.total_seconds() / 3600
            print(f"     build LATENESS vs press need: median {d2['late_h'].median():.1f} h "
                  f"max {d2['late_h'].max():.1f} h")
            el = lots[lots["lot_id"].isin(lids)][["lot_id", "machines", "duration_hours"]]
            print(el.to_string(index=False))
except Exception as e:
    print("  lot_skus join failed:", e)
