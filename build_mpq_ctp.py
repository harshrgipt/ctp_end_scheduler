"""
build_mpq_ctp.py — generate a clean, machine-readable MPQ master for CTP PCR.

WHY THIS EXISTS
  `ctp_inputfiles/MOQ (3).xlsx` is not machine-readable as authored:
    1. A SECOND table (per-mixer Minimum Run Qty) is pasted below the main one.
       io_utils.read_mpq() breaks at the "for mixers:" row and DISCARDS it, then
       substitutes a hardcoded _COMPOUND_FLOOR_KG = {MASTER: 690, FINAL: 675}.
    2. Quantities are prose: "3 Batches", "Spool/Dipped Roll length(300)".
    3. Item-type names do not match jkt_itemType_master_pcr.csv:
       "Calendar Roll (Spool)" / "(Dipped Cord)"  vs  the real "CALANDARED ROLL"
       -> the 300 m calender floor NEVER joins and is silently dropped.
    4. Mixer names do not match the routing: MOQ "270F"/"310F" vs routing "F270"/"310".

  This script emits MPQ_CTP_PCR_clean.xlsx with two flat sheets, keyed on the
  EXACT names the scheduler uses, so read_mpq() can consume it without guessing.

OUTPUT
  ctp_inputfiles/MPQ_CTP_PCR_clean.xlsx
    sheet `mpq_item_type` : item_type | min_qty | uom | source | needs_confirm | note
    sheet `mpq_mixer`     : machine_code | machine (ROUTING spelling) | role |
                            min_run_kg | routing_batch_min_kg | routing_batch_max_kg |
                            conflict | note

CONSERVATIVE READING (2026-07-13)
  Where the MOQ master and the routing disagree, this file keeps the MOQ value and
  FLAGS the conflict in `conflict` — it does not silently override either master.
  Two rows are marked needs_confirm=Y and must be signed off by the mixing room
  before produce_to_demand=false is trusted:
    * 430-2  : MOQ min run 350 KG, but routing lets it run a 180 KG batch.
    * Ply    : MOQ floor 217.39130434782606 NOS is a derived number (5000/23),
               not a plant rule.
"""
from __future__ import annotations
import os
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
MASTERS = os.path.join(HERE, "ctp_inputfiles")
ROUTING = os.path.join(MASTERS, "jkt_routing_pcr 14.xlsx")
OUT = os.path.join(MASTERS, "MPQ_CTP_PCR_clean.xlsx")

# --------------------------------------------------------------------------- #
# 1. Item-type floors — transcribed from MOQ (3).xlsx sheet "PCR", with the
#    item_type renamed to the exact string in jkt_itemType_master_pcr.csv.
#    uom is the DEMAND uom (phase1b normalises lengths to MM), so lengths are
#    stated in M here and converted to MM on write — one place, auditable.
# --------------------------------------------------------------------------- #
ITEM_FLOORS = [
    # item_type            min_qty  uom   source                  confirm note
    # Compound floors are NOT a constant. "3 Batches" resolves per routed_product as
    # 3 x routing.batch_size (KG). The KG numbers are materialised in sheet
    # `mpq_compound_floor`; `min_qty` is left blank here on purpose so nobody
    # re-hardcodes a single average. The code's current 690/675 is WRONG for master:
    # master batches run 180-400 KG (median 305) -> true floor 540-1200 KG (median 915),
    # not 690. 690 is 3 x 230, a FINAL-mixer batch size misapplied to MASTER.
    ("MASTER COMPOUND",       None, "KG", "MOQ: 3 Batches",       "N",
     "RULE: 3 x routing.batch_size (KG), per product. See sheet mpq_compound_floor. "
     "Range 540-1200 KG, median 915. Do NOT hardcode 690 (that is 3 x 230 = a FINAL batch)."),
    ("FINAL COMPOUND",        None, "KG", "MOQ: 3 Batches",       "N",
     "RULE: 3 x routing.batch_size (KG), per product. See sheet mpq_compound_floor. "
     "Range 600-720 KG, median 660. Do NOT hardcode 675."),
    ("CALANDARED ROLL",        300, "M",  "MOQ: Calendar Roll",   "N",
     "MOQ names it 'Calendar Roll (Spool)'/'(Dipped Cord)', both 300 M. "
     "Renamed to the real item_type -> this floor now joins (it never did before)."),
    ("Bead Bundle",           1000, "NOS", "MOQ",                 "N", ""),
    ("Bead Apex",             1000, "NOS", "MOQ",                 "N", ""),
    ("Steel Belt",             100, "NOS", "MOQ",                 "N", ""),
    ("Tread",                  300, "M",  "MOQ",                  "N", ""),
    ("SideWall",               130, "M",  "MOQ",                  "N", ""),
    ("Inner Liner",            140, "M",  "MOQ",                  "N", ""),
    ("Cap Strip",             1800, "M",  "MOQ",                  "N", ""),
    ("Ply",  217.39130434782606, "NOS", "MOQ",                    "Y",
     "217.39 NOS is a derived number (5000/23), not a plant rule. CONFIRM."),
    # Produced types with NO MOQ row -> no floor -> lot tracks demand exactly.
    # Listed explicitly so the gap is visible instead of silent.
    ("Steel Belt Edge Strip",  None, "MM", "NOT IN MOQ",          "Y", "no floor -> tracks demand"),
    ("SLITTED MATERIAL",       None, "MM", "NOT IN MOQ",          "Y", "no floor -> tracks demand"),
    ("PRE CUT ROLL MATERIAL",  None, "MM", "NOT IN MOQ",          "Y", "no floor -> tracks demand"),
    ("SMALL CHEMICAL",         None, "KG", "NOT IN MOQ",          "Y", "no floor -> tracks demand"),
    ("Bead Wire",              None, "KG", "NOT IN MOQ",          "Y", "no floor -> tracks demand"),
]

