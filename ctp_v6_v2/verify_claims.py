#!/usr/bin/env python3
"""verify_claims.py -- reproduce EVERY number in the diagnosis, from OUTPUT FILES only.

Nothing here is taken on trust. Each block prints MEASURED vs [CLAIM].
Usage: python verify_claims.py [outputs2_dir]

KEY FACT ESTABLISHED HERE (and needed by any fix):
  phase2/phase1b block_id is "B%04d" = the row's POSITION in the plan filtered by
  (SKUCode != CHANGEOVER) & (qty > 0).  phase6's block_id is an INT built by the
  IDENTICAL filter and the IDENTICAL order.  They are THE SAME BLOCK -- the only
  difference is the string prefix.  This is asserted below, not assumed.
"""
from __future__ import annotations
import sys, pathlib
import pandas as pd
import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent
OUT = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "outputs2"
INP = ROOT / "inputs"
H = 3600.0
GT_SHELF_H = 24.0

# ---------------------------------------------------------------- load
plan = pd.read_csv(INP / "plan.csv")
plan["startTime"] = pd.to_datetime(plan["startTime"], errors="coerce")
plan["endTime"] = pd.to_datetime(plan["endTime"], errors="coerce")
plan["qty"] = pd.to_numeric(plan["qty"], errors="coerce").fillna(0).astype(int)
plan["skuCode"] = plan["skuCode"].astype(str).str.strip()
plan["pressNo"] = plan["pressNo"].astype(str).str.strip()
plan = plan[(plan["skuCode"].str.upper() != "CHANGEOVER") & (plan["qty"] > 0)] \
         .reset_index(drop=True)
plan["block_id"] = range(len(plan))

cur = pd.read_csv(OUT / "phase6_curing_revision_updated.csv")
for c in ("startTime", "endTime", "kit_ready", "kit_oldest"):
    cur[c] = pd.to_datetime(cur[c], errors="coerce")
cur["pressNo"] = cur["pressNo"].astype(str).str.strip()
cur["qty"] = pd.to_numeric(cur["qty"], errors="coerce").fillna(0)

p5 = pd.read_csv(OUT / "phase5_schedule_updated.csv")
p5["scheduled_start"] = pd.to_datetime(p5["scheduled_start"], errors="coerce")
p5["scheduled_finish"] = pd.to_datetime(p5["scheduled_finish"], errors="coerce")

lots = pd.read_csv(OUT / "phase2_lots_updated.csv", low_memory=False)
lb = pd.read_csv(OUT / "phase2_lot_blocks_updated.csv.gz", low_memory=False)
lb["bid"] = lb["block_id"].astype(str).str.lstrip("B").astype(int)

# PROVE the two block_id namespaces are the same blocks.
psku = plan.set_index("block_id")["skuCode"]
chk = lb.assign(plan_sku=lb["bid"].map(psku))
bad = chk[chk["plan_sku"].notna() & (chk["plan_sku"] != chk["sku"])]
print(f"  block_id namespace check: {len(bad):,} of {len(chk):,} lot_block rows disagree with "
      f"the plan's SKU at that position  (must be 0)")
assert len(bad) == 0, "block_id namespaces do NOT align -- every linkage below is invalid"

print("=" * 78)
print("  A. PRESS COLD START / IDLE")
print("=" * 78)
print(f"  press blocks: plan {len(plan):,} | phase6 {len(cur):,}")
pl_first = plan.groupby("pressNo")["startTime"].min()
p6_first = cur.groupby("pressNo")["startTime"].min()
j = pd.DataFrame({"plan_first": pl_first, "p6_first": p6_first}).dropna()
j["late_h"] = (j["p6_first"] - j["plan_first"]).dt.total_seconds() / H
print(f"  presses: {len(j)} | first-block slip (h): median {j['late_h'].median():.1f}  "
      f"mean {j['late_h'].mean():.1f}  max {j['late_h'].max():.1f}")
print(f"  presses starting > 24 h late: {(j['late_h'] > 24).sum()} | > 48 h late: "
      f"{(j['late_h'] > 48).sum()}")
