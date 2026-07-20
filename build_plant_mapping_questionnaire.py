"""
build_plant_mapping_questionnaire.py — WIP<->BOM code questionnaire for the CTP plant.

The opening-WIP file uses MES/SMARTMIS station codes; the BOM/demand use planning codes.
Where they don't match, the scheduler cannot net that WIP and rebuilds it fresh. This
script lists EVERY unmapped WIP component and proposes CANDIDATE BOM counterparts, so the
plant can answer one question per row: "is the WIP code and the BOM code the SAME item?"

IMPORTANT — these are CANDIDATES TO VERIFY, NOT confirmed mappings.
Evidence already gathered says several of the obvious-looking pairs are probably NOT the
same item, because the WIP file is a COMBINED PCR+TBR snapshot:
  * B1-TBLT001 comes from the BeltTBR line;  B1-PBLT001 comes from BeltPCR.
    Different tyres that happen to share the trailing number.
  * SQ-###/TIL-### come from TBRIL (TBR inner liner); PCR inner liner is IL###.
So a matching number proves NOTHING on its own — that is exactly why the plant must answer.
Each candidate row carries the source evidence so the plant can judge.

Output: PLANT_WIP_BOM_MAPPING_QUESTIONNAIRE.xlsx
  1. README                  - how to fill it in
  2. unmapped_components     - every WIP code with no BOM match (the ask list)
  3. candidate_pairs         - WIP code -> candidate BOM code, with a blank ANSWER column
  4. no_candidate_found      - unmapped WIP codes where no counterpart could be proposed
"""
from __future__ import annotations
import os
import re
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
M = os.path.join(HERE, "ctp_v6_v2", "ctp_inputfiles")
BOM = os.path.join(M, "jkt_bom_pcr 15.xlsx")
WIP = os.path.join(M, "opening_wip.csv")
OUT = os.path.join(HERE, "PLANT_WIP_BOM_MAPPING_QUESTIONNAIRE.xlsx")

# WIP code family -> (BOM family, rule label, evidence note)
FAMILIES = [
    (r"^SQ-(\d+)$",        "IL{n:03d}",       "SQ-NNN -> ILNNN (number kept)",
     "WIP SQ- comes from TBRIL (TBR inner liner). PCR inner liner is IL###. "
     "Likely DIFFERENT items - please confirm."),
    (r"^TIL-(\d+)$",       "IL{n:03d}",       "TIL-NNN -> ILNNN (number kept)",
     "WIP TIL- comes from TBRIL (TBR inner liner). Likely DIFFERENT - confirm."),
    (r"^B1-TBLT(\d+)$",    "B1-PBLT{n:03d}",  "B1-TBLT### -> B1-PBLT### (T->P swap)",
     "WIP TBLT comes from BeltTBR; BOM PBLT comes from BeltPCR. Likely DIFFERENT - confirm."),
    (r"^B2-TBLT(\d+)$",    "B2-PBLT{n:03d}",  "B2-TBLT### -> B2-PBLT### (T->P swap)",
     "WIP TBLT=BeltTBR; BOM PBLT=BeltPCR. Likely DIFFERENT - confirm."),
    (r"^B3-TBLT(\d+)$",    "B3-PBLT{n:03d}",  "B3-TBLT### -> B3-PBLT###",
     "WIP TBLT=BeltTBR; BOM PBLT=BeltPCR. Likely DIFFERENT - confirm."),
    (r"^B4-TBLT(\d+)$",    "B4-PBLT{n:03d}",  "B4-TBLT### -> B4-PBLT###",
     "WIP TBLT=BeltTBR; BOM PBLT=BeltPCR. Likely DIFFERENT - confirm."),
    (r"^TSW-(\d+)$",       "SWRS{n:02d}",     "TSW-NNN -> SWRSNN (number kept)",
     "WIP TSW = TBR sidewall; BOM SWRS = PCR sidewall (TRIPLEX line). Confirm."),
    (r"^TBP(\d+)$",        "PBP{n:02d}",      "TBP### -> PBP## (T->P swap)",
     "WIP TBP = TBR ply; BOM PBP = PCR ply. Confirm."),
    (r"^TBAPBD(\d+)$",     "BA{n:05d}",       "TBAPBD### -> BA##### (number kept)",
     "WIP TBAPBD = TBR bead apex; BOM BA##### = PCR bead apex. Numbering differs - confirm."),
    (r"^TPA-(\d+)$",       "EUTPA-{n:03d}",   "TPA-NNN -> EUTPA-NNN",
     "Pre-Assembly: no PCR BOM demand line exists. Confirm whether PCR uses this at all."),
    (r"^SP(\d+)$",         "EUSP{n:03d}",     "SP### -> EUSP###",
     "Shoulder Pad: no PCR BOM demand line exists. Confirm whether PCR uses this at all."),
    (r"^BCFT(\d+)$",       "BCFT{n:03d}",     "BCFT### (same family, other numbers)",
     "Pre-cut roll: BCFT002 IS in the BOM; other BCFT numbers are not. Confirm."),
]

