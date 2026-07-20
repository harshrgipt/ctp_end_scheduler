"""Reconstruct the ACTUAL plant floor schedule from CTP MES extracts.

Window: 2026-05-15 07:00 -> 2026-06-02 07:00 (18 plant days, day boundary 07:00).

Sources
  OPROD  : one CSV per work center, every production event (unit/roll/batch).
  ICONS  : consumption events; consumptionProductionID embeds the PRODUCER lot
           timestamp as its trailing 14 digits (ddmmyyyyHHMMSS) -> actual aging.

Outputs (this folder)
  floor_schedule_actual.csv      campaign-level floor schedule, all work centers
  machine_summary_actual.csv     per-machine utilization / changeovers
  sku_machine_matrix_actual.csv  building: item x machine quantity share
  daily_output_actual.csv        work center x plant day quantities
  daily_building_by_item.csv     building daily mix (ramp analysis)
  aging_actual_components.csv    consuming WC x producer x item-family aging
  aging_actual_by_item.csv       per consumed item aging stats
  carcass_stage_link.csv         CAR build -> stage2 consume delay stats
  changeover_stats_actual.csv    per WC campaign/changeover behavior
"""
import os, glob, re, sys
import numpy as np
import pandas as pd

OPROD_DIR = r"C:\Users\91810\Downloads\excel_run_20260709_143509\excel_run_20260709_143509"
ICONS_DIR = r"C:\Users\91810\Downloads\excel_run_20260709_150102\excel_run_20260709_150102"
OUT = os.path.dirname(os.path.abspath(__file__))

WINDOW_START = pd.Timestamp("2026-05-15 07:00:00")
WINDOW_END = pd.Timestamp("2026-06-02 07:00:00")

# campaign split threshold (minutes of silence on a machine) by event granularity
GAP_MIN_FAST = 60      # unit-level: TBM stages, AC, MM (events ~1/min)
GAP_MIN_SLOW = 240     # roll/batch-level component work centers

CLEAN_RE = re.compile(r"[^\x20-\x7E]")


def clean(s):
    if pd.isna(s):
        return ""
    return CLEAN_RE.sub("", str(s)).strip()


def plant_day(ts):
    return (ts - pd.Timedelta(hours=7)).dt.floor("D")


def load_oprod(path):
    """Return normalized event frame: machine, item, ts, qty, scrap, length_m."""
    name = os.path.basename(path)
    wc = name.split("_")[0]
    df = pd.read_csv(path, low_memory=False)
    cols = {c.lower(): c for c in df.columns}
    if "machinename" in cols:                      # schema A (unit/batch level)
        m = df[cols["machinename"]].map(clean)
        item_col = cols.get("itemcode")
        item = df[item_col].map(clean) if item_col else ""
        # MM itemCode is corrupted with control chars -> fall back to ItemName
        if wc == "MM" and "itemname" in cols:
            item = df[cols["itemname"]].map(clean)
        ts = pd.to_datetime(df[cols["dtandtime"]], errors="coerce")
        qty = pd.to_numeric(df[cols.get("quantity")], errors="coerce").fillna(0)
        out = pd.DataFrame({"machine": m, "item": item, "ts": ts, "qty": qty})
        out["scrap"] = 0.0
        out["length_m"] = np.nan
        out["gap_split"] = GAP_MIN_FAST
    else:                                           # schema B (roll level)
        m = df[cols["machineno"]].map(clean)
        item = df[cols["itemcode"]].map(clean)
        ts = pd.to_datetime(df.get(cols.get("mdatetime")), errors="coerce")
        if "synctime" in cols:
            ts = ts.fillna(pd.to_datetime(df[cols["synctime"]], errors="coerce"))
        qty = pd.to_numeric(df.get(cols.get("totalquantity")), errors="coerce").fillna(0)
        scrap = pd.to_numeric(df.get(cols.get("scrapquantity")), errors="coerce").fillna(0)
        length = pd.to_numeric(df.get(cols.get("productionquantitylength")), errors="coerce")
        out = pd.DataFrame({"machine": m, "item": item, "ts": ts, "qty": qty,
                            "scrap": scrap, "length_m": length})
        out["gap_split"] = GAP_MIN_SLOW
    out["work_center"] = wc
    out = out[out["ts"].notna() & (out["item"] != "")]
    out = out[(out["ts"] >= WINDOW_START - pd.Timedelta(days=1)) & (out["ts"] <= WINDOW_END)]
    return out


# ---------------------------------------------------------------- load events
paths = [p for p in sorted(glob.glob(os.path.join(OPROD_DIR, "*.csv")))
         if not p.endswith("_SUMMARY.csv")]
# PCR inner-liner production file lives (misplaced) in the ICONS folder
pcril = glob.glob(os.path.join(ICONS_DIR, "PCRIL_I_Production_*.csv"))
paths += pcril

