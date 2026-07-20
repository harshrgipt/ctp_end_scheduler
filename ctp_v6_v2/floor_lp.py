"""
floor_lp.py -- THE FLOOR.

Preemptive / fractional max-flow relaxation of the building assignment.
Answers: with a PERFECTLY time-phased, eligibility-respecting, aging-respecting
assignment, how many GT building-hours provably CANNOT be built inside their
own [earliest, due] window? That deficit is irreducible and is what forces
press starvation.

Model (a classic release-time/deadline preemptive-feasibility flow):
  source -> lot l                       cap = duration_l
  lot l  -> (machine m, interval i)     for m in elig(l), interval i within [e_l, d_l]
  (m, i) -> sink                        cap = length(i)          (building is 24/7)
  maxflow == total  <=>  a perfectly time-phased assignment exists that
                         builds EVERY lot inside its window.

Because lots may be split fractionally across machines and intervals, this is a
RELAXATION: the deficit it reports is a LOWER BOUND on the true deficit.
"""
import pandas as pd, numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import maximum_flow

R = "outputs2/"
H0 = pd.Timestamp("2026-06-01 07:00")
SCALE = 60  # work in MINUTES (integer capacities)

dbg = pd.read_csv(R + "building_debug.csv", parse_dates=["earliest", "due", "start"])
lots = pd.read_csv(R + "phase2_lots_updated.csv")
dur = dict(zip(lots["lot_id"], pd.to_numeric(lots["duration_hours"], errors="coerce").fillna(0)))

def parse_m(x):
    if pd.isna(x): return []
    return [t.strip() for t in str(x).replace(";", ",").split(",") if t.strip()]
elig = {r.lot_id: parse_m(r.machines) for r in lots.itertuples()}

D = dbg.dropna(subset=["due"]).copy()
D["dur_h"] = D["lid"].map(dur).fillna(0.0)
D["elig"] = D["lid"].map(elig)
D = D[D["elig"].map(len) > 0]
D = D[D["dur_h"] > 0]

# clamp earliest to schedule open; drop lots whose window is already negative
# (they are infeasible BEFORE any assignment decision -- count them separately)
OPEN = D["earliest"].min()
D["e"] = D[["earliest"]].max(axis=1)
neg = D[D["due"] <= D["e"]]
print(f"lots {len(D)}   total building hours {D['dur_h'].sum():.1f}")
print(f"lots whose window is already EMPTY (due <= earliest): {len(neg)}  "
      f"hours {neg['dur_h'].sum():.1f}")
print(f"   -> these CANNOT be built in time under ANY assignment. "
      f"They are a DATA/upstream fact, not a phase5 choice.\n")

W = D[D["due"] > D["e"]].copy()
machines = sorted({m for ms in W["elig"] for m in ms})
mi = {m: i for i, m in enumerate(machines)}

# elementary time intervals from all distinct window endpoints
pts = sorted(set(W["e"].tolist()) | set(W["due"].tolist()))
pts_ns = np.array([p.value for p in pts], dtype=np.int64)
n_iv = len(pts) - 1
iv_len_min = np.diff(pts_ns) / 1e9 / 60.0
print(f"machines {len(machines)}  elementary intervals {n_iv}  "
      f"horizon {(pts[-1]-pts[0]).total_seconds()/3600:.0f} h")

# node ids
S = 0
LOT0 = 1
MI0 = LOT0 + len(W)
T = MI0 + len(machines) * n_iv
N = T + 1
rows, cols, caps = [], [], []
W = W.reset_index(drop=True)
e_ns = W["e"].values.astype("datetime64[ns]").astype(np.int64)
d_ns = W["due"].values.astype("datetime64[ns]").astype(np.int64)
dur_min = np.round(W["dur_h"].values * 60).astype(np.int64)

for li in range(len(W)):
    rows.append(S); cols.append(LOT0 + li); caps.append(int(dur_min[li]))
    lo = int(np.searchsorted(pts_ns, e_ns[li], side="left"))
    hi = int(np.searchsorted(pts_ns, d_ns[li], side="left"))
    for m in W.at[li, "elig"]:
        if m not in mi: continue
        base = MI0 + mi[m] * n_iv
        for iv in range(lo, hi):
            rows.append(LOT0 + li); cols.append(base + iv)
            caps.append(int(dur_min[li]))
for m in machines:
    base = MI0 + mi[m] * n_iv
    for iv in range(n_iv):
        c = int(round(iv_len_min[iv]))
        if c > 0:
            rows.append(base + iv); cols.append(T); caps.append(c)

g = coo_matrix((np.array(caps, dtype=np.int32),
                (np.array(rows), np.array(cols))), shape=(N, N)).tocsr()
print(f"flow graph: {N:,} nodes, {len(caps):,} arcs -- solving...")
res = maximum_flow(g, S, T)
flow_min = res.flow_value
total_min = int(dur_min.sum())
print(f"\n  total buildable-window hours : {total_min/60:.1f} h")
print(f"  MAX FLOW (perfectly phased)   : {flow_min/60:.1f} h")
deficit = (total_min - flow_min) / 60
print(f"  IRREDUCIBLE DEFICIT           : {deficit:.1f} h "
      f"({100*deficit/max(total_min/60,1):.2f}% of windowed work)")
print(f"  + already-empty-window hours  : {neg['dur_h'].sum():.1f} h")
print(f"  = TOTAL hours that CANNOT be built on time: "
      f"{deficit + neg['dur_h'].sum():.1f} h")
print()
print("INTERPRETATION")
print("  deficit == 0  -> a perfect time-phased assignment builds EVERY lot inside")
print("                   its aging window. All residual press starvation is then")
print("                   caused by the ASSIGNMENT RULE, and is removable.")
print("  deficit  > 0  -> that many hours are physically unbuildable on time; the")
print("                   corresponding presses MUST starve. Floor is data-bound.")
