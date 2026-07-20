#!/usr/bin/env python3
"""
phase1c_mrp_netting.py - TIME-AWARE MRP cascading WIP netting (fast).

PRINCIPLE
  WIP at an item saves the item AND its upstream chain — but ONLY for demand
  consumed within the item's max_aging window. Beyond that window, demand
  must be produced fresh (WIP would age out).

ALGORITHM (vectorized topological cascade)
  1. Build BOM topo order (finished good -> raw materials).
  2. For each item I, compute orig_in_window = sum of demand rows where
     need_by <= plan_start + max_aging[I].
  3. Walk items in topo order:
       after_upstream = orig_in_window[I] - cascaded_reduction_in_window[I]
       wip_used = min(after_upstream, WIP[I])
       total_saved_iw = orig_in_window - (after_upstream - wip_used)
       for each child c: cascaded_reduction_in_window[c] += total_saved_iw * per_unit
  4. Apply per-item ratio to demand DataFrame rows in-window only.
     Out-of-window rows stay at original (must be produced fresh).
     ^^ THAT IS v6's RULE, AND IT IS THE DEFAULT. It smears the saving PRO-RATA
        across every in-window row. CTP DEVIATION #26 adds the ordinary MRP
        alternative -- consume the saving CHRONOLOGICALLY, earliest need first --
        behind `wip_netting_chronological` (default FALSE = v6). See #26.
  5. WIP is AGE-CHECKED against plan_start before any of the above (CTP #25), and
     its itemcode is whitespace-normalised before the join (CTP #24).

PERF: ~4 seconds end-to-end on ~840K demand rows + 3K items.

OUTPUT
  outputs2/phase1_demand_NET_updated.csv.gz - same schema as phase1_demand:
    item_code, sku, block_id, MG, need_by, demand_qty, demand_uom
"""
from __future__ import annotations
import sys, pathlib, yaml, time, os, re
# Allow `import db_loader` from the same phases/ folder
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import pandas as pd
import numpy as np
from collections import defaultdict, deque

ROOT = pathlib.Path(__file__).resolve().parent.parent
INPUTS = ROOT/"inputs"
OUTPUTS = ROOT/"outputs2"
OUTPUTS.mkdir(parents=True, exist_ok=True)
PRIOR_OUTPUTS = ROOT/"outputs"

DEFAULT_MAX_H = 72


def _read(p):
    for enc in ("utf-8","latin-1"):
        try: return pd.read_csv(p, encoding=enc, engine="python",
                                on_bad_lines="skip", dtype=str, quoting=0)
        except UnicodeDecodeError: continue
    raise IOError(p)

def _db_or_csv(_k, _cfg=None):
    """DB-aware master loader (auto-inserted by DB-only migration)."""
    try:
        import sys as _s, pathlib as _p
        _s.path.insert(0, str(_p.Path(__file__).resolve().parent))
        from db_loader import load_input
        return load_input(_k, _cfg)
    except Exception:
        _fp = (_cfg or {}).get("files", {})
        _fname = _fp.get(_k)
        if _fname is None:
            raise
        return _read(INPUTS / _fname)


def load_cfg(): return yaml.safe_load(open(ROOT/"config.yaml"))


def aging_h(v, u):
    try: v = float(v)
    except (TypeError, ValueError): return 0.0
    u = str(u or "").upper()
    if u.startswith("DAY"): return v*24.0
    if u.startswith("MIN"): return v/60.0
    return v


# ═══ CTP DEVIATION #24 — THE WIP JOIN MISSED AN ITEM ON A DOUBLE SPACE ════════════════
#
# (A) DEFECT. phase1c joined WIP on the RAW itemcode (`.strip()` only). inventory.csv
# spells ONE green tyre with a DOUBLE SPACE:
#       inventory.csv : "GT  T1457 STAR"        <- two spaces
#       BOM / demand  : "GT T1457 STAR"         <- one
# so the join silently found nothing and netted 0 of it — even though the item carries
# 10,378 tyres of GROSS demand. phase6's F5 seeder DOES collapse the whitespace
# (`_norm_code`, phase6:155) and therefore DOES match it. Result: building makes them AND
# F5 seeds them. phase6's own B2 block names this and says the fix belongs HERE:
#       "The fix belongs in phase1c (normalise the itemcode before the WIP join), NOT
#        here. I have not touched it. I have named it."          (phase6:790-791)
#
# MEASURED on the shipped data:
#     inventory codes matching demand RAW  : 292
#     inventory codes matching demand NORM : 293      <- exactly ONE newly matched code
#     the code                             : "GT  T1457 STAR"  (12 units on the floor)
#     of those 12: 6 ALIVE / 6 EXPIRED  ->  phase6/F5 seeds the 6 alive ones.
#     ** THE 6 ALIVE TYRES ARE THE DOUBLE COUNT. ** After this fix phase1c nets them too,
#     so building makes 6 fewer and the double count is GONE.
#
# !! THIS IS NOT FUZZY MATCHING — the user's standing rule forbids it. Internal runs of
#    whitespace are collapsed and the comparison is then EXACT string equality. No edit
#    distance, no prefix match, no "closest" candidate. VERIFIED SAFE on this data:
#        BOM item-code normalisation collisions       : 0
#        inventory item-code normalisation collisions : 0
#    i.e. no two distinct items can ever be merged by this, so no item can claim another's
#    stock. This is phase6's `_norm_code` verbatim — same rule, one codebase.
def _norm_code(s) -> str:
    """Whitespace-normalise a shop-floor code, then upper-case. EXACT match after that."""
    return re.sub(r"\s+", " ", str(s)).strip().upper()


