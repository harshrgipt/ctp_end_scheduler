"""
build_wip_crosswalk.py — MES(WIP) <-> planning(BOM/demand) code crosswalk for CTP PCR.

The opening-WIP file (opening_wip.csv) is written in MES/SMARTMIS station codes; the
BOM and demand are written in planning codes. Because the two never match, ~52% of WIP
rows (20,606 / 39,510) net against nothing -> the scheduler builds fresh what is on the
floor. This script derives every pattern pair it CAN prove mechanically, and lists the
rest as blank rows for the plant to fill.

CONFIDENCE TIERS (column `tier`):
  A  mechanical, high confidence — a pure prefix swap keeping the full code
     (verified: the target exists in the BOM).  e.g. B1-TBLT001 -> B1-PBLT001
  B  number-preserving, PLAUSIBLE — target exists but only the numeric core is shared,
     and IL001..IL090 are dense so a hit is nearly guaranteed. MUST be plant-verified.
     e.g. SQ-002 / TIL-002 -> IL002
  C  suffix rule.  e.g. CAP 66 -> CAP 66 - CAPSTRIP
  D  NO mechanical rule — WIP and BOM numbering are unrelated; needs an explicit plant
     lookup (target left blank).  SideWall TSW-*, Bead Apex TBAPBD-*, Ply/RubPly TBP-*
  E  NO BOM/demand target exists at all — the item is folded into a parent build or is
     a TBR/alternate not in the PCR plan (target left blank, reason given).

Output: WIP_CODE_CROSSWALK_CTP.xlsx  (sheet `crosswalk` + `summary`).
Compound families (Master/Final/Small Chemical/Calandered Roll) are deliberately EXCLUDED
from the auto-map: their unmatched WIP codes (B96, A1031, 30G ...) are absent from the BOM
entirely (not even qty-0 alternates), i.e. compounds for products not in THIS month's plan,
not a namespace rename. They are summarised, not paired.
"""
from __future__ import annotations
import os
import re
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
M = os.path.join(HERE, "ctp_inputfiles")
BOM = os.path.join(M, "jkt_bom_pcr 15.xlsx")
WIP = os.path.join(M, "opening_wip.csv")
OUT = os.path.join(HERE, "WIP_CODE_CROSSWALK_CTP.xlsx")

COMPOUND = {"MASTER COMPOUND", "FINAL COMPOUND", "SMALL CHEMICAL", "CALANDARED ROLL"}


def last_num(s: str) -> str:
    m = re.findall(r"\d+", s)
    return m[-1] if m else ""


