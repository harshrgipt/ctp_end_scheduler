"""
phase2 — lot sizing. Bucketing ported from v6_wave_p2/phases/phase2_lot_sizing.py.

Two grains:
  * BUILD items (green tyre / carcass) keep PER-BLOCK grain: one lot per curing block.
  * POOLED items are consolidated on v6's rules (v6:463-551):
      - outer bucket = one wave, extended across up to `max_carry` following waves while
        (last_need_of_wave_j - first_need) <= max_aging       (v6:517-532)
      - sub-bucket: any item with 0 < max_aging < 48h is chopped so each batch's need_by
        span is <= 12h                                        (v6:509-515, 534-551)
  * MASTER COMPOUND is NEVER produced (v6:928-931 `mc_skip`) — assumed always on hand.

Bucketing is on the REAL need_by clock. The btptoctp `consume_at` / `pooled_window_factor`
/ `bucket_safety_h` machinery has been REMOVED — those knobs do not exist in v6 and they
bounded a derived LST key, not real time.

Each lot carries `pooled` and `member_blocks` so phase3 can wire the precedence edges.
"""
from __future__ import annotations
import os
import json
import math
from collections import defaultdict, deque
import pandas as pd

import common
from io_utils import transfer_for
import phase3_dag_construction as p3

HOUR = pd.Timedelta(hours=1)


def _apply_mpq(qty: float, item_type: str, demand_uom: str, mpq: dict,
               produce_to_demand: bool = True) -> float:
    """Lot quantity for a (consolidated) demand block.

    CTP default is produce_to_demand=True: production tracks demand and the MPQ is
    NOT used to pad qty upward — a single-SKU slice must not be inflated 393x by a
    300 m calender MPQ or a 675 kg compound batch when its shared demand is tiny.
    (Set produce_to_demand=False for plant-wide runs to honor MPQ batch sizes.)
    """
    if produce_to_demand:
        return math.ceil(qty) if demand_uom == "NOS" else qty
    floor = mpq.get(item_type.upper())
    if not floor:
        return math.ceil(qty) if demand_uom == "NOS" else qty
    fqty, fuom = floor
    if fuom != demand_uom:                       # unit mismatch → skip the floor
        return math.ceil(qty) if demand_uom == "NOS" else qty
    out = max(qty, fqty)
    if item_type.upper() in ("MASTER COMPOUND", "FINAL COMPOUND"):
        out = math.ceil(out / fqty) * fqty       # whole multiples of the batch floor
    return math.ceil(out) if demand_uom == "NOS" else out


# v6_wave_p2/phases/phase2_lot_sizing.py:252-253. Ported verbatim.
# NB: SUB_WAVE_BUCKET_H_MEDIUM (24h) and SUB_WAVE_SAFETY_H (8h) are DEFINED but NEVER
# REFERENCED in v6 — there is no 24h path and no safety margin. Do not add them.
_SHORT_AGING_THRESHOLD_H = 48.0
_SUB_WAVE_BUCKET_H_SHORT = 12.0

# v6:588-590 — sub-lot caps. (v6's comments say 40; the live values are 6 and 20.)
# CTP has no max MPQ, so `mhe_total_batch` is always 1 and n_subs = n_dur, capped here.
_N_SUB_MAX_DEFAULT = 6
_N_SUB_MAX_MHE = 20
_MHE_ALIGNED_ITYPES = ("Carcass", "Green Tyres")

# v6:928-931 — MASTER COMPOUND is assumed always available and is NEVER produced.
_SKIP_ITEM_TYPES = {"MASTER COMPOUND"}


