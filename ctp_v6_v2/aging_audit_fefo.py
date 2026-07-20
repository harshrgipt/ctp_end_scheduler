"""
aging_audit_fefo.py -- the CORRECT aging measurement.

The old check (scoreboard `lots_dead`) ages each producer lot against its EARLIEST
consumer only (`first[pr]`). When one lot feeds many consumers at different times that
is the most LENIENT reading and it MISSES the units that rot before the LATER consumers.
Proven: 886 component lots fresh-at-first, rotten-at-last.

This auditor does it right:
  * SUPPLY per item  = producer lots (finish time from phase5, qty from phase2).
  * DEMAND per item  = each consumer lot's requirement of that item
                       (consumer lot_qty x BOM child_quantity, UOM-consistent),
                       timed at the consumer's ACTUAL build start (phase5).
  * FEFO match: oldest supply -> earliest demand, unit by unit.
  * Each allocated unit is aged against ITS OWN consumer, and classified
    OVER (age > max_aging) / TOO_FRESH (age < min_aging) / OK.
  * A per-item validation gate (sum supply == sum demand, the produce-to-demand
    invariant) guards against any UOM / BOM error -- items that fail the gate are
    reported as UNVERIFIED, never silently counted.

Green tyres are TERMINAL in the DAG (consumer = the press, not a lot), so their aging
is NOT a DAG question -- it is the phase6 per-SKU FIFO pool. PART 1 confirms that number
independently; PART 2 is the component FEFO audit.

    python aging_audit_fefo.py
"""
import os, pandas as pd, numpy as np
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
O = os.path.join(HERE, "outputs2") + os.sep
import yaml
_cfg = yaml.safe_load(open(os.path.join(HERE, "config.yaml"), encoding="utf-8"))
# plant aging_master says 24h; honour a USER-DIRECTED override if it is ON.
GT_SHELF_H = (float(_cfg.get("green_tyre_max_age_h", 24) or 24)
              if _cfg.get("green_tyre_age_override_master")
              and float(_cfg.get("green_tyre_max_age_h", 0) or 0) > 0
              else 24.0)

edges = pd.read_csv(O + "phase3_dag_edges_updated.csv")
lots = pd.read_csv(O + "phase2_lots_updated.csv")
p5 = pd.read_csv(O + "phase5_schedule_updated.csv", parse_dates=["scheduled_start", "scheduled_finish"])
p6 = pd.read_csv(O + "phase6_curing_revision_updated.csv", parse_dates=["startTime"])
bom = pd.read_csv(os.path.join(HERE, "inputs", "bom.csv"))

p5start = dict(zip(p5.lot_id, p5.scheduled_start))
p5fin = dict(zip(p5.lot_id, p5.scheduled_finish))
lot_qty = dict(zip(lots.lot_id, lots.lot_qty))
# per-ITEM aging window (same for every lot of an item)
item_max = lots.groupby("item_code")["max_aging_h"].median().to_dict()
item_min = lots.groupby("item_code")["min_aging_h"].median().to_dict()
item_type = lots.groupby("item_code")["item_type"].first().to_dict()

# BOM child_quantity per (Parent item, child item) -- SUM duplicates (v6 dedup bug)
bom["Parent"] = bom["Parent"].astype(str).str.strip()
bom["child"] = bom["child"].astype(str).str.strip()
bomsum = bom.groupby(["Parent", "child"])["child_quantity"].sum().to_dict()

