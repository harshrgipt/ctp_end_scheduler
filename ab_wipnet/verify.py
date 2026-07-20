"""Post-fix verification: IL5 front-loading, the 441 under-build, the 6-tyre double count,
net demand by item type. Usage: verify.py <base_tree> <fix_tree>"""
import sys, re
import pandas as pd, numpy as np
B, F = sys.argv[1], sys.argv[2]
H0 = pd.Timestamp("2026-06-01 07:00")


def load(t, f):
    d = pd.read_csv(f"{t}/outputs2/{f}")
    d["need_by"] = pd.to_datetime(d["need_by"], errors="coerce")
    d["h"] = (d["need_by"] - H0).dt.total_seconds() / 3600
    d["demand_qty"] = pd.to_numeric(d["demand_qty"], errors="coerce").fillna(0)
    return d


g = load(B, "phase1_demand_updated.csv.gz")
nb = load(B, "phase1_demand_NET_updated.csv.gz")
nf = load(F, "phase1_demand_NET_updated.csv.gz")

print("=" * 78)
print("IL5 & friends -- NET demand in the FIRST 24 h (the cold-start gate)")
print("=" * 78)
print(f"{'item':10s} {'GROSS 24h':>11s} {'BASE net 24h':>13s} {'FIX net 24h':>12s}   verdict")
for it in ["IL5", "S53", "T15", "PCRT15", "B278"]:
    q = lambda d: d[(d.item_code == it) & (d.h <= 24)]["demand_qty"].sum()
    a, b, c = q(g), q(nb), q(nf)
    print(f"{it:10s} {a:11,.0f} {b:13,.0f} {c:12,.0f}   "
          f"{'COVERED BY FLOOR STOCK' if c < 1 else 'still needs mixing'}")

print()
print("=" * 78)
print("NET DEMAND BY ITEM TYPE -- BASE vs FIX")
print("=" * 78)
it = pd.read_csv(f"{B}/inputs/itemtype_master.csv")
m = {str(c).strip(): str(t).strip() for c, t in zip(it["ItemCode"], it["ItemType"])}
for d in (g, nb, nf):
    d["t"] = d["item_code"].map(m).fillna("(unknown)")
gg = g.groupby("t")["demand_qty"].sum()
bb = nb.groupby("t")["demand_qty"].sum()
ff = nf.groupby("t")["demand_qty"].sum()
t = pd.DataFrame({"gross": gg, "base_net": bb, "fix_net": ff}).fillna(0)
t["delta"] = t["fix_net"] - t["base_net"]
t = t.sort_values("gross", ascending=False).head(14)
print(t.to_string(float_format=lambda x: f"{x:,.0f}"))
print(f"\nTOTAL   gross={g['demand_qty'].sum():,.0f}  base_net={nb['demand_qty'].sum():,.0f}  "
      f"fix_net={nf['demand_qty'].sum():,.0f}  delta={nf['demand_qty'].sum()-nb['demand_qty'].sum():+,.0f}")
print(f"rows    gross={len(g):,}  base_net={len(nb):,}  fix_net={len(nf):,}")

print()
print("=" * 78)
print("GREEN TYRES: the 441 under-build and the 6-tyre double count")
print("=" * 78)
for tag, tree in (("BASE", B), ("FIX", F)):
    r = pd.read_csv(f"{tree}/outputs2/phase6_wip_reconciliation.csv")
    under = r[r["p1c_netted"] > r["f5_seeded"] + 0.5]
    over = r[(r["f5_seeded"] > r["p1c_netted"] + 0.5) & (r["gross_demand"] > 0.5)]
    print(f"{tag:5s} p1c_netted={r['p1c_netted'].sum():>8,.0f}  f5_seeded={r['f5_seeded'].sum():>8,.0f}")
    print(f"      NETTED-but-NOT-SEEDED (under-build, expired stock): "
          f"{(under['p1c_netted']-under['f5_seeded']).sum():>7,.0f} tyres on {len(under)} codes")
    print(f"      SEEDED-but-NOT-NETTED *with demand* (DOUBLE COUNT): "
          f"{(over['f5_seeded']-over['p1c_netted']).sum():>7,.0f} tyres on {len(over)} codes  "
          f"{list(over['gt_code'])}")
