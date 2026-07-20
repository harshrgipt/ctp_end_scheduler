"""
phase5 — forward placement (BTP-MODE: force-place + honest breach ledger).

Placement follows v6_wave_p2/phases/phase5_forward_placement_v2.py EXACTLY: every lot is
targeted at its phase-4 AEST (aging-aware earliest start), terminal building included;
FEEDER_JIT_TYPES are placed JIT-to-deadline; slot search is first_fit_jit and the machine
is chosen by earliest expected finish. When a constraint cannot be honoured the lot is
force-placed and the breach is logged, never erased.
"""
from __future__ import annotations
import os
import bisect
import heapq
from collections import defaultdict
import pandas as pd

import common
from io_utils import transfer_for

NS_PER_H = 3_600_000_000_000
NS_PER_S = 1_000_000_000

# =============================================================================
# PLACEMENT POLICY — ported verbatim from v6_wave_p2/phases/phase5_forward_placement_v2.py
# (the file v6's run_pipeline.py actually runs). Nothing here is invented; every constant
# and every branch below mirrors that file. Do not "improve" it — match v6.
# =============================================================================

# v6:80 — terminal = building/TBM/curing departments (CTP dept for the green tyre is "BUILDING")
TERMINAL_DEPT_TOKENS = ("BUILD", "TBM", "CURING")

