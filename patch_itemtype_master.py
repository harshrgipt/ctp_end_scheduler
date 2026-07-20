"""
patch_itemtype_master.py — add the MISSING ItemType rows to jkt_itemType_master_pcr.csv.

WHY
  99 opening-WIP item codes have no row in the itemType master. Any type-keyed rule
  (aging fallback, MPQ floor, planning_max_aging ceiling) therefore silently skips them
  -- e.g. ~94 t of master compound (MT1511/MT1512/MT871/MT872) sat unclassified.

SOURCE OF TRUTH — NOT A GUESS
  `bom.child_description` IS the ItemType for CTP (confirmed rule). This script adds a row
  ONLY where the BOM gives an UNAMBIGUOUS child_description for that code (exactly one
  distinct value). 32 of the 99 qualify. The other 67 are left alone -- they have no
  unambiguous BOM type, and inventing one is exactly the failure mode this avoids.

  Corroboration: the new aging master's `Equipment` column independently agrees on all 32
  (MT#### -> "Master Mixing", GT * -> "Building", BA16006 -> "Bead",
   CAP 66-MOTHERROLL -> "Calendering").

Idempotent: re-running adds nothing. Writes a .bak before touching the file.
"""
from __future__ import annotations
import os
import shutil
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
BOM = os.path.join(HERE, "ctp_v6_v2", "ctp_inputfiles", "jkt_bom_pcr 15.xlsx")
AGING = os.path.join(HERE, "ctp_v6_v2", "ctp_inputfiles", "jkt_aging_master_pcr 1.xlsx")
WIP = os.path.join(HERE, "ctp_v6_v2", "ctp_inputfiles", "opening_wip.csv")
TARGETS = [
    os.path.join(HERE, "ctp_v6_v2", "ctp_inputfiles", "jkt_itemType_master_pcr.csv"),
    os.path.join(HERE, "ctp_inputfiles", "jkt_itemType_master_pcr.csv"),
]

# aging Equipment -> expected ItemType family, used ONLY to cross-check the BOM answer
EQUIP_OK = {
    "Master Mixing": "MASTER COMPOUND", "Final Mixing": "FINAL COMPOUND",
    "Building": "Green Tyres", "Bead": "Bead Apex", "Calendering": "Capstrip Mother Roll",
}


def main() -> None:
    b = pd.read_excel(BOM, engine="openpyxl")
    b["child"] = b["child"].astype(str).str.strip()
    b["cd"] = b["child_description"].astype(str).str.strip()
    # unambiguous BOM type only
    bom_type = {}
    for c, g in b.groupby("child"):
        ts = sorted({x for x in g["cd"] if x and x != "nan"})
        if len(ts) == 1:
            bom_type[c] = ts[0]

    a = pd.read_excel(AGING, engine="openpyxl")
    a["ItemCode"] = a["ItemCode"].astype(str).str.strip()
    equip = dict(zip(a["ItemCode"], a["Equipment"].astype(str).str.strip()))

    w = pd.read_csv(WIP, dtype=str)
    wip_codes = set(w["itemcode"].astype(str).str.strip())

    base = pd.read_csv(TARGETS[0], dtype=str)
    base["ItemCode"] = base["ItemCode"].astype(str).str.strip()
    known = set(base["ItemCode"])

    add = []
    for c in sorted(wip_codes - known):
        t = bom_type.get(c)
        if not t:
            continue                      # no unambiguous BOM type -> never invent one
        eq = equip.get(c)
        agree = (EQUIP_OK.get(eq) == t) if eq in EQUIP_OK else None
        add.append({"ItemCode": c, "ItemType": t,
                    "aging_Equipment": eq or "", "equip_agrees": agree})

    if not add:
        print("nothing to add — itemType master already covers every typeable WIP code")
        return

    df = pd.DataFrame(add)
    disagree = df[df["equip_agrees"] == False]
    if len(disagree):
        print("!! BOM type disagrees with the aging Equipment column — NOT adding these:")
        print(disagree.to_string(index=False))
        df = df[df["equip_agrees"] != False]

    new_rows = df[["ItemCode", "ItemType"]]
    print(f"adding {len(new_rows)} rows (source: bom.child_description, "
          f"cross-checked vs aging Equipment)\n")
    print(new_rows.groupby("ItemType").size().to_string())

    for t in TARGETS:
        if not os.path.exists(t):
            print(f"  [skip] {t} not found")
            continue
        cur = pd.read_csv(t, dtype=str)
        cur["ItemCode"] = cur["ItemCode"].astype(str).str.strip()
        fresh = new_rows[~new_rows["ItemCode"].isin(set(cur["ItemCode"]))]
        if not len(fresh):
            print(f"  [skip] {os.path.basename(t)}: already up to date")
            continue
        shutil.copy2(t, t + ".bak")
        out = pd.concat([cur, fresh], ignore_index=True)
        out.to_csv(t, index=False)
        print(f"  [ok] {t.split(os.sep)[-2]}/{os.path.basename(t)}: "
              f"{len(cur)} -> {len(out)} rows (+{len(fresh)})   backup written")


if __name__ == "__main__":
    main()