# --------------------------------------------------------------------------- #
# 2. Mixer table — the block MOQ (3).xlsx hides below "for mixers:" and that
#    read_mpq() currently throws away. machine names use the ROUTING spelling.
#    MOQ "270F" -> routing "F270";  MOQ "310F" -> routing "310".
# --------------------------------------------------------------------------- #
MIXERS = [
    # code  MOQ name  routing name  role     min_run_kg
    ("101", "270M",  "270M",  "master", 180),
    ("102", "270F",  "F270",  "final",  220),
    ("103", "440M",  "440M",  "master", 350),
    ("104", "310F",  "310",   "final",  230),
    ("105", "430-1", "430-1", "master", 285),
    ("106", "430-2", "430-2", "master", 350),
]
BATCHES_PER_LOT = 3   # MOQ: MASTER/FINAL COMPOUND = "3 Batches"


def routing_batch_range() -> dict[str, tuple[float, float]]:
    """Per-mixer batch_size min/max as the ROUTING states it, for conflict detection."""
    r = pd.read_excel(ROUTING, engine="openpyxl")
    mx = r[r["operation_name"].isin(["MASTER MIXING", "FINAL MIXING"])].copy()
    out: dict[str, list[float]] = {}
    for _, row in mx.iterrows():
        bs = pd.to_numeric(row.get("batch_size"), errors="coerce")
        if pd.isna(bs):
            continue
        # `machines` is a comma-separated, quoted list: '"270M", "430-1"'
        for tok in str(row.get("machines", "")).split(","):
            m = tok.strip().strip('"').strip()
            if m:
                out.setdefault(m, []).append(float(bs))
    return {m: (min(v), max(v)) for m, v in out.items()}


def compound_floor_table() -> pd.DataFrame:
    """Materialise "3 Batches" as KG, per distinct routing batch_size.

    The MOQ states the compound minimum as "3 Batches" with UOM=KG but never says what
    a batch weighs — the ROUTING does, per routed_product (`batch_size`, batch_UNIT=KG).
    So the floor is 3 x batch_size, and it is NOT one number: master runs 24 distinct
    batch weights (180-400 KG), final runs 8 (200-240 KG).

    This sheet lets the mixing room eyeball every resolved floor in KG.
    """
    r = pd.read_excel(ROUTING, engine="openpyxl")
    mx = r[r["operation_name"].isin(["MASTER MIXING", "FINAL MIXING"])].copy()
    mx["batch_size"] = pd.to_numeric(mx["batch_size"], errors="coerce")
    mx = mx.dropna(subset=["batch_size"])

    rows = []
    for op, g in mx.groupby("operation_name"):
        itype = "MASTER COMPOUND" if op == "MASTER MIXING" else "FINAL COMPOUND"
        for bs, sub in g.groupby("batch_size"):
            rows.append({
                "item_type": itype,
                "operation": op,
                "batch_size_kg": float(bs),
                "batches": BATCHES_PER_LOT,
                "min_lot_kg": float(bs) * BATCHES_PER_LOT,   # <- "3 Batches", in KG
                "n_routed_products": int(sub["routed_product"].nunique()),
                "machines": ", ".join(sorted({
                    t.strip().strip('"') for m in sub["machines"].astype(str)
                    for t in m.split(",") if t.strip().strip('"')
                })),
            })
    return pd.DataFrame(rows).sort_values(["item_type", "batch_size_kg"])