# ══════════════════════════════════════════════════════════════════════════
# PART 1 -- GREEN TYRE (headline), the phase6 pool number, aggregated honestly
# ══════════════════════════════════════════════════════════════════════════
print("=" * 82)
print("PART 1  GREEN TYRE over-age  (phase6 per-SKU FIFO pool -- NOT a DAG check)")
print("=" * 82)
g = p6[p6.green_age_h.notna()].copy()
g["age"] = pd.to_numeric(g.green_age_h, errors="coerce")
gg = g[g.age.notna()]
tot_q = gg.qty.sum()
over_q = gg.loc[gg.age > GT_SHELF_H, "qty"].sum()
print(f"  blocks with a measurable kit : {len(gg):,}   tyres: {tot_q:,.0f}")
print(f"  median green-tyre age at press: {gg.age.median():.1f} h")
print(f"  OVER {GT_SHELF_H:.0f}h shelf life        : {over_q:,.0f} tyres = {100*over_q/tot_q:.1f}%")
print("  (this uses kit_OLDEST = the oldest tyre in each block's draw -- the tyre the")
print("   shelf life actually condemns. It IS quantity-matched within the SKU pool.)")
# blocks with NO measurable kit (cured from nothing) -- honest denominator note
noage = p6[(p6.green_age_h.isna()) & (p6.qty > 0)]
if len(noage):
    print(f"  NOTE: {len(noage):,} blocks / {noage.qty.sum():,.0f} tyres had NO measurable kit")
    print(f"        (SHORT/UNKNOWN -- cured from nothing); they carry no age and are")
    print(f"        excluded from the % above, exactly as phase6 reports them.")

# ══════════════════════════════════════════════════════════════════════════
# PART 2 -- COMPONENT FEFO AUDIT
# ══════════════════════════════════════════════════════════════════════════
supply = defaultdict(list)   # item -> [(finish, qty, lot)]
for P, X in edges[["producer_lot", "producer_item"]].drop_duplicates().itertuples(index=False):
    f = p5fin.get(P)
    if f is not None and pd.notna(f) and P in lot_qty:
        supply[X].append((f, float(lot_qty[P]), P))

demand = defaultdict(list)   # item -> [(time, qty, consumer)]
miss_bom = 0
for C, Y, X in edges[["consumer_lot", "consumer_item", "producer_item"]].drop_duplicates().itertuples(index=False):
    s = p5start.get(C)
    if s is None or pd.isna(s) or C not in lot_qty:
        continue
    cq = bomsum.get((str(Y).strip(), str(X).strip()))
    if cq is None or cq <= 0:
        miss_bom += 1
        continue
    demand[X].append((s, float(lot_qty[C]) * float(cq), C))

# ---- FEFO allocation per item ----
rows = []                     # per-item summary
unit_rec = []                 # (item_type, qty, age) allocated slices
UNVERIFIED = []
for X in sorted(set(list(supply) + list(demand))):
    S = sorted(supply[X], key=lambda t: t[0])
    D = sorted(demand[X], key=lambda t: t[0])
    tot_s = sum(q for _, q, _ in S)
    tot_d = sum(q for _, q, _ in D)
    if tot_s <= 0 or tot_d <= 0:
        continue
    # validation gate: produce-to-demand invariant. >3% mismatch => don't trust units.
    rel = abs(tot_s - tot_d) / max(tot_s, tot_d)
    verified = rel <= 0.03
    mx = item_max.get(X, np.nan)
    mn = item_min.get(X, 0.0)
    it = item_type.get(X, "?")
    # FEFO sweep
    si = 0
    s_rem = S[0][1] if S else 0.0
    over = fresh = ok = neg = 0.0
    for (dt, dq, C) in D:
        need = dq
        while need > 1e-6 and si < len(S):
            sf = S[si][0]
            take = min(need, s_rem)
            age = (dt - sf).total_seconds() / 3600.0
            if age < -1e-6:
                neg += take
            elif not np.isnan(mx) and age > mx:
                over += take
            elif age < mn:
                fresh += take
            else:
                ok += take
            if verified:
                unit_rec.append((it, take, age))
            need -= take
            s_rem -= take
            if s_rem <= 1e-6:
                si += 1
                s_rem = S[si][1] if si < len(S) else 0.0
    rows.append(dict(item=X, itype=it, max_aging_h=mx, supply=tot_s, demand=tot_d,
                     match=100 * (1 - rel), verified=verified,
                     over=over, fresh=fresh, neg=neg, ok=ok))
    if not verified:
        UNVERIFIED.append((X, it, tot_s, tot_d, 100 * (1 - rel)))

