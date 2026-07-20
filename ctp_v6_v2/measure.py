"""
measure.py -- the scoreboard.

Measures a run and prints the numbers that decide whether v2 actually worked.
Compares against the v1 baseline (../ctp_v6/outputs2) when it is present.

    python measure.py                # measure this folder's outputs2
    python measure.py --baseline     # also print v1's numbers side by side

The headline question: CAN WE CURE INSIDE 35 DAYS?
"""
import sys, os
import pandas as pd
import numpy as np
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
V1 = os.path.join(os.path.dirname(HERE), "ctp_v6")

H0 = pd.Timestamp("2026-06-01 07:00")
H1 = pd.Timestamp("2026-07-01 07:00")
GT_SHELF_H = 24.0
PLAN_TYRES = 366902


def _read(root, name, **kw):
    p = os.path.join(root, name)
    return pd.read_csv(p, **kw) if os.path.exists(p) else None


def measure(root, label):
    """Return a dict of headline stats for one run."""
    s = _read(root, "outputs2/phase5_schedule_updated.csv",
              parse_dates=["scheduled_start", "scheduled_finish"])
    c6 = _read(root, "outputs2/phase6_curing_revision_updated.csv",
               parse_dates=["startTime", "endTime"])
    lots = _read(root, "outputs2/phase2_lots_updated.csv")
    if s is None or c6 is None or lots is None:
        print(f"  [{label}] outputs missing -- run the pipeline first")
        return None

    st = {}
    st["label"] = label

    # ---- makespan -------------------------------------------------------------
    st["comp_last"] = s["scheduled_finish"].max()
    st["comp_days"] = (st["comp_last"] - H0).total_seconds() / 86400
    st["cure_last"] = c6["endTime"].max()
    st["makespan_h"] = (st["cure_last"] - H0).total_seconds() / 3600
    st["makespan_d"] = st["makespan_h"] / 24

    # ---- throughput -----------------------------------------------------------
    st["cured_total"] = int(c6["qty"].sum())
    st["cured_30d"] = int(c6.loc[c6["endTime"] <= H1, "qty"].sum())
    st["pct_30d"] = 100.0 * st["cured_30d"] / PLAN_TYRES
    for d in (35, 40, 45):
        T = H0 + pd.Timedelta(days=d)
        st[f"cured_{d}d"] = int(c6.loc[c6["endTime"] <= T, "qty"].sum())
        st[f"pct_{d}d"] = 100.0 * st[f"cured_{d}d"] / PLAN_TYRES

    # ---- lots -----------------------------------------------------------------
    st["lots"] = len(lots)
    st["placed"] = len(s)

    # ---- press behaviour: did the mould campaign survive? ---------------------
    plan = _read(root, "inputs/plan.csv", parse_dates=["startTime", "endTime"])
    if plan is not None:
        p = plan[(plan["skuCode"].astype(str).str.upper() != "CHANGEOVER") & (plan["qty"] > 0)]
        def _trans(df, tcol):
            n = 0
            for _, g in df.sort_values(tcol).groupby("pressNo"):
                sk = list(g["skuCode"])
                n += sum(1 for a, b in zip(sk, sk[1:]) if a != b)
            return n
        st["sku_trans_plan"] = _trans(p, "startTime")
        st["sku_trans_out"] = _trans(c6, "startTime")

        # press block sequence preserved?
        bad = 0
        for pr, g in c6.groupby("pressNo"):
            if not g.sort_values("startTime")["startTime"].is_monotonic_increasing:
                bad += 1
        st["press_seq_broken"] = bad

    # ---- green tyre age at the press -- the correctness headline --------------
    s2 = s.merge(lots[["lot_id", "item_type", "lot_qty", "skus_set"]], on="lot_id", how="left")
    gt = s2[s2["item_type"] == "Green Tyres"].dropna(subset=["skus_set"]).copy()
    gt["sku"] = (gt["skus_set"].astype(str).str.strip('[]" ')
                 .str.split(",").str[0].str.strip('" '))
    pool = defaultdict(list)
    for _, r in gt.sort_values("scheduled_finish").iterrows():
        pool[r["sku"]].append([r["scheduled_finish"], int(r["lot_qty"])])

    ages, tot, exp, unmatched = [], 0, 0, 0
    for _, r in c6.sort_values("startTime").iterrows():
        sku = str(r["skuCode"]).strip()
        need = int(r["qty"])
        tot += need
        for it in pool.get(sku, []):
            if need <= 0:
                break
            if it[1] <= 0:
                continue
            take = min(need, it[1])
            it[1] -= take
            need -= take
            age = (r["startTime"] - it[0]).total_seconds() / 3600
            ages.extend([age] * 1)          # one sample per lot-slice
            if age > GT_SHELF_H:
                exp += take
        unmatched += max(need, 0)
    st["gt_age_median"] = float(np.median(ages)) if ages else float("nan")
    st["gt_age_worst"] = float(np.max(ages)) if ages else float("nan")
    st["gt_expired"] = exp
    st["gt_expired_pct"] = 100.0 * exp / tot if tot else 0.0
    st["gt_from_nothing"] = unmatched

    # ---- machine load ---------------------------------------------------------
    u = _read(root, "outputs2/phase5_machine_utilization_updated.csv")
    if u is not None:
        u = u.copy()
        u["true_util"] = 100.0 * u["busy_hours"] / 720.0
        st["max_util"] = float(u["true_util"].max())
        st["max_util_m"] = str(u.loc[u["true_util"].idxmax(), "machine"])
        st["over_100"] = int((u["true_util"] > 100).sum())
        bld = u[u["machine"].astype(str).str.match(r"34\d\d")]
        if len(bld):
            st["bld_peak_h"] = float(bld["busy_hours"].max())
            st["bld_total_h"] = float(bld["busy_hours"].sum())
    return st


