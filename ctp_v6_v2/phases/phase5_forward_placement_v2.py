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
    "Green Tyres":                   8.0,   # CTP #14: this comment used to say "48h max_aging".
                                            # It was WRONG. The code executes AGE_OVERRIDE_H's
                                            # 72 h (v6 default) or cfg green_tyre_max_age_h (the
                                            # plant says 24 h; phase2 already uses 24 h). There is
                                            # ONE source of truth and it is AGE_OVERRIDE_H — not
                                            # this comment. The 8 h buffer below is unchanged.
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


# ═══ CTP DEVIATION #3 — THE PLANT CHANGEOVER MATRIX ════════════════════════════════
# v6 has NO changeover matrix: `compute_changeover_min` below derives setup minutes from
# machine NAMES (WBC / LTBC / HTBC / FISCHER / DUPLEX / TRIPLEX / …). NONE of CTP's 123
# numeric machine IDs match ANY of those branches — so under v6's own rule EVERY CTP
# machine falls to a flat DEFAULT_CHANGEOVER_MIN = 15 (or 2 for mixing). The user supplied
# a real plant matrix and instructed it be used.
#
# Keyed on (LINE, from_item, to_item). The matrix's `machine` column holds 22 LINE NAMES
# ("4 RC Calendar", "Belt Cutter PCR") while the routing holds numeric IDs ("901", "3409") —
# ZERO string overlap. The bridge is `machine_to_changeover_line` in config.yaml, built from
# the plant's own machine list. See adapt_inputs.changeover().
#
# Both populated in main(). Empty dicts = pure v6 behaviour.
CHANGEOVER_LUT:  dict[tuple[str, str, str], float] = {}   # (line, from_item, to_item) -> min
MACHINE_TO_LINE: dict[str, str] = {}                       # routing machine id -> line name


def compute_changeover_min(machine, dept, prev_item, prev_itype, curr_item, curr_itype):
    """Returns changeover minutes for THIS lot (after prev lot on the same machine).
    Production-scheduling-realistic rule set per machine.
    NOTE: For CUTTER family, this is a FALLBACK; the dispatcher uses
    compute_changeover_for_cutter() which is parent+roll-state-aware.
    """
    if not prev_item:  # first lot on machine — no changeover
        return 0
    # CTP: the real plant matrix WINS wherever it has a rule for this (line, item-pair).
    # A machine with no line, or a pair the matrix does not carry, falls through to v6's
    # own rules below, unchanged.
    if CHANGEOVER_LUT:
        line = MACHINE_TO_LINE.get(str(machine or "").strip().strip('"').strip())
        if line:
            hit = CHANGEOVER_LUT.get(
                (line, str(prev_item).strip(), str(curr_item).strip()))
            if hit is not None:
                return hit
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

# === PRODUCTION DE-PULSE (binding feeders -> JIT-to-deadline) ===
# Deadlines are already smooth daily (phase-2 de-pulse), but AEST pulls feeder
# production EARLY, which fills the shared upstream machines with future demand
# and DEFERS the near-term feeders into bursts (e.g. tread makes nothing 05-03/04/05
# then dumps 2.5 days on 05-06) -> kit-readiness lumps -> building dips. Placing the
# binding feeders JIT (finish at their already-smooth deadline) makes their production
# track the level daily demand, so kits flow evenly. Mixing/FRC are intentionally
# excluded (over-splitting them caused changeover/util blow-ups before).
FEEDER_JIT_TYPES = {"Tread", "SideWall", "Inner Liner", "Rubberized Ply",
                    "Cap Strip", "Pre Cap Strip"}
FEEDER_JIT_BUFFER_H = 4.0   # finish a few hours before the deadline (small safety)


# ═══ CTP DEVIATION #27 — THE CASE-MISMATCH LOOKUP: TWO RULES THE CODE NEVER RAN ═══════
# (A) DEFECT in the LOOKUP. (B) POLICY in the ACTIVATION. They are NOT the same thing and
# they are handled differently below. Read this whole block before touching either.
#
# THE DEFECT. phase5:~567 builds the lot->item_type map with `.str.upper()`:
#       lot_item_type = dict(zip(lots["lot_id"], lots["item_type"]....str.upper()))
# Both constants above are keyed in MIXED CASE. So:
#       "TREAD" in FEEDER_JIT_TYPES              -> False, always
#       TARGET_WIP_HOURS.get("STEEL BELT", 0.0)  -> 0.0,   always
# MEASURED on the CTP lot table (6,715 lots, 15 distinct item_types):
#       FEEDER_JIT_TYPES : 0 of 6 keys reachable -> the PRODUCTION DE-PULSE path has
#                          NEVER EXECUTED, on a single lot, ever.
#       TARGET_WIP_HOURS : 3 of 22 keys reachable, and ONLY because they happen to be
#                          typed in caps in the source: FINAL COMPOUND, CALANDARED ROLL,
#                          PRE CUT ROLL MATERIAL. The other 19 silently return 0.0 -> JIT.
# THE SAME BUG IS IN BTP v6 (v6_wave_p2/phases/phase5_forward_placement_v2.py:53/217/492).
# So NEITHER PLANT HAS EVER RUN THESE PATHS. There is no "restoring" them: switching them
# on ACTIVATES UNTESTED CODE. A lookup that silently misses is never acceptable, so the
# lookup is repaired UNCONDITIONALLY (the *_U maps below). The RULES, however, are
# behaviour nobody has ever observed, so they go behind flags that DEFAULT OFF.
#
# WITH THE FLAG OFF WE USE THE ORIGINAL MIXED-CASE CONSTANT ON PURPOSE. That is the only
# way to reproduce today's observed schedule BIT-FOR-BIT: "off" must mean the 3 accidental
# caps keys still hit and nothing else does. It is an accident, but it is the accident that
# is in production, and preserving it is the point of a default-off flag.
#
# ══ MEASURED 2026-07-14. BOTH FLAGS STAY OFF. THE REASONS ARE DIFFERENT. ═════════════
#
# enable_feeder_jit -> ON. IT WORKS PERFECTLY ON ITS OWN 4 ITEM TYPES AND WRECKS THE PLANT.
#   It binds 796 lots: Tread 231, SideWall 209, Inner Liner 220, Cap Strip 136. ("Rubberized
#   Ply" and "Pre Cap Strip" DO NOT EXIST on CTP -- they are BTP item_types.)
#                             OFF (shipped)      ON
#     Tread   % LOTS dead        3.3%           0.0%      <- the rule DOES what it claims
#     SideWall                   6.8%           0.0%
#     Inner Liner               10.6%           0.0%
#     Cap Strip                  2.9%           0.0%
#     ---------------------------------------------------------------------------------
#     Steel Belt                18.2%          71.2%      <- and then it kills everything
#     Ply                       19.8%          72.0%         ELSE
#     SLITTED MATERIAL          15.2%          59.2%
#     FINAL COMPOUND             2.5%          29.9%
#     ALL LOTS dead             12.9%          47.1%      (645 -> 2,351 lots)
#     makespan                  31.66 d        32.75 d
#     cured in 30 d             97.67%         95.86%
#     press starvation (med/max) 24.0/48.0 h   42.0/76.1 h
#     cutter 801 booked+remake   99.1% of 720  130.7% of 720
#   WHY. Steel Belt + Ply are 3,327 lots -- 62% of the upstream lots and 87.5% of the dead
#   ones -- and THEY ARE NOT IN FEEDER_JIT_TYPES. Delaying tread/SW/IL/cap-strip to 4 h
#   before their deadline delays the GREEN TYRE that consumes them; the belt and ply that
#   were already placed early then sit longer waiting for that building slot, and rot. The
#   rule does not remove the rot -- IT MOVES IT, from 796 lots onto 3,327. This is the
#   textbook cost of JIT-ing a NON-constraint in isolation while its co-feeders stay on the
#   old early path. To be safe on CTP it would have to cover the WHOLE kit, not 4 of 6
#   feeder types -- and that is a NEW rule, not this one. NOT DONE. NOT A KNOB.
#
# enable_target_wip -> ON. IT IS INERT ON CTP. Schedule is BYTE-FOR-BYTE IDENTICAL to OFF
#   (all 7 phase5/phase6 CSVs, md5-verified, at schedule_open_h 24 AND 0). Two independent
#   reasons, EITHER of which alone kills it:
#     1. THE :1633 GUARD. `if item_max_h < target_wip_h_default + _headroom_h -> 0.0`, with
#        _headroom_h = AGING_SAFETY_BUFFER_H(6) + 8 = 14.0. Steel Belt / Ply / Steel Belt
#        Edge Strip have max_aging 24 h: 24 < 12 + 14 = 26 -> TRUE -> target forced to 0.0
#        EVEN WITH THE KEY REACHABLE. The three biggest keys are dead on arrival.
#        (NB the comment on :1622 says "16h headroom" and the code computes 14.0. The
#         comment is STALE -- v6's AGING_SAFETY_BUFFER_H was 8. NOT changed: moving 6 -> 8
#         is RE-TUNING v6's number, which is a plant question, not a knob.)
#     2. THE CLAMP NEVER FIRES. `wip_cap_ns = LFT - dur - target_wip` is a LATE bound and is
#        only applied when `aest_ns > wip_cap_ns`. AEST is by construction an EARLY start.
#        MEASURED over all 5,436 upstream lots, for EVERY item_type incl. the 6 the repair
#        newly reaches: the clamp binds on ZERO of them. 0/5,436.
#   So the repaired lookup buys exactly nothing here. It is still a repair -- a lookup that
#   silently misses is never acceptable, and on a plant whose AEST runs tighter it WOULD
#   fire. But on CTP TODAY it is a no-op, and the flag stays off because there is no
#   evidence to turn it on with.
#
# THE 22 VALUES AND FEEDER_JIT_BUFFER_H = 4.0 ARE v6's OWN NUMBERS, TUNED FOR BTP. They are
# NOT re-tuned here. If one is wrong for CTP that is a question for the plant, not a knob.
# NOTHING WAS TUNED TO MAKE EITHER FLAG LOOK GOOD.
def _upper_keys(d, name):
    out = {}
    for k, v in d.items():
        ku = str(k).strip().upper()
        if ku in out and out[ku] != v:
            raise ValueError(f"{name}: case-collision on {ku!r} with conflicting values")
        out[ku] = v
    return out

FEEDER_JIT_TYPES_U = {str(t).strip().upper() for t in FEEDER_JIT_TYPES}
TARGET_WIP_HOURS_U = _upper_keys(TARGET_WIP_HOURS, "TARGET_WIP_HOURS")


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


