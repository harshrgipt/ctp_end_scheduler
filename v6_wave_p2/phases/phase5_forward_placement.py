#!/usr/bin/env python3
"""
phase5_forward_placement.py -- Forward MRP placement with JIT + FRC campaigns.

KEY CHANGES (FRC release):
  1. Dispatch sort: (first_need asc, lot_id) -> natural interleave.
  2. Strict JIT placement -- every lot scheduled at target_finish = first_need - min_aging.
     Predecessor wins if pred.finish + min_aging > target_start.
  3. FRC campaigns placed atomically as one block on FRC machine.
     Same wire consecutive -> no cooldown. Different wire -> 6 h cool-down.
  4. Same-item cap implicit via (first_need asc) dispatch.

Optimised with bisect for first_fit + insort, and precomputed item aging in ns.
"""
from __future__ import annotations
import sys, pathlib, yaml, re, bisect, os
import pandas as pd
import numpy as np
from collections import defaultdict, deque

ROOT = pathlib.Path(__file__).resolve().parent.parent
INPUTS  = ROOT/"inputs"
OUTPUTS = ROOT/"outputs2"           # NEW WRITE LOCATION
OUTPUTS.mkdir(parents=True, exist_ok=True)
PRIOR_OUTPUTS = ROOT/"outputs"      # Phase 1a / 1.5 outputs (already-run, re-used)
RUN_SUFFIX = "_updated"


def _suff(name):
    """Insert _updated before the extension (handles .csv.gz, .xlsx, .csv)."""
    if name.endswith(".csv.gz"):
        return name[:-7] + RUN_SUFFIX + ".csv.gz"
    if name.endswith(".csv"):
        return name[:-4] + RUN_SUFFIX + ".csv"
    if name.endswith(".xlsx"):
        return name[:-5] + RUN_SUFFIX + ".xlsx"
    return name + RUN_SUFFIX

import re as _re

DEFAULT_CHANGEOVER_MIN = 15
MIXING_CHANGEOVER_MIN  = 2
INTRA_CAMP_CHANGEOVER_MIN = 0
PRE_CURING_BUFFER_H    = 72.0
RESPECT_LFT            = False
LFT_GRACE_HOURS        = 24
MAX_HORIZON_DAYS       = 365

# === TARGET WIP HOURS (rolling-buffer maintenance per item-type) ===
# Producer must start no LATER than (consumer_first_need - target_wip_hours).
# This keeps a N-hour buffer alive throughout the schedule — plant never lets
# WIP deplete to zero before producing replacement.
TARGET_WIP_HOURS = {
    "FINAL COMPOUND":               72.0,   # avg max_aging 108h -> 72h buffer is safe
    "SideWall":                     24.0,
    "Tread":                        24.0,
    "Inner Liner":                  24.0,
    "Cap Strip":                     8.0,   # short aging 24h, tight buffer
    "Carcass":                      16.0,   # 24h max_aging - 8h safety = 16h buffer
                                            # Stage-1 produces ahead so Stage-2 (6 mach) is fed
                                            # continuously from carcass WIP pool of 15 Stage-1 machines
    "Green Tyres":                   8.0,   # 48h max_aging - shorter buffer, GT goes to curing fast
    "Bead Bundle":                  12.0,
    "Bead Apex":                    12.0,
    "Rubberized Steel Belt":        12.0,
    "Rubberized Ply":               12.0,
    "Rubberized Steel Belt-mother roll": 24.0,
    "Rubberized Ply-mother roll":   24.0,
    "Pre Cap Strip":                 8.0,
    "Chaffer":                      12.0,
    "Steel Belt Edge Strip":        12.0,
    "Steel Belt":                   12.0,
    "Apex":                          8.0,
    "Ply":                          12.0,
    "CALANDARED ROLL":              24.0,
    "PRE CUT ROLL MATERIAL":         8.0,
    "Bead Wire":                    24.0,
}

# V6_wave: ASAP for upstream / LFT for terminal building+curing.
TERMINAL_DEPT_TOKENS = ("BUILD", "TBM", "CURING")

# === PARENT-AWARE CHANGEOVER (cutter family) ===
PARENT_AWARE_CUTTERS = {"WBC", "WBC NEW", "LTBC", "LTBCNew", "LTBC NEW", "HTBC", "FISCHER"}
_PARENT_RE = _re.compile(r'^([A-Z]+\d+(?:_B\d+|_OUTER)?)')

def parent_of(item_code):
    if not item_code: return ""
    m = _PARENT_RE.match(str(item_code).strip())
    return m.group(1) if m else str(item_code).strip()

# === PER-MACHINE CHANGEOVER RULES (item-type-aware extruders + flat) ===
# Triplex/Quadraplex: same item-type = 5 min, cross-type (e.g. SW<->Tread) = 50 min
TRIPLEX_LIKE = {"TRIPLEX", "QUADRAPLEX"}
# Duplex: flat 5 min always
DUPLEX_FLAT_MIN = 5
# Dual / Quintuplex: flat 6 min always
DUAL_FLAT_MIN = 6
QUINTUPLEX_FLAT_MIN = 6

# === CUTTER MOTHER-ROLL MODEL (production-scheduling-realistic for tyre cutters) ===
# Plant reality: when a mother roll (e.g., CPJ120 = 400,000 MM lot from FRC) is
# loaded onto a cutter, the operator runs ALL the dim-variant cuts they can from
# THAT roll (different widths/angles) before swapping. 3 min between cuts (just
# re-set width/angle). 15 min to swap to a new mother roll (any new lot_id,
# even same parent, requires physical mount/unmount = different MHE).
MOTHER_ROLL_MAX_MM = 400_000.0   # mpq_max for Rubberized Steel Belt-mother roll
LFT_PRESSURE_THRESHOLD_H = 12.0  # if other-parent lot has <12h slack, force switch
# Per-cutter runtime state (initialized in main()):
#   cutter_loaded_lot_id[m]    -> str  (specific FRC mother-roll lot loaded)
#   cutter_loaded_parent[m]    -> str  (e.g., "CPJ120")
#   cutter_roll_remaining_mm[m] -> float (MM left on the loaded mother roll)


def compute_changeover_for_cutter(machine, prev_item, curr_item, curr_qty,
                                   mm_per_cut_map,
                                   cutter_loaded_parent, cutter_loaded_lot_id,
                                   cutter_roll_remaining_mm,
                                   curr_lot_id=None):
    """Cutter-specific changeover with mother-roll life-cycle model.
    Returns (changeover_min, mm_consumed, will_swap_roll).
    """
    if not prev_item:  # first lot on machine — no changeover, fresh roll
        mother_roll_parent, mm_per_unit = mm_per_cut_map.get(curr_item, (None, 0.0))
        mm_needed = curr_qty * mm_per_unit
        return 0, mm_needed, True  # treat first lot as "loading roll"
    parent_curr = parent_of(curr_item)
    parent_loaded = cutter_loaded_parent.get(machine, "")
    mother_roll_parent, mm_per_unit = mm_per_cut_map.get(curr_item, (None, 0.0))
    mm_needed = curr_qty * mm_per_unit
    roll_left = cutter_roll_remaining_mm.get(machine, 0.0)
    # Case A: same parent loaded AND roll has enough MM left -> 3 min cut re-set
    if parent_loaded == parent_curr and roll_left >= mm_needed:
        return 3, mm_needed, False  # no swap, just adjust width/angle
    # Case B/C: must swap to a new mother roll (15 min)
    return 15, mm_needed, True


def compute_changeover_min(machine, dept, prev_item, prev_itype, curr_item, curr_itype):
    """Returns changeover minutes for THIS lot (after prev lot on the same machine).
    Production-scheduling-realistic rule set per machine.
    NOTE: For CUTTER family, this is a FALLBACK; the dispatcher uses
    compute_changeover_for_cutter() which is parent+roll-state-aware.
    """
    if not prev_item:  # first lot on machine — no changeover
        return 0
    m_up = str(machine or "").upper()
    d_up = str(dept or "").upper()
    # Cutter family — parent-aware fallback (replaced by full mother-roll model in dispatcher)
    if str(machine).strip() in PARENT_AWARE_CUTTERS:
        return 3 if parent_of(prev_item) == parent_of(curr_item) else 15
    # Duplex — flat 5
    if "DUPLEX" in m_up:
        return DUPLEX_FLAT_MIN
    # Quintuplex — flat 6
    if "QUINTUPLEX" in m_up:
        return QUINTUPLEX_FLAT_MIN
    # Triplex / Quadraplex — item-type-aware
    if any(t in m_up for t in TRIPLEX_LIKE):
        if str(prev_itype).strip() == str(curr_itype).strip():
            return 5
        return 50
    # Dual — flat 6 (be careful: must not match "DUAL" inside other names; check token)
    if m_up == "DUAL" or m_up.startswith("DUAL "):
        return DUAL_FLAT_MIN
    # Mixing / Final Mixing — 2 min (existing behavior)
    if "MIX" in d_up:
        return MIXING_CHANGEOVER_MIN
    # Default
    return DEFAULT_CHANGEOVER_MIN


def build_mm_per_cut_map(bom_df):
    """From BOM, build: cut_item_code -> (mother_roll_parent_code, mm_per_unit).
    Looks for BOM rows where Parent looks like 'CPJ120-108MM/29°' (dim-variant)
    and child is the mother roll (e.g., 'CPJ120') with child_Unit == MM.
    """
    out = {}
    if bom_df is None or bom_df.empty:
        return out
    # The BOM row format: Parent (cut), child (mother roll), child_quantity (MM per cut)
    for _, r in bom_df.iterrows():
        par = str(r.get("Parent", "")).strip()
        ch  = str(r.get("child", "")).strip()
        unit = str(r.get("child_Unit", "")).strip().upper()
        try:
            qty = float(r.get("child_quantity", 0))
        except (TypeError, ValueError):
            qty = 0
        if not par or not ch or qty <= 0 or unit != "MM":
            continue
        # Heuristic: a "cut variant" parent has a hyphen-dimension suffix like -108MM/
        if "-" not in par or "MM" not in par.upper():
            continue
        # If we already have a row for this cut item, keep first
        if par in out:
            continue
        out[par] = (ch, qty)
    return out

# === AEST CAPACITY-AWARE for compounds (replaces blanket NO_AEST) ===
# Old behavior: MASTER/FINAL COMPOUND bypass AEST → ASAP from schedule_open → 706h
# producer-consumer gaps when consumer is pulled late by downstream bottleneck.
# New behavior: target start = max(earliest, consumer_first_need - max_aging - safety)
# This keeps mixer fed but never produces > max_aging ahead of consumer.
NO_AEST_ITEM_TYPES = set()  # disabled — use capacity-aware AEST for everyone
AGING_SAFETY_BUFFER_H = 6   # 6h buffer before producer can age out

def _is_terminal_dept(dept_str: str) -> bool:
    d = str(dept_str or "").upper()
    return any(tok in d for tok in TERMINAL_DEPT_TOKENS)