# v6:53 — TARGET WIP HOURS (rolling-buffer maintenance per item-type).
# "Producer must start no LATER than (consumer_first_need - target_wip_hours)."
# Copied as-is. Item types absent from CTP simply never match (.get -> 0.0 = JIT).
TARGET_WIP_HOURS = {
    "FINAL COMPOUND":               72.0,
    "SideWall":                     24.0,
    "Tread":                        24.0,
    "Inner Liner":                  24.0,
    "Cap Strip":                     8.0,
    "Carcass":                      16.0,
    "Green Tyres":                   8.0,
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

# v6:206 — "disabled — use capacity-aware AEST for everyone"
_NO_AEST_ITEM_TYPES: set[str] = set()
# v6:207 — 6h buffer before producer can age out
AGING_SAFETY_BUFFER_H = 6
# v6:218 — PRODUCTION DE-PULSE: binding feeders placed JIT-to-deadline
FEEDER_JIT_TYPES = {"Tread", "SideWall", "Inner Liner", "Rubberized Ply",
                    "Cap Strip", "Pre Cap Strip"}
FEEDER_JIT_BUFFER_H = 4.0
# v6:905 — AEST sentinel for "no predecessor / no material floor"
NEG_INF_NS = pd.Timestamp("2000-01-01").value


def _is_terminal_dept(dept_str: str) -> bool:
    """v6:221"""
    d = str(dept_str or "").upper()
    return any(tok in d for tok in TERMINAL_DEPT_TOKENS)


def first_fit_jit(busy, earliest_ns, target_start_ns, duration_ns):
    """JIT-aware first-fit (bisect-optimised). busy = sorted [(start_ns,end_ns)].
    Ported verbatim from v6 phase5_forward_placement_v2.py:295."""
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


def _ts_floor_s(value_ns: int, tz: str) -> pd.Timestamp:
    """Build a tz-aware Timestamp floored to whole seconds. The integer-ns slot math
    yields 9-digit fractional seconds that break strict ISO-8601 / SAP OData parsers;
    flooring to seconds keeps timestamps exactly representable without shifting a slot
    past its interval (floor never rounds a start later or a finish earlier)."""
    floored = (int(value_ns) // NS_PER_S) * NS_PER_S
    return pd.Timestamp(floored, tz="UTC").tz_convert(tz)



# Routing operation_name (UPPER) -> config changeover_min key. The config keys are the
# machine names ("4 Roll Calender"), but lots carry the operation name ("FOUR ROLL
# CALENDAR"); without this map an EXACT lookup missed every key and silently charged the
# 15-min default (calenders got 15 min where the real changeover is 44 -> infeasible slots).
_CHANGEOVER_OP_ALIAS = {
    "FOUR ROLL CALENDAR": "4 Roll Calender",
    "RHC": "Roller Head Calender",
    "EXTRUSION": "Triplex Extruder",
    "PLY CUTTER": "Ply Cutter",
    "BELT CUTTER": "Belt Cutter",
    "GT BUILDING": "Building",
    "CAR BUILDING": "Carcass Building (1st Stage)",
    "CARCASS BUILDING (1ST STAGE)": "Carcass Building (1st Stage)",
    # Ops with no dedicated config changeover value: aliased to themselves so they
    # resolve deterministically (still to `default` since config lacks a key). The
    # aliasing documents them as KNOWN — the _warn_default_changeovers pass below
    # surfaces any op that lands on the 15-min default so a silent default never hides.
    "CAP PLY SLITTER": "Cap Ply Slitter",
    "EDGE GUM": "Edge Gum",
    "BEAD APEXING": "Bead Apexing",
    "BEAD WINDING PCR": "Bead Winding PCR",
}

# One-time guard state: distinct op-names that resolved to the 15-min `default`.
_DEFAULT_CO_WARNED = False


def _resolve_changeover_key(op_name: str):
    """Return (key, is_mixing) — the config lookup key a lot's op resolves to."""
    name = (op_name or "").strip()
    up = name.upper()
    if "MIXING" in up:
        return "mixing", True
    return _CHANGEOVER_OP_ALIAS.get(up, name), False


def _warn_default_changeovers(op_names, cfg, co_matrix=None) -> None:
    """ONE-TIME data-gap warning: list every distinct operation whose changeover
    resolves to the config `default` (no explicit changeover value). Does NOT invent
    minutes — it just makes a silent default visible so it can be reviewed. An op that
    maps to a loaded changeover-matrix machine-type is NOT warned — the matrix supplies
    its setup times (the flat default is only a per-pair fallback there)."""
    import sys
    global _DEFAULT_CO_WARNED
    if _DEFAULT_CO_WARNED:
        return
    co = cfg["changeover_min"]
    default_min = co.get("default", 15.0)
    has_matrix = bool(co_matrix)
    hit = {}
    for name in set(op_names):
        key, is_mixing = _resolve_changeover_key(name)
        if is_mixing:
            continue
        if has_matrix and (name or "").strip().upper() in _CO_MATRIX_OP_TO_MTYPE:
            continue                                     # covered by the sequence-dependent matrix
        if key not in co:                                # falls through to default
            hit[(name or "").strip()] = key
    if hit:
        listing = ", ".join(sorted(f"{op!r}->{key!r}" for op, key in hit.items()))
        msg = (f"[phase5][WARN] {len(hit)} operation(s) have NO explicit changeover_min "
               f"and use the {default_min}-min default: {listing}")
        print(msg, file=sys.stderr)
        print(msg)                                       # also to captured stdout
    _DEFAULT_CO_WARNED = True


def _changeover_ns(op_name: str, cfg: dict) -> int:
    co = cfg["changeover_min"]
    key, is_mixing = _resolve_changeover_key(op_name)
    if is_mixing:
        mins = co.get("mixing", 2.0)
    else:
        mins = co.get(key, co.get("default", 15.0))
    return int(mins * 60 * 1e9)


# Scheduler operation_name (UPPER) -> the machine-type label used in the plant's
# sequence-dependent changeover matrix (jkt_changeover_matrix_combined). Only the
# ops that physically incur a material-to-material setup are mapped; mixing/building
# carry no matrix and keep the flat config value. Ops absent here fall back to flat too.
_CO_MATRIX_OP_TO_MTYPE = {
    "BEAD APEXING": "PCR Bead Apexing",
    "BEAD WINDING PCR": "PCR Bead Winding",
    "BELT CUTTER": "Belt Cutter PCR",
    "CAP PLY SLITTER": "Cap Ply Cutter",
    "CHAFFER SLITTER": "Chaffer Slitter",
    "EDGE GUM": "Edge Gum Calendar",
    "EXTRUSION": "Quintoplex PCR Tread",
    "FOUR ROLL CALENDAR": "4 RC Calendar",
    "PLY CUTTER": "Ply Cutter PCR",
    "RHC": "Roller Head Calendar PCR",
}

# Diagnostic counters for the sequence-dependent lookup (matched vs fell-back-to-flat).
_CO_MATRIX_STATS = {"hit": 0, "miss": 0, "no_mtype": 0}


def _make_co_fn(op_name: str, co_matrix: dict, fallback_ns: int):
    """Return a changeover function co(from_item, to_item)->ns for a lot's operation.

    If the operation maps to a matrix machine-type, look the pair up there (sequence-
    dependent); on a missing pair charge the flat `fallback_ns` (config default) and count
    it so a data gap is visible, never silently zero. If the op has no matrix machine-type,
    return the flat int directly (old behaviour)."""
    up = (op_name or "").strip().upper()
    mtype = _CO_MATRIX_OP_TO_MTYPE.get(up)
    if not co_matrix or mtype is None:
        _CO_MATRIX_STATS["no_mtype"] += 1
        return fallback_ns                       # flat int -> _free_windows uses old path
    def co(a, b):
        v = co_matrix.get((mtype, a, b))
        if v is None:
            _CO_MATRIX_STATS["miss"] += 1
            return fallback_ns
        _CO_MATRIX_STATS["hit"] += 1
        return int(v * 60 * 1e9)
    return co


def run(ctx: dict, cfg: dict) -> dict:
    lots = ctx["lots"].set_index("lot_id")
    edges = [tuple(e) for e in ctx["dag_edges"].itertuples(index=False, name=None)]
    lt = ctx["lot_times"].set_index("lot_id")
    transfer = ctx["transfer"]
    co_matrix = ctx.get("changeover_matrix", {}) or {}
    _CO_MATRIX_STATS.update(hit=0, miss=0, no_mtype=0)
    ref = ctx["plan_start"]
    # v6 phase5_v2:911  SCHEDULE_OPEN_NS = first_curing - schedule_open_h   (default 168 h)
    # ctx["plan_start"] IS the first curing block, so this is the same floor.
    open_ns = ref.value - int(cfg["schedule_open_lead_h"] * NS_PER_H)
    # v6 phase5_v2:918  UPSTREAM_LEAD_H from env JK_UPSTREAM_LEAD_H, default 0 (off)
    upstream_open_ns = open_ns - int(float(os.environ.get("JK_UPSTREAM_LEAD_H", "0") or 0)
                                     * NS_PER_H)
    # v6 phase5_v2:907  GLOBAL_MAX_LOOKBACK_H = cfg.global_max_lookback_h, default 168
    global_lookback_ns = int(float(cfg.get("global_max_lookback_h", 168)) * NS_PER_H)
    cure_by_ns = int(cfg["green_tyre_cure_by_h"] * NS_PER_H)
    buffer_ns = int(cfg.get("pre_curing_buffer_h", 0.0) * NS_PER_H)  # build-finish slack
    # v6 phase5_v2:206  NO_AEST_ITEM_TYPES = set()  # disabled - capacity-aware AEST for everyone
    no_aest = set(t.upper() for t in _NO_AEST_ITEM_TYPES)

    # Only wire edges between real lots — a dangling endpoint (bad BOM/DAG) would otherwise
    # KeyError in the indeg decrement or silently never-dispatch a consumer. Surface, don't drop.
    lot_ids = set(lots.index)
    dropped_edges = [(p, c) for p, c in edges if p not in lot_ids or c not in lot_ids]
    if dropped_edges:
        print(f"[phase5][WARN] {len(dropped_edges)} DAG edge(s) reference a non-lot endpoint "
              f"and were skipped (data gap): {dropped_edges[:5]}")
    edges = [(p, c) for p, c in edges if p in lot_ids and c in lot_ids]
    pred = defaultdict(list); succ = defaultdict(list)
    for p, c in edges:
        pred[c].append(p); succ[p].append(c)

    # per-lot static fields
    dur_ns, minage_ns, maxage_ns, tr_ns, co_ns, itype, op, need_ns, lft_ns, machines = ({} for _ in range(10))
    aest_ns: dict = {}      # v6 phase4 AEST = LST - planning_window
    dept: dict = {}         # v6 uses department (not item_type) to detect the terminal
    for l in lots.index:
        dur_ns[l] = max(int(float(lots.at[l, "duration_h"]) * NS_PER_H), int(1 * 60 * 1e9))
        minage_ns[l] = int(float(lots.at[l, "min_aging_h"]) * NS_PER_H)
        mx = float(lots.at[l, "max_aging_h"])
        mx = 1e8 if (mx != mx) else min(mx, 1e8)      # NaN-guard (mx!=mx) -> treat as unbounded
        maxage_ns[l] = int(mx * NS_PER_H)
        itype[l] = lots.at[l, "item_type"]
        # transfer from the routing's transfer_time_min, keyed by item code
        tr_ns[l] = int(transfer_for(transfer, lots.at[l, "item_code"]) * 60 * 1e9)
        op[l] = lots.at[l, "operation"]
        # co_ns[l] is a flat int when no matrix machine-type applies, else a callable
        # co(from_item,to_item)->ns (sequence-dependent). _free_windows handles both.
        co_ns[l] = _make_co_fn(op[l], co_matrix, _changeover_ns(op[l], cfg))
        need_ns[l] = int(pd.Timestamp(lots.at[l, "need_by"]).value)
        lft_ns[l] = int(pd.Timestamp(lt.at[l, "LFT"]).value)
        _a = lt.at[l, "AEST"] if "AEST" in lt.columns else None
        aest_ns[l] = None if (_a is None or pd.isna(_a)) else int(pd.Timestamp(_a).value)
        dept[l] = lots.at[l, "department"]
        machines[l] = [m for m in str(lots.at[l, "machines"]).split(",") if m] or ["UNASSIGNED"]
    _warn_default_changeovers([op[l] for l in lots.index], cfg, co_matrix)  # one-time silent-default guard
    pooled = {l: bool(lots.at[l, "pooled"]) for l in lots.index} if "pooled" in lots.columns \
             else {l: False for l in lots.index}

    # dispatch order: Kahn topo with priority (LFT, item, lot_id) — producers first.
    indeg = {l: len(pred[l]) for l in lots.index}
    heap = [(lft_ns[l], lots.at[l, "item_code"], l) for l in lots.index if indeg[l] == 0]
    heapq.heapify(heap)

    start_ns, finish_ns, placed_machine, status = {}, {}, {}, {}
    sched_rows, ledger, infeas = [], [], []

    # v6 keeps per-machine busy intervals + a running last-item for sequence-dependent setup.
    machine_busy: dict[str, list] = defaultdict(list)      # sorted [(start_ns, end_ns)]
    machine_busy_ns: dict[str, int] = defaultdict(int)
    machine_last_item: dict[str, str] = {}

    def _co_ns_for(l, m):
        """Changeover onto machine m for lot l, from whatever ran there last (v6:1112)."""
        prev = machine_last_item.get(m)
        c = co_ns[l]
        if prev is None:
            return 0
        if callable(c):
            return c(prev, lots.at[l, "item_code"])
        return 0 if prev == lots.at[l, "item_code"] else c

    while heap:
        _, _, l = heapq.heappop(heap)
        d = dur_ns[l]
        # v6: earliest_ns = material availability floor across predecessors. NEG_INF when a
        # root lot has no predecessor (the target's own floor then decides).
        if pred[l]:
            earliest_ns = max(finish_ns[p] + tr_ns[p] + minage_ns[p] for p in pred[l])
        else:
            earliest_ns = NEG_INF_NS

        # ===================== v6 phase5_v2:1004-1110 — target start =====================
        lft_ns_val = lft_ns[l]
        if _is_terminal_dept(dept[l]):
            # v6:1009 "FIX 1: Old: LFT-dur (JIT-late) made building wait -> upstream cascade
            # stretched. New: pull building to AEST so the chain compresses upstream."
            a = aest_ns[l]
            if a is not None:
                target_start_ns = max(earliest_ns, max(a, open_ns))
            elif lft_ns_val is not None:
                target_start_ns = max(earliest_ns, lft_ns_val - d)
            else:
                target_start_ns = max(earliest_ns, open_ns)
        else:
            it = itype[l]
            if it in FEEDER_JIT_TYPES and lft_ns_val is not None:
                # v6:1026 PRODUCTION DE-PULSE — binding feeders finish just before deadline.
                _floor = upstream_open_ns if earliest_ns == NEG_INF_NS \
                    else max(earliest_ns, upstream_open_ns)
                _jit = lft_ns_val - d - int(FEEDER_JIT_BUFFER_H * NS_PER_H)
                target_start_ns = max(_floor, _jit)
            elif it.upper() in no_aest:
                # v6:1033 bottleneck: pure ASAP from the upstream schedule-open date.
                target_start_ns = upstream_open_ns if earliest_ns == NEG_INF_NS \
                    else max(earliest_ns, upstream_open_ns)
            else:
                # v6:1039 non-bottleneck: AEST, capped by aging + target-WIP + lookback.
                safety_ns = int(AGING_SAFETY_BUFFER_H * NS_PER_H)
                item_max_ns = maxage_ns[l]
                item_max_h = item_max_ns / NS_PER_H if item_max_ns > 0 else 0.0
                target_wip_h_default = TARGET_WIP_HOURS.get(it, 0.0)
                _headroom_h = AGING_SAFETY_BUFFER_H + 8.0          # v6:1054 16h headroom
                if item_max_h > 0:
                    max_safe_wip_h = max(0.0, item_max_h - _headroom_h)
                    target_wip_h = min(target_wip_h_default, max_safe_wip_h) \
                        if target_wip_h_default > 0 else 0.0
                    if item_max_h < target_wip_h_default + _headroom_h:
                        target_wip_h = 0.0                          # short-aging -> JIT
                else:
                    target_wip_h = 0.0
                target_wip_ns = int(target_wip_h * NS_PER_H)

                aging_cap_ns = wip_cap_ns = None
                if lft_ns_val is not None:
                    aging_cap_ns = lft_ns_val - d - item_max_ns - safety_ns
                    if target_wip_h > 0:
                        wip_cap_ns = lft_ns_val - d - target_wip_ns

                a = aest_ns[l]
                if a is not None:
                    if lft_ns_val is not None:                      # v6:1082 safety belt
                        aest_floor_ns = (lft_ns_val - d) - global_lookback_ns
                        if a < aest_floor_ns:
                            a = aest_floor_ns
                    if aging_cap_ns is not None and a < aging_cap_ns:
                        a = aging_cap_ns                            # v6:1087 FIX 2
                    if wip_cap_ns is not None and a > wip_cap_ns:
                        a = wip_cap_ns                              # v6:1090 WIP maintenance
                    if a < upstream_open_ns:
                        a = upstream_open_ns
                    target_start_ns = a if earliest_ns == NEG_INF_NS else max(earliest_ns, a)
                else:
                    if aging_cap_ns is not None:                    # v6:1101 fallback
                        target_start_ns = max(earliest_ns, aging_cap_ns) \
                            if earliest_ns > NEG_INF_NS else aging_cap_ns
                        if target_start_ns < upstream_open_ns:
                            target_start_ns = upstream_open_ns
                    else:
                        target_start_ns = max(earliest_ns, upstream_open_ns) \
                            if earliest_ns > NEG_INF_NS else upstream_open_ns
        # =================================================================================

        # v6:1147 SMART PICKER v2 — score by expected_finish_ns, tie-break on machine load.
        best = None
        for m in sorted(machines[l]):
            co_m = _co_ns_for(l, m)
            s = first_fit_jit(machine_busy[m], earliest_ns, target_start_ns, d + co_m)
            score = (s + d + co_m, machine_busy_ns[m])
            if best is None or score < best[0]:
                best = (score, m, s, co_m)
        _, m, s, co_m = best

        e = s + d
        # v6:1923  bisect.insort(machine_busy[m], (start_ns, finish_ns + co_ns_int))
        # The changeover OCCUPIES the machine after the lot finishes. Recording only
        # [s, s+d] leaves the setup window looking FREE, so a later lot gets slotted into
        # it: 6,321 of 12,601 adjacent lot pairs ended up as different items <1s apart.
        # The lot's own scheduled_finish stays s+d (setup is machine time, not lot time).
        bisect.insort(machine_busy[m], (s, e + co_m))
        machine_busy_ns[m] += d + co_m                          # v6:1922
        machine_last_item[m] = lots.at[l, "item_code"]
        start_ns[l], finish_ns[l], placed_machine[l] = s, e, m
        status[l] = "PLACED" if m != "UNASSIGNED" else "UNPLACED"
        if m == "UNASSIGNED":
            infeas.append({"lot_id": l, "item": lots.at[l, "item_code"], "reason": "NO_ELIGIBLE_MACHINE"})

        # commit-test (advisory in BTP-MODE) → breach ledger. The aging clock is the rest
        # time AFTER transfer (gap_avail = gap - transfer), consistent with material_ready =
        # finish + transfer + min_aging. BOTH breach tests + the reported delta must use
        # gap_avail — mixing raw gap (over-aged) with gap_avail (too-fresh) mis-classifies by
        # the transfer time and understates the too-fresh deficit.
        for p in pred[l]:
            gap_avail = (s - finish_ns[p]) - tr_ns[p]
            if gap_avail < minage_ns[p] - NS_PER_H // 3600:
                ledger.append(_breach(p, l, lots, gap_avail, minage_ns[p], maxage_ns[p], "TOO_FRESH"))
            elif maxage_ns[p] > 0 and gap_avail > maxage_ns[p] + NS_PER_H // 3600:
                ledger.append(_breach(p, l, lots, gap_avail, minage_ns[p], maxage_ns[p], "OVER_AGED"))
        if itype[l] == common._GREEN_TYRE:
            curing_start = need_ns[l]
            cure_gap = curing_start - e
            if cure_gap < 0 or cure_gap > cure_by_ns:
                # A negative gap that even an ASAP build could not have beaten is not a
                # schedulable miss — the curing block fires before a from-empty chain can
                # deliver. That is an opening-WIP need, not a breach the scheduler can fix.
                earliest_finish = max(earliest_ns, open_ns) + d
                if cure_gap > cure_by_ns:
                    kind = "CUREBY_EXPIRED"
                elif earliest_finish > curing_start:
                    kind = "OPENING_WIP_REQUIRED"
                else:
                    kind = "CUREBY_NEGATIVE"
                ledger.append({"producer_lot": l, "consumer_lot": lots.at[l, "block_id"],
                               "item": lots.at[l, "item_code"], "gap_h": cure_gap / NS_PER_H,
                               "min_aging_h": 0.0, "max_aging_h": cfg["green_tyre_cure_by_h"],
                               "type": kind,
                               "delta_h": (cure_gap - cure_by_ns) / NS_PER_H})

        sched_rows.append({
            "lot_id": l, "item": lots.at[l, "item_code"], "item_type": itype[l],
            "sku": lots.at[l, "sku"], "operation": op[l],
            "department": lots.at[l, "department"], "machine": m,
            "scheduled_start": _ts_floor_s(s, cfg["timezone"]),
            "scheduled_finish": _ts_floor_s(e, cfg["timezone"]),
            "duration_h": d / NS_PER_H, "qty": lots.at[l, "qty"], "uom": lots.at[l, "uom"],
            "status": status[l],
        })

        for c in succ[l]:
            indeg[c] -= 1
            if indeg[c] == 0:
                heapq.heappush(heap, (lft_ns[c], lots.at[c, "item_code"], c))

    # completeness: every lot must be dispatched — a leftover (cycle / stuck indeg) would be
    # silently missing from the schedule. Surface it as an infeasibility, never drop silently.
    undispatched = [l for l in lots.index if l not in status]
    if undispatched:
        print(f"[phase5][WARN] {len(undispatched)} lot(s) never dispatched (cycle/stuck indeg): "
              f"{undispatched[:5]}")
        for l in undispatched:
            infeas.append({"lot_id": l, "item": lots.at[l, "item_code"], "reason": "NOT_DISPATCHED"})

    # Echo the curing drum. A press is NOT a scheduled lot: it is copied verbatim from the
    # curing-plan file and is absent from ctx["lots"] and from the phase-3 DAG (no edge ever
    # has a CURE_* consumer), so NOTHING upstream ever proves its green tyre exists first.
    # Emitting every press as "PINNED" therefore asserted 6,900 of 7,123 physically impossible
    # press starts (median 30.1 h before their own tyre finished) and phase 6 still said CLEAN.
    #
    # The drum times stay untouched (the press plan is an input, not ours to move). What we
    # correct is the CLAIM: a press is PINNED only if its green tyre is physically at the press
    # inside the cure-by band. Otherwise it is UNFULFILLED and carries the evidence.
    gt_of_block: dict = {}
    for l in lots.index:
        if itype[l] == common._GREEN_TYRE:
            b = lots.at[l, "block_id"]
            if b == b and b is not None:                  # NaN-guard
                gt_of_block[str(b)] = l

    drum = ctx["drum"]
    pinned = drum[(~drum["is_occupancy"]) & (drum["block_id"].isin(ctx["slice_blocks"]))]
    for _, r in pinned.iterrows():
        block = str(r["block_id"])
        press_ns = int(r["start_ts"].value)
        g = gt_of_block.get(block)
        gt_fin_ns = finish_ns.get(g) if g is not None else None

        gt_qty = float(lots.at[g, "qty"]) if g is not None else 0.0
        press_qty = float(r["qty"])
        # Tyres phase 1c already netted off this block come from OPENING WIP: they are on the
        # floor at t0 and need no build. Only the balance depends on the green-tyre lot.
        wip_qty = max(press_qty - gt_qty, 0.0)

        if gt_fin_ns is None:
            fed, late_h = (wip_qty >= press_qty), None
        else:
            ready_ns = gt_fin_ns + tr_ns[g]              # tyre at the press (routing transfer)
            gap_ns = press_ns - gt_fin_ns
            fed = (ready_ns <= press_ns) and (gap_ns <= cure_by_ns)
            late_h = (ready_ns - press_ns) / NS_PER_H

        curable = press_qty if fed else wip_qty
        sched_rows.append({
            "lot_id": f"CURE_{block}", "item": r["sku"], "item_type": "CURING",
            "sku": r["sku"], "operation": "Curing", "department": "Curing",
            "machine": r["press_id"],
            "scheduled_start": r["start_ts"].floor("s"),
            "scheduled_finish": r["end_ts"].floor("s"),
            "duration_h": (r["end_ts"] - r["start_ts"]) / pd.Timedelta(hours=1),
            "qty": press_qty, "uom": "NOS",
            "status": "PINNED" if fed else "UNFULFILLED",
            "gt_lot": g or "", "gt_qty": gt_qty, "from_wip_qty": wip_qty,
            "curable_qty": curable,
            "gt_finish": _ts_floor_s(gt_fin_ns, cfg["timezone"]) if gt_fin_ns else pd.NaT,
            "late_by_h": round(late_h, 3) if late_h is not None else None,
        })
        if not fed:
            infeas.append({"lot_id": f"CURE_{block}", "item": r["sku"],
                           "reason": "GT_NOT_READY_FOR_PRESS" if g else "NO_GREEN_TYRE_LOT"})

    # FEFO RE-MATCH (gated): phase3 assigns each consumer to A producer lot by block
    # membership, NOT FEFO. When an item is made in many lots, a consumer flagged OVER_AGED
    # against a STALER lot would in reality be fed (First-Expire-First-Out) by a FRESHER lot
    # that finished within shelf. Those are FALSE over-ages. An over-age is REAL only if NO
    # lot of that item finished within max_age before the consumer's start.
    if cfg.get("fefo_matching", False):
        item_fins = defaultdict(list)
        for lid, fns in finish_ns.items():
            item_fins[lots.at[lid, "item_code"]].append(fns)
        for v in item_fins.values():
            v.sort()
        kept, dropped = [], 0
        for e in ledger:
            if e["type"] != "OVER_AGED":
                kept.append(e); continue
            cs = start_ns.get(e["consumer_lot"])
            fins = item_fins.get(e["item"], [])
            mx_ns = int(e["max_aging_h"] * NS_PER_H)
            if cs is not None and fins:
                i = bisect.bisect_right(fins, cs) - 1        # freshest lot finishing <= consumer start
                if i >= 0 and (cs - fins[i]) <= mx_ns:       # a fresh-enough lot exists -> FEFO feeds it
                    dropped += 1; continue                   # drop the FALSE over-age
            kept.append(e)
        ledger = kept
        print(f"[phase5] FEFO re-match: dropped {dropped} FALSE over-age edges "
              f"(a fresher lot of the same item fed the consumer within shelf)")

    schedule = pd.DataFrame(sched_rows).sort_values(["scheduled_start", "lot_id"]).reset_index(drop=True)
    ledger_df = pd.DataFrame(ledger)
    # only machines that actually hold a lot — the defaultdict auto-vivifies an entry for
    # every machine merely SCORED by the picker, so filter out 0-lot phantoms before reporting.
    util = pd.DataFrame([{"machine": m, "booked_h": machine_busy_ns[m] / NS_PER_H,
                          "n_lots": len(iv)}
                         for m, iv in sorted(machine_busy.items()) if iv])

    o2 = ctx["outputs2_dir"]
    schedule.to_csv(os.path.join(o2, "phase5_schedule_updated.csv"), index=False)
    ledger_df.to_csv(os.path.join(o2, "phase5_aging_violations_updated.csv"), index=False)
    pd.DataFrame(infeas).to_csv(os.path.join(o2, "phase5_infeasibility_updated.csv"), index=False)
    util.to_csv(os.path.join(o2, "phase5_machine_utilization_updated.csv"), index=False)

    ctx["schedule"] = schedule
    ctx["ledger"] = ledger_df
    placed = (schedule["status"] == "PLACED").sum()
    print(f"[phase5] placed={placed} pinned={(schedule['status']=='PINNED').sum()} "
          f"unplaced={(schedule['status']=='UNPLACED').sum()} | breaches={len(ledger_df)} "
          f"| machines used={len(util)}")
    if co_matrix:
        h, m = _CO_MATRIX_STATS["hit"], _CO_MATRIX_STATS["miss"]
        tot = h + m
        print(f"[phase5] changeover matrix: {len(co_matrix)} pairs loaded | lookups {tot} "
              f"(matched {h} = {100*h/tot:.0f}% | fell back to flat default {m}) — "
              f"sequence-dependent setup ACTIVE")
    return ctx


def _breach(p, c, lots, gap, mn, mx, kind):
    return {"producer_lot": p, "consumer_lot": c, "item": lots.at[p, "item_code"],
            "gap_h": gap / NS_PER_H, "min_aging_h": mn / NS_PER_H,
            "max_aging_h": mx / NS_PER_H, "type": kind,
            "delta_h": (mn - gap) / NS_PER_H if kind == "TOO_FRESH" else (gap - mx) / NS_PER_H}