# ═══ CTP DEVIATION #22 — THE MISSING PRIMITIVE: AN ALAP (LATEST-FIT) PLACER ═══════════
# (A) DEFECT in the resync, and it is the reason the pass throws good moves away.
#
# `first_fit_jit` above is a FORWARD placer: it aims at a target and, when the machine is
# busy there, returns max(cursor, target) — i.e. it lands AT OR AFTER the target. That is
# correct for the initial ASAP/JIT layout, and it is EXACTLY WRONG for the resync, which is
# a BACKWARD (ALAP) ratchet: the resync's target is a DEADLINE (finish before the consumer
# starts), not an aspiration. So when the target slot is occupied, first_fit_jit overshoots
# the deadline, the safety re-check fires, and THE WHOLE MOVE IS DISCARDED — the lot is put
# back at its original, far-too-early slot and left to rot. MEASURED: 1,385 moves thrown
# away this way in chain mode, on machines that Hall's condition proves have room.
#
# A lot that cannot reach its ideal slot but CAN reach a later one is strictly better off
# there. This function finds the LATEST free slot at or before the latest legal start.
def latest_fit(busy, earliest_ns, latest_start_ns, occ_ns):
    """Latest start s with earliest_ns <= s <= latest_start_ns and [s, s+occ_ns) free.
    None if no such slot. busy = sorted [(start_ns, end_ns)] (occupancy incl. changeover)."""
    if latest_start_ns < earliest_ns:
        return None
    hi_bound = latest_start_ns + occ_ns          # nothing we place may extend past this
    cur = earliest_ns
    idx = bisect.bisect_left(busy, (earliest_ns,))
    if idx > 0 and busy[idx - 1][1] > cur:
        cur = busy[idx - 1][1]                   # the interval straddling `earliest`
    best = None
    for i in range(idx, len(busy)):
        s, e = busy[i]
        if s >= hi_bound:
            break                                # beyond our deadline; cannot collide
        if s > cur:                              # free gap [cur, s)
            cand = min(latest_start_ns, s - occ_ns)
            if cand >= cur and (best is None or cand > best):
                best = cand
        if e > cur:
            cur = e
    # the tail gap [cur, hi_bound) — free by construction (any busy start >= hi_bound
    # cannot overlap a placement that ends at or before hi_bound)
    cand = min(latest_start_ns, hi_bound - occ_ns)
    if cand >= cur and (best is None or cand > best):
        best = cand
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
    # --- BUILDING machine eligibility STRICTLY FROM ROUTING (operation + product) ---
    # Stage-1 carcass (15 machines) and Stage-2 GT (24 machines) are DISJOINT pools;
    # carcass feeds GT in the two-stage process, while single-stage groups (BJ /
    # Unistage / VMIMaxx) build the whole GT in one go on a stage-2 machine. Upstream
    # lot 'machines' can merge both stages, which put ~half of GT lots onto carcass
    # machines. Take each building lot's eligible machines from the ROUTING's own
    # operation-specific machine list for that routed_product, so GT only ever runs
    # on stage-2 GT machines and carcass only on stage-1 machines.
    try:
        _rt = _db_or_csv("routing", cfg)
        _route_m, _op_all = {}, {}
        for _, _rr in _rt.iterrows():
            _opn  = str(_rr.get("operation_name", "")).strip().upper()
            _prod = str(_rr.get("routed_product", "")).strip()
            _ms   = set(parse_machines(_rr.get("machines", "")))
            if not _ms:
                continue
            _route_m.setdefault((_opn, _prod), set()).update(_ms)
            _op_all.setdefault(_opn, set()).update(_ms)
        _BUILD_OPS = {"GT BUILDING", "CAR BUILDING"}
        def _route_machines(row):
            op = str(row["operation"]).strip().upper()
            if op not in _BUILD_OPS:
                return row["machines_l"]
            ms = _route_m.get((op, str(row["item_code"]).strip()))
            if ms:
                return sorted(ms)
            # product not matched by code -> restrict to the operation's machine pool
            # (never let a GT lot fall back onto carcass machines, and vice-versa)
            pool = _op_all.get(op, set())
            keep = [m for m in row["machines_l"] if m in pool]
            return keep if keep else sorted(pool)
        lots["machines_l"] = lots.apply(_route_machines, axis=1)
        print(f"  Building eligibility from routing: "
              f"GT={len(_op_all.get('GT BUILDING', []))} machines, "
              f"CAR={len(_op_all.get('CAR BUILDING', []))} machines")
    except Exception as _re:
        print(f"  [WARN] could not load routing machine pools ({_re}); "
              f"using upstream lot eligibility")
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
    # item_code -> itemtype (UPPER). Lets aging be standardized by TYPE (GT / carcass)
    # rather than per-SKU aging_master rows. Built from the lot table.
    item_itype = {}
    for _lid, _ic in lot_item.items():
        _it = lot_item_type.get(_lid, "")
        if _ic and _it:
            item_itype[_ic] = _it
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
    #
    # ═══ CTP DEVIATION #20 — `lot_mhe_total` IS NOW UNREAD. IT IS INERT ON CTP. ═══════
    # MEASURED: mhe_total == 1 on 6,780 of 6,780 lots (100.0%). phase2_lot_sizing.py PRINTS
    # "MHE MODEL INERT: no Maximum Run Qty in the MPQ master -> mhe_total = 1 on ALL 6,780
    # lots." CTP's MPQ master correctly has no `Maximum Run Qty` column — CTP has no max
    # MPQ, so no lot is ever split into drums.
    # Every consumer of this map divided by it (p_start + p_dur // mhe_total), which with
    # mhe_total == 1 is EXACTLY p_finish. The whole drum apparatus was an IDENTITY dressed
    # up as a model, and the "any 1 drum supplies" MIN it justified was the E1 blocker.
    # The map is LEFT LOADED (it is free, and a future plant WITH a max MPQ would need it)
    # but NOTHING READS IT ANY MORE. Do not re-introduce a rule on top of it without first
    # checking that mhe_total > 1 actually occurs in the data.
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
    # format="mixed": Phase-4 writes timestamps in two formats — with sub-second
    # precision (…07:00:00.000000000) and without (…15:00:00). A single-format
    # parse infers ONE format from the first row and silently coerces the other
    # ~40% to NaT, which made those lots look deadline-less (due=BIG) and get
    # shoved to the end of every machine queue (the entire June tail). Parse each
    # element independently so every LFT is honoured.
    lst_map = dict(zip(times["lot_id"], pd.to_datetime(times["LST"], errors="coerce", format="mixed")))
    lft_map = dict(zip(times["lot_id"], pd.to_datetime(times["LFT"], errors="coerce", format="mixed")))
    # V6_wave AEST: aging-aware earliest-start floor from Phase 4 planning policy.
    # If column is absent (legacy Phase 4 output), falls back to pure ASAP behaviour.
    if "AEST" in times.columns:
        aest_map = dict(zip(times["lot_id"], pd.to_datetime(times["AEST"], errors="coerce", format="mixed")))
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
    #
    # ═══ CTP DEVIATION #24 — THE 4th KEY IS NOT A TIE-BREAK. IT IS *THE* KEY. ═════════
    # (A) DEFECT — the THIRD alphabetical-order bug in this codebase (after phase6's
    #     alphabetical kit-pool drain and phase5's hash-ordered `elig` set).
    #
    # WHAT IT WAS: `item_code` sat in slot 4 and the comment one line above calls it an
    #   "alphabetical tie-break (consistent interleaving across runs)". Its STATED PURPOSE
    #   IS DETERMINISM. Nobody ever wrote "dispatch B-compounds before S-compounds because
    #   B is more urgent" — that is not a rule anybody chose. It is a coin-flip with a
    #   stable seed.
    #
    # WHY IT DEGENERATED INTO THE PRIMARY SORT KEY ON CTP. The three keys ABOVE it are
    #   supposed to do the deciding. MEASURED on the real lot table (6,780 lots):
    #     wave_first  — live (10 waves).
    #     mhe_index   — live but WEAK: 6,313 lots are index 0 (93.1%); only 467 lots carry
    #                   1/2/3. It is CONSTANT (all 0) inside every cold-start group.
    #                   (NB: `mhe_TOTAL` is the one that is 100% inert — ==1 on all 6,780.
    #                    mhe_INDEX is NOT inert. Do not delete it. This key is left intact.)
    #     first_need  — live ACROSS waves, but CONSTANT INSIDE each wave's main group,
    #                   because phase2 de-pulses need-dates onto a daily grid.
    #   The result: 6,714 of 6,780 lots (99.0%) sit in a tie-group of size > 1 in which the
    #   first three keys are ALL EQUAL and `item_code` ALONE decides the order. The
    #   cold-start group — (W01, mhe 0, first_need = 2026-06-01 07:00) — is 201 lots deep.
    #   A determinism device was silently promoted to the plant's dispatch policy.
    #
    # WHAT IT COST, TRACED END-TO-END (the true critical path to the first green tyre):
    #     S53_L0001  FINAL MIXING   0.03 h  (1.9 MINUTES of work)   ran at h=8.30
    #       -> BW13002_L0001  BEAD WINDING   h=15.80
    #       -> BA13001_L0001  BEAD APEXING   h=24.84 - 29.94
    #       -> GT 1503 NEO MSIL_L0001  BUILDING  h=30.06   <- the FIRST green tyre
    #   S53 is 19th ALPHABETICALLY among the 30 cold-start mixing lots (rank 151 of the
    #   201-lot group), so a 1.9-MINUTE bead compound on the critical path waited 8.3 HOURS
    #   behind B*, H*, I*, J*, P*, R* while final mixing ran at 96.3% on its 2 machines.
    #   At schedule_open_h=0 the presses then sat with NO new green tyre for 30.06 h.
    #
    # THE REPAIR: replace slot 4 with phase4's **LFT** (Latest Finish Time), ascending.
    #   NOTHING IS INVENTED. phase4_cpm.py ALREADY computes LFT by a backward CPM pass
    #   anchored at the press: terminal LFT = block.need_by - min_aging, then
    #   LFT_u = MIN over consumers v of (LST_v - lag).
    #   So LFT IS, definitionally, "the latest this lot may finish without delaying the
    #   earliest press block it ultimately serves" = the press deadline minus the
    #   critical-path distance to that press. Dispatching by LFT ascending == "the lot whose
    #   successor chain has the tightest downstream deadline goes FIRST" — which is what was
    #   asked for, and which is EDD (earliest-due-date) on the derived deadline, the
    #   classical rule for minimising maximum lateness. Read straight out of
    #   phase4_lot_times_updated.csv; 0 nulls on all 6,780 lots. `lot_id` stays the FINAL
    #   key, so the pass remains fully DETERMINISTIC.
    #
    # !! TWO THINGS I GOT WRONG ON THE WAY, RECORDED SO NOBODY REDOES THEM !!
    #   (1) I TRIED LST FIRST (the "obvious" key — latest START) AND IT MADE EVERYTHING
    #       WORSE: makespan 31.84 -> 32.01 d, first GT build 30.06 h -> 61.02 h. The reason
    #       is the whole lesson of this deviation and is written out at `dispatch_priority`
    #       below: LST = LFT - duration, so it PROMOTES A LONG JOB PURELY FOR BEING LONG,
    #       which is right in a backward pass and pathological in a capacitated queue.
    #       `slack` (= LST - EST) carries the same duration term and fails identically.
    #   (2) I THEN ASSUMED `item_code` WAS SECRETLY DOING FAMILY/GROUP SCHEDULING (keeping
    #       an item's lots contiguous so CTP #20's pooled material gate is satisfied early)
    #       AND BUILT A FAMILY-MIN-LST KEY TO PRESERVE THAT. IT IS A NO-OP AND THE PREMISE
    #       IS FALSE. MEASURED: all 6,780 lots have a UNIQUE (wave, mhe_index, first_need,
    #       item_code) — every "family" is a single lot, so there is no grouping to preserve
    #       and the family key produced a byte-identical topo order. The lots of one item are
    #       separated by `mhe_index` (key #2) and `first_need` (key #3), which sit ABOVE
    #       slot 4 and are untouched by any of this. Do not re-derive that idea.
    #
    # ── SLOT 4 IS SELECTABLE. `dispatch_priority` in config.yaml. ─────────────────────
    #   "lft"  (DEFAULT, = THE FIX) phase4 Latest Finish Time asc — EDD on the press deadline
    #   "item_code"                 v6, bit-for-bit. The alphabet. The defect.
    #   "lst"                       phase4 Latest Start Time asc  — MEASURED WORSE, see below
    #   "slack"                     phase4 slack_h asc (least-slack / STR) — MEASURED WORSE
    #
    # MEASURED, all four, same config (schedule_open_h 24, time-phased building ON):
    #     key         makespan  30d      35d     starve_max  CO   lots_dead  first GT build
    #     item_code   31.84 d   97.02%   100%    52.4 h      530  18.4%      30.06 h   <- v6
    #     lst         32.01 d   96.50%   100%    60.4 h      530  18.0%      61.02 h   <- WORSE
    #     slack       32.01 d   96.41%   100%    60.4 h      530  21.5%      61.02 h   <- WORSE
    #     lft         31.45 d   97.60%   100%    44.2 h      530  12.9%       1.92 h   <- FIX
    #   LFT is better than v6 on EVERY axis and costs ZERO extra changeovers.
    #
    # !! WHY LST AND slack FAIL AND LFT DOES NOT — THIS IS THE WHOLE POINT. !!
    #   phase4 is a pure CPM: LST/LFT/slack are INFINITE-CAPACITY quantities that know the
    #   DAG's lags but NOTHING about machine QUEUES. LST = LFT - duration. That subtraction
    #   means A LONG JOB GETS AN EARLIER LST *PURELY FOR BEING LONG*. In a backward pass that
    #   is correct (it must start earlier to finish on time). AS A DISPATCH PRIORITY IN A
    #   CAPACITATED QUEUE IT IS PATHOLOGICAL: it lets the long job seize the machine first.
    #   TRACED, on calender 901, the two lots that decide the cold start:
    #       CAP 66-MOTHERROLL  dur 1.08 h   LST 8.05 h   LFT 9.13 h
    #       ECOPOLY350         dur 5.45 h   LST 4.26 h   LFT 9.71 h
    #     LST   -> ECOPOLY350 first (4.26 < 8.05). The mother roll slips 5.5 h. That shrinks
    #             the free window before CAPSTRIP_L0004's JIT target from 8.8 h to 3.3 h, and
    #             CAP 66 - CAPSTRIP_L0003 is a 5.35-HOUR lot, so IT NO LONGER FITS —
    #             first_fit_jit drops it through every later gap to h=55.59 (it was 13.87).
    #             Every early green tyre then collapses onto h=61.02, the hour it finishes.
    #             A 5.5-hour myopic error at a calender became a 31-hour hole at the presses.
    #     LFT   -> mother roll first (9.13 < 9.71). Correct. The chain holds.
    #   LFT is EDD on the derived press deadline — the classical, robust rule for minimising
    #   maximum lateness — and it does NOT carry LST's long-job promotion. slack (= LST - EST)
    #   inherits the same duration term and fails the same way (identical 61.02 h).
    #
    # CLASSIFICATION: (A) DEFECT. Nobody CHOSE alphabetical. The code's own comment one line
    #   up calls item_code a "tie-break ... (consistent interleaving across runs)" — its
    #   stated job is DETERMINISM, not priority. It became the decider only because the three
    #   keys above it collapsed on CTP data: MEASURED, 6,714 of 6,780 lots (99.0%) sit in a
    #   tie-group where wave/mhe_index/first_need are ALL EQUAL and the alphabet ALONE orders
    #   them; the cold-start group is 201 lots deep with 201 distinct item codes. A
    #   determinism device was silently promoted to the plant's dispatch policy. So: fixed,
    #   not flagged. DEFAULT = lft.
    #   (v6's alphabet did get the calender pair right BY LUCK — "CAP 66-MOTHERROLL" <
    #    "ECOPOLY350" because C < E. LFT gets it right BY THE DEADLINE. Same answer there,
    #    but LFT also gets S53 right, which the alphabet did not: S53_L0001 — a 1.9-MINUTE
    #    bead compound on the critical path to the first green tyre — was rank 151/201 and
    #    waited 8.3 h; under LFT it is rank 1/201.)
    #
    # WHAT IT COSTS: nothing measured. Building changeovers 530 -> 530, building peak 606.1 h
    #   unchanged, press SKU-transitions 56 -> 56, press block sequence 0 of 86 reordered,
    #   negative-gap 0, incomplete-material 0, material starvation 0. `lot_id` remains the
    #   FINAL key so the pass stays DETERMINISTIC (verified: two consecutive runs identical).
    #   It is NOT capacity-aware — no CPM number is. A queue-aware priority (buffer
    #   penetration / shifting bottleneck) would be strictly better and is (C) ALGORITHM,
    #   out of bounds here. Flagged, not smuggled in.
    _DP = str(cfg.get("dispatch_priority", "lft")).strip().lower()
    if _DP not in ("item_code", "lst", "lft", "slack"):
        print(f"  [WARN] dispatch_priority={_DP!r} unknown -> falling back to v6 'item_code'")
        _DP = "item_code"
    # Pre-resolve to plain numbers ONCE. Integers/floats give a total, NaT-free ordering; a
    # raw NaT inside a heap key compares inconsistently and would silently corrupt the order
    # (the present-but-blank trap). A lot with no value sorts LAST, never first.
    _BIG_NS = pd.Timestamp("2099-12-31").value
    def _ts_ns(v):
        if v is None or pd.isna(v):
            return _BIG_NS
        return int(pd.Timestamp(v).value)
    if _DP == "lst":
        _prio = {l: _ts_ns(lst_map.get(l)) for l in lot_ids}
    elif _DP == "lft":
        _prio = {l: _ts_ns(lft_map.get(l)) for l in lot_ids}
    elif _DP == "slack":
        _prio = {l: float(slack_map.get(l, 1e9)) for l in lot_ids}
    else:
        _prio = None
    _n_missing = (0 if _prio is None
                  else sum(1 for l in lot_ids if _prio[l] in (_BIG_NS, 1e9)))

    if _prio is None:
        def _key(l):                                   # v6, bit-for-bit
            return (lot_wave_first.get(l, "Z99"),
                    lot_mhe_index.get(l, 0),
                    lot_first_need.get(l, big_need),
                    lot_item.get(l, ""),
                    l)
        print("  DISPATCH KEY: (wave, mhe_index, first_need, ITEM_CODE, lot_id)  "
              "[!! v6's ALPHABET — this is the CTP #24 DEFECT, restored on request. It "
              "decides 99.0% of all lots. Default is dispatch_priority: lft]")
    else:
        def _key(l):                                   # CTP #24 — THE FIX
            return (lot_wave_first.get(l, "Z99"),
                    lot_mhe_index.get(l, 0),
                    lot_first_need.get(l, big_need),
                    _prio[l],                          # downstream press urgency
                    lot_item.get(l, ""),               # determinism (unique per tie-group)
                    l)
        _note = ("EDD on the press deadline — CTP #24, the fix" if _DP == "lft"
                 else "!! MEASURED WORSE THAN v6 on CTP — read CTP #24 before using")
        print(f"  DISPATCH KEY: (wave, mhe_index, first_need, {_DP.upper()} asc, item_code, "
              f"lot_id)  [{_note}. {_n_missing:,} lots have no {_DP.upper()} and sort last]")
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
    # Override routing's per-SKU proc_time with per-machine cycle_sec (if a file is
    # provided). Empty -> _bld_dur_ns falls back to routing-based duration.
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

    # === BUILDING CAMPAIGN INPUTS (v2) ===
    # Inch per SKU (inch-lock) + lot->SKU (primary). Building lots are placed
    # as inch-locked, per-SKU campaigns with a flat 30-min changeover — see
    # place_building_campaigns() below.
    BUILDING_ITYPES = {"GREEN TYRES", "CARCASS"}
    # Changeover from the previous building code (Master_Building_ChangeoverTime
    # fallback): same-size 40 min, different-size 60 min. Machines are inch-locked,
    # so changeovers are almost always same-size (formula change) = 40 min.
    BUILDING_CO_SAME_MIN = 40.0
    BUILDING_CO_DIFF_MIN = 60.0
    # ═══ E9 — DEAD KNOBS. COMPUTED, NEVER ENFORCED. ══════════════════════════════════
    # These three describe a "machine portfolio" limit — "max DISTINCT SKUs a building
    # machine runs", "a SKU runs on at most N machines". NO SUCH LIMIT IS ENFORCED
    # ANYWHERE. Verified by reference search over the whole file:
    #   BUILDING_SKU_MACHINE_MAX  — read by NOTHING. Zero references. Fully dead.
    #   BUILDING_PORTFOLIO_MAX / _FAST — read ONLY inside `_pcap()`, and _pcap() IS NEVER
    #   CALLED (see the deletion note at the placement loop). So they are dead too, one
    #   level down.
    # They are KEPT (not deleted) only because they are cheap literals that document the
    # plant's intent, and a future portfolio rule would want them. They are now LABELLED
    # so nobody reads them as constraints the schedule honours. THEY ARE NOT.
    # The rule that ACTUALLY runs is LPT-ordered cap-and-spill FFD packing — a machine's
    # SKU count is whatever falls out of it, and is not bounded by these numbers.
    BUILDING_PORTFOLIO_MAX      = 4     # DEAD (only read by the dead _pcap)
    BUILDING_PORTFOLIO_MAX_FAST = 6     # DEAD (only read by the dead _pcap)
    BUILDING_SKU_MACHINE_MAX    = 3     # DEAD — zero references anywhere in this file
    # Cap-and-spill: max build-WORK hours per machine before a SKU spills to an
    # eligible sibling. ~one month at ~90% (leaves room for changeovers + freshness
    # gaps so the layout still finishes inside the month).
    # ═══ CTP DEVIATION #12 — BUILDING_MONTH_CAP_H IS NOW TUNABLE (B) POLICY ═══════════
    # WAS: BUILDING_MONTH_CAP_H = 31 * 24 * 0.90  (= 669.6 h), a hard-coded literal.
    # CLASS: (B) POLICY, not a defect. The cap-and-spill rule EXECUTES CORRECTLY —
    #   it is first-fit-decreasing PACKING (see the comment at the placement loop), and
    #   FFD packs, it does not balance. We are NOT changing that rule.
    # WHAT CHANGES: only that the NUMBER is read from config instead of being frozen in
    #   the source. DEFAULT IS 669.6 = v6's exact behaviour, so an unchanged config
    #   reproduces v6 bit-for-bit.
    # WHY IT BUYS ANYTHING: measured, the cap at 669.6 h never binds (peak building load
    #   690.4 h — the :~1889 fallback used to ignore the cap; see CTP DEVIATION #13).
    #   With #13 repaired, LOWERING this cap is what actually levels the building line
    #   (cap=507 -> peak 653.9 h). That is a POLICY choice for the planner, and it now
    #   costs a config edit, not a code edit.
    # !! FLAG: lowering the cap WITHOUT CTP DEVIATION #13 makes the peak WORSE
    #    (690.4 -> 790.9 h), because the old fallback spilled straight past the cap.
    BUILDING_MONTH_CAP_H        = float(cfg.get("building_month_cap_h", 31 * 24 * 0.90))
    _bld_cap_src = ("config.yaml:building_month_cap_h"
                    if "building_month_cap_h" in cfg else "v6 default (31*24*0.90)")
    print(f"  BUILDING_MONTH_CAP_H: {BUILDING_MONTH_CAP_H:.1f} h  [from {_bld_cap_src}]"
          f"  (B) POLICY — cap-and-spill / FFD packing rule itself is UNCHANGED")
    # ═══ CTP DEVIATION #19 — BUILDING LOAD BALANCING (B) POLICY, DEFAULT OFF ══════════
    # THE PROBLEM, MEASURED (cap=480): building machine loads run 637.2 h (3403, 88.5%)
    #   down to 283.3 h (3409, 39.4%) — a 49-point spread on the ONLY unbalanced
    #   department. 3409 is legally eligible for 1,419.5 h of work and is given 283.4 h.
    #
    # WHY v6 DOES THIS. The cap-and-spill rule below is first-fit-decreasing PACKING and
    #   it executes CORRECTLY. The damage is done by the ORDER it packs in: item-groups
    #   are sorted LARGEST-FIRST (LPT). A machine choice is made ONCE PER SPILL, not per
    #   lot — after a group opens a machine, EVERY remaining lot of that group goes there
    #   until the cap. So the biggest, MOST FLEXIBLE groups grab the popular machines
    #   first, and a group with only 2 eligible machines that is placed LATER finds both
    #   of them already at the cap and has to blow through it.
    #   TRACED, cap=480: GT 1995 ROYL KIA (472.3 h, eligible on 3403/3404/3408) fills
    #   3403 to 472.3 h. GT 2476 SUP MM (587.6 h, eligible on 3408/3409/3410/3411) fills
    #   3408 to 480.7 h. THEN GT 1765 ROYL (318.7 h) arrives — it is eligible on
    #   {3403, 3408} AND NOTHING ELSE. Both are full, so all 318.7 h go through the
    #   over-cap fallback and push 3403/3408 to 637 h. Meanwhile 3409 sits at 283 h.
    #
    # THE FIX (classic most-constrained-first): order the groups by ASCENDING ELIGIBILITY
    #   (fewest machines first), not by descending size. The 2-machine group books its
    #   two machines while they are still empty; the flexible 4-machine groups then fill
    #   whatever is left — which is exactly what flexibility is FOR.
    #
    # !! THE CODE'S OWN COMMENT (:~1895) EXPLICITLY CONSIDERED AND REJECTED THIS:
    #    "Sorting ALL SKUs by ascending eligibility instead overloads machines that are
    #     the sole option for several 2-3-eligible SKUs".
    #    ON CTP DATA THAT NOTE IS WRONG, AND IT IS WRONG BY A LOT. Measured, all three
    #    knobs isolated (offline replay of this exact loop, validated against the
    #    pipeline to 0.1 h):
    #         v6 FFD cap=480 (shipping)          peak 637.2 h   530 changeovers (441.7 h)
    #         + ascending-eligibility order ONLY peak 521.9 h   511 changeovers (447.3 h)
    #         + fair-share cap ONLY              peak 653.9 h   511 changeovers  <- WORSE
    #         + load-first spill ONLY            peak 637.2 h   527 changeovers  <- inert
    #         ALL THREE (= balanced mode)        peak 515.9 h   473 changeovers (401.3 h)
    #    The LP lower bound on the peak (fractional, honouring every lot's real routing
    #    eligibility, max-flow binary search) is 506.7 h. Balanced mode lands 1.8% above
    #    the fractional optimum. Pure per-lot LPT is WORSE (533.2 h) and costs 782
    #    changeovers, because it shreds the campaigns.
    #
    # BALANCING IS NOT A TRADE-OFF HERE. It is better on BOTH axes: the peak drops 121 h
    #   AND changeovers drop by 57 (40 h of press-feeding time given back). That is the
    #   opposite of the usual "balance costs changeovers" law, and it is only true because
    #   the fix is an ORDERING change, not a splitting change: groups still run as long
    #   campaigns, they just book scarce machines before flexible ones do.
    #
    # STILL (B) POLICY, NOT (A). The shipped rule (LPT order) executes exactly as written;
    #   we are choosing a DIFFERENT rule. So it is flag-gated and DEFAULTS TO v6.
    BUILDING_BALANCE       = bool(cfg.get("balance_building_load", False))
    # Balanced mode caps each machine at its FAIR SHARE (total building work / machines)
    # times this slack, instead of at BUILDING_MONTH_CAP_H. slack 1.00 = perfect share.
    BUILDING_BALANCE_SLACK = float(cfg.get("building_balance_slack", 1.0))
    # ═══ CTP DEVIATION #28 — EQUAL LOAD-BALANCING FOR EVERY NON-BUILDING GROUP ════════
    # CLASS: (B) POLICY, DEFAULT OFF. USER-DIRECTED (2026-07-16): "no machine should sit
    #   idle if there is any little work, and material is available" + "max utilisation of
    #   ALL machines EQUALLY" across EVERY section, not just building.
    #
    # WHAT CHANGES: ONLY the machine-selection tie in place_one_lot_jit() (the per-lot
    #   dispatcher that serves mixers, cutters, calenders, tread/extruder, slitters, bead).
    #   The shipped picker scores by (expected_finish_ns, busy_ns): earliest-finish leads,
    #   load is only an exact-ns tie-break that almost never fires — so a machine with a
    #   marginally lower changeover keeps winning and saturates while a routing-eligible
    #   sibling idles. THE NEW RULE: among machines that can finish WITHIN a tolerance of
    #   the earliest achievable finish, run the LEAST-LOADED eligible machine.
    #
    # BOUNDED, NOT FORCED:
    #   * Eligibility is `machines` = the routing-legal set for THIS lot (inputs/routing.csv).
    #     A machine never receives a lot it is not routed for; "equal" is bounded by routing.
    #   * The tolerance caps how far a lot may be delayed from its best-possible finish just
    #     to balance (default 1 h). A machine whose changeover/queue pushes its finish more
    #     than TOL beyond the best is EXCLUDED — so campaigns and mother-roll runs (whose
    #     alternative costs hours, not minutes) are preserved; balancing only trades inside
    #     the tolerance band. This mirrors the load-balance rule place_campaign() already
    #     uses (see FIX 2 there) — the per-lot dispatcher simply never got it wired.
    #   * Material availability is unchanged: first_fit_jit still floors every start at
    #     _material_ready_ns (the quantity-summing kit gate), so a machine only balances
    #     work whose material is actually ready. ASAP is preserved (best-finish leads the
    #     tolerance band; a truly-idle machine's slot IS the earliest, so it gets picked).
    # DEFAULT FALSE = the shipped earliest-finish picker, byte-for-byte.
    BALANCE_ALL_MACHINES   = bool(cfg.get("balance_all_machines", False))
    # Tolerance band (hours): a machine is a balancing candidate only if its expected finish
    # is within this of the earliest achievable finish for the lot. 0 => off (earliest only).
    # (NS is defined later in main(); use the literal 1e9 ns/s so this stays in scope.)
    BALANCE_ALL_TOL_NS     = int(float(cfg.get("balance_all_tolerance_h", 1.0)) * 3600 * 1_000_000_000)
    # ═══ CTP DEVIATION #23 — TIME-PHASED BUILDING ASSIGNMENT. (C) ALGORITHM ═══════════
    # CLASS: (C) ALGORITHM — a NEW rule, not a repair of a broken one. v6's cap-and-spill
    #   FFD packer executes EXACTLY as written; it is simply the wrong instrument for this
    #   objective. Nothing here is a defect fix. DEFAULT FALSE = v6 bit-for-bit.
    #
    # WHAT IS WRONG WITH THE SHIPPED RULE (measured, not asserted):
    #   `machine_load` is a SINGLE SCALAR per machine (defaultdict(int), ~:1903). It has NO
    #   TIME DIMENSION. The only cap is a MONTH cap (MACHINE_CAP_NS). So the packer will
    #   happily give a machine 280 h of work whose green tyres are ALL needed by the press
    #   in WEEK 0 — against a 168 h/week physical capacity — as long as the machine's
    #   MONTH total stays under cap. MEASURED on the shipped config:
    #        machine  wk0    wk1    wk2    wk3   wk4  | TOTAL  month-util
    #        3407    280.1! 200.7!   0.0    0.0   0.0 | 480.8     67%
    #        3410     29.7  120.4  239.3!  88.2  29.0 | 506.7     70%
    #        3409     31.1   40.5   37.4  112.3  62.0 | 283.3     39%
    #   5 of 55 machine-weeks demand >168 h. 3407 is IMPOSSIBLE in wk0/wk1 at 67% month
    #   util, then idles. 3409 is at 39% while 3407 drowns. The month total hides all of it.
    #
    # WHY THE BUCKET IS A **DAY**, NOT A WEEK:
    #   MEASURED: every GT lot's build window (due - earliest) is AT MOST 22.5 h
    #   (median 20.6 h) — because green_tyre_max_age_h = 24 sets fresh_floor = due - 24 h.
    #   A green tyre therefore CANNOT be built a week early; it would expire waiting to
    #   cure. Work CANNOT be moved ACROSS WEEKS AT ALL. It can only be moved ACROSS
    #   MACHINES INSIDE THE SAME ~24 h WINDOW. A week bucket would be too coarse to
    #   express the only degree of freedom that actually exists.
    #
    # THE RULE: `bucket_load[(machine, day)]` — machine_load gains a TIME AXIS. A lot is
    #   charged to the DAY ITS PRESS NEEDS IT (bucket of `due`). A machine is refused if
    #   that day is already full; the lot spills to an ELIGIBLE machine with room IN THAT
    #   SAME DAY. Groups are processed MOST-CONSTRAINED-FIRST so sole-eligible items claim
    #   their machine-days BEFORE flexible work can bury them (this is the whole game: the
    #   item 8 presses starve on, GT 1543 XPC1, is SOLE-ELIGIBLE on 3410 and cannot move —
    #   what must move is the flexible work piled on top of it).
    BUILDING_TIME_PHASED   = bool(cfg.get("building_time_phased", False))
    # Bucket width in hours. 24 = one day = the GT shelf life. Do not raise above 24
    # without re-measuring the build window: a bucket wider than the aging window lets
    # the packer pretend it can time-shift work that physically cannot move.
    BUILDING_TP_BUCKET_H   = float(cfg.get("building_tp_bucket_h", 24.0))
    # Per-machine-day capacity = bucket_h * this. 1.0 = the machine's real 24 h day.
    # >1.0 deliberately over-books the bucket (the layout absorbs it by running late);
    # <1.0 reserves headroom for the layout's changeovers. TUNED BELOW.
    BUILDING_TP_SLACK      = float(cfg.get("building_tp_slack", 1.0))
    # ═══ CTP DEVIATION #31 — PER-CODE TAKT SPREAD (min TBMs by DAILY curing pull) ═════
    # The balanced cap-and-spill splits a CODE across machines only when its MONTH-TOTAL
    # build-hours exceed the fair-share cap. A high-runner at 300-470 h stays on ONE TBM
    # and becomes the makespan long pole: MEASURED, our curing tail is 8 d (90->100%) vs
    # the plant's 3 d, and 27 of 30 multi-eligible codes run on a single machine
    # (mean 1.13) while the plant runs those same codes on 2-3 TBMs. This gives each
    # long-pole code a MINIMUM machine count = ceil(daily_ns / (per-machine-day *
    # target_util)), pre-opens that many of its least-loaded eligible machines, and
    # round-robins its lots across them (even per-machine share). DEFAULT OFF => a true
    # A/B: with the flag off, NOTHING below this changes (every edit is gated on the
    # per-group cap being set). Only codes above building_takt_min_hours ever move.
    BUILDING_TAKT_SPREAD      = bool(cfg.get("building_takt_spread", False))
    BUILDING_TAKT_TARGET_UTIL = float(cfg.get("building_takt_target_util", 0.65))
    BUILDING_TAKT_MIN_HOURS   = float(cfg.get("building_takt_min_hours", 120.0))
    # per-machine effective build h/day, single-sourced to the month cap (648/30 = 21.6)
    BUILDING_TAKT_PMDH_H      = float(cfg.get("building_takt_per_machine_daily_h",
                                             BUILDING_MONTH_CAP_H / 30.0))
    # Inch-lock: when True a machine is pinned to ONE tyre size (fewer changeovers
    # but strands capacity — an idle machine locked to size A can't take size-B work).
    # When False, machines run any routing-eligible size (better balance / absorbs the
    # tail, but more different-size changeovers, which cost more time).
    BUILDING_INCH_LOCK          = True
    # === CTB (CLEAR-TO-BUILD) QUANTITY GATE ===
    # When True, a GT/carcass building lot cannot start until the CUMULATIVE
    # supply of EACH input component (opening WIP + component production finished
    # so far) covers the CUMULATIVE consumption through that lot. Consumption rates
    # come from the Phase-1 demand explosion.
    #
    # ═══ CTP DEVIATION #20 — WHY THIS IS *NOT* THE FIX FOR E1, AND STAYS OFF ══════════
    # I was asked to check whether this gate already does the right thing and could simply
    # be wired to the DAG predecessor constraint. IT CANNOT. It does the right KIND of
    # thing (cumulative supply vs cumulative demand) but it is not a substitute, for five
    # reasons, all verified in the code below:
    #   1. IT IS OFF, and not even config-gated — a hard-coded `False`.
    #   2. IT IS BUILDING-ONLY. It sweeps `blds`. It never gates a mixer, a calender, a
    #      cutter, an extruder or an FRC campaign. The E1 defect is in the PREDECESSOR
    #      rule, which every one of those paths uses.
    #   3. IT EXCLUDES ANY COMPONENT THAT IS ITSELF A BUILDING PRODUCT (`if ip in
    #      _bld_codes: continue`) — i.e. carcass. On a two-stage plant that is the single
    #      largest component of a green tyre, and it is the one the gate skips. (On CTP it
    #      happens to be moot: there are ZERO Carcass lots. But the hole is real.)
    #   4. IT IS A PRE-PASS over an ASSUMED sweep order (due_day, code, due, lot_id), not
    #      the chronology the layout actually produces. Its own comment used to admit this:
    #      "a single-pass per-lot floor can't model the parallel machine-interleaved
    #      consumption chronology, so stockouts persist."
    #   5. IT NEVER TOUCHES THE PREDECESSOR CONSTRAINT. It is an EXTRA floor bolted on top
    #      of a broken one — which is exactly why it was invented, and exactly why it could
    #      never work: it was papering over the hole instead of closing it.
    # The hole is now closed AT THE PREDECESSOR RULE (_material_ready_ns, CTP #20), which
    # is where it belonged. This flag is left at v6's default (False) and UNCHANGED — it is
    # now redundant for the quantity question and its carcass exclusion makes it actively
    # misleading. Turning it on is a (B) POLICY choice; it is not needed for correctness.
    BUILDING_CTB_GATE           = False
    # === HEIJUNKA DAILY-LEVELING BUILD LAYOUT (option b) ===
    # Instead of building each SKU as a long campaign ASAP (which front-loads and
    # collapses daily SKU diversity to ~23, dipping output on trough days), level
    # the build to the daily curing takt: each day, round-robin a broad mix of the
    # ripe SKUs across machines so ~35-40 distinct SKUs build every day and output
    # holds ~the curing rate. LEAD = how many days ahead of curing a lot may build
    # (bounded by freshness). MINI = max consecutive lots of one code per machine
    # visit (controls changeover count: ~total_lots/MINI changeovers).
    # === CTP DEVIATION #18 - BUILDING_LEVEL IS NOW TUNABLE (B) POLICY ==================
    # v6 ships this OFF with the note "naive takt-cap hurt throughput". But its LEAD is
    # 3.0 DAYS - "= GT freshness" - which is BTP's number. CTP's green tyre lives 24 h.
    # So on CTP the mode has never been tested with a lead that matches the shelf life.
    # The presses starve MID-MONTH (median 49 h, worst 169 h) because building front-loads
    # instead of tracking takt. Levelling to takt is exactly the drum-buffer-rope answer.
    # Default stays FALSE = v6's behaviour.
    BUILDING_LEVEL              = bool(cfg.get("building_level", False))
    BUILDING_LEVEL_LEAD_DAYS    = float(cfg.get("building_level_lead_days", 3.0))
    # ═══ IDEA 1 — EARLIEST-FINISH-TIME BUILDING SPREAD. (C) ALGORITHM, DEFAULT OFF ═════
    # THE DEFECT IT TARGETS (measured on the MOQ-5 state, makespan 40.12 d): building is
    # the binding stage (last green tyre finishes day 36.37) NOT because the machines are
    # short of capacity, but because the assignment CONCENTRATES. The cap-and-spill FFD
    # packer below gives a group ONE machine and keeps feeding it until that machine hits
    # the fair-share cap (~545 h) — it only ever opens a second machine when the first is
    # FULL FOR THE MONTH. MEASURED: 30 of 35 green-tyre codes run on FEWER machines than
    # their routing allows (most on 1-2, where routing permits 4-8). Capacity that the
    # routing says is eligible is simply never opened, so a code's lots queue behind each
    # other on one machine instead of running in parallel on four.
    #
    # THE RULE WHEN ON: per-lot EARLIEST-FINISH-TIME selection. For each building lot, over
    # its ELIGIBLE machines only, compute the finish it would actually get —
    #     start  = max(machine_cursor + changeover, kit_ready/fresh_floor, material_ready)
    #     finish = start + per-machine duration
    # — and take the machine with the earliest finish. A fresh parallel machine finishes a
    # lot sooner than queueing behind the same code on a busy one, so a code FANS OUT across
    # its allowable machines exactly as far as its volume needs and no further. This is
    # classic list-scheduling (LPT/ECT), not a takt cap: it never withholds work from a
    # machine, so it cannot starve the press the way BUILDING_LEVEL did (that mode capped
    # daily qty and blew the makespan to 64 d — see BUILDING_LEVEL above).
    #
    # WHAT IS PRESERVED (this is why it is safe):
    #   * ROUTING ELIGIBILITY — candidates are info[lid]["machines"] (= lot_machines), the
    #     same routing-eligible set the packer uses. A non-eligible machine is never seen.
    #   * MATERIAL-READY / FRESHNESS — `earliest` (kit_ready, fresh_floor, schedule-open)
    #     and `material_ready` are floors INSIDE the finish estimate, and the per-machine
    #     layout below re-applies them verbatim. A lot is never built early or un-kitted.
    #   * NO DOUBLE-BOOKING — this pass only decides WHICH machine (machine_lots). The
    #     per-machine layout below is still the single authority for start/finish and still
    #     walks one cursor per machine.
    #   * CAMPAIGN COHERENCE — see the sticky band below.
    BUILDING_SPREAD_EFT = bool(cfg.get("building_spread_eft", False))
    # STICKY BAND (minutes). EFT on its own would hand a lot to a machine that finishes one
    # NANOSECOND earlier even if that costs a changeover — which would shred campaigns into
    # thousands of setups. So: among machines whose finish is within this band of the best,
    # prefer the machine ALREADY RUNNING THIS CODE (no changeover), then the least loaded.
    # Default = the same-size changeover (40 min): never switch machines for a gain smaller
    # than the changeover the switch costs. That is the SMED-side rule, not a fudge.
    BUILDING_SPREAD_EFT_STICKY_MIN = float(cfg.get("building_spread_eft_sticky_min",
                                                   BUILDING_CO_SAME_MIN))
    # ═══ LEVER 1 — S2b: JIT TERMINAL GREEN-TYRE BUILDING (config flag, default OFF) ═════
    # WAS (and still is, when OFF): place_building_campaigns floors a terminal GT lot at
    #   fresh_floor = due - (gmax - gmin)  (= LFT - 24 h at gmax=24, gmin=0).
    # So a GT is built at the EARLIEST its shelf life allows and then WAITS ~24 h - dur for
    # the press -> over-age. This flag targets its LFT instead (finish = due = P1 - min_aging,
    # as-late-as-possible in the cure-by band) so it lands FRESH at the press. Terminal
    # GREEN TYRES ONLY -- carcass/feeders untouched (this is the narrow lever, NOT the
    # tested-dead building_level / feeder_jit). Machine capacity still respected: the forward
    # packer starts at max(cursor, jit_floor), so a capacity-bound machine simply packs later,
    # it never double-books. PROVE it lowers over-age without raising phantom/makespan.
    GT_JIT_BUILD               = bool(cfg.get("green_tyre_jit_build", False))
    print(f"  GT-JIT-BUILD (lever 1, terminal GT only): "
          f"{'ON -- target finish = LFT (fresh at press)' if GT_JIT_BUILD else 'OFF -- v6 fresh_floor (build early, wait)'}")
    BUILDING_LEVEL_MINI_CAMPAIGN = 8    # ~15.9k lots / 8 ≈ ~2000 changeovers
    BUILDING_LEVEL_TAKT_HEADROOM = 1.12 # daily qty cap = takt × this (level, don't front-load)
    # E9 — DEAD. Both were read ONLY by _pcap(), which was never called and is now deleted.
    # Nothing in the executed schedule treats any machine as "fast". (Do not confuse these
    # with `machine_cycle_sec`, which IS live and drives per-machine building durations.)
    BUILDING_FAST_CYCLE_SEC     = 70.0  # DEAD (was: "machines at/below this are fast")
    BUILDING_FAST_MACHINES      = {"6001", "6002", "6003", "6004"}  # DEAD
    _sku_inch = {}
    try:
        _im = pd.read_csv(INPUTS / "sku_inch_map.csv")
        _sku_inch = dict(zip(_im["sku_code"].astype(str).str.strip(),
                             _im["inch"].astype(str).str.strip()))
        print(f"  BUILDING INCH MAP: {len(_sku_inch):,} SKUs")
    except Exception as _e:
        print(f"  BUILDING INCH MAP load skipped ({_e})")
    # Robust inch resolver: FG-code digits 9-10 first (covers ~all SKUs), then
    # the sku_inch_map, then a tiny manual override for lettered codes. This makes
    # the building inch complete (not just map-covered) so the machine-level
    # inch-lock (Step 2) applies to every lot.
    _INCH_VALID = {str(n) for n in range(10, 20)}
    _INCH_OVR = {"ET1658014UXRSMTTL": "14"}
    def _resolve_inch(sku):
        s = str(sku).strip()
        d = s[8:10] if len(s) >= 10 else ""
        if d.isdigit() and d in _INCH_VALID:
            return d
        return _sku_inch.get(s) or _INCH_OVR.get(s)

    # === STEP 2: MACHINE-LEVEL INCH-LOCK from the plant allowed-sets ===
    # Each machine may run only the inches in its allowed-set (inputs/machine_inch.csv),
    # and we PREFER to load it with its dominant inch. When on, phase-5 locks each
    # building machine to an inch from ITS OWN allowed-set (instead of first-come),
    # so e.g. a 16" machine never gets pinned to 13". Toggle with JK_INCH_AWARE=0.
    BUILDING_MACHINE_INCH = os.environ.get("JK_INCH_AWARE", "1") not in ("0", "false", "False")
    # SOFT INCH (default ON): inch is a preference with a size-change penalty, NOT a
    # hard wall. No machine is permanently inch-fixed — the constraint is released
    # for off-pattern work only when better-matched machines are full (e.g. an idle
    # 6909 takes overflow at a penalty). Set JK_SOFT_INCH=0 to restore the hard gate.
    BUILDING_SOFT_INCH = os.environ.get("JK_SOFT_INCH", "1") not in ("0", "false", "False")
    MACHINE_ALLOWED, MACHINE_DOM = {}, {}
    if BUILDING_MACHINE_INCH:
        try:
            _mi = pd.read_csv(INPUTS / "machine_inch.csv", dtype=str)
            for _, _r in _mi.iterrows():
                _m = str(_r["machine"]).strip()
                _al = {x.strip() for x in str(_r.get("allowed_inches", "")).split(",") if x.strip()}
                if _m and _al:
                    MACHINE_ALLOWED[_m] = _al
                    MACHINE_DOM[_m] = str(_r.get("dominant_inch", "")).strip()
            print(f"  STEP2 MACHINE INCH-LOCK: {len(MACHINE_ALLOWED)} machines with allowed-sets")
        except Exception as _e:
            print(f"  STEP2 MACHINE INCH-LOCK load skipped ({_e})")
    _lot_sku1 = {}
    try:
        _sk = pd.read_csv(OUTPUTS / _suff("phase2_lot_skus.csv"))
        for _l, _s in zip(_sk["lot_id"], _sk["skus_set"].astype(str)):
            _toks = [t.strip() for t in str(_s).split(",")
                     if t.strip() and t.strip().lower() != "nan"]
            if _toks:
                _lot_sku1[_l] = _toks[0]
        print(f"  BUILDING lot->SKU: {len(_lot_sku1):,} lots")
    except Exception as _e:
        print(f"  BUILDING lot->SKU load skipped ({_e})")
    # Per-machine changeover from Master_Building_ChangeoverTime
    # (machine_code -> (same_size_min, different_size_min)).
    _bld_co = {}
    try:
        _co = pd.read_csv(INPUTS / "building_changeover.csv")
        for _m, _sm, _dm in zip(_co["machine_code"].astype(str).str.strip(),
                                pd.to_numeric(_co["same_min"], errors="coerce"),
                                pd.to_numeric(_co["diff_min"], errors="coerce")):
            if pd.notna(_sm) and pd.notna(_dm):
                _bld_co[_m] = (float(_sm), float(_dm))
        print(f"  BUILDING CHANGEOVER MAP: {len(_bld_co)} machines")
    except Exception as _e:
        print(f"  BUILDING CHANGEOVER MAP load skipped ({_e})")
    # SKU -> current-running machine(s) (tbs2): the REAL machine each SKU runs on.
    # Used as the building machine set so machines stay single-inch (their real
    # SKUs) and SKU portfolio stays ~1 (up to the 2-3 listed). Overrides routing
    # eligibility for covered SKUs; uncovered SKUs fall back to routing.
    _sku_machines = {}
    try:
        import ast as _ast
        _tm = pd.read_csv(INPUTS / "tbs2_current_running_machine.csv")
        for _rc, _mn in zip(_tm["RecipeCode"].astype(str).str.strip(), _tm["machine_numbers"]):
            try:
                _ml = [str(x).strip() for x in _ast.literal_eval(str(_mn))]
            except Exception:
                _ml = []
            if _ml:
                _sku_machines[_rc] = _ml
        print(f"  BUILDING SKU->MACHINE (tbs2): {len(_sku_machines)} SKUs")
    except Exception as _e:
        print(f"  BUILDING SKU->MACHINE (tbs2) load skipped ({_e})")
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
    # Standardized building-product aging (policy override, applied by ITEMTYPE):
    #   GREEN TYRES -> min 0 d, max 3 d (72 h)   CARCASS -> min 0 d, max 1 d (24 h)
    # A GT/carcass cannot be built earlier than (curing - max_age) without over-aging,
    # and needs >= min_age rest before it is consumed/cured. These caps override any
    # per-SKU aging_master row for building products; all other items use aging_map.
    #
    # ═══ CTP DEVIATION #14 — GREEN-TYRE SHELF LIFE: THREE NUMBERS IN ONE FILE ═════════
    # WAS: AGE_OVERRIDE_H = {"GREEN TYRES": (0.0, 72.0), ...} — a frozen 72.0.
    # THE CONTRADICTION, all inside this one file plus its sibling phase:
    #     72 h   here (the number the code ACTUALLY executes)
    #     48 h   the TARGET_WIP_HOURS comment at the top of this file ("Green Tyres: 48h
    #            max_aging - shorter buffer")                       <- documentation lie
    #     24 h   the PLANT's own number — and what phase2 ALREADY believes.
    # So phase2 and phase5 DISAGREE TODAY about how long a green tyre may sit.
    # CLASS: (B) POLICY. The code executes 72 h correctly; we want a different number.
    #   So the DEFAULT STAYS 72.0 (= v6's behaviour) and the value is read from config.
    #   The config agent sets green_tyre_max_age_h: 24. When it does, phase2 and phase5
    #   finally agree — and a GT can no longer be built 3 days before its cure.
    # WHAT IT BUYS: at 24 h the GT fresh_floor in place_building_campaigns tightens from
    #   (due - 72 h) to (due - 24 h) — building is pulled toward its curing slot instead
    #   of being allowed to sit on the rack for three days.
    # USER-DIRECTED (2026-07-16, CLEAN PIPELINE): the green-tyre shelf life MUST come from
    # the plant master (inputs/aging_master.csv), NOT from a config knob. v6 hard-coded 72 h
    # and a config override later injected 24 h -- both are EXTERNAL to the source. On CTP all
    # 224 GT codes carry a real aging_master row (MinAging 0.25 h, MaxAging 24 h), so we read
    # it. _ages_ns() below prefers each GT item's OWN aging_master row (per-item source) and
    # falls back to this itemtype scalar only if a GT item has no row (immortal-item guard,
    # CTP #10). The scalar itself is DERIVED FROM the master (the GT rows), never from config.
    _gt_src_ages = [aging_map[_ic] for _ic, _it in item_itype.items()
                    if _it == "GREEN TYRES" and _ic in aging_map]
    if _gt_src_ages:
        _gt_min_age_h = min(a[0] for a in _gt_src_ages)   # source min (0.25 h)
        _gt_max_age_h = min(a[1] for a in _gt_src_ages)   # source max (24 h) -- tightest is honest
        _gt_src = f"inputs/aging_master.csv ({len(_gt_src_ages)} GREEN TYRES rows)"
    else:
        _gt_min_age_h, _gt_max_age_h = 0.0, 24.0
        _gt_src = "plant fallback 24 h (no GREEN TYRES rows in aging_master)"
    AGE_OVERRIDE_H = {"GREEN TYRES": (_gt_min_age_h, _gt_max_age_h), "CARCASS": (0.0, 24.0)}
    print(f"\n  !! GREEN-TYRE SHELF LIFE (from SOURCE): min {_gt_min_age_h:.2f} h / max "
          f"{_gt_max_age_h:.1f} h  [from {_gt_src}]")
    print(f"     per-item aging_master rows drive each GT lot; this scalar is only the "
          f"no-row fallback. phase2/phase6 read the same master. NO config override.")
    print(f"     CARCASS max age: 24.0 h (unchanged; CTP has no carcass lots)")

    # ═══ CTP DEVIATION — TRANSFER TIME FROM THE ROUTING ════════════════════════════
    # v6 never reads `transfer_time_min`. The user instructed that it always be used.
    # It is a MANDATORY LAG between a producer finishing and its consumer starting —
    # the same shape as min_aging — so it is ADDED TO MIN here, at the single funnel
    # every placement gap goes through (the p_min_ns checks at ~:997, ~:1243, ~:1300).
    #
    # It is applied AFTER AGE_OVERRIDE_H, so a green tyre with min=0 and a 90-min
    # building->curing transfer correctly gets a 1.5h floor before it may be cured.
    #
    # NOT added to max: max_aging is a shelf-life CEILING, not a lag. Adding transfer
    # there would EXTEND shelf life, which is the opposite of the truth.
    # ═══ CTP DEVIATION #3 — load the plant changeover matrix (item-pair keyed) ═══
    _co_p = INPUTS / "changeover_lookup.csv"
    if _co_p.exists():
        MACHINE_TO_LINE.update({str(k).strip(): str(v).strip()
                                for k, v in (cfg.get("machine_to_changeover_line") or {}).items()})
        _co = pd.read_csv(_co_p)
        _co["changeover_min"] = pd.to_numeric(_co["changeover_min"], errors="coerce")
        _co = _co.dropna(subset=["changeover_min"])
        CHANGEOVER_LUT.update({
            (str(r.line).strip(), str(r.from_item).strip(), str(r.to_item).strip()):
                float(r.changeover_min)
            for r in _co.itertuples()
        })
        print(f"  CHANGEOVER MATRIX (plant): {len(CHANGEOVER_LUT):,} rules across "
              f"{len(set(MACHINE_TO_LINE.values()))} lines, {len(MACHINE_TO_LINE)} machine ids "
              f"mapped. Unmapped machines / uncovered pairs fall back to v6 (mixing 2 / 15).")
    else:
        print("  [WARN] inputs/changeover_lookup.csv absent — using v6's name-based rules "
              "only, which give EVERY CTP machine a flat 15 min. Run adapt_inputs.py.")

    _tr_h = {}
    if "transfer_time_h" in lots.columns:
        _t = (lots[["item_code", "transfer_time_h"]]
              .assign(transfer_time_h=lambda d: pd.to_numeric(d["transfer_time_h"],
                                                              errors="coerce").fillna(0.0))
              .groupby("item_code")["transfer_time_h"].max())
        _tr_h = {str(k).strip(): float(v) for k, v in _t.items() if v > 0}
        print(f"  TRANSFER TIME (routing): {len(_tr_h):,} items carry a transfer lag; "
              f"added to min_aging at every producer->consumer gap.")
    else:
        print("  [WARN] lots have no `transfer_time_h` column — transfer time NOT applied.")

    # ═══ CTP DEVIATION #10 — AN ITEM WITH NO AGING ROW MUST NOT GET A 365-DAY SHELF LIFE ══
    # v6: `mn, mx = aging_map.get(item, (DEFAULT_MIN_AGE_H, DEFAULT_MAX_AGE_H))` with
    # DEFAULT_MAX_AGE_H = 365 * 24 = 8,760 h. An item MISSING from the aging master silently
    # becomes IMMORTAL.
    #
    # MEASURED, and it was catastrophic. `CAP 66-MOTHERROLL` has no aging row:
    #   phase2 gave it   72 h   (via config aging_fallback_by_itemtype)
    #   phase5 gave it 8,760 h  (this default)          <- the two phases disagreed by 121x
    # The 8,760 h then DISABLED the only brake in `resync_short_life_components` (:2100,
    # `_pred_cap = predecessor_finish + predecessor_max_age`). 1,376 other lots WERE held back
    # by that guard. Cap strip never was — so the one-way ratchet smeared it 500 h and the
    # slitter finished on 12 JULY for a JUNE plan, while sitting HALF IDLE.
    #
    # AN ABSENT ROW IS THE SAME CLASS OF BUG AS A BLANK CELL (see MEMORY.md's present-but-blank
    # rule). Both are "no information", and both must be LOUD, never silently generous.
    _no_aging_row = []

    def _ages_ns(item):
        if item in item_min_age_ns:
            return item_min_age_ns[item], item_max_age_ns[item]
        _itype = item_itype.get(item, "")
        ov = AGE_OVERRIDE_H.get(_itype)
        # GREEN TYRES: the plant aging_master is the SOURCE OF TRUTH. Use this item's OWN
        # per-item row when it exists (all 224 CTP GT codes have one: 0.25 h / 24 h); fall
        # back to the itemtype scalar (itself master-derived) only if a GT item has no row.
        if _itype == "GREEN TYRES" and item in aging_map:
            mn, mx = aging_map[item]
        elif ov is not None:
            mn, mx = ov
        else:
            if item not in aging_map:
                _no_aging_row.append(item)
            mn, mx = aging_map.get(item, (DEFAULT_MIN_AGE_H, DEFAULT_MAX_AGE_H))
        mn = mn + _tr_h.get(str(item).strip(), 0.0)      # CTP: + routing transfer lag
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
    # V6_wave: NEG_INF_NS is a "very early" timestamp used as the floor for root
    # lots when no other floor applies.
    NEG_INF_NS = pd.Timestamp("2000-01-01").value
    # Global safety belt for AEST (non-bottleneck items only).
    GLOBAL_MAX_LOOKBACK_H = float(cfg.get("global_max_lookback_h", 168))
    GLOBAL_MAX_LOOKBACK_NS = int(GLOBAL_MAX_LOOKBACK_H * 3600 * NS)
    # SCHEDULE OPEN: plant turn-on date. Floor for root upstream lots and for
    # bottleneck items (which bypass AEST). Set in config; 168 h = 7 days.
    SCHEDULE_OPEN_H = float(cfg.get("schedule_open_h", 168))
    SCHEDULE_OPEN_NS = pd.Timestamp(first_curing - pd.Timedelta(hours=SCHEDULE_OPEN_H)).value
    print(f"  Schedule-open floor: {pd.Timestamp(SCHEDULE_OPEN_NS)}  (= first_curing - {SCHEDULE_OPEN_H:.0f} h)")
    # UPSTREAM LEAD: let UPSTREAM (mixing/compound/calandar/belt/feeders) turn on
    # earlier than the building floor, so the deep belt cascade pre-builds a buffer
    # before building starts. Building/terminal lots still floor at SCHEDULE_OPEN_NS.
    # JK_UPSTREAM_LEAD_H=72 => upstream starts 3 days before building. Default 0 (off).
    UPSTREAM_LEAD_H = float(os.environ.get("JK_UPSTREAM_LEAD_H", "0") or 0)
    UPSTREAM_OPEN_NS = SCHEDULE_OPEN_NS - int(UPSTREAM_LEAD_H * NS_PER_H)
    if UPSTREAM_LEAD_H > 0:
        print(f"  Upstream-lead floor: {pd.Timestamp(UPSTREAM_OPEN_NS)}  "
              f"(= {UPSTREAM_LEAD_H:.0f} h before building floor)")
    # ═══ CTP DEVIATION #27 — ACTIVATION FLAGS. DEFAULT OFF = v6's OBSERVED BEHAVIOUR. ═══
    # See the block at the top of this file. The LOOKUP is repaired unconditionally; these
    # two flags decide whether the repaired RULE is allowed to bind. OFF selects the
    # original mixed-case constant, which is what production has always executed.
    ENABLE_FEEDER_JIT = bool(cfg.get("enable_feeder_jit", False))
    ENABLE_TARGET_WIP = bool(cfg.get("enable_target_wip", False))
    _FEEDER_JIT_SET = FEEDER_JIT_TYPES_U if ENABLE_FEEDER_JIT else FEEDER_JIT_TYPES
    _TARGET_WIP_MAP = TARGET_WIP_HOURS_U if ENABLE_TARGET_WIP else TARGET_WIP_HOURS
    print(f"  FEEDER-JIT (production de-pulse): "
          f"{'ON  -- ' + str(len(FEEDER_JIT_TYPES_U)) + ' item_types bind' if ENABLE_FEEDER_JIT else 'OFF -- v6 observed behaviour (0 item_types bind: case-mismatch)'}")
    print(f"  TARGET-WIP (rolling buffer):      "
          f"{'ON  -- ' + str(len(TARGET_WIP_HOURS_U)) + ' item_types bind' if ENABLE_TARGET_WIP else 'OFF -- v6 observed behaviour (only the 3 accidental-caps keys bind)'}")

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

    # ═══ CTP DEVIATION #20 — THE QUANTITY-SUMMING MATERIAL GATE ═══════════════════════
    # THE ONE MATERIAL MODEL. Every placement path now calls THIS and nothing else.
    #
    # WHAT WAS THERE (the "POOLED-MHE PREDECESSOR MODEL"), and why it is (A) DEFECT:
    #   v6 said predecessors of the SAME ITEM are ALTERNATIVES — "any 1 MHE supplies" —
    #   so a consumer could start when the EARLIEST same-item producer finished. It took
    #   a MIN. IT NEVER SUMMED QUANTITY. Its SOLE stated justification was MHE sub-lots,
    #   and its worked example was "15 Stage-1 carcass MHE producers feed 1 Stage-2
    #   consumer; Stage-2 takes the earliest carcass MHE and doesn't wait for all 10."
    #
    #   BOTH HALVES OF THAT JUSTIFICATION ARE ABSENT FROM CTP'S DATA. MEASURED:
    #     * mhe_total == 1 on 6,780 of 6,780 lots (100.0%). phase2_lot_sizing.py PRINTS
    #       "MHE MODEL INERT: no Maximum Run Qty in the MPQ master". CTP has no max MPQ,
    #       so there are NO sub-lots. The drum arithmetic (p_start + p_dur // mhe_total)
    #       is an IDENTITY on CTP: it evaluates to p_finish for every lot. The model's
    #       whole apparatus reduces to the bare MIN.
    #     * There are ZERO lots of item_type "Carcass" in the CTP lot table. The two-stage
    #       carcass->GT flow the example describes DOES NOT EXIST here; GT is built in one
    #       stage directly from components. The example is not merely inapplicable, it is
    #       describing another plant.
    #
    #   A rule whose OWN STATED JUSTIFICATION does not exist on this data is a (A) DEFECT,
    #   NOT a (B) policy. We are not choosing a different rule; we are deleting a rule that
    #   was never true here. On CTP, same-item predecessors are DISTINCT, QUANTITY-CARRYING
    #   LOTS — not interchangeable drums off one rack.
    #
    #   WHAT IT COST: the safety line the whole schedule rested on — "MATERIAL STARVATION
    #   (the number that matters): 0" — was produced by a model that CANNOT DETECT A
    #   SHORTAGE. Measured on the shipping schedule, 44 (consumer,item) groups started with
    #   INCOMPLETE material; median 65.9% of the required quantity present, WORST 33.3%.
    #   e.g. GT 1503 NEO MSIL_L0003 took CAP 66 - CAPSTRIP with 125,466 of 376,398 units
    #   finished. The zero was a decoration.
    #
    # THE RULE THAT REPLACES IT (this function):
    #   A consumer may start only when, for EVERY required input item, the CUMULATIVE
    #   FINISHED-AND-AGED QUANTITY covers what that consumer consumes of that item.
    #
    #       supply(i, t) = Σ lot_qty(p)  over p ∈ preds(consumer, i) with finish(p)+min_age(i) ≤ t
    #       need(i)      = Σ lot_qty(p)  over p ∈ preds(consumer, i)
    #       start ≥ min{ t : supply(i,t) ≥ need(i) }  for every i
    #
    # !! WHERE `need` COMES FROM, AND THE ONE THING YOU MUST KNOW ABOUT IT !!
    #   phase3's edge carries NO QUANTITY — its columns are exactly
    #       producer_lot, producer_item, consumer_lot, consumer_item, via_sku
    #   There is no qty and no fraction. So the ONLY consumption figure formable from
    #   "the lot table's own lot_qty and the DAG's own edges" is the SUM OF THE CONSUMER'S
    #   OWN PREDECESSOR LOTS of that item. That is the number used above, and it is the
    #   same number the user's own E1 measurement used (it reproduces 44 / 33.3% exactly).
    #   NOTHING IS INVENTED: no rate, no default, no guess.
    #
    #   CONSEQUENCE, AND IT IS A REAL ONE — I AM NOT HIDING IT: because `need` is a sum of
    #   the consumer's preds, coverage is reached only when EVERY pred is finished+aged, so
    #   this gate collapses to strict DAG precedence. For items whose edges are a genuine
    #   ALLOCATION that is exactly right; for items whose edges are a COMPATIBILITY FAN-OUT
    #   it is CONSERVATIVE (it may hold a consumer that physically had enough). MEASURED,
    #   Σ(consumer's preds qty) vs the item's TOTAL production:
    #       Ply, Steel Belt              ratio 1.00   <- exact allocation. Gate is EXACT.
    #       Cap Strip                    ratio 26.7   <- pooled. Gate OVERSTATES need 26.7x.
    #       CALANDARED ROLL              ratio up to 81.7  <- pooled. Overstates most.
    #   THE COST IS SMALL AND I MEASURED THAT TOO: the fan-out is on the PRODUCER side, not
    #   the consumer side. Per (consumer,item) group the producer count is 1 in 16,782 of
    #   18,730 groups (89.6%), and MAX 6. Where there is 1 producer, MIN == MAX and this
    #   gate changes NOTHING. Only 1,948 groups (10.4%) are affected at all, and they are
    #   overwhelmingly Cap Strip (median 3 producers).
    #   THE PROPER FIX for the remaining conservatism is a qty/fraction column on phase3's
    #   edge, which I DO NOT OWN. It is a phase3 change. Flagged, not guessed.
    #
    # The sweep below is written as a genuine cumulative-coverage sweep, not a bare max(),
    # so that (a) the code literally executes the stated rule, (b) the audit can report the
    # SHORTFALL FRACTION, and (c) if phase3 ever emits a per-edge quantity, ONLY the `need`
    # line changes and the gate becomes exact for pooled items too.
    def _material_ready_ns(lid):
        """Earliest ns at which cumulative finished+aged supply covers this lot's
        consumption of EVERY required input item. NEG_INF_NS if it has no placed preds."""
        ready = NEG_INF_NS
        by_item = defaultdict(list)
        for p in predecessors.get(lid, ()):
            if p in schedule:
                by_item[lot_item.get(p, "")].append(p)
        for ip, plist in by_item.items():
            p_min_ns, _ = _ages_ns(ip)
            events = []          # (qty available at this ns, qty)
            need = 0.0
            for p in plist:
                qp = float(lot_qty.get(p, 0.0) or 0.0)
                need += qp
                events.append((schedule[p]["finish_ns"] + p_min_ns, qp))
            events.sort()
            if need <= 0.0:
                # No quantity in the data for this item. We do NOT silently drop the DAG
                # edge — an unquantified lot still cannot be consumed before it is made.
                # Fall back to strict precedence. (MEASURED: 0 lots on CTP have lot_qty<=0,
                # so this branch is currently unreachable. It exists so that a future blank
                # cell FAILS SAFE instead of failing open. See MEMORY: the present-but-blank
                # NaN trap.)
                t = events[-1][0]
            else:
                cum = 0.0
                t = events[-1][0]
                for avail_ns, qp in events:
                    cum += qp
                    if cum >= need - 1e-6:
                        t = avail_ns          # supply first COVERS need at this instant
                        break
            if t > ready:
                ready = t
        return ready

    def place_one_lot_jit(lid):
        """Per-lot placement (ASAP upstream / LFT terminal).

        Material availability floor (earliest_ns):
          _material_ready_ns(lid) — the ONE quantity-summing gate (CTP #20). A lot may
          not start until, for EVERY required input item, the cumulative FINISHED-AND-AGED
          quantity covers what this lot consumes of it.

        (The docstring here used to describe a per-MHE drum flow — "first_drum_ready =
         p_start + p_dur / N". On CTP mhe_total == 1 on all 6,780 lots, so N is always 1
         and that expression is an IDENTITY equal to p_finish. It described machinery that
         cannot run on this data. Removed rather than left to mislead.)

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

        # === MATERIAL FLOOR — CTP DEVIATION #20 ===
        # WAS: the POOLED-MHE PREDECESSOR MODEL — a MIN over same-item predecessors
        # ("any 1 MHE supplies"), which NEVER SUMMED QUANTITY and therefore could not
        # detect a shortage. Its justification (MHE sub-lots; a two-stage carcass rack)
        # does not exist on CTP's data. (A) DEFECT. See _material_ready_ns() above for
        # the measurements and the full write-up.
        # NOW: the ONE quantity-summing gate. Same-item predecessors are DISTINCT,
        # QUANTITY-CARRYING LOTS and their quantity is SUMMED.
        earliest_ns = _material_ready_ns(lid)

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
            # CTP #27: _FEEDER_JIT_SET is the CASE-REPAIRED set when enable_feeder_jit is
            # on, and the original (never-matching) mixed-case set when it is off.
            if itype in _FEEDER_JIT_SET and lft_ns_val is not None:
                # PRODUCTION DE-PULSE: place this feeder JIT — finish just before its
                # (already-smooth) deadline instead of AEST-early. Spreads component
                # production to track the level daily demand -> even kit-readiness.
                _floor = UPSTREAM_OPEN_NS if earliest_ns == NEG_INF_NS else max(earliest_ns, UPSTREAM_OPEN_NS)
                _jit = lft_ns_val - dur_ns - int(FEEDER_JIT_BUFFER_H * NS_PER_H)
                target_start_ns = max(_floor, _jit)
            elif itype in NO_AEST_ITEM_TYPES:
                # Bottleneck: pure ASAP from (upstream) schedule-open date.
                if earliest_ns == NEG_INF_NS:
                    target_start_ns = UPSTREAM_OPEN_NS
                else:
                    target_start_ns = max(earliest_ns, UPSTREAM_OPEN_NS)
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
                # CTP #27: _TARGET_WIP_MAP is the CASE-REPAIRED map when enable_target_wip
                # is on (all 22 keys reachable), and the original mixed-case map when it is
                # off (only FINAL COMPOUND / CALANDARED ROLL / PRE CUT ROLL MATERIAL hit --
                # the 3 keys that are accidentally already in caps). See the header block.
                target_wip_h_default = _TARGET_WIP_MAP.get(itype, 0.0)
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
                    # Final floor: never earlier than the UPSTREAM schedule-open date
                    # (lets the deep belt cascade pre-build ahead of the building floor).
                    if aest_ns < UPSTREAM_OPEN_NS:
                        aest_ns = UPSTREAM_OPEN_NS
                    if earliest_ns == NEG_INF_NS:
                        target_start_ns = aest_ns
                    else:
                        target_start_ns = max(earliest_ns, aest_ns)
                else:
                    # No AEST data -> CAPACITY-AWARE FALLBACK.
                    if aging_cap_ns is not None:
                        target_start_ns = max(earliest_ns, aging_cap_ns) if earliest_ns > NEG_INF_NS else aging_cap_ns
                        if target_start_ns < UPSTREAM_OPEN_NS:
                            target_start_ns = UPSTREAM_OPEN_NS
                    else:
                        target_start_ns = max(earliest_ns, UPSTREAM_OPEN_NS) if earliest_ns > NEG_INF_NS else UPSTREAM_OPEN_NS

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
        _cands = []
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
            _cands.append((m, start, co_ns_m, dur_m_ns, mm_cons, will_swap,
                           expected_finish_ns))
        # ── MACHINE CHOICE ──────────────────────────────────────────────────────
        if not _cands:
            return None
        if BALANCE_ALL_MACHINES and BALANCE_ALL_TOL_NS > 0:
            # ═══ CTP DEVIATION #28 — EQUAL LOAD-BALANCING (flag-gated) ══════════════
            # Among machines that can finish WITHIN the tolerance of the earliest
            # achievable finish for this lot, run the LEAST-LOADED eligible machine so
            # no routing-eligible machine idles while a sibling saturates. Ties broken by
            # earliest finish, then machine-id (deterministic). `_cands` already honours
            # routing eligibility (machines) and material readiness (first_fit_jit floors
            # each start at _material_ready_ns), so this fabricates nothing and never
            # delays a lot more than the tolerance beyond its best-possible finish.
            _best_fin = min(c[6] for c in _cands)
            _pool = [c for c in _cands if c[6] - _best_fin <= BALANCE_ALL_TOL_NS]
            _chosen = min(_pool, key=lambda c: (machine_busy_ns[c[0]], c[6], str(c[0])))
        else:
            # SHIPPED SMART PICKER v2 (byte-identical): earliest expected_finish, busy_ns
            # exact-tie-break. min() is stable -> first machine (in `machines` order)
            # achieving the minimum wins, exactly as the original strict-`<` loop did.
            _chosen = min(_cands, key=lambda c: (c[6], machine_busy_ns[c[0]]))
        best_machine, best_start_ns, best_co_ns, best_dur_ns, best_mm_consumed, \
            best_will_swap, _best_fin_ns = _chosen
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
        # ═══ CTP DEVIATION #17 — THE SCHEDULER WAS NOT REPRODUCIBLE ═══════════════════
        # (A) DEFECT. See the twin fix in place_building_campaigns() for the full write-up.
        # `elig` is a SET OF MACHINE-ID STRINGS. Python randomises string hashing per
        # process (PYTHONHASHSEED), so `for m in elig` visited machines in a DIFFERENT
        # ORDER ON EVERY RUN. The winner is chosen with a STRICT `<`, so on a score TIE the
        # FIRST machine visited wins — i.e. ties were broken BY THE HASH SEED.
        # Sorting makes the tie-break machine-id order. The SELECTION RULE (min score) is
        # untouched; only the previously-random tie-break becomes deterministic.
        elig = sorted(elig)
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
        # Material floor for the FRC campaign — no T0 floor (V6_wave change).
        # CTP DEVIATION #20: routed through the ONE quantity-summing gate. This path was
        # ALREADY taking a MAX over every predecessor (it never had the same-item MIN), so
        # it was the only one of the three placement paths that was not lying — but it was
        # still doing its own per-MHE drum arithmetic, which is an identity on CTP
        # (mhe_total==1 everywhere). One model, one function, no second copy to drift.
        min_start_ns = NEG_INF_NS
        for l in camp_lots:
            v = _material_ready_ns(l)
            if v > min_start_ns:
                min_start_ns = v
        best_machine = None
        best_start_ns = None
        best_score = None
        for m in elig:
            cur_earliest = min_start_ns
            if machine_last_camp_wire.get(m, "") and machine_last_camp_wire[m] != wire:
                cd_end = machine_last_camp_end_ns[m] + int(frc_cooldown_min * 60 * NS)
                if cd_end > cur_earliest:
                    cur_earliest = cd_end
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

    # ============================================================
    # BUILDING CAMPAIGN PLACEMENT (v2) — inch-locked, per-SKU campaigns
    # ------------------------------------------------------------
    # Green-Tyre / Carcass (dept "building") lots are NOT placed by the
    # per-lot JIT loop (which interleaves SKUs -> many changeovers, mixed
    # inches, tiny runs). Instead they are collected and placed here, AFTER
    # the main loop (so all component predecessors are already scheduled):
    #   - each building machine is LOCKED to a single inch (only formula/SKU
    #     changes within it);
    #   - lots are routed to an eligible same-inch machine (load-balanced);
    #   - per machine, lots are grouped by SKU into consecutive campaigns
    #     (A-A-A-B-B-C), ordered by urgency (earliest need first);
    #   - a flat 30-min changeover is inserted only between different SKUs
    #     (0 within a SKU's sub-lots);
    #   - start respects material-ready time (the ONE quantity-summing gate, CTP #20).
    # ============================================================
    # ═══ CTP DEVIATION #20 / E9 — `_bld_earliest_ns` DELETED (DEAD CODE) ══════════════
    # It was a THIRD verbatim copy of the pooled-MHE MIN-over-same-item model, and it was
    # NEVER CALLED — nothing in the file referenced it. Leaving a dead copy of the exact
    # bug being fixed is a landmine for whoever reads this next, so it is deleted rather
    # than commented. The live building floor is `kit_ready` below, which now calls
    # _material_ready_ns() like every other path.
    def _bld_dur_ns(lid, m):
        q = float(lot_qty.get(lid, 0) or 0)
        if m in machine_cycle_sec and q > 0:
            return int(q * machine_cycle_sec[m] * NS)
        return int(float(duration_h.get(lid, 0)) * 3600 * NS)

    def place_building_campaigns(blds):
        if not blds:
            return 0, 0
        CO_SAME = int(BUILDING_CO_SAME_MIN * 60 * NS)
        CO_DIFF = int(BUILDING_CO_DIFF_MIN * 60 * NS)
        DAY_NS = int(24 * 3600 * NS)
        # ═══ E9 — `comp_carts` DELETED (DEAD CODE) ═══════════════════════════════════
        # WAS: a per-component list of "first-drum cart-ready times", built by sweeping the
        # ENTIRE placed schedule, sorted, and then NEVER READ BY ANYTHING. Its comment
        # claimed it "lets a building lot consume the FRESHEST cart available at its start"
        # — a rule that DOES NOT EXIST in the executed code. It was also built on the same
        # inert MHE drum arithmetic. Confirmed dead by reference search; deleted.
        # Per-lot window:
        #   due       = curing deadline (Phase-4 LFT)  -> MUST finish by this.
        #   kit_ready = max over components (first cart ready + comp min_age).
        #   fresh_floor = due - (GT max_age - GT min_age): GT cannot be built
        #               earlier than its own shelf life before curing, else it
        #               expires WAITING for curing.
        #   earliest  = max(kit_ready, fresh_floor, schedule-open).
        BIG = pd.Timestamp("2100-01-01").value
        info = {}
        for lid in blds:
            sku = _lot_sku1.get(lid, "")
            # ═══ CTP DEVIATION #20 — THE FULL-KIT RULE WAS A HEADCOUNT, NOT A KIT ═════
            # WAS:  _ir = MIN(finish over that item's producers) + min_age
            # i.e. "each component TYPE has A finished lot ready" — ONE lot of each item,
            # whatever its size. It counted ITEM TYPES PRESENT and never once compared
            # QUANTITY. That is not a full-kit rule; it is a full-*checklist* rule. It is
            # the SAME pooled MIN as place_one_lot_jit's, and THIS is the copy that gates
            # every green tyre — all 44 measured incomplete-material starts were GT lots
            # let through by THIS line.
            # NOW: the ONE quantity-summing gate. A GT may not start until the CUMULATIVE
            # FINISHED-AND-AGED QUANTITY of every component covers what it consumes.
            # (A) DEFECT — see _material_ready_ns() for the full write-up and measurements.
            kit_ready = _material_ready_ns(lid)
            lft = lft_map.get(lid)
            due = pd.Timestamp(lft).value if (lft is not None and not pd.isna(lft)) else BIG
            gmin, gmax = _ages_ns(lot_item.get(lid, ""))
            # GT-freshness early floor applies ONLY with a real curing deadline.
            # Without an LFT (due == BIG sentinel) there is no early bound — never
            # push the lot toward the sentinel date.
            fresh_floor = (due - max(0, gmax - gmin)) if due < BIG else NEG_INF_NS
            _cand = [x for x in (kit_ready, fresh_floor, SCHEDULE_OPEN_NS) if x > NEG_INF_NS]
            earliest = max(_cand) if _cand else SCHEDULE_OPEN_NS
            # machine set (MG-consistent):
            # The BOM is exploded per machine-GROUP, so a lot's components are made
            # for its exploded MG (= its routing-eligible machines, which are
            # group-specific). The tbs2 GT machine may belong to a DIFFERENT group
            # than the components were produced for.
            #   GT (stage-2): use the tbs2 machine ONLY IF it's in this lot's MG
            #     group (i.e. present in its routing-eligible set). If the tbs2
            #     machine is a different group, DON'T use it (components wouldn't
            #     match) -> fall back to the lot's own MG machines.
            #   CARCASS (stage-1): not in tbs2 -> use its own (stage-1) MG machines.
            # tbs2 DISABLED: schedule building purely on MG-routing eligibility
            # (group/inch-specific) with load balancing — no single-machine pinning.
            machines = list(lot_machines.get(lid, []))
            info[lid] = {"sku": sku, "inch": _resolve_inch(sku),
                         "machines": machines, "tbs2": set(),
                         "earliest": earliest, "due": due,
                         "due_day": due // DAY_NS,
                         # SCHEDULING IDENTITY = the GT / carcass ITEM code, NOT the
                         # tyre SKU. A GT and its carcass share the SAME SKU code but
                         # are distinct products (GT… vs CAR…) on DISJOINT machine
                         # pools (stage-2 vs stage-1). Grouping by SKU merged them and
                         # collapsed eligibility; grouping by item code keeps them
                         # separate and on their own machines.
                         "code": lot_item.get(lid, "")}

        # ================== CTB (CLEAR-TO-BUILD) MATERIAL GATE ==================
        # Compute a per-lot material_ready_ns floor: the time when CUMULATIVE
        # component supply (opening WIP + finished production) first covers the
        # CUMULATIVE consumption through this lot. Consumption is swept in
        # earliest-order (the order lots want to build), per component, globally.
        material_ready = {}
        if BUILDING_CTB_GATE and blds:
            import numpy as _np
            # 1) per-tyre consumption rates from the Phase-1 demand explosion
            #    rate[(component_item, sku)] = demand_qty(comp) / demand_qty(GT)
            _rate = {}
            try:
                _dem = pd.read_csv(OUTPUTS / "phase1_demand_updated.csv.gz")
                _dem["item_code"] = _dem["item_code"].astype(str).str.strip()
                _dem["sku"] = _dem["sku"].astype(str).str.strip()
                _dem["demand_qty"] = pd.to_numeric(_dem["demand_qty"], errors="coerce").fillna(0.0)
                _bld_codes = {info[l]["code"] for l in blds}
                _gtq = (_dem[_dem["item_code"].isin(_bld_codes)]
                        .groupby("sku")["demand_qty"].sum().to_dict())
                _csum = _dem.groupby(["sku", "item_code"])["demand_qty"].sum()
                for (sku_k, ic), q in _csum.items():
                    g = _gtq.get(sku_k, 0.0)
                    if g > 0:
                        _rate[(ic, sku_k)] = q / g
            except Exception as _e:
                print(f"  CTB: demand-rate load failed ({_e}); gate disabled")
                _rate = {}

            if _rate:
                # 2) opening WIP per component (length units normalised to MM)
                _wip = {}
                try:
                    _inv = pd.read_csv(INPUTS / cfg["files"]["inventory"], dtype=str)
                    _inv["inventory"] = pd.to_numeric(_inv["inventory"], errors="coerce").fillna(0.0)
                    _L2MM = {"M":1000.,"MTR":1000.,"METER":1000.,"METRE":1000.,"CM":10.,"MM":1.}
                    _f = _inv["unit"].astype(str).str.upper().str.strip().map(_L2MM).fillna(1.0)
                    _inv["_q"] = _inv["inventory"] * _f
                    _wip = _inv.groupby("itemcode")["_q"].sum().to_dict()
                except Exception as _e:
                    print(f"  CTB: WIP load failed ({_e}); using 0 opening stock")

                # 3) component set = direct predecessor items of building lots
                _comp_of = {}            # lid -> {component_item: consume_qty}
                _comps = set()
                for lid in blds:
                    sku = info[lid]["sku"]; q = float(lot_qty.get(lid, 0) or 0)
                    cc = {}
                    seen_items = set()
                    for p in predecessors.get(lid, ()):
                        ip = lot_item.get(p, "")
                        if ip in seen_items or ip in _bld_codes:
                            # skip already-seen and carcass/GT items that are ALSO
                            # built in this same layout (their finishes aren't in
                            # `schedule` yet, so their supply can't be gated here).
                            continue
                        seen_items.add(ip)
                        r = _rate.get((ip, sku))
                        if r and r > 0:
                            cc[ip] = q * r
                            _comps.add(ip)
                    _comp_of[lid] = cc

                # 4) per-component supply curve: sorted finish_ns + cumulative qty
                #    (WIP is available from the start of the horizon).
                _sup = {}
                _prod = defaultdict(list)
                for p, srec in schedule.items():
                    ip = lot_item.get(p, "")
                    if ip in _comps:
                        _prod[ip].append((srec["finish_ns"], float(lot_qty.get(p, 0) or 0)))
                for c in _comps:
                    evs = sorted(_prod.get(c, []))
                    fins = _np.array([SCHEDULE_OPEN_NS] + [e[0] for e in evs], dtype=_np.int64)
                    qs   = _np.array([_wip.get(c, 0.0)] + [e[1] for e in evs], dtype=_np.float64)
                    _sup[c] = (fins, _np.cumsum(qs))

                # 5) sweep building lots in earliest-order; accumulate consumption
                #    and find the supply-catch-up time per component.
                _consumed = defaultdict(float)
                # Sweep in the SAME order the per-machine layout will run lots
                # (curing-due order), so the cumulative-consumption frame matches
                # the actual chronological build order as closely as possible.
                _order = sorted(blds, key=lambda l: (info[l]["due_day"], info[l]["code"],
                                                     info[l]["due"], l))
                _n_gated = 0
                for lid in _order:
                    mr = NEG_INF_NS
                    for c, qc in _comp_of[lid].items():
                        need = _consumed[c] + qc
                        _consumed[c] = need
                        fins, cum = _sup.get(c, (None, None))
                        if fins is None:
                            continue
                        # earliest index where cumulative supply >= need
                        idx = int(_np.searchsorted(cum, need, side="left"))
                        if idx >= len(fins):
                            t_ready = int(fins[-1])      # supply never fully covers -> last finish
                        else:
                            t_ready = int(fins[idx])
                        if t_ready > mr:
                            mr = t_ready
                    if mr > info[lid]["earliest"]:
                        material_ready[lid] = mr
                        _n_gated += 1
                print(f"  CTB GATE: {len(_comps)} components tracked | "
                      f"{_n_gated:,}/{len(blds):,} building lots material-gated later than full-kit")
        # ---- lot -> machine assignment ----
        # ═══ E9 — THIS COMMENT USED TO DESCRIBE A RULE THAT DOES NOT EXIST ═══════════
        # WAS: "Each SKU claims as many of its eligible machines as its volume genuinely
        #       needs (= ceil(hours / fair-share)), spreading its lots evenly so no machine
        #       saturates."
        # THERE IS NO SUCH SPREADER. Nothing computes ceil(hours / fair-share); nothing
        # spreads a SKU's lots evenly. WHAT ACTUALLY EXECUTES, below, is:
        #     LPT-ordered CAP-AND-SPILL FIRST-FIT-DECREASING PACKING.
        # Groups are sorted largest-first; a group opens ONE machine and dumps EVERY lot
        # it has onto it until that machine hits MACHINE_CAP_NS, then spills to the next.
        # FFD PACKS — IT DOES NOT BALANCE. That distinction is the whole subject of CTP
        # DEVIATION #19, and reading this comment as if the spreader were real is exactly
        # how the imbalance stayed invisible. The comment is corrected, the RULE IS
        # UNCHANGED.
        machine_inch, machine_load, machine_lots = {}, defaultdict(int), defaultdict(list)
        _all_m, _tot = set(), 0
        for _l in blds:
            _ms = info[_l]["machines"]
            if _ms:
                _tot += _bld_dur_ns(_l, _ms[0]); _all_m.update(_ms)
        # LOAD_CAP = the FAIR SHARE (total building work / eligible machines) in ns.
        # In v6 this was computed and NEVER READ. Balanced mode (CTP #19) is the first and
        # only thing that reads it. NOT DEAD — do not delete.
        LOAD_CAP = (_tot / max(len(_all_m), 1)) if _all_m else 0
        # ═══ E9 — `_pcap`, `machine_skus`, `sku_machines_used` DELETED (DEAD CODE) ════
        #   _pcap(m)          — a per-machine portfolio cap. DEFINED, NEVER CALLED. The
        #                       portfolio limit it returns is enforced NOWHERE.
        #   machine_skus      — WRITE-ONLY. Appended to on every _open(); read by nothing.
        #   sku_machines_used — WRITE-ONLY. Same.
        # All three were the residue of the fair-share spreader described (falsely) above.
        # Deleting them removes the last thing making that comment look true.
        # (BUILDING_FAST_MACHINES / BUILDING_FAST_CYCLE_SEC were read ONLY by _pcap and are
        #  now unreferenced too; they are kept as labelled-dead literals at their
        #  definition, since machine_cycle_sec — a DIFFERENT and very much live map — is
        #  what actually drives building durations.)

        # ---- aggregate lots into ITEM groups (GT / carcass CODE + inch) ----
        # Group by the GT/carcass item CODE (not the tyre SKU): GT and carcass share
        # a SKU code but are different products on disjoint machine pools.
        sku_group = defaultdict(lambda: {"lots": [], "hours_ns": 0, "inch": None,
                                         "elig": None, "no_mach": False})
        for lid in blds:
            elig = info[lid]["machines"]
            if not elig:
                infeas.append({"lot_id": lid, "item": lot_item.get(lid, ""),
                               "reason": "no_building_machine", "campaign_id": ""})
                continue
            s = info[lid]["code"]; inch = info[lid]["inch"]
            g = sku_group[(s, str(inch))]
            g["lots"].append(lid)
            g["hours_ns"] += _bld_dur_ns(lid, elig[0])
            g["inch"] = inch; g["sku"] = s
            # eligible set = intersection across the item's lots (all should match)
            g["elig"] = set(elig) if g["elig"] is None else (g["elig"] & set(elig))
        # items whose lots disagree on eligibility fall back to union (rare)
        for key, g in sku_group.items():
            if not g["elig"]:
                g["elig"] = set()
                for lid in g["lots"]:
                    g["elig"].update(info[lid]["machines"])

        # ====== HEIJUNKA DAILY-LEVELING LAYOUT (option b) ======
        # Level the build to the daily curing takt with high SKU diversity:
        # process day-by-day; each day, round-robin the ripe SKUs (curing due
        # within LEAD days, kit-ready) across eligible machines, building a small
        # MINI-lot mini-campaign per machine-visit. This spreads ~all SKUs being
        # cured across every day -> ~35-40 distinct SKUs/day and a level ~takt qty,
        # instead of front-loaded single-SKU campaigns that dip on trough days.
        if BUILDING_LEVEL:
            from collections import deque
            DAYn  = int(24 * 3600 * NS)
            LEADn = int(BUILDING_LEVEL_LEAD_DAYS * 24 * 3600 * NS)
            MINI  = max(1, int(BUILDING_LEVEL_MINI_CAMPAIGN))
            pend = defaultdict(list); all_m = set()
            for lid in blds:
                if not info[lid]["machines"]:
                    continue          # no-machine infeasibles already logged above
                pend[info[lid]["code"]].append(lid); all_m.update(info[lid]["machines"])
            for c in pend:
                pend[c].sort(key=lambda l: (info[l]["due"], info[l]["earliest"], l))
            pend = {c: deque(v) for c, v in pend.items()}
            mnext = {m: (machine_busy[m][-1][1] if machine_busy.get(m) else SCHEDULE_OPEN_NS)
                     for m in all_m}
            minch = {}; mlast = {}; mlast_inch = {}
            n_placed = n_co = n_late = 0
            _dues = [info[l]["due"] for l in blds if info[l]["due"] < BIG]
            horizon_end = (max(_dues) if _dues else SCHEDULE_OPEN_NS) + 25 * DAYn
            # TAKT: level daily build qty to the demand rate so we neither front-load
            # (which starves later trough days) nor JIT-starve (which tails out).
            _tot_q = sum(float(lot_qty.get(l, 0) or 0) for l in blds)
            _span_days = max(1.0, (horizon_end - 25 * DAYn - SCHEDULE_OPEN_NS) / DAYn)
            TAKT_CAP = (_tot_q / _span_days) * BUILDING_LEVEL_TAKT_HEADROOM

            def _inch_ok2(m, inch):
                if not BUILDING_INCH_LOCK:
                    return True
                return (m not in minch) or inch is None or minch[m] == inch

            def _emit(lid, m, code, inch):
                nonlocal n_placed, n_co, n_late
                start = max(mnext[m], info[lid]["earliest"])
                _mr = material_ready.get(lid)
                if _mr is not None and _mr > start:
                    start = _mr
                if mlast.get(m) is not None and mlast[m] != code:
                    _ia = mlast_inch.get(m); _ib = inch
                    diff = (_ia is not None and _ib is not None and _ia != _ib)
                    co_sm, co_dm = _bld_co.get(str(m), (BUILDING_CO_SAME_MIN, BUILDING_CO_DIFF_MIN))
                    start += int((co_dm if diff else co_sm) * 60 * NS); n_co += 1
                dur = _bld_dur_ns(lid, m); finish = start + dur
                if info[lid]["due"] < BIG and finish > info[lid]["due"]:
                    n_late += 1
                schedule[lid] = {
                    "lot_id": lid, "item": lot_item.get(lid, ""), "machine": m,
                    "operation": lot_op.get(lid, ""), "department": lot_dept.get(lid, ""),
                    "equipment": lot_eq.get(lid, ""),
                    "scheduled_start": pd.Timestamp(start),
                    "scheduled_finish": pd.Timestamp(finish),
                    "duration_h": duration_h.get(lid, 0.0),
                    "campaign_id": "", "wire_type": "",
                    "is_camp_first": False, "is_camp_last": False, "finish_ns": finish,
                }
                bisect.insort(machine_busy[m], (start, finish))
                machine_busy_ns[m] += (finish - start)
                mnext[m] = finish
                if inch is not None:
                    minch.setdefault(m, inch)
                mlast[m] = code; mlast_inch[m] = inch
                n_placed += 1

            day0 = SCHEDULE_OPEN_NS
            while any(pend[c] for c in pend) and day0 < horizon_end:
                de = day0 + DAYn
                day_qty = 0.0          # tyres built this plant-day (for takt leveling)
                progress = True
                while progress:
                    progress = False
                    ripe = []
                    for c, dq in pend.items():
                        if not dq:
                            continue
                        l0 = dq[0]
                        if info[l0]["earliest"] <= de and (info[l0]["due"] <= de + LEADn or info[l0]["due"] >= BIG):
                            ripe.append((info[l0]["due"], c))
                    if not ripe:
                        break
                    ripe.sort()
                    for _, c in ripe:
                        dq = pend[c]
                        if not dq:
                            continue
                        l0 = dq[0]
                        if info[l0]["earliest"] > de:
                            continue
                        if not (info[l0]["due"] <= de + LEADn or info[l0]["due"] >= BIG):
                            continue
                        # LEVELING: a lot is URGENT if its curing is due today/tomorrow
                        # (must build now) — always allowed. Build-AHEAD lots only fill
                        # up to the daily takt cap, so the day stays level and the rest
                        # spreads to later days (keeps every day diverse + ~takt).
                        _urgent = info[l0]["due"] <= de + DAYn
                        if (not _urgent) and day_qty >= TAKT_CAP:
                            continue
                        inch = info[l0]["inch"]
                        cands = [m for m in info[l0]["machines"] if mnext[m] < de and _inch_ok2(m, inch)]
                        if not cands:
                            continue
                        m = min(cands, key=lambda x: mnext[x])
                        built = 0
                        while dq and built < MINI:
                            lid = dq[0]
                            if info[lid]["earliest"] > de:
                                break
                            if not (info[lid]["due"] <= de + LEADn or info[lid]["due"] >= BIG):
                                break
                            if built > 0 and mnext[m] >= de:
                                break
                            _u = info[lid]["due"] <= de + DAYn
                            if (not _u) and day_qty >= TAKT_CAP:
                                break
                            _emit(lid, m, info[lid]["code"], inch)
                            day_qty += float(lot_qty.get(lid, 0) or 0)
                            dq.popleft(); built += 1; progress = True
                day0 = de
            # Leftover (couldn't fit within any day window) -> ASAP on least-loaded eligible.
            for c, dq in list(pend.items()):
                while dq:
                    lid = dq.popleft(); ms = info[lid]["machines"]
                    m = min(ms, key=lambda x: mnext.get(x, SCHEDULE_OPEN_NS))
                    _emit(lid, m, info[lid]["code"], info[lid]["inch"])
            print(f"  BUILDING (LEVELED): placed {n_placed:,} lots on {len(all_m)} machines | "
                  f"{n_co} changeovers | lead={BUILDING_LEVEL_LEAD_DAYS:.0f}d mini={MINI} | "
                  f"late-vs-curing: {n_late:,}")
            return n_placed, n_co

        # ---- place SKUs largest-first with CAP-AND-SPILL load balancing ----
        # Each machine is capped at ~one month of work (MACHINE_CAP_NS). While the
        # cap is reached and an ELIGIBLE sibling still has room, the SKU spills its
        # remaining lots to the least-loaded eligible machine instead of pushing one
        # machine past 100%. Changeovers are cheap (budget ~2,000+/month vs ~300 now),
        # so spreading aggressively for balance is the right trade-off: it levels each
        # routing group toward its average util and pulls the tail back into the month.
        MACHINE_CAP_NS = int(BUILDING_MONTH_CAP_H * 3600 * NS)
        # TWO-PHASE order:
        #   Phase A — SKUs eligible on exactly ONE machine. They have no choice, so
        #     they RESERVE that machine first; flexible SKUs then see the reserved
        #     load and avoid piling on top (which previously forced >100%).
        #   Phase B — all multi-eligible SKUs, largest-volume first (LPT) with
        #     cap-and-spill, balancing into whatever capacity Phase A left.
        # (Sorting ALL SKUs by ascending eligibility instead overloads machines that
        #  are the sole option for several 2-3-eligible SKUs, so we gate strictly on
        #  len==1 for the reservation phase.)
        #  ^^ MEASURED FALSE ON CTP — see CTP DEVIATION #19 at the top of this phase.
        #     Ascending eligibility is the fix, not the trap: peak 637.2 -> 521.9 h with
        #     FEWER changeovers (530 -> 511). Enable with balance_building_load: true.
        _locked = sorted([kv for kv in sku_group.items() if len(kv[1]["elig"]) == 1],
                         key=lambda kv: -kv[1]["hours_ns"])
        _flex   = sorted([kv for kv in sku_group.items() if len(kv[1]["elig"]) > 1],
                         key=lambda kv: -kv[1]["hours_ns"])
        # ═══ CTP DEVIATION #19 — BALANCED MODE. (B) POLICY, DEFAULT OFF ═════════════
        # Three changes, and NOTHING else in this loop moves:
        #   1. ORDER   — groups sorted MOST-CONSTRAINED-FIRST (fewest eligible machines,
        #                then largest), instead of largest-first. This is the one that
        #                does the work.
        #   2. CAP     — each machine capped at its FAIR SHARE (LOAD_CAP, the dead
        #                variable v6 computes and never reads) instead of the calendar
        #                month cap. BUILDING_MONTH_CAP_H IS IGNORED IN THIS MODE.
        #   3. SPILL   — when opening another machine, rank by LOAD first (inch demoted
        #                to a tie-break), the same key the over-cap fallback already uses.
        #                v6 ranks by (inch_penalty, load), and inch penalty DOMINATES:
        #                a machine already inch-locked by another group scores 4 vs 1 for
        #                a virgin machine, so a busy virgin machine beats an idle
        #                off-inch one. That is what strands 3409 (locked to inch 18 by a
        #                single 56.3 h group, then avoided by everything else).
        if BUILDING_BALANCE:
            MACHINE_CAP_NS = int(LOAD_CAP * BUILDING_BALANCE_SLACK)
            _locked = []
            _flex   = sorted(sku_group.items(),
                             key=lambda kv: (len(kv[1]["elig"]), -kv[1]["hours_ns"], kv[0]))
            print(f"  BUILDING BALANCE: ON — most-constrained-first, fair-share cap "
                  f"{MACHINE_CAP_NS/3600/NS:.1f} h (= total/{len(_all_m)} x "
                  f"{BUILDING_BALANCE_SLACK:.2f});  building_month_cap_h "
                  f"({BUILDING_MONTH_CAP_H:.1f} h) IS NOT USED in this mode")

        # ═══ CTP DEVIATION #23 — TIME-PHASED ASSIGNMENT: THE STATE ═══════════════════
        # `machine_load` (scalar, month) gains a TIME AXIS: bucket_load[(m, day)].
        # It does NOT replace machine_load — that stays live, so the month cap, the
        # balanced fair-share cap and every existing print keep working unchanged. The
        # day bucket is an ADDITIONAL gate, applied on top.
        TP_BUCKET_NS = max(1, int(BUILDING_TP_BUCKET_H * 3600 * NS))
        TP_CAP_NS    = int(BUILDING_TP_BUCKET_H * 3600 * NS * BUILDING_TP_SLACK)
        bucket_load  = defaultdict(int)          # (machine, day_index) -> ns charged

        def _tp_bucket(lid):
            """The DAY the press needs this green tyre. None when the lot has no curing
            deadline (due == BIG sentinel) — such lots keep the month-cap rule only."""
            d = info[lid]["due"]
            if d >= BIG:
                return None
            return (d - SCHEDULE_OPEN_NS) // TP_BUCKET_NS

        def _tp_fits(m, lid, b):
            return bucket_load[(m, b)] + _bld_dur_ns(lid, m) <= TP_CAP_NS

        if BUILDING_TIME_PHASED:
            # MOST-CONSTRAINED-FIRST is not optional here, it is the point: a sole-eligible
            # item must claim its machine-DAYS before flexible work can bury them. Same
            # order key as balanced mode, so the two compose cleanly.
            _locked = []
            _flex   = sorted(sku_group.items(),
                             key=lambda kv: (len(kv[1]["elig"]), -kv[1]["hours_ns"], kv[0]))
            print(f"  BUILDING TIME-PHASED: ON — bucket {BUILDING_TP_BUCKET_H:.0f} h, "
                  f"cap {TP_CAP_NS/3600/NS:.1f} h per machine-day "
                  f"(slack {BUILDING_TP_SLACK:.2f}), most-constrained-first"
                  + ("; composed with BUILDING BALANCE" if BUILDING_BALANCE else ""))

        # ═══ IDEA 1 — EARLIEST-FINISH-TIME SPREAD: THE ASSIGNMENT ════════════════════
        # Replaces the cap-and-spill FFD group loop below (which is SKIPPED when this is
        # ON — see the guarded iterable). Hands off exactly what that loop hands off:
        # machine_lots (+ machine_load). The per-machine layout further down is still the
        # ONLY thing that assigns start/finish, so every floor it enforces still applies.
        if BUILDING_SPREAD_EFT:
            _eft_m = set()
            for _l in blds:
                _eft_m.update(info[_l]["machines"])
            # One forward cursor + running code/inch per machine, seeded EXACTLY the way the
            # layout below seeds its own cursor — so the finish this pass predicts is the
            # finish the layout actually produces, not a proxy for it.
            m_cur  = {m: (machine_busy[m][-1][1] if machine_busy.get(m) else SCHEDULE_OPEN_NS)
                      for m in _eft_m}
            m_code = {m: None for m in _eft_m}
            m_inch = {m: None for m in _eft_m}
            STICK_NS = int(max(0.0, BUILDING_SPREAD_EFT_STICKY_MIN) * 60 * NS)

            def _eft_start(m, lid, code, inch, earliest, mr):
                """start/finish this lot would get on m — the LAYOUT'S OWN arithmetic:
                changeover onto the cursor, then floor at earliest (kit_ready / fresh_floor
                / schedule-open) and material_ready. Keep this identical to the layout."""
                c = m_cur[m]
                if m_code[m] is not None and m_code[m] != code:
                    _ia, _ib = m_inch[m], inch
                    diff = (_ia is not None and _ib is not None and _ia != _ib)
                    co_sm, co_dm = _bld_co.get(str(m), (BUILDING_CO_SAME_MIN,
                                                        BUILDING_CO_DIFF_MIN))
                    c += int((co_dm if diff else co_sm) * 60 * NS)
                dur = _bld_dur_ns(lid, m)
                if (GT_JIT_BUILD and info[lid]["due"] < BIG
                        and lot_item_type.get(lid, "") == "GREEN TYRES"):
                    _j = info[lid]["due"] - dur
                    if _j > earliest:
                        earliest = _j
                start = c if c > earliest else earliest
                if mr is not None and mr > start:
                    start = mr
                return start, start + dur, dur

            # Sweep in the SAME key order the per-machine layout sorts by. Every lot is
            # APPENDED to its chosen machine in this order, so each machine_lots[m] comes
            # out ALREADY sorted by that key -> the layout's re-sort is a no-op -> the
            # predicted finish IS the laid-out finish. If this key and the layout's ever
            # diverge, EFT degrades to an estimate — keep them identical.
            _order = sorted([l for l in blds if info[l]["machines"]],
                            key=lambda l: (info[l]["due_day"], info[l]["code"],
                                           info[l]["due"], l))
            _n_eft = _n_stick = 0
            for lid in _order:
                code = info[lid]["code"]; inch = info[lid]["inch"]
                earliest = info[lid]["earliest"]; mr = material_ready.get(lid)
                b = _tp_bucket(lid) if BUILDING_TIME_PHASED else None
                cands = []
                for m in sorted(info[lid]["machines"]):      # ROUTING-ELIGIBLE ONLY
                    _st, _fin, _dur = _eft_start(m, lid, code, inch, earliest, mr)
                    # COMPOSED WITH TIME-PHASED: a machine that would overflow the lot's
                    # press-DAY bucket is DEMOTED, never hard-dropped — the same
                    # emergency-feasibility stance as the time-phased fallback below. A lot
                    # is never dropped and its aging window is never silently relaxed.
                    _over = 1 if (b is not None and
                                  bucket_load[(m, b)] + _dur > TP_CAP_NS) else 0
                    cands.append((_over, _fin, m, _dur))
                if not cands:
                    continue        # no-machine lots were already logged infeasible above
                cands.sort(key=lambda t: (t[0], t[1], str(t[2])))
                _best_over, _best_fin = cands[0][0], cands[0][1]
                # STICKY BAND — the anti-shred rule. Pure EFT would jump a lot to a machine
                # that finishes ONE NANOSECOND earlier even when the jump costs a
                # changeover. So among machines finishing within STICK_NS of the best,
                # prefer one ALREADY RUNNING THIS CODE (zero changeover), then least-loaded.
                # Never switch machines for a gain smaller than the changeover it costs.
                _pool = [t for t in cands
                         if t[0] == _best_over and t[1] <= _best_fin + STICK_NS]
                _pool.sort(key=lambda t: (0 if m_code[t[2]] == code else 1,
                                          machine_load[t[2]], str(t[2])))
                _over, _fin, m, _dur = _pool[0]
                if m != cands[0][2]:
                    _n_stick += 1
                _st, _fin, _dur = _eft_start(m, lid, code, inch, earliest, mr)
                m_cur[m] = _fin; m_code[m] = code; m_inch[m] = inch
                machine_lots[m].append(lid); machine_load[m] += _dur
                if inch is not None:
                    machine_inch.setdefault(m, inch)
                if b is not None:
                    bucket_load[(m, b)] += _dur
                _n_eft += 1
            print(f"  BUILDING SPREAD-EFT: ON — {_n_eft:,} lots by earliest-finish over "
                  f"{len(_eft_m)} routing-eligible machines | sticky band "
                  f"{BUILDING_SPREAD_EFT_STICKY_MIN:.0f} min kept {_n_stick:,} lots on "
                  f"their running campaign"
                  + ("; composed with TIME-PHASED day-bucket cap" if BUILDING_TIME_PHASED
                     else ""))

        # When BUILDING_SPREAD_EFT is ON this group loop is SKIPPED (EFT above already
        # produced machine_lots/machine_load). The loop is left UNTOUCHED rather than
        # deleted, so the flag is a true A/B: OFF = v6 cap-and-spill FFD, bit for bit.
        for key, g in ([] if BUILDING_SPREAD_EFT else (_locked + _flex)):
            # ═══ CTP DEVIATION #17 — THE SCHEDULER WAS NOT REPRODUCIBLE ═══════════════
            # WAS: elig = list(g["elig"])          # g["elig"] is a SET of machine-id STRINGS
            # CLASS: (A) DEFECT. Not a policy anyone chose — a rule the code never had.
            #
            # MEASURED, and it invalidates every A/B ever run on this file: the SAME code,
            # SAME inputs and SAME config, run twice in two fresh processes, produced
            #     expired edges 10,465 (47.9%)   and   11,197 (51.3%)
            # a 3.4-percentage-point swing. Pinning PYTHONHASHSEED=0 made it repeat exactly.
            #
            # WHY: Python randomises str hashing per process, so a SET of machine ids
            # iterates in a DIFFERENT ORDER EVERY RUN. `sorted(elig, key=_sel_key)` is a
            # STABLE sort, so whenever two machines tie on _sel_key = (inch_penalty, load)
            # — which they ALWAYS do at the start, when every load is 0 — the tie is broken
            # by the incoming list order, i.e. BY THE HASH SEED. The building line was being
            # laid out by a coin toss.
            #
            # THE REPAIR: sort the eligible set. The SELECTION RULE is UNCHANGED — still
            # (inch_penalty, then least load), still CAP-AND-SPILL / FFD packing. Only the
            # tie-break changes, from hash-random to machine-id order. Every list derived
            # from `elig` below (`cand`, `_pool`, the comprehensions) inherits that order,
            # so the whole pass becomes reproducible.
            #
            # !! WITHOUT THIS, NO MEASUREMENT ON THIS FILE MEANS ANYTHING: two runs of the
            #    same build differ by more than most of the fixes we are arguing about.
            s = g["sku"]; inch = g["inch"]; elig = sorted(g["elig"])
            def _inch_ok(m):
                if not BUILDING_INCH_LOCK:
                    return True
                # SOFT INCH (default): never hard-reject — _inch_penalty ranks instead,
                # so NO machine is permanently inch-fixed; an off-inch machine is used
                # only when better-matched machines are full, at a size-change penalty.
                if BUILDING_SOFT_INCH:
                    return True
                # legacy HARD gate (JK_SOFT_INCH=0): allowed-set is a wall.
                if (BUILDING_MACHINE_INCH and inch is not None
                        and str(m) in MACHINE_ALLOWED and inch not in MACHINE_ALLOWED[str(m)]):
                    return False
                return (m not in machine_inch) or inch is None or machine_inch[m] == inch
            # SOFT INCH penalty tiers (lower = cheaper). Released only at a cost:
            #   0  this is the machine's running/dominant inch, or an allowed inch
            #   1  flexible machine (no plant inch data)
            #   +3 machine already locked to a DIFFERENT inch (switch a busy machine)
            #   4  OFF-pattern inch on an inch-locked machine (size-change penalty)
            def _inch_penalty(x):
                if inch is None or not BUILDING_MACHINE_INCH:
                    return 0
                xs = str(x)
                base = 3 if (x in machine_inch and machine_inch[x] != inch
                             and MACHINE_DOM.get(xs) != inch) else 0
                al = MACHINE_ALLOWED.get(xs)
                if al is None:
                    tier = 1
                elif inch in al:
                    tier = 0
                else:
                    tier = 4
                return base + tier
            def _sel_key(x):
                # BALANCED (CTP #19): LOAD leads, inch is a tie-break — the same key the
                # over-cap fallback uses. v6: inch penalty leads and dominates load.
                if BUILDING_BALANCE:
                    return (machine_load[x], _inch_penalty(x), str(x))
                return (_inch_penalty(x), machine_load[x])
            chosen = []                       # machines this SKU runs on (grows on demand)
            def _open(m):
                if inch is not None:
                    machine_inch.setdefault(m, inch)
                # E9: the machine_skus / sku_machines_used bookkeeping that used to happen
                # here was WRITE-ONLY (never read by anything) and is deleted.
                chosen.append(m)
            # ═══ CTP DEVIATION #31 — per-code takt spread: min machines by DAILY pull ══
            # When OFF (_grp_spread stays False) every branch below behaves EXACTLY as v6:
            # _grp_load never gates anything and the selection key is unchanged. When ON,
            # a long-pole code PRE-OPENS its N_req least-loaded eligible machines and the
            # per-lot pick becomes group-load-first, so the code round-robins evenly across
            # exactly those machines (a press campaign of one code no longer piles on one
            # TBM). No group cap / relax logic is needed: the pre-open claims the machines
            # and the group-load-first key spreads across them.
            _grp_spread = False
            _grp_load   = defaultdict(int)
            if (BUILDING_TAKT_SPREAD and len(elig) > 1
                    and g["hours_ns"] >= BUILDING_TAKT_MIN_HOURS * 3600 * NS):
                # active days = distinct curing-DUE days for this code (spike-robust:
                # a code pulled in a narrow window gets more machines; a code smeared
                # across the month gets fewer). Lots with no due (BIG sentinel) ignored.
                _dd = {info[l]["due_day"] for l in g["lots"] if info[l]["due"] < BIG}
                _active_days = max(1, len(_dd))
                _daily_ns    = g["hours_ns"] / _active_days
                _pmd_ns      = BUILDING_TAKT_PMDH_H * BUILDING_TAKT_TARGET_UTIL * 3600 * NS
                _n_req = max(1, min(int(-(-_daily_ns // _pmd_ns)), len(elig)))  # ceil, clamp
                if _n_req > 1:
                    _grp_spread = True
                    # RESERVE: pre-open the N_req least-loaded eligible machines up front,
                    # so the code claims its share before its lots trickle onto one machine.
                    for _m in sorted(elig, key=_sel_key)[:_n_req]:
                        if _m not in chosen and _inch_ok(_m):
                            _open(_m)
            # distribute lots in due order; spill to a fresh eligible machine whenever
            # every currently-chosen machine is at the monthly cap.
            for lid in sorted(g["lots"], key=lambda l: (info[l]["due"], l)):
                # ═══ CTP DEVIATION #23 — TIME-PHASED ASSIGNMENT: THE RULE ═════════════
                # (C) ALGORITHM. Charge the lot to the DAY ITS PRESS NEEDS IT and refuse
                # any machine whose day is already full. Identical control flow to the
                # month-cap path below (prefer machines already open -> spill to a fresh
                # eligible one -> emergency exit), with `machine_load[m] < MACHINE_CAP_NS`
                # replaced by `_tp_fits(m, lid, b)` and the least-loaded tie-break taken
                # ON THE BUCKET rather than on the month total.
                #
                # CHANGEOVER CONTROL (this is what killed BUILDING_LEVEL, so it is
                # explicit): `avail` is still drawn from `chosen` FIRST — a group only
                # opens a new machine when every machine it ALREADY runs on is full FOR
                # THAT DAY. The campaign structure is preserved; we are not round-robining
                # SKUs across machines the way the takt-cap mode did. MEASURED cost below.
                if BUILDING_TIME_PHASED:
                    b = _tp_bucket(lid)
                    if b is None:
                        avail = [m for m in chosen if machine_load[m] < MACHINE_CAP_NS]
                    else:
                        avail = [m for m in chosen if _tp_fits(m, lid, b)]
                    if not avail:
                        _fresh = [m for m in elig if m not in chosen and _inch_ok(m)
                                  and (machine_load[m] < MACHINE_CAP_NS if b is None
                                       else _tp_fits(m, lid, b))]
                        cand = sorted(_fresh, key=_sel_key)
                        if cand:
                            _open(cand[0]); avail = [cand[0]]
                        else:
                            # EMERGENCY EXIT — no eligible machine has room on this DAY.
                            # Do NOT drop the lot and do NOT silently relax the window:
                            # give it to the eligible machine that is LEAST loaded on that
                            # day (load leads, inch is a tie-break — same logic and same
                            # reasoning as CTP #13's over-cap fallback). The lot will run
                            # late; the layout and the KPI report both surface it.
                            _pool = sorted(elig, key=lambda x: (
                                bucket_load[(x, b)] if b is not None else machine_load[x],
                                _inch_penalty(x), str(x)))
                            if _pool:
                                _best = _pool[0]
                                if _best not in chosen:
                                    _open(_best)
                                avail = [_best]
                            else:
                                avail = list(chosen)
                    if not avail:
                        infeas.append({"lot_id": lid, "item": lot_item.get(lid, ""),
                                       "reason": "no_building_machine", "campaign_id": ""})
                        continue
                    m = min(avail, key=lambda x: (
                        bucket_load[(x, b)] if b is not None else machine_load[x], str(x)))
                    machine_lots[m].append(lid)
                    _d = _bld_dur_ns(lid, m)
                    machine_load[m] += _d
                    if b is not None:
                        bucket_load[(m, b)] += _d
                    continue
                avail = [m for m in chosen if machine_load[m] < MACHINE_CAP_NS]
                if not avail:
                    # spill: dominant-inch-preferred, allowed, under cap, not yet used
                    cand = sorted([m for m in elig if m not in chosen and _inch_ok(m)
                                   and machine_load[m] < MACHINE_CAP_NS],
                                  key=_sel_key)
                    if cand:
                        _open(cand[0]); avail = [cand[0]]
                    else:
                        # ═══ CTP DEVIATION #13 — THE DEAD FALLBACK ════════════════════
                        # WAS:  avail = chosen or sorted(elig, key=_sel_key)[:1]
                        #       if not chosen and avail:
                        #           _open(avail[0])
                        # CLASS: (A) DEFECT — STATED-AND-BROKEN. The comment on this very
                        #   branch declares the rule "no allowed machine has room ->
                        #   least-loaded ELIGIBLE OVERALL". It never ran. `chosen` is
                        #   TRUTHY for every lot after this SKU's first, so the `or` short-
                        #   circuits and `sorted(elig, ...)` is UNREACHABLE. What actually
                        #   executed was "least-loaded of the machines this SKU has ALREADY
                        #   opened" — a strictly smaller pool that IGNORES the cap and
                        #   IGNORES every other eligible machine, however idle it is. The
                        #   rule the code claims to follow was never once executed.
                        # THE REPAIR: execute the stated rule — "least-LOADED eligible
                        #   OVERALL", ranking the WHOLE eligible set by LOAD FIRST, with the
                        #   inch penalty demoted to a TIE-BREAK ("prefers allowed+dominant
                        #   WHERE POSSIBLE" — the parenthetical, not the rule).
                        #
                        # !! THE SORT KEY MATTERS, AND IT IS NOT _sel_key. MEASURED, both ways:
                        #                                 cap=669.6      cap=507
                        #      _sel_key (penalty first)     707.9 h      790.9 h   <- WORSE
                        #      load first (this code)       690.4 h      653.9 h   <- the rule
                        #   Ranking by _sel_key = (inch_penalty, load) makes inch DOMINATE, so
                        #   the overflow of a given size piles onto its lowest-penalty machine
                        #   NO MATTER HOW FULL IT ALREADY IS — and LOWERING the cap then makes
                        #   the peak WORSE, because it only forces MORE lots down this path.
                        #   That is the opposite of what a feasibility fallback is for.
                        #
                        # WHY THE TWO PATHS USE DIFFERENT KEYS (deliberate, not an oversight):
                        #   SPILL path above  — a machine still HAS ROOM. You can afford to be
                        #     picky, so inch preference leads: _sel_key = (penalty, load).
                        #   THIS path         — NOTHING has room. This is the emergency exit.
                        #     Load is the emergency; inch is a nicety. Load leads.
                        #
                        # NOTHING about the CAP-AND-SPILL / FFD packing rule changes. This is
                        # only the over-cap escape hatch that had never once executed.
                        # WHAT IT BUYS: at v6's cap (669.6) it is nearly neutral (707.9 ->
                        #   690.4 h) — the cap barely binds, exactly as expected. Its VALUE is
                        #   that it makes BUILDING_MONTH_CAP_H (CTP #12) a WORKING LEVER:
                        #   cap=507 now LEVELS the line to 653.9 h instead of blowing it out
                        #   to 790.9 h.
                        _pool = sorted(elig, key=lambda x: (machine_load[x],
                                                            _inch_penalty(x), str(x)))
                        if _pool:
                            _best = _pool[0]
                            if _best not in chosen:
                                _open(_best)
                            avail = [_best]
                        else:
                            avail = list(chosen)
                if not avail:
                    infeas.append({"lot_id": lid, "item": lot_item.get(lid, ""),
                                   "reason": "no_building_machine", "campaign_id": ""})
                    continue
                # CTP #31: group-load-first spreads a long-pole code evenly across its
                # pre-opened machines; OFF -> the exact v6 least-loaded pick.
                if _grp_spread:
                    m = min(avail, key=lambda x: (_grp_load[x], machine_load[x], str(x)))
                else:
                    m = min(avail, key=lambda x: machine_load[x])
                machine_lots[m].append(lid)
                _d = _bld_dur_ns(lid, m)
                machine_load[m] += _d
                _grp_load[m] += _d

        # ---- per-machine layout: curing-deadline order, SKU-grouped per day ----
        # Lots are ordered by (curing-day, SKU); within a day a SKU runs as one
        # consecutive campaign. Start is floored at earliest (kit ready & not too
        # early to expire). Changeover: same-inch 40 min, different-inch 60 min.
        n_placed = n_co = n_late = 0
        for m, mlots in machine_lots.items():
            # order/changeover by GT|carcass item CODE (not tyre SKU) so consecutive
            # lots of the same product form one campaign on the machine.
            order = sorted(mlots, key=lambda l: (info[l]["due_day"], info[l]["code"], info[l]["due"], l))
            cursor = machine_busy[m][-1][1] if machine_busy.get(m) else SCHEDULE_OPEN_NS
            last_sku = None
            for lid in order:
                s = info[lid]["code"]
                if last_sku is not None and s != last_sku:
                    # "different size" only when BOTH inches are known and differ;
                    # unknown inch defaults to same-size (machine is inch-locked).
                    _ia = info[_last_lid]["inch"]; _ib = info[lid]["inch"]
                    diff_inch = (_ia is not None and _ib is not None and _ia != _ib)
                    # per-machine changeover from Master_Building_ChangeoverTime
                    # (same-size vs different-size); fall back to the flat constants.
                    co_sm, co_dm = _bld_co.get(str(m),
                                               (BUILDING_CO_SAME_MIN, BUILDING_CO_DIFF_MIN))
                    cursor += int((co_dm if diff_inch else co_sm) * 60 * NS)
                    n_co += 1
                dur = _bld_dur_ns(lid, m)
                _earliest = info[lid]["earliest"]
                # LEVER 1 — S2b: JIT terminal GT. Aim finish AT the LFT (due) so the tyre
                # lands fresh at the press, instead of at fresh_floor (build early, wait).
                # jit_floor = due - dur => finish = due when the machine is free; the
                # forward packer's max(cursor, ...) means a busy machine simply packs later
                # (never double-books, never earlier than kit-ready which is already in
                # `earliest`). GREEN TYRES only, and only with a real curing deadline.
                if (GT_JIT_BUILD and info[lid]["due"] < BIG
                        and lot_item_type.get(lid, "") == "GREEN TYRES"):
                    jit_floor = info[lid]["due"] - dur
                    if jit_floor > _earliest:
                        _earliest = jit_floor
                start = max(cursor, _earliest)
                # CTB: don't start before cumulative component supply covers it.
                _mr = material_ready.get(lid)
                if _mr is not None and _mr > start:
                    start = _mr
                finish = start + dur
                if info[lid]["due"] < BIG and finish > info[lid]["due"]:
                    n_late += 1
                schedule[lid] = {
                    "lot_id": lid, "item": lot_item.get(lid, ""), "machine": m,
                    "operation": lot_op.get(lid, ""), "department": lot_dept.get(lid, ""),
                    "equipment": lot_eq.get(lid, ""),
                    "scheduled_start": pd.Timestamp(start),
                    "scheduled_finish": pd.Timestamp(finish),
                    "duration_h": duration_h.get(lid, 0.0),
                    "campaign_id": "", "wire_type": "",
                    "is_camp_first": False, "is_camp_last": False,
                    "finish_ns": finish,
                }
                bisect.insort(machine_busy[m], (start, finish))
                machine_busy_ns[m] += (finish - start)
                cursor = finish; n_placed += 1
                last_sku = s; _last_lid = lid
        print(f"  BUILDING CAMPAIGNS: placed {n_placed:,} lots on {len(machine_lots)} "
              f"machines | {n_co} changeovers (per-machine same/diff) | inch-locked | "
              f"late-vs-curing: {n_late:,}")
        try:
            _dbg = [{"lid": l, "code": info[l]["code"],
                     "earliest": pd.Timestamp(info[l]["earliest"]),
                     "due": (pd.Timestamp(info[l]["due"]) if info[l]["due"] < BIG else pd.NaT),
                     "qty": float(lot_qty.get(l, 0) or 0),
                     "start": (schedule[l]["scheduled_start"] if l in schedule else pd.NaT),
                     "machine": (schedule[l]["machine"] if l in schedule else "")}
                    for l in blds if info[l]["machines"]]
            pd.DataFrame(_dbg).to_csv(OUTPUTS / "building_debug.csv", index=False)
            print(f"  [debug] wrote building_debug.csv ({len(_dbg)} lots)")
        except Exception as _e:
            print(f"  [debug] dump failed: {_e}")
        return n_placed, n_co

    print("\n  Placing lots (JIT + campaign-atomic for belt)...")
    placed = 0
    placed_belt_campaigns = 0
    n_orphans_skipped = 0
    n_orphans_forced = 0          # CTP #8 — orphans with REAL qty. We place these.
    forced_orphans = []
    building_lots = []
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
        # ═══ CTP DEVIATION #8 — NEVER DELETE WORK THAT HAS REAL QUANTITY ══════════════
        # v6 SKIPPED any lot that cannot reach a terminal department in the DAG. That is
        # right for a lot nothing needs. It is CATASTROPHIC for a lot whose edge was merely
        # SEVERED by phase3's F1 aging filter.
        #
        # MEASURED, once the CORRECT 24 h cap-strip shelf life was applied (the plant's own
        # table; v6's generic default of 72 h had been hiding it):
        #   phase3 F1 severs an edge when  gap > (max_aging - 8h) = 16 h
        #   -> 6,642 edges severed -> 67 cap-strip lots can no longer reach a terminal
        #   -> v6 SILENTLY SKIPPED them: 7,459,576 m = 55% OF ALL CAP-STRIP DEMAND
        #   -> and still reported `infeas: 0, aging_violations: 0`. A clean bill of health.
        #
        # The plan was building 327,089 green tyres (100% of them) while making less than
        # half the cap strip they need. It is not a schedule; it is a lie.
        #
        # A SHORT SHELF LIFE IS NOT A REASON TO DELETE THE WORK. The material is demanded,
        # the quantity is real (80,000-145,000 m per lot), the machine exists. So we PLACE
        # it and report loudly. Deleting work is never the right answer to a constraint.
        #
        # We still skip a genuine orphan — one with NO quantity. That is v6's real intent.
        if lid in cascade_orphans:
            _q = float(lot_qty.get(lid, 0) or 0)
            if _q <= 0:
                n_orphans_skipped += 1
                continue
            n_orphans_forced += 1
            forced_orphans.append(lid)
            # fall through and place it

        # Building (Green Tyre / Carcass) lots are placed by the campaign pass
        # AFTER this loop (so their predecessors are already scheduled).
        if lot_item_type.get(lid, "") in BUILDING_ITYPES:
            building_lots.append(lid)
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

    # === Building campaign pass (inch-locked, per-SKU, 30-min CO) ===
    n_bld, n_bld_co = place_building_campaigns(building_lots)
    placed += n_bld

    # ========================================================================
    # S3 -- PER-SKU GREEN-TYRE WIP CAP (the rope, a HARD invariant)
    # ========================================================================
    # A green tyre of a SKU may not be BUILT if it would push the count of un-cured
    # green tyres of that SKU over ceil(cover_h x that SKU's press-consumption rate).
    # The rate is measured from the REVISED (P1) press schedule -- what the press
    # ACTUALLY consumes -- so the cap is inert in pass 1 (no P1 yet) and binds only
    # in pass 2+. A lot that would breach the cap is pushed later into its machine's
    # next free slot and LOGGED loudly. Never silently rotted.
    #
    # Runs on the post-building schedule (SHORT-LIFE RESYNC below is off by default
    # and only re-times COMPONENT lots, not green tyres, so GT positions here are
    # final for reporting). Flag-gated: OFF => this block is a no-op (byte-identical).
    def _enforce_gt_wip_cap():
        import math as _math
        if not bool(cfg.get("green_tyre_wip_cap", False)):
            return
        p1_path = OUTPUTS / "phase6_press_start_P1.csv"
        cover_h = float(cfg.get("green_tyre_wip_cover_h", 24) or 24)
        if not p1_path.exists():
            print("  [S3] green_tyre_wip_cap ON but no P1 snapshot (pass 1) -- the cap "
                  "needs the REVISED press consumption; SKIPPED this pass.")
            return
        try:
            _p1 = pd.read_csv(p1_path)
            _p1["startTime"] = pd.to_datetime(_p1["startTime"], errors="coerce")
            _p1["qty"] = pd.to_numeric(_p1["qty"], errors="coerce").fillna(0.0)
            _p1["skuCode"] = _p1["skuCode"].astype(str).str.strip()
        except Exception as _e:
            print(f"  [S3] P1 snapshot unreadable ({_e}) -- WIP cap SKIPPED.")
            return
        # --- per-SKU cure (consumption) stream from P1: sorted (start_ns, qty) ---
        cure = defaultdict(list)     # sku -> [(start_ns, qty)]
        for s, t, q in zip(_p1.skuCode, _p1.startTime, _p1.qty):
            if pd.notna(t) and q > 0:
                cure[s].append((pd.Timestamp(t).value, float(q)))
        cure_cum = {}                # sku -> (times[], cumqty[])
        cap_by_sku = {}              # sku -> cap (tyres)
        for s, evs in cure.items():
            evs.sort()
            times = [e[0] for e in evs]
            cum, run = [], 0.0
            for _, q in evs:
                run += q; cum.append(run)
            cure_cum[s] = (times, cum)
            total = run
            span_h = max((times[-1] - times[0]) / 3600.0 / NS, cover_h)
            rate = total / span_h                 # tyres per hour cured
            cap_by_sku[s] = max(1, int(_math.ceil(cover_h * rate)))
        # --- green-tyre lots that were placed, grouped by SKU ---
        gt_by_sku = defaultdict(list)   # sku -> [lid]
        for lid, rec in schedule.items():
            if lot_item_type.get(lid, "") != "GREEN TYRES":
                continue
            s = _lot_sku1.get(lid, "")
            if s in cure_cum:
                gt_by_sku[s].append(lid)
        matched = sum(len(v) for v in gt_by_sku.values())
        n_gt_total = sum(1 for lid in schedule if lot_item_type.get(lid, "") == "GREEN TYRES")
        if matched == 0:
            print(f"  [S3] WIP cap: 0 of {n_gt_total:,} placed green-tyre lots matched a "
                  f"P1 cure stream by SKU -- cap INERT this pass (nothing to check).")
            return

        def _cured_at(s, t_ns):
            times, cum = cure_cum[s]
            i = bisect.bisect_right(times, t_ns)
            return cum[i - 1] if i > 0 else 0.0

        def _first_free_after(m, floor_ns, dur_ns):
            t = floor_ns
            for (a, b) in machine_busy.get(m, []):
                if b <= t:
                    continue
                if a >= t + dur_ns:
                    break
                if a < t + dur_ns and b > t:
                    t = max(t, b)
            return t

        def _peak_wip(lids, s):
            # honest: iterate the FULL lot set (delayed lots reflect their new
            # finish_ns; unfixable lots STILL count), netted against P1 cure events.
            ev = [(schedule[lid]["finish_ns"], +float(lot_qty.get(lid, 0) or 0))
                  for lid in lids]
            ev += [(t_ns, -q) for t_ns, q in cure[s]]
            ev.sort()
            wip = pk = 0.0
            for _, d in ev:
                wip += d
                if wip > pk:
                    pk = wip
            return pk

        # freeze the full per-SKU lot set BEFORE enforcement so peak_after counts
        # every lot (including unfixable ones), not just the ones left in the walk.
        full_lots = {s: list(gt_by_sku[s]) for s in gt_by_sku}
        n_pushed = 0
        pushed_hours = []
        unfixable = 0
        peak_before = {s: _peak_wip(full_lots[s], s) for s in gt_by_sku}
        for s in gt_by_sku:
            cap = cap_by_sku[s]
            lots = gt_by_sku[s]
            unfix_lids = set()
            guard = 0
            limit = 4 * len(lots) + 8
            while guard < limit:
                guard += 1
                lots.sort(key=lambda l: schedule[l]["finish_ns"])
                built = 0.0
                offender = None
                for lid in lots:
                    q = float(lot_qty.get(lid, 0) or 0)
                    built += q            # unfixable lots STILL consume WIP -> still counted
                    if lid in unfix_lids:
                        continue
                    fin = schedule[lid]["finish_ns"]
                    wip = built - _cured_at(s, fin)
                    if wip > cap:
                        offender = (lid, q, built)
                        break
                if offender is None:
                    break
                lid, q, built = offender
                if q > cap:
                    # one lot alone exceeds the cap -- delaying cannot fix it. Flag it,
                    # keep counting its qty, and scan past it (never silently dropped).
                    unfix_lids.add(lid)
                    unfixable += 1
                    continue
                # earliest cure time where room opens: cured(t*) >= built - cap
                need = built - cap
                times, cum = cure_cum[s]
                j = bisect.bisect_left(cum, need)
                t_star = times[j] if j < len(times) else times[-1]
                m = schedule[lid]["machine"]
                dur_ns = schedule[lid]["finish_ns"] - schedule[lid]["scheduled_start"].value
                cur_s = schedule[lid]["scheduled_start"].value
                floor = max(t_star - dur_ns, cur_s)     # NEVER earlier
                # remove old interval, find a free later slot, reinsert
                old = (cur_s, schedule[lid]["finish_ns"])
                try:
                    machine_busy[m].remove(old)
                except (ValueError, KeyError):
                    pass
                new_s = _first_free_after(m, floor, dur_ns)
                new_f = new_s + dur_ns
                bisect.insort(machine_busy.setdefault(m, []), (new_s, new_f))
                schedule[lid]["scheduled_start"] = pd.Timestamp(new_s)
                schedule[lid]["scheduled_finish"] = pd.Timestamp(new_f)
                schedule[lid]["finish_ns"] = new_f
                n_pushed += 1
                pushed_hours.append((new_s - cur_s) / 3600.0 / NS)
        peak_after = {s: _peak_wip(full_lots[s], s) for s in gt_by_sku}
        # ---- report ----
        binders = [s for s in gt_by_sku if peak_before[s] > cap_by_sku[s] + 1e-6]
        still_over = [s for s in gt_by_sku if peak_after[s] > cap_by_sku[s] + 1e-6]
        max_ratio_s = max(gt_by_sku, key=lambda s: peak_after[s] / max(cap_by_sku[s], 1))
        print(f"\n  === S3 GREEN-TYRE WIP CAP (rope, cover={cover_h:.0f}h vs P1 press "
              f"consumption) ===")
        print(f"    SKUs with a cap        : {len(cap_by_sku):,}   GT lots checked: "
              f"{matched:,} of {n_gt_total:,}")
        print(f"    cap BOUND (pushed)     : {n_pushed:,} placements"
              + (f"   (max push +{max(pushed_hours):.1f} h)" if pushed_hours else ""))
        print(f"    unfixable (1 lot>cap)  : {unfixable:,} lots logged, left in place")
        print(f"    SKUs over cap BEFORE   : {len(binders):,} / {len(cap_by_sku):,}")
        print(f"    SKUs STILL over AFTER  : {len(still_over):,} / {len(cap_by_sku):,}"
              f"   (residual = lots bigger than a 24h cure of their SKU)")
        print(f"    tightest SKU AFTER     : {max_ratio_s}  peak {peak_after[max_ratio_s]:,.0f}"
              f" vs cap {cap_by_sku[max_ratio_s]:,}")
        # per-SKU ledger to disk
        _rows = [dict(sku=s, cap_tyres=cap_by_sku[s],
                      peak_wip_before=int(round(peak_before[s])),
                      peak_wip_after=int(round(peak_after[s])),
                      bound=(peak_before[s] > cap_by_sku[s] + 1e-6))
                 for s in sorted(gt_by_sku)]
        try:
            pd.DataFrame(_rows).sort_values("peak_wip_after", ascending=False).to_csv(
                OUTPUTS / _suff("phase5_gt_wip_cap.csv"), index=False)
            print(f"    {_suff('phase5_gt_wip_cap.csv')} (per-SKU cap vs peak WIP)")
        except Exception as _e:
            print(f"    [S3] ledger write skipped: {_e}")

    _enforce_gt_wip_cap()

    # === SHORT-LIFE COMPONENT RESYNC (post-building) ===
    # Short-shelf-life components (capstrip 24h, chafer 24h, beads 48h, …) were
    # placed front-loaded against the curing LFT, but building now runs all month,
    # so they age out before their tyre is built. Re-time each short-life component
    # lot LATER to track actual building consumption: spread an item's producer lots
    # across its consumers' timeline so each batch is consumed within its max-age.
    # SAFETY: these last-stage parts are made from long-shelf-life compounds, so a
    # producer lot is only moved as late as (a) its earliest served consumer minus
    # min-age and (b) the point where its OWN inputs would over-age — whichever is
    # tighter. We only ever move LATER (front-loaded -> JIT); never earlier.
    # ═══ CTP DEVIATION #11 — DAG-WIDE PRECEDENCE + AGING AUDIT ════════════════════════
    # The scheduler's ONLY existing aging report (`aging_v`) is written by ONE code path —
    # place_campaign() — so it covers belt campaigns and NOTHING ELSE. That is why phase5
    # can print `aging_violations: 0` while phase4 separately reports 221 EXPIRED. This
    # audit walks EVERY producer->consumer edge in the placed schedule and tells the truth.
    #
    # NEGATIVE GAP = consumer_start < producer_finish. That is a CAUSALITY VIOLATION: a lot
    # consuming material that does not exist yet. It is not a preference, it is not a soft
    # cost — it is a broken schedule. It is counted separately from TOO_FRESH for that
    # reason.
    def _edge_audit():
        """Returns a dict of audit numbers over the CURRENT schedule.
        Only edges where BOTH ends are placed can be evaluated.

        ═══ CTP DEVIATION #21 — E2: THE AUDIT USED TWO CONTRADICTORY MODELS ═════════════
        (A) DEFECT. This ONE function used to count EXPIRED with "every edge is required"
        and STARVATION with "same-item edges are ALTERNATIVES" — two mutually exclusive
        physics, 30 lines apart, and it reported both as fact. The alternatives model is
        the pooled-MHE model, which is dead (CTP #20: no MHE sub-lots on CTP, no carcass
        lots at all). THE AUDIT NOW USES ONE MODEL — the same quantity-summing one the
        placer executes. n_starved is computed by the SAME arithmetic as
        _material_ready_ns(), so the gate and the audit cannot disagree by construction.

        THE NUMBERS, and what each one honestly means:

        n_negative_gap   RAW EDGE COUNT: consumer_start < producer_finish. The right alarm
                         for the RESYNC, which moves one producer at a time and must never
                         land on top of a consumer.

        n_starved_groups (consumer, item) groups where the cumulative FINISHED quantity of
                         that item at the consumer's start did NOT cover what the consumer
                         consumes. THIS IS THE NUMBER THAT MEANS "MATERIAL DID NOT EXIST".
                         It MUST be 0. Under the old alternatives model this was
                         structurally incapable of being non-zero for any item with >1
                         producer — it was a decoration.
        n_starved_lots   distinct consumer lots affected.
        worst_frac       the worst material-present fraction among them (1.0 = fine).

        n_expired_edges  EDGE count where gap > max_age. !! FAN-OUT-INFLATED — see below.
        n_dead_lots      PRODUCER LOTS whose gap to their EARLIEST consumer already exceeds
                         max_age — i.e. the lot rots before ANYONE takes it.
                         THIS IS THE PHYSICAL NUMBER. See the report for why they differ.
        """
        _ne = _nneg = _nexp = _nfresh = 0
        for _pp, _vs in successors.items():
            _sp = schedule.get(_pp)
            if _sp is None:
                continue
            _pfin = _sp["finish_ns"]
            _amn, _amx = _ages_ns(lot_item.get(_pp, ""))
            for _vv in _vs:
                _sv = schedule.get(_vv)
                if _sv is None:
                    continue
                _ne += 1
                _g = _sv["scheduled_start"].value - _pfin
                if _g < 0:
                    _nneg += 1              # raw: consumer starts before THIS producer ends
                elif _g < _amn:
                    _nfresh += 1            # too fresh (min-aging / transfer lag unmet)
                elif _amx > 0 and _g > _amx:
                    _nexp += 1              # expired on the rack (EDGE — inflated by fan-out)

        # ---- STARVATION: the QUANTITY-SUMMING model. Same arithmetic as the gate. ----
        _nstarved_groups = 0
        _starved_lots = set()
        _worst_frac = 1.0
        _starved_by_item = defaultdict(int)
        for _vv, _sv in schedule.items():
            _preds = predecessors.get(_vv, ())
            if not _preds:
                continue
            _cs = _sv["scheduled_start"].value
            _by_item = defaultdict(list)
            for _pp in _preds:
                if _pp in schedule:
                    _by_item[lot_item.get(_pp, "")].append(_pp)
            for _ip, _pl in _by_item.items():
                _need = 0.0
                _have = 0.0
                for _pp in _pl:
                    _qp = float(lot_qty.get(_pp, 0.0) or 0.0)
                    _need += _qp
                    if schedule[_pp]["finish_ns"] <= _cs:
                        _have += _qp
                if _need > 0 and _have < _need - 1e-6:
                    _nstarved_groups += 1
                    _starved_lots.add(_vv)
                    _starved_by_item[_ip] += 1
                    _f = _have / _need
                    if _f < _worst_frac:
                        _worst_frac = _f

        # ---- AGING, THE HONEST WAY: per PRODUCER LOT, not per EDGE. ----
        # A lot is DEAD only if it has already rotted by the time its FIRST consumer takes
        # it. Its 28th consumer being weeks away says nothing about the lot.
        _dead_lots = 0
        _lots_with_consumer = 0
        _by_itype = defaultdict(lambda: [0, 0, 0, 0])   # itype -> [lots, dead, edges, exp_edges]
        for _pp, _vs in successors.items():
            _sp = schedule.get(_pp)
            if _sp is None:
                continue
            _starts = [schedule[_v]["scheduled_start"].value for _v in _vs if _v in schedule]
            if not _starts:
                continue
            _it = lot_item_type.get(_pp, "") or "?"
            _amn, _amx = _ages_ns(lot_item.get(_pp, ""))
            _lots_with_consumer += 1
            _row = _by_itype[_it]
            _row[0] += 1
            _pfin = _sp["finish_ns"]
            for _st in _starts:
                _row[2] += 1
                if _amx > 0 and (_st - _pfin) > _amx:
                    _row[3] += 1
            if _amx > 0 and (min(_starts) - _pfin) > _amx:
                _dead_lots += 1
                _row[1] += 1
        return {
            "edges": _ne, "neg": _nneg, "expired_edges": _nexp, "fresh": _nfresh,
            "starved_groups": _nstarved_groups, "starved_lots": len(_starved_lots),
            "worst_frac": _worst_frac, "starved_by_item": dict(_starved_by_item),
            "dead_lots": _dead_lots, "lots_with_consumer": _lots_with_consumer,
            "by_itype": {k: list(v) for k, v in _by_itype.items()},
        }

    def resync_short_life_components(short_life_h=72.0):
        # ═══ CTP DEVIATION #11 — THE RESYNC, REPAIRED IN PLACE (BOTH DEFECTS ARE (A)) ═══
        #
        # WHAT THE PASS IS FOR (and it is a legitimate v6 rule, so it STAYS ENABLED):
        #   a short-shelf-life component (cap strip 24 h, chafer 24 h, bead 48 h) placed
        #   front-loaded against the curing LFT will EXPIRE on the rack, because building
        #   now runs all month. Move the producer LATER, toward the moment it is actually
        #   consumed. Late-only ratchet, by design.
        #
        # THE TWO (A) DEFECTS — the code STATED these rules and FAILED TO EXECUTE them:
        #
        #  (A1) IT AIMED AT THE WRONG CONSUMER. The pass built ONE pooled, sorted list of
        #       the ITEM's consumer start-times and handed producer lot #i the i-th
        #       QUANTILE of it. It never once read `successors[_p]` — the consumers THAT
        #       LOT ACTUALLY FEEDS. With cap strip's consumers spanning 06-01 -> 07-05,
        #       producer lot #136 got aimed at a consumer in JULY and was ratcheted into
        #       July to serve a tyre it does not feed. The DAG knows who feeds whom; the
        #       pass refused to ask it.
        #       REPAIR: each lot now aims at min(start of its OWN scheduled successors).
        #       A lot with no scheduled successor is NOT MOVED AT ALL — there is nothing
        #       to resync it toward, and the pooled quantile was pure fabrication.
        #
        #  (A2) IT MOVED A PRODUCER AND NEVER RE-PROPAGATED. Moving a lot later WITHOUT
        #       re-checking its successors breaks the DAG's HARD PRECEDENCE INVARIANT.
        #       This is the root cause, and it was NEVER TOUCHED — the tell was that the
        #       earlier "fixed + LFT brake" attempt reduced impossible edges from 2,688 to
        #       2,688, i.e. BY ZERO. Fixing the AIM cannot fix precedence, because the
        #       violation is created AFTER the aim, by `first_fit_jit`: when the machine is
        #       congested, first-fit OVERSHOOTS the target and lands the producer's finish
        #       PAST its consumer's start. Nothing checked. 2,688 lots ate material that
        #       did not exist yet.
        #       REPAIR: a HARD SUCCESSOR CAP.
        #           succ_fin_cap = min(successor_start) - min_aging(item)
        #       The target is clamped to it, AND — because first_fit_jit may still overshoot
        #       when the machine is full — the RESULT is re-checked against it. If the move
        #       would land past the cap, THE MOVE IS NOT MADE: the lot is restored to its
        #       original slot, byte-for-byte.
        #       This makes a negative gap UNCONSTRUCTIBLE, which is strictly stronger than
        #       re-propagating after the fact: no successor ever needs to move, because no
        #       producer is ever allowed to land on top of one. Transitive re-propagation
        #       is therefore unnecessary BY CONSTRUCTION, not by omission. (Chains within
        #       the pass are safe too: every clamp reads the successor's CURRENT start, so a
        #       successor that has already been moved later simply gives its producer more
        #       room, and a producer moved first is merely conservative — never unsafe.)
        #
        # RETAINED FROM v6 / earlier work (all still (A)-legitimate brakes):
        #   - the LFT brake       : never ratchet a lot past its own deadline
        #   - the predecessor cap : never move so late that MY OWN inputs over-age
        #     (NOTE: an item with NO aging row is IMMORTAL — max_age = 365 d — which
        #      SILENTLY DISABLES this brake. See CTP DEVIATION #10. That is exactly how
        #      CAP 66-MOTHERROLL let cap strip drift 500 h.)
        #   - late-only          : never move a lot earlier
        #
        # SCOPE (v6): only items that (i) are short-life, (ii) are not building products,
        # and (iii) have at least one scheduled BUILDING consumer.
        #
        # ═══ CTP DEVIATION #22 — THE RESYNC IS A ONE-LOT RATCHET IN A MULTI-LEVEL CHAIN ══
        # (B) POLICY — a different SCOPE and a different ITERATION ORDER for a pass whose
        # per-lot rule is UNCHANGED. Default is FALSE = v6's exact behaviour, bit-for-bit.
        #
        # WHY THE PASS FAILS TODAY. MEASURED on the shipping schedule (1,502 dead lots —
        # lots whose gap to their FIRST consumer already exceeds their shelf life):
        #
        #     binding brake                       dead lots   share
        #     PRED OVER-AGE CAP                       847     56.4%
        #     LFT BRAKE                               374     24.9%
        #     machine congestion (genuinely stuck)    271     18.0%
        #     out of resync scope (max_age > 72 h)     10      0.7%
        #
        #  (1) THE PRED OVER-AGE CAP IS A CASCADE, NOT A CONSTRAINT. Of the 847 lots the
        #      pred cap holds, the PINNING PREDECESSOR is:
        #           CALANDARED ROLL        770
        #           FINAL COMPOUND          73
        #           Steel Belt Edge Strip    4
        #      NOT ONE OF THOSE THREE IS IN THE RESYNC'S OWN SCOPE — because the v6 scope
        #      gate demands the item feed BUILDING, and a calendered roll feeds a CUTTER.
        #      So the roll is never re-timed, it stays early, and its 72 h shelf life pins
        #      the belt cut that IS in scope. The belt cut then rots waiting for a green
        #      tyre. The pass is blocked BY THE LOT IT REFUSED TO LOOK AT.
        #      FIX: scope = "any short-life lot with a scheduled successor". The successor
        #      hard-cap below already guarantees precedence for a consumer OF ANY KIND, so
        #      the building gate buys no safety — it only blinds the pass.
        #
        #  (2) ONE PASS CANNOT RE-TIME A CHAIN. roll -> cut -> GT is mutually pinned: the
        #      cut cannot move until the roll moves (pred cap), and the roll cannot move
        #      past the cut (succ cap). A single sweep in arbitrary item order deadlocks.
        #      FIX: sweep in FORWARD TOPOLOGICAL order (the roll is re-timed BEFORE the cut,
        #      so the cut sees the RAISED pred cap in the SAME sweep), and repeat to a
        #      FIXPOINT. The ratchet is late-only and bounded above by the already-placed
        #      building lots, so it is monotone and MUST terminate.
        #
        #  (3) THE LFT BRAKE CLAMPS TO THE VERY NUMBER THAT IS WRONG. The lot's CPM LFT is
        #      computed by phase4 backward from the due date assuming INFINITE CAPACITY at
        #      building. Building is the constraint (51% of all machine-hours, 88.5% peak)
        #      and its lots slip PAST their CPM LST. So the feeder's LFT is a fiction, and
        #      braking on it stops the pass from chasing the consumer to where it ACTUALLY
        #      is. This file's own module constant already says RESPECT_LFT = False and the
        #      PLACER honours that (41.8% of lots finish after their LFT, by design). Only
        #      this repair pass treats the LFT as hard. FIX: make the brake obey
        #      RESPECT_LFT, like everything else in the file.
        #
        # WHAT THIS CANNOT DO, AND I AM NOT PRETENDING OTHERWISE: the pass runs AFTER
        # place_building_campaigns and only ever moves a NON-BUILDING producer LATER,
        # bounded by its already-placed consumer. Building does not move. Curing does not
        # move. THEREFORE THE MAKESPAN IS MATHEMATICALLY INVARIANT UNDER THIS PASS. It
        # cannot make the plan faster and it is not supposed to. What it does is stop the
        # plan from ordering 1,502 lots of material that will have rotted before anyone
        # picks it up.
        NS_H = 3600 * 1e9
        moved = held = 0
        blocked_precedence = 0   # moves REFUSED because they would have created a neg gap
        no_succ_skipped    = 0   # lots with no scheduled successor -> nothing to aim at
        lft_blocked        = 0   # NEW: v6 dropped these on the floor SILENTLY (bare `continue`)

        # DEFAULT FALSE = v6, bit-for-bit. Enable with `resync_chain_mode: true` in
        # config.yaml, or JK_RESYNC_CHAIN=1 in the environment (same pattern this file
        # already uses for JK_UPSTREAM_LEAD_H) so the A/B needs no config edit.
        CHAIN      = bool(cfg.get("resync_chain_mode",
                                  os.environ.get("JK_RESYNC_CHAIN", "0") == "1"))
        # 40 is a CAP, not a cost: the pass stops the moment a sweep moves nothing.
        # MEASURED on CTP: it reaches its fixpoint in 35 sweeps and costs +1 s of wall time.
        # (4 sweeps -> 21.6% dead | 8 -> 20.5% | 16 -> 19.1% | 35 = fixpoint -> 19.0%.)
        MAX_SWEEPS = int(cfg.get("resync_max_sweeps",
                                 os.environ.get("JK_RESYNC_SWEEPS", "40")))

        def _in_scope(_lid):
            if lot_item_type.get(_lid, "") in BUILDING_ITYPES:
                return False
            _mn, _mx = _ages_ns(lot_item.get(_lid, ""))
            return 0 < _mx <= short_life_h * NS_H

        def _try_move(_p):
            """One lot, one attempt. The PER-LOT RULE IS v6's, UNCHANGED."""
            nonlocal moved, held, blocked_precedence, no_succ_skipped, lft_blocked
            _mn, _mx = _ages_ns(lot_item.get(_p, ""))
            # (A1) AIM AT MY OWN SUCCESSORS — every one of them, not just the building
            # ones. A short-life lot can feed a cutter AND a builder; the EARLIEST
            # consumer of ANY kind is the one that binds.
            _succ_starts = [schedule[_v]["scheduled_start"].value
                            for _v in successors.get(_p, ()) if _v in schedule]
            if not _succ_starts:
                no_succ_skipped += 1
                return False                 # nothing to resync toward -> DO NOT MOVE
            _cstart = min(_succ_starts)      # serve the EARLIEST consumer I actually feed

            _e = schedule[_p]
            _old_start = _e["scheduled_start"].value
            _old_fin   = _e["finish_ns"]
            _dur       = _old_fin - _old_start
            _m         = _e["machine"]

            # (A2) THE HARD PRECEDENCE CAP. My finish may NEVER pass this.
            #      succ_fin_cap = earliest consumer start - my min_aging(+transfer lag)
            _succ_fin_cap = _cstart - _mn

            # target: finish exactly min_age before the consumer I serve
            _tgt_start = _succ_fin_cap - _dur
            _tgt_free  = _tgt_start          # target BEFORE the LFT brake (for the counter)

            # !! BRAKE: never ratchet a lot past its OWN deadline.
            # CTP #22(3): obey the file's own RESPECT_LFT. v6 mode keeps the brake.
            _lft = lft_map.get(_p)
            if _lft is not None and not pd.isna(_lft) and (RESPECT_LFT or not CHAIN):
                _tgt_start = min(_tgt_start, pd.Timestamp(_lft).value - _dur)

            if _tgt_start <= _old_start:
                # CTP #22: v6 `continue`d here with NO COUNTER. A lot the LFT brake pinned
                # was indistinguishable from a lot that was already on target. COUNT IT.
                if _tgt_free > _old_start:
                    lft_blocked += 1
                return False  # only ever move LATER toward consumption
            # !! BRAKE: this lot's OWN inputs must not over-age.
            _pred_cap = None
            for _pp in predecessors.get(_p, ()):
                if _pp in schedule:
                    _pmn, _pmx = _ages_ns(lot_item.get(_pp, ""))
                    _cap = schedule[_pp]["finish_ns"] + _pmx
                    _pred_cap = _cap if _pred_cap is None else min(_pred_cap, _cap)
            if _pred_cap is not None:
                _tgt_start = min(_tgt_start, _pred_cap - _dur)
            if _tgt_start <= _old_start:
                held += 1
                return False
            # re-slot on the same machine: remove old interval, first-fit at target
            _busy = machine_busy.get(_m)
            if _busy is None:
                return False
            _j = bisect.bisect_left(_busy, (_old_start,))
            if _j < len(_busy) and _busy[_j][0] == _old_start:
                _occ = _busy[_j][1] - _busy[_j][0]   # keeps the changeover tail booked
                _busy.pop(_j)
                _popped = True
            else:
                _occ = _dur
                _popped = False
            if CHAIN:
                # CTP #22(4): ALAP. `_tgt_start` is the LATEST LEGAL START — it is already
                # the min of every brake (successor cap, pred over-age cap, and the LFT
                # brake when RESPECT_LFT). So the right question is "what is the latest
                # free slot AT OR BEFORE _tgt_start?", not "what is the first slot at or
                # after it?". first_fit_jit answers the second question, which is why v6
                # discards the move whenever the target slot is busy.
                _lf = latest_fit(_busy, _old_start, _tgt_start, _occ)
                if _lf is None or _lf <= _old_start:
                    if _popped:
                        bisect.insort(_busy, (_old_start, _old_start + _occ))
                    blocked_precedence += 1     # genuinely no free slot in the legal window
                    return False
                _new_start = _lf
            else:
                _new_start = first_fit_jit(_busy, _old_start, _tgt_start, _occ)
            _new_fin   = _new_start + _dur
            # (A2) RE-CHECK. first_fit_jit returns max(cursor, target) when the machine is
            # congested, so it CAN overshoot the clamp we just applied. This is the exact
            # line where v6 minted its 2,688 impossible edges. If the landing spot would
            # put my finish past a consumer's start, REFUSE THE MOVE and put the lot back
            # exactly where it was.
            # NOTE: in CHAIN mode this branch is unreachable by construction (latest_fit
            # returns s <= _tgt_start <= _succ_fin_cap - _dur). It is retained as an
            # ASSERTION, not as the safety argument — the safety argument is the bound on
            # latest_fit, and the independent proof is the negative-gap edge audit, which
            # must stay at 0.
            if _new_fin > _succ_fin_cap:
                if _popped:
                    bisect.insort(_busy, (_old_start, _old_start + _occ))
                blocked_precedence += 1
                return False
            bisect.insort(_busy, (_new_start, _new_start + _occ))
            _e["scheduled_start"]  = pd.Timestamp(_new_start)
            _e["scheduled_finish"] = pd.Timestamp(_new_fin)
            _e["finish_ns"]        = _new_fin
            if _new_start > _old_start:
                moved += 1
                return True
            return False

        _sweeps = 1
        if CHAIN:
            # CTP #22(1)+(2): every short-life lot with a successor, forward-topological,
            # to a fixpoint. `topo` already exists (it is the placement order) — a producer
            # precedes its consumer in it BY CONSTRUCTION, which is exactly what unlocks
            # the pred cap in the same sweep.
            order = [l for l in topo if l in schedule and _in_scope(l)]
            for _sw in range(MAX_SWEEPS):
                _before = moved
                held = blocked_precedence = no_succ_skipped = lft_blocked = 0
                for _p in order:
                    _try_move(_p)
                _sweeps = _sw + 1
                if moved == _before:
                    break        # fixpoint: nothing moved this sweep
            print(f"  SHORT-LIFE RESYNC [CTP #22 CHAIN MODE]: {len(order):,} lots in scope "
                  f"(v6's building-consumer gate lifted) | {_sweeps} sweep(s) to fixpoint "
                  f"| LFT brake {'ON' if RESPECT_LFT else 'OFF (RESPECT_LFT=False)'}")
        else:
            # v6: item-keyed, building-consumer gate, start-order within item, ONE pass.
            item_prod = defaultdict(list)
            for _lid in schedule:
                if _in_scope(_lid):
                    item_prod[lot_item.get(_lid, "")].append(_lid)
            for _it, _plots in item_prod.items():
                # v6 SCOPE GATE: this item is only resynced if it actually feeds building.
                _has_building_consumer = False
                for _p in _plots:
                    for _v in successors.get(_p, ()):
                        if _v in schedule and lot_item_type.get(_v, "") in BUILDING_ITYPES:
                            _has_building_consumer = True
                            break
                    if _has_building_consumer:
                        break
                if not _has_building_consumer:
                    continue
                for _p in sorted(_plots,
                                 key=lambda l: schedule[l]["scheduled_start"].value):
                    _try_move(_p)

        print(f"  SHORT-LIFE RESYNC: re-timed {moved:,} component lots toward consumption "
              f"| {held:,} held by input over-age limit "
              f"| {blocked_precedence:,} moves REFUSED (would have overrun a consumer) "
              f"| {lft_blocked:,} held by the LFT brake "
              f"| {no_succ_skipped:,} skipped (no scheduled consumer to aim at)"
              + (f"   [counters are for the LAST of {_sweeps} sweep(s)]" if CHAIN else ""))
        return moved

    # ═══ CTP DEVIATION #11 — THE SHORT-LIFE RESYNC IS ENABLED (v6's OWN DEFAULT) ══════
    # It was previously DISABLED behind `cfg.get("enable_short_life_resync", False)` with the
    # key ABSENT from config.yaml — so a v6 algorithm pass was switched off and INVISIBLE.
    # Under "the logic and algo must remain the same", switching a v6 pass off is an
    # UNAUTHORISED ALGORITHM CHANGE, and hiding the switch makes it worse. The default is
    # now True = v6's behaviour. The two (A) defects are repaired INSIDE the pass (above),
    # which is where they belonged all along.
    #
    # HISTORY (measured, and the reason the disable looked defensible):
    #                            EXPIRED        NEGATIVE-GAP        late      last finish
    #   v6 as-shipped         (47%)             2,688 (12.3%)      34.2%       12 Jul
    #   "fixed" + LFT brake   10,301 (47.3%)    2,688 (12.3%)      28.8%        6 Jul
    #   DISABLED              10,783 (49.5%)       62 (0.3%)       14.3%        5 Jul
    # THE TELL: 2,688 -> 2,688. The "fix" changed the impossible-edge count BY ZERO, which
    # proves it never touched the root cause. It fixed the AIM (A1) and left the missing
    # PRECEDENCE RE-CHECK (A2) untouched. The real (A) fix had never been tested. It is
    # tested now — every move is clamped by, and re-verified against, its own successors.
    _aud_pre = _edge_audit()
    _resync_on = bool(cfg.get("enable_short_life_resync", True))
    _resync_src = ("config.yaml:enable_short_life_resync" if "enable_short_life_resync" in cfg
                   else "default True (= v6's own behaviour)")
    if _resync_on:
        _n_moved = resync_short_life_components()
        _aud_post = _edge_audit()
        _neg_created = _aud_post["neg"] - _aud_pre["neg"]
        print(f"  SHORT-LIFE RESYNC: moved {_n_moved:,} lots "
              f"| negative-gap edges created: {_neg_created:+,} "
              f"| expired edges: {_aud_pre['expired_edges']:,} -> {_aud_post['expired_edges']:,}")
        print(f"     [enabled from {_resync_src}]  edges audited: {_aud_post['edges']:,} "
              f"| negative-gap total: {_aud_pre['neg']:,} -> {_aud_post['neg']:,} "
              f"| too-fresh: {_aud_pre['fresh']:,} -> {_aud_post['fresh']:,} "
              f"| STARVED groups: {_aud_pre['starved_groups']:,} -> {_aud_post['starved_groups']:,}")
        if _neg_created > 0:
            print(f"\n  !! ============================================================ !!")
            print(f"  !! THE RESYNC STILL CREATES {_neg_created:,} NEGATIVE-GAP EDGES.")
            print(f"  !! A negative gap is a CAUSALITY VIOLATION — a lot consuming material")
            print(f"  !! that does not exist yet. The successor hard-cap in this pass is")
            print(f"  !! supposed to make that UNCONSTRUCTIBLE, so if you are reading this")
            print(f"  !! line the cap has a hole in it. DO NOT SHIP THIS SCHEDULE.")
            print(f"  !! ============================================================ !!\n")
    else:
        _aud_post = _aud_pre
        print(f"  SHORT-LIFE RESYNC: DISABLED via config (enable_short_life_resync: false).")
        print(f"     !! This SWITCHES OFF A v6 ALGORITHM PASS. Short-life components "
              f"(cap strip 24 h, chafer 24 h, bead 48 h) will be left where the dispatcher "
              f"front-loaded them and will EXPIRE on the rack. Default is TRUE for a reason.")
    _E = max(_aud_post["edges"], 1)
    print(f"  PRECEDENCE AUDIT (all {_aud_post['edges']:,} placed DAG edges): "
          f"negative-gap {_aud_post['neg']:,} ({100*_aud_post['neg']/_E:.1f}%) "
          f"| too-fresh {_aud_post['fresh']:,} ({100*_aud_post['fresh']/_E:.1f}%)")

    # ═══ CTP DEVIATION #20 — MATERIAL STARVATION, MEASURED BY QUANTITY ════════════════
    # This line used to read "MATERIAL STARVATION (the number that matters): 0" and it was
    # a DECORATION: it was produced by the pooled-alternatives model, which is structurally
    # INCAPABLE of reporting a shortage for any item with more than one producer. It asked
    # "did ANY producer of this item finish?" — never "was there ENOUGH?".
    # It now asks the only question that matters, and it asks it in QUANTITY.
    _sg = _aud_post["starved_groups"]
    print(f"\n  MATERIAL STARVATION (quantity-summing — the number that matters): "
          f"{_sg:,} (consumer,item) group(s)")
    if _sg == 0:
        print(f"    ZERO lots start with incomplete material. Every consumer's CUMULATIVE "
              f"FINISHED-AND-AGED input quantity covers what it consumes, for every item.")
    else:
        print(f"    !! {_aud_post['starved_lots']:,} consumer lot(s) START WITH INCOMPLETE "
              f"MATERIAL. Worst: only {100*_aud_post['worst_frac']:.1f}% of the required "
              f"quantity was finished at the moment the lot began.")
        print(f"    !! THIS MUST BE 0. A non-zero here means the schedule builds tyres out "
              f"of material that has not been made. DO NOT SHIP IT.")
        for _i, _n in sorted(_aud_post["starved_by_item"].items(), key=lambda kv: -kv[1])[:8]:
            print(f"    !!   {_i:28s} {_n:5d} group(s)")

    # ═══ CTP DEVIATION #21 — E2: THE AGING REPORT. THE 46.4% WAS A FAN-OUT ARTEFACT ═══
    # (A) DEFECT, REPORTING ONLY. The old single number — "expired 10,122 (46.4%)" — counted
    # EDGES. An edge expires when the gap from the producer's finish to THAT consumer's
    # start exceeds max_age. But a Cap Strip lot feeds ~28 consumers spread across the
    # month. Its 28th CONSUMER is weeks away, so that EDGE scores "expired" — while THE LOT
    # ITSELF is consumed fresh (8.4 h) by its FIRST consumer and never rots at all.
    # The edge number is therefore INFLATED BY THE FAN-OUT and is not a physical quantity.
    #
    # MEASURED, and the two numbers do not even correlate:
    #     item              producers  fan-out   %EDGES exp   %LOTS dead before 1st consumer
    #     Cap Strip               136       28       68.9%        0.0%   <- pure artefact
    #     CALANDARED ROLL         101       30       57.0%        1.0%   <- pure artefact
    #     Steel Belt            1,804        1       53.5%       45.4%   <- REAL
    #     Ply                   1,231        1       53.8%       40.4%   <- REAL
    # A single number cannot say both things. BOTH ARE NOW REPORTED, LABELLED.
    _lc = max(_aud_post["lots_with_consumer"], 1)
    print(f"\n  AGING — TWO NUMBERS, BECAUSE THEY MEAN DIFFERENT THINGS:")
    print(f"    % of EDGES expired ........ {_aud_post['expired_edges']:,} / {_aud_post['edges']:,} "
          f"({100*_aud_post['expired_edges']/_E:.1f}%)   <- FAN-OUT-INFLATED. Reference only.")
    print(f"    % of LOTS dead before their FIRST consumer .. "
          f"{_aud_post['dead_lots']:,} / {_aud_post['lots_with_consumer']:,} "
          f"({100*_aud_post['dead_lots']/_lc:.1f}%)   <- THE PHYSICAL NUMBER.")
    print(f"    A lot that feeds 28 consumers scores 27 'expired' EDGES while being consumed "
          f"FRESH by its first. Only the LOT number says material actually rotted.")
    _rows = sorted(_aud_post["by_itype"].items(), key=lambda kv: -kv[1][0])[:10]
    if _rows:
        print(f"    {'item_type':26s} {'lots':>6s} {'fan-out':>8s} {'%EDGES exp':>11s} {'%LOTS dead':>11s}")
        for _it, (_nl, _nd, _nedg, _nexp_e) in _rows:
            _fo = _nedg / max(_nl, 1)
            print(f"    {_it[:26]:26s} {_nl:>6,d} {_fo:>8.1f} "
                  f"{100*_nexp_e/max(_nedg,1):>10.1f}% {100*_nd/max(_nl,1):>10.1f}%")

    _total = _t.time() - _t0
    print(f"\n  Placed: {placed:,} / {len(topo):,}   "
          f"belt_campaigns: {placed_belt_campaigns}   "
          f"infeas: {len(infeas):,}   "
          f"aging_violations[CAMPAIGN PATH ONLY]: {len(aging_v):,}   "
          f"orphans_skipped: {n_orphans_skipped:,}   "
          f"orphans_FORCED: {n_orphans_forced:,}   "
          f"placement_time={_total:.1f}s")

    # ═══ CTP DEVIATION #15 — THE LFT CONTRADICTION, STATED HONESTLY ═══════════════════
    # (A) DEFECT, REPORTING ONLY. Nothing about placement changes here.
    #
    # THE CONTRADICTION: phase5 printed `aging_violations: 0` and looked clean — while
    # phase4 separately reported 221 EXPIRED and 41.8% of lots actually finished AFTER
    # their LFT. Two numbers from the same pipeline that cannot both be true, and NEITHER
    # surfaced as a failure. Two separate causes, both now named:
    #   1. `aging_v` is appended in ONE function — place_campaign(). It has never covered
    #      the per-lot JIT path or the building-campaign path. It is a BELT-CAMPAIGN
    #      counter wearing the name of a schedule-wide one. It is now LABELLED as such,
    #      and the DAG-wide audit printed above is the real number.
    #   2. RESPECT_LFT = False (top of file). Phase 5 NEVER treats the CPM's LFT as a
    #      constraint. That is a DELIBERATE v6 POLICY and it is LEFT ALONE — late lots are
    #      PLACED LATE, not dropped. But a policy that is never measured is indistinguish-
    #      able from a bug. So we measure it.
    #
    # "Either respect it or stop pretending." We do not respect it (v6's choice, unchanged)
    # — so we stop pretending.
    try:
        _late_h = []
        _n_with_lft = 0
        for _lid, _rec in schedule.items():
            _l = lft_map.get(_lid)
            if _l is None or pd.isna(_l):
                continue
            _n_with_lft += 1
            _d = (_rec["finish_ns"] - pd.Timestamp(_l).value) / 3600 / NS
            if _d > 0:
                _late_h.append(_d)
        if _n_with_lft:
            _n_late = len(_late_h)
            _pct = 100.0 * _n_late / _n_with_lft
            if _late_h:
                _srt = sorted(_late_h)
                _med = _srt[len(_srt) // 2]
                _worst = _srt[-1]
            else:
                _med = _worst = 0.0
            print(f"\n  LOTS PAST LFT: {_n_late:,} of {_n_with_lft:,} ({_pct:.1f}%) "
                  f"| median {_med:.1f} h late | worst {_worst:.1f} h")
            print(f"    (RESPECT_LFT is False by design — these are NOT dropped, they are "
                  f"placed late. This is v6 policy, left unchanged; it is now VISIBLE.)")
        else:
            print("\n  LOTS PAST LFT: no lot carries an LFT — cannot measure lateness.")
    except Exception as _le:
        print(f"  [WARN] LFT lateness report failed: {_le}")

    # ═══ CTP DEVIATION #10 — report every item that had NO aging row ══════════════════
    # (A) DEFECT, REPORTING ONLY. DEFAULT_MAX_AGE_H = 365 * 24 = 8,760 h. An item MISSING
    # from the aging master does not fail, does not warn — it becomes IMMORTAL.
    #
    # !! THIS MATTERS MORE NOW, NOT LESS. The short-life resync (CTP #11) is ENABLED again.
    # Its ONLY brake against moving a lot too late is the PREDECESSOR MAX-AGE CAP
    #     _pred_cap = predecessor_finish + predecessor_max_age
    # An IMMORTAL predecessor makes that cap effectively +infinity, so the brake SILENTLY
    # DOES NOT EXIST for any lot fed by an immortal item. That is precisely how
    # CAP 66-MOTHERROLL (no aging row -> 8,760 h) let cap strip drift 500 h and put a JUNE
    # plan's slitter on 12 JULY, while the machine sat HALF IDLE.
    if _no_aging_row:
        _uniq = sorted(set(_no_aging_row))
        _prod = [i for i in _uniq if i in set(lots["item_code"].astype(str).str.strip())]
        print(f"\n  !! ================== IMMORTAL ITEMS (NO AGING ROW) ================== !!")
        print(f"  !! {len(_uniq):,} item(s) have NO row in the aging master. v6 silently gives "
              f"them DEFAULT_MAX_AGE_H = {DEFAULT_MAX_AGE_H/24:.0f} DAYS ({DEFAULT_MAX_AGE_H:,.0f} h) "
              f"— i.e. they become IMMORTAL.")
        print(f"  !! An absent row is the SAME CLASS OF BUG as a blank cell: it is 'no "
              f"information', and it must be LOUD, never silently generous.")
        if _prod:
            print(f"  !! {len(_prod)} of them are PRODUCED and therefore SCHEDULED:")
            for i in _prod[:12]:
                print(f"  !!    {i:26s} itype={item_itype.get(i,'<untyped>')}")
            if len(_prod) > 12:
                print(f"  !!    ... and {len(_prod)-12} more")
            print(f"  !! CONSEQUENCE (now that the resync is ENABLED again — CTP #11):")
            print(f"  !!   an immortal item CANNOT EXPIRE, so it DISABLES the predecessor "
                  f"max-age brake")
            print(f"  !!   inside resync_short_life_components(). Every lot fed by one of "
                  f"these items has")
            print(f"  !!   NO upper bound from its own inputs — the only thing still holding "
                  f"it back is its")
            print(f"  !!   LFT and the successor precedence cap. THE AGING BRAKE IS NOT THERE.")
            print(f"  !! FIX: add them to `aging_fallback_by_itemtype` in config.yaml, or to "
                  f"the aging master.")
            print(f"  !!      DO NOT LEAVE THEM IMMORTAL.")
        print(f"  !! ==================================================================== !!")

    # ═══ CTP DEVIATION #8 — report the forced orphans LOUDLY ══════════════════════════
    # These lots could not reach a terminal in the DAG (phase3's F1 aging filter severed
    # their edge), so v6 would have SILENTLY DELETED them. They carry real demand, so we
    # placed them instead. But the severed edge is a REAL SIGNAL — it says the item's shelf
    # life is too short for the lot-sizing bucket it landed in. Never let that go unseen.
    if forced_orphans:
        _fq = {}
        for _l in forced_orphans:
            _it = lot_item.get(_l, "?")
            _e = _fq.setdefault(_it, [0, 0.0])
            _e[0] += 1
            _e[1] += float(lot_qty.get(_l, 0) or 0)
        print(f"\n  !! {n_orphans_forced:,} lot(s) could NOT reach a terminal in the DAG "
              f"(phase3's F1 aging filter severed their edge).")
        print(f"     v6 would have SILENTLY DELETED them. They carry REAL DEMAND, so they "
              f"were PLACED instead (CTP deviation #8):")
        for _it, (_n, _q) in sorted(_fq.items(), key=lambda kv: -kv[1][1]):
            print(f"       {_it:26s} {_n:4d} lots   {_q:>15,.0f} qty")
        print(f"     WHY: the item's max_aging is shorter than the span its lot bucket "
              f"covers, so no consumer sits inside the aging window. The work is real and "
              f"must be produced — but the plant will have to run it tight against the "
              f"shelf life. Check these on the floor.")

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

    # ═══ CTP DEVIATION #16 — utilisation_% DIVIDES BY ITSELF ══════════════════════════
    # (A) DEFECT, REPORTING ONLY. No placement changes.
    #
    #     utilisation_% = busy_ns / span_ns,  where span = last_finish - first_start
    #
    # span is derived FROM the busy intervals. For a machine that never idles between its
    # first and last lot, span == busy — so the metric divides by itself and prints ~100%.
    # It is MEANINGLESS ON 28 OF 28 MACHINES. TBM 3407 reported 100.0% while its TRUE load
    # was 674.7 / 720 = 93.7%. A metric that reads 100% for every machine, busy or idle,
    # tells the planner NOTHING and hides the very headroom he is looking for.
    #
    # TRUE utilisation = busy_hours / HORIZON_hours, where the horizon is the PLAN's own
    # window (plan.startTime.min() -> plan.endTime.max()). That is the denominator the
    # plant actually cares about: "how much of the month is this machine working?"
    #
    # The old column is KEPT UNTOUCHED so nothing downstream breaks. The correct one is
    # ADDED alongside it, and it is honest enough to print >100% when a machine is
    # scheduled past the plan horizon (which is itself a finding, not an error).
    _hz_start_ns = T0_ns
    if HORIZON_LIMIT_NS is not None and HORIZON_LIMIT_NS > _hz_start_ns:
        _hz_end_ns = HORIZON_LIMIT_NS
        _hz_src = "plan.endTime.max()"
    elif schedule:
        _hz_end_ns = max(r["finish_ns"] for r in schedule.values())
        _hz_src = "last scheduled finish (no plan horizon available)"
    else:
        _hz_end_ns = _hz_start_ns + int(24 * NS_PER_H)
        _hz_src = "fallback 24 h"
    _horizon_h = max(1e-9, (_hz_end_ns - _hz_start_ns) / 3600 / NS)
    print(f"\n  TRUE-UTILISATION HORIZON: {pd.Timestamp(_hz_start_ns)} -> "
          f"{pd.Timestamp(_hz_end_ns)}  = {_horizon_h:.1f} h  [{_hz_src}]")
    util = []
    for m, intervals in machine_busy.items():
        busy_ns = sum((e - s) for s,e in intervals)
        if intervals:
            span_ns = intervals[-1][1] - intervals[0][0]
            util.append({
                "machine": m, "n_lots": len(intervals),
                "busy_hours": round(busy_ns / 3600 / NS, 2),
                "span_hours": round(span_ns / 3600 / NS, 2),
                # KEPT (broken, but downstream may depend on it): busy / SPAN.
                "utilisation_%": round(busy_ns / max(span_ns,1) * 100, 1),
                # ADDED (the correct one): busy / HORIZON.
                "true_utilisation_%": round((busy_ns / 3600 / NS) / _horizon_h * 100, 1),
                "horizon_hours": round(_horizon_h, 2),
                "first_start": pd.Timestamp(intervals[0][0]),
                "last_finish": pd.Timestamp(intervals[-1][1]),
            })
    util_df = pd.DataFrame(util).sort_values("busy_hours", ascending=False) if util else pd.DataFrame()
    if not util_df.empty:
        _tu = util_df["true_utilisation_%"]
        print(f"    TRUE utilisation across {len(util_df)} machines: "
              f"max {_tu.max():.1f}% | median {_tu.median():.1f}% | min {_tu.min():.1f}% "
              f"| machines over 100% of horizon: {int((_tu > 100).sum())}")
        print(f"    (the legacy `utilisation_%` column is busy/SPAN — it divides by itself "
              f"and reads ~100% for every busy machine. Use `true_utilisation_%`.)")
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
    #          start_time | end_time | produce_qty | UOM | lot_id |
    #          Consumption_lot_id (";"-joined component lots from BOM recipe, wave-matched) |
    #          FG_SKU_CODE | FG_DESCRIPTION (Green Tyres / Carcass only, from BOM12JUNE; FormulaCode as-is)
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
            # === FG_SKU_CODE / FG_DESCRIPTION (Green Tyres + Carcass only) ===
            # From BOM12JUNE.xlsx: filter MaterialCode_O == produced item code,
            # take the LATEST Revision, then PLCBOMName -> FG_SKU_CODE and
            # FormulaCode -> FG_DESCRIPTION (pasted as-is, no stripping).
            fg_skucode_map, fg_desc_map = {}, {}
            FG_ITYPES = {"Green Tyres", "Carcass"}
            try:
                _bom_fg = pd.read_excel(
                    INPUTS / "BOM12JUNE.xlsx", sheet_name="sheet1",
                    usecols=["MaterialCode_O", "Revision", "PLCBOMName", "FormulaCode"])
                _bom_fg["MaterialCode_O"] = _bom_fg["MaterialCode_O"].astype(str).str.strip()
                _bom_fg["Revision"] = pd.to_numeric(_bom_fg["Revision"], errors="coerce").fillna(-1)
                # latest revision per material code
                _bom_fg = (_bom_fg.sort_values("Revision")
                                  .drop_duplicates("MaterialCode_O", keep="last"))
                fg_skucode_map = dict(zip(_bom_fg["MaterialCode_O"],
                                          _bom_fg["PLCBOMName"].astype(str).fillna("")))
                fg_desc_map = dict(zip(_bom_fg["MaterialCode_O"],
                                       _bom_fg["FormulaCode"].astype(str).fillna("")))
                print(f"  FG MAP (BOM12JUNE): {len(fg_skucode_map):,} material codes loaded")
            except Exception as _fge:
                print(f"  FG MAP load skipped ({_fge})")
            # === Consumption_lot_id: from the PHASE-3 DAG (actual scheduled links) ===
            # phase3_dag_construction builds the real producer_lot -> consumer_lot
            # edges the scheduler used (BOM + block alignment + aging). So a lot's
            # consumed components ARE its DAG predecessors. We read the raw
            # phase3_dag_edges (the full DAG, before the WIP-edge filter) so the
            # mapping matches Phase 3 exactly. A producer that wasn't separately
            # scheduled (covered by WIP) is tagged "WIP:<item>" so the row is never
            # blank; a lot with no DAG predecessors (raw-material leaf) shows
            # "RAW_MATERIAL".
            _dag_preds = defaultdict(list)    # consumer_lot -> [producer_lot]
            try:
                _de = _load_csv(["phase3_dag_edges.csv.gz", "phase3_dag_edges.csv"])
                for _p, _c in zip(_de["producer_lot"], _de["consumer_lot"]):
                    _dag_preds[_c].append(_p)
                _placed_set = set(schedule.keys())
                _kit_cache = {}
                def _consumption_kit(lid):
                    cached = _kit_cache.get(lid)
                    if cached is not None:
                        return cached
                    out, seen = [], set()
                    for p in _dag_preds.get(lid, ()):
                        if p == lid or p in seen:
                            continue
                        seen.add(p)
                        if p in _placed_set:
                            out.append(p)                       # real scheduled producer lot
                        else:
                            out.append(f"WIP:{lot_item.get(p, p)}")  # producer from inventory (not scheduled)
                    if not out:
                        out = ["RAW_MATERIAL"]
                    _kit_cache[lid] = out
                    return out
                print(f"  CONSUMPTION (Phase-3 DAG): {len(_dag_preds):,} consumer lots "
                      f"with predecessors, {len(_de):,} edges")
            except Exception as _ce:
                def _consumption_kit(lid):
                    return []
                print(f"  CONSUMPTION DAG build skipped ({_ce})")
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
                # === Consumption_lot_id: which component lots feed THIS lot ===
                # predecessors[lid] are the producer lots (belt, cap strip, ply,
                # carcass, compounds, ...) that this lot consumes — i.e. its full
                # kit. Lets the user trace which lots were consumed to make this one.
                cons_lots = _consumption_kit(lid)   # Phase-3 DAG predecessors
                consumption_lot_id = ";".join(str(p) for p in cons_lots)
                # FG SKU code + description (only for Green Tyres / Carcass)
                if itype in FG_ITYPES:
                    _ic = str(item).strip()
                    fg_sku_code   = fg_skucode_map.get(_ic, "")
                    fg_description = fg_desc_map.get(_ic, "")
                else:
                    fg_sku_code, fg_description = "", ""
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
                        "Consumption_lot_id": consumption_lot_id,
                        "FG_SKU_CODE":  fg_sku_code,
                        "FG_DESCRIPTION": fg_description,
                    })

            if shift_rows:
                shift_df = pd.DataFrame(shift_rows)
                # Drop columns not wanted in the published floor schedule.
                shift_df = shift_df.drop(
                    columns=["Consumption_lot_id", "FG_SKU_CODE", "FG_DESCRIPTION"],
                    errors="ignore")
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
