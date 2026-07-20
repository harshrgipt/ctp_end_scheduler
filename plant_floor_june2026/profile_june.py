"""Profile the June PCR MES extract (OneDrive_1_19-7-2026).
PCR-only + INCLUDES CURING. Decode schema, date window, machines, items."""
import os, glob
import pandas as pd

SRC = r"C:\Users\91810\Downloads\v6_wave_p2_updated\OneDrive_1_19-7-2026"
OUT = os.path.dirname(os.path.abspath(__file__))

TSCOLS = ["dtandTime", "dtandtime", "SyncTime", "mdatetime", "PLCTime", "CuringTime",
          "ConsumeDtandTime", "InTime", "OutTime", "startTime", "endTime"]


def read_any(path, nrows=None):
    if path.lower().endswith(".csv"):
        return pd.read_csv(path, nrows=nrows, low_memory=False)
    return pd.read_excel(path, nrows=nrows)


lines = []
def log(s=""):
    lines.append(s); print(s)

for path in sorted(glob.glob(os.path.join(SRC, "*"))):
    name = os.path.basename(path)
    try:
        df = read_any(path)
    except Exception as e:
        log(f"!! {name}: {e}"); continue
    log(f"=== {name}  ({len(df):,} rows)")
    log(f"    cols: {list(df.columns)}")
    # timestamp span
    for c in df.columns:
        if c in TSCOLS or any(k in c.lower() for k in ["time", "date"]):
            ts = pd.to_datetime(df[c], errors="coerce")
            if ts.notna().mean() > 0.3:
                log(f"    {c}: {ts.min()} -> {ts.max()}  ({ts.notna().mean():.0%} parsed)")
    # machine col
    for mc in ["machineName", "MachineNo", "machineCode", "MachineCode", "pressNo", "PressNo"]:
        if mc in df.columns:
            mm = sorted(df[mc].dropna().astype(str).str.strip().unique())
            log(f"    {mc} ({len(mm)}): {mm[:20]}")
            break
    # item col
    for ic in ["itemCode", "ItemCode", "ItemName", "skuCode", "MaterialCode"]:
        if ic in df.columns:
            it = df[ic].dropna().astype(str).str.strip()
            log(f"    {ic}: {it.nunique()} distinct, top: {list(it.value_counts().head(6).index)}")
            break
    log()

with open(os.path.join(OUT, "profile_june.txt"), "w", encoding="utf-8") as fh:
    fh.write("\n".join(lines))
print("wrote profile_june.txt")