def _bucket_events_v6(events, block_wave, max_aging_h, max_carry,
                      use_sub_wave, sub_wave_h):
    """v6's two-level bucketing on the REAL need_by clock (v6 phase2:517-551).

    events : [(need_by, block_id, qty, need_by)] sorted ascending by need_by
    Outer : start at wave i; extend to wave j while (j-i) <= max_carry AND
            (last_need_of_wave_j - first_need) <= max_aging.   (v6:528)
            The STARTING wave is added unconditionally — v6 does not bound it.
    Inner : if use_sub_wave, chop so each batch's need_by span <= sub_wave_h. (v6:541-543)
    """
    if not events:
        return
    max_window = pd.Timedelta(hours=float(max_aging_h))
    sub_window = pd.Timedelta(hours=float(sub_wave_h))

    # group events by wave, preserving first-seen (chronological) wave order  (v6:483-493)
    order, by_wave = [], {}
    for e in events:
        w = block_wave.get(e[1], "W99")
        if w not in by_wave:
            by_wave[w] = []
            order.append(w)
        by_wave[w].append(e)

    i = 0
    while i < len(order):
        bucket = list(by_wave[order[i]])                 # v6:519 starting wave, unconditional
        first_need = bucket[0][0]
        j = i + 1
        while j < len(order) and (j - i) <= max_carry:   # v6:524
            cand = by_wave[order[j]]
            if (cand[-1][0] - first_need) > max_window:  # v6:528 span guard
                break
            bucket.extend(cand)
            j += 1
        bucket.sort(key=lambda e: e[0])

        if use_sub_wave:                                 # v6:534-551
            cur, cur_start = [bucket[0]], bucket[0][0]
            for e in bucket[1:]:
                if (e[0] - cur_start) > sub_window:
                    yield cur
                    cur, cur_start = [e], e[0]
                else:
                    cur.append(e)
            if cur:
                yield cur
        else:
            yield bucket
        i = j                                            # v6:683


def _is_build_item(meta: dict, itype: str) -> bool:
    dept = str(meta.get("department", "")).lower()
    op = str(meta.get("operation_name", "")).lower()
    return itype == common._GREEN_TYRE or "building" in dept or "build" in op


def _round_to_batch(qty: float, meta: dict, itype: str) -> float:
    """Compounds are mixed in whole Banbury/Final-Mix batches, not fractional KG.
    Round the (demand-tracking) lot UP to an integer number of routing batches —
    the leftover of the last batch is normal mixing-room carryover, not the per-block
    MPQ over-production that produce_to_demand removed."""
    bs = meta.get("batch_size")
    if itype.upper() in ("MASTER COMPOUND", "FINAL COMPOUND") and bs and bs > 0:
        return math.ceil(qty / bs) * bs
    return qty


def _is_curing(meta: dict) -> bool:
    """The finished-tyre 'Curing' op IS the pinned drum — never a production lot.
    The green tyre is the real terminal build; it gets cure-by checked against the
    pinned curing block directly, so the finished SKU must not be scheduled."""
    dept = str(meta.get("department", "")).lower()
    op = str(meta.get("operation_name", "")).lower()
    return "curing" in dept or "curing" in op


# Plant-confirmed yield: on the belt cutter ONE cut = ONE tyre = 2 belts (B1+B2 in a
# single stroke). The lot qty is in belt PIECES, so the cut-time basis is qty/2. Halves
# the belt-cutter hours (815h -> ~408h). See memory ctp-beltcutter-beadapex-rates.
_PIECES_PER_CUT = {"BELT CUTTER": 2}