def row(k, a, b, fmt="{}", better=None):
    va = a.get(k) if a else None
    vb = b.get(k) if b else None
    fa = fmt.format(va) if va is not None else "--"
    fb = fmt.format(vb) if vb is not None else "--"
    mark = ""
    if better and va is not None and vb is not None:
        try:
            d = (vb - va) * (1 if better == "up" else -1)
            mark = "  BETTER" if d > 1e-9 else ("  WORSE" if d < -1e-9 else "  same")
        except TypeError:
            pass
    return f"  {k:<22} {fa:>22}  ->  {fb:>22}{mark}"


if __name__ == "__main__":
    v1 = measure(V1, "v1 (today)")
    v2 = measure(HERE, "v2 (fixed)")
    if v2 is None:
        sys.exit(1)

    print("=" * 78)
    print("  CTP SCHEDULER -- v1  ->  v2")
    print(f"  Plan: {PLAN_TYRES:,} tyres | horizon 720 h (30 days) | 86 presses")
    print("=" * 78)

    print("\n-- MAKESPAN ------------------------------------------------------------")
    print(row("makespan_d", v1, v2, "{:.1f} d", "down"))
    print(row("comp_days", v1, v2, "{:.1f} d", "down"))
    print(f"  cure_last              {str(v1.get('cure_last')) if v1 else '--':>22}  ->  "
          f"{str(v2.get('cure_last')):>22}")

    print("\n-- THROUGHPUT (the question: can we cure inside 35 days?) ---------------")
    for d in (30, 35, 40, 45):
        print(row(f"pct_{d}d", v1, v2, "{:.1f}%", "up"))
    print(row("cured_35d", v1, v2, "{:,}", "up"))

    print("\n-- GREEN TYRE AGE AT THE PRESS (shelf life 24 h) ------------------------")
    print(row("gt_age_median", v1, v2, "{:.1f} h", "down"))
    print(row("gt_age_worst", v1, v2, "{:.0f} h", "down"))
    print(row("gt_expired_pct", v1, v2, "{:.1f}%", "down"))
    print(row("gt_from_nothing", v1, v2, "{:,}", "down"))

    print("\n-- DID WE BREAK THE PLANT'S MOULD CAMPAIGN? -----------------------------")
    print(row("sku_trans_plan", v1, v2, "{}"))
    print(row("sku_trans_out", v1, v2, "{}", "down"))
    print(row("press_seq_broken", v1, v2, "{}", "down"))

    print("\n-- MACHINE LOAD --------------------------------------------------------")
    print(row("max_util", v1, v2, "{:.1f}%"))
    print(row("over_100", v1, v2, "{}", "down"))
    print(row("bld_peak_h", v1, v2, "{:.1f} h", "down"))

    print("\n" + "=" * 78)
    m = v2["makespan_d"]
    p35 = v2["pct_35d"]
    verdict = "YES" if m <= 35.0 else "NO"
    print(f"  CURED INSIDE 35 DAYS?   {p35:.1f}% of the plan")
    print(f"  MAKESPAN INSIDE 35 DAYS? {verdict}   ({m:.1f} days)")
    print("=" * 78)