def _read(p):
    for enc in ("utf-8","latin-1"):
        try: return pd.read_csv(p, encoding=enc, engine="python",
                                on_bad_lines="skip", dtype=str, quoting=0)
        except UnicodeDecodeError: continue
    raise IOError(p)

# ============================================================
# DB-AWARE MASTER LOADER (auto-inserted by DB-only migration)
# Routes `load master` calls to MySQL when cfg["data_source"]=="db".
# Falls back to the existing local CSV read otherwise.
# ============================================================
def _db_or_csv(_key, _cfg=None):
    try:
        import sys as _s, pathlib as _p
        _s.path.insert(0, str(_p.Path(__file__).resolve().parent))
        from db_loader import load_input
        return load_input(_key, _cfg)
    except Exception as _e:
        # Fall back to CSV when DB or db_loader is unavailable
        _fp = (_cfg or {}).get("files", {})
        _fname = _fp.get(_key)
        if _fname is None:
            raise
        return _read(INPUTS / _fname)


def load_cfg(): return yaml.safe_load(open(ROOT/"config.yaml"))


def aging_hours(v, u):
    try: v = float(v)
    except (TypeError, ValueError): return 0.0
    u = str(u or "").strip().upper()
    if u.startswith("DAY"): return v*24.0
    if u.startswith("MIN"): return v/60.0
    return v


def build_aging_map(am):
    out = {}
    for _, r in am.iterrows():
        code = str(r["ItemCode"]).strip()
        if code:
            out[code] = (aging_hours(r["MinAging"], r["MinAgingUnit"]),
                         aging_hours(r["MaxAging"], r["MaxAgingUnit"]))
    return out


def _load_csv(name_candidates):
    for n in name_candidates:
        p = OUTPUTS/_suff(n)
        if p.exists() and p.is_file():
            df = pd.read_csv(p, low_memory=False)
            print(f"  loaded {p.name}  rows={len(df):,}", flush=True)
            return df
    raise FileNotFoundError(f"no file found from {name_candidates}")


def parse_machines(s):
    if pd.isna(s) or not s: return []
    out = []
    for tok in str(s).split(","):
        m = tok.strip().strip("'\"")
        if m and m.upper() not in ("NAN","NONE",""):
            out.append(m)
    return out


def first_fit_jit(busy, earliest_ns, target_start_ns, duration_ns):
    """JIT-aware first-fit (bisect-optimised). busy = sorted [(start_ns,end_ns)]."""
    n = len(busy)
    if n == 0:
        return max(earliest_ns, target_start_ns)
    last_end = busy[-1][1]
    if target_start_ns >= last_end and target_start_ns >= earliest_ns:
        return target_start_ns
    if earliest_ns >= last_end:
        return max(earliest_ns, target_start_ns)
    idx = bisect.bisect_left(busy, (earliest_ns,))
    cur = earliest_ns
    if idx > 0:
        prev_end = busy[idx - 1][1]
        if prev_end > cur:
            cur = prev_end
    best = None
    for i in range(idx, n):
        s, e = busy[i]
        if s > cur and (s - cur) >= duration_ns:
            place_start = max(cur, min(target_start_ns, s - duration_ns))
            if place_start >= target_start_ns:
                return place_start
            if best is None or place_start > best:
                best = place_start
        if e > cur:
            cur = e
    place_start = max(cur, target_start_ns)
    if best is None or place_start > best:
        best = place_start
    return best


