#!/usr/bin/env python3
"""rebalance_mould_test.py -- global constrained tail rebalance under DIFFERENT mould caps.
Proves whether MOULD COUNT is the binding limit: run the same rebalance with
  (a) observed cap  = max concurrency the shipped schedule used (= today's real moulds, lower bound)
  (b) observed + 2  = a couple more moulds per SKU
  (c) allowable     = every eligible press (= effectively unlimited moulds)
If makespan drops as caps rise -> MOULDS are the limit. If not -> something else binds.
READ-ONLY on the pipeline; reports only."""
import pandas as pd, numpy as np, os, re, copy
from collections import defaultdict

H = os.path.dirname(os.path.abspath(__file__)); T0 = pd.Timestamp("2026-06-01 07:00:00")
def dt(s): return pd.to_datetime(s, errors="coerce", format="mixed")

c = pd.read_csv(os.path.join(H, "outputs2", "phase6_curing_revision_updated.csv"), low_memory=False)
c["st"] = dt(c.startTime); c["en"] = dt(c.endTime); c["kr"] = dt(c.kit_ready)
c["q"] = pd.to_numeric(c.qty, errors="coerce"); c = c[c.q > 0].copy(); c["sku"] = c.skuCode.astype(str).str.strip()
c["s_h"] = (c.st - T0).dt.total_seconds() / 3600; c["e_h"] = (c.en - T0).dt.total_seconds() / 3600
c["dur"] = c.e_h - c.s_h; c["kr_h"] = ((c.kr - T0).dt.total_seconds() / 3600).fillna(-1e9)
GRID = int(np.ceil(c.e_h.max())) + 2

rt = pd.read_csv(os.path.join(H, "inputs", "routing.csv"), dtype=str)
cur_rt = rt[rt.department.astype(str).str.strip().str.upper() == "CURING"]
allow_presses = defaultdict(set)
for _, r in cur_rt.iterrows():
    allow_presses[str(r.finished_product).strip()].update(re.findall(r"\d+", str(r.machines)))

def build_state():
    pb = defaultdict(list)
    for _, r in c.sort_values("s_h").iterrows():
        pb[str(r.pressNo).strip()].append({"sku": r.sku, "dur": r.dur, "kr": r.kr_h, "s": r.s_h, "e": r.e_h})
    conc = defaultdict(lambda: np.zeros(GRID, dtype=np.int16))
    for _, r in c.iterrows():
        a, b = int(max(0, r.s_h)), int(min(GRID, np.ceil(r.e_h))); conc[r.sku][a:b] += 1
    return pb, conc

obs_cap = {}
_, conc0 = build_state()
for sku, v in conc0.items(): obs_cap[sku] = int(v.max())

def rebalance(cap, target_presses):
    pb, conc = build_state()
    def pend(p): return max((b["e"] for b in pb[p]), default=0.0)
    def place_ok(sku, s, e):
        a, b = int(max(0, np.floor(s))), int(min(GRID, np.ceil(e))); seg = conc[sku][a:b]
        return (int(seg.max()) < cap.get(sku, 1)) if len(seg) else True
    for _ in range(20000):
        latest = sorted(pb, key=pend, reverse=True)[:5]
        moved = False
        for p_late in latest:
            end_late = pend(p_late); bl = sorted(pb[p_late], key=lambda x: x["e"])
            if not bl: continue
            B = bl[-1]; best = None
            for pt in target_presses(B["sku"]):
                if pt == p_late or pt not in pb and pt not in target_presses(B["sku"]): pass
                if pt == p_late: continue
                start = max(pend(pt), B["kr"]); ne = start + B["dur"]
                if ne >= end_late - 1e-6: continue
                if not place_ok(B["sku"], start, ne): continue
                if best is None or ne < best[1]: best = (pt, ne, start)
            if best:
                pt, ne, start = best
                a, b = int(max(0, np.floor(B["s"]))), int(min(GRID, np.ceil(B["e"]))); conc[B["sku"]][a:b] -= 1
                pb[p_late].remove(B); B["s"], B["e"] = start, ne
                a, b = int(max(0, np.floor(start))), int(min(GRID, np.ceil(ne))); conc[B["sku"]][a:b] += 1
                pb[pt].append(B); moved = True; break
        if not moved: break
    return max(pend(p) for p in pb) / 24

# targets for "same-SKU only" (no changeover) vs "any eligible press" (allows changeover, new mould)
sku_presses = defaultdict(set)
for p, bl in build_state()[0].items():
    for b in bl: sku_presses[b["sku"]].add(p)
same_sku = lambda sku: sku_presses[sku]
any_elig = lambda sku: allow_presses.get(sku, sku_presses[sku])

mk_start = max((max((b["e"] for b in bl), default=0) for bl in build_state()[0].values())) / 24
print(f"start makespan: {mk_start:.2f} d\n")
print("scenario                                        cap rule            makespan")
print("-" * 78)
# (a) observed cap, same-SKU targets (today's real constraint) = the shippable rebalance
print(f"(a) same-SKU, OBSERVED moulds (shippable, safe)  cap=obs             {rebalance(obs_cap, same_sku):.2f} d")
# (b) observed+2 moulds, same-SKU
capp2 = {k: v + 2 for k, v in obs_cap.items()}
print(f"(b) same-SKU, OBSERVED+2 moulds                  cap=obs+2           {rebalance(capp2, same_sku):.2f} d")
# (c) unlimited moulds, same-SKU presses
capbig = {k: 999 for k in obs_cap}
print(f"(c) same-SKU presses, UNLIMITED moulds           cap=inf             {rebalance(capbig, same_sku):.2f} d")
# (d) any eligible press + unlimited moulds (upper bound; allows new mould+changeover)
capbig2 = defaultdict(lambda: 999)
print(f"(d) ANY eligible press, UNLIMITED moulds (bound) cap=inf,any-press   {rebalance(capbig2, any_elig):.2f} d")
print("\nread: if (b)/(c) << (a) -> MOULDS are the limit. if (c)~(a) -> presses/routing are, not moulds.")
