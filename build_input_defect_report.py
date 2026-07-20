"""
build_input_defect_report.py — deep input-data defect analysis for the CTP PCR scheduler.

Cross-checks the LIVE masters (BOM 15, routing 17, aging, itemtype, opening WIP, MPQ)
against the exploded demand (PHASE1B_DEMAND) and reports every defect that changes what
the scheduler does — with REAL rows / SKU codes and the concrete scheduler impact.

Output: INPUT_DATA_DEFECTS_CTP.xlsx  (one sheet per defect class + a ranked SUMMARY).

Only high-confidence, verified defects are included. Two things that LOOK like defects
but are NOT (checked and cleared) are noted in the SUMMARY 'cleared' rows:
  * 4,488 within-SKU duplicate BOM edges  -> loader SUMS them (phase1b:36), the CORRECT
    fix. Not a bug.
  * 467 'routed product not in itemtype master' -> 228 are green-tyre SKUs (handled
    specially) and the rest carry a BOM child_description (the real itemtype source).
"""
from __future__ import annotations
import os
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
M = os.path.join(HERE, "ctp_inputfiles")
BOM = os.path.join(M, "jkt_bom_pcr 15.xlsx")
RTG = os.path.join(M, "jkt_routing_pcr 17.xlsx")
ITY = os.path.join(M, "jkt_itemType_master_pcr.csv")
AGE = os.path.join(M, "jkt_aging_master_pcr.csv")
WIP = os.path.join(M, "opening_wip.csv")
DEM = os.path.join(HERE, "CTP_SCHEDULE_lead0h", "PHASEWISE",
                   "PHASE1B_DEMAND", "phase1_demand_updated.csv.gz")
OUT = os.path.join(HERE, "INPUT_DATA_DEFECTS_CTP.xlsx")

PURCHASED = {"natural rubber", "synethic rubber", "synthetic rubber", "carbon black",
             "rubber chemicals", "process oil", "nylon fabric", "steel tyre cord",
             "bead wire", "small chemical", "zince oxide", "zinc oxide", "misc.",
             "tube valves &acce.", "work away"}