def main():
    print("\n" + "=" * 65)
    print("  PHASE 5 - Forward Placement (JIT + FRC campaigns)")
    print("=" * 65)
    cfg = load_cfg()
    pre_curing_buffer_h = float(cfg.get("pre_curing_buffer_h", PRE_CURING_BUFFER_H))
    frc_cooldown_min    = float(cfg.get("frc_cooldown_min", 360))
    print(f"  pre_curing_buffer_h: {pre_curing_buffer_h}")
    print(f"  frc_cooldown_min:    {frc_cooldown_min}")

    print("\n  Loading inputs...")
    lots = _load_csv(["phase2_lots.csv","phase2_lots_v2.csv"])
    edges = _load_csv(["phase3_dag_edges.csv.gz","phase3_dag_edges.csv"])
    blocks = _load_csv(["phase2_lot_blocks.csv.gz","phase2_lot_blocks.csv"])
    times = _load_csv(["phase4_lot_times.csv"])
    am = _db_or_csv("aging_master", cfg)
    aging_map = build_aging_map(am)

    blocks["need_by"] = pd.to_datetime(blocks["need_by"], errors="coerce")
    first_curing = blocks["need_by"].min()

    # V1 fix: anchor T0 (schedule turn-on) at plan.startTime.min().
    # All machines begin from this moment — not earlier and not later.
    plan_start = None
    try:
        _plan_df = _db_or_csv("plan", cfg)
        _st_col = pd.to_datetime(_plan_df["startTime"], errors="coerce")
        if _st_col.notna().any():
            plan_start = _st_col.min()
    except Exception as _pe:
        print(f"  [WARN] could not derive plan.startTime.min ({_pe})")
    if plan_start is not None and not pd.isna(plan_start):
        T0 = plan_start
        print(f"  T0 = plan.startTime.min() = {T0}  (all machines start here)")
    else:
        T0 = first_curing - pd.Timedelta(hours=pre_curing_buffer_h)
        print(f"  T0 (fallback) = {T0}")

    lots["duration_h"]  = pd.to_numeric(lots["duration_hours"], errors="coerce").fillna(0)
    lots["machines_l"]  = lots["machines"].apply(parse_machines)
    lots["is_belt"]     = lots["is_belt"].astype(str).str.lower().isin(("true","1","yes","y"))
    lots["first_need"]  = pd.to_datetime(lots["first_need"], errors="coerce")
    lots["last_need"]   = pd.to_datetime(lots["last_need"], errors="coerce")

    # ------------------------------------------------------------------
    # V6_wave WIP INJECTION (FIFO):
    # Earliest-needed consumer lots of each item draw from starting WIP first.
    # When cumulative lot_qty would exceed the available WIP for that item,
    # we stop (don't over-shrink) and let real production take over.
    # WIP-covered lots are dropped from the working set before topo / scheduling.
    # ------------------------------------------------------------------
    wip_path = OUTPUTS / "WIP_simulation_May2026.csv"
    wip = pd.read_csv(wip_path) if wip_path.exists() else pd.DataFrame()
    wip_by_item = {}
    if not wip.empty:
        for _, r in wip.iterrows():
            item = str(r["itemcode"]).strip()
            try:
                qty = float(r["availableinventory"])
            except (TypeError, ValueError):
                qty = 0.0
            wip_by_item[item] = wip_by_item.get(item, 0.0) + qty
    print(f"  WIP loaded: {len(wip_by_item):,} items, {sum(wip_by_item.values()):,.0f} total qty")

    # Build per-item lot list sorted FIFO by first_need; consume WIP greedily.
    wip_covered_lots = set()
    if wip_by_item:
        if "lot_qty" in lots.columns:
            _lot_qty_series = pd.to_numeric(lots["lot_qty"], errors="coerce").fillna(0.0)
        else:
            _lot_qty_series = pd.Series(0.0, index=lots.index)
        lots["_wip_lot_qty"] = _lot_qty_series
        for item, group in lots.sort_values(["item_code", "first_need"]).groupby("item_code"):
            avail = wip_by_item.get(item, 0.0)
            if avail <= 0:
                continue
            consumed = 0.0
            for _, lot in group.iterrows():
                if consumed >= avail:
                    break
                lq = float(lot["_wip_lot_qty"])
                if lq <= 0:
                    continue
                if consumed + lq <= avail:
                    wip_covered_lots.add(lot["lot_id"])
                    consumed += lq
                else:
                    # partial coverage - keep this lot for v1 (don't over-shrink)
                    break
        lots.drop(columns=["_wip_lot_qty"], inplace=True)
    print(f"  WIP-covered lots (will be skipped): {len(wip_covered_lots):,}")
    print(f"  Total Phase 2 lots: {len(lots):,}")
    print(f"  Lots that will be scheduled: {len(lots) - len(wip_covered_lots):,}")

    # Capture lot_qty / item mapping BEFORE we drop covered lots so audit can use them.
    if "lot_qty" in lots.columns:
        lot_qty_full = dict(zip(lots["lot_id"],
                                pd.to_numeric(lots["lot_qty"], errors="coerce").fillna(0.0)))
    else:
        lot_qty_full = {}
    lot_item_full = dict(zip(lots["lot_id"], lots["item_code"]))

    # Filter lots to remove WIP-covered ones.
    if wip_covered_lots:
        before = len(lots)
        lots = lots[~lots["lot_id"].isin(wip_covered_lots)].copy()
        print(f"  Lots after WIP filter: {len(lots):,} (dropped {before - len(lots):,})")

    # Filter edges to remove any whose producer OR consumer was WIP-covered.
    if wip_covered_lots:
        before_e = len(edges)
        edges = edges[
            ~edges["producer_lot"].isin(wip_covered_lots) &
            ~edges["consumer_lot"].isin(wip_covered_lots)
        ].copy()
        print(f"  Edges after WIP filter: {len(edges):,} (dropped {before_e - len(edges):,})")
    # ------------------------------------------------------------------

    lot_ids       = lots["lot_id"].tolist()
    lot_set       = set(lot_ids)
    duration_h    = dict(zip(lots["lot_id"], lots["duration_h"]))
    lot_item      = dict(zip(lots["lot_id"], lots["item_code"]))
    # V6_wave selective AEST: item_type drives whether AEST applies (off for bottleneck
    # items like MASTER COMPOUND / FINAL COMPOUND so the bottleneck mixer never starves).
    if "item_type" in lots.columns:
        lot_item_type = dict(zip(lots["lot_id"], lots["item_type"].fillna("").astype(str).str.strip().str.upper()))
    else:
        lot_item_type = {}
    lot_op        = dict(zip(lots["lot_id"], lots["operation"]))
    lot_dept      = dict(zip(lots["lot_id"], lots["department"]))
    lot_eq        = dict(zip(lots["lot_id"], lots["equipment"]))
    lot_machines  = dict(zip(lots["lot_id"], lots["machines_l"]))
    lot_is_belt   = dict(zip(lots["lot_id"], lots["is_belt"]))
    lot_first_need= dict(zip(lots["lot_id"], lots["first_need"]))
    # CUTTER MODEL: per-lot qty (NOS) needed for mother-roll MM consumption math
    if "lot_qty" in lots.columns:
        lot_qty = dict(zip(lots["lot_id"], pd.to_numeric(lots["lot_qty"], errors="coerce").fillna(0)))
    else:
        lot_qty = {}
    lot_camp_id   = dict(zip(lots["lot_id"], lots["campaign_id"].fillna("").astype(str)))
    lot_wire      = dict(zip(lots["lot_id"], lots["wire_type"].fillna("").astype(str)))
    lot_camp_start= dict(zip(lots["lot_id"], lots["is_campaign_start"].astype(str).str.lower().isin(("true","1","yes","y"))))
    lot_camp_end  = dict(zip(lots["lot_id"], lots["is_campaign_end"].astype(str).str.lower().isin(("true","1","yes","y"))))
    # V6_wave: wave_first for wave-priority dispatch
    if "wave_first" in lots.columns:
        lot_wave_first = dict(zip(lots["lot_id"], lots["wave_first"].fillna("Z99").astype(str)))
    else:
        lot_wave_first = {lid: "Z99" for lid in lots["lot_id"]}

    # V6_wave MHE model: per-MHE drum material flow.
    # mhe_total = drums produced sequentially during the lot's duration.
    # First drum ready at p_start + p_dur / mhe_total; nth drum at p_start + n*p_dur/mhe_total.
    # Downstream may pull as soon as drum 1 ages out - no need to wait for whole batch.
    if "mhe_total" in lots.columns:
        lot_mhe_total = dict(zip(lots["lot_id"],
                                  pd.to_numeric(lots["mhe_total"], errors="coerce").fillna(1).astype(int)))
    else:
        lot_mhe_total = {lid: 1 for lid in lots["lot_id"]}

    # V6_wave anti-monopoly: dispatch MHE-drum 0 of every item before drum 1 etc.
    if "mhe_index" in lots.columns:
        lot_mhe_index = dict(zip(lots["lot_id"],
                                   pd.to_numeric(lots["mhe_index"], errors="coerce").fillna(0).astype(int)))
    else:
        lot_mhe_index = {lid: 0 for lid in lots["lot_id"]}
    if "batch_id" in lots.columns:
        lot_batch_id = dict(zip(lots["lot_id"], lots["batch_id"].fillna("").astype(str)))
    else:
        lot_batch_id = {lid: lid for lid in lots["lot_id"]}
    lst_map = dict(zip(times["lot_id"], pd.to_datetime(times["LST"], errors="coerce")))
    lft_map = dict(zip(times["lot_id"], pd.to_datetime(times["LFT"], errors="coerce")))
    # V6_wave AEST: aging-aware earliest-start floor from Phase 4 planning policy.
    # If column is absent (legacy Phase 4 output), falls back to pure ASAP behaviour.
    if "AEST" in times.columns:
        aest_map = dict(zip(times["lot_id"], pd.to_datetime(times["AEST"], errors="coerce")))
        n_aest = sum(1 for v in aest_map.values() if pd.notna(v))
        print(f"  AEST data loaded for {n_aest:,} lots (upstream ASAP will be bounded by AEST)")
    else:
        aest_map = {}
        print(f"  AEST column missing - upstream uses pure ASAP (no aging-aware floor)")
    # OPTION C: slack-based placement. Slack <= 0 -> critical -> ASAP.
    slack_map = {}
    if "slack_h" in times.columns:
        slack_map = dict(zip(times["lot_id"], pd.to_numeric(times["slack_h"], errors="coerce").fillna(1e9)))
    elif "slack_hours" in times.columns:
        slack_map = dict(zip(times["lot_id"], pd.to_numeric(times["slack_hours"], errors="coerce").fillna(1e9)))
    else:
        # Fallback: compute slack ourselves from LFT and a rough est
        for lid in times["lot_id"]:
            slack_map[lid] = 1e9   # treat all as non-critical
    print(f"  Slack data loaded for {sum(1 for v in slack_map.values() if v <= 0):,} critical lots (slack <= 0)")

    successors   = defaultdict(list)
    predecessors = defaultdict(list)
    for u, v in zip(edges["producer_lot"], edges["consumer_lot"]):
        if u in lot_set and v in lot_set:
            successors[u].append(v); predecessors[v].append(u)

    campaigns = {}
    for lid in lot_ids:
        cid = lot_camp_id.get(lid, "")
        if not cid: continue
        c = campaigns.setdefault(cid, {"wire": lot_wire.get(lid, ""), "lots": []})
        c["lots"].append(lid)
    for cid, c in campaigns.items():
        big_n = pd.Timestamp("2099-12-31")
        c["lots"].sort(key=lambda l: (lot_first_need.get(l, big_n), l))
        c["n_total"] = len(c["lots"])
        c["ready"] = 0
    print(f"  Belt campaigns: {len(campaigns)}")

    in_deg = {l: 0 for l in lot_ids}
    for u, succs in successors.items():
        for v in succs:
            if v in in_deg: in_deg[v] += 1
    import heapq
    big_need = pd.Timestamp("2099-12-31")
    # V6_wave ROUND-ROBIN dispatch: (wave_first, mhe_index, first_need, item_code, lot_id).
    #   wave_first    -> W01 lots dispatch before W02 etc.
    #   mhe_index     -> drum 0 of every item across all items dispatches BEFORE drum 1
    #                   of any item. This is the anti-monopoly key: prevents one item
    #                   from running consecutively on a bottleneck mixer for hours.
    #   first_need    -> within same drum index, earlier-needed lots go first.
    #   item_code     -> alphabetical tie-break (consistent interleaving across runs).
    #   lot_id        -> final tie-break.
    def _key(l):
        return (lot_wave_first.get(l, "Z99"),
                lot_mhe_index.get(l, 0),
                lot_first_need.get(l, big_need),
                lot_item.get(l, ""),
                l)
    heap = []
    for l, d in in_deg.items():
        if d == 0:
            heapq.heappush(heap, (_key(l), l))
    topo = []
    while heap:
        _, u = heapq.heappop(heap)
        topo.append(u)
        for v in successors.get(u, ()):
            in_deg[v] -= 1
            if in_deg[v] == 0:
                heapq.heappush(heap, (_key(v), v))
    if len(topo) < len(lot_ids):
        seen = set(topo)
        for l in lot_ids:
            if l not in seen: topo.append(l)
    print(f"  Topological order computed: {len(topo):,} lots")

    # === CASCADING ORPHAN DETECTION (production-scheduling expert fix) ===
    # A lot is an orphan if it has NO downstream consumer that reaches a
    # terminal (Building / Curing). Single-level orphan check misses
    # CASCADES: cutter → orphan, then Stage-1 → orphan, then FRC → orphan.
    # We iteratively mark orphans backward from terminals until convergence.
    #
    # Algorithm (reverse-topo backward sweep):
    #   1. Mark all terminal lots (Building / Curing) as "reaches_terminal".
    #   2. For each lot in REVERSE topo order, if any of its successors
    #      reaches a terminal, this lot also reaches terminal.
    #   3. Otherwise, this lot is an orphan (no productive consumer).
    #
    # Lots marked as orphans are SKIPPED in the placement loop below.
    reaches_terminal = set()
    for lid in lot_ids:
        if _is_terminal_dept(lot_dept.get(lid, "")):
            reaches_terminal.add(lid)
    # Process in REVERSE topo so we mark consumers before producers.
    for lid in reversed(topo):
        if lid in reaches_terminal:
            continue
        for s in successors.get(lid, ()):
            if s in reaches_terminal:
                reaches_terminal.add(lid)
                break
    cascade_orphans = set()
    for lid in lot_ids:
        if lid not in reaches_terminal:
            cascade_orphans.add(lid)
    print(f"  Cascading orphans detected: {len(cascade_orphans):,} lots "
          f"(out of {len(lot_ids):,} total — {100*len(cascade_orphans)/max(len(lot_ids),1):.1f}%)")

    # === QUANTITY-AWARE OVER-PRODUCTION DETECTION (DISABLED) ===
    # Previously: counted consumer LOTS but a single Stage-2 GT lot might
    # consume MULTIPLE carcass MHEs. Counting by lot drastically under-
    # estimated demand and dropped 78% of valid lots (47K -> 10K placed,
    # 0 GT produced — completely broken schedule).
    #
    # The proper fix requires QUANTITY tracking: sum producer qtys per item
    # and compare to BOM-cascaded consumer qty demand. That's a Phase 1c/
    # Phase 2 fix, not a Phase 5 retrofit.
    #
    # For now, rely on:
    #   1. Cascading orphan detection (reaches_terminal) — handles dead-end chains
    #   2. Phase 1c MRP cascade — already removes WIP-covered demand
    # The remaining FRC > Cutter inversion is acceptable: FRC has some
    # over-production but it doesn't break the schedule horizon.

    machine_busy = defaultdict(list)
    machine_last_camp_wire = defaultdict(str)
    machine_last_camp_end_ns = defaultdict(int)
    machine_busy_ns = defaultdict(int)
    machine_last_item = defaultdict(str)
    machine_last_itype = defaultdict(str)

    # === BUILDING MACHINE CYCLE TIMES (per-machine real plant data) ===
    # Override routing's per-SKU proc_time with per-machine cycle_sec.
    # Fast machines (e.g. 8001 @ 100s) get shorter lot durations than slow (7701 @ 240s).
    machine_cycle_sec = {}  # machine_code -> cycle_sec for building MGs
    try:
        try:
            bct = _db_or_csv("building_cycle_times", cfg)
        except Exception:
            bct_path = INPUTS / "building_cycle_times.csv"
            bct = pd.read_csv(bct_path) if bct_path.exists() else pd.DataFrame()
        if not bct.empty:
            for _, r in bct.iterrows():
                m = str(r["Machine"]).strip()
                cs = float(r["cycle_sec"])
                if m and cs > 0:
                    machine_cycle_sec[m] = cs
            print(f"  BUILDING CYCLE TIMES: {len(machine_cycle_sec)} machines loaded")
    except Exception as _e:
        print(f"  BUILDING CYCLE TIMES: load skipped ({_e})")
    # CUTTER MOTHER-ROLL STATE — per-cutter tracking for parent batching.
    # When a cut variant comes in, dispatcher checks if parent is already loaded
    # AND mother roll has enough MM left → 3 min cut re-set. Else 15 min swap.
    cutter_loaded_parent = defaultdict(str)
    cutter_loaded_lot_id = defaultdict(str)
    cutter_roll_remaining_mm = defaultdict(lambda: 0.0)
    # Load BOM mm-per-cut map ONCE — for cutter-family lots only.
    try:
        _bom_df = _db_or_csv("bom", cfg)
        mm_per_cut_map = build_mm_per_cut_map(_bom_df)
        print(f"  CUTTER MODEL: mm-per-cut entries: {len(mm_per_cut_map):,}")
    except Exception as _e:
        print(f"  CUTTER MODEL: BOM load failed ({_e}) - defaulting to flat 3/15 min")
        mm_per_cut_map = {}

    DEFAULT_MIN_AGE_H = pre_curing_buffer_h
    DEFAULT_MAX_AGE_H = 365 * 24.0
    NS_PER_H = int(3600 * 1e9)
    NS = 1e9
    item_min_age_ns = {}
    item_max_age_ns = {}
    def _ages_ns(item):
        if item in item_min_age_ns:
            return item_min_age_ns[item], item_max_age_ns[item]
        mn, mx = aging_map.get(item, (DEFAULT_MIN_AGE_H, DEFAULT_MAX_AGE_H))
        mn_ns = int(mn * NS_PER_H)
        mx_ns = int(mx * NS_PER_H)
        item_min_age_ns[item] = mn_ns
        item_max_age_ns[item] = mx_ns
        return mn_ns, mx_ns

    schedule = {}
    infeas   = []
    aging_v  = []
    T0_ns = pd.Timestamp(T0).value
    HORIZON_NS = int(MAX_HORIZON_DAYS * 24 * NS_PER_H)
    horizon_cutoff_ns = T0_ns + HORIZON_NS
    # V6_wave: derive horizon from PLAN's max endTime (not plan_params), so the
    # horizon = actual last block-finish in the plan. plan_params.planEndDate
    # can be stale/conservative; the plan itself is the ground truth.
    horizon = None
    try:
        plan = _db_or_csv("plan", cfg)
        if "endTime" in plan.columns:
            et = pd.to_datetime(plan["endTime"], errors="coerce")
            if et.notna().any():
                horizon = et.max()
                if pd.isna(horizon): horizon = None
    except Exception as _e:
        pass
    # V1 PLAN-START HARD FLOOR
    # All placement floors are clamped to PLAN_START_NS so no machine ever runs
    # before plan.startTime.min(). This is the operative floor used by the smart
    # picker; NEG_INF_NS is kept only as a sentinel for "no floor yet".
    PLAN_START_NS = T0_ns
    NEG_INF_NS = pd.Timestamp("2000-01-01").value
    # Global safety belt for AEST (non-bottleneck items only).
    GLOBAL_MAX_LOOKBACK_H = float(cfg.get("global_max_lookback_h", 168))
    GLOBAL_MAX_LOOKBACK_NS = int(GLOBAL_MAX_LOOKBACK_H * 3600 * NS)
    # SCHEDULE OPEN was previously `first_curing - schedule_open_h` which sat
    # before plan_start. We now anchor it AT plan_start so the placement loop
    # cannot start any lot before the published plan window.
    SCHEDULE_OPEN_NS = PLAN_START_NS
    print(f"  Schedule-open floor: {pd.Timestamp(SCHEDULE_OPEN_NS)}  (= plan.startTime.min)")
    # HORIZON enforcement: if any lot's finish > horizon, flag PAST_HORIZON.
    ENFORCE_HORIZON = bool(cfg.get("enforce_strict_horizon", False))
    HORIZON_LIMIT_NS = pd.Timestamp(horizon).value if (horizon is not None) else None
    print(f"  Strict horizon:      {ENFORCE_HORIZON} (horizon={horizon})")

    # V6_wave PIPELINE PLACEMENT: anchor each lot to its wave window.
    # wave_anchor_ns[wave_id] = T0 + (wave_idx - 1) * wave_duration
    # Each lot starts ASAP within its wave; if predecessors push later, follow them.
    WAVE_DUR_NS = int(3 * 24 * 3600 * NS)
    def _wave_anchor(wave_id):
        try:
            wi = int(str(wave_id).lstrip("W"))
        except (ValueError, TypeError):
            return T0_ns
        # W01 -> anchor T0; W02 -> T0 + 3d; W03 -> T0 + 6d; ...
        return T0_ns + (wi - 1) * WAVE_DUR_NS

    def insert_busy(machine, s_ns, e_ns):
        bisect.insort(machine_busy[machine], (s_ns, e_ns))
        # Track accumulated busy time for tie-break (drains over-loaded machines).
        machine_busy_ns[machine] += max(0, e_ns - s_ns)

    def place_one_lot_jit(lid):
        """V6_wave per-MHE-flow placement (ASAP upstream / LFT terminal).

        Material availability floor (earliest_ns):
          For each predecessor sub-lot p with mhe_total=N:
            first_drum_ready  = p_start + p_dur / N
            material_ready    = first_drum_ready + min_aging[p_item]
          earliest_ns = max(material_ready) across all preds.

        Target start:
          Terminal dept (BUILDING/TBM/CURING) -> LFT-driven (target = LFT - dur).
          Upstream dept (Mixing/Calendar/Cutter/etc.) -> ASAP (target = earliest).
        """
        dur_h = float(duration_h.get(lid, 0))
        dur_ns = int(dur_h * 3600 * NS)
        item = lot_item.get(lid, "")
        machines = lot_machines.get(lid, [])
        if not machines:
            return None

        # === POOLED-MHE PREDECESSOR MODEL ===
        # PRODUCTION-SCHEDULING-EXPERT RULE:
        #   - Predecessors of the SAME ITEM are ALTERNATIVES (any 1 MHE supplies).
        #     -> use EARLIEST first_drum_ready (whichever MHE arrives first).
        #     -> Example: 10 Stage-1 carcass MHE producers feed 1 Stage-2 consumer.
        #     -> Stage-2 takes the earliest carcass MHE, doesn't wait for all 10.
        #   - Predecessors of DIFFERENT ITEMS are REQUIRED (need all components).
        #     -> use MAX across items (need belt + ply + carcass + bead etc.).
        #
        # This matches plant reality: Stage-2 consumes from a pooled carcass WIP
        # rack — any compatible carcass works. With 15 Stage-1 machines feeding
        # 6 Stage-2 machines, Stage-2 never starves as long as one Stage-1 is
        # running ahead.
        earliest_ns = NEG_INF_NS
        preds_by_item = {}
        for p in predecessors.get(lid, ()):
            if p in schedule:
                item_p = lot_item.get(p, "")
                preds_by_item.setdefault(item_p, []).append(p)

        BIG_NS = (1 << 62)
        for item_p, p_list in preds_by_item.items():
            # For each item, find EARLIEST available producer (alternatives).
            item_earliest = BIG_NS
            for p in p_list:
                p_finish_ns = schedule[p]["finish_ns"]
                p_start_ns = schedule[p]["scheduled_start"].value
                p_dur_ns = max(0, p_finish_ns - p_start_ns)
                p_mhe = max(1, lot_mhe_total.get(p, 1))
                # First MHE drum of this sub-lot ready at p_start + p_dur / p_mhe.
                first_drum_ready_ns = p_start_ns + (p_dur_ns // p_mhe)
                p_min_ns, _ = _ages_ns(item_p)
                v = first_drum_ready_ns + p_min_ns
                if v < item_earliest:
                    item_earliest = v
            # Across DIFFERENT items: need them all -> take MAX.
            if item_earliest < BIG_NS and item_earliest > earliest_ns:
                earliest_ns = item_earliest

        # ASAP upstream (bounded by max_aging) / LFT terminal
        dept = lot_dept.get(lid, "")
        lft = lft_map.get(lid)
        lft_ns_val = pd.Timestamp(lft).value if (lft is not None and not pd.isna(lft)) else None
        if _is_terminal_dept(dept):
            # FIX 1 (top quick-win): Building has 38% spare capacity but tail extends 11 days.
            # Old: LFT-dur (JIT-late) made building wait → upstream cascade stretched.
            # New: pull building to AEST so the chain compresses upstream.
            aest = aest_map.get(lid)
            if aest is not None and not pd.isna(aest):
                aest_ns = pd.Timestamp(aest).value
                if aest_ns < SCHEDULE_OPEN_NS:
                    aest_ns = SCHEDULE_OPEN_NS
                target_start_ns = max(earliest_ns, aest_ns)
            elif lft_ns_val is not None:
                target_start_ns = max(earliest_ns, lft_ns_val - dur_ns)
            else:
                wave_id = lot_wave_first.get(lid, "Z99")
                target_start_ns = max(earliest_ns, _wave_anchor(wave_id))
        else:
            # V6_wave SELECTIVE AEST.
            itype = lot_item_type.get(lid, "")
            if itype in NO_AEST_ITEM_TYPES:
                # Bottleneck: pure ASAP from schedule-open date.
                if earliest_ns == NEG_INF_NS:
                    target_start_ns = SCHEDULE_OPEN_NS
                else:
                    target_start_ns = max(earliest_ns, SCHEDULE_OPEN_NS)
            else:
                # Non-bottleneck: AEST applies, but FIX 2 caps it at consumer_first_need - max_aging.
                # NEW: target_wip floor — keep N hours of rolling buffer alive.
                aest = aest_map.get(lid)
                lft_floor = lft_map.get(lid)
                item_min_ns, item_max_ns = _ages_ns(lot_item.get(lid, ""))
                safety_ns = int(AGING_SAFETY_BUFFER_H * NS_PER_H)
                aging_cap_ns = None
                # === F3 v3 (REVERTED) SAFE WIP TARGET ===
                # Lesson: target_wip = (max_aging-safety)/2 was too aggressive — caused
                # producer to be placed too far back which broke supply chain.
                # New rule: use itemtype default, but cap at max_aging - safety - headroom (16h).
                # For short-aging items, target_wip = 0 (JIT placement).
                target_wip_h_default = TARGET_WIP_HOURS.get(itype, 0.0)
                item_max_h = item_max_ns / NS_PER_H if item_max_ns > 0 else 0.0
                _headroom_h = AGING_SAFETY_BUFFER_H + 8.0   # 16h headroom
                if item_max_h > 0:
                    # Maximum safe WIP buffer leaving headroom inside max_aging
                    max_safe_wip_h = max(0.0, item_max_h - _headroom_h)
                    if target_wip_h_default > 0:
                        # Cap default at max_safe
                        target_wip_h = min(target_wip_h_default, max_safe_wip_h)
                    else:
                        # No itemtype default → JIT (target_wip = 0, no buffer pull)
                        target_wip_h = 0.0
                    # Force short-aging items to JIT (item_max < default+headroom -> 0)
                    if item_max_h < target_wip_h_default + _headroom_h:
                        target_wip_h = 0.0
                else:
                    target_wip_h = 0.0
                target_wip_ns = int(target_wip_h * NS_PER_H)
                wip_cap_ns = None
                if lft_floor is not None and not pd.isna(lft_floor):
                    lft_ns_local = pd.Timestamp(lft_floor).value
                    # max_aging cap: never produce more than max_aging+safety ahead of consumer
                    aging_cap_ns = lft_ns_local - dur_ns - item_max_ns - safety_ns
                    # WIP cap: start no LATER than consumer needs - target_wip_h.
                    if target_wip_h > 0:
                        wip_cap_ns = lft_ns_local - dur_ns - target_wip_ns
                if aest is not None and not pd.isna(aest):
                    aest_ns = pd.Timestamp(aest).value
                    # Safety belt: AEST cannot be earlier than LST - global_max_lookback_h
                    if lft_floor is not None and not pd.isna(lft_floor):
                        lst_ns = pd.Timestamp(lft_floor).value - dur_ns
                        aest_floor_ns = lst_ns - GLOBAL_MAX_LOOKBACK_NS
                        if aest_ns < aest_floor_ns:
                            aest_ns = aest_floor_ns
                    # FIX 2 enforce: never earlier than aging_cap_ns
                    if aging_cap_ns is not None and aest_ns < aging_cap_ns:
                        aest_ns = aging_cap_ns
                    # WIP MAINTENANCE: producer must start no later than wip_cap_ns
                    # (consumer_first_need - target_wip_hours). Keeps buffer alive.
                    if wip_cap_ns is not None and aest_ns > wip_cap_ns:
                        aest_ns = wip_cap_ns
                    # Final floor: never earlier than the plant's schedule-open date
                    if aest_ns < SCHEDULE_OPEN_NS:
                        aest_ns = SCHEDULE_OPEN_NS
                    if earliest_ns == NEG_INF_NS:
                        target_start_ns = aest_ns
                    else:
                        target_start_ns = max(earliest_ns, aest_ns)
                else:
                    # No AEST data -> CAPACITY-AWARE FALLBACK.
                    if aging_cap_ns is not None:
                        target_start_ns = max(earliest_ns, aging_cap_ns) if earliest_ns > NEG_INF_NS else aging_cap_ns
                        if target_start_ns < SCHEDULE_OPEN_NS:
                            target_start_ns = SCHEDULE_OPEN_NS
                    else:
                        target_start_ns = max(earliest_ns, SCHEDULE_OPEN_NS) if earliest_ns > NEG_INF_NS else SCHEDULE_OPEN_NS

        # PER-MACHINE CHANGEOVER + DURATION + SMART PICKER.
        # For each candidate machine compute:
        #   - per-machine duration (building MGs use building_cycle_times.csv override)
        #   - per-machine changeover (cutter model, item-type, etc.)
        #   - expected_finish = start + dur_m + co_ns_m
        # Pick by EARLIEST expected_finish (naturally favors fast + lightly-loaded).
        curr_item = lot_item.get(lid, "")
        curr_itype = lot_item_type.get(lid, "")
        curr_qty = float(lot_qty.get(lid, 0) or 0)
        TOLERANCE_NS = int(3600 * NS)
        best_machine = None
        best_start_ns = None
        best_co_ns = None
        best_dur_ns = None
        best_mm_consumed = 0.0
        best_will_swap = False
        best_score = None
        for m in machines:
            # Per-machine duration (Building MGs override from cycle_sec map)
            if m in machine_cycle_sec and curr_qty > 0:
                # cycle_sec is seconds per 1 NOS; duration = qty × cycle_sec
                dur_m_ns = int(curr_qty * machine_cycle_sec[m] * NS)
            else:
                dur_m_ns = dur_ns  # routing default
            # Per-machine changeover
            if m in PARENT_AWARE_CUTTERS and mm_per_cut_map:
                co_min_m, mm_cons, will_swap = compute_changeover_for_cutter(
                    m, machine_last_item.get(m, ""), curr_item, curr_qty,
                    mm_per_cut_map, cutter_loaded_parent, cutter_loaded_lot_id,
                    cutter_roll_remaining_mm, curr_lot_id=lid)
            else:
                co_min_m = compute_changeover_min(
                    m, lot_dept.get(lid,""),
                    machine_last_item.get(m, ""), machine_last_itype.get(m, ""),
                    curr_item, curr_itype)
                mm_cons, will_swap = 0.0, False
            co_ns_m = int(co_min_m * 60 * NS)
            # V1 hard floor: nothing on any machine before plan.startTime.min()
            if earliest_ns < PLAN_START_NS:    earliest_ns    = PLAN_START_NS
            if target_start_ns < PLAN_START_NS: target_start_ns = PLAN_START_NS
            start = first_fit_jit(machine_busy[m], earliest_ns, target_start_ns, dur_m_ns + co_ns_m)
            # SMART PICKER v2: score by expected_finish_ns (start + dur + co).
            # The 3-min vs 15-min changeover difference is ALREADY encoded in
            # expected_finish_ns via compute_changeover_for_cutter. So we don't
            # need a separate same_parent_bonus — including it as the PRIMARY
            # sort key was the bug that over-concentrated CPJ1218 cuts on WBC
            # (1,914 lots vs WBC NEW's 568 — 3.4x imbalance). Letting
            # expected_finish_ns decide naturally balances load across cutters
            # while still preferring same-parent (because the 12-min savings
            # makes the same-parent machine's expected_finish_ns earlier when
            # both machines have similar queue length).
            expected_finish_ns = start + dur_m_ns + co_ns_m
            score = (expected_finish_ns, machine_busy_ns[m])
            if best_score is None or score < best_score:
                best_machine = m
                best_start_ns = start
                best_co_ns = co_ns_m
                best_dur_ns = dur_m_ns
                best_mm_consumed = mm_cons
                best_will_swap = will_swap
                best_score = score
        co_ns = best_co_ns
        finish_ns = best_start_ns + best_dur_ns
        # Update per-machine last-item AFTER placement
        machine_last_item[best_machine] = curr_item
        machine_last_itype[best_machine] = curr_itype
        # Update cutter mother-roll state
        if best_machine in PARENT_AWARE_CUTTERS and mm_per_cut_map:
            if best_will_swap:
                # Loaded a new mother roll
                cutter_loaded_parent[best_machine] = parent_of(curr_item)
                cutter_loaded_lot_id[best_machine] = lid
                cutter_roll_remaining_mm[best_machine] = max(0.0, MOTHER_ROLL_MAX_MM - best_mm_consumed)
            else:
                # Same roll, just consumed more MM
                cutter_roll_remaining_mm[best_machine] = max(0.0, cutter_roll_remaining_mm[best_machine] - best_mm_consumed)
        return (best_machine, best_start_ns, finish_ns, co_ns)

    def place_campaign(cid):
        c = campaigns[cid]
        wire = c["wire"]
        camp_lots = c["lots"]
        if not camp_lots:
            return False
        elig = None
        for l in camp_lots:
            m_set = set(lot_machines.get(l, []))
            elig = m_set if elig is None else (elig & m_set)
        if not elig:
            for l in camp_lots:
                infeas.append({"lot_id": l, "item": lot_item.get(l,""),
                               "reason": "no_common_machine_for_campaign", "campaign_id": cid})
            return False
        dur_per_lot_ns = {}
        total_dur_ns = 0
        for l in camp_lots:
            d_ns = int(float(duration_h.get(l, 0)) * 3600 * NS)
            dur_per_lot_ns[l] = d_ns
            total_dur_ns += d_ns
        intra_co_ns = int(INTRA_CAMP_CHANGEOVER_MIN * 60 * NS)
        total_dur_ns += intra_co_ns * max(0, len(camp_lots) - 1)
        # CPM-driven: campaign anchored to the earliest LFT of its lots
        camp_target_finish_ns = None
        for l in camp_lots:
            lft = lft_map.get(l)
            if lft is not None and not pd.isna(lft):
                lns = pd.Timestamp(lft).value
                if camp_target_finish_ns is None or lns < camp_target_finish_ns:
                    camp_target_finish_ns = lns
        if camp_target_finish_ns is None:
            # fallback to wave anchor
            wa = None
            for l in camp_lots:
                wid = lot_wave_first.get(l, "Z99")
                a = _wave_anchor(wid)
                if wa is None or a < wa:
                    wa = a
            camp_target_finish_ns = (wa or T0_ns) + total_dur_ns
        target_start_ns = camp_target_finish_ns - total_dur_ns
        # FIX 3: Clamp campaign target start by lookback safety belt to prevent
        # campaigns from being anchored months in the past (e.g. WBC campaigns
        # were starting Jun 2025 because total_dur_ns was 7000+ hours).
        _safety_floor_ns = SCHEDULE_OPEN_NS - GLOBAL_MAX_LOOKBACK_NS
        if target_start_ns < _safety_floor_ns:
            target_start_ns = _safety_floor_ns
        # Per-MHE predecessor floor for FRC campaign - no T0 floor (V6_wave change)
        min_start_ns = NEG_INF_NS
        for l in camp_lots:
            for p in predecessors.get(l, ()):
                if p in schedule:
                    p_finish_ns = schedule[p]["finish_ns"]
                    p_start_ns = schedule[p]["scheduled_start"].value
                    p_dur_ns = max(0, p_finish_ns - p_start_ns)
                    p_mhe = max(1, lot_mhe_total.get(p, 1))
                    first_drum_ready_ns = p_start_ns + (p_dur_ns // p_mhe)
                    p_min_ns, _ = _ages_ns(lot_item.get(p, ""))
                    v = first_drum_ready_ns + p_min_ns
                    if v > min_start_ns:
                        min_start_ns = v
        best_machine = None
        best_start_ns = None
        best_score = None
        # V1 hard floor: no FRC campaign before plan.startTime.min()
        if target_start_ns < PLAN_START_NS:
            target_start_ns = PLAN_START_NS
        for m in elig:
            cur_earliest = min_start_ns
            if machine_last_camp_wire.get(m, "") and machine_last_camp_wire[m] != wire:
                cd_end = machine_last_camp_end_ns[m] + int(frc_cooldown_min * 60 * NS)
                if cd_end > cur_earliest:
                    cur_earliest = cd_end
            # V1 hard floor: per-machine cur_earliest cannot precede plan start
            if cur_earliest < PLAN_START_NS:
                cur_earliest = PLAN_START_NS
            start = first_fit_jit(machine_busy[m], cur_earliest, target_start_ns, total_dur_ns)
            # FIX 2 (campaign path): same load-balance rule as main dispatcher.
            _TOL_NS = int(3600 * NS)
            _delta = abs(start - target_start_ns)
            score = (_delta // _TOL_NS, machine_busy_ns[m], _delta)
            if best_score is None or score < best_score:
                best_machine = m
                best_start_ns = start
                best_score = score
        if best_machine is None:
            for l in camp_lots:
                infeas.append({"lot_id": l, "item": lot_item.get(l,""),
                               "reason": "no_machine_slot_for_campaign", "campaign_id": cid})
            return False
        cur = best_start_ns
        for i, l in enumerate(camp_lots):
            s_ns = cur
            f_ns = cur + dur_per_lot_ns[l]
            schedule[l] = {
                "lot_id":   l,
                "item":     lot_item.get(l, ""),
                "machine":  best_machine,
                "operation": lot_op.get(l, ""),
                "department": lot_dept.get(l, ""),
                "equipment":  lot_eq.get(l, ""),
                "scheduled_start":  pd.Timestamp(s_ns),
                "scheduled_finish": pd.Timestamp(f_ns),
                "duration_h": round(float(duration_h.get(l, 0)), 3),
                "finish_ns": f_ns,
                "campaign_id": cid,
                "wire_type":   wire,
                "is_camp_first": (i == 0),
                "is_camp_last":  (i == len(camp_lots) - 1),
            }
            cur = f_ns + (intra_co_ns if i < len(camp_lots) - 1 else 0)
        insert_busy(best_machine, best_start_ns, cur)
        machine_last_camp_wire[best_machine] = wire
        machine_last_camp_end_ns[best_machine] = cur
        for l in camp_lots:
            s_l = schedule[l]["scheduled_start"].value
            for p in predecessors.get(l, ()):
                if p in schedule:
                    p_item = lot_item.get(p, "")
                    p_mn_ns, p_mx_ns = _ages_ns(p_item)
                    gap_ns = s_l - schedule[p]["finish_ns"]
                    if gap_ns < p_mn_ns:
                        aging_v.append({"producer_lot": p, "consumer_lot": l,
                                        "item": p_item, "gap_h": round(gap_ns/3600/NS,2),
                                        "min_aging_h": p_mn_ns/3600/NS, "type": "TOO_FRESH",
                                        "deficit_h": round((p_mn_ns - gap_ns)/3600/NS,2)})
                    elif gap_ns > p_mx_ns:
                        aging_v.append({"producer_lot": p, "consumer_lot": l,
                                        "item": p_item, "gap_h": round(gap_ns/3600/NS,2),
                                        "max_aging_h": p_mx_ns/3600/NS, "type": "EXPIRED",
                                        "excess_h": round((gap_ns - p_mx_ns)/3600/NS,2)})
        return True

    print("\n  Placing lots (JIT + campaign-atomic for belt)...")
    placed = 0
    placed_belt_campaigns = 0
    n_orphans_skipped = 0
    import time as _t
    _t0 = _t.time()
    for k, lid in enumerate(topo):
        if k % 1000 == 0 and k > 0:
            _el = _t.time() - _t0
            _rt = k / _el if _el > 0 else 0
            print(f"    [{k:6d}/{len(topo):6d}] placed={placed} infeas={len(infeas)} "
                  f"elapsed={_el:.1f}s rate={_rt:.0f}/s", flush=True)

        if lot_is_belt.get(lid, False):
            cid = lot_camp_id.get(lid, "")
            if cid:
                c = campaigns.get(cid)
                if c is None:
                    continue
                c["ready"] += 1
                if c["ready"] < c["n_total"]:
                    continue
                ok = place_campaign(cid)
                if ok:
                    placed_belt_campaigns += 1
                    placed += sum(1 for l in c["lots"] if l in schedule)
                continue

        # === CASCADING ORPHAN-LOT SKIP ===
        # A lot is skipped if it doesn't reach any terminal (Building / Curing)
        # via the DAG. This catches MULTI-LEVEL orphans:
        #   FRC mother roll -> orphan cutter cut -> orphan Stage-1 carcass
        #   (Stage-2 had its own demand filled elsewhere, so the carcass and
        #    everything upstream of it become effectively orphan.)
        # cascade_orphans was computed BEFORE the placement loop by reverse-topo
        # reachability analysis (see above).
        if lid in cascade_orphans:
            n_orphans_skipped += 1
            continue

        result = place_one_lot_jit(lid)
        if result is None:
            continue
        machine, start_ns, finish_ns, co_ns = result
        co_ns_int = int(co_ns or 0)
        machine_busy_ns[machine] += max(0, finish_ns - start_ns) + co_ns_int
        bisect.insort(machine_busy[machine], (start_ns, finish_ns + co_ns_int))
        schedule[lid] = {
            "lot_id":           lid,
            "item":             lot_item.get(lid, ""),
            "machine":          machine,
            "operation":        lot_op.get(lid, ""),
            "department":       lot_dept.get(lid, ""),
            "equipment":        lot_eq.get(lid, ""),
            "scheduled_start":  pd.Timestamp(start_ns),
            "scheduled_finish": pd.Timestamp(finish_ns),
            "duration_h":       duration_h.get(lid, 0.0),
            "campaign_id":      lot_camp_id.get(lid, ""),
            "wire_type":        lot_wire.get(lid, ""),
            "is_camp_first":    False,
            "is_camp_last":     False,
            "finish_ns":        finish_ns,
        }
        placed += 1

    _total = _t.time() - _t0
    print(f"\n  Placed: {placed:,} / {len(topo):,}   "
          f"belt_campaigns: {placed_belt_campaigns}   "
          f"infeas: {len(infeas):,}   aging_violations: {len(aging_v):,}   "
          f"orphans_skipped: {n_orphans_skipped:,}   "
          f"placement_time={_total:.1f}s")

    sched_df = pd.DataFrame([{k:v for k,v in s.items() if k != "finish_ns"}
                              for s in schedule.values()])
    # === ATOMIC WRITE (prevents OneDrive sync truncation) ===
    # OneDrive can leave the file half-written if pandas.to_csv is interrupted
    # during sync, causing 40-50% of rows to be silently lost. Write to a tmp
    # file first, then atomic-rename to the final path.
    _sched_final = OUTPUTS / _suff("phase5_schedule.csv")
    _sched_tmp   = OUTPUTS / (".tmp_" + _sched_final.name)
    try:
        sched_df.to_csv(_sched_tmp, index=False)
        if _sched_final.exists():
            try: _sched_final.unlink()
            except Exception: pass
        os.replace(_sched_tmp, _sched_final)
        print(f"    {_sched_final.name} ({len(sched_df):,})")
    finally:
        if _sched_tmp.exists():
            try: _sched_tmp.unlink()
            except Exception: pass

    if not sched_df.empty:
        camp = sched_df[sched_df["campaign_id"].astype(str) != ""]
        if not camp.empty:
            camp_summary = camp.groupby(["wire_type","campaign_id","machine"]).agg(
                n_lots=("lot_id","count"),
                start=("scheduled_start","min"),
                finish=("scheduled_finish","max"),
                items=("item", lambda s: ", ".join(sorted(set(s)))),
            ).reset_index().sort_values(["machine","start"])
            camp_summary["duration_h"] = ((camp_summary["finish"] - camp_summary["start"]).dt.total_seconds()/3600).round(2)
            camp_summary.to_csv(OUTPUTS/_suff("phase5_campaign_schedule.csv"), index=False)

    util = []
    for m, intervals in machine_busy.items():
        busy_ns = sum((e - s) for s,e in intervals)
        if intervals:
            span_ns = intervals[-1][1] - intervals[0][0]
            util.append({
                "machine": m, "n_lots": len(intervals),
                "busy_hours": round(busy_ns / 3600 / NS, 2),
                "span_hours": round(span_ns / 3600 / NS, 2),
                "utilisation_%": round(busy_ns / max(span_ns,1) * 100, 1),
                "first_start": pd.Timestamp(intervals[0][0]),
                "last_finish": pd.Timestamp(intervals[-1][1]),
            })
    util_df = pd.DataFrame(util).sort_values("busy_hours", ascending=False) if util else pd.DataFrame()
    if not util_df.empty:
        util_df.to_csv(OUTPUTS/_suff("phase5_machine_utilization.csv"), index=False)
        # === DB output: jkt_machine_utilization_updated ===
        try:
            import sys as _sys
            _sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
            from db_loader import write_to_db, _resolve_source
            if _resolve_source(cfg) == "db":
                res = write_to_db(util_df, output_key="machine_utilization", cfg=cfg)
                print(f"    DB write: {res['table']} ({res['rows_written']:,} rows, "
                      f"{'CREATED' if res['created_or_replaced'] else 'TRUNCATED+INSERT'})")
        except Exception as _de:
            print(f"    DB write skipped (machine_utilization): {_de}")

    if infeas:
        pd.DataFrame(infeas).to_csv(OUTPUTS/_suff("phase5_infeasibilities.csv"), index=False)
    if aging_v:
        pd.DataFrame(aging_v).to_csv(OUTPUTS/_suff("phase5_aging_violations.csv"), index=False)

    # ===================================================================
    # PLANT CAP WIP AUDIT - Carcass + Green Tyre rolling inventory
    # ===================================================================
    try:
        TBM_S1 = {"7801","7802","7803","7804","7701","8101","7601",
                  "8001","8002","8003","6909","6911","6801","6802","6803"}
        TBM_S2 = {"8301","8302","8501","8502","8201","7301"}
        wip_audit_rows = []
        if sched_df is not None and not sched_df.empty:
            sd = sched_df.copy()
            sd["scheduled_start"] = pd.to_datetime(sd["scheduled_start"])
            sd["scheduled_finish"] = pd.to_datetime(sd["scheduled_finish"])
            try:
                lot_qty_map = dict(zip(lots["lot_id"], pd.to_numeric(lots["lot_qty"], errors="coerce").fillna(0)))
            except Exception:
                lot_qty_map = {}
            sd["qty"] = sd["lot_id"].map(lot_qty_map).fillna(0)
            s1 = sd[sd["machine"].isin(TBM_S1)]
            s2 = sd[sd["machine"].isin(TBM_S2)]
            evt = []
            for _, r in s1.iterrows():
                evt.append((r["scheduled_finish"], +float(r["qty"]), "CARCASS_MADE"))
            for _, r in s2.iterrows():
                evt.append((r["scheduled_start"], -float(r["qty"]), "CARCASS_CONSUMED"))
            for _, r in s2.iterrows():
                evt.append((r["scheduled_finish"], +float(r["qty"]), "GT_MADE"))
            evt.sort(key=lambda x: x[0])
            carcass_wip = 0.0
            gt_wip = 0.0
            carcass_peak = 0.0
            carcass_min = 0.0
            gt_peak = 0.0
            for ts, delta, kind in evt:
                if kind == "CARCASS_MADE":
                    carcass_wip += delta
                elif kind == "CARCASS_CONSUMED":
                    carcass_wip += delta
                elif kind == "GT_MADE":
                    gt_wip += delta
                if carcass_wip > carcass_peak: carcass_peak = carcass_wip
                if carcass_wip < carcass_min:  carcass_min = carcass_wip
                if gt_wip > gt_peak:           gt_peak = gt_wip
            if evt:
                t0 = evt[0][0]; tN = evt[-1][0]
                days = pd.date_range(t0.floor("D"), tN.ceil("D"), freq="D")
                evt_idx = 0
                carcass = 0.0; gt = 0.0
                for d in days:
                    while evt_idx < len(evt) and evt[evt_idx][0] < d:
                        _, delta, kind = evt[evt_idx]
                        if kind == "CARCASS_MADE" or kind == "CARCASS_CONSUMED":
                            carcass += delta
                        elif kind == "GT_MADE":
                            gt += delta
                        evt_idx += 1
                    wip_audit_rows.append({
                        "date": str(d.date()),
                        "carcass_wip_eod": int(carcass),
                        "carcass_cap_violation": carcass > 4000,
                        "carcass_negative":     carcass < 0,
                        "green_tyre_cumulative": int(gt),
                    })
            print(f"\n  === CARCASS + GT WIP AUDIT ===")
            print(f"    Carcass WIP range: min={int(carcass_min):,} max={int(carcass_peak):,}  (plant cap 4,000)")
            print(f"    Carcass cap violations: {sum(1 for r in wip_audit_rows if r['carcass_cap_violation'])} days")
            print(f"    Carcass negative days:  {sum(1 for r in wip_audit_rows if r['carcass_negative'])} days")
            print(f"    Total Green Tyres made: {int(gt_peak):,}")
            if wip_audit_rows:
                pd.DataFrame(wip_audit_rows).to_csv(OUTPUTS/_suff("phase5_wip_carcass_gt.csv"), index=False)
                print(f"    {_suff('phase5_wip_carcass_gt.csv')} (refreshed)")
    except Exception as _e:
        print(f"    WIP audit skipped: {_e}")

    # ===================================================================
    # PER-DAY GREEN TYRE PRODUCTION (plant-day = 7 AM -> next 7 AM)
    # Green Tyre output = TBM Stage-2 + BJ GROUP + VMIMAXX + UNISTAGE
    #
    # PRORATED across plant-day boundary:
    # If a lot starts at 06:30 and finishes at 07:30 producing 60 tyres,
    # the model splits production by overlap:
    #   - 06:30 → 07:00 (30 min) → previous plant-day's bucket: 30 tyres
    #   - 07:00 → 07:30 (30 min) → next plant-day's bucket: 30 tyres
    # ===================================================================
    gt_daily_rows = []
    try:
        TBM_S2_GT  = {"8301","8302","8501","8502","8201","7301"}
        BJ_GT      = {"7101","7102","7103","7104","7105","7106","7201"}
        VMI_GT     = {"6001","6002","6003","6004","7001","7002","7003","7004"}
        UNI_GT     = {"7501","7502","7503"}
        ALL_GT_MACHINES = TBM_S2_GT | BJ_GT | VMI_GT | UNI_GT
        if sched_df is None or sched_df.empty:
            print(f"    GT daily: sched_df empty, skipping.")
        else:
            sd = sched_df.copy()
            sd["scheduled_start"]  = pd.to_datetime(sd["scheduled_start"])
            sd["scheduled_finish"] = pd.to_datetime(sd["scheduled_finish"])
            try:
                lot_qty_map = dict(zip(lots["lot_id"], pd.to_numeric(lots["lot_qty"], errors="coerce").fillna(0)))
            except Exception:
                lot_qty_map = {}
            sd["qty"] = sd["lot_id"].map(lot_qty_map).fillna(0)
            gt_sched = sd[sd["machine"].isin(ALL_GT_MACHINES)].copy()
            print(f"    GT daily: {len(gt_sched):,} GT lots across {len(ALL_GT_MACHINES)} machines")
            if not gt_sched.empty:
                def _mg_label(m):
                    if m in TBM_S2_GT: return "TBM Stage-2"
                    if m in BJ_GT:     return "BJ GROUP"
                    if m in VMI_GT:    return "VMIMAXX GROUP"
                    if m in UNI_GT:    return "UNISTAGE GROUP"
                    return "OTHER"
                gt_sched["mg"] = gt_sched["machine"].apply(_mg_label)

                # === PRORATED BY 7 AM BOUNDARY ===
                # For each lot, walk through every plant-day window that the lot
                # overlaps. Allocate qty proportional to time overlap.
                # plant-day D starts at D 07:00 and ends at (D+1) 07:00.
                pd_bucket = {}  # (plant_day_date, mg) -> qty (float)

                lot_starts  = gt_sched["scheduled_start"].values
                lot_finishes = gt_sched["scheduled_finish"].values
                lot_qtys    = gt_sched["qty"].values.astype(float)
                lot_mgs     = gt_sched["mg"].values

                ONE_DAY = pd.Timedelta(days=1)
                SHIFT_H = pd.Timedelta(hours=7)

                for i in range(len(gt_sched)):
                    s = pd.Timestamp(lot_starts[i])
                    f = pd.Timestamp(lot_finishes[i])
                    q = lot_qtys[i]
                    mg = lot_mgs[i]
                    if q <= 0 or f <= s:
                        continue
                    dur_ns = (f - s).value
                    # First plant-day boundary at or before lot start:
                    # plant_day D starts at (D + 7h). For lot starting at 06:30,
                    # plant_day = (start - 7h).normalize() = previous day.
                    pd_start_of_s = (s - SHIFT_H).normalize() + SHIFT_H
                    # Walk forward through plant-day windows
                    cur_start = max(s, pd_start_of_s)
                    cur_pd    = pd_start_of_s
                    while cur_start < f:
                        cur_end = cur_pd + ONE_DAY
                        seg_end = min(f, cur_end)
                        seg_dur_ns = (seg_end - cur_start).value
                        prorated = q * (seg_dur_ns / dur_ns)
                        plant_day_date = (cur_pd - SHIFT_H).normalize().date() if cur_pd.hour >= 7 else cur_pd.normalize().date()
                        # Simpler: plant_day_date = (cur_pd - 7h).normalize().date()
                        plant_day_date = (cur_pd - SHIFT_H).date()
                        key = (plant_day_date, mg)
                        pd_bucket[key] = pd_bucket.get(key, 0.0) + prorated
                        # advance
                        cur_start = cur_end
                        cur_pd = cur_pd + ONE_DAY

                # Build aggregated DataFrame
                if pd_bucket:
                    rows_long = []
                    for (pd_date, mg), qty in pd_bucket.items():
                        rows_long.append({"plant_day": pd_date, "mg": mg, "qty": qty})
                    long_df = pd.DataFrame(rows_long)
                    agg = (long_df.groupby(["plant_day","mg"])["qty"].sum()
                                  .unstack(fill_value=0).reset_index())
                    for col in ["TBM Stage-2","BJ GROUP","VMIMAXX GROUP","UNISTAGE GROUP"]:
                        if col not in agg.columns:
                            agg[col] = 0
                    agg["TOTAL_GT"] = (agg["TBM Stage-2"] + agg["BJ GROUP"]
                                       + agg["VMIMAXX GROUP"] + agg["UNISTAGE GROUP"])
                    agg["window_start_07AM"] = pd.to_datetime(agg["plant_day"]) + pd.Timedelta(hours=7)
                    agg["window_end_07AM_next"] = pd.to_datetime(agg["plant_day"]) + pd.Timedelta(days=1, hours=7)
                    cols_order = ["plant_day","window_start_07AM","window_end_07AM_next",
                                  "TBM Stage-2","BJ GROUP","VMIMAXX GROUP","UNISTAGE GROUP","TOTAL_GT"]
                    agg = agg[cols_order].sort_values("plant_day").reset_index(drop=True)
                    for c in ["TBM Stage-2","BJ GROUP","VMIMAXX GROUP","UNISTAGE GROUP","TOTAL_GT"]:
                        agg[c] = agg[c].round(0).astype(int)
                    gt_daily_rows = agg.to_dict("records")
                    # === ATOMIC WRITE for GT CSV (prevents OneDrive truncation) ===
                    csv_out = OUTPUTS/_suff("phase5_gt_daily_production.csv")
                    csv_tmp = OUTPUTS/(".tmp_" + csv_out.name)
                    try:
                        agg.to_csv(csv_tmp, index=False)
                        if csv_out.exists():
                            try: csv_out.unlink()
                            except Exception: pass
                        os.replace(csv_tmp, csv_out)
                    finally:
                        if csv_tmp.exists():
                            try: csv_tmp.unlink()
                            except Exception: pass
                    print(f"\n  === PER-DAY GREEN TYRE PRODUCTION (plant-day 7 AM -> 7 AM, prorated) ===")
                    print(f"    {'plant_day':12s} {'TBM_S2':>8s} {'BJ':>8s} {'VMI':>8s} {'UNI':>8s} {'TOTAL':>8s}")
                    for r in gt_daily_rows:
                        print(f"    {str(r['plant_day']):12s} {r['TBM Stage-2']:>8d} {r['BJ GROUP']:>8d} "
                              f"{r['VMIMAXX GROUP']:>8d} {r['UNISTAGE GROUP']:>8d} {r['TOTAL_GT']:>8d}")
                    tot = agg['TOTAL_GT'].sum()
                    print(f"    {'TOTAL':12s} {'':>8s} {'':>8s} {'':>8s} {'':>8s} {int(tot):>8d}")
                    print(f"    {csv_out.name} (written)")
    except Exception as _e:
        import traceback
        print(f"    GT daily audit FAILED: {_e}")
        traceback.print_exc()

    # ===================================================================
    # PLANT-FLOOR SHIFT-WISE SCHEDULE (publishable)
    # COVERS THE FULL PIPELINE: from FINAL MIXING -> ... -> GREEN TYRE.
    # Every lot from sched_df is included (mixers, calenders, FRC, extruders,
    # cutters, building - all of them).
    #
    # Columns: date | machine | shift | item | item_type | process |
    #          start_time | end_time | produce_qty | UOM | lot_id
    # Shifts: A 07:00-15:00, B 15:00-23:00, C 23:00-07:00(next day)
    # Lots spanning shift boundary are SPLIT into multiple rows
    # with prorated qty.
    # ===================================================================
    shift_rows = []
    try:
        if sched_df is not None and not sched_df.empty:
            sd_shift = sched_df.copy()
            sd_shift["scheduled_start"]  = pd.to_datetime(sd_shift["scheduled_start"])
            sd_shift["scheduled_finish"] = pd.to_datetime(sd_shift["scheduled_finish"])
            try:
                lot_qty_map   = dict(zip(lots["lot_id"], pd.to_numeric(lots["lot_qty"], errors="coerce").fillna(0)))
                lot_uom_map   = dict(zip(lots["lot_id"], lots["lot_uom"].astype(str).fillna("")))
                lot_itype_map = dict(zip(lots["lot_id"], lots["item_type"].astype(str).fillna("")))
            except Exception:
                lot_qty_map   = {}
                lot_uom_map   = {}
                lot_itype_map = {}
            sd_shift["qty"]       = sd_shift["lot_id"].map(lot_qty_map).fillna(0)
            sd_shift["uom"]       = sd_shift["lot_id"].map(lot_uom_map).fillna("")
            sd_shift["item_type"] = sd_shift["lot_id"].map(lot_itype_map).fillna("")

            # Helper: given a timestamp T, return (plant_date, shift_letter, shift_start, shift_end)
            # A: 07:00 -> 15:00 (plant_date = T.date())
            # B: 15:00 -> 23:00 (plant_date = T.date())
            # C: 23:00 -> 07:00 (plant_date = T.date() if T.hour >= 23 else T.date() - 1 day)
            def _shift_of(ts):
                h = ts.hour + ts.minute/60.0 + ts.second/3600.0
                d = ts.normalize()
                if 7 <= h < 15:
                    return d.date(), "A", d + pd.Timedelta(hours=7),  d + pd.Timedelta(hours=15)
                if 15 <= h < 23:
                    return d.date(), "B", d + pd.Timedelta(hours=15), d + pd.Timedelta(hours=23)
                # C-shift: h >= 23 or h < 7
                if h >= 23:
                    return d.date(), "C", d + pd.Timedelta(hours=23), d + pd.Timedelta(days=1, hours=7)
                # h < 7 -> previous day's C-shift
                prev = d - pd.Timedelta(days=1)
                return prev.date(), "C", prev + pd.Timedelta(hours=23), prev + pd.Timedelta(days=1, hours=7)

            ZERO_NS = 0
            # UOMs that must be INTEGER (whole units)
            NOS_UOMS = {"NOS", "NO", "NUMBERS", "EA", "EACH", "PCS", "PIECES"}
            for _, lot in sd_shift.iterrows():
                lid    = lot["lot_id"]
                item   = lot["item"]
                itype  = str(lot.get("item_type", "")) or ""
                mach   = lot["machine"]
                process = str(lot.get("operation", "")) or ""
                dept   = str(lot.get("department", "")) or ""
                qty    = float(lot["qty"])
                uom    = str(lot["uom"]).strip()
                s      = pd.Timestamp(lot["scheduled_start"])
                f      = pd.Timestamp(lot["scheduled_finish"])
                if pd.isna(s) or pd.isna(f) or f <= s:
                    continue
                dur_ns = (f - s).value
                # === STEP 1: Collect all shift segments for this lot ===
                lot_segs = []
                cur = s
                while cur < f:
                    pd_date, shift_letter, sh_start, sh_end = _shift_of(cur)
                    seg_start = max(cur, sh_start)
                    seg_end   = min(f, sh_end)
                    if seg_end <= seg_start:
                        cur = sh_end
                        continue
                    seg_dur_ns = (seg_end - seg_start).value
                    prorated_qty = qty * (seg_dur_ns / dur_ns) if dur_ns > 0 else 0.0
                    lot_segs.append({
                        "pd_date": pd_date, "shift": shift_letter,
                        "seg_start": seg_start, "seg_end": seg_end,
                        "prorated": prorated_qty,
                    })
                    cur = sh_end
                if not lot_segs:
                    continue
                # === STEP 2: For NOS UOMs, apply LARGEST-REMAINDER ROUNDING ===
                # so segment qtys are integers AND their sum exactly equals lot qty.
                is_nos = uom.upper() in NOS_UOMS
                if is_nos:
                    total_int = int(round(qty))
                    floors  = [int(seg["prorated"]) for seg in lot_segs]
                    sum_fl  = sum(floors)
                    residual = total_int - sum_fl
                    # Sort by remainder DESC, distribute residual to highest remainders
                    idx_remainder = sorted(
                        range(len(lot_segs)),
                        key=lambda i: -(lot_segs[i]["prorated"] - floors[i])
                    )
                    final_qtys = list(floors)
                    for k in range(max(0, min(residual, len(lot_segs)))):
                        final_qtys[idx_remainder[k]] += 1
                    for i, seg in enumerate(lot_segs):
                        seg["final_qty"] = final_qtys[i]
                else:
                    for seg in lot_segs:
                        seg["final_qty"] = round(seg["prorated"], 3)
                # === STEP 3: Append to shift_rows ===
                for seg in lot_segs:
                    shift_rows.append({
                        "date":         str(seg["pd_date"]),
                        "machine":      mach,
                        "shift":        seg["shift"],
                        "item":         item,
                        "item_type":    itype,
                        "process":      process,
                        "department":   dept,
                        "start_time":   seg["seg_start"].strftime("%Y-%m-%d %H:%M:%S"),
                        "end_time":     seg["seg_end"].strftime("%Y-%m-%d %H:%M:%S"),
                        "produce_qty":  seg["final_qty"],
                        "UOM":          uom,
                        "lot_id":       lid,
                    })

            if shift_rows:
                shift_df = pd.DataFrame(shift_rows)
                shift_df = shift_df.sort_values(
                    ["date","machine","shift","start_time"]).reset_index(drop=True)
                # === ATOMIC WRITE ===
                csv_path = OUTPUTS / _suff("phase5_floor_schedule.csv")
                csv_tmp  = OUTPUTS / (".tmp_" + csv_path.name)
                try:
                    shift_df.to_csv(csv_tmp, index=False)
                    if csv_path.exists():
                        try: csv_path.unlink()
                        except Exception: pass
                    os.replace(csv_tmp, csv_path)
                    print(f"\n  === FLOOR SCHEDULE (shift-wise, publishable) ===")
                    print(f"    Total shift-rows: {len(shift_df):,}")
                    print(f"    Distinct lots:    {shift_df['lot_id'].nunique():,}")
                    print(f"    Distinct items:   {shift_df['item'].nunique():,}")
                    print(f"    Distinct item_types: {shift_df['item_type'].nunique():,}")
                    print(f"    Distinct machines: {shift_df['machine'].nunique():,}")
                    print(f"    Shifts: A 07-15, B 15-23, C 23-07")
                    # === DB output: jkt_floor_endfwd_schedule ===
                    try:
                        import sys as _sys
                        _sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
                        from db_loader import write_to_db, _resolve_source
                        if _resolve_source(cfg) == "db":
                            res = write_to_db(shift_df, output_key="floor_schedule", cfg=cfg)
                            print(f"    DB write: {res['table']} ({res['rows_written']:,} rows, "
                                  f"{'CREATED' if res['created_or_replaced'] else 'TRUNCATED+INSERT'})")
                    except Exception as _de:
                        print(f"    DB write skipped (floor_schedule): {_de}")
                    # Show item_type coverage (proves end-to-end)
                    itype_counts = shift_df.groupby('item_type').size().sort_values(ascending=False)
                    print(f"    Item-types covered (end-to-end from FINAL MIXING -> GREEN TYRE):")
                    for it, n in itype_counts.head(20).items():
                        print(f"      {str(it)[:35]:35s} : {n:>6,d} shift-rows")
                    print(f"    {csv_path.name} (written)")
                except Exception as _ce:
                    print(f"    floor schedule CSV write FAILED: {_ce}")
                finally:
                    if csv_tmp.exists():
                        try: csv_tmp.unlink()
                        except Exception: pass
    except Exception as _e:
        import traceback
        print(f"    Floor schedule generation FAILED: {_e}")
        traceback.print_exc()

    # ===================================================================
    # SUMMARY XLSX
    # ===================================================================
    try:
        sched_for_sum = sched_df.copy()
        if not sched_for_sum.empty:
            sched_for_sum["scheduled_start"]  = pd.to_datetime(sched_for_sum["scheduled_start"])
            sched_for_sum["scheduled_finish"] = pd.to_datetime(sched_for_sum["scheduled_finish"])
            plan_end = pd.Timestamp(str(horizon)) if horizon is not None else None
            past_h = (sched_for_sum["scheduled_finish"] > plan_end).sum() if plan_end is not None else 0
            overview_rows = [
                ("Total lots placed",        f"{len(sched_for_sum):,}"),
                ("Belt campaigns placed",    f"{placed_belt_campaigns:,}"),
                ("Orphans skipped",          f"{n_orphans_skipped:,}"),
                ("Infeasibilities",          f"{len(infeas):,}"),
                ("Aging violations",         f"{len(aging_v):,}"),
                ("Schedule earliest start",  str(sched_for_sum["scheduled_start"].min())),
                ("Schedule latest finish",   str(sched_for_sum["scheduled_finish"].max())),
                ("Plan horizon (endTime max)", str(plan_end) if plan_end is not None else "(none)"),
                ("Lots PAST_HORIZON",        f"{int(past_h):,}"),
                ("Placement time (s)",       f"{_total:.1f}"),
            ]
            overview = pd.DataFrame(overview_rows, columns=["metric","value"])
            by_dept = (sched_for_sum.groupby("department")
                         .agg(n_lots=("lot_id","count"),
                              first_start=("scheduled_start","min"),
                              last_finish=("scheduled_finish","max"))
                         .reset_index().sort_values("n_lots", ascending=False))
            by_machine = util_df.copy() if not util_df.empty else pd.DataFrame()
            aging_break = pd.DataFrame()
            if aging_v:
                av = pd.DataFrame(aging_v)
                if "excess_h" in av.columns:
                    aging_break = (av.groupby(["item","type"])
                                     .agg(n=("producer_lot","count"),
                                          avg_excess_h=("excess_h","mean"))
                                     .reset_index().sort_values("n", ascending=False))
            past_horizon_break = pd.DataFrame()
            if plan_end is not None:
                ph = sched_for_sum[sched_for_sum["scheduled_finish"] > plan_end]
                if not ph.empty:
                    past_horizon_break = (ph.groupby(["department","machine"])
                                            .size().reset_index(name="n_past_horizon")
                                            .sort_values("n_past_horizon", ascending=False))
            wip_sheet = pd.DataFrame(wip_audit_rows) if wip_audit_rows else pd.DataFrame()
            gt_daily_sheet = pd.DataFrame(gt_daily_rows) if gt_daily_rows else pd.DataFrame()
            floor_sheet = pd.DataFrame(shift_rows) if shift_rows else pd.DataFrame()
            if len(floor_sheet) > 900000:
                floor_sheet = floor_sheet.head(900000)
            sheets = {
                "00_overview": overview,
                "01_by_department": by_dept,
                "03_aging_violations_summary": aging_break,
                "04_past_horizon_breakdown": past_horizon_break,
                "05_carcass_gt_wip_daily": wip_sheet,
                "06_GT_daily_production": gt_daily_sheet,
                "07_floor_schedule_shiftwise": floor_sheet,
            }
            # === ATOMIC WRITE for SUMMARY XLSX ===
            out_xlsx = OUTPUTS/_suff("phase5_summary.xlsx")
            tmp_xlsx = OUTPUTS/(".tmp_" + out_xlsx.name)
            try:
                with pd.ExcelWriter(tmp_xlsx, engine="openpyxl") as w:
                    for name, sh in sheets.items():
                        if isinstance(sh, pd.DataFrame) and not sh.empty:
                            sh.to_excel(w, sheet_name=name[:31], index=False)
                        else:
                            pd.DataFrame({"info": ["(no data)"]}).to_excel(w, sheet_name=name[:31], index=False)
                if out_xlsx.exists():
                    try: out_xlsx.unlink()
                    except Exception: pass
                os.replace(tmp_xlsx, out_xlsx)
                print(f"    {_suff('phase5_summary.xlsx')} (refreshed)")
            finally:
                try:
                    if tmp_xlsx.exists():
                        tmp_xlsx.unlink()
                except Exception:
                    pass
    except Exception as _se:
        print(f"  [WARN] summary xlsx write skipped: {_se}")

    return 0


if __name__ == '__main__':
    import sys as _sys
    import traceback as _tb
    try:
        _rc = main()
        raise SystemExit(_rc if _rc is not None else 0)
    except SystemExit:
        raise
    except Exception:
        _sys.stderr.write(chr(10) + '!! PHASE CRASHED !!' + chr(10))
        _sys.stderr.flush()
        _tb.print_exc()
        _sys.exit(1)
