"""Package the reconstructed plant floor schedule into one Excel workbook."""
import os
import pandas as pd

BASE = os.path.dirname(os.path.abspath(__file__))
X = os.path.join(BASE, "PLANT_FLOOR_SCHEDULE_May2026.xlsx")

fs = pd.read_csv(os.path.join(BASE, "floor_schedule_actual.csv"), parse_dates=["start", "end"])
fs = fs.sort_values(["work_center", "machine", "start"])
for c in ("start", "end"):
    fs[c] = fs[c].dt.strftime("%Y-%m-%d %H:%M")
keep = ["work_center", "machine", "seq_on_machine", "item", "start", "end", "hours",
        "events", "qty", "prev_item", "is_changeover", "idle_before_min"]
fs = fs[keep].round({"hours": 2, "idle_before_min": 1})

sheets = {
    "COMPARE_vs_scheduler": pd.read_csv(os.path.join(BASE, "comparison_actual_vs_scheduler.csv")),
    "TBM_PCR_building": fs[fs.work_center.isin(["TBMPCRStage1", "TBMPCRStage2"])],
    "TBM_TBR_building": fs[fs.work_center.isin(["TBMTBRStage1", "TBMTBRStage2"])],
    "Mixing_MM": fs[fs.work_center == "MM"],
    "Components": fs[~fs.work_center.isin(
        ["TBMPCRStage1", "TBMPCRStage2", "TBMTBRStage1", "TBMTBRStage2", "MM", "AC"])],
    "SKU_machine_matrix": pd.read_csv(os.path.join(BASE, "sku_machine_matrix_actual.csv")).round(1),
    "machine_summary": pd.read_csv(os.path.join(BASE, "machine_summary_actual.csv")).round(1),
    "daily_output": pd.read_csv(os.path.join(BASE, "daily_output_actual.csv")),
    "aging_components_actual": pd.read_csv(os.path.join(BASE, "aging_actual_components.csv")).round(2),
    "aging_compounds_actual": pd.read_csv(os.path.join(BASE, "aging_actual_compounds.csv")).round(2),
    "aging_vs_plant_spec": pd.read_csv(os.path.join(BASE, "aging_vs_spec.csv")),
    "changeover_stats": pd.read_csv(os.path.join(BASE, "changeover_stats_actual.csv")).round(2),
    "carcass_S1_to_S2": pd.read_csv(os.path.join(BASE, "carcass_stage_link.csv")).round(1),
}
with pd.ExcelWriter(X, engine="openpyxl") as w:
    for name, df in sheets.items():
        df.to_excel(w, sheet_name=name[:31], index=False)
        print(f"{name:28s} {len(df):>7,} rows")
print("\nwrote", X)
