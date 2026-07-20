"""
export_schedule.py — the plain output schedule, as v6 produces it.

No on-time / curable / fed-press reporting. Just:

  Schedule             every placed lot + the revised curing jobs
  Machine_Utilization  booked hours, lots, % of the schedule span, per machine
  Over_30_Days         items whose production span (first start -> last finish) exceeds
                       30 days — the things that stretch the plan
  Summary              counts and span

Usage:  python export_schedule.py <run_dir> [out_dir]
"""
from __future__ import annotations
import os
import sys
import pandas as pd

SPAN_LIMIT_D = 30.0


def main() -> int:
    run_dir = sys.argv[1] if len(sys.argv) > 1 else "run_june_v6"
    out_dir = sys.argv[2] if len(sys.argv) > 2 else os.path.join(run_dir, "final")
    o2 = os.path.join(run_dir, "outputs2")
    os.makedirs(out_dir, exist_ok=True)

    s = pd.read_csv(os.path.join(o2, "phase5_schedule_updated.csv"))
    for c in ("scheduled_start", "scheduled_finish"):
        s[c] = pd.to_datetime(s[c], errors="coerce", utc=True)

    cols = ["lot_id", "item", "item_type", "sku", "operation", "department", "machine",
            "scheduled_start", "scheduled_finish", "duration_h", "qty", "uom", "status"]
    sched = s.reindex(columns=[c for c in cols if c in s.columns]) \
             .sort_values(["scheduled_start", "machine", "lot_id"], kind="stable")

    lo, hi = s["scheduled_start"].min(), s["scheduled_finish"].max()
    span_h = (hi - lo).total_seconds() / 3600.0

    # ---- machine utilisation ----------------------------------------------------------
    prod = s[s["operation"].astype(str).str.upper() != "CURING"]
    util = (prod.groupby(["operation", "machine"])
                .agg(lots=("lot_id", "size"), booked_h=("duration_h", "sum"))
                .reset_index())
    util["util_pct"] = (100.0 * util["booked_h"] / span_h).round(1)
    util["booked_h"] = util["booked_h"].round(1)
    util = util.sort_values("util_pct", ascending=False)

    # presses reported separately: their "duration" is cure time, not machine load
    press = (s[s["operation"].astype(str).str.upper() == "CURING"]
             .groupby("machine").agg(jobs=("lot_id", "size"),
                                     tyres=("qty", "sum"),
                                     booked_h=("duration_h", "sum")).reset_index())
    press["util_pct"] = (100.0 * press["booked_h"] / span_h).round(1)
    press["booked_h"] = press["booked_h"].round(1)
    press = press.sort_values("util_pct", ascending=False)

    # ---- items taking more than 30 days ----------------------------------------------
    g = prod.groupby(["item", "item_type", "operation"]).agg(
        lots=("lot_id", "size"),
        first_start=("scheduled_start", "min"),
        last_finish=("scheduled_finish", "max"),
        total_h=("duration_h", "sum"),
        total_qty=("qty", "sum"))
    g["span_days"] = ((g["last_finish"] - g["first_start"]).dt.total_seconds() / 86400.0).round(2)
    g["total_h"] = g["total_h"].round(1)
    over = g[g["span_days"] > SPAN_LIMIT_D].sort_values("span_days", ascending=False).reset_index()

    summary = pd.DataFrame([
        ("schedule starts", lo),
        ("schedule ends", hi),
        ("span (days)", round(span_h / 24.0, 2)),
        ("lots placed", int((s["status"] == "PLACED").sum())),
        ("curing jobs", int((s["operation"].astype(str).str.upper() == "CURING").sum())),
        ("tyres (curing qty)", int(s.loc[s["operation"].astype(str).str.upper() == "CURING", "qty"].sum())),
        ("machines used", int(prod["machine"].nunique())),
        (f"items with span > {SPAN_LIMIT_D:.0f} days", len(over)),
        ("busiest machine", f"{util.iloc[0]['machine']} ({util.iloc[0]['util_pct']}%)" if len(util) else "-"),
    ], columns=["metric", "value"])

    def _naive(df):
        """Excel rejects tz-aware datetimes. Render them in plant-local (IST) wall time."""
        d = df.copy()
        for c in d.columns:
            if pd.api.types.is_datetime64_any_dtype(d[c]) and getattr(d[c].dt, "tz", None):
                d[c] = d[c].dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
        return d

    summary["value"] = summary["value"].astype(str)
    xlsx = os.path.join(out_dir, "CTP_Schedule.xlsx")
    with pd.ExcelWriter(xlsx, engine="openpyxl") as w:
        summary.to_excel(w, sheet_name="Summary", index=False)
        _naive(sched).to_excel(w, sheet_name="Schedule", index=False)
        util.to_excel(w, sheet_name="Machine_Utilization", index=False)
        press.to_excel(w, sheet_name="Press_Utilization", index=False)
        _naive(over).to_excel(w, sheet_name="Over_30_Days", index=False)

    sched.to_csv(os.path.join(out_dir, "schedule.csv"), index=False)
    print(f"[export] {xlsx}")
    print(f"  Schedule            {len(sched):>7} rows   span {span_h/24:.1f} d "
          f"({lo:%Y-%m-%d} -> {hi:%Y-%m-%d})")
    print(f"  Machine_Utilization {len(util):>7} rows")
    print(f"  Press_Utilization   {len(press):>7} rows")
    print(f"  Over_30_Days        {len(over):>7} items")
    if len(over):
        print("  worst spans:")
        for r in over.head(6).itertuples():
            print(f"    {r.item:<22} {r.operation:<20} {r.span_days:6.1f} d "
                  f"({r.lots} lots, {r.total_h:.0f} h)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