# explicit one-off candidates (not number-driven)
EXPLICIT = [
    ("CAP 66",  "CAP 66 - CAPSTRIP",  "suffix add",
     "SAME item, label suffix differs. BOM also splits CAP 66-MOTHERROLL. High confidence."),
    ("CAP 66",  "CAP 66-MOTHERROLL",  "suffix add (mother roll)",
     "The mother roll the slitter feeds. Confirm which the WIP stock actually is."),
    ("EG01",    "EGSL01",             "routing input -> routed product",
     "routing says EGSL01 is made FROM EG01, but EG01 is not in the BOM. Confirm."),
    ("EG02",    "EGSL02",             "routing input -> routed product",
     "routing says EGSL02 is made FROM EG02, but EG02 is not in the BOM. Confirm."),
    ("EG03",    "EGSL03",             "routing input -> routed product",
     "routing says EGSL03 is made FROM EG03, but EG03 is not in the BOM. Confirm."),
    ("B333ARS", "B333",               "routing input -> routed product",
     "routing says B333 is mixed FROM B333ARS + B333FC; neither is in the BOM. Confirm."),
    ("B333FC",  "B333",               "routing input -> routed product",
     "routing says B333 is mixed FROM B333ARS + B333FC; neither is in the BOM. Confirm."),
]


