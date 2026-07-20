"""Reconstruct the June PCR floor schedule from the OneDrive June MES extract,
INCLUDING CURING (the binding constraint, absent from the May extract).

Window: whole of June 2026. PCR-only (matches ctp_v6_v2 scope).

Key joins
  stage2 build (productionID -> dtandTime)  x  curing (gtbarCode -> cure event)
      => ACTUAL green-tyre build->cure dwell (spec: GT max 1 day)
  consumption lots (PREFIX+ddmmyyyyHHMMSS)   => component age at building

Outputs (this folder)
  floor_schedule_june.csv         campaign-level, all PCR work centers + curing
  machine_summary_june.csv        utilization / changeovers
  press_summary_june.csv          per-press-cavity curing utilization + cycle time
  gt_build_to_cure_june.csv       ACTUAL green-tyre dwell distribution
  component_aging_june.csv        component family age at building
  daily_output_june.csv           work center x day
  sku_machine_matrix_june.csv     building dedication
"""
import os, glob, re
import numpy as np
import pandas as pd

SRC = r"C:\Users\91810\Downloads\v6_wave_p2_updated\OneDrive_1_19-7-2026"
OUT = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(OUT, "_cache")
os.makedirs(CACHE, exist_ok=True)


def load(path):
    """Read xlsx/csv with a CSV cache (xlsx parse is slow)."""
    name = os.path.basename(path)
    cache = os.path.join(CACHE, re.sub(r"\W+", "_", name) + ".parquet")
    if os.path.exists(cache):
        return pd.read_parquet(cache)
    df = pd.read_csv(path, low_memory=False) if path.lower().endswith(".csv") \
        else pd.read_excel(path)
    try:
        df.to_parquet(cache)
    except Exception:
        pass
    return df


def files(pat):
    return sorted(glob.glob(os.path.join(SRC, pat)))


CLEAN_RE = re.compile(r"[^\x20-\x7E]")
def clean(s):
    return "" if pd.isna(s) else CLEAN_RE.sub("", str(s)).strip()


def plant_day(ts):
    return (ts - pd.Timedelta(hours=7)).dt.floor("D")


# ============================================================ 1. BUILD EVENTS
# component + building work centers (o_production files), curing handled separately
WC_FILES = [f for f in files("* o_production june month.*")]
events = []
for path in WC_FILES:
    name = os.path.basename(path).lower()
    wc = name.split(" ")[0]
    df = load(path)
    cols = {c.lower(): c for c in df.columns}
    if "machinename" in cols:                       # unit-level (TBM, mixer)
        m = df[cols["machinename"]].map(clean)
        item = df[cols["itemcode"]].map(clean) if "itemcode" in cols else ""
        if wc == "mixer" and "itemname" in cols:
            item = df[cols["itemname"]].map(clean)
        ts = pd.to_datetime(df[cols["dtandtime"]], errors="coerce")
        qty = pd.to_numeric(df.get(cols.get("quantity")), errors="coerce").fillna(0)
        gap = 60
    else:                                            # roll-level component
        m = df[cols["machineno"]].map(clean)
        item = df[cols["itemcode"]].map(clean)
        ts = pd.to_datetime(df.get(cols.get("mdatetime")), errors="coerce")
        if "synctime" in cols:
            ts = ts.fillna(pd.to_datetime(df[cols["synctime"]], errors="coerce"))
        # roll-level output is metres in ProductionQuantityLength; TotalQuantity is
        # blank (present-but-0) for bead/belt/apex/bias/chaffer/fourroll/plycutter
        # -> use length as throughput, fall back to weight only where length missing.
        qlen = pd.to_numeric(df.get(cols.get("productionquantitylength")), errors="coerce")
        qwt = pd.to_numeric(df.get(cols.get("totalquantity")), errors="coerce")
        qty = qlen.where(qlen.fillna(0) > 0, qwt).fillna(0)
        gap = 240
    e = pd.DataFrame({"work_center": wc, "machine": m, "item": item, "ts": ts,
                      "qty": qty, "gap_split": gap})
    e = e[e["ts"].notna() & (e["item"] != "")]
    events.append(e)
    print(f"{wc:16s} {len(e):>8,} events   {e['ts'].min()} -> {e['ts'].max()}")
ev = pd.concat(events, ignore_index=True)

WIN_START = pd.Timestamp(ev["ts"].min().date()) + pd.Timedelta(hours=7)
WIN_END = ev["ts"].max()
span_h = (WIN_END - WIN_START).total_seconds() / 3600
span_d = span_h / 24
print(f"\nJUNE window: {WIN_START} -> {WIN_END}  ({span_d:.1f} days)")

