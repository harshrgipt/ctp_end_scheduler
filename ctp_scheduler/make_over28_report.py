"""
make_over28_report.py — deep capacity analysis: which operations / components need
more than 28 days of production time, with real demand, line speed and full calcs.

days_continuous = total_work_hours / (n_machines * 24)   # 24/7 running
Durations already use the corrected rates (bead 15 NOS/min fix). Rates shown are the
routing proc_time / proc_time_UOM. Output: run_2026-07-03/OVER_28_DAYS_components.xlsx
"""
import pandas as pd, numpy as np, os, re

HORIZON_D = 28.0
BASE = os.path.join(os.path.dirname(__file__), "..", "run_2026-07-03")
RUN = os.path.join(BASE, "outputs2")

s = pd.read_csv(os.path.join(RUN, "phase5_schedule_updated.csv"))
pl = s[s["status"] == "PLACED"].copy()
pl["qty"] = pd.to_numeric(pl["qty"], errors="coerce").fillna(0)
pl["duration_h"] = pd.to_numeric(pl["duration_h"], errors="coerce").fillna(0)

def _phys(m):
    """Normalise a machine string to its physical id: the numeric code, so
    '1101' and 'RH Calender PCR (1101)' collapse to the same physical machine."""
    nums = re.findall(r"\d+", str(m))
    return nums[-1] if nums else str(m).strip().strip('"')

pl["phys_machine"] = pl["machine"].map(_phys)

rt = pd.read_csv(os.path.join(os.path.dirname(__file__), "inputs", "jkt_routing_pcr.csv"),
                 dtype=str, keep_default_na=False)
rt.columns = [c.strip() for c in rt.columns]
rt["proc_time"] = pd.to_numeric(rt["proc_time"], errors="coerce")

# representative rate + UOM per operation (median proc_time, dominant UOM)
op_rate = rt.groupby("operation_name").agg(
    proc_time_med=("proc_time", "median"),
    uom=("proc_time_UOM", lambda x: x.mode().iat[0] if len(x.mode()) else ""),
    n_mach_routing=("alt_machine_count", lambda x: pd.to_numeric(x, errors="coerce").max())).reset_index()
op_rate["operation_name"] = op_rate["operation_name"].str.strip()
rate_map = op_rate.set_index("operation_name")[["proc_time_med", "uom"]].to_dict("index")

# human-readable rate string
_BEAD = {"BEAD APEXING", "BEAD WINDING"}
def rate_str(op):
    o = str(op).strip()
    if o.upper() in _BEAD or (rate_map.get(o, {}).get("uom", "").upper() == "RPM"):
        return "15 NOS/MIN (plant rate; routing RPM is a mislabel)"
    r = rate_map.get(o)
    if not r or pd.isna(r["proc_time_med"]):
        return "(no routing rate)"
    return f"{r['proc_time_med']:.2f} {r['uom']}"

# ---------- Sheet 1: OPERATION capacity (all ops, days_continuous) ----------
g = pl.groupby("operation").agg(
    n_lots=("lot_id", "count"), total_qty=("qty", "sum"),
    uom=("uom", lambda x: x.mode().iat[0] if len(x.mode()) else ""),
    work_h=("duration_h", "sum"), n_machines=("phys_machine", "nunique")).reset_index()
g["line_speed / rate"] = g["operation"].map(rate_str)
g["days_continuous = work_h/(mach*24)"] = (g["work_h"] / (g["n_machines"] * 24)).round(1)
g["exceeds_28d"] = np.where(g["days_continuous = work_h/(mach*24)"] > HORIZON_D, "YES  <== BOTTLENECK", "")
g["total_qty"] = g["total_qty"].round(0)
g["work_h"] = g["work_h"].round(1)
g = g.sort_values("days_continuous = work_h/(mach*24)", ascending=False)
g = g[["operation", "n_lots", "total_qty", "uom", "line_speed / rate", "n_machines",
       "work_h", "days_continuous = work_h/(mach*24)", "exceeds_28d"]]

# ---------- Sheet 2: BUILD stage combined (Building+Carcass share 11 machines) ----------
bc = pl[pl["operation"].isin(["Building", "Carcass Building (1st Stage)"])]
bc_h = bc["duration_h"].sum()
bc_m = bc["phys_machine"].nunique()
build = pd.DataFrame({
    "item": ["Building work (h)", "Carcass Building work (h)", "COMBINED work (h)",
             "Shared physical machines", "days_continuous = combined_h/(mach*24)",
             "vs 28-day window"],
    "value": [round(pl[pl["operation"] == "Building"]["duration_h"].sum(), 0),
              round(pl[pl["operation"] == "Carcass Building (1st Stage)"]["duration_h"].sum(), 0),
              round(bc_h, 0), bc_m, round(bc_h / (bc_m * 24), 1),
              "27.3 d — just under 28, but the imbalance (busiest machine 125%) pushes its tail past day 28"]})

