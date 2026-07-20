"""
patch_wip_cap66.py — apply the plant-confirmed CAP 66 alias to the EXISTING opening-WIP.

PLANT RULE (confirmed 2026-07-17):
  CAP 66 produced on the Four Roll Calender (4RC / FRC) -> it is the cap-strip
      MOTHER ROLL              -> BOM code "CAP 66-MOTHERROLL"
  CAP 66 produced anywhere else -> it is the slit CAP STRIP
      -> BOM code "CAP 66 - CAPSTRIP"

The MES writes the bare "CAP 66" in both cases, so it matches NEITHER BOM code and the
whole cap-strip WIP nets to zero. The producing machine is recoverable from the WIP's
own production_id prefix ("4R..." = 4RC), so no re-export is needed.

The same rule is now in build_wip_ctp.py (apply_code_aliases) for future rebuilds; this
script patches the already-generated files in place so the fix is live now.

Idempotent: rows already carrying a BOM code are left alone.
"""
from __future__ import annotations
import os
import shutil
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
TARGETS = [
    os.path.join(HERE, "ctp_inputfiles", "opening_wip.csv"),
    os.path.join(HERE, "ctp_v6_v2", "ctp_inputfiles", "opening_wip.csv"),
    os.path.join(HERE, "inventory_ctp_wip.csv"),
]

MOTHERROLL = "CAP 66-MOTHERROLL"
CAPSTRIP = "CAP 66 - CAPSTRIP"
# production_id prefixes that identify the Four Roll Calender
FRC_PREFIXES = ("4R", "FR")


def patch(path: str) -> None:
    if not os.path.exists(path):
        print(f"  [skip] {os.path.basename(path)} not found")
        return
    df = pd.read_csv(path, dtype=str)
    code = df["itemcode"].astype(str).str.strip()
    is_cap66 = code.str.upper().eq("CAP 66")
    if not is_cap66.any():
        already = code.isin([MOTHERROLL, CAPSTRIP]).sum()
        print(f"  [skip] {os.path.basename(path)}: no bare 'CAP 66' "
              f"({already} rows already aliased)")
        return

    shutil.copy2(path, path + ".bak")           # keep the pre-patch file
    pid = df["production_id"].astype(str).str.strip().str.upper()
    on_frc = is_cap66 & pid.str.startswith(FRC_PREFIXES)
    df.loc[on_frc, "itemcode"] = MOTHERROLL
    df.loc[is_cap66 & ~on_frc, "itemcode"] = CAPSTRIP
    df.to_csv(path, index=False)
    qty = pd.to_numeric(df.loc[is_cap66, "inventory"], errors="coerce").sum()
    print(f"  [ok] {os.path.basename(path)}: "
          f"{int(on_frc.sum())} -> {MOTHERROLL}, "
          f"{int((is_cap66 & ~on_frc).sum())} -> {CAPSTRIP}  "
          f"(total {qty:,.1f} units now netable)   backup: {os.path.basename(path)}.bak")


def main() -> None:
    print("CAP 66 alias patch (4RC/FRC -> MOTHERROLL, else CAPSTRIP)\n")
    for t in TARGETS:
        patch(t)

    # verify against the BOM
    bom = os.path.join(HERE, "ctp_v6_v2", "ctp_inputfiles", "jkt_bom_pcr 15.xlsx")
    if os.path.exists(bom):
        b = pd.read_excel(bom, engine="openpyxl")
        all_bom = set(b["child"].astype(str).str.strip()) | \
                  set(b["Parent"].astype(str).str.strip())
        print("\nverify — do the new codes exist in the BOM?")
        for c in (MOTHERROLL, CAPSTRIP):
            print(f"  {c:22s} in BOM: {c in all_bom}")


if __name__ == "__main__":
    main()