ev = ev.sort_values(["work_center", "machine", "ts"], kind="mergesort").reset_index(drop=True)
g = ev.groupby(["work_center", "machine"], sort=False)
ev["prev_item"] = g["item"].shift()
ev["gap_min"] = (ev["ts"] - g["ts"].shift()).dt.total_seconds() / 60
new = (ev["item"] != ev["prev_item"]) | ev["prev_item"].isna() | (ev["gap_min"] > ev["gap_split"])
ev["camp"] = new.cumsum()
camp = ev.groupby("camp").agg(work_center=("work_center", "first"), machine=("machine", "first"),
    item=("item", "first"), start=("ts", "min"), end=("ts", "max"),
    events=("ts", "size"), qty=("qty", "sum")).reset_index(drop=True)
camp["hours"] = (camp["end"] - camp["start"]).dt.total_seconds() / 3600
camp = camp.sort_values(["work_center", "machine", "start"], kind="mergesort")
gm = camp.groupby(["work_center", "machine"], sort=False)
camp["is_changeover"] = gm["item"].shift().notna() & (camp["item"] != gm["item"].shift())
camp["idle_before_min"] = (camp["start"] - gm["end"].shift()).dt.total_seconds() / 60
camp.to_csv(os.path.join(OUT, "floor_schedule_june.csv"), index=False)
print(f"campaigns: {len(camp):,} -> floor_schedule_june.csv")

ms = camp.groupby(["work_center", "machine"]).agg(campaigns=("item", "size"),
    changeovers=("is_changeover", "sum"), distinct_items=("item", "nunique"),
    qty=("qty", "sum"), busy_hours=("hours", "sum"),
    first=("start", "min"), last=("end", "max")).reset_index()
ms["busy_pct"] = 100 * ms["busy_hours"] / span_h
ms["chg_per_day"] = ms["changeovers"] / span_d
ms.to_csv(os.path.join(OUT, "machine_summary_june.csv"), index=False)

# ============================================================ 2. CURING / PRESS
cure = load(files("curingpcr*")[0])
cure["cure_ts"] = pd.to_datetime(cure["dtandTime"], errors="coerce")
cure["press"] = cure["pressbarCode"].astype(str).str.extract(r"(\d+)")[0]
cure["cavity"] = cure["pressbarCode"].astype(str).str.strip()
cure = cure[cure["cure_ts"].notna()]
print(f"\ncuring events: {len(cure):,}  presses: {cure['press'].nunique()}  "
      f"cavities: {cure['cavity'].nunique()}  {cure['cure_ts'].min()} -> {cure['cure_ts'].max()}")

cav = cure.sort_values(["cavity", "cure_ts"])
cav["cycle_min"] = cav.groupby("cavity")["cure_ts"].diff().dt.total_seconds() / 60
ps = cure.groupby("press").agg(cavities=("cavity", "nunique"), tyres=("gtbarCode", "size"),
    recipes=("recipeID", "nunique"), first=("cure_ts", "min"), last=("cure_ts", "max")).reset_index()
ps["tyres_per_day"] = ps["tyres"] / span_d
cyc = cav[(cav["cycle_min"] > 0) & (cav["cycle_min"] < 120)].groupby("press")["cycle_min"].median()
ps = ps.merge(cyc.rename("median_cycle_min"), on="press", how="left")
# effective bank = presses with real load (>=1000 cures); 3 junk presses + 1 phantom
# cavity (press 4808) inflate the nominal count (vikram-iyer validation)
ps["effective"] = ps["tyres"] >= 1000
ps.to_csv(os.path.join(OUT, "press_summary_june.csv"), index=False)
eff = ps[ps["effective"]]
print(f"press bank: {len(ps)} nominal / {len(eff)} effective presses, "
      f"{cure['cavity'].nunique()} nominal cavities, "
      f"median cavity cycle {cav['cycle_min'].median():.1f} min, "
      f"total cured {len(cure):,} ({len(cure)/span_d:,.0f}/day)")

# ============================================================ 3. GT BUILD->CURE
s2 = load(files("tbmpcrstage2 o_production*")[0])
s2["build_ts"] = pd.to_datetime(s2["dtandTime"], errors="coerce")
s2["pid"] = pd.to_numeric(s2["productionID"], errors="coerce")
build = s2[["pid", "build_ts", "ItemName"]].dropna(subset=["pid"])
cure["gt"] = pd.to_numeric(cure["gtbarCode"], errors="coerce")
cure_first = cure.dropna(subset=["gt"]).groupby("gt")["cure_ts"].min().rename("cure_ts")
j = build.merge(cure_first, left_on="pid", right_on="gt", how="inner")
j["dwell_h"] = (j["cure_ts"] - j["build_ts"]).dt.total_seconds() / 3600
j = j[(j["dwell_h"] >= -0.2) & (j["dwell_h"] <= 24 * 20)]
j["dwell_h"] = j["dwell_h"].clip(lower=0)
match_pct = 100 * len(j) / len(build)