def main() -> None:
    b = pd.read_excel(BOM, engine="openpyxl")
    b["child"] = b["child"].astype(str).str.strip()
    b["Parent"] = b["Parent"].astype(str).str.strip()
    b["cd"] = b["child_description"].astype(str).str.strip()
    all_bom = set(b["child"]) | set(b["Parent"])
    bom_type = dict(zip(b["child"], b["cd"]))
    bom_by_type: dict[str, list] = {}
    for t, g in b.groupby("cd"):
        bom_by_type[t] = sorted(set(g["child"]))

    w = pd.read_csv(WIP, dtype=str)
    w["itemcode"] = w["itemcode"].astype(str).str.strip()
    w["inv"] = pd.to_numeric(w["inventory"], errors="coerce")
    w["pt"] = pd.to_datetime(w["produced_time"], errors="coerce")

    # ---------- Sheet 2: unmapped components ----------
    unm = w[~w["itemcode"].isin(all_bom)]
    comp = (unm.groupby(["item_type", "itemcode"])
               .agg(wip_rows=("inv", "size"), wip_qty=("inv", "sum"),
                    unit=("unit", lambda s: (sorted({x for x in s if str(x).strip()
                                                     and str(x) != "nan"}) or [""])[0]),
                    oldest=("pt", "min"), newest=("pt", "max"))
               .reset_index()
               .rename(columns={"itemcode": "wip_item_code",
                                "item_type": "wip_item_type"}))
    comp["wip_qty"] = comp["wip_qty"].round(1)
    comp = comp.sort_values(["wip_item_type", "wip_item_code"])

    # ---------- Sheet 3: candidate pairs ----------
    rows = []

    def add(wip_code, wip_type, bom_code, rule, evidence):
        rows.append({
            "wip_item_code": wip_code,
            "wip_item_type": wip_type,
            "bom_item_code": bom_code,
            "bom_item_type": bom_type.get(bom_code, "(not in BOM)"),
            "bom_code_exists_in_BOM": bom_code in all_bom,
            "rule_used": rule,
            "evidence_from_source_data": evidence,
            "PLANT_ANSWER_SAME_ITEM_Y_N": "",     # <- plant fills this
            "PLANT_CORRECT_BOM_CODE_IF_NO": "",   # <- plant fills this
            "plant_notes": "",
        })

    covered = set()
    for _, c in comp.iterrows():
        code, wtype = c["wip_item_code"], c["wip_item_type"]
        hit = False
        for pat, tmpl, rule, ev in FAMILIES:
            m = re.match(pat, code)
            if not m:
                continue
            n = int(m.group(1))
            for cand in {tmpl.format(n=n), tmpl.format(n=n).replace("{n}", str(n))}:
                add(code, wtype, cand, rule, ev)
            hit = True
        for wc, bc, rule, ev in EXPLICIT:
            if code == wc:
                add(code, wtype, bc, rule, ev)
                hit = True
        if hit:
            covered.add(code)

    cand = pd.DataFrame(rows).drop_duplicates(["wip_item_code", "bom_item_code"])
    cand = cand.sort_values(["wip_item_type", "wip_item_code", "bom_item_code"])

    # ---------- Sheet 4: no candidate ----------
    noc = comp[~comp["wip_item_code"].isin(covered)].copy()
    noc["why_no_candidate"] = noc["wip_item_type"].map(
        lambda t: {
            "MASTER COMPOUND": "compound absent from the June BOM entirely - probably a "
                               "compound for a product not in this plan, or TBR. Confirm.",
            "FINAL COMPOUND": "compound absent from the June BOM entirely. Confirm.",
            "SMALL CHEMICAL": "premix/FC partner absent from the June BOM. Confirm.",
            "CALANDARED ROLL": "no same-type BOM code with a matching pattern. Confirm.",
            "Carcass": "BOM folds carcass into the GT build - NO carcass demand line exists.",
            "GREEN_TYRE": "WIP uses tyre SIZE names (e.g. 10.00 R 20 JDE); BOM uses SKU codes.",
            "Rubberized Ply": "no PCR BOM codes of this type (0) - likely TBR only.",
            "Rubberized Steel Belt": "no PCR BOM codes of this type - likely TBR only.",
            "SLITTED MATERIAL": "no same-type BOM code with a matching pattern. Confirm.",
            "Tread": "no same-type BOM code with a matching pattern. Confirm.",
        }.get(str(t), "no counterpart could be proposed - please supply the BOM code."))
    noc["PLANT_CORRECT_BOM_CODE"] = ""
    noc["plant_notes"] = ""

    # ---------- Sheet 1: README ----------
    readme = pd.DataFrame({"HOW TO USE THIS FILE": [
        "PURPOSE: the scheduler cannot net opening WIP against demand when the WIP code and "
        "the BOM code differ. Please confirm, per row, whether the two codes are the SAME "
        "physical item.",
        "",
        "SHEET 'candidate_pairs'  <-- THE MAIN ASK",
        "  Each row = one WIP code + one CANDIDATE BOM code we think MIGHT be the same item.",
        "  Fill in:  PLANT_ANSWER_SAME_ITEM_Y_N   ->  Y or N",
        "            PLANT_CORRECT_BOM_CODE_IF_NO ->  if N, the correct BOM code (or 'none')",
        "",
        "WARNING - these are GUESSES, not findings. A matching number proves nothing.",
        "  Our source data suggests several pairs are probably DIFFERENT items:",
        "   - B1-TBLT001 (WIP) is produced on the BeltTBR line; B1-PBLT001 (BOM) on BeltPCR.",
        "   - SQ-002 / TIL-002 (WIP) are produced on TBRIL (TBR inner liner); IL002 is PCR.",
        "  The opening-WIP file is a COMBINED PCR + TBR snapshot, but the scheduler is "
        "PCR-only. So many of these WIP codes may be TBR stock that PCR never consumes - "
        "in which case the answer is simply N / 'none', and that is a valid, useful answer.",
        "",
        "SHEET 'unmapped_components' : every WIP code with no BOM match, with qty on hand.",
        "SHEET 'no_candidate_found'  : unmapped WIP codes we could not even guess a "
        "counterpart for - please supply the BOM code if one exists.",
        "",
        f"Generated from: {os.path.basename(WIP)} and {os.path.basename(BOM)}",
    ]})

    with pd.ExcelWriter(OUT, engine="openpyxl") as xl:
        readme.to_excel(xl, sheet_name="README", index=False)
        comp.to_excel(xl, sheet_name="unmapped_components", index=False)
        cand.to_excel(xl, sheet_name="candidate_pairs", index=False)
        noc.to_excel(xl, sheet_name="no_candidate_found", index=False)

    print(f"wrote {OUT}\n")
    print(f"unmapped WIP components : {len(comp)}")
    print(f"candidate pairs to ask   : {len(cand)}  (covering {cand.wip_item_code.nunique()} WIP codes)")
    print(f"no candidate found       : {len(noc)}\n")
    print("candidate pairs by family:")
    print(cand.groupby("rule_used").agg(pairs=("wip_item_code", "size"),
                                        target_exists=("bom_code_exists_in_BOM", "sum")).to_string())
    print("\nsample:")
    print(cand[["wip_item_code", "bom_item_code", "bom_code_exists_in_BOM", "rule_used"]]
          .head(14).to_string(index=False))


if __name__ == "__main__":
    main()