def _type_key(s) -> str:
    """Collapse whitespace AND underscores, then upper. Used ONLY to look an item_type up
    in config's `aging_fallback_by_itemtype`. phase6:665 uses this exact collapse, because
    inventory.csv writes "GREEN_TYRE" while every other master writes "Green Tyres"."""
    return re.sub(r"[\s_]+", "", str(s)).strip().upper()


# ═══ CTP DEVIATION #25 — phase1c NETTED AGAINST STOCK THAT WAS ALREADY DEAD ════════════
#
# (A) DEFECT — the file's own stated rule, contradicted by its own behaviour. The module
# docstring says:
#       "WIP at an item saves the item AND its upstream chain — but ONLY for demand
#        consumed within the item's max_aging window. Beyond that window, demand must be
#        produced fresh (WIP WOULD AGE OUT)."
# So the file already CONTAINS the rule "stock that has aged out cannot cover demand".
# It applied that rule to aging that happens in the FUTURE (demand beyond the window) and
# NEVER to aging that had ALREADY HAPPENED. It implicitly assumed every lot on the floor
# was produced AT plan start (age 0). The data says otherwise, on every single row:
#       inventory.csv produced_time : 2026-05-17 .. 2026-06-01      plan_start: 2026-06-01
#       stock ages at plan start    : 0 h .. 360 h   (median 71 h)
#
# MEASURED — what v6 was netting against (items that HAVE demand, so it really did net):
#       EXPIRED stock used to cancel demand : 20 items, 41,895 units
#         MONOCHAF80   23,573 (SLITTED MATERIAL, shelf life 24 h, age 178 h)
#         BRTTL SLT    13,200 (SLITTED MATERIAL, 24 h)
#         MONOCHAF120   3,053 | BCFT002 1,621 (PRE CUT ROLL, 24 h)
#         + 448 GREEN TYRES  <- phase6/F5 refuses to seed these (they are SCRAP at t=0);
#                               phase6's B2 measures the resulting UNDER-BUILD at 441 tyres.
# The plan was told to build 441 fewer green tyres on the strength of 441 tyres that are
# already past their 24 h shelf life when the plan opens. That is a SILENT UNDER-BUILD.
#
# !! WHAT THIS COSTS: demand goes UP by ~42k units and the schedule may get LONGER.
#    THAT IS THE CORRECT ANSWER. The stock is dead; the plant has to make it again.
#
# !! WHERE THE SHELF LIFE COMES FROM — and where it deliberately DOES NOT ────────────────
#    "NO ASSUMPTIONS ON YOUR OWN." A shelf life is only ever taken from data:
#       1. inputs/aging_master.csv          -- the per-item master (2,108 usable rows)
#       2. config aging_fallback_by_itemtype -- PLANT-DOCUMENTED per-type (aging_table_pcr)
#       3. NOTHING KNOWN  ->  WE DO NOT DECLARE THE STOCK DEAD.  It keeps netting exactly
#          as v6 did, and it is REPORTED every run.
#    Step 3 is the whole point. phase1c's DEFAULT_MAX_H = 72 is a *demand-window* default,
#    NOT a plant shelf life. Using it to condemn physical stock would have killed:
#         MT1512 28,904 + MT1511 20,050 units of MASTER COMPOUND
#    on a number nobody in the plant ever said. config even says so explicitly:
#       "FINAL_COMPOUND / MASTER_COMPOUND: blank -- the master carries these; do not
#        override."   ...and those two items have no master row. So we DO NOT KNOW their
#    shelf life, we say so, and we change nothing about them.
def _wip_alive_at_plan_start(cfg, plan_start, wip_ref, aging_rows, itype_map, t0):
    """Opening WIP, keyed by NORMALISED itemcode, with EXPIRED stock removed.

    Returns (wip_alive, diag). Every row of inventory.csv lands in exactly one bucket:
        ALIVE          -- shelf life known, age <= shelf life        -> nets (as before)
        EXPIRED        -- shelf life known, age  > shelf life        -> REMOVED (the fix)
        NO_SHELF_LIFE  -- no master row, no config fallback          -> nets, REPORTED
        NO_TIMESTAMP   -- produced_time blank; age unknowable        -> nets, REPORTED
    """
    diag = {"ok": False}
    try:
        inv = _db_or_csv("inventory", cfg)
    except Exception as e:
        print(f"  [WARN] #25: inventory unreadable ({e}) -- NO age check applied; "
              f"phase1c is netting against stock of UNKNOWN age.")
        return {_norm_code(k): v for k, v in wip_ref.items()}, diag

    icol = next((c for c in ("itemcode", "ItemCode", "item_code") if c in inv.columns), None)
    qcol = next((c for c in ("inventory", "availableinventory", "qty", "quantity")
                 if c in inv.columns), None)
    if icol is None or qcol is None or "produced_time" not in inv.columns:
        print(f"  [WARN] #25: inventory lacks itemcode/inventory/produced_time -- NO age "
              f"check applied. Netting against stock of UNKNOWN age.")
        return {_norm_code(k): v for k, v in wip_ref.items()}, diag

    inv = inv.copy()
    inv["_q"] = pd.to_numeric(inv[qcol], errors="coerce").fillna(0.0)
    inv = inv[inv["_q"] > 0].copy()
    inv["_n"] = inv[icol].map(_norm_code)

    # Same length-unit rule db_loader uses (CTP is METRES end to end). IMPORTED, never
    # re-guessed -- if db_loader's convention ever changes, this follows it.
    try:
        from db_loader import _TO_METRES, _LENGTH_UNITS, _DEMAND_LENGTH_UNIT
        ucol = next((c for c in ("unit", "uom", "UOM", "Unit") if c in inv.columns), None)
        if ucol is not None:
            u = inv[ucol].astype(str).str.upper().str.strip()
            bad = u.isin(_LENGTH_UNITS) & (u != _DEMAND_LENGTH_UNIT)
            inv.loc[bad, "_q"] = inv.loc[bad, "_q"] * u[bad].map(_TO_METRES).fillna(1.0)
    except Exception:
        pass

    # ---- shelf life: master -> config-by-itemtype -> UNKNOWN (never a guess) ----
    mx_norm = {_norm_code(c): h for c, h in aging_rows.items() if h and h > 0}
    fb = {}
    for k, v in (cfg.get("aging_fallback_by_itemtype") or {}).items():
        h = float((v or {}).get("max_h", 0) or 0)
        if h > 0:
            fb[_type_key(k)] = h
    # The ONE declared alias, ported from phase6:666 (`it_key.isin(("GREENTYRE",
    # "GREENTYRES"))`): inventory.csv writes the type "GREEN_TYRE", every other master
    # writes "Green Tyres". Both collapse to a single token but differ by a trailing S.
    # This is an EXPLICIT, DECLARED pair -- not a fuzzy/plural matcher. Without it, green
    # tyres with no aging_master row would be scored NO_SHELF_LIFE here while phase6 scores
    # them EXPIRED at 24 h, and the two phases would disagree about which tyres are dead.
    if "GREENTYRES" in fb and "GREENTYRE" not in fb:
        fb["GREENTYRE"] = fb["GREENTYRES"]
    inv["_ity"] = inv["_n"].map(itype_map)
    if "item_type" in inv.columns:            # inventory's own column is the fallback
        inv["_ity"] = inv["_ity"].fillna(inv["item_type"].astype(str))
    inv["_lim"] = inv["_n"].map(mx_norm)
    _need = inv["_lim"].isna()
    inv.loc[_need, "_lim"] = inv.loc[_need, "_ity"].map(lambda t: fb.get(_type_key(t), np.nan))

    inv["_pt"] = pd.to_datetime(inv["produced_time"], errors="coerce")
    inv["_age"] = (pd.Timestamp(plan_start) - inv["_pt"]).dt.total_seconds() / 3600.0

    # PRESENT-BUT-BLANK TRAP: a NaT produced_time is NOT age 0, and a NaN shelf life is NOT
    # a shelf life. Neither may be silently compared -- float(NaN) does not raise.
    inv["_disp"] = np.where(inv["_pt"].isna(), "NO_TIMESTAMP",
                     np.where(inv["_lim"].isna(), "NO_SHELF_LIFE",
                       np.where(inv["_age"] > inv["_lim"], "EXPIRED", "ALIVE")))

    keep = inv[inv["_disp"] != "EXPIRED"]
    wip_alive = keep.groupby("_n")["_q"].sum().to_dict()

    # ---- RECONCILE against db_loader's own total. This CANNOT be allowed to drift. ----
    ref_norm = defaultdict(float)
    for k, v in wip_ref.items():
        ref_norm[_norm_code(k)] += float(v)
    mine = inv.groupby("_n")["_q"].sum().to_dict()      # every bucket, pre-removal
    drift = [c for c, v in ref_norm.items()
             if abs(mine.get(c, 0.0) - v) > max(1e-6, 1e-9 * abs(v))]
    if drift:
        print(f"  [WARN] #25: {len(drift)} item(s) do not reconcile with db_loader's WIP "
              f"total (unit handling drifted). Their age check is SKIPPED and v6's total is "
              f"used: {drift[:5]}")
        for c in drift:
            wip_alive[c] = ref_norm[c]

    g = inv.groupby("_disp")["_q"].agg(["size", "sum"])
    diag = {"ok": True, "table": g, "inv": inv}
    print(f"  [{time.time()-t0:.1f}s] [#25 WIP AGE CHECK @ {plan_start}]")
    for d in ("ALIVE", "EXPIRED", "NO_SHELF_LIFE", "NO_TIMESTAMP"):
        if d in g.index:
            print(f"       {d:<14s} {int(g.loc[d,'size']):>6,} rows  {g.loc[d,'sum']:>14,.0f} units")
    if "NO_SHELF_LIFE" in g.index or "NO_TIMESTAMP" in g.index:
        print(f"       ^ NO_SHELF_LIFE / NO_TIMESTAMP are NOT declared dead -- the data does "
              f"not say. They still net, exactly as v6 did, and they are reported here.")
    return wip_alive, diag