if "4833" in j.index:
    r = j.loc["4833"]
    print(f"  press 4833: plan {r['plan_first']} -> revised {r['p6_first']} = "
          f"{r['late_h']:.1f} h late   [CLAIM 55 h]")

# idle EXCLUDING the changeover windows phase6 itself reserves (they are not idle)
cw = pd.read_csv(OUT / "phase6_changeover_windows.csv")
cw["pressNo"] = cw["pressNo"].astype(str).str.strip()
co_h = cw.groupby("pressNo")["hours"].sum()
rows = []
for press, g in cur.sort_values("startTime").groupby("pressNo"):
    busy = (g["endTime"] - g["startTime"]).dt.total_seconds().sum() / H
    span = (g["endTime"].max() - g["startTime"].min()).total_seconds() / H
    rows.append((press, span, busy, span - busy - float(co_h.get(press, 0.0))))
pi = pd.DataFrame(rows, columns=["press", "span_h", "busy_h", "idle_h"]).set_index("press")
pi["idle_h"] = pi["idle_h"].clip(lower=0)
print(f"  IDLE INSIDE a press's own span (changeover windows removed):")
print(f"    presses with < 1 h idle: {(pi['idle_h'] < 1).sum()} of {len(pi)}   [CLAIM 51 of 86]")
print(f"    idle_h: median {pi['idle_h'].median():.2f}  mean {pi['idle_h'].mean():.2f}  "
      f"max {pi['idle_h'].max():.1f}")
print(f"    span_h: median {pi['span_h'].median():.1f}  max {pi['span_h'].max():.1f}")
if "4833" in pi.index:
    print(f"    press 4833: span {pi.loc['4833','span_h']:.1f} h  busy {pi.loc['4833','busy_h']:.1f} h  "
          f"idle {pi.loc['4833','idle_h']:.2f} h   [CLAIM 718 h, zero gaps]")

print()
print("=" * 78)
print("  B. THE SLIDE -- phase6 re-times blocks phase5 was never told about")
print("=" * 78)
o_start = plan.set_index("block_id")["startTime"]
cur["orig_start"] = cur["block_id"].map(o_start)
cur["slide_h"] = (cur["startTime"] - cur["orig_start"]).dt.total_seconds() / H
moved = cur[cur["slide_h"] > 1e-9]
print(f"  blocks SLID LATER: {len(moved):,} of {len(cur):,}   [CLAIM 6,309 of 6,975]")
print(f"  slide_h  median {moved['slide_h'].median():.1f}  mean {moved['slide_h'].mean():.1f}  "
      f"p90 {moved['slide_h'].quantile(.9):.1f}  max {moved['slide_h'].max():.1f}"
      f"   [CLAIM median 47.8, max 72.0]")
print(f"  blocks moved EARLIER than plan: {(cur['slide_h'] < -1e-9).sum()}  (must be 0 -- "
      f"phase6 only ever pushes later)")

print()
print("=" * 78)
print("  C. WHAT ACTUALLY DELAYED EACH BLOCK  (vs its ORIGINAL start)")
print("=" * 78)
c2 = cur.sort_values(["pressNo", "startTime"]).copy()
c2["prev_end"] = c2.groupby("pressNo")["endTime"].shift(1)


def classify(r):
    cs, orig, kr, pe = r["startTime"], r["orig_start"], r["kit_ready"], r["prev_end"]
    if pd.isna(cs) or pd.isna(orig):
        return "?"
    if cs <= orig + pd.Timedelta(seconds=1):
        return "ON TIME (not delayed)"
    kbind = pd.notna(kr) and abs((cs - kr).total_seconds()) < 2
    pbind = pd.notna(pe) and abs((cs - pe).total_seconds()) < 2
    if pbind and kbind:
        return "PRESS QUEUE" if pe >= kr else "KIT"
    if pbind:
        return "PRESS QUEUE"
    if kbind:
        return "KIT"
    return "BLOCKED WINDOW (changeover)"


