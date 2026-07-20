"""GT-bank / TBM-idle / first-new-tyre metrics. Identical maths for every variant."""
import sys, json, os
import pandas as pd, numpy as np
R = sys.argv[1].rstrip("/") + "/outputs2/"
TAG = sys.argv[2] if len(sys.argv) > 2 else "run"
H0 = pd.Timestamp("2026-06-01 07:00")

sch = pd.read_csv(R + "phase5_schedule_updated.csv", parse_dates=["scheduled_start", "scheduled_finish"])
cure = pd.read_csv(R + "phase6_curing_revision_updated.csv", parse_dates=["startTime", "endTime"])
lots = pd.read_csv(R + "phase2_lots_updated.csv")
qty = dict(zip(lots["lot_id"], pd.to_numeric(lots["lot_qty"], errors="coerce").fillna(0)))

K = {"tag": TAG}
b = sch[sch["department"].astype(str).str.upper().str.contains("BUILD")].copy()
b["qty"] = b["lot_id"].map(qty).fillna(0.0)

# opening green-tyre WIP that phase6/F5 actually seeded (independent of phase1c)
seed = 0.0
p = R + "phase6_wip_reconciliation.csv"
if os.path.exists(p):
    seed = float(pd.read_csv(p)["f5_seeded"].sum())
K["f5_seeded_gt"] = round(seed, 0)
K["gt_built_total"] = round(float(b["qty"].sum()), 0)

# ---- first NEW green tyre off a TBM ----
K["first_new_gt_h"] = round((b["scheduled_finish"].min() - H0).total_seconds() / 3600, 2)

# ---- green-tyre bank over time: seed + built(<=t) - cured(<=t) ----
sup = b[["scheduled_finish", "qty"]].rename(columns={"scheduled_finish": "t"})
dem = cure[["startTime", "qty"]].rename(columns={"startTime": "t"})
dem["qty"] = -pd.to_numeric(dem["qty"], errors="coerce").fillna(0.0)
ev = pd.concat([sup, dem]).sort_values("t")
ev["bank"] = seed + ev["qty"].cumsum()
neg = ev[ev["bank"] < 0]
K["gt_bank_negative_h"] = (round((neg["t"].iloc[0] - H0).total_seconds() / 3600, 2)
                           if len(neg) else None)
w72 = ev[ev["t"] <= H0 + pd.Timedelta(hours=72)]
K["gt_worst_deficit_72h"] = round(-min(0.0, float(w72["bank"].min())), 0) if len(w72) else 0
K["gt_worst_deficit_all"] = round(-min(0.0, float(ev["bank"].min())), 0)

# ---- TBM idle in the first 48 h ----
for W in (24, 48):
    lo, hi = H0, H0 + pd.Timedelta(hours=W)
    ov = (b["scheduled_finish"].clip(upper=hi) - b["scheduled_start"].clip(lower=lo))
    busy = ov.dt.total_seconds().clip(lower=0).sum() / 3600
    nm = b["machine"].nunique()
    K[f"tbm_busy_h_first{W}"] = round(busy, 1)
    K[f"tbm_idle_h_first{W}"] = round(W * nm - busy, 1)
    K[f"tbm_util_pct_first{W}"] = round(100 * busy / (W * nm), 1)
K["tbm_machines"] = int(b["machine"].nunique())
print(json.dumps(K, indent=1))
