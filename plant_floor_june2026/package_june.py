"""Package the June PCR floor schedule into one Excel workbook."""
import os
import pandas as pd

import sys
J = os.path.dirname(os.path.abspath(__file__))
X = os.path.join(J, "PLANT_FLOOR_SCHEDULE_June2026.xlsx")
if len(sys.argv) > 1:
    X = os.path.join(J, sys.argv[1])

fs = pd.read_csv(os.path.join(J, "floor_schedule_june.csv"), parse_dates=["start", "end"])
fs = fs.sort_values(["work_center", "machine", "start"])
for c in ("start", "end"):
    fs[c] = fs[c].dt.strftime("%Y-%m-%d %H:%M")
fs = fs[["work_center", "machine", "item", "start", "end", "hours", "events", "qty",
         "is_changeover", "idle_before_min"]].round({"hours": 2, "idle_before_min": 1})

sheets = {
    "HEADTOHEAD_vs_scheduler": pd.read_csv(os.path.join(J, "headtohead_june.csv")),
    "TBM_building": fs[fs.work_center.str.startswith("tbmpcr")],
    "Mixing": fs[fs.work_center == "mixer"],
    "Components": fs[~fs.work_center.str.startswith("tbmpcr") & (fs.work_center != "mixer")],
    "press_curing_summary": pd.read_csv(os.path.join(J, "press_summary_june.csv")).round(2),
    "GT_build_to_cure_aging": pd.read_csv(os.path.join(J, "gt_build_to_cure_june.csv")).round(2),
    "component_aging": pd.read_csv(os.path.join(J, "component_aging_june.csv")).round(2),
    "sku_machine_matrix": pd.read_csv(os.path.join(J, "sku_machine_matrix_june.csv")).round(1),
    "machine_summary": pd.read_csv(os.path.join(J, "machine_summary_june.csv")).round(1),
    "daily_output": pd.read_csv(os.path.join(J, "daily_output_june.csv")),
}
with pd.ExcelWriter(X, engine="openpyxl") as w:
    for name, df in sheets.items():
        df.to_excel(w, sheet_name=name[:31], index=False)
        print(f"{name:28s} {len(df):>7,} rows")
print("\nwrote", X)