R = pd.DataFrame(rows)
print("\n" + "=" * 82)
print("PART 2  COMPONENT FEFO AUDIT  (every unit aged against ITS OWN consumer)")
print("=" * 82)
print(f"  items audited            : {len(R):,}")
print(f"  passed validation gate   : {int(R.verified.sum()):,}   "
      f"(supply==demand within 3%)")
print(f"  UNVERIFIED (excluded)    : {len(UNVERIFIED):,}   "
      f"consumer edges with no BOM qty: {miss_bom:,}")

V = R[R.verified]
by = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0, 0.0])  # itype -> [demand, over, fresh, neg, ok]
for _, r in V.iterrows():
    b = by[r.itype]
    b[0] += r.demand; b[1] += r.over; b[2] += r.fresh; b[3] += r.neg; b[4] += r.ok
print("\n  OVER-AGE by item type (verified items only):")
print(f"  {'item type':22s}{'units(dem)':>12s}{'OVER-age':>12s}{'% over':>8s}"
      f"{'too-fresh':>11s}{'neg(prec)':>10s}")
tot = [0.0, 0.0, 0.0, 0.0, 0.0]
for it in sorted(by, key=lambda k: -by[k][1]):
    d, ov, fr, ng, okk = by[it]
    for i, v in enumerate((d, ov, fr, ng, okk)):
        tot[i] += v
    print(f"  {it:22s}{d:12,.0f}{ov:12,.0f}{100*ov/d if d else 0:7.1f}%"
          f"{fr:11,.0f}{ng:10,.0f}")
print("  " + "-" * 74)
print(f"  {'TOTAL':22s}{tot[0]:12,.0f}{tot[1]:12,.0f}"
      f"{100*tot[1]/tot[0] if tot[0] else 0:7.1f}%{tot[2]:11,.0f}{tot[3]:10,.0f}")

# ---- naive-first vs FEFO, apples to apples, on the SAME verified items ----
print("\n" + "=" * 82)
print("PART 3  NAIVE-FIRST vs FEFO-CORRECT  (why the old number was too small)")
print("=" * 82)
# recompute the naive-first per producer lot on verified items
ver_items = set(V.item)
first = defaultdict(lambda: pd.Timestamp.max)
prod_item = dict(zip(edges.producer_lot, edges.producer_item))
for pr, co in zip(edges.producer_lot, edges.consumer_lot):
    if prod_item.get(pr) in ver_items and co in p5start and pd.notna(p5start[co]):
        if p5start[co] < first[pr]:
            first[pr] = p5start[co]
naive_over_lots = 0
tot_lots = 0
for pr, X in prod_item.items():
    if X not in ver_items:
        continue
    f = p5fin.get(pr); fc = first.get(pr)
    mx = item_max.get(X, np.nan)
    if f is None or pd.isna(f) or fc == pd.Timestamp.max or np.isnan(mx):
        continue
    tot_lots += 1
    if (fc - f).total_seconds() / 3600 > mx:
        naive_over_lots += 1
print(f"  naive-first: {naive_over_lots:,} of {tot_lots:,} producer lots flagged over-age")
print(f"  FEFO-correct over-age UNITS: {tot[1]:,.0f}  ({100*tot[1]/tot[0]:.1f}% of consumed units)")
print(f"  => the DAG can be used for aging, but ONLY with (a) every consumer, not the")
print(f"     first, and (b) FEFO quantity allocation. Both are in this auditor.")

if UNVERIFIED:
    print("\n  UNVERIFIED items (supply != demand > 3% -- NOT counted; need a look):")
    for X, it, ts, td, m in sorted(UNVERIFIED, key=lambda z: -abs(z[2] - z[3]))[:10]:
        print(f"    {it:20s} {str(X)[:24]:24s} supply={ts:11,.0f} demand={td:11,.0f} match={m:5.1f}%")

# ---- write the per-item ledger ----
R.sort_values(["verified", "over"], ascending=[False, False]).to_csv(
    os.path.join(HERE, "outputs2", "aging_audit_fefo.csv"), index=False)
print(f"\n  Wrote: outputs2/aging_audit_fefo.csv  (per-item supply/demand/over/fresh)")