def main():
    print("\n" + "=" * 65)
    print("  PHASE 1c - Time-Aware MRP Cascade (FAST vectorized)")
    print("=" * 65)
    t0 = time.time()
    cfg = load_cfg()
    fp = cfg["files"]

    # Plan start (DB-first via _db_or_csv)
    plan = _db_or_csv("plan", cfg)
    plan["startTime"] = pd.to_datetime(plan["startTime"], errors="coerce")
    plan_start = plan["startTime"].min()
    if pd.isna(plan_start):
        plan_start = pd.Timestamp("2026-05-01 07:00:00")
    print(f"  plan_start: {plan_start}")

    # === Load demand (Phase 1b output) ===
    csv_gz = OUTPUTS / "phase1_demand_updated.csv.gz"
    csv = OUTPUTS / "phase1_demand_updated.csv"
    # Pick the FRESHEST (Phase 1b writes .csv when small, .gz when large;
    # an old .gz from a prior big run must not shadow today's .csv).
    cands = [p for p in (csv, csv_gz) if p.exists()]
    if not cands:
        print(f"  ERROR: phase1_demand_updated.csv(.gz) not found"); return 2
    src = max(cands, key=lambda p: p.stat().st_mtime)
    print(f"  demand source: {src.name}")
    demand = pd.read_csv(src)
    demand["need_by"] = pd.to_datetime(demand["need_by"], errors="coerce")
    demand["demand_qty"] = pd.to_numeric(demand["demand_qty"], errors="coerce").fillna(0)
    demand["hours_from_start"] = (demand["need_by"] - plan_start).dt.total_seconds() / 3600
    print(f"  [{time.time()-t0:.1f}s] demand rows: {len(demand):,}")

    # === Aging master ===
    aging = _db_or_csv("aging_master", cfg)
    aging["max_h"] = aging.apply(lambda r: aging_h(r.get("MaxAging",""), r.get("MaxAgingUnit","")),
                                  axis=1)
    max_aging_map = dict(zip(aging["ItemCode"].astype(str).str.strip(), aging["max_h"]))
    print(f"  [{time.time()-t0:.1f}s] aging map: {len(max_aging_map):,} items")

    # === BOM edges (parent -> [(child, per_unit_qty)]) ===
    bom = _db_or_csv("bom", cfg)
    def _bom_col(*names):
        for n in names:
            if n in bom.columns:
                return n
        raise KeyError(f"BOM missing any of {names}; has {list(bom.columns)}")
    # DB uses spaces ("child quantity"); CSV uses underscores ("child_quantity").
    _par = _bom_col("Parent", "parent")
    _ch  = _bom_col("child", "Child")
    _qty = _bom_col("child_quantity", "child quantity", "childQuantity")
    _pqty = _bom_col("Parent_qty", "Parent qty", "parentQty")
    _sk = _bom_col("Super parent", "Super_parent", "superParent")
    bom["__SKU__"] = bom[_sk].astype(str).str.strip()
    bom["__PAR__"] = bom[_par].astype(str).str.strip()
    bom["__CH__"]  = bom[_ch].astype(str).str.strip()
    bom["__QTY__"] = pd.to_numeric(bom[_qty], errors="coerce").fillna(0.0)
    bom["__PQ__"]  = pd.to_numeric(bom[_pqty], errors="coerce").fillna(0.0)
    bom_f = bom[(bom["__QTY__"] > 0) & (bom["__PAR__"] != "") & (bom["__CH__"] != "")]

    # ═══ CTP DEVIATION #9 — THE CASCADE RATIO WAS DIMENSIONALLY WRONG ═════════════════
    #
    # v6 stored the raw `child_quantity` as the edge weight:
    #       edges[par].append((ch, q))
    # and then cascaded a parent's saving through it:
    #       reduction[ch] += total_saved_iw * per_unit          (:198-199)
    #
    # But `total_saved_iw` is in the PARENT'S OWN UNITS (e.g. METRES OF CAP STRIP), while
    # `child_quantity` is — by phase1b's own stated rule — the child's **PER-TYRE**
    # consumption ("Every BOM row's `child quantity` is the per-tyre consumption of that
    # child item directly. No chain multiplication.").
    #
    # So v6 multiplied  metres-of-cap-strip  x  metres-of-mother-roll-PER-TYRE.
    # The units do not even match. The result is meaningless.
    #
    # MEASURED. Neither `CAP 66 - CAPSTRIP` nor `CAP 66-MOTHERROLL` has ANY opening WIP
    # (0 rows each), yet the cascade netted them at wildly different rates:
    #       cap strip    13,682,396 -> 13,513,491   ( 1.2% netted)
    #       mother roll      88,595 ->     77,932   (12.0% netted)   <- 10x too much
    #
    # That BREAKS THE BOM'S OWN GEOMETRY. The slit ratio (strip metres per sheet metre) is a
    # physical constant of 154.44 (+/-0.05% across 213 SKUs — it is web_width/strip_width):
    #       GROSS ratio : 154.44   <- correct
    #       NET   ratio : 173.40   <- the chain can no longer physically close
    # The calender is told to make 12% LESS mother roll than the slitter must consume, and
    # the mother roll's first demand slips from 1 June to 4 JUNE — three days AFTER the cap
    # strip that is made from it. Every cap-strip lot then waits for a sheet that does not
    # exist: 120 of 120 finished LATE, median 260 h (11 days).
    #
    # THE FIX: the edge weight must be the child's consumption PER UNIT OF PARENT, which is
    #       child_quantity / Parent_qty
    # Both are per-tyre, so the ratio is dimensionless and correct. Check it on this very
    # edge:  0.1668 / 25.761 = 0.006475 = 1/154.44   <- exactly the slit ratio.
    #
    # This is safe because the BOM satisfies `Parent_qty(X) == SUM(child_quantity into X)`
    # on 10,755/10,755 nodes (see the phase1b gate). Parent_qty is real, not decorative.
    # ═══ AND THE SECOND HALF OF THE BUG: v6 APPENDED ONE EDGE PER BOM ROW ═════════════
    # `edges[par].append((ch, q))` runs once per BOM ROW. The same (parent, child) pair
    # appears once PER SKU — `CAP 66 - CAPSTRIP -> CAP 66-MOTHERROLL` has 213 rows. The
    # cascade then loops over ALL of them and ADDS the reduction 213 TIMES:
    #       reduction[ch] += total_saved_iw * per_unit      x 213
    # The reduction is inflated by roughly the SKU COUNT, so it swamps the child's entire
    # in-window demand and zeroes it outright. That is how a child with ZERO opening WIP
    # ended up 12% netted while its own parent was netted only 1.2%.
    #
    # A (parent, child) pair has ONE consumption ratio, not 213. Collapse to a single
    # weight. The ratio is a physical constant and the data proves it: cq/pq for this edge
    # is 0.006475 (= 1/154.44) across all 213 SKUs, to within +/-0.05%.
    # !! SUM WITHIN A SKU, THEN AVERAGE ACROSS SKUs. DO NOT AVERAGE THE ROWS.
    #
    # I got this wrong the first time and an audit caught it. My first version did
    # `mean(child_quantity / Parent_qty)` over every BOM ROW — which silently AVERAGES the
    # `grand_parent` branches instead of SUMMING them. That is EXACTLY the bug CTP DEVIATION
    # #4 exists to fix, re-introduced two phases later.
    #
    # It is right only when a (parent, child) pair has ONE row per SKU. It is WRONG whenever
    # the same edge appears k times inside ONE SKU, split by grand_parent — the belt-ply-1 /
    # belt-ply-2 case. Averaging two belt branches halves the ratio.
    #
    # MEASURED: 97 of 4,534 pairs carried a wrong weight, error up to 2.93x, injecting
    # +102,356 units of phantom net demand (MASTER COMPOUND +88 t, FINAL COMPOUND +14 t).
    #
    # THE ORACLE that settles it — the pipeline's OWN gross demand:
    #     gross_demand(B186) / gross_demand(CWBHTCP100) = 1.780061
    #        mean over rows  = 0.920672     WRONG
    #        sum within SKU  = 1.779967     matches the observed ratio
    # A cascade weight MUST reproduce the gross demand ratio. That is the invariant.
    _per_sku = defaultdict(dict)     # (par,ch) -> {sku: summed ratio}
    all_items = set()
    n_bad_pq = 0
    for sku, par, ch, q, pq in zip(bom_f["__SKU__"], bom_f["__PAR__"], bom_f["__CH__"],
                                   bom_f["__QTY__"], bom_f["__PQ__"]):
        if pq > 0:
            # SUM the grand_parent branches within this SKU. Parent_qty is the SKU's total
            # for that parent, so every branch divides by the SAME denominator.
            _per_sku[(par, ch)][sku] = _per_sku[(par, ch)].get(sku, 0.0) + q / pq
        else:
            # No Parent_qty -> no ratio can be formed. Do NOT fall back to the raw per-tyre
            # qty (that is v6's bug). Drop the edge and report it.
            n_bad_pq += 1
        all_items.add(par); all_items.add(ch)

    edges = defaultdict(list)
    _spread = 0
    for (par, ch), by_sku in _per_sku.items():
        vals = list(by_sku.values())
        r = sum(vals) / len(vals)                 # now averaging across SKUs, not across ROWS
        edges[par].append((ch, r))
        if len(vals) > 1 and r > 0 and (max(vals) - min(vals)) / r > 0.05:
            _spread += 1

    print(f"  [{time.time()-t0:.1f}s] BOM edges: {sum(len(v) for v in edges.values()):,}  "
          f"items: {len(all_items):,}   [CTP #9: weight = SUM(child_quantity)/Parent_qty "
          f"WITHIN a SKU, then averaged across SKUs. v6 used the raw per-tyre qty AND fired "
          f"once per BOM ROW.]")
    if n_bad_pq:
        print(f"  [WARN] {n_bad_pq:,} BOM edge(s) have Parent_qty <= 0 — no cascade ratio can "
              f"be formed, so they were DROPPED rather than guessed.")
    if _spread:
        print(f"  [WARN] {_spread:,} (parent,child) pair(s) have a consumption ratio that "
              f"varies >5% BETWEEN SKUs. That is a real BOM difference (different tyre sizes), "
              f"not the grand_parent split — those are summed. Averaged across SKUs.")

    # === Item types (needed by the #25 age check, and by the report at the end) ===
    itype = _db_or_csv("itemtype_master", cfg)
    itype_map = dict(zip(itype["ItemCode"].astype(str).str.strip(),
                          itype["ItemType"].astype(str).str.strip()))
    itype_norm = {_norm_code(c): str(t).strip()
                  for c, t in zip(itype["ItemCode"], itype["ItemType"])}

    # === WIP (plant's daily 7-AM inventory snapshot) ===
    # Switched from old WIP_simulation_May2026.csv to inventory_combined
    # (plant script writes xlsx daily). load_wip_by_item handles both CSV
    # and DB sources via cfg["data_source"].
    wip_by_item = {}
    try:
        from db_loader import load_wip_by_item
        wip_by_item = load_wip_by_item(cfg)
    except Exception as _e:
        # Fallback: old WIP file if present
        wip_path = OUTPUTS / "WIP_simulation_May2026.csv"
        if wip_path.exists():
            wip = pd.read_csv(wip_path)
            wip_by_item = wip.groupby("itemcode")["availableinventory"].sum().to_dict()
        else:
            print(f"  [WARN] Inventory load failed ({_e}); proceeding with no WIP")
    print(f"  [{time.time()-t0:.1f}s] WIP items: {len(wip_by_item):,}")

    # CTP #24 (whitespace-normalised key) + CTP #25 (EXPIRED stock removed). See the two
    # comment blocks above. From here on the WIP dict is keyed by _norm_code(itemcode) and
    # every lookup into it MUST normalise. `_wip_before` is kept only to report the delta.
    _wip_before = float(sum(wip_by_item.values()))
    wip_by_item, _wip_diag = _wip_alive_at_plan_start(
        cfg, plan_start, wip_by_item, max_aging_map, itype_norm, t0)
    print(f"  [{time.time()-t0:.1f}s] WIP after age check: {len(wip_by_item):,} items  "
          f"{sum(wip_by_item.values()):,.0f} units "
          f"(v6 used {_wip_before:,.0f} -- the difference is EXPIRED stock v6 netted against)")

    # === Topological order (finished good -> raw material) ===
    in_deg = defaultdict(int)
    for par, kids in edges.items():
        for ch, _ in kids: in_deg[ch] += 1
    for it in all_items:
        if it not in in_deg: in_deg[it] = 0
    queue = deque([it for it in all_items if in_deg[it] == 0])
    topo_order = []
    local_in_deg = dict(in_deg)
    while queue:
        u = queue.popleft()
        topo_order.append(u)
        for ch, _ in edges.get(u, []):
            local_in_deg[ch] -= 1
            if local_in_deg[ch] == 0: queue.append(ch)
    for it in all_items:
        if it not in topo_order: topo_order.append(it)  # cycle safeguard
    print(f"  [{time.time()-t0:.1f}s] topo: {len(topo_order):,}")

    # === In-window vs out-of-window demand per item ===
    orig_total = demand.groupby("item_code")["demand_qty"].sum().to_dict()
    demand["max_h"] = demand["item_code"].map(max_aging_map).fillna(DEFAULT_MAX_H)
    demand["is_in_window"] = demand["hours_from_start"] <= demand["max_h"]
    in_window_demand = demand[demand["is_in_window"]].groupby("item_code")["demand_qty"].sum().to_dict()
    print(f"  [{time.time()-t0:.1f}s] in-window demand computed")

    # === Topological cascade ===
    reduction_in_window = defaultdict(float)
    saving_per_item = {}
    for item in topo_order:
        orig_iw = in_window_demand.get(item, 0.0)
        if orig_iw <= 0:
            saving_per_item[item] = 0.0
            continue
        after_upstream = max(0.0, orig_iw - reduction_in_window.get(item, 0.0))
        # CTP #24: the WIP dict is keyed by NORMALISED itemcode. v6 did `wip_by_item.get(item)`
        # on the raw code and missed "GT  T1457 STAR" (double space) entirely.
        wip_q = wip_by_item.get(_norm_code(item), 0.0)
        wip_used = min(after_upstream, wip_q)
        net_iw = after_upstream - wip_used
        total_saved_iw = orig_iw - net_iw
        saving_per_item[item] = total_saved_iw
        for ch, per_unit in edges.get(item, []):
            reduction_in_window[ch] += total_saved_iw * per_unit
    print(f"  [{time.time()-t0:.1f}s] cascade done")

    # ═══ CTP DEVIATION #26 — WIP IS SMEARED PRO-RATA, NOT CONSUMED IN TIME ════════════
    #
    # (B) POLICY — **NOT** a defect, and I want to be exact about why, because I was asked
    # to prove it from the code and the code does NOT say what I was told it said.
    #
    # THE CODE EXECUTES ITS STATED RULE CORRECTLY. This file's own ALGORITHM section says,
    # in step 4, in as many words:
    #
    #       "4. Apply per-item RATIO to demand DataFrame rows in-window only."
    #
    # A ratio IS a pro-rata smear. v6 does exactly what it says it does. There is no
    # contradiction between the stated rule and the behaviour, so by the (A)/(B) test this
    # is a POLICY change and it goes behind a flag whose DEFAULT IS v6's BEHAVIOUR.
    #     ==> cfg["wip_netting_chronological"], DEFAULT FALSE.
    # I was told this would "almost certainly" turn out to be an (A) defect. It does not.
    #
    # WHAT THE SMEAR DOES. The saving is spread evenly over EVERY in-window row, so stock
    # that is PHYSICALLY ON THE FLOOR AT t=0 gets rationed out across the item's whole
    # aging window instead of covering the demand that is due FIRST. MEASURED on IL5:
    #
    #     IL5 WIP on the floor at t=0     : 3,729 kg   (shelf life 120 h -- NOT 64 h;
    #                                                   the window is the item's own
    #                                                   max_aging: 24/72/96/120/360 h)
    #     IL5 GROSS demand, first 24 h    : 2,479 kg   <- the floor stock covers this OUTRIGHT
    #     IL5 in-window demand (120 h)    : 9,782 kg
    #     pro-rata ratio                  : (9782-3729)/9782 = 0.6188
    #     => the FIRST 24 h of demand is only netted 38% and 1,534 kg SURVIVES,
    #        so a mixing lot is created that occupies a mixer at hour 0 and gates the
    #        first green tyre -- to make compound the plant ALREADY HAS.
    # Same shape on S53 (ratio 0.379), T15 (0.730), PCRT15 (0.654), B278 (0.639).
    #
    # THE FIX (flag ON): consume the saving CHRONOLOGICALLY, earliest need_by first. A row
    # inside the covered quantity becomes ZERO; the row where the WIP runs out is PARTIALLY
    # netted; every later row is UNTOUCHED. That is the ordinary MRP rule.
    #
    # INVARIANT — the two modes remove the SAME TOTAL QUANTITY per item (`saving`, straight
    # from the cascade, which is untouched). ONLY the distribution across rows changes.
    # The cascade, the shelf-life window, and WHICH rows are eligible are all identical.
    #
    # WHAT IT COSTS: nothing in material terms -- the stock is already on the floor. It
    # front-loads the netting, so more rows go to exactly 0 and are dropped, and the early
    # lots disappear. Rows out-of-window are untouched in BOTH modes.
    chrono = bool(cfg.get("wip_netting_chronological", False))

    # === Apply savings to demand DF (in-window rows only) ===
    sav = pd.Series(saving_per_item, dtype=float)
    orig_iw_s = pd.Series(in_window_demand, dtype=float)
    demand["saving"] = demand["item_code"].map(sav).fillna(0.0)
    demand["orig_iw"] = demand["item_code"].map(orig_iw_s).fillna(0.0)
    _q_before = float(demand["demand_qty"].sum())

    if not chrono:
        # ---------- v6's RULE, VERBATIM. THE DEFAULT. ----------
        demand["ratio"] = 1.0
        mask = demand["is_in_window"] & (demand["orig_iw"] > 0)
        demand.loc[mask, "ratio"] = (demand.loc[mask, "orig_iw"] - demand.loc[mask, "saving"]) / demand.loc[mask, "orig_iw"]
        demand.loc[demand["ratio"] < 0, "ratio"] = 0
        demand["demand_qty"] = (demand["demand_qty"] * demand["ratio"]).round(4)
        demand = demand.drop(columns=["ratio"])
        print(f"  [{time.time()-t0:.1f}s] netting: PRO-RATA smear across the aging window "
              f"(v6 default; wip_netting_chronological=false)")
    else:
        # ---------- CTP #26: EARLIEST NEED FIRST ----------
        # Vectorized: within each item, walk its in-window rows in need_by order and take a
        # running total. A row is fully covered while cum <= saving, partial at the crossing,
        # untouched after. clip() expresses all three cases at once:
        #     new = min( max(cum_inclusive - saving, 0), demand_qty )
        # kind="stable" so equal need_by keep their file order -> byte-identical reruns.
        mask = demand["is_in_window"] & (demand["saving"] > 0)
        sub = demand.loc[mask, ["item_code", "need_by", "demand_qty", "saving"]].sort_values(
            ["item_code", "need_by"], kind="stable")
        cum = sub.groupby("item_code", sort=False)["demand_qty"].cumsum()
        newq = np.minimum((cum - sub["saving"]).clip(lower=0.0), sub["demand_qty"])
        demand.loc[newq.index, "demand_qty"] = newq.round(4)
        print(f"  [{time.time()-t0:.1f}s] netting: CHRONOLOGICAL, earliest need_by first "
              f"(CTP #26; {int(mask.sum()):,} in-window rows on "
              f"{sub['item_code'].nunique():,} items)")

    _q_after = float(demand["demand_qty"].sum())
    print(f"       removed {_q_before - _q_after:,.0f} units "
          f"(the two modes remove the SAME total -- only WHICH rows differ)")
    demand = demand[demand["demand_qty"] > 0]
    demand = demand.drop(columns=["max_h","is_in_window","saving","orig_iw","hours_from_start"])

    out_path = OUTPUTS / "phase1_demand_NET_updated.csv.gz"
    demand.to_csv(out_path, index=False, compression={"method":"gzip","compresslevel":1})
    print(f"  [{time.time()-t0:.1f}s] saved {out_path.name}  rows={len(demand):,}")

    # === Reporting ===  (itype_map was loaded above -- the #25 age check needs it too)
    orig_df = pd.read_csv(src)
    orig_df["item_type"] = orig_df["item_code"].map(itype_map).fillna("(unknown)")
    demand["item_type"] = demand["item_code"].map(itype_map).fillna("(unknown)")

    try:
        gross_q = pd.to_numeric(orig_df["demand_qty"], errors="coerce").fillna(0).sum()
        net_q   = pd.to_numeric(demand["demand_qty"], errors="coerce").fillna(0).sum()
        saved   = gross_q - net_q
        print(f"\n  MRP NETTING SUMMARY")
        print(f"    gross rows={len(orig_df):,}  ->  net rows={len(demand):,}")
        print(f"    gross qty={gross_q:,.0f}  net qty={net_q:,.0f}  "
              f"saved={saved:,.0f} ({100*saved/max(gross_q,1):.1f}%)")
        by = (demand.groupby("item_type")["demand_qty"].sum()
                    .sort_values(ascending=False).head(10))
        print("    top item_types by NET demand:")
        for k, v in by.items():
            print(f"      {str(k)[:28]:28s} {v:,.0f}")
    except Exception as _re:
        print(f"  (reporting skipped: {_re})")

    print(f"  [{time.time()-t0:.1f}s] PHASE 1c complete  ->  {out_path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())