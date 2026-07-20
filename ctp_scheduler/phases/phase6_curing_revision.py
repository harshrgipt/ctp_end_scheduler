"""
phase6_curing_revision — ported from v6_wave_p2/phases/phase6_curing_revision.py

Revises the curing schedule against the finalised Building schedule from Phase 5.

v6's ALGORITHM (per the V1 client spec), reproduced exactly:
  For each press independently:
    1. Sort all curing jobs by original startTime.
    2. For each curing job, FIFO-consume Building lots of the SAME SKU until the building
       qty satisfies the curing lot's qty. `kit_ready` = endTime of the last consumed lot.
    3. candidate_start = max(original_start, kit_ready, previous_job_end_on_press)
    4. new_end = candidate_start + ORIGINAL DURATION   (duration preserved)
    5. Update startTime, endTime, shift, date. Qty and press unchanged.
    6. Move to the next job on the press.

The KitPool is GLOBAL across presses (a green tyre is consumed once, by whichever press
takes it first) and is consumed chronologically. This is the piece CTP was missing: a press
was previously bound 1:1 to the green-tyre lot of its own block, so a tyre finishing 10
minutes late was a total loss instead of a 10-minute delay. In reality — and in v6 — ANY
green tyre of the same SKU feeds ANY press of that SKU.

CTP-specific additions (kept minimal and explicit):
  * The pool is SEEDED with the opening-WIP green tyres. Phase 1c already netted those out
    of build demand, so without seeding they would look like a shortage. They are on the
    floor at schedule-open, so they enter the pool at `open_ns`.
  * v6's take() returns None on shortage and silently keeps whatever it consumed. We keep
    that timing behaviour but ALSO record the shortfall, so a press that genuinely has no
    tyres is reported UNFULFILLED rather than silently "revised".
"""
from __future__ import annotations
import os
import pandas as pd

HOUR = pd.Timedelta(hours=1)