def dist(s):
    return dict(n=len(s), median_h=round(s.median(), 2), mean_h=round(s.mean(), 2),
               p90_h=round(s.quantile(0.9), 2), p95_h=round(s.quantile(0.95), 2),
               max_h=round(s.max(), 2), pct_over_24h=round(100*(s > 24).mean(), 2),
               pct_over_48h=round(100*(s > 48).mean(), 2))


print(f"\n=== ACTUAL GREEN-TYRE build->cure dwell (spec GT max 1 day) ===")
print(f"    matched {len(j):,} of {len(build):,} built GT ({match_pct:.1f}%)")
gtd = dist(j["dwell_h"])
for k, v in gtd.items():
    print(f"    {k:14s} {v}")
j["gt_code"] = j["ItemName"].astype(str)
by = j.groupby("gt_code")["dwell_h"].apply(dist).unstack().reset_index()
by = by[by["n"] >= 50].sort_values("median_h", ascending=False)
by.to_csv(os.path.join(OUT, "gt_build_to_cure_june.csv"), index=False)
print("\n    worst 8 GT codes by median dwell:")
print(by.head(8)[["gt_code", "n", "median_h", "p90_h", "pct_over_24h"]].to_string(index=False))

# ============================================================ 4. COMPONENT AGING
TS_RE = re.compile(r"(\d{14})$")
PREF = re.compile(r"^([A-Za-z]+)")
parts = []
for f in files("tbmpcrstage* i_productionconsumption*"):
    stage = "S1" if "stage1" in f.lower() else "S2"
    d = load(f)
    cp = d["consumptionProductionID"].astype(str)
    prod = pd.to_datetime(cp.str.extract(TS_RE)[0], format="%d%m%Y%H%M%S", errors="coerce")
    cons = pd.to_datetime(d["dtandTime"], errors="coerce")
    age = (cons - prod).dt.total_seconds() / 3600
    fam = d["consumptionItemCode"].astype(str).map(clean).str.extract(r"^([A-Za-z]+)")[0]
    p = pd.DataFrame({"stage": stage, "fam": fam, "age_h": age})
    p = p[p["age_h"].notna() & (p["age_h"] >= -0.1) & (p["age_h"] <= 24*30)]
    p["age_h"] = p["age_h"].clip(lower=0)
    parts.append(p)
comp = pd.concat(parts, ignore_index=True)
ca = comp.groupby(["stage", "fam"])["age_h"].apply(dist).unstack().reset_index()
ca = ca[ca["n"] >= 100].sort_values(["stage", "median_h"], ascending=[True, False])
ca.to_csv(os.path.join(OUT, "component_aging_june.csv"), index=False)
print("\n=== component age at PCR building (June) ===")
print(ca[["stage", "fam", "n", "median_h", "p90_h", "pct_over_24h"]].to_string(index=False))

# ============================================================ 5. DAILY / SKU
ev["plant_day"] = plant_day(ev["ts"])
daily = ev.groupby(["work_center", "plant_day"])["qty"].sum().unstack(0)
daily.to_csv(os.path.join(OUT, "daily_output_june.csv"))
b2 = ev[ev.work_center == "tbmpcrstage2"].copy()
b2["code"] = b2["item"].str.extract(r"(\d{3,4})")[0]
mtx = b2.groupby(["item", "code", "machine"])["qty"].sum().reset_index(name="units")
tot = mtx.groupby("item")["units"].transform("sum")
mtx["share_pct"] = 100 * mtx["units"] / tot
mtx.to_csv(os.path.join(OUT, "sku_machine_matrix_june.csv"), index=False)

cure_day = cure.assign(d=plant_day(cure["cure_ts"])).groupby("d")["gtbarCode"].size()
print("\n=== daily PCR build (S2) vs cure ===")
comp_daily = pd.DataFrame({"built": daily.get("tbmpcrstage2"), "cured": cure_day}).dropna()
print(comp_daily.round(0).to_string())
print(f"\nbuilt total {int(daily['tbmpcrstage2'].sum()):,} | cured total {len(cure):,} | "
      f"window {span_d:.1f} d")
print("\nDone. Outputs in", OUT)
