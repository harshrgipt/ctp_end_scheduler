"""Profile the plant MES actuals (OPROD + IPRODCONS, 2026-05-15 07:00 -> 2026-06-02 07:00).

Answers: what machines exist per work center, what items run there, event rates,
and decodes the AC / MM files. Output: profile_report.txt + machines_by_wc.csv.
"""
import os, glob, sys
import pandas as pd

OPROD_DIR = r"C:\Users\91810\Downloads\excel_run_20260709_143509\excel_run_20260709_143509"
ICONS_DIR = r"C:\Users\91810\Downloads\excel_run_20260709_150102\excel_run_20260709_150102"
OUT_DIR = os.path.dirname(os.path.abspath(__file__))

rows = []
lines = []


def log(s=""):
    lines.append(s)
    print(s)


for path in sorted(glob.glob(os.path.join(OPROD_DIR, "*.csv"))):
    name = os.path.basename(path)
    if name == "_SUMMARY.csv":
        continue
    wc = name.split("_")[0]
    df = pd.read_csv(path, low_memory=False)
    # normalize timestamp col
    ts_col = "dtandTime" if "dtandTime" in df.columns else ("SyncTime" if "SyncTime" in df.columns else None)
    tmin = tmax = None
    if ts_col:
        ts = pd.to_datetime(df[ts_col], errors="coerce")
        tmin, tmax = ts.min(), ts.max()
    machines = sorted(df["machineName"].dropna().astype(str).str.strip().unique()) if "machineName" in df.columns else []
    items = df["itemCode"].dropna().astype(str).str.strip() if "itemCode" in df.columns else pd.Series(dtype=str)
    qty = pd.to_numeric(df.get("quantity"), errors="coerce")
    uoms = sorted(df["UOM"].dropna().astype(str).str.strip().unique()) if "UOM" in df.columns else []
    log(f"=== {wc}  ({len(df):,} rows)  {tmin} -> {tmax}")
    log(f"    cols: {list(df.columns)}")
    log(f"    machines ({len(machines)}): {machines[:25]}{' ...' if len(machines) > 25 else ''}")
    log(f"    UOM: {uoms}   qty sum: {qty.sum():,.0f}")
    top = items.value_counts().head(8)
    log(f"    distinct items: {items.nunique()}   top: {dict(top)}")
    log()
    for m in machines:
        rows.append({"work_center": wc, "machine": m})

pd.DataFrame(rows).to_csv(os.path.join(OUT_DIR, "machines_by_wc.csv"), index=False)

# ---- decode consumptionProductionID structure on one big TBM file ----
log("=== IPRODCONS lot-ID decode check (TBMPCRStage1) ===")
f = glob.glob(os.path.join(ICONS_DIR, "TBMPCRStage1_I_*.csv"))[0]
dc = pd.read_csv(f, low_memory=False)
log(f"    cols: {list(dc.columns)}   rows: {len(dc):,}")
cp = dc["consumptionProductionID"].dropna().astype(str)
# prefix = leading non-digit chars
pref = cp.str.extract(r"^([A-Za-z]+)")[0]
log(f"    producer prefixes: {dict(pref.value_counts())}")
# trailing 14 digits = ddmmyyyyHHMMSS ?
tail = cp.str.extract(r"(\d{14})$")[0]
ok = tail.notna().mean()
log(f"    rows with parseable 14-digit timestamp: {ok:.1%}")
sample = cp[tail.isna()].head(10).tolist()
log(f"    unparseable examples: {sample}")
log(f"    consumed item prefixes: {dict(dc['consumptionItemCode'].astype(str).str.extract(r'^([A-Za-z]+)')[0].value_counts().head(15))}")

with open(os.path.join(OUT_DIR, "profile_report.txt"), "w", encoding="utf-8") as fh:
    fh.write("\n".join(lines))
print("\nWrote profile_report.txt and machines_by_wc.csv")
