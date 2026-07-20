"""
check_master_integrity.py — cross-master structural integrity sweep for CTP PCR.

Hunts the class of defect that phase0 cannot see: not "a value is wrong" but
"two masters disagree with each other, and the gap becomes free material / free
time / an immortal item".

The seed case: EGSL01 is a BOM *child* (steel belts eat it) but never a BOM
*Parent* (nothing makes it). The routing builds it on machine 601 for 142 h and
names its input as EG01 — which exists in no BOM row at all. Result: 238,445 m of
edge-gum strip produced from zero kilograms of compound, and no shortage raised,
because you cannot be short of what you never demanded.

Reads the LIVE masters in ctp_inputfiles/. Read-only; writes a report CSV.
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
OUT = os.path.join(HERE, "MASTER_INTEGRITY_REPORT.csv")

# Item types that are PURCHASED (never produced) — absence of a recipe/routing is correct.
PURCHASED = {
    "natural rubber", "synethic rubber", "synthetic rubber", "carbon black",
    "rubber chemicals", "process oil", "nylon fabric", "steel tyre cord",
    "bead wire", "small chemical", "zince oxide", "zinc oxide", "misc.",
    "tube valves &acce.", "work away",
}

findings: list[dict] = []


def add(sev, check, n, detail, sample):
    findings.append({"severity": sev, "check": check, "count": n,
                     "detail": detail, "sample": str(sample[:10])})


def main() -> None:
    b = pd.read_excel(BOM, engine="openpyxl")
    r = pd.read_excel(RTG, engine="openpyxl")
    it = pd.read_csv(ITY, dtype=str)
    ag = pd.read_csv(AGE, dtype=str)

    b["Parent"] = b["Parent"].astype(str).str.strip()
    b["child"] = b["child"].astype(str).str.strip()
    b["qty"] = pd.to_numeric(b["child_quantity"], errors="coerce")
    r["rp"] = r["routed_product"].astype(str).str.strip()

    parents = set(b["Parent"])
    kids = set(b["child"])
    all_bom = parents | kids
    routed = set(r["rp"])
    ityp = dict(zip(it["ItemCode"].astype(str).str.strip(),
                    it["ItemType"].astype(str).str.strip()))
    aged = set(ag["ItemCode"].astype(str).str.strip())

    def is_purchased(code):
        return str(ityp.get(code, "")).lower() in PURCHASED

    # ---- 1. routed but no recipe: PRODUCED FROM NOTHING ---------------------
    x = sorted(p for p in routed if p not in parents)
    add("BLOCKER", "routed_but_no_bom_recipe", len(x),
        "routing BUILDS it, BOM says it is made from NOTHING -> its inputs are "
        "never demanded (free material)", x)

    # ---- 2. routing names an input that is in no BOM row --------------------
    ghost = {}
    for _, row in r.iterrows():
        raw = str(row.get("input_components_from_bom", "")).strip()
        if not raw or raw.lower() == "nan":
            continue
        for c in [t.strip() for t in raw.split(",") if t.strip()]:
            if c not in all_bom:
                ghost.setdefault(c, set()).add(row["rp"])
    add("BLOCKER", "routing_input_not_in_bom", len(ghost),
        "routing.input_components_from_bom names a component that exists NOWHERE "
        "in the BOM -> the two masters contradict each other",
        sorted(ghost))

    # ---- 3. produced BOM item with NO routing op: unschedulable -------------
    x = sorted(c for c in kids
               if c not in routed and not is_purchased(c) and c in ityp)
    add("BLOCKER", "produced_but_no_routing", len(x),
        "BOM produces it (it has a type and is not purchased) but NO routing op -> "
        "silently never scheduled; its consumers build without it", x)

    # ---- 4. self-referencing BOM row ---------------------------------------
    x = sorted(set(b.loc[b["Parent"] == b["child"], "Parent"]))
    add("BLOCKER", "bom_self_reference", len(x),
        "a BOM row where Parent == child -> infinite loop / self-consuming item", x)

    # ---- 5. code with NO itemtype ------------------------------------------
    x = sorted(c for c in all_bom if c not in ityp and c != "nan")
    add("MAJOR", "bom_code_no_itemtype", len(x),
        "BOM code absent from the itemtype master -> no aging class, no MPQ class, "
        "falls through every type-keyed rule", x)

    # ---- 6. produced item with NO aging row ---------------------------------
    prod = {c for c in all_bom if c in ityp and not is_purchased(c)}
    x = sorted(c for c in prod if c not in aged)
    by_type: dict[str, int] = {}
    for c in x:
        by_type[ityp[c]] = by_type.get(ityp[c], 0) + 1
    add("MAJOR", "produced_no_aging_row", len(x),
        f"no aging row -> shelf life falls to a type default or, if the type has no "
        f"default either, to 1e9 h (IMMORTAL). By type: {by_type}", x)

    # ---- 7. same (Parent, child) listed TWICE with different qty -------------
    dup = (b.groupby(["Parent", "child"])["qty"]
             .nunique().reset_index(name="n_distinct_qty"))
    dup = dup[dup["n_distinct_qty"] > 1]
    add("MAJOR", "bom_duplicate_pair_conflicting_qty", len(dup),
        "the same Parent->child pair appears with DIFFERENT quantities -> whichever "
        "the loader keeps (first? sum?) silently changes the material demand",
        sorted(dup["child"].unique()))

    # ---- 8. child_quantity == 0 --------------------------------------------
    z = b[b["qty"] == 0]
    add("WARN", "bom_zero_child_quantity", len(z),
        "child adds ZERO demand (known: unused alternatives — verify before acting)",
        sorted(z["child"].unique()))

    # ---- 9. routing row with no machine / no rate ---------------------------
    blank = r[r["machines"].isna() | (r["machines"].astype(str).str.strip() == "")]
    add("MAJOR", "routing_blank_machine", len(blank),
        "routed_product with NO machine -> no capacity to place on; the dept-pool "
        "fallback is an INFERENCE, not data", sorted(blank["rp"].unique()))
    nort = r[r["proc_time"].isna() | (pd.to_numeric(r["proc_time"], errors="coerce") <= 0)]
    add("MAJOR", "routing_no_proc_time", len(nort),
        "no proc_time -> op_duration_min returns the 1.0-minute floor: a real "
        "operation costs one minute", sorted(nort["rp"].unique()))

    # ---- 10. BATCH-rate op with no batch_size -------------------------------
    isb = r["proc_time_UOM"].astype(str).str.upper().str.contains("BATCH", na=False)
    nb = r[isb & (pd.to_numeric(r["batch_size"], errors="coerce").fillna(0) <= 0)]
    add("MAJOR", "batch_rate_no_batch_size", len(nb),
        "proc_time_UOM is per-BATCH but batch_size is blank -> op_duration_min falls "
        "back to PER-PIECE timing (qty x min/batch): a massive over-time",
        sorted(nb["rp"].unique()))

    # ---- 11. same item, inconsistent UOM across BOM rows --------------------
    u = (b.groupby("child")["child_Unit"].nunique().reset_index(name="n"))
    u = u[u["n"] > 1]
    add("MAJOR", "bom_item_multiple_uom", len(u),
        "the SAME item is consumed in different units in different rows (e.g. M and "
        "KG) -> the demand sum is dimensionally meaningless", sorted(u["child"]))

    # ---- 12. same item, more than one itemtype ------------------------------
    t2 = (b.groupby("child")["child_description"].nunique().reset_index(name="n"))
    t2 = t2[t2["n"] > 1]
    add("MAJOR", "bom_item_multiple_itemtype", len(t2),
        "the same item carries MORE THAN ONE child_description (= ItemType) -> every "
        "type-keyed rule (aging, MPQ) is a coin flip", sorted(t2["child"]))

    # ---- 13. aging min > max ------------------------------------------------
    def h(v, u):
        try:
            v = float(v)
        except (TypeError, ValueError):
            return None
        u = str(u).strip().lower()
        return v * 24 if u.startswith("day") else v
    bad = []
    for _, row in ag.iterrows():
        mn = h(row.get("MinAging"), row.get("MinAgingUnit"))
        mx = h(row.get("MaxAging"), row.get("MaxAgingUnit"))
        if mn is not None and mx is not None and mn > mx:
            bad.append(row["ItemCode"])
    add("MAJOR", "aging_min_gt_max", len(bad),
        "MinAging > MaxAging -> an impossible window; build_aging_map CLAMPS it to a "
        "zero-width window, silently", bad)

    # ---- 14. routed product with no itemtype --------------------------------
    x = sorted(p for p in routed if p not in ityp)
    add("MAJOR", "routed_no_itemtype", len(x),
        "routed product absent from itemtype master -> no aging, no MPQ class", x)

    # ---- report -------------------------------------------------------------
    df = pd.DataFrame(findings)
    order = {"BLOCKER": 0, "MAJOR": 1, "WARN": 2}
    df = df.sort_values(["severity", "count"],
                        key=lambda s: s.map(order) if s.name == "severity" else -s)
    df.to_csv(OUT, index=False)

    print(f"BOM     : {os.path.basename(BOM)}  ({len(b):,} rows)")
    print(f"ROUTING : {os.path.basename(RTG)}  ({len(r):,} rows)\n")
    for _, f in df.iterrows():
        if f["count"] == 0:
            print(f"  [ok]      {f['check']}")
    print()
    for _, f in df.iterrows():
        if f["count"] == 0:
            continue
        print(f"  [{f['severity']:7s}] {f['check']:34s} {f['count']:>6,}")
        print(f"            {f['detail']}")
        print(f"            e.g. {f['sample']}\n")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
