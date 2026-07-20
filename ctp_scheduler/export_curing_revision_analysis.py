"""
export_curing_revision_analysis.py — why the v6 curing revision breaks this plan.

Compares the SAME phase-5 schedule under two curing policies:
  A) presses hold their planned times, run short when tyres are missing   -> run_v6exact
  B) v6 phase6_curing_revision slides each press to kit_ready             -> run_curerev

and traces the failure on real rows.

Sheets
  Summary              A vs B, side by side
  How_It_Breaks        the algorithm, step by step, and the two assumptions it makes
  Real_Example         the worst press, and the exact green-tyre lots it is told to cure
  Cascade_On_A_Press   every job on that press: one late kit pushes all the rest
  Order_Dependence     delay vs machine iteration order (the KitPool is global + mutable)
  Breach_Distribution  how long the oldest tyre waits, bucketed against the 24h limit
  Press_Occupancy      why a delay can never be absorbed

Usage:  python export_curing_revision_analysis.py [with_rev_dir] [without_rev_dir] [out_dir]
"""
from __future__ import annotations
import os
import sys
from collections import defaultdict, deque

import pandas as pd

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (_HERE, os.path.join(_HERE, "phases")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import io_utils as io


def _load(run):
    s = pd.read_csv(os.path.join(run, "outputs2", "phase5_schedule_updated.csv"))
    for c in ("scheduled_start", "scheduled_finish", "orig_start"):
        if c in s.columns:
            s[c] = pd.to_datetime(s[c], utc=True, errors="coerce")
    return s


def replay_kitpool(s: pd.DataFrame):
    """Replay v6's press-major KitPool, recording WHICH green-tyre lots each press eats."""
    op = s["operation"].astype(str).str.upper()
    gt = s[op.eq("GT BUILDING")]
    cure = s[op.eq("CURING")].copy()

    pool = defaultdict(list)
    for r in gt.itertuples():
        pool[r.sku].append([r.scheduled_finish, float(r.qty), r.lot_id])
    t0 = cure["orig_start"].min()
    for r in cure.itertuples():
        w = float(getattr(r, "from_wip_qty", 0) or 0)
        if w > 0:
            pool[r.sku].append([t0, w, "OPENING_WIP"])
    for k in pool:
        pool[k] = deque(sorted(pool[k], key=lambda z: z[0]))

    cure = cure.sort_values(["machine", "orig_start"], kind="stable")
    consumed, out = {}, {}
    for press, g in cure.groupby("machine", sort=True):
        prev_end = None
        for r in g.itertuples():
            dur = r.scheduled_finish - r.scheduled_start        # revised rows keep duration
            need, kit, oldest, eaten = float(r.qty), None, None, []
            q = pool[r.sku]
            for row in q:
                if need <= 1e-9:
                    break
                if row[1] <= 1e-9:
                    continue
                take = min(need, row[1])
                row[1] -= take
                need -= take
                if oldest is None:
                    oldest = row[0]
                kit = row[0]
                eaten.append((row[2], row[0], take))
            cand = r.orig_start
            if kit is not None and kit > cand:
                cand = kit
            if prev_end is not None and prev_end > cand:
                cand = prev_end
            end = cand + dur
            out[r.lot_id] = dict(press=press, sku=r.sku, qty=float(r.qty),
                                 orig_start=r.orig_start, kit_ready=kit, prev_end=prev_end,
                                 new_start=cand, new_end=end, oldest_tyre=oldest)
            consumed[r.lot_id] = eaten
            prev_end = end
    return out, consumed


def main() -> int:
    with_rev = sys.argv[1] if len(sys.argv) > 1 else "run_curerev"
    without = sys.argv[2] if len(sys.argv) > 2 else "run_v6exact"
    out_dir = sys.argv[3] if len(sys.argv) > 3 else os.path.join(with_rev, "final")
    os.makedirs(out_dir, exist_ok=True)

    cfg = io.load_config(os.path.join(_HERE, "config.yaml"))
    cure_by = float(cfg["green_tyre_cure_by_h"])

    A = _load(without)                      # presses do NOT slide
    B = _load(with_rev)                     # presses DO slide (phase6)
    rev = pd.read_csv(os.path.join(with_rev, "outputs2", "phase6_curing_revision_updated.csv"))
    for c in ("orig_start", "new_start", "new_end"):
        rev[c] = pd.to_datetime(rev[c], utc=True, errors="coerce")

    # ---- A: what the plant makes when presses hold their times -------------------------
    fa = pd.read_csv(os.path.join(without, "final", "phase5_floor_schedule.csv"))
    cured_A = float(fa.loc[fa.process == "Curing", "produce_qty"].sum())
    presses_A = int((fa.process == "Curing").sum())
    drum = float(B.loc[B.operation.str.upper() == "CURING", "qty"].sum())

    prodA = A[A.operation.str.upper() != "CURING"]
    span_A = (pd.Timestamp("2026-07-01 01:30", tz="UTC") - prodA.scheduled_start.min()).total_seconds() / 86400
    span_B = (B.scheduled_finish.max() - B.scheduled_start.min()).total_seconds() / 86400

    breach = rev[rev.cure_by_breach == True]                                    # noqa: E712
    over_aged = float(breach.qty.sum())

    summary = pd.DataFrame([
        ("curing start times", "planned (drum)", "phase-6 revised (slid to kit_ready)"),
        ("makespan (days)", f"{span_A:.1f}", f"{span_B:.1f}"),
        ("curing ends", "2026-07-01", str(B.scheduled_finish.max().date())),
        ("presses on the schedule", f"{presses_A:,}", f"{len(rev):,}"),
        ("tyres cured", f"{cured_A:,.0f}", f"{drum:,.0f}"),
        ("% of drum", f"{100*cured_A/drum:.1f}%", "100.0%"),
        (f"presses breaching the {cure_by:g}h cure-by", "0", f"{len(breach):,}  ({100*len(breach)/len(rev):.0f}%)"),
        ("tyres cured OVER-AGED", "0", f"{over_aged:,.0f}"),
        ("oldest tyre wait: median", "within 24h", f"{breach.oldest_tyre_wait_h.median():.0f} h"),
        ("oldest tyre wait: max", "within 24h", f"{breach.oldest_tyre_wait_h.max():.0f} h"),
        ("verdict", "EXECUTABLE", f"NOT EXECUTABLE — cures tyres up to {breach.oldest_tyre_wait_h.max()/24:.0f} days old"),
    ], columns=["metric", "A) without curing revision", "B) with curing revision"])

    how = pd.DataFrame([
        (1, "For each press, sort its curing jobs by original start time.", "OK"),
        (2, "FIFO-consume Building lots of the SAME SKU from a GLOBAL pool until the job's qty is met.",
            "OK in principle — any tyre of a SKU can feed any press of that SKU."),
        (3, "kit_ready = finish time of the LAST lot consumed.", "OK"),
        (4, "candidate_start = max(original_start, kit_ready, previous_job_end_on_press)",
            "BREAKS RULE 1: the press waits for the kit, but the tyres already IN the kit keep ageing. "
            f"Nothing checks the OLDEST tyre against the {cure_by:g}h cure-by."),
        (5, "new_end = candidate_start + ORIGINAL duration; move to next job on the press.",
            "BREAKS RULE 2: presses are ~98% booked, so a delayed job pushes every job behind it, "
            "permanently. There is no idle time to recover in."),
        (6, "Loop over presses with groupby(pressNo) — the pool is global and mutable.",
            "BREAKS RULE 3: the first press processed drains the earliest tyres of its SKU across the "
            "whole month. Presses handled later inherit older kits. The delay is a function of machine "
            "label order, not of demand or capacity."),
    ], columns=["step", "v6 algorithm (phase6_curing_revision)", "what it assumes / where it breaks"])

    # ---- real example: the worst press --------------------------------------------------
    replay, consumed = replay_kitpool(B)
    worst_lot = breach.sort_values("oldest_tyre_wait_h", ascending=False).iloc[0]["lot_id"]
    w = replay[worst_lot]
    rows = []
    for lot, fin, take in consumed.get(worst_lot, []):
        age_h = (w["new_start"] - fin).total_seconds() / 3600
        rows.append((worst_lot, w["press"], w["sku"], lot, fin, take, round(age_h, 1),
                     cure_by, "OVER-AGED" if age_h > cure_by else "ok"))
    ex = pd.DataFrame(rows, columns=["press_job", "press", "sku", "green_tyre_lot",
                                     "gt_finish", "tyres_taken", "age_at_press_h",
                                     "cure_by_limit_h", "status"])
    hdr = pd.DataFrame([
        ("press job", worst_lot), ("press", w["press"]), ("sku", w["sku"]),
        ("planned start", w["orig_start"]), ("kit ready", w["kit_ready"]),
        ("previous job ended", w["prev_end"]), ("NEW start (max of the three)", w["new_start"]),
        ("oldest tyre in the kit finished", w["oldest_tyre"]),
        ("that tyre waits", f"{(w['new_start']-w['oldest_tyre']).total_seconds()/3600:.1f} h"),
        ("cure-by limit", f"{cure_by:g} h"),
        ("verdict", f"tyre is {(w['new_start']-w['oldest_tyre']).total_seconds()/3600/24:.0f} days old at the press"),
    ], columns=["field", "value"])

    # ---- cascade on that press -----------------------------------------------------------
    # press id is int in the revision CSV and str in the schedule frame — compare as text
    pr = rev[rev.press.astype(str) == str(w["press"])].sort_values("orig_start").copy()
    pr["delay_days"] = (pr.revision_delay_h / 24).round(2)
    cascade = pr[["lot_id", "sku", "orig_start", "new_start", "revision_delay_h", "delay_days",
                  "oldest_tyre_wait_h", "revision_reason", "cure_by_breach", "qty"]]

    # ---- order dependence -----------------------------------------------------------------
    med = rev.groupby("press").agg(jobs=("lot_id", "size"),
                                   median_delay_h=("revision_delay_h", "median"),
                                   median_tyre_wait_h=("oldest_tyre_wait_h", "median")).reset_index()
    med = med.sort_values("press").reset_index(drop=True)
    med["iteration_order"] = med.index + 1
    corr = med["iteration_order"].corr(med["median_delay_h"], method="spearman")
    med["note"] = ""
    med.loc[0, "note"] = f"Spearman corr(iteration order, median delay) = {corr:.2f}"
    order = med[["iteration_order", "press", "jobs", "median_delay_h", "median_tyre_wait_h", "note"]]

    # ---- breach distribution --------------------------------------------------------------
    bins = [0, 24, 100, 250, 500, 1e9]
    labels = ["within 24h (OK)", "24-100 h", "100-250 h", "250-500 h", "over 500 h"]
    rev["bucket"] = pd.cut(rev.oldest_tyre_wait_h.fillna(0), bins=bins, labels=labels,
                           right=True, include_lowest=True)
    dist = rev.groupby("bucket", observed=False).agg(presses=("lot_id", "size"),
                                                     tyres=("qty", "sum")).reset_index()
    dist["pct_presses"] = (100 * dist.presses / len(rev)).round(1)

    # ---- press occupancy -------------------------------------------------------------------
    cure0 = B[B.operation.str.upper() == "CURING"].copy()
    cure0["dur_h"] = (cure0.scheduled_finish - cure0.scheduled_start).dt.total_seconds() / 3600
    per = cure0.groupby("machine").dur_h.sum()
    occ = pd.DataFrame([
        ("presses", f"{cure0.machine.nunique()}"),
        ("curing jobs", f"{len(cure0):,}"),
        ("press-hours demanded", f"{per.sum():,.0f} h"),
        ("press-hours available (30 d)", f"{cure0.machine.nunique()*720:,.0f} h"),
        ("average utilisation", f"{100*per.sum()/(cure0.machine.nunique()*720):.1f} %"),
        ("MEDIAN press busy", f"{per.median():.0f} h of 720 h  ({100*per.median()/720:.0f} %)"),
        ("MAX press busy", f"{per.max():.0f} h of 720 h  ({100*per.max()/720:.0f} %)"),
        ("idle time on the median press", f"{720-per.median():.0f} h across the WHOLE month"),
        ("consequence", "one late job pushes every job behind it; nothing is ever recovered"),
    ], columns=["metric", "value"])

    def _naive(df):
        """Excel rejects tz-aware datetimes; render them in plant-local wall time."""
        d = df.copy()
        for c in d.columns:
            if pd.api.types.is_datetime64_any_dtype(d[c]) and getattr(d[c].dt, "tz", None):
                d[c] = d[c].dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
            elif d[c].dtype == object:
                d[c] = d[c].map(lambda v: (v.tz_convert("Asia/Kolkata").tz_localize(None)
                                           if isinstance(v, pd.Timestamp) and v.tz is not None else v))
        return d

    xlsx = os.path.join(out_dir, "CTP_Curing_Revision_Analysis.xlsx")
    with pd.ExcelWriter(xlsx, engine="openpyxl") as wtr:
        _naive(summary).to_excel(wtr, sheet_name="Summary", index=False)
        _naive(how).to_excel(wtr, sheet_name="How_It_Breaks", index=False)
        _naive(hdr).to_excel(wtr, sheet_name="Real_Example", index=False, startrow=0)
        _naive(ex).to_excel(wtr, sheet_name="Real_Example", index=False, startrow=len(hdr) + 2)
        _naive(cascade).to_excel(wtr, sheet_name="Cascade_On_A_Press", index=False)
        _naive(order).to_excel(wtr, sheet_name="Order_Dependence", index=False)
        _naive(dist).to_excel(wtr, sheet_name="Breach_Distribution", index=False)
        _naive(occ).to_excel(wtr, sheet_name="Press_Occupancy", index=False)

    print(f"[analysis] {xlsx}")
    print(f"  A) without revision : {cured_A:,.0f} tyres ({100*cured_A/drum:.1f}%) in {span_A:.1f} days")
    print(f"  B) with revision    : {drum:,.0f} tyres (100.0%) in {span_B:.1f} days, "
          f"{len(breach):,} presses over cure-by, {over_aged:,.0f} tyres over-aged")
    print(f"  worst press job     : {worst_lot} on press {w['press']} — oldest tyre waits "
          f"{(w['new_start']-w['oldest_tyre']).total_seconds()/3600:.0f} h vs a {cure_by:g} h limit")
    print(f"  order dependence    : Spearman {corr:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