def main() -> None:
    rng = routing_batch_range()
    cf = compound_floor_table()

    items = []
    for itype, q, uom, src, confirm, note in ITEM_FLOORS:
        if q is not None and uom == "M":          # normalise length -> MM (phase1b basis)
            q, uom = float(q) * 1000.0, "MM"
        items.append({
            "item_type": itype, "min_qty": q, "uom": uom,
            "source": src, "needs_confirm": confirm, "note": note,
        })
    items_df = pd.DataFrame(items)

    mix = []
    for code, moq_name, rt_name, role, min_kg in MIXERS:
        lo, hi = rng.get(rt_name, (None, None))
        conflict = ""
        if lo is not None and lo < min_kg:
            conflict = (f"routing allows {lo:.0f} KG < MOQ min run {min_kg} KG "
                        f"-- one master is wrong, CONFIRM with mixing room")
        mix.append({
            "machine_code": code,
            "machine": rt_name,                 # ROUTING spelling — the join key
            "moq_name": moq_name,               # kept for traceability only
            "role": role,
            "min_run_kg": float(min_kg),
            "batches_per_lot": BATCHES_PER_LOT,
            "compound_floor_kg": float(min_kg) * BATCHES_PER_LOT,
            "routing_batch_min_kg": lo,
            "routing_batch_max_kg": hi,
            "conflict": conflict,
        })
    mix_df = pd.DataFrame(mix)

    with pd.ExcelWriter(OUT, engine="openpyxl") as w:
        items_df.to_excel(w, sheet_name="mpq_item_type", index=False)
        cf.to_excel(w, sheet_name="mpq_compound_floor", index=False)
        mix_df.to_excel(w, sheet_name="mpq_mixer", index=False)

    print(f"wrote {OUT}")
    print(f"\n=== mpq_compound_floor ({len(cf)} rows) — \"3 Batches\" resolved to KG ===")
    for it, g in cf.groupby("item_type"):
        print(f"\n  {it}: {len(g)} distinct batch weights, "
              f"min_lot {g.min_lot_kg.min():.0f}-{g.min_lot_kg.max():.0f} KG "
              f"(median {g.min_lot_kg.median():.0f})")
        print(g[["batch_size_kg", "batches", "min_lot_kg",
                 "n_routed_products"]].to_string(index=False))
    hard = {"MASTER COMPOUND": 690.0, "FINAL COMPOUND": 675.0}
    print("\n*** vs the value hardcoded in io_utils._COMPOUND_FLOOR_KG today ***")
    for it, g in cf.groupby("item_type"):
        med = g.min_lot_kg.median()
        print(f"  {it:16s} hardcoded {hard[it]:7.0f} KG   true median {med:7.0f} KG   "
              f"error {100*(hard[it]-med)/med:+.0f}%")
    print(f"\n=== mpq_item_type ({len(items_df)} rows) ===")
    print(items_df[["item_type", "min_qty", "uom", "source", "needs_confirm"]].to_string(index=False))
    print(f"\n=== mpq_mixer ({len(mix_df)} rows) ===")
    print(mix_df[["machine_code", "machine", "moq_name", "role", "min_run_kg",
                  "compound_floor_kg", "routing_batch_min_kg", "routing_batch_max_kg"]].to_string(index=False))
    conf = mix_df[mix_df.conflict != ""]
    if len(conf):
        print("\n*** CONFLICTS (MOQ vs routing) ***")
        for _, c in conf.iterrows():
            print(f"  {c.machine}: {c.conflict}")
    nc = items_df[items_df.needs_confirm == "Y"]
    print(f"\n*** {len(nc)} item_type rows need plant confirmation: "
          f"{', '.join(nc.item_type)}")


if __name__ == "__main__":
    main()
