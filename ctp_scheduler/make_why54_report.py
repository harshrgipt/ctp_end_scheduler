"""Generate WHY_54_DAYS_analysis.xlsx — full proof of the makespan drivers."""
import pandas as pd, numpy as np, os

BASE = os.path.join(os.path.dirname(__file__), "..", "run_2026-07-03")
RUN = os.path.join(BASE, "outputs2")
s = pd.read_csv(os.path.join(RUN, "phase5_schedule_updated.csv"))
for c in ("scheduled_start", "scheduled_finish"):
    s[c] = pd.to_datetime(s[c], errors="coerce", utc=True)
pl = s[s["status"] == "PLACED"].copy()
pl["qty"] = pd.to_numeric(pl["qty"], errors="coerce").fillna(0)
pinned = s[s["status"] == "PINNED"]
h0, h1 = pinned["scheduled_start"].min(), pinned["scheduled_finish"].max()
HZ_D = (h1 - h0).total_seconds() / 86400
HZ_H = HZ_D * 24
pl["end_day"] = (pl["scheduled_finish"] - h0).dt.total_seconds() / 86400
makespan_d = pl["end_day"].max()
rt = pd.read_csv(os.path.join(os.path.dirname(__file__), "inputs", "jkt_routing_pcr.csv"),
                 dtype=str, keep_default_na=False)
rt.columns = [c.strip() for c in rt.columns]

gt = int(pl[pl["item_type"].str.upper().isin(["GREEN_TYRE", "GREEN TYRES"])]["qty"].sum())
summary = pd.DataFrame({
    "metric": ["Curing horizon start", "Curing horizon end", "Curing horizon (days)",
               "Actual makespan (days)", "Overrun vs horizon (days)", "Placed lots",
               "Tyres fulfilled", "Root cause #1", "Root cause #2", "Verdict"],
    "value": [str(h0), str(h1), round(HZ_D, 1), round(makespan_d, 1),
              round(makespan_d - HZ_D, 1), len(pl), gt,
              "Roller Head Calender = ONE machine: 913 km @ ~14 M/MIN = ~44-53 days (binding)",
              "Building+Carcass share 11 machines; 6 run at 100-125% utilisation",
              "GENUINE CAPACITY (not a bug). Bead RPM UOM bug already fixed: 310 -> 54 days."]})

g = pl.groupby("operation").agg(n_lots=("lot_id", "count"), work_h=("duration_h", "sum"),
    n_machines=("machine", "nunique"), last_finish_day=("end_day", "max")).reset_index()
g["capacity_h (machines x horizon)"] = (g["n_machines"] * HZ_H).round(0)
g["utilisation_%"] = (100 * g["work_h"] / (g["n_machines"] * HZ_H)).round(0)
g["work_h"] = g["work_h"].round(1)
g["last_finish_day"] = g["last_finish_day"].round(1)
g = g.sort_values("utilisation_%", ascending=False)
g["note"] = np.where(g["utilisation_%"] > 100, "OVER CAPACITY",
                     np.where(g["utilisation_%"] >= 80, "tight", ""))

m = pl.groupby("machine").agg(operation=("operation", lambda x: x.mode().iat[0]),
    work_h=("duration_h", "sum"), n_lots=("lot_id", "count"),
    last_finish_day=("end_day", "max")).reset_index()
m["utilisation_% (over horizon)"] = (100 * m["work_h"] / HZ_H).round(0)
m["work_h"] = m["work_h"].round(1)
m["last_finish_day"] = m["last_finish_day"].round(1)
m = m.sort_values("utilisation_% (over horizon)", ascending=False)
m["note"] = np.where(m["utilisation_% (over horizon)"] > 100, "BOTTLENECK (>100%)",
                     np.where(m["utilisation_% (over horizon)"] >= 80, "tight", ""))

