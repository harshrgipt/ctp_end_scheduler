#!/usr/bin/env python3
"""diag_floor.py -- what is the STRUCTURAL FLOOR on over-age?

A green-tyre LOT is one batch that finishes at ONE instant F. It then feeds N press
blocks. If the LAST block it feeds runs more than 24 h after F, those tyres are
over-age NO MATTER WHEN YOU BUILD. Re-timing (the loop) cannot fix that; only
SPLITTING the lot can.

So: how much of the remaining over-age is re-timing (fixable by the loop) and how much
is lot-span (fixable only by lot sizing / a WIP rope)?
"""
from __future__ import annotations
import sys, pathlib
import pandas as pd
import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent
OUT = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "outputs2"
H = 3600.0
SHELF = 24.0

cur = pd.read_csv(OUT / "phase6_curing_revision_updated.csv",
                  parse_dates=["startTime", "endTime", "kit_ready", "kit_oldest"])
cur["qty"] = pd.to_numeric(cur["qty"], errors="coerce").fillna(0)
p5 = pd.read_csv(OUT / "phase5_schedule_updated.csv",
                 parse_dates=["scheduled_start", "scheduled_finish"])
lots = pd.read_csv(OUT / "phase2_lots_updated.csv", low_memory=False)
lb = pd.read_csv(OUT / "phase2_lot_blocks_updated.csv.gz", low_memory=False)
lb["bid"] = lb["block_id"].astype(str).str.lstrip("B").astype(int)

BUILD = p5["department"].astype(str).str.upper().str.contains("BUILD|TBM", na=False)
gtl = p5[BUILD].copy()
fin = gtl.groupby("lot_id")["scheduled_finish"].max()
qty = lots.set_index("lot_id")["lot_qty"].to_dict()
cs = cur.set_index("block_id")["startTime"]

x = lb[lb["lot_id"].isin(set(fin.index))].copy()
x["blk_start"] = x["bid"].map(cs)
x = x.dropna(subset=["blk_start"])
x["dq"] = pd.to_numeric(x["demand_qty"], errors="coerce").fillna(0)

g = x.groupby("lot_id").agg(first=("blk_start", "min"), last=("blk_start", "max"),
                            n=("bid", "nunique"), q=("dq", "sum"))
g["fin"] = g.index.map(fin)
g["lot_qty"] = g.index.map(qty)
g["span_h"] = (g["last"] - g["first"]).dt.total_seconds() / H
g["to_first_h"] = (g["first"] - g["fin"]).dt.total_seconds() / H
g["to_last_h"] = (g["last"] - g["fin"]).dt.total_seconds() / H

print("=" * 78)
print(f"  STRUCTURAL FLOOR ON OVER-AGE   ({OUT})")
print("=" * 78)
print(f"  green-tyre LOTS: {len(g):,}   blocks fed per lot: median {g['n'].median():.0f} "
      f"| p90 {g['n'].quantile(.9):.0f} | max {g['n'].max():.0f}")
print()
print("  CONSUMPTION SPAN of ONE lot (first block it feeds -> last block it feeds):")
print(f"    median {g['span_h'].median():.1f} h | p75 {g['span_h'].quantile(.75):.1f} h | "
      f"p90 {g['span_h'].quantile(.9):.1f} h | max {g['span_h'].max():.1f} h")
w = g["lot_qty"].fillna(0)
over = g["span_h"] > SHELF
print(f"    LOTS whose consumption span EXCEEDS the 24 h shelf life: "
      f"{100*over.mean():.1f}% of lots, {100*w[over].sum()/w.sum():.1f}% of tyres")
print()
print("  ==> THOSE TYRES CANNOT BE MADE FRESH BY RE-TIMING. The lot finishes at ONE")
print("      instant; its last consumer is >24 h later. Only SPLITTING the lot (or a")
print("      WIP rope that refuses to build so far ahead) can fix them.")
print()
print(f"  Even with PERFECT JIT (lot finishes exactly min_aging before its FIRST block),")
print(f"  the unavoidable over-age would be, tyre-weighted:")
# lower bound: assume lot finishes right before first block; a tyre consumed at block b
# is (b - first) old.  Over-age iff (b - first) > SHELF.
tot = x["dq"].sum()
x["first"] = x["lot_id"].map(g["first"])
x["age_if_perfect_jit"] = (x["blk_start"] - x["first"]).dt.total_seconds() / H
lbnd = x.loc[x["age_if_perfect_jit"] > SHELF, "dq"].sum()
print(f"      {lbnd:,.0f} of {tot:,.0f} tyres = {100*lbnd/tot:.1f}%   <-- THE FLOOR")
print()
print("  ACTUAL now:")
gg = cur[cur["green_age_h"].notna()]
print(f"      {gg.loc[gg['green_age_h']>SHELF,'qty'].sum():,.0f} of "
      f"{gg['qty'].sum():,.0f} tyres = "
      f"{100*gg.loc[gg['green_age_h']>SHELF,'qty'].sum()/gg['qty'].sum():.1f}%")
print()
print("  JIT ERROR (lot finish -> FIRST block it feeds).  This is what the loop fixes.")
print(f"    median {g['to_first_h'].median():.1f} h | p90 {g['to_first_h'].quantile(.9):.1f} h "
      f"| max {g['to_first_h'].max():.1f} h")
print(f"    lots finishing >24 h before their FIRST consumer: {100*(g['to_first_h']>SHELF).mean():.1f}%")