# Plant-known throughput overrides (pieces/min per machine) for ops whose routing
# proc_time_UOM is an unusable mislabel. Bead Apexing / Bead Winding are tagged
# "RPM" (12.33 / 128.89) which op_duration_min reads as ~0.5-4.9 min/bead; the real
# line runs 15 NOS/min. Without this override the bead line falsely saturates at
# ~300% utilisation and stretches the makespan to 300+ days (the two ops are the
# ONLY operations >100% util). Timing at 15 NOS/min drops them to ~30-42% util and
# no operation exceeds 100%. See memory ctp-beltcutter-beadapex-rates.
_OP_NOS_PER_MIN = {
    "BEAD APEXING": 15.0,
    "BEAD WINDING": 15.0,
    # PLY CUTTER: plant-confirmed 15 CUTS/MIN == 15 NOS/MIN on machine "1103" only.
    # Each ply code is 1 NOS per tyre in the BOM, so one cut yields one piece = one tyre's
    # worth of that code. Stated here explicitly rather than relying on the routing's
    # "CUTS/MIN" UOM parse. Numerically identical (both give 15/min before efficiency).
    # Do NOT add a _PIECES_PER_CUT entry for PLY CUTTER — that is a BELT CUTTER fact
    # (1 cut = 2 belts) and here it would wrongly double the rate to 30/min.
    "PLY CUTTER": 15.0,
}
# The routing "RPM" proc_time_UOM is the plant's bead-line mislabel: it appears on
# Bead Apexing, Bead Winding AND apex rows whose operation_name is blank/"Unknown"
# (e.g. AP 0012/AP0009/AP 0022 — same signature: RPM, batch 200 NOS). All are timed
# at the known 15 NOS/min line rate. Catching by UOM (not op-name) fixes the
# "Unknown"-op apex runaways (~3,300 h each) that the op-name map alone missed.
_RPM_NOS_PER_MIN = 15.0


def _dur_h(qty, uom, meta, eff, item=None, len_factor=None):
    """Per-lot duration in hours. For length-rate slitter/cutter ops whose routed_product
    is timed on the developed output length but physically feeds a smaller sheet, scale
    the DURATION qty by the fed/developed length ratio (the cap-ply-slitter fix). The
    lot's demand qty is unchanged — only the time basis is corrected."""
    dqty = qty
    if len_factor and item is not None:
        f = len_factor.get(item)
        if f and f > 0:
            dqty = qty * f
    op = str(meta.get("operation_name", "")).strip().upper()
    puom = str(meta.get("proc_time_UOM", "")).strip().upper()
    # EFFICIENCY: ALWAYS use the routing's own `efficiency` for this routed_product
    # (100% populated at 0.96). The config `efficiency_override` is only a fallback for
    # rows where the routing has no usable value.
    e = meta.get("efficiency")
    try:
        e = float(e)
    except (TypeError, ValueError):
        e = None
    if not (e and e > 0):
        e = eff
    # Plant-rate override for RPM-mislabelled bead ops: qty pieces at N NOS/min.
    # Match by op-name first, then by the RPM UOM (catches blank/"Unknown"-op apex rows).
    rate = _OP_NOS_PER_MIN.get(op)
    if rate is None and puom == "RPM":
        rate = _RPM_NOS_PER_MIN
    if rate and rate > 0:
        return max(dqty / rate / e, 1.0) / 60.0           # minutes -> hours
    ppc = _PIECES_PER_CUT.get(op)
    if ppc and ppc > 1:                                   # N pieces per cut -> time basis = qty/N
        dqty = dqty / ppc
    return common.op_duration_min(dqty, uom, meta["proc_time_UOM"],
                                  meta["proc_time"], meta["batch_size"], e) / 60.0



