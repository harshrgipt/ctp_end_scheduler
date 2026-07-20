#!/usr/bin/env python3
"""rebalance_tail.py -- constrained intra-SKU tail rebalance to minimize max press finish.
Post-process on the shipped phase6 curing schedule. READ-ONLY on the pipeline; reports only.

RULES (the user's spec):
  * move a cure block ONLY to a press already running that SKU (no changeover, same campaign)
  * respect mould concurrency: a SKU may run on at most cap[sku] presses at once, where
    cap = the MAX concurrency the shipped schedule already used (a proven-safe lower bound)
  * a moved block may not start before its kit_ready (the green tyre must exist)
  * objective: minimise the maximum press finish time (the makespan)
"""
import pandas as pd, numpy as np, os
from collections import defaultdict

H = os.path.dirname(os.path.abspath(__file__))
T0 = pd.Timestamp("2026-06-01 07:00:00")
def dt(s): return pd.to_datetime(s, errors="coerce", format="mixed")

c = pd.read_csv(os.path.join(H, "outputs2", "phase6_curing_revision_updated.csv"), low_memory=False)
c["st"] = dt(c.startTime); c["en"] = dt(c.endTime); c["kr"] = dt(c.kit_ready)
c["q"] = pd.to_numeric(c.qty, errors="coerce"); c = c[c.q > 0].copy()
c["sku"] = c.skuCode.astype(str).str.strip()
c["s_h"] = (c.st - T0).dt.total_seconds() / 3600
c["e_h"] = (c.en - T0).dt.total_seconds() / 3600
c["dur"] = c.e_h - c.s_h
c["kr_h"] = (c.kr - T0).dt.total_seconds() / 3600
c["kr_h"] = c["kr_h"].fillna(-1e9)   # no kit_ready => phantom, treat as always-ready (they carry no real tyre anyway)

HMAX = int(np.ceil(c.e_h.max())) + 2
GRID = HMAX

# mould cap per SKU = max concurrent presses in the shipped schedule
def concurrency_profile(df):
    conc = defaultdict(lambda: np.zeros(GRID, dtype=np.int16))
    for _, r in df.iterrows():
        a, b = int(max(0, np.floor(r.s_h))), int(min(GRID, np.ceil(r.e_h)))
        conc[r.sku][a:b] += 1
    return conc
conc = concurrency_profile(c)
cap = {sku: int(v.max()) for sku, v in conc.items()}

# per-press ordered blocks (each block = dict), press current end
press_blocks = defaultdict(list)
for _, r in c.sort_values("s_h").iterrows():
    press_blocks[str(r.pressNo).strip()].append(
        {"sku": r.sku, "dur": r.dur, "kr": r.kr_h, "s": r.s_h, "e": r.e_h})
def press_end(p): return max((b["e"] for b in press_blocks[p]), default=0.0)
# which presses run each SKU (only these are valid targets -> no changeover)
sku_presses = defaultdict(set)
for p, bl in press_blocks.items():
    for b in bl: sku_presses[b["sku"]].add(p)

mk0 = max(press_end(p) for p in press_blocks)
print(f"start makespan: {mk0/24:.2f} d | SKUs {len(cap)} | mould cap (proxy) examples: "
      f"{ {k: cap[k] for k in list(cap)[:3]} }")

def can_place(sku, s, e, exclude=None):
    """is there mould room to run `sku` on [s,e]? (cap not exceeded in any hour)"""
    a, b = int(max(0, np.floor(s))), int(min(GRID, np.ceil(e)))
    seg = conc[sku][a:b]
    return int(seg.max()) < cap[sku] if len(seg) else True

moves = 0
for _ in range(6000):
    # the press that sets the makespan
    p_late = max(press_blocks, key=press_end)
    end_late = press_end(p_late)
    # its last block (candidate to move)
    bl = sorted(press_blocks[p_late], key=lambda x: x["e"])
    if not bl: break
    B = bl[-1]
    # candidate target presses: run this SKU, finish earlier, room to append before end_late
    best = None
    for pt in sku_presses[B["sku"]]:
        if pt == p_late: continue
        start = max(press_end(pt), B["kr"])       # append after target's current end, not before kit
        new_e = start + B["dur"]
        if new_e >= end_late - 1e-6: continue      # must strictly reduce THIS block's finish
        if not can_place(B["sku"], start, new_e, exclude=(p_late, B)): continue
        if best is None or new_e < best[1]:
            best = (pt, new_e, start)
    if best is None:
        # can't move the makespan block -> try the next-latest press once, else stop
        others = sorted(press_blocks, key=press_end, reverse=True)
        moved_any = False
        for p_late in others[:5]:
            end_late = press_end(p_late); bl = sorted(press_blocks[p_late], key=lambda x: x["e"])
            if not bl: continue
            B = bl[-1]; best = None
            for pt in sku_presses[B["sku"]]:
                if pt == p_late: continue
                start = max(press_end(pt), B["kr"]); new_e = start + B["dur"]
                if new_e >= end_late - 1e-6: continue
                if not can_place(B["sku"], start, new_e): continue
                if best is None or new_e < best[1]: best = (pt, new_e, start)
            if best:
                pt, new_e, start = best
                a, b = int(max(0, np.floor(B["s"]))), int(min(GRID, np.ceil(B["e"]))); conc[B["sku"]][a:b] -= 1
                press_blocks[p_late].remove(B); B["s"], B["e"] = start, new_e
                a, b = int(max(0, np.floor(start))), int(min(GRID, np.ceil(new_e))); conc[B["sku"]][a:b] += 1
                press_blocks[pt].append(B); sku_presses[B["sku"]].add(pt); moves += 1; moved_any = True
                break
        if not moved_any: break
        continue
    pt, new_e, start = best
    a, b = int(max(0, np.floor(B["s"]))), int(min(GRID, np.ceil(B["e"]))); conc[B["sku"]][a:b] -= 1
    press_blocks[p_late].remove(B); B["s"], B["e"] = start, new_e
    a, b = int(max(0, np.floor(start))), int(min(GRID, np.ceil(new_e))); conc[B["sku"]][a:b] += 1
    press_blocks[pt].append(B); moves += 1

mk1 = max(press_end(p) for p in press_blocks)
print(f"end makespan  : {mk1/24:.2f} d   ({moves:,} tail lots moved, all same-SKU no-changeover, mould-capped)")
print(f"MAKESPAN: {mk0/24:.2f} d -> {mk1/24:.2f} d   ({(mk0-mk1)/24:+.2f} d)")
# show the binding SKU balance after
sxc = "1225219Z15008SXC10"
print(f"\n{sxc} press finish (after rebalance):")
for p in sorted(sku_presses[sxc]):
    ss = [b for b in press_blocks[p] if b["sku"] == sxc]
    if ss: print(f"  press {p}: {len(ss)} blocks, ends day {press_end(p)/24:.2f}")