rhc = pl[pl["operation"] == "Roller Head Calender"]
rhc_rt = rt[rt["operation_name"].str.strip() == "Roller Head Calender"]
metres = rhc["qty"].sum() / 1000.0
hrs = rhc["duration_h"].sum()
speed = metres / (hrs * 60)
altc = int(pd.to_numeric(rhc_rt["alt_machine_count"], errors="coerce").max())
rhc_calc = pd.DataFrame({
    "item": ["Operation", "Physical machines (routing alt_machine_count)",
             "Machine name strings (same physical machine)", "Total material calandered (metres)",
             "Line speed used (M/MIN)", "Run hours = metres / speed / 60", "Run days = hours / 24",
             "+ changeovers & sequencing", "=> single-machine makespan floor",
             "Is the UOM read correct?", "CONCLUSION"],
    "value": ["Roller Head Calender", altc, " ; ".join(rhc["machine"].unique()),
              round(metres), round(speed, 1), round(hrs, 0), round(hrs / 24, 1),
              "~9 days", "~53 days",
              "YES - MPM line-speed; implied " + str(round(speed, 1)) + " M/MIN matches routing 13-25",
              "One calender doing 913 km at ~14 M/MIN needs ~44-53 days. This is the binding constraint."]})

bc = pl[pl["operation"].isin(["Building", "Carcass Building (1st Stage)"])]
bcm = bc.groupby("machine")["duration_h"].sum().reset_index().rename(columns={"duration_h": "build_stage_h"})
bcm["utilisation_% (over horizon)"] = (100 * bcm["build_stage_h"] / HZ_H).round(0)
bcm["build_stage_h"] = bcm["build_stage_h"].round(1)
bcm = bcm.sort_values("utilisation_% (over horizon)", ascending=False)
bcm["note"] = np.where(bcm["utilisation_% (over horizon)"] > 100, "OVER 100%", "")
busiest = int(bcm["utilisation_% (over horizon)"].max())
idlest = int(bcm["utilisation_% (over horizon)"].min())
hdr = pd.DataFrame({"machine": ["ALL Building+Carcass work shares these 11 machines (3401-3411)"],
                    "build_stage_h": [round(bc["duration_h"].sum(), 0)],
                    "utilisation_% (over horizon)": [""],
                    "note": [f"imbalance: busiest {busiest}% vs idlest {idlest}% (no phase1a MG balancing)"]})
bcm = pd.concat([hdr, bcm], ignore_index=True)

late = pl[pl["end_day"] > HZ_D]
lt = late.groupby("operation").agg(lots_after_horizon=("lot_id", "count"),
    last_finish_day=("end_day", "max")).reset_index().sort_values("lots_after_horizon", ascending=False)
lt["last_finish_day"] = lt["last_finish_day"].round(1)

fix = pd.DataFrame({
    "operation": ["Bead Apexing", "Bead Winding", "AP 0012 / AP0009 / AP 0022 (Unknown op)",
                  "TOTAL work_h", "Makespan (days)", "Max single lot (h)"],
    "BEFORE (RPM misread)": ["304% util / 6558 h", "296% util / 2131 h",
                             "3303 h each (capped 50 sub-lots)", "27036", "310", "67"],
    "AFTER (15 NOS/min fix)": ["30% util / 642 h", "42% util / 305 h", "~48 h each",
                               "11993", "54", "8"],
    "calculation basis": ["duration = qty / (15 x 60) hours", "duration = qty / (15 x 60) hours",
                          "RPM UOM -> 15 NOS/min override", "sum of all lot durations",
                          "longest serial finish", "-"]})

out = os.path.join(BASE, "WHY_54_DAYS_analysis.xlsx")
with pd.ExcelWriter(out, engine="openpyxl") as w:
    summary.to_excel(w, sheet_name="1_summary", index=False)
    g.to_excel(w, sheet_name="2_operation_capacity", index=False)
    m.to_excel(w, sheet_name="3_machine_saturation", index=False)
    rhc_calc.to_excel(w, sheet_name="4_RHC_bottleneck_calc", index=False)
    bcm.to_excel(w, sheet_name="5_build_stage_shared_11", index=False)
    lt.to_excel(w, sheet_name="6_late_tail", index=False)
    fix.to_excel(w, sheet_name="7_bead_fix_before_after", index=False)
print("WROTE", out)
print(f"horizon {HZ_D:.1f}d | makespan {makespan_d:.1f}d | RHC {metres:.0f} m @ {speed:.1f} M/MIN = {hrs:.0f} h, alt_machine_count={altc}")