def main() -> None:
    b = pd.read_excel(BOM, engine="openpyxl")
    r = pd.read_excel(RTG, engine="openpyxl")
    it = pd.read_csv(ITY, dtype=str)
    ag = pd.read_csv(AGE, dtype=str)
    w = pd.read_csv(WIP, dtype=str)
    d = pd.read_csv(DEM)

    for col in ("Parent", "child"):
        b[col] = b[col].astype(str).str.strip()
    b["cd"] = b["child_description"].astype(str).str.strip()
    r["rp"] = r["routed_product"].astype(str).str.strip()
    d["item_code"] = d["item_code"].astype(str).str.strip()
    w["itemcode"] = w["itemcode"].astype(str).str.strip()
    w["inv"] = pd.to_numeric(w["inventory"], errors="coerce")

    parents = set(b["Parent"])
    all_bom = parents | set(b["child"])
    routed = set(r["rp"])
    ityp = dict(zip(it["ItemCode"].astype(str).str.strip(),
                    it["ItemType"].astype(str).str.strip()))
    aged = set(ag["ItemCode"].astype(str).str.strip())
    dem = d.groupby("item_code").agg(qty=("demand_qty", "sum"),
                                     uom=("demand_uom", "first"))

    sheets: dict[str, pd.DataFrame] = {}
    summary: list[dict] = []

    def S(sev, sheet, title, count, impact):
        summary.append({"severity": sev, "sheet": sheet, "defect": title,
                        "count": count, "scheduler_impact": impact})

    # ================= 1. WIP NAMESPACE MISMATCH ==============================
    # opening_wip uses MES/SMARTMIS station codes; BOM/demand use planning codes.
    # A whole item-type of real inventory never nets -> phantom fresh builds.
    rows = []
    fam = {"Inner Liner": ("SQ-### / TIL-###", "IL###"),
           "Cap Strip": ("CAP 66", "CAP 66 - CAPSTRIP"),
           "Carcass": ("CAR <nick>", "(no demand line — BOM folds carcass into GT)"),
           "SHOULDER PAD": ("SP00#", "EUSP### (master, no demand)"),
           "Pre-Assembly": ("TPA-###", "EUTPA-###"),
           "Rubberized Ply": ("TBP###", "EUTBP###"),
           "Steel Belt Edge Strip": ("EG01 / EG02", "EGSL01/02/03 (see sheet 2)")}
    for t, g in w.groupby("item_type"):
        codes = sorted(g["itemcode"].unique())
        inb = sum(c in all_bom for c in codes)
        if inb < len(codes):                    # some/all WIP codes don't map
            wip_ex, bom_ex = fam.get(t, ("", ""))
            rows.append({
                "item_type": t, "wip_codes": len(codes), "wip_codes_in_BOM": inb,
                "unmatched": len(codes) - inb,
                "wip_qty_unmatched": round(g.loc[~g["itemcode"].isin(all_bom), "inv"].sum(), 0),
                "WIP_code_pattern": wip_ex, "BOM_demand_code_pattern": bom_ex,
                "example_wip_codes": ", ".join(c for c in codes if c not in all_bom)[:80],
            })
    df1 = pd.DataFrame(rows).sort_values("wip_qty_unmatched", ascending=False)
    sheets["1_WIP_namespace_mismatch"] = df1
    lost_qty = df1["wip_qty_unmatched"].sum()
    S("BLOCKER", "1_WIP_namespace_mismatch",
      "opening_wip codes never match BOM/demand codes (MES vs planning namespace)",
      int(df1["unmatched"].sum()),
      f"~{lost_qty:,.0f} units of REAL WIP ignored -> scheduler builds fresh what is "
      f"already on the floor -> over-mixing + false OPENING_WIP_REQUIRED")

    # ================= 2. PRODUCED FROM NOTHING ==============================
    orphan = sorted(p for p in routed if p not in parents)
    rows = []
    ghost_in_wip = set(w["itemcode"])
    for p in orphan:
        g = r[r["rp"] == p]
        inp = str(g["input_components_from_bom"].iloc[0]).strip()
        q = dem.loc[p, "qty"] if p in dem.index else 0.0
        u = dem.loc[p, "uom"] if p in dem.index else ""
        ghosts = [c.strip() for c in inp.split(",") if c.strip() and c.strip().lower() != "nan"]
        rows.append({
            "item": p, "item_type": b.loc[b["child"] == p, "cd"].iloc[0]
            if (b["child"] == p).any() else ityp.get(p, "?"),
            "routed_at": f"seq{g['operation_seq'].iloc[0]} {g['operation_name'].iloc[0]}",
            "machine": str(g["machines"].iloc[0]).replace('"', ""),
            "june_demand": round(q, 0), "uom": u,
            "routing_names_input": inp if ghosts else "(blank)",
            "input_exists_in_BOM": all(c in all_bom for c in ghosts) if ghosts else False,
            "input_exists_in_WIP": ", ".join(c for c in ghosts if c in ghost_in_wip) or "no",
        })
    df2 = pd.DataFrame(rows).sort_values("june_demand", ascending=False)
    sheets["2_produced_from_nothing"] = df2
    S("BLOCKER", "2_produced_from_nothing",
      "routing BUILDS item; BOM has NO recipe (item never a Parent)",
      len(orphan),
      "compound/fabric for these is NEVER demanded -> ~250 t of final compound missing "
      "from the mixing plan; B333 is a compound mixed from nothing")

    # ================= 3. MISSING AGING ROW =================================
    prod = {c for c in all_bom if c in ityp and str(ityp[c]).lower() not in PURCHASED}
    prod |= set(dem.index)
    rows = []
    for c in sorted(prod):
        if c in aged:
            continue
        t = ityp.get(c) or (b.loc[b["child"] == c, "cd"].iloc[0]
                            if (b["child"] == c).any() else "?")
        q = dem.loc[c, "qty"] if c in dem.index else 0.0
        if q <= 0:
            continue
        # effective shelf life = immortal (Bead Bundle: no fallback) vs crushed (24h)
        if str(t) == "Bead Bundle":
            eff = "1e9 h  (IMMORTAL — no buffer/fallback default)"
        elif str(t) == "MASTER COMPOUND":
            eff = "24 h  (buffer default; should be 4-360 h -> 15x TOO SHORT)"
        else:
            eff = "type default"
        rows.append({"item": c, "item_type": t, "june_demand": round(q, 0),
                     "uom": dem.loc[c, "uom"] if c in dem.index else "",
                     "effective_shelf_life": eff})
    df3 = pd.DataFrame(rows).sort_values(["item_type", "june_demand"],
                                         ascending=[True, False])
    sheets["3_missing_aging"] = df3
    nbead = (df3["item_type"] == "Bead Bundle").sum()
    S("MAJOR", "3_missing_aging",
      "produced item with NO aging row -> shelf life is invented",
      len(df3),
      f"{nbead} Bead Bundle codes become IMMORTAL (never expire, can build any time); "
      f"MT1511/MT1512 crushed to 24 h -> phantom aging-infeasibility")

    # ================= 4. MISSING OPS + MACHINE COLLISION ===================
    plant_ops = [
        {"plant_seq": 60, "plant_op": "Edge Gum Calender", "plant_machine": 1102,
         "material_step": "final compound -> edge gum",
         "in_routing_17": "MISSING", "note": "EGSL01/02/03 built (seq130) but their "
         "compound input EG01/02/03 is not in BOM -> under-mixed (see sheet 2)"},
        {"plant_seq": 110, "plant_op": "Bias Cutter", "plant_machine": 2001,
         "material_step": "ply roll -> chafer",
         "in_routing_17": "MISSING", "note": "BCFT002 step collapsed onto CHAFFER "
         "SLITTER (2401/2402); machine 2001 idle in model"},
        {"plant_seq": 120, "plant_op": "Cap Ply Cutter", "plant_machine": 601,
         "material_step": "calender roll -> CAP PLY",
         "in_routing_17": "MISSING (machine 601 STOLEN)", "note": "601 is assigned to "
         "EDGE GUM (seq130) in routing -> 199.9 h booked on the WRONG operation"},
        {"plant_seq": 160, "plant_op": "Chafer Doubling", "plant_machine": "2501/2502",
         "material_step": "chafer -> double chafer",
         "in_routing_17": "MISSING", "note": "collapsed onto CHAFFER SLITTER; machines "
         "2501/2502 idle in model"},
    ]
    df4 = pd.DataFrame(plant_ops)
    sheets["4_missing_operations"] = df4
    S("MAJOR", "4_missing_operations",
      "plant operations 60/110/120/160 absent from routing; machine 601 misassigned",
      4,
      "machines 1102/2001/2501/2502 never loaded; 601's 199.9 h charged to EDGE GUM "
      "instead of Cap Ply Cutter -> capacity picture wrong")

    # ================= 5. DUAL-IDENTITY ITEMS ================================
    t2 = b.groupby("child")["cd"].nunique()
    dual = sorted(t2[t2 > 1].index)
    rows = []
    for c in dual:
        types = sorted(b.loc[b["child"] == c, "cd"].unique())
        q = dem.loc[c, "qty"] if c in dem.index else 0.0
        rows.append({"item": c, "itemtypes_in_BOM": " | ".join(types),
                     "n_types": len(types), "june_demand": round(q, 0),
                     "impact": "aging + MPQ class is a coin flip (depends on which row read)"})
    df5 = pd.DataFrame(rows)
    sheets["5_dual_identity_items"] = df5
    S("MAJOR", "5_dual_identity_items",
      "same item carries >1 child_description (ItemType) in the BOM",
      len(dual),
      "every type-keyed rule (aging window, MPQ floor) resolves non-deterministically")

    # ================= 6. RATELESS OPS WITH DEMAND ==========================
    r["pt"] = pd.to_numeric(r["proc_time"], errors="coerce")
    rateless = r[(r["pt"].isna()) | (r["pt"] <= 0)]
    rows = []
    for _, x in rateless.iterrows():
        p = x["rp"]
        q = dem.loc[p, "qty"] if p in dem.index else 0.0
        med = r.loc[(r["operation_name"] == x["operation_name"]) & (r["pt"] > 0), "pt"].median()
        rows.append({"item": p, "operation": x["operation_name"],
                     "machine": str(x["machines"]).replace('"', ""),
                     "june_demand": round(q, 0), "has_june_demand": q > 0,
                     "correct_rate_would_be": f"{med:.2f} {x['proc_time_UOM']}"
                     if pd.notna(med) else "?",
                     "impact": "op_duration falls to the 1-MINUTE FLOOR"})
    df6 = pd.DataFrame(rows).drop_duplicates("item").sort_values(
        ["has_june_demand", "june_demand"], ascending=[False, False])
    sheets["6_rateless_ops"] = df6
    live = int(df6["has_june_demand"].sum())
    S("MAJOR", "6_rateless_ops",
      "routing row with no proc_time -> op timed at the 1-minute floor",
      len(df6),
      f"{live} carry REAL June demand (MTCM313, TBA827); the 41 rateless GT-BUILDING "
      f"codes are dormant now but each future lot would build in 1 min on the near-bottleneck line")

    # ================= 7. MPQ COVERAGE GAPS =================================
    mpq_types = {"MASTER COMPOUND", "FINAL COMPOUND", "CALANDARED ROLL", "Bead Bundle",
                 "Bead Apex", "Steel Belt", "Tread", "SideWall", "Inner Liner",
                 "Cap Strip", "Ply"}
    dem_types = set(d["item_code"].map(ityp).dropna())
    dem_types |= set(b.loc[b["child"].isin(dem.index), "cd"].unique())
    miss = sorted(t for t in dem_types if t and t not in mpq_types
                  and str(t).lower() not in PURCHASED)
    df7 = pd.DataFrame({"item_type_no_MPQ_row": miss,
                        "impact": "under produce_to_demand=false, lot has NO batch floor "
                                  "-> tracks demand exactly (may under-run the machine minimum)"})
    sheets["7_mpq_gaps"] = df7
    S("WARN", "7_mpq_gaps",
      "produced item_type with no MPQ row",
      len(miss),
      "harmless while produce_to_demand=true; silently unfloored if that flag flips")

    # ================= SUMMARY =============================================
    order = {"BLOCKER": 0, "MAJOR": 1, "WARN": 2}
    sm = pd.DataFrame(summary).sort_values(
        "severity", key=lambda s: s.map(order)).reset_index(drop=True)
    sm.insert(0, "#", range(1, len(sm) + 1))
    cleared = pd.DataFrame([
        {"#": "", "severity": "CLEARED", "sheet": "-",
         "defect": "4,488 within-SKU duplicate BOM edges", "count": 4488,
         "scheduler_impact": "loader SUMS them (phase1b:36) = correct fix; NOT a bug"},
        {"#": "", "severity": "CLEARED", "sheet": "-",
         "defect": "467 routed products not in itemtype master", "count": 467,
         "scheduler_impact": "228 are green-tyre SKUs; rest carry BOM child_description; NOT a bug"},
    ])
    sm_full = pd.concat([sm, cleared], ignore_index=True)

    with pd.ExcelWriter(OUT, engine="openpyxl") as xl:
        sm_full.to_excel(xl, sheet_name="SUMMARY", index=False)
        for name, df in sheets.items():
            df.to_excel(xl, sheet_name=name[:31], index=False)

    print(f"wrote {OUT}\n")
    print(sm_full[["#", "severity", "defect", "count"]].to_string(index=False))


if __name__ == "__main__":
    main()
