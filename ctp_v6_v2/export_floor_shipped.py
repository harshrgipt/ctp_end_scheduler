"""Package the SHIPPED floor schedule (Fix 1 takt-spread ON, 37.02 d) from the current
outputs2/ into one clean workbook. Reads the existing shipped run -- does NOT re-run."""
import os
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
O = os.path.join(HERE, "outputs2")
OUT = os.path.join(os.path.dirname(HERE), "CTP_FLOOR_SCHEDULE_shipped_20260720")
os.makedirs(OUT, exist_ok=True)
H0 = pd.Timestamp("2026-06-01 07:00")

fs = pd.read_csv(os.path.join(O, "phase5_floor_schedule_updated.csv"),
                 parse_dates=["start_time", "end_time"])
cure = pd.read_csv(os.path.join(O, "phase6_curing_revision_updated.csv"),
                   parse_dates=["startTime", "endTime"])

# ---- KPIs ----
makespan = round((cure.endTime.max() - cure.startTime.min()).total_seconds() / 86400, 2)
q = pd.to_numeric(cure.qty, errors="coerce").fillna(0)
a = pd.to_numeric(cure.green_age_h, errors="coerce")
ok = a.notna() & (q > 0)
over24 = round(100 * q[ok & (a > 24)].sum() / q[ok].sum(), 2)
bld = fs[fs.department == "BUILDING"].copy()
code = bld["item"].str.extract(r"(\d{3,4})")[0]
mpc = bld.assign(code=code).groupby("code")["machine"].nunique()
summary = pd.DataFrame({
    "metric": ["makespan (days)", "GT cured", "GT over-24h before cure (%)",
               "median green age (h)", "building machines", "mean machines / GT code",
               "building changeovers", "presses used", "config"],
    "value": [makespan, f"{int(q.sum()):,}", over24, round(float(a[ok].median()), 1),
              bld.machine.nunique(), round(mpc.mean(), 2),
              int((bld.sort_values(['machine', 'start_time']).groupby('machine')['item']
                   .apply(lambda s: (s != s.shift()).sum() - 1).clip(lower=0)).sum()),
              cure.pressNo.nunique(),
              "takt_spread ON (Fix1), converge OFF, balance ON, chrono ON"]})

# ---- curing / press schedule ----
cur = cure.sort_values(["pressNo", "startTime"]).copy()
cur["day"] = cur["date"]
cur = cur[["date", "shift", "pressNo", "skuCode", "qty", "cycleTime",
           "startTime", "endTime", "green_age_h", "kit_status", "remarks"]].round({"green_age_h": 1})

# ---- floor schedule by department ----
def fmt(df):
    df = df.sort_values(["department", "machine", "start_time"]).copy()
    for c in ("start_time", "end_time"):
        df[c] = df[c].dt.strftime("%Y-%m-%d %H:%M")
    return df[["date", "shift", "department", "process", "machine", "item", "item_type",
               "start_time", "end_time", "produce_qty", "UOM", "lot_id"]]

building = fmt(fs[fs.department == "BUILDING"])
components = fmt(fs[~fs.department.isin(["BUILDING", "CURING"])])

# ---- machine load ----
fs["h"] = (fs.end_time - fs.start_time).dt.total_seconds() / 3600
ml = (fs[fs.department != "CURING"].groupby(["department", "machine"])
      .agg(lots=("lot_id", "size"), busy_h=("h", "sum"),
           items=("item", "nunique"), first=("start_time", "min"),
           last=("end_time", "max")).reset_index().round({"busy_h": 1}))
ml["util_%"] = (100 * ml.busy_h / ((ml["last"] - ml["first"]).dt.total_seconds() / 3600
                                   ).replace(0, np.nan)).round(1)

X = os.path.join(OUT, "CTP_FLOOR_SCHEDULE_shipped_37.02d.xlsx")
with pd.ExcelWriter(X, engine="openpyxl") as w:
    summary.to_excel(w, sheet_name="00_SUMMARY", index=False)
    cur.to_excel(w, sheet_name="01_CURING_press_schedule", index=False)
    building.to_excel(w, sheet_name="02_BUILDING_schedule", index=False)
    components.to_excel(w, sheet_name="03_COMPONENT_schedule", index=False)
    ml.to_excel(w, sheet_name="04_MACHINE_LOAD", index=False)

# also drop the raw full floor schedule as CSV
fmt(fs[fs.department != "CURING"]).to_csv(os.path.join(OUT, "floor_schedule_full.csv"), index=False)
cur.to_csv(os.path.join(OUT, "curing_press_schedule.csv"), index=False)
print(f"makespan {makespan} d | over-24h {over24}% | {int(q.sum()):,} GT | {len(fs):,} floor rows")
print("wrote", X)
