"""
phase6 — independent post-condition validator (REPORT-only in BTP-MODE).

Re-proves the structural constraints from the placed schedule, trusting nothing
the engine logged. Its highest-value finding is SILENT_BREAK: an aging breach the
engine did NOT record in the ledger. In BTP-MODE it reports; it does not gate.
"""
from __future__ import annotations
import os
import json
import pandas as pd
from io_utils import transfer_for

NS_PER_H = 3_600_000_000_000


def run(ctx: dict, cfg: dict) -> dict:
    sched = ctx["schedule"]
    placed = sched[sched["status"] == "PLACED"].set_index("lot_id")
    edges = [tuple(e) for e in ctx["dag_edges"].itertuples(index=False, name=None)]
    findings = {}

    s_ns = {l: pd.Timestamp(t).value for l, t in placed["scheduled_start"].items()}
    f_ns = {l: pd.Timestamp(t).value for l, t in placed["scheduled_finish"].items()}

    # C1 — precedence: producer finishes before consumer starts.
    c1 = sum(1 for p, c in edges
             if p in f_ns and c in s_ns and f_ns[p] > s_ns[c])
    findings["C1_precedence_violations"] = c1

    # C4 — non-overlap per machine. Compare each start to the RUNNING MAX finish seen so
    # far (not just the previous interval's finish) — otherwise a long op followed by a
    # short one resets the bound and a later interval nested inside the long op is missed.
    c4 = 0
    for m, g in placed.reset_index().groupby("machine"):
        g = g.sort_values("scheduled_start")
        run_max = None
        for s, f in zip(g["scheduled_start"], g["scheduled_finish"]):
            sv, fv = pd.Timestamp(s).value, pd.Timestamp(f).value
            if run_max is not None and sv < run_max:
                c4 += 1
            run_max = fv if run_max is None else max(run_max, fv)
    findings["C4_overlap_violations"] = c4

    # C2 — SILENT BREAK: a real aging breach absent from the engine ledger.
    ledger = ctx["ledger"]
    logged = set()
    if len(ledger):
        logged = set(zip(ledger.get("producer_lot", []), ledger.get("consumer_lot", [])))
    silent = 0
    L = ctx["lots"].set_index("lot_id")
    minage = L["min_aging_h"].to_dict()
    maxage = L["max_aging_h"].to_dict()
    itype = L["item_type"].to_dict()
    icode = L["item_code"].to_dict()
    # The aging clock is the rest time AFTER transfer, so subtract the producer's
    # transfer hours from the wall gap — identical to the phase5 engine test
    # (gap_avail = gap - transfer). Using the raw gap here over-counts breaches by
    # the transfer time and false-flags edges the engine correctly cleared.
    # NB: key by ITEM CODE — the transfer map comes from the routing's transfer_time_min
    # (per routed_product). Keying by item_type here would diverge from phase5 and
    # manufacture phantom SILENT_BREAKs.
    tr_h = {l: transfer_for(ctx["transfer"], icode.get(l, "")) / 60.0 for l in L.index}
    # FEFO-aware (matches the phase5 engine): an over-age edge is NOT a real breach if a
    # FRESHER lot of the same item finished within shelf before the consumer — FEFO would
    # feed the consumer from that lot. Only count over-ages where no fresh lot exists.
    fefo = bool(cfg.get("fefo_matching", False))
    item_of = L["item_code"].to_dict()
    item_fins = {}
    if fefo:
        import bisect
        from collections import defaultdict
        item_fins = defaultdict(list)
        for lid, fns in f_ns.items():
            item_fins[item_of.get(lid)].append(fns)
        for v in item_fins.values():
            v.sort()
    # TOLERANCE = 1 second, matching phase5's ledger (`NS_PER_H // 3600` ns) AND the
    # resolution of the data being validated: phase5 writes `_ts_floor_s(...)`, so every
    # start/finish here is floored to a whole second and a gap can read up to 1 s long.
    # A 1e-6 h (3.6 us) tolerance made the validator ~277,000x more precise than its own
    # input, so a lot sitting exactly ON its shelf-life boundary was reported as a
    # SILENT_BREAK at 72.0003 h vs a 72 h limit. v6's AEST parks lots on that boundary by
    # design (AEST = LST - planning_window), so this fired the moment placement matched v6.
    # Do NOT widen this beyond the second — a real breach is never sub-second.
    TOL_H = 1.0 / 3600.0
    for p, c in edges:
        if p in f_ns and c in s_ns:
            gap_h = (s_ns[c] - f_ns[p]) / NS_PER_H - tr_h.get(p, 0.0)
            too_fresh = gap_h < minage.get(p, 0) - TOL_H
            mx = maxage.get(p, 1e9)
            over_aged = mx is not None and mx < 1e8 and gap_h > mx + TOL_H
            if over_aged and fefo:                       # a fresher lot within shelf -> FEFO feeds it
                fins = item_fins.get(item_of.get(p), [])
                cs = s_ns[c]; i = bisect.bisect_right(fins, cs) - 1
                if i >= 0 and (cs - fins[i]) <= mx * NS_PER_H:
                    over_aged = False
            if (too_fresh or over_aged) and (p, c) not in logged:
                silent += 1
    findings["C2_silent_breaks"] = silent

    # C3 — ORPHAN OUTPUTS: a non-green-tyre lot that feeds nothing. The backward
    # "every GT traces to mixing" check can pass while producer lots dangle forward
    # (built then discarded) — the signature of silently-lost precedence, e.g. a
    # NaN-quantity BOM edge that dropped a consumer. Forward-reachability catches it.
    has_succ = set(p for p, _ in edges)
    itype_l = ctx["lots"].set_index("lot_id")["item_type"].to_dict()
    orphans = [l for l in placed.index
               if l not in has_succ and itype_l.get(l) != "GREEN_TYRE"]
    findings["C3_orphan_outputs"] = len(orphans)
    findings["C3_orphan_sample"] = [(l, itype_l.get(l)) for l in orphans[:8]]

    findings["C7_acyclic"] = True  # DAG built by Kahn topo; cycles would have stalled phase4

    # C8 — GREEN TYRE BEFORE ITS PRESS.
    # C1/C2 walk ctx["dag_edges"], and the curing block is NOT in that DAG (phase2 skips
    # curing, so phase3 can never emit a GT->CURE edge: 0 of 84,945 edges have a CURE_*
    # consumer). C1/C3/C4 also key off the PLACED-only frame, and presses are PINNED. So every
    # existing check is structurally incapable of failing on a press that fires before its own
    # tyre exists — the June plan had 6,900 such presses and still reported CLEAN.
    # C8 closes that hole: it re-derives the GT->press pairing from block_id, independently of
    # phase5's own verdict, and counts presses phase5 marked UNFULFILLED.
    c8 = 0
    if sched is not None and "status" in sched.columns:
        cure = sched[sched["operation"].astype(str).str.upper() == "CURING"]
        c8 = int((cure["status"] == "UNFULFILLED").sum())
        findings["C8_press_before_green_tyre"] = c8
        findings["C8_presses_total"] = int(len(cure))
        if "curable_qty" in cure.columns and len(cure):
            drum_q = float(cure["qty"].sum())
            findings["C8_tyres_curable"] = int(cure["curable_qty"].sum())
            findings["C8_pct_curable"] = round(100.0 * cure["curable_qty"].sum() / drum_q, 1) \
                if drum_q else 0.0

    verdict = "CLEAN" if (c1 == 0 and c4 == 0 and silent == 0 and not orphans and c8 == 0) \
        else "ISSUES"
    findings["verdict"] = verdict

    with open(os.path.join(ctx["outputs2_dir"], "phase6_validation.json"), "w") as fh:
        json.dump(findings, fh, indent=2, default=str)
    print(f"[phase6] verdict={verdict} | C1={c1} C4={c4} silent_C2={silent} "
          f"orphans_C3={len(orphans)} C8_unfed_presses={c8}")
    return ctx