events = []
for p in paths:
    e = load_oprod(p)
    if p in pcril:
        e["work_center"] = "PCRIL"
    events.append(e)
    print(f"loaded {os.path.basename(p):70s} {len(e):>8,} events")
ev = pd.concat(events, ignore_index=True)
ev = ev.sort_values(["work_center", "machine", "ts"], kind="mergesort").reset_index(drop=True)

# ---------------------------------------------------------- campaign building
g = ev.groupby(["work_center", "machine"], sort=False)
ev["prev_ts"] = g["ts"].shift()
ev["prev_item"] = g["item"].shift()
ev["gap_min"] = (ev["ts"] - ev["prev_ts"]).dt.total_seconds() / 60.0
new_camp = (ev["item"] != ev["prev_item"]) | ev["prev_item"].isna() | (ev["gap_min"] > ev["gap_split"])
ev["camp_id"] = new_camp.cumsum()

camp = ev.groupby("camp_id").agg(
    work_center=("work_center", "first"), machine=("machine", "first"),
    item=("item", "first"), start=("ts", "min"), end=("ts", "max"),
    events=("ts", "size"), qty=("qty", "sum"), scrap=("scrap", "sum"),
    length_m=("length_m", "sum"),
).reset_index(drop=True)
camp["hours"] = (camp["end"] - camp["start"]).dt.total_seconds() / 3600.0
camp = camp.sort_values(["work_center", "machine", "start"], kind="mergesort").reset_index(drop=True)
gm = camp.groupby(["work_center", "machine"], sort=False)
camp["prev_item"] = gm["item"].shift()
camp["idle_before_min"] = (camp["start"] - gm["end"].shift()).dt.total_seconds() / 60.0
camp["is_changeover"] = camp["prev_item"].notna() & (camp["item"] != camp["prev_item"])
camp["plant_day"] = plant_day(camp["start"])
camp["seq_on_machine"] = gm.cumcount() + 1
camp.to_csv(os.path.join(OUT, "floor_schedule_actual.csv"), index=False)
print(f"\ncampaigns: {len(camp):,}  ->  floor_schedule_actual.csv")

# ------------------------------------------------------------ machine summary
span_h = (WINDOW_END - WINDOW_START).total_seconds() / 3600.0
ms = camp.groupby(["work_center", "machine"]).agg(
    campaigns=("item", "size"), changeovers=("is_changeover", "sum"),
    distinct_items=("item", "nunique"), qty=("qty", "sum"),
    busy_hours=("hours", "sum"), first_event=("start", "min"), last_event=("end", "max"),
).reset_index()
ms["window_hours"] = span_h
ms["busy_pct"] = 100 * ms["busy_hours"] / span_h
ms["changeovers_per_day"] = ms["changeovers"] / (span_h / 24)
ms.to_csv(os.path.join(OUT, "machine_summary_actual.csv"), index=False)

# ------------------------------------------------ building SKU x machine share
bld = ev[ev["work_center"].isin(["TBMPCRStage1", "TBMPCRStage2", "TBMTBRStage1", "TBMTBRStage2"])].copy()
bld["code"] = bld["item"].str.extract(r"(\d{3,4})")[0]
mtx = (bld.groupby(["work_center", "item", "code", "machine"])["qty"].sum()
       .reset_index().rename(columns={"qty": "units"}))
tot = mtx.groupby(["work_center", "item"])["units"].transform("sum")
mtx["share_pct"] = 100 * mtx["units"] / tot
mtx = mtx.sort_values(["work_center", "item", "units"], ascending=[True, True, False])
mtx.to_csv(os.path.join(OUT, "sku_machine_matrix_actual.csv"), index=False)
n_mach = mtx.groupby(["work_center", "item"])["machine"].nunique()
print("\nmachines used per building item (mean):")
print(n_mach.groupby(level=0).mean().round(2).to_string())

# --------------------------------------------------------------- daily output
ev["plant_day"] = plant_day(ev["ts"])
daily = ev.groupby(["work_center", "plant_day"])["qty"].sum().unstack(0)
daily.to_csv(os.path.join(OUT, "daily_output_actual.csv"))
dbi = (bld.assign(plant_day=plant_day(bld["ts"]))
       .groupby(["work_center", "item", "plant_day"])["qty"].sum().reset_index())
dbi.to_csv(os.path.join(OUT, "daily_building_by_item.csv"), index=False)

# --------------------------------------------------------- changeover behavior
co = camp.groupby("work_center").agg(
    machines=("machine", "nunique"), campaigns=("item", "size"),
    changeovers=("is_changeover", "sum"), med_campaign_h=("hours", "median"),
    p90_campaign_h=("hours", lambda s: s.quantile(0.9)), med_events=("events", "median"),
).reset_index()
co["changeovers_per_machine_day"] = co["changeovers"] / co["machines"] / (span_h / 24)
co.to_csv(os.path.join(OUT, "changeover_stats_actual.csv"), index=False)