c2["blocker"] = c2.apply(classify, axis=1)
bl = c2.groupby("blocker").agg(blocks=("block_id", "count"), tyres=("qty", "sum"))
bl["pct_blocks"] = (100 * bl["blocks"] / len(c2)).round(1)
print(bl.to_string())
print("  [CLAIM  PRESS QUEUE 6,731 (96.5%) / 354,436 tyres | KIT 181 (2.6%) | ON TIME 63]")
d = c2[c2["blocker"] != "ON TIME (not delayed)"]
print(f"  OF THE DELAYED BLOCKS ONLY: press-queue "
      f"{100*(d['blocker']=='PRESS QUEUE').mean():.1f}%   kit {100*(d['blocker']=='KIT').mean():.1f}%")
w = c2[c2["kit_ready"].notna()].copy()
w["wait_h"] = ((w["startTime"] - w[["kit_ready", "orig_start"]].max(axis=1))
               .dt.total_seconds() / H).clip(lower=0)
print(f"  wait for the PRESS after the kit was ready: median {w['wait_h'].median():.1f} h | "
      f">1 h: {100*(w['wait_h']>1).mean():.1f}%   [CLAIM median 36.2 h, 96%]")

print()
print("=" * 78)
print("  D. THE HEADLINE -- GREEN-TYRE AGE AT THE PRESS")
print("=" * 78)


def age_report(df, col, lab):
    a = df[df[col].notna()]
    if not len(a):
        print(f"  [{lab}] no data")
        return
    tq = a["qty"].sum()
    over = a.loc[a[col] > GT_SHELF_H, "qty"].sum()
    ss = a.sort_values(col)
    cwt = ss["qty"].cumsum() / tq
    med = ss.loc[(cwt >= .5).idxmax(), col]
    p90 = ss.loc[(cwt >= .9).idxmax(), col]
    print(f"  [{lab}] qty-wtd median {med:.1f} h | p90 {p90:.1f} h | worst {a[col].max():.1f} h")
    print(f"        OVER {GT_SHELF_H:.0f} h: {over:,.0f} of {tq:,.0f} tyres = {100*over/tq:.1f}%")


age_report(cur, "green_age_h", "age of the OLDEST tyre in the kit")
age_report(cur, "green_age_newest_h", "age of the NEWEST tyre in the kit")
print("  [CLAIM 247,122 / 333,274 = 74.1% | median 41.8 | p90 65.0 | worst 95.8]")
g = cur[cur["green_age_h"].notna()]
pp = g.groupby("pressNo").apply(
    lambda x: x.loc[x["green_age_h"] > GT_SHELF_H, "qty"].sum() / max(x["qty"].sum(), 1),
    include_groups=False)
print(f"  presses with >50% of tyres over-age: {(pp > .5).sum()} of {len(pp)}   [CLAIM 78 of 85]")

print()
print("=" * 78)
print("  E. THE TWO 'DISPROVED' THEORIES -- independently re-tested")
print("=" * 78)
BUILD = p5["department"].astype(str).str.upper().str.contains("BUILD|TBM", na=False)
gtl = p5[BUILD].copy()
lot_q = lots.set_index("lot_id")["lot_qty"].to_dict()
print(f"  building (TBM) lots placed by phase5: {gtl['lot_id'].nunique():,}")

# GT stock over time.  Seed = opening WIP phase6 actually seeded (F5).
wr = pd.read_csv(OUT / "phase6_wip_reconciliation.csv")
seed = float(pd.to_numeric(wr["f5_seeded"], errors="coerce").fillna(0).sum())
ev = [(gtl["scheduled_finish"].min() - pd.Timedelta(hours=1), seed)]
for lid, fin in zip(gtl["lot_id"], gtl["scheduled_finish"]):
    ev.append((fin, float(lot_q.get(lid, 0))))
for t, qq in zip(cur["startTime"], cur["qty"]):
    ev.append((t, -float(qq)))
