"""Measure ACTUAL compound aging from IPRODCONS schema-C files + MM master->final.

Lot-ID formats (verified by inspection):
  component lots  : PREFIX + ddmmyyyyHHMMSS            (e.g. TRIPLEX15052026074940)
  mixer/compound  : F02/M02/... + yyyymmddHHMMSS + _n  (e.g. F0220260514035921_12)
Rule: a 14-digit tail starting "20" is yyyymmdd, else ddmmyyyy.

Outputs: aging_actual_compounds.csv (WC x compound family), aging_actual_by_compound.csv,
         and a console summary. Answers the long-open "compound aging UNVERIFIED" gap.
"""
import os, glob, re
import numpy as np
import pandas as pd

ICONS_DIR = r"C:\Users\91810\Downloads\excel_run_20260709_150102\excel_run_20260709_150102"
OUT = os.path.dirname(os.path.abspath(__file__))

LOT_RE = re.compile(r"^([A-Za-z]+\d*?)(\d{14})(?:_\d+)*$")


def parse_lot_ts(s):
    m = LOT_RE.match(s)
    if not m:
        return None, pd.NaT
    pref, digits = m.group(1), m.group(2)
    fmt = "%Y%m%d%H%M%S" if digits.startswith("20") else "%d%m%Y%H%M%S"
    try:
        return pref, pd.to_datetime(digits, format=fmt)
    except ValueError:
        return pref, pd.NaT


def stats(g):
    return pd.Series({
        "n": len(g), "median_h": g["age_h"].median(), "mean_h": g["age_h"].mean(),
        "p90_h": g["age_h"].quantile(0.9), "max_h": g["age_h"].max(),
        "pct_over_24h": 100 * (g["age_h"] > 24).mean(),
        "pct_over_48h": 100 * (g["age_h"] > 48).mean(),
        "pct_over_72h": 100 * (g["age_h"] > 72).mean(),
    })


parts = []
for f in sorted(glob.glob(os.path.join(ICONS_DIR, "*_I_ProductionCons*.csv"))):
    wc = os.path.basename(f).split("_")[0]
    d = pd.read_csv(f, low_memory=False)
    cols = {c.lower(): c for c in d.columns}
    if "consuptionproductionid" in cols:            # schema C (plant's own typo)
        cp = d[cols["consuptionproductionid"]].astype(str)
        mat = d[cols["materialcode"]].astype(str).str.strip()
        qty = pd.to_numeric(d[cols["qtyconsume"]], errors="coerce")
        cons = pd.to_datetime(d[cols["dtandtime"]], errors="coerce")
    elif wc == "MM":                                # final mixers eating masters
        cp = d[cols["consumptionproductionid"]].astype(str)
        mat = d[cols["consumptionitemcode"]].astype(str).str.strip()
        qty = pd.to_numeric(d[cols["consumedquantity"]], errors="coerce")
        cons = pd.to_datetime(d[cols["dtandtime"]], errors="coerce")
        keep = cp.str.match(r"^[MF]\d{2}\d{14}")     # master/final lots only
        cp, mat, qty, cons = cp[keep], mat[keep], qty[keep], cons[keep]
    else:
        continue
    parsed = [parse_lot_ts(x) for x in cp]
    pref = pd.Series([p[0] for p in parsed], index=cp.index)
    prod_ts = pd.Series([p[1] for p in parsed], index=cp.index)
    age_h = (cons - prod_ts).dt.total_seconds() / 3600.0
    part = pd.DataFrame({"consuming_wc": wc, "producer": pref, "material": mat,
                         "qty_kg": qty, "age_h": age_h})
    part = part[part["age_h"].notna() & (part["age_h"] >= -0.1) & (part["age_h"] <= 24 * 45)]
    part["age_h"] = part["age_h"].clip(lower=0)
    parts.append(part)
    print(f"{wc:16s} rows {len(d):>9,}  usable {len(part):>9,}")

ag = pd.concat(parts, ignore_index=True)
# compound family: masters via producer M0x, finals via F0x; material code family
ag["stage"] = np.where(ag["producer"].str.startswith("M"), "master->final",
              np.where(ag["producer"].str.startswith("F"), "final->component", "other"))

a1 = (ag.groupby(["consuming_wc", "stage", "producer"])
        .apply(stats, include_groups=False).reset_index())
a1.to_csv(os.path.join(OUT, "aging_actual_compounds.csv"), index=False)
a2 = (ag[ag["stage"] == "final->component"].groupby(["consuming_wc", "material"])
        .apply(stats, include_groups=False).reset_index())
a2 = a2[a2["n"] >= 20]
a2.to_csv(os.path.join(OUT, "aging_actual_by_compound.csv"), index=False)

print("\n=== compound aging by consuming WC & stage ===")
ovr = ag.groupby(["stage", "consuming_wc"]).apply(stats, include_groups=False).reset_index()
print(ovr.sort_values(["stage", "consuming_wc"]).to_string(index=False))
print("\n=== final-compound age overall (all component WCs pooled) ===")
print(stats(ag[ag["stage"] == "final->component"]).to_string())
print("\n=== master->final overall ===")
print(stats(ag[ag["stage"] == "master->final"]).to_string())