def _derive_shift_and_plant_day(ts: pd.Timestamp, day_start_hour: int):
    """v6 _derive_shift_and_plant_day: 3 x 8h shifts from the plant day start."""
    if ts is None or pd.isna(ts):
        return "", pd.NaT
    plant_day = (ts - pd.Timedelta(hours=day_start_hour)).normalize()
    hours_in = (ts - (plant_day + pd.Timedelta(hours=day_start_hour))) / HOUR
    shift = int(hours_in // 8) + 1
    return f"S{min(max(shift, 1), 3)}", plant_day.date()


class KitPool:
    """Per-SKU FIFO pool of Building completions. Ported from v6 phase6:274."""

    def __init__(self):
        self.lots: dict[str, list] = {}

    def seed(self, sku: str, finish: pd.Timestamp, qty: float) -> None:
        if qty > 0:
            self.lots.setdefault(sku, []).append([pd.Timestamp(finish), float(qty)])

    def freeze(self) -> None:
        for v in self.lots.values():
            v.sort(key=lambda x: x[0])          # chronological consumption

    def take(self, sku: str, qty: float):
        """Consume `qty` units of `sku` FIFO.

        Returns (kit_ready, oldest, shortfall).
          kit_ready = finish time of the LAST lot needed (when the kit is complete)
          oldest    = finish time of the FIRST lot consumed — this tyre waits the longest,
                      so it is what the cure-by window must be measured against
        Whatever was available IS consumed, exactly as v6 does — a short job still eats
        the tyres it found.
        """
        bucket = self.lots.get(sku)
        if not bucket or qty <= 0:
            return None, None, max(float(qty), 0.0)
        need = float(qty)
        kit_ready = oldest = None
        for row in bucket:
            if need <= 1e-9:
                break
            t, avail = row
            if avail <= 1e-9:
                continue
            consume = min(need, avail)
            row[1] = avail - consume
            need -= consume
            if oldest is None:
                oldest = t
            kit_ready = t
        return kit_ready, oldest, max(need, 0.0)


def run(ctx: dict, cfg: dict) -> dict:
    sched = ctx["schedule"]
    op = sched["operation"].astype(str).str.upper()
    build = sched[op.eq("GT BUILDING")]
    cure_mask = op.eq("CURING")
    cure = sched[cure_mask].copy()
    if not len(cure) or not len(build):
        print("[phase6r] no curing or no building rows — nothing to revise")
        return ctx

    day_start = int(cfg.get("plant_day_start_hour", 7))
    open_ts = ctx["plan_start"] - pd.Timedelta(hours=float(cfg.get("schedule_open_lead_h", 0)))

    # ---- build the pool ---------------------------------------------------------------
    pool = KitPool()
    for r in build.itertuples():
        pool.seed(str(r.sku), r.scheduled_finish, float(r.qty))
    # opening-WIP green tyres: netted out of demand by phase 1c, on the floor at open.
    wip_by_sku = cure.groupby("sku")["from_wip_qty"].sum() if "from_wip_qty" in cure.columns \
        else pd.Series(dtype=float)
    for sku, q in wip_by_sku.items():
        pool.seed(str(sku), open_ts, float(q or 0.0))
    pool.freeze()

    # ---- v6 revision loop: per press, jobs in original start order ---------------------
    cure_by = pd.Timedelta(hours=float(cfg["green_tyre_cure_by_h"]))
    cure = cure.sort_values(["machine", "scheduled_start"], kind="stable")
    new_start, new_end, delay_h, reason, short_q, wait_h = {}, {}, {}, {}, {}, {}
    for press, g in cure.groupby("machine", sort=True):
        prev_end = None
        for r in g.itertuples():
            orig_start, orig_finish = r.scheduled_start, r.scheduled_finish
            duration = orig_finish - orig_start
            kit_ready, oldest, shortfall = pool.take(str(r.sku), float(r.qty))

            cand = orig_start
            if kit_ready is not None and kit_ready > cand:
                cand = kit_ready
            if prev_end is not None and prev_end > cand:
                cand = prev_end
            end = cand + duration

            # NB: v6 evaluates the reason against the PREVIOUS job's end, before it is
            # advanced. Computing it after `prev_end = end` would mark every job press_busy.
            why = []
            if kit_ready is not None and kit_ready > orig_start:
                why.append("kit_late")
            if prev_end is not None and prev_end > orig_start and \
               (kit_ready is None or prev_end >= kit_ready):
                why.append("press_busy")
            if shortfall > 1e-9:
                why.append("short_green_tyres")
            # HONESTY: sliding a press makes its ALREADY-BUILT tyres wait. The oldest tyre in
            # the kit is the one that ages out first. v6 never re-checks this; without it a
            # revised plan reports "100% cured, CLEAN" while tyres sit days past cure-by.
            w = (cand - oldest).total_seconds() / 3600.0 if oldest is not None else 0.0
            if oldest is not None and (cand - oldest) > cure_by:
                why.append("cure_by_breach")
            prev_end = end

            new_start[r.lot_id] = cand
            new_end[r.lot_id] = end
            delay_h[r.lot_id] = (cand - orig_start).total_seconds() / 3600.0
            reason[r.lot_id] = "/".join(why) if why else "ON_TIME"
            short_q[r.lot_id] = shortfall
            wait_h[r.lot_id] = w

    # ---- write the revision back into ctx["schedule"] ---------------------------------
    idx = sched.index[cure_mask]
    lot = sched.loc[idx, "lot_id"]
    sched.loc[idx, "orig_start"] = sched.loc[idx, "scheduled_start"]
    sched.loc[idx, "scheduled_start"] = lot.map(new_start)
    sched.loc[idx, "scheduled_finish"] = lot.map(new_end)
    sched.loc[idx, "revision_delay_h"] = lot.map(delay_h).round(3)
    sched.loc[idx, "revision_reason"] = lot.map(reason)
    sched.loc[idx, "oldest_tyre_wait_h"] = lot.map(wait_h).round(2)
    sched.loc[idx, "cure_by_breach"] = lot.map(wait_h).gt(float(cfg["green_tyre_cure_by_h"])).values
    qty = sched.loc[idx, "qty"].astype(float)
    shortfall = lot.map(short_q).astype(float)
    sched.loc[idx, "curable_qty"] = (qty - shortfall).clip(lower=0)
    sched.loc[idx, "status"] = shortfall.le(1e-9).map({True: "PINNED", False: "UNFULFILLED"}).values
    sched.loc[idx, "late_by_h"] = 0.0          # the press now waits for its kit, by construction
    ctx["schedule"] = sched

    rev = sched.loc[idx, ["lot_id", "sku", "machine", "orig_start", "scheduled_start",
                          "scheduled_finish", "revision_delay_h", "revision_reason",
                          "oldest_tyre_wait_h", "cure_by_breach",
                          "qty", "curable_qty", "status"]].copy()
    rev = rev.rename(columns={"machine": "press", "scheduled_start": "new_start",
                              "scheduled_finish": "new_end"}).sort_values("new_start")
    o2 = ctx["outputs2_dir"]
    rev.to_csv(os.path.join(o2, "phase6_curing_revision_updated.csv"), index=False)
    sched.to_csv(os.path.join(o2, "phase5_schedule_updated.csv"), index=False)

    d = rev["revision_delay_h"]
    on_time = int((d <= 1e-6).sum())
    made = float(rev["curable_qty"].sum())
    drum = float(rev["qty"].sum())
    ext = (rev["new_end"].max() - cure["scheduled_finish"].max()).total_seconds() / 86400.0
    print(f"[phase6r] presses={len(rev)} on_time={on_time} delayed={len(rev)-on_time} "
          f"| median delay={d[d > 1e-6].median() if (d > 1e-6).any() else 0:.1f}h "
          f"p90={d[d > 1e-6].quantile(0.9) if (d > 1e-6).any() else 0:.1f}h")
    print(f"[phase6r] tyres CURED {made:,.0f} of {drum:,.0f} ({100*made/drum:.1f}%) "
          f"| short {drum-made:,.0f} | curing ends {ext:+.1f} d vs original plan")
    br = rev["cure_by_breach"].fillna(False)
    if br.any():
        w = rev.loc[br, "oldest_tyre_wait_h"]
        print(f"[phase6r][WARN] {int(br.sum())} of {len(rev)} presses breach the "
              f"{cfg['green_tyre_cure_by_h']:g}h cure-by after the slide "
              f"(oldest tyre waits: median {w.median():.1f}h, max {w.max():.1f}h). "
              f"{int(rev.loc[br, 'qty'].sum()):,} tyres are cured OVER-AGED — the 100% figure "
              f"above is only reachable by breaking the cure-by rule.")
    return ctx