e = pd.DataFrame(ev, columns=["t", "dq"]).dropna().sort_values("t")
e["stock"] = e["dq"].cumsum()
thru = cur["qty"].sum() / ((cur["endTime"].max() - cur["startTime"].min()).total_seconds() / H)
print(f"  opening WIP seeded by phase6 : {seed:,.0f} tyres")
print(f"  GT stock (tyres): median {e['stock'].median():,.0f}  p90 {e['stock'].quantile(.9):,.0f}"
      f"  max {e['stock'].max():,.0f}  min {e['stock'].min():,.0f}")
print(f"  press throughput: {thru:,.0f} tyres/h")
print(f"  LITTLE'S LAW  age = WIP/throughput = {e['stock'].median():,.0f}/{thru:,.0f} = "
      f"{e['stock'].median()/thru:.1f} h      <- CLAIM 'stock is only 3-14 h'")
print(f"  A 45 h mean age would need {45*thru:,.0f} tyres of stock. Actual max is "
      f"{e['stock'].max():,.0f}.  ===> THE AGE IS NOT A STOCK PILE-UP.")

# lot -> the blocks it feeds
gtl_fin = gtl.groupby("lot_id")["scheduled_finish"].max()
gt_lot_ids = set(gtl_fin.index)
lbg = lb[lb["lot_id"].isin(gt_lot_ids)].copy()
cs = cur.set_index("block_id")["startTime"]
lbg["blk_start"] = lbg["bid"].map(cs)
lbg["fin"] = lbg["lot_id"].map(gtl_fin)
lbg = lbg.dropna(subset=["blk_start", "fin"])
agg = lbg.groupby("lot_id").agg(first=("blk_start", "min"), last=("blk_start", "max"),
                                nblk=("bid", "nunique"))
agg["fin"] = agg.index.map(gtl_fin)
agg["to_first_h"] = (agg["first"] - agg["fin"]).dt.total_seconds() / H
agg["to_last_h"] = (agg["last"] - agg["fin"]).dt.total_seconds() / H
print(f"  blocks fed per GT lot: median {agg['nblk'].median():.0f}   [CLAIM ~6]")
print(f"  lot finish -> FIRST block it feeds : median {agg['to_first_h'].median():.1f} h  "
      f"[CLAIM 33.0]")
print(f"  lot finish -> LAST  block it feeds : median {agg['to_last_h'].median():.1f} h  "
      f"[CLAIM 41.3]")
print(f"  lot-size effect (last - first)     : median "
      f"{(agg['to_last_h']-agg['to_first_h']).median():.1f} h  [CLAIM 8.4]")
print(f"  LOTS DEAD BEFORE THEIR FIRST CONSUMER (>24 h): "
      f"{100*(agg['to_first_h']>GT_SHELF_H).mean():.1f}%   [CLAIM 23.1%]")

# campaign / span test
sk = lb[lb["lot_id"].isin(gt_lot_ids)].copy()
sk["blk_start"] = sk["bid"].map(cs)
sk["fin"] = sk["lot_id"].map(gtl_fin)
bs = sk.groupby("sku").agg(b_min=("fin", "min"), b_max=("fin", "max"),
                           c_min=("blk_start", "min"), c_max=("blk_start", "max"))
print(f"  building span per SKU: median "
      f"{((bs['b_max']-bs['b_min']).dt.total_seconds()/86400).median():.1f} d  [CLAIM 16.8]")
print(f"  curing   span per SKU: median "
      f"{((bs['c_max']-bs['c_min']).dt.total_seconds()/86400).median():.1f} d  [CLAIM 20.3]")

print()
print("=" * 78)
print("  F. BASELINE KPIs")
print("=" * 78)
T0 = pd.Timestamp("2026-06-01 07:00:00")
end = cur["endTime"].max()
mk = (end - T0).total_seconds() / 86400
print(f"  makespan (T0 -> last cure end): {mk:.2f} d  [CLAIM 32.66]   last end {end}")
tq = cur["qty"].sum()
for d_ in (30, 31, 32, 33):
    done = cur.loc[cur["endTime"] <= T0 + pd.Timedelta(days=d_), "qty"].sum()
    print(f"  cured by day {d_}: {100*done/tq:.2f}%   [CLAIM d30 95.57, d31 97.84]")
