"""Score the PLANT's actual component aging against the plant's own spec sheet
(image (3).png in the IPRODCONS folder): min/max ageing per material type.

PCR: GT 15min/1d | TREAD 2h/3d (silica 1d) | SIDEWALL 2h/3d | BELT 1d | PLY 1d
     INNERLINER 6h/3d | BEAD_APEX 3d | CAPSTRIP 1d | CHAFFER 1d | compounds: blank
TBR: same except INNERLINER 8h/3d, BEAD_APEX 2d.

Measures at building consumption (Stage1 + Stage2, PCR + TBR).
Output: aging_vs_spec.csv
"""
import os, glob, re
import pandas as pd

ICONS_DIR = r"C:\Users\91810\Downloads\excel_run_20260709_150102\excel_run_20260709_150102"
OUT = os.path.dirname(os.path.abspath(__file__))
TS_RE = re.compile(r"(\d{14})$")

# family -> (min_h, max_h) per the plant sheet; None = not specified
SPEC = {
    ("PCR", "IL"): (6, 72, "INNERLINER"), ("PCR", "PBP"): (None, 24, "PLY"),
    ("PCR", "SWRS"): (2, 72, "SIDEWALL"), ("PCR", "BA"): (None, 72, "BEAD_APEX"),
    ("PCR", "BRTTL"): (None, 24, "BELT(TTL)"), ("PCR", "TD"): (2, 72, "TREAD(carbon)"),
    ("PCR", "CS"): (None, 24, "CAPSTRIP"), ("PCR", "CH"): (None, 24, "CHAFFER"),
    ("TBR", "IL"): (8, 72, "INNERLINER"), ("TBR", "PBP"): (None, 24, "PLY"),
    ("TBR", "SWRS"): (2, 72, "SIDEWALL"), ("TBR", "BA"): (None, 48, "BEAD_APEX"),
    ("TBR", "TD"): (2, 72, "TREAD(carbon)"), ("TBR", "CH"): (None, 24, "CHAFFER"),
}

rows = []
for f in sorted(glob.glob(os.path.join(ICONS_DIR, "TBM*_I_ProductionCons*.csv"))):
    wc = os.path.basename(f).split("_")[0]
    seg = "PCR" if "PCR" in wc else "TBR"
    d = pd.read_csv(f, low_memory=False,
                    usecols=["consumptionProductionID", "consumptionItemCode", "dtandTime"])
    cp = d["consumptionProductionID"].astype(str)
    tail = cp.str.extract(TS_RE)[0]
    prod = pd.to_datetime(tail, format="%d%m%Y%H%M%S", errors="coerce")
    cons = pd.to_datetime(d["dtandTime"], errors="coerce")
    age = (cons - prod).dt.total_seconds() / 3600.0
    fam = d["consumptionItemCode"].astype(str).str.extract(r"^([A-Za-z]+)")[0]
    ok = age.notna() & (age >= -0.1) & (age <= 24 * 45)
    df = pd.DataFrame({"fam": fam[ok], "age": age[ok].clip(lower=0)})
    for fm, g in df.groupby("fam"):
        mn, mx, label = SPEC.get((seg, fm), (None, None, fm))
        rows.append({
            "stage": wc, "segment": seg, "family": fm, "spec_material": label,
            "n": len(g), "median_h": round(g["age"].median(), 1),
            "p90_h": round(g["age"].quantile(0.9), 1),
            "spec_min_h": mn, "spec_max_h": mx,
            "pct_under_min": round(100 * (g["age"] < mn).mean(), 2) if mn else None,
            "pct_over_max": round(100 * (g["age"] > mx).mean(), 2) if mx else None,
        })

out = pd.DataFrame(rows).sort_values(["segment", "stage", "n"], ascending=[True, True, False])
out.to_csv(os.path.join(OUT, "aging_vs_spec.csv"), index=False)
pd.set_option("display.width", 220)
print(out.to_string(index=False))