# ---------- Sheet 3: COMPONENT-level deep calc (top items in each op) ----------
rows = []
byitem = pl.groupby(["operation", "item", "item_type"]).agg(
    total_qty=("qty", "sum"), uom=("uom", lambda x: x.mode().iat[0] if len(x.mode()) else ""),
    work_h=("duration_h", "sum"), n_lots=("lot_id", "count")).reset_index()
# machines available for that operation
op_mach = pl.groupby("operation")["phys_machine"].nunique().to_dict()
for op in g["operation"]:
    sub = byitem[byitem["operation"] == op].sort_values("work_h", ascending=False).head(8)
    nm = op_mach.get(op, 1)
    for r in sub.itertuples():
        metres = r.total_qty / 1000.0 if str(r.uom).upper() == "MM" else None
        rows.append({
            "operation": op, "component_item": r.item, "item_type": r.item_type,
            "total_demand": round(r.total_qty, 0), "uom": r.uom,
            "total_demand_metres": round(metres, 0) if metres is not None else "",
            "line_speed / rate": rate_str(op), "op_machines": nm,
            "work_hours": round(r.work_h, 1),
            "days_on_op_machines": round(r.work_h / (nm * 24), 2),
            "calc": (f"{round(metres):,} m / (rate) / {nm} mach / 24h" if metres is not None
                     else f"{round(r.total_qty):,} {r.uom} at plant rate / {nm} mach / 24h"),
        })
comp = pd.DataFrame(rows)

# ---------- Sheet 4: RHC deep dive (the >28d operation) ----------
rhc = pl[pl["operation"] == "Roller Head Calender"]
metres = rhc["qty"].sum() / 1000.0
hrs = rhc["duration_h"].sum()
speed = metres / (hrs * 60)
rhc_items = rhc.groupby(["item", "item_type"]).agg(
    qty_mm=("qty", "sum"), work_h=("duration_h", "sum")).reset_index()
rhc_items["metres"] = (rhc_items["qty_mm"] / 1000).round(0)
rhc_items["days_alone"] = (rhc_items["work_h"] / 24).round(2)
rhc_items["work_h"] = rhc_items["work_h"].round(1)
rhc_items = rhc_items.sort_values("metres", ascending=False)[
    ["item", "item_type", "metres", "work_h", "days_alone"]]
rhc_hdr = pd.DataFrame({"item": ["=== ROLLER HEAD CALENDER = 1 machine, ~14 M/MIN ==="],
    "item_type": [""], "metres": [round(metres)], "work_h": [round(hrs)],
    "days_alone": [round(hrs / 24, 1)]})
rhc_items = pd.concat([rhc_hdr, rhc_items], ignore_index=True)

# ---------- Sheet 5: methodology ----------
method = pd.DataFrame({
    "UOM (proc_time_UOM)": ["M/MIN, MPM, MTR/MIN", "MM/MIN", "RPM (bead mislabel)",
                            "SEC (per piece)", "SEC/BATCH or MIN/BATCH", "NOS/MIN, CUTS/MIN",
                            "days_continuous", "days on shared machines"],
    "duration formula": ["duration_min = length_metres / rate",
                         "duration_min = length_mm / rate",
                         "OVERRIDDEN -> qty / 15 (NOS/min) [was qty/rate*60, ~10x too slow]",
                         "duration_min = qty * proc_time / 60",
                         "duration_min = ceil(qty/batch) * proc_time  (/60 if SEC)",
                         "duration_min = qty / rate",
                         "= total_work_hours / (n_machines * 24)  -> a 24/7 lower bound on days",
                         "Building+Carcass share the same 11 machines, so combine their hours"]})

out = os.path.join(BASE, "OVER_28_DAYS_components.xlsx")
with pd.ExcelWriter(out, engine="openpyxl") as w:
    g.to_excel(w, sheet_name="1_operations_days", index=False)
    build.to_excel(w, sheet_name="2_build_stage_combined", index=False)
    comp.to_excel(w, sheet_name="3_component_deep_calc", index=False)
    rhc_items.to_excel(w, sheet_name="4_RHC_deep_dive", index=False)
    method.to_excel(w, sheet_name="5_methodology", index=False)
print("WROTE", out)
print("\nOperations by days_continuous:")
print(g[["operation", "work_h", "n_machines", "days_continuous = work_h/(mach*24)", "exceeds_28d"]].to_string(index=False))