def main() -> None:
    b = pd.read_excel(BOM, engine="openpyxl")
    b["child"] = b["child"].astype(str).str.strip()
    b["cd"] = b["child_description"].astype(str).str.strip()
    all_bom = set(b["child"]) | set(b["Parent"].astype(str).str.strip())
    bom_by_type = {t: sorted(set(g["child"])) for t, g in b.groupby("cd")}

    w = pd.read_csv(WIP, dtype=str)
    w["itemcode"] = w["itemcode"].astype(str).str.strip()
    w["inv"] = pd.to_numeric(w["inventory"], errors="coerce")

    rows = []

    def emit(itype, wip, target, tier, rule, note):
        rows.append({"item_type": itype, "wip_code": wip, "bom_demand_code": target,
                     "tier": tier, "rule": rule, "verified_target_in_bom":
                     (target in all_bom) if target else False, "note": note})

    for t, g in w.groupby("item_type"):
        unm = sorted(c for c in g["itemcode"].unique() if c not in all_bom)
        if not unm:
            continue
        T = str(t).upper()

        # ---- compounds: not a namespace rename; summarise, do not pair ------
        if T in COMPOUND:
            for c in unm:
                emit(t, c, "", "E",
                     "compound not in this month's BOM",
                     "absent from BOM entirely (not a qty-0 alternate) -> compound for "
                     "a product not in the June plan; NOT a namespace mismatch")
            continue

        for c in unm:
            # ---- A: Steel Belt  TBLT -> PBLT (full code preserved) ----------
            if "TBLT" in c:
                cand = c.replace("TBLT", "PBLT")
                if cand in all_bom:
                    emit(t, c, cand, "A", "TBLT -> PBLT (prefix swap)",
                         "high confidence: full code preserved, target exists")
                    continue
                emit(t, c, "", "E", "TBLT -> PBLT",
                     "target absent (B4-* = TBR/rubberized, not in PCR BOM)")
                continue

            # ---- B: Inner Liner  SQ-###/TIL-### -> IL### --------------------
            if T == "INNER LINER" and (c.startswith("SQ-") or c.startswith("TIL-")):
                n = last_num(c)
                cand = f"IL{n.zfill(3)}"
                if cand in all_bom:
                    emit(t, c, cand, "B", "SQ-NNN / TIL-NNN -> ILNNN (number kept)",
                         "PLAUSIBLE but UNVERIFIED: IL001-090 dense, so a hit is near-"
                         "certain regardless of correctness. Plant must confirm.")
                    continue

            # ---- C: Cap Strip  CAP 66 -> CAP 66 - CAPSTRIP ------------------
            if T == "CAP STRIP" and c.upper().startswith("CAP"):
                cand = [x for x in bom_by_type.get("Cap Strip", []) if x.startswith(c)]
                emit(t, c, cand[0] if cand else "", "C",
                     "CAP nn -> 'CAP nn - CAPSTRIP' (suffix add)",
                     "suffix reconciliation; also splits into -MOTHERROLL")
                continue

            # ---- D: no mechanical rule (numbers do not align) ---------------
            if T in ("SIDEWALL", "BEAD APEX", "PLY", "PRE CUT ROLL MATERIAL",
                     "SLITTED MATERIAL"):
                emit(t, c, "", "D", f"{T}: WIP vs BOM numbering unrelated",
                     f"needs explicit plant lookup; BOM {t} pool = "
                     f"{bom_by_type.get(t, [])[:5]}...")
                continue

            # ---- E: no BOM/demand target exists at all ----------------------
            reason = {
                "CARCASS": "BOM folds carcass into the GT build -> no demand line",
                "PRE-ASSEMBLY": "master EUTPA-*, no demand line",
                "SHOULDER PAD": "master EUSP*, no demand line",
                "RUBBERIZED PLY": "no PCR BOM codes (0) -> TBR or folded",
                "RUBBERIZED STEEL BELT": "no PCR BOM codes -> TBR",
                "GREEN_TYRE": "WIP uses size names (10.00 R 20 JDE); BOM uses SKU codes",
            }.get(T, "no BOM target of this type")
            emit(t, c, "", "E", f"{T}: no target", reason)

    cx = pd.DataFrame(rows)

    # ---- summary ------------------------------------------------------------
    s = (cx.groupby(["item_type", "tier"])
           .agg(wip_codes=("wip_code", "nunique"),
                auto_mapped=("verified_target_in_bom", "sum"))
           .reset_index())
    tier_desc = {"A": "mechanical, high confidence",
                 "B": "number-preserving, MUST verify",
                 "C": "suffix rule",
                 "D": "no rule — plant lookup needed",
                 "E": "no BOM target (folded/alternate/TBR)"}
    s["tier_meaning"] = s["tier"].map(tier_desc)

    with pd.ExcelWriter(OUT, engine="openpyxl") as xl:
        cx.sort_values(["tier", "item_type", "wip_code"]).to_excel(
            xl, sheet_name="crosswalk", index=False)
        s.sort_values(["tier", "item_type"]).to_excel(
            xl, sheet_name="summary", index=False)

    print(f"wrote {OUT}\n")
    auto = cx[cx["verified_target_in_bom"]]
    print(f"total unmatched WIP codes paired/listed : {len(cx)}")
    print(f"AUTO-MAPPED (target verified in BOM)     : {len(auto)}  "
          f"(tiers A/B/C)")
    print(f"need plant lookup / no target (D/E)      : {len(cx) - len(auto)}\n")
    print("by tier:")
    print(cx.groupby("tier").agg(codes=("wip_code", "size"),
                                 mapped=("verified_target_in_bom", "sum")).to_string())
    print("\nsample AUTO-MAPPED pairs:")
    print(auto[["item_type", "wip_code", "bom_demand_code", "tier"]]
          .head(12).to_string(index=False))


if __name__ == "__main__":
    main()