# ------------------------------------------------------- carcass -> S2 latency
lat_rows = []
for f in glob.glob(os.path.join(OPROD_DIR, "TBM*Stage1_O_*.csv")):
    d = pd.read_csv(f, low_memory=False, usecols=["machineName", "dtandTime", "ConsumeDtandTime"])
    t0 = pd.to_datetime(d["dtandTime"], errors="coerce")
    t1 = pd.to_datetime(d["ConsumeDtandTime"], errors="coerce")
    dt = (t1 - t0).dt.total_seconds() / 60.0
    dt = dt[(dt >= 0) & dt.notna()]
    lat_rows.append({"file": os.path.basename(f).split("_")[0], "n": len(dt),
                     "consumed_pct": 100 * t1.notna().mean(),
                     "median_min": dt.median(), "mean_min": dt.mean(),
                     "p90_min": dt.quantile(0.9), "p99_min": dt.quantile(0.99),
                     "max_h": dt.max() / 60})
pd.DataFrame(lat_rows).to_csv(os.path.join(OUT, "carcass_stage_link.csv"), index=False)

# -------------------------------------------------------------- ACTUAL AGING
TS_RE = re.compile(r"(\d{14})$")
PREF_RE = re.compile(r"^([A-Za-z]+)")
ag_parts = []
for f in sorted(glob.glob(os.path.join(ICONS_DIR, "*_I_ProductionCons*.csv"))):
    wc = os.path.basename(f).split("_")[0]
    try:
        d = pd.read_csv(f, low_memory=False)
    except Exception as e:
        print(f"SKIP {f}: {e}")
        continue
    cols = {c.lower(): c for c in d.columns}
    cp_col = cols.get("consumptionproductionid")
    it_col = cols.get("consumptionitemcode")
    t_col = cols.get("dtandtime") or cols.get("synctime")
    q_col = cols.get("consumedquantity")
    if not (cp_col and t_col):
        print(f"SKIP {wc}: no consumption/time cols {list(d.columns)[:12]}")
        continue
    cp = d[cp_col].astype(str)
    tail = cp.str.extract(TS_RE)[0]
    prod_ts = pd.to_datetime(tail, format="%d%m%Y%H%M%S", errors="coerce")
    cons_ts = pd.to_datetime(d[t_col], errors="coerce")
    age_h = (cons_ts - prod_ts).dt.total_seconds() / 3600.0
    part = pd.DataFrame({
        "consuming_wc": wc,
        "producer": cp.str.extract(PREF_RE)[0],
        "item": d[it_col].map(clean) if it_col else "",
        "qty": pd.to_numeric(d[q_col], errors="coerce") if q_col else 1.0,
        "age_h": age_h,
    })
    part = part[part["age_h"].notna()]
    n_neg = int((part["age_h"] < -0.1).sum())
    part = part[(part["age_h"] >= -0.1) & (part["age_h"] <= 24 * 45)]
    part["age_h"] = part["age_h"].clip(lower=0)
    ag_parts.append(part)
    print(f"aging {wc:16s} rows {len(d):>9,}  usable {len(part):>9,}  neg-dropped {n_neg}")
ag = pd.concat(ag_parts, ignore_index=True)
ag["fam"] = ag["item"].str.extract(r"^([A-Za-z]+)")[0].fillna("?")


def agg_aging(g):
    return pd.Series({
        "n": len(g), "median_h": g["age_h"].median(), "mean_h": g["age_h"].mean(),
        "p90_h": g["age_h"].quantile(0.9), "max_h": g["age_h"].max(),
        "pct_over_24h": 100 * (g["age_h"] > 24).mean(),
        "pct_over_48h": 100 * (g["age_h"] > 48).mean(),
        "pct_over_72h": 100 * (g["age_h"] > 72).mean(),
    })


a1 = ag.groupby(["consuming_wc", "producer", "fam"]).apply(agg_aging, include_groups=False).reset_index()
a1.to_csv(os.path.join(OUT, "aging_actual_components.csv"), index=False)
a2 = ag.groupby(["consuming_wc", "item"]).apply(agg_aging, include_groups=False).reset_index()
a2 = a2[a2["n"] >= 20]
a2.to_csv(os.path.join(OUT, "aging_actual_by_item.csv"), index=False)

print("\n=== ACTUAL AGING at BUILDING (PCR S1) by component family ===")
sel = a1[a1["consuming_wc"] == "TBMPCRStage1"]
print(sel.to_string(index=False))
print("\n=== per consuming WC overall ===")
ovr = ag.groupby("consuming_wc").apply(agg_aging, include_groups=False).reset_index()
print(ovr.to_string(index=False))
print("\nDone. All outputs in", OUT)