def run(ctx: dict, cfg: dict) -> dict:
    demand = ctx["demand"]
    routing_idx = ctx["routing_idx"]
    mpq = ctx["mpq"]
    aging_map = ctx["aging_map"]
    b2w = ctx["block_to_wave"].set_index("block_id")
    block_wave = b2w["wave_id"].to_dict()            # v6 buckets by wave on the need_by clock
    eff = cfg["efficiency_override"]
    max_h = cfg["max_lot_duration_h"]
    p2d = bool(cfg.get("produce_to_demand", True))
    max_sub = _N_SUB_MAX_DEFAULT              # v6:589; MHE items would use _N_SUB_MAX_MHE
    lenf = ctx.get("len_input_factor")               # slitter/cutter fed-length duration fix

    # consolidate multi-SKU demand on a (block, item) first.
    grp = (demand[demand["item_code"].isin(routing_idx)]
           .groupby(["block_id", "item_code", "item_type", "demand_uom"], as_index=False)
           .agg(demand_qty=("demand_qty", "sum"),
                sku=("sku", lambda s: ",".join(sorted(set(s))))))
    grp["need_by"] = grp["block_id"].map(b2w["need_by"])


    lots, flagged = [], []
    n_skipped_mc = 0

    def emit(item, itype, uom, sku, need_by, qty, members, pooled, sub_idx):
        meta = routing_idx[item]
        mn, mx = aging_map.get(item, (0.0, 1e9))
        dur_h = _dur_h(qty, uom, meta, eff, item, lenf)
        lots.append({
            "item_code": item, "item_type": itype, "sku": sku,
            "block_id": members[0], "qty": qty, "uom": uom,
            "need_by": need_by,
            "duration_h": dur_h,
            "operation": meta["operation_name"], "department": meta["department"],
            "machines": ",".join(meta["machines"]),
            "min_aging_h": mn, "max_aging_h": mx if mx is not None else 1e9,
            "pooled": pooled, "member_blocks": json.dumps(members), "sub": sub_idx,
        })

    for (item, itype, uom), sub in grp.groupby(["item_code", "item_type", "demand_uom"]):
        meta = routing_idx[item]
        if _is_curing(meta):              # finished-tyre curing = pinned drum, skip
            continue
        if itype.upper() in _SKIP_ITEM_TYPES:
            # v6:928-931 `mc_skip` — MASTER COMPOUND is assumed always on hand and is never
            # scheduled. CTP used to produce 280 MC lots on the 4 mixers; v6 produces none.
            n_skipped_mc += 1
            continue
        sku0 = sub["sku"].iloc[0]

        if _is_build_item(meta, itype):
            # per-block grain: one lot per curing block (split by 8h cap).
            for r in sub.itertuples():
                qty = _apply_mpq(r.demand_qty, itype, uom, mpq, p2d)
                dur_h = _dur_h(qty, uom, meta, eff, item, lenf)
                n = max(1, math.ceil(dur_h / max_h)) if dur_h > max_h else 1
                if n > max_sub:
                    flagged.append({"item_code": item, "qty": qty, "dur_h": round(dur_h, 1), "n_sub_raw": n})
                    n = max_sub
                for k in range(n):
                    emit(item, itype, uom, sku0, r.need_by, qty / n, [r.block_id], False, k)
            continue

        # POOLED GRAIN — v6_wave_p2/phases/phase2_lot_sizing.py:463-551, ported.
        #
        # v6 buckets on the REAL `need_by` clock, never on a derived LST/`consume_at` key:
        #   * outer bucket = one wave, extended across up to `max_carry` following waves
        #     while `(last_need_of_wave_j - first_need) <= max_aging`   (v6:517-532)
        #   * WAVE_CARRY_CAP by shelf band (v6:474-481): >=3 waves of shelf -> 2,
        #     >=2 -> 1, else 0; then clamped by `int(mx_age // wave_dur_h)`
        #   * SUB-BUCKET: any item with `0 < max_aging < 48h` is chopped so each batch's
        #     need_by span is <= 12h (v6:509-515, 534-551)
        #
        # The old code bucketed a derived `consume_at` key with `pooled_window_factor` /
        # `bucket_safety_h` — knobs that DO NOT EXIST in v6. That bounded the wrong axis:
        # CAP 66 - CAPSTRIP (24h shelf) pooled 172 blocks over a 30.9h real span and its
        # last consumer waited 47.7h. `SUB_WAVE_BUCKET_H_MEDIUM` (24h) and
        # `SUB_WAVE_SAFETY_H` (8h) are DEAD in v6 — do not implement them.
        mn, mx = aging_map.get(item, (0.0, 72.0))            # v6:463 default (0.0, 72.0)
        mx = mx if (mx is not None and mx < 1e6) else 72.0
        wave_dur_h = float(cfg.get("wave_duration_days", 3)) * 24.0     # v6:273

        if mx >= 3 * wave_dur_h:                             # v6:474-479
            wave_carry_cap = 2
        elif mx >= 2 * wave_dur_h:
            wave_carry_cap = 1
        else:
            wave_carry_cap = 0
        max_carry = min(wave_carry_cap, max(0, int(mx // wave_dur_h)))  # v6:480

        # v6:509-515 — 12h sub-bucket for short-aging items. No 24h path exists.
        use_sub_wave = (0 < mx < _SHORT_AGING_THRESHOLD_H)
        sub_wave_h = _SUB_WAVE_BUCKET_H_SHORT

        events = [(r.need_by, r.block_id, float(r.demand_qty), r.need_by)
                  for r in sub.itertuples()]
        events.sort(key=lambda e: e[0])
        for bucket in _bucket_events_v6(events, block_wave, mx, max_carry,
                                        use_sub_wave, sub_wave_h):
            bd = sum(e[2] for e in bucket)
            members = [e[1] for e in bucket]                 # blocks (consume_at order)
            total = _apply_mpq(bd, itype, uom, mpq, p2d)     # produce-to-demand (CTP)
            total = _round_to_batch(total, meta, itype)      # whole Banbury batches for compounds
            dur_total = _dur_h(total, uom, meta, eff, item, lenf)
            n = max(1, math.ceil(dur_total / max_h)) if dur_total > max_h else 1
            if n > max_sub:
                flagged.append({"item_code": item, "qty": total, "dur_h": round(dur_total, 1), "n_sub_raw": n})
                n = max_sub
            n = min(n, len(members))
            size = math.ceil(len(members) / n)
            # size=ceil(len/n) can yield FEWER than n non-empty chunks (e.g. len=4,n=3 ->
            # [2,2,0]); dividing total by n would then under-produce (emit total*non_empty/n).
            # Split total across the ACTUAL non-empty chunks so qty (and duration) are conserved.
            chunks = [members[k * size:(k + 1) * size] for k in range(n)]
            chunks = [c for c in chunks if c]
            qty_sub = total / len(chunks)
            for k, chunk in enumerate(chunks):
                need_k = min(b2w.loc[bclk, "need_by"] for bclk in chunk)
                emit(item, itype, uom, sku0, need_k, qty_sub, chunk, True, k)

    lots_df = pd.DataFrame(lots).sort_values(["pooled", "block_id", "item_code", "sub"]).reset_index(drop=True)
    # LOT ID = "<item_code>_L<nnnn>", the BTP floor-schedule convention (e.g. "T7260_L0001").
    # The old `L{i:06d}` was the row index of this frame, which is sorted by GRAIN (all 7,123
    # per-block green tyres first, then the 5,510 pooled lots). That made green tyres — built
    # LAST — carry the LOWEST ids, and compounds — mixed FIRST — the highest, so a floor
    # schedule opened with L011499 on the first mixer. The id encoded nothing readable.
    # Counter runs in the frame's existing order, so per-item numbering follows block order.
    _seq = lots_df.groupby("item_code").cumcount() + 1
    lots_df.insert(0, "lot_id",
                   [f"{c}_L{n:04d}" for c, n in zip(lots_df["item_code"], _seq)])
    ctx["lots"] = lots_df
    lots_df.to_csv(os.path.join(ctx["outputs2_dir"], "phase2_lots_updated.csv"), index=False)

    fdf = (pd.DataFrame(flagged).sort_values("dur_h", ascending=False).drop_duplicates("item_code")
           if flagged else pd.DataFrame(columns=["item_code", "qty", "dur_h", "n_sub_raw"]))
    fdf.to_csv(os.path.join(ctx["outputs2_dir"], "phase2_runaway_lots.csv"), index=False)  # always rewrite (clears stale)
    if flagged:
        print(f"[phase2] WARNING capped {len(fdf)} runaway item(s) at n_sub={max_sub}; "
              f"worst={fdf.iloc[0]['item_code']} dur_h={fdf.iloc[0]['dur_h']}")

    n_pooled = int(lots_df["pooled"].sum())
    print(f"[phase2] lots={len(lots_df)} (pooled={n_pooled}, per-block={len(lots_df)-n_pooled})  | MC skipped={n_skipped_mc}"
          f"| items={lots_df['item_code'].nunique()} "
          f"| total duration_h={lots_df['duration_h'].sum():.1f} "
          f"| max lot dur_h={lots_df['duration_h'].max():.2f}")
    return ctx
