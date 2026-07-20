#!/usr/bin/env python3
"""
phase1b_demand_explosion.py — MG-AWARE per-SKU BOM explosion.

NEW STRUCTURE
  Stage 1 (per-SKU walk):
    For each SKU in plan, look up its assigned MG.
    Filter BOM rows: Super_parent == SKU AND (Equipment == MG OR blank).
    Walk the BOM tree with q0 = 1 NOS (per-tyre basis).
    Produce per-tyre demand rate for every routed intermediate item.
    When the same (Parent, child) edge has multiple BOM rows with different
    UOMs, pick the row whose child Unit matches routing's expected UOM
    (no global dedup; selection is local to the edge).

  Stage 2 (expand to per-block):
    For each curing block (SKU, qty Q):
        demand_qty[item, block] = per_tyre_rate[SKU, item] * Q

  Stage 3 (cross-SKU consolidation):
    Sum same item across all SKUs to produce per-item totals.

OUTPUTS
  phase1_demand.csv             - per (item, sku, block_id) demand row
  phase1_per_sku_demand.csv     - per-tyre rate per (sku, item)
  phase1_item_consolidated.csv  - per-item total across all SKUs
  phase1_demand.xlsx            - 5 tabs: sample + item totals + per-SKU + per-MG + summary
  phase1b_mg_filter_audit.csv   - per-SKU rows kept / dropped diagnostic
"""
from __future__ import annotations
import sys, pathlib, yaml, re, os
import pandas as pd
from collections import defaultdict, deque

ROOT = pathlib.Path(__file__).resolve().parent.parent
INPUTS = ROOT/"inputs"
OUTPUTS = ROOT/"outputs2"           # NEW WRITE LOCATION
OUTPUTS.mkdir(parents=True, exist_ok=True)
PRIOR_OUTPUTS = ROOT/"outputs"      # Phase 1a / 1.5 outputs (already-run, re-used)
RUN_SUFFIX = "_updated"


def _suff(name):
    """Insert _updated before the extension (handles .csv.gz, .xlsx, .csv)."""
    if name.endswith(".csv.gz"):
        return name[:-7] + RUN_SUFFIX + ".csv.gz"
    if name.endswith(".csv"):
        return name[:-4] + RUN_SUFFIX + ".csv"
    if name.endswith(".xlsx"):
        return name[:-5] + RUN_SUFFIX + ".xlsx"
    return name + RUN_SUFFIX


# OneDrive throttles big-file writes. Stage CSVs to a local tmp dir first,
# then atomically copy into OUTPUTS at the end of main().
import tempfile, shutil
_STAGE = OUTPUTS  # write directly to outputs2 (portable across Windows/Linux)
_STAGE.mkdir(parents=True, exist_ok=True)
def _stage_csv(df, name, big_threshold_rows=200000):
    """Write CSV to local tmp first, then copy to OUTPUTS.
    For large frames, write gzip-compressed (.csv.gz) to fit through
    OneDrive's write-throttling without truncation."""
    is_big = len(df) > big_threshold_rows
    write_name = _suff(name + ".gz" if is_big else name)
    tmp = _STAGE / write_name
    df.to_csv(tmp, index=False, compression="gzip" if is_big else None)
    final = OUTPUTS / write_name
    if tmp.resolve() != final.resolve():
        shutil.copy(str(tmp), str(final))
    return final
def _stage_xlsx_sheets(sheets, name):
    """Write xlsx directly to OUTPUTS."""
    write_name = _suff(name)
    tmp = _STAGE / write_name
    with pd.ExcelWriter(tmp, engine="openpyxl") as w:
        for k, df in sheets.items():
            clean = re.sub(r"[\\/?*\[\]:]", "_", k)[:31]
            df.to_excel(w, sheet_name=clean, index=False)
    final = OUTPUTS / write_name
    if tmp.resolve() != final.resolve():
        shutil.copy(str(tmp), str(final))
    return final


def _read(path):
    for enc in ("utf-8","latin-1"):
        try: return pd.read_csv(path, encoding=enc, engine="python",
                                on_bad_lines="skip", dtype=str, quoting=0)
        except UnicodeDecodeError: continue
    raise IOError(f"Could not parse {path}")

# ============================================================
# DB-AWARE MASTER LOADER (auto-inserted by DB-only migration)
# Routes `load master` calls to MySQL when cfg["data_source"]=="db".
# Falls back to the existing local CSV read otherwise.
# ============================================================
def _db_or_csv(_key, _cfg=None):
    try:
        import sys as _s, pathlib as _p
        _s.path.insert(0, str(_p.Path(__file__).resolve().parent))
        from db_loader import load_input
        return load_input(_key, _cfg)
    except Exception as _e:
        # Fall back to CSV when DB or db_loader is unavailable
        _fp = (_cfg or {}).get("files", {})
        _fname = _fp.get(_key)
        if _fname is None:
            raise
        return _read(INPUTS / _fname)


def load_cfg(): return yaml.safe_load(open(ROOT/"config.yaml"))


def load_inputs(cfg):
    f = cfg["files"]
    bom = _db_or_csv("bom", cfg).rename(columns={
        "Super_parent":"Super parent", "grand_parent":"grand parent",
        "Parent_qty":"Parent qty", "Parent_unit":"Parent unit",
        "child_quantity":"child quantity", "child_Unit":"child Unit",
        "child_description":"child description"})
    return bom, _db_or_csv("routing", cfg), _db_or_csv("plan", cfg)


def canon_uom(u):
    if u is None or (isinstance(u, float) and pd.isna(u)): return ""
    return str(u).strip().upper()


def canon_mg(v):
    if v is None: return ""
    if isinstance(v, float) and pd.isna(v): return ""
    s = str(v).strip().upper()
    if s in ("", "NAN", "NONE"): return ""
    return s


def parse_plan_to_curing(plan, selected_skus):
    df = plan.copy()
    df["SKUCode"] = df["skuCode"].astype(str).str.strip()
    if selected_skus:
        df = df[df["SKUCode"].isin(selected_skus)]
    df = df[df["SKUCode"] != "CHANGEOVER"]
    df["Qty"] = pd.to_numeric(df["qty"], errors="coerce").fillna(0)
    df = df[df["Qty"] > 0]
    if df.empty:
        return pd.DataFrame(columns=["SKUCode","Qty","effective_start","effective_end","block_id"])

    def parse_ts(s):
        r = pd.to_datetime(s, errors="coerce")
        if hasattr(r,"dt") and r.dt.tz is not None:
            return r.dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
        return r

    start = parse_ts(df["startTime"])
    end   = parse_ts(df["endTime"])
    if start.isna().any():
        ds = parse_ts(df["date"]).dt.strftime("%Y-%m-%d")
        start = start.fillna(pd.to_datetime(ds + " " + df["startTime"].astype(str), errors="coerce"))
    if end.isna().any():
        ds = parse_ts(df["date"]).dt.strftime("%Y-%m-%d")
        end = end.fillna(pd.to_datetime(ds + " " + df["endTime"].astype(str), errors="coerce"))
    overnight = end < start
    end = end.where(~overnight, end + pd.Timedelta(days=1))
    out = pd.DataFrame({
        "SKUCode": df["SKUCode"].values,
        "Qty":     df["Qty"].astype(int).values,
        "effective_start": start.values,
        "effective_end":   end.values,
        "block_id": [f"B{i:04d}" for i in range(len(df))],
    })
    return out.dropna(subset=["effective_start","effective_end"]).reset_index(drop=True)


def build_routing_uom_map(rt) -> dict:
    """item_code -> expected UOM derived from routing's first matching row."""
    out = {}
    for _, r in rt.iterrows():
        rp = str(r["routed_product"]).strip()
        if not rp or rp in out: continue
        u  = str(r["proc_time_UOM"]).strip().upper()
        bu = str(r["batch_UNIT"]).strip().upper()
        if u in ("MM/MIN","M/MIN","MTR/MIN"):       out[rp] = "MM"
        elif u == "NOS/MIN":                          out[rp] = "NOS"
        elif u.startswith("CUTS"):                    out[rp] = "NOS"
        elif u == "SEC/BATCH":                        out[rp] = bu or "KG"
        elif u in ("SEC","MIN"):                      out[rp] = bu or "NOS"
        elif u.endswith("/MIN"):
            head = u.split("/")[0]
            out[rp] = "MM" if head in ("MM","M","MTR") else \
                       ("NOS" if head == "NOS" else ("KG" if head=="KG" else ""))
    return out


def per_tyre_demand(bom_sku_mg, routed, routing_uom_map):
    """
    Compute per-tyre demand for each routed child item in this (SKU, MG) BOM.

    RULE (from JK Tyre BOM convention):
        Every BOM row's `child quantity` is the per-tyre consumption of that
        child item directly. No chain multiplication. To get total demand
        for a curing block, multiply per_tyre x block.qty.

    When a child appears as the consumed side of MULTIPLE (Parent, child)
    edges (e.g., a master compound consumed by several final compounds),
    sum the child_quantity across those edges.

    When the SAME (Parent, child) edge has multiple BOM rows with different
    UOMs (e.g., BJNYL27-680MM-90 deg appears as both 1470 MM and 1 NOS),
    pick the row whose child Unit matches the routing's expected UOM for
    that item.

    Returns: dict {child_item -> (per_tyre_qty, uom)}, stats dict.
    """
    # Step 1: group rows by (parent, child) edge
    edges = defaultdict(list)
    rows_total = len(bom_sku_mg)
    for _, r in bom_sku_mg.iterrows():
        par = str(r["Parent"]).strip()
        ch  = str(r["child"]).strip()
        edges[(par, ch)].append(r)

    # Step 2: for each edge, pick UOM-matching row, then accumulate per-tyre qty
    per_tyre = defaultdict(lambda: {"qty": 0.0, "uom": ""})
    rows_uom_corrected = 0
    rows_summed = 0            # CTP DEVIATION #4 — rows summed instead of discarded
    for (par, ch), rows in edges.items():
        if ch not in routed:
            continue  # skip raw materials
        rt_uom = routing_uom_map.get(ch, "")

        # ═══ CTP DEVIATION #4 — SUM SAME-UOM ROWS, DO NOT KEEP ONLY THE FIRST ══════════
        #
        # v6 kept exactly ONE row per (Parent, child) edge. Its own docstring says why:
        # it was written for the case where the SAME requirement is stated TWICE IN
        # DIFFERENT UOMs (e.g. "1470 MM" and "1 NOS") — there, summing would double-count,
        # so you pick the row whose UOM matches the routing. That case is handled below,
        # UNCHANGED, and still fires whenever the rows disagree on UOM.
        #
        # But CTP's BOM has ZERO such rows. Instead it has 1,279 edges whose rows share
        # ONE UOM and differ only by `grand_parent` — the column that says WHICH COMPONENT
        # consumes this slice of a shared material:
        #
        #     grand_parent   Parent       child   child_quantity
        #     B1-PBLT071     CWBHTCP100   B186    0.5356 KG      <- belt ply 1
        #     B2-PBLT071     CWBHTCP100   B186    0.4947 KG      <- belt ply 2
        #
        # Both belt plies are physically in every tyre (the BOM's own green-tyre level
        # lists B1 and B2 as separate children, 1 NOS each, on 227 of 228 SKUs). They are
        # not variants. Keeping only the first row provisions ONE belt's rubber for a
        # TWO-belt tyre — while this very explosion computes Steel Belt = 2.000/tyre.
        #
        # THE BOM PROVES THE RULE ITSELF. It carries this arithmetic identity:
        #       Parent_qty(X)  ==  SUM of child_quantity over EVERY row where child == X
        # Measured over all 10,755 same-unit nodes in CTP's BOM:
        #       summing every row   -> 10,755 match,     0 violations
        #       v6's first-row rule ->  9,463 match, 1,292 violations
        # Chemistry agrees: master-batch / final-compound is 0.925 when summed (correct;
        # curatives are 3-8%) and 0.473 when first-row-only (impossible).
        #
        # Consequence of NOT summing: FINAL COMPOUND demand is ~9% short, silently, and
        # the final mixers are told to mix less compound than the plant actually needs.
        # ══════════════════════════════════════════════════════════════════════════════
        uoms = {canon_uom(r["child Unit"]) for r in rows}

        if len(uoms) > 1:
            # v6's ORIGINAL case, preserved: the same edge stated in different UOMs. Pick
            # the row whose UOM matches the routing; summing WOULD double-count.
            #
            # !! GUARD (found by adversarial audit): if NO row's UOM matches the routing,
            # every row scores 0, and v6's `if score > best_score` keeps rows[0] and
            # DISCARDS the rest — silently re-creating the exact bug this deviation fixes,
            # with rows_uom_corrected still reading 0. That is not hypothetical: the routing
            # says MM for length items while CTP's BOM says M, so a match is not guaranteed.
            # If we cannot tell WHICH row is right, we must NOT guess. Fail loudly.
            best_row = None
            best_score = -1
            for r in rows:
                cu = canon_uom(r["child Unit"])
                score = 1 if (rt_uom and cu == rt_uom) else 0
                if score > best_score:
                    best_row = r
                    best_score = score
            if best_row is None:
                continue
            if best_score == 0:
                raise SystemExit(
                    f"\n  !! BOM edge ({par} -> {ch}) has rows in CONFLICTING UOMs {sorted(uoms)}, "
                    f"and NONE matches the routing's UOM ({rt_uom!r}).\n"
                    f"     Summing them would add different units together; picking one would "
                    f"silently discard the others (the very bug CTP deviation #4 fixes).\n"
                    f"     I will not guess which row is correct. Fix the BOM or the routing UOM.")
            try:
                cqty = float(best_row["child quantity"]) if pd.notna(best_row["child quantity"]) else 0.0
            except (ValueError, TypeError):
                cqty = 0.0
            cu = canon_uom(best_row["child Unit"])
            if best_score == 1:
                rows_uom_corrected += (len(rows) - 1)
        else:
            # All rows share one UOM -> they are distinct consumers (grand_parent). SUM.
            cqty = 0.0
            for r in rows:
                try:
                    v = float(r["child quantity"]) if pd.notna(r["child quantity"]) else 0.0
                except (ValueError, TypeError):
                    v = 0.0
                cqty += v
            cu = next(iter(uoms))
            if len(rows) > 1:
                rows_summed += (len(rows) - 1)

        per_tyre[ch]["qty"] += cqty
        per_tyre[ch]["uom"]  = cu

    return ({k: (v["qty"], v["uom"]) for k, v in per_tyre.items()},
            {"rows_total": rows_total, "edges": len(edges),
             "rows_uom_corrected": rows_uom_corrected,
             "rows_summed": rows_summed,
             "routed_items": len(per_tyre)})


def explode_demand(curing, bom, routing, mg_assign, block_mg_map=None):
    """V6_wave: block-level MG support.

    Args:
      mg_assign     : dict[sku -> primary MG]  (legacy SKU-level)
      block_mg_map  : dict[block_id -> MG]      (optional - block-level overrides)

    If block_mg_map is provided, Stage 1 builds per-(sku, mg) BOM walks for every
    unique (sku, mg) pair seen at block level. Stage 2 then resolves each block's
    MG via block_mg_map and pulls the right per-tyre map.
    """
    routed = set(routing["routed_product"].astype(str).str.strip()) - {""}
    routing_uom_map = build_routing_uom_map(routing)
    bom["__SP__"] = bom["Super parent"].astype(str).str.strip()
    bom["__EQ__"] = bom["Equipment"].apply(canon_mg)
    bom_by_sku = {sku: g for sku, g in bom.groupby("__SP__")}

    block_mg_map = block_mg_map or {}

    # Build (sku, mg) pairs we need to walk. Always include SKU-level primary MG,
    # plus any extra MGs that block-level assignment uses.
    sku_mg_pairs = set()
    for sku in curing["SKUCode"].unique():
        sku_mg_pairs.add((sku, canon_mg(mg_assign.get(sku, ""))))
    for _, blk in curing.iterrows():
        bid = blk["block_id"]
        if bid in block_mg_map:
            sku_mg_pairs.add((blk["SKUCode"], canon_mg(block_mg_map[bid])))

    # ---- STAGE 1: per-(SKU,MG) explosion to per-tyre rates ----
    per_sku_rows = []
    mg_stats = []
    sku_mg_to_per_tyre = {}  # (sku, mg) -> {item: (qty_per_tyre, uom)}

    for sku, mg in sku_mg_pairs:
        if sku not in bom_by_sku:
            mg_stats.append({"sku": sku, "assigned_MG": mg, "rows_total":0,
                             "edges":0, "rows_uom_corrected":0, "routed_items":0})
            sku_mg_to_per_tyre[(sku, mg)] = {}
            continue
        sub = bom_by_sku[sku]
        mask = (sub["__EQ__"] == mg) | (sub["__EQ__"] == "")
        bom_sku_mg = sub[mask]
        per_tyre_map, stats = per_tyre_demand(bom_sku_mg, routed, routing_uom_map)
        mg_stats.append({"sku": sku, "assigned_MG": mg, **stats})

        sku_mg_to_per_tyre[(sku, mg)] = per_tyre_map
        for item, (qty, uom) in per_tyre_map.items():
            per_sku_rows.append({"sku": sku, "MG": mg, "item_code": item,
                                  "per_tyre_qty": qty, "uom": uom})

    # ---- STAGE 2: expand to per-block demand (block-level MG lookup) ----
    rows = []
    for _, blk in curing.iterrows():
        sku, bid, need, q0 = blk["SKUCode"], blk["block_id"], blk["effective_start"], float(blk["Qty"])
        # Block-level MG wins if available; else fall back to SKU-level primary MG
        if bid in block_mg_map:
            mg = canon_mg(block_mg_map[bid])
        else:
            mg = canon_mg(mg_assign.get(sku, ""))
        per_tyre_map = sku_mg_to_per_tyre.get((sku, mg), {})
        for item, (per_tyre, uom) in per_tyre_map.items():
            rows.append({
                "item_code":  item,
                "sku":        sku,
                "block_id":   bid,
                "MG":         mg,
                "need_by":    need,
                "demand_qty": per_tyre * q0,
                "demand_uom": uom,
            })

    return pd.DataFrame(rows), pd.DataFrame(per_sku_rows), pd.DataFrame(mg_stats)


def save_xlsx(phase, name, sheets):
    OUTPUTS.mkdir(exist_ok=True)
    dest = OUTPUTS / _suff(f"phase{phase}_{name}.xlsx")
    tmp  = OUTPUTS / f".tmp_phase{phase}_{name}.xlsx"
    try:
        with pd.ExcelWriter(tmp, engine="openpyxl") as w:
            for k, df in sheets.items():
                clean = re.sub(r"[\\/?*\[\]:]", "_", k)[:31]
                df.to_excel(w, sheet_name=clean, index=False)
        if dest.exists():
            try: dest.unlink()
            except Exception: pass
        os.replace(tmp, dest)
    except Exception:
        alt = OUTPUTS / _suff(f"phase{phase}_{name}_v2.xlsx")
        with pd.ExcelWriter(alt, engine="openpyxl") as w:
            for k, df in sheets.items():
                clean = re.sub(r"[\\/?*\[\]:]", "_", k)[:31]
                df.to_excel(w, sheet_name=clean, index=False)
        return alt
    finally:
        if tmp.exists():
            try: tmp.unlink()
            except Exception: pass
    return dest


def main():
    print("\n" + "=" * 65)
    print("  PHASE 1b - Per-SKU MG-Aware Demand Explosion")
    print("=" * 65)
    cfg = load_cfg()
    bom, rt, plan = load_inputs(cfg)

    mg_csv = PRIOR_OUTPUTS / "mg_assignment.csv"
    if not mg_csv.exists():
        print(f"  ERROR: {mg_csv} not found. Run phase1a first."); return 2
    mga = pd.read_csv(mg_csv)
    mg_assign = dict(zip(mga["sku"].astype(str).str.strip(),
                         mga["MG"].astype(str).str.strip().str.upper()))
    print(f"  Loaded MG assignments: {len(mg_assign)} SKUs")

    # V6_wave: load block-level MG mapping if Phase 1a produced it
    block_mg_csv = PRIOR_OUTPUTS / "mg_assignment_blocks.csv"
    block_mg_map = {}
    if block_mg_csv.exists():
        bmg = pd.read_csv(block_mg_csv)
        block_mg_map = dict(zip(bmg["block_id"].astype(str).str.strip(),
                                 bmg["MG"].astype(str).str.strip().str.upper()))
        print(f"  Loaded block-level MG: {len(block_mg_map):,} blocks "
              f"(distinct MGs: {bmg['MG'].nunique()})")
        # Count SKUs that are actually block-split
        n_split = (bmg.groupby("sku")["MG"].nunique() > 1).sum()
        print(f"  SKUs split across multiple MGs at block level: {n_split}")

    cur = parse_plan_to_curing(plan, cfg.get("selected_skus", []))
    print(f"  Curing blocks loaded:  {len(cur):,}")
    print(f"  Distinct SKUs:         {cur['SKUCode'].nunique()}")
    print(f"  Total tyres:           {int(cur['Qty'].sum()):,}")

    print(f"  Stage 1: per-(SKU,MG) BOM walk -> per-tyre rates...")
    demand, per_sku, mg_stats = explode_demand(cur, bom, rt, mg_assign,
                                                  block_mg_map=block_mg_map)
    print(f"  Per-SKU items:         {len(per_sku):,}")
    print(f"  Demand rows (per-block): {len(demand):,}")

    tot_corr = int(mg_stats["rows_uom_corrected"].fillna(0).sum())
    n_skus = int((mg_stats["rows_uom_corrected"].fillna(0)>0).sum())
    print(f"  UOM-corrected edges:   {tot_corr:,} across {n_skus} SKUs")
    if "rows_summed" in mg_stats.columns:
        tot_sum = int(mg_stats["rows_summed"].fillna(0).sum())
        print(f"  Rows SUMMED (CTP #4):  {tot_sum:,} extra rows kept that v6 would have "
              f"DISCARDED (same UOM, different grand_parent = a different component)")

    # ══════════════════════════════════════════════════════════════════════════════════
    # THE DEMAND REGRESSION GATE  --  REWRITTEN 2026-07-14. (A) DEFECT.
    # ══════════════════════════════════════════════════════════════════════════════════
    # THE OLD GATE WAS HOLLOW. IT PRINTED A CLEAN PASS ON EVERY ATTACK I THREW AT IT.
    #
    # It validated `per_sku` -- the per-tyre RATE table -- and NEVER ONCE TOUCHED `demand`,
    # which is the DataFrame this phase actually prints, writes, and hands to phase 1c. It
    # then derived its expected SKU set FROM ITS OWN OUTPUT (`_skus = {s for s,_ in
    # _got.index}`), so anything that vanished from the output also vanished from the
    # expectation. And it re-implemented the NaN->0 coercion on BOTH sides
    # (`.fillna(0.0)`), so a blank cell in the BOM matched a zero in the code.
    #
    # It was BROKEN THREE WAYS AT ONCE. Measured, by actually doing it:
    #   (a) halve every curing block's Qty -> demand is 50% wrong -> gate: "1,960/1,960 match"
    #   (b) break one SKU's MG so 59,730 demand rows vanish (14.7%) -> gate: "1,905/1,905 match"
    #   (c) BLANK child_quantity on CAP 66 - CAPSTRIP, so 15,935,634 metres (86% of ALL metre
    #       demand) silently become ZERO                            -> gate: STILL PASSES
    #
    # A gate that cannot fail is not a gate. It is a decoration that costs you vigilance.
    #
    # WHAT THIS ONE DOES INSTEAD -- four changes, each closing one hole:
    #   1. It validates `demand` ITSELF (the thing we ship), not `per_sku`. It re-derives
    #      the expected per-block quantity straight from the BOM x the PLAN and compares.
    #   2. It derives the expected SKU set from THE PLAN, so a SKU that DISAPPEARS from the
    #      output is a FAILURE instead of an absence of evidence. (kills attack (b))
    #   3. It does NOT coerce NaN -> 0 on the expected side. A blank/NaN child_quantity is
    #      caught EXPLICITLY and FAILS. (kills attack (c))
    #      This is the "present-but-blank" trap and it must be hunted deliberately:
    #      float(NaN) does NOT raise, EVERY NaN comparison is False (so `> tol` silently
    #      passes), and NaN is TRUTHY. A blank cell will never announce itself. You have to
    #      go and look for it.
    #   4. Block quantities are re-read from the PLAN, so scaling demand fails. (kills (a))
    #
    # The expectation is computed with plain pandas and shares NO code path with
    # per_tyre_demand(). Tolerance is float epsilon only -- there is no slack to hide in.
    try:
        _fail = []                      # every failure is collected, then reported together

        # ---- 0. THE EXPECTED SKU SET COMES FROM THE PLAN. NEVER FROM OUR OWN OUTPUT. ----
        # `cur` is the parsed curing plan. Any SKU in it that has BOM rows raising routed
        # children MUST appear in `demand`. If it does not, something ate it.
        _routed = set(rt["routed_product"].astype(str).str.strip()) - {""}
        _b = bom.copy()
        _b["_sku"] = _b["Super parent"].astype(str).str.strip()
        _b["_ch"]  = _b["child"].astype(str).str.strip()
        _b = _b[_b["_ch"].isin(_routed)]                 # phase1b:227 `if ch not in routed`

        # ---- 1. THE PRESENT-BUT-BLANK TRAP. CHECK IT BEFORE ANY COERCION. --------------
        # A blank child_quantity is NOT a zero. It is the master failing to state a number.
        # float(NaN) does not raise and NaN compares False to everything, so it would sail
        # straight through every arithmetic check below. Catch it HERE, explicitly, or not
        # at all. This is what let 15.9M metres of cap strip evaporate in silence.
        #
        # !! THIS CHECK IS LOAD-BEARING AND I HAVE THE RECEIPT. When attack (c) was actually
        #    run against this gate, the NUMERIC comparison in step 5 reported
        #        MATCH 405,005 / WRONG VALUE 0
        #    -- it did NOT catch it, and it CANNOT. `groupby().sum()` SKIPS NaN and returns
        #    0.0, so the expected side silently becomes 0 and matches the code's 0 exactly.
        #    A blank cell is INVISIBLE to arithmetic on both sides at once. ONLY this
        #    explicit check sees it. Do not "simplify" it away.
        _plan_skus_all = set(cur["SKUCode"].astype(str).str.strip())
        _raw_cq = _b.loc[_b["_sku"].isin(_plan_skus_all), "child quantity"]
        _is_blank = _raw_cq.isna() | (_raw_cq.astype(str).str.strip()
                                              .str.lower().isin(("", "nan", "none")))
        _num_cq = pd.to_numeric(_raw_cq, errors="coerce")
        _is_nonnum = _num_cq.isna() & ~_is_blank        # present, but not a number
        if bool(_is_blank.any()) or bool(_is_nonnum.any()):
            _bad_rows = _b.loc[_b["_sku"].isin(_plan_skus_all)][_is_blank | _is_nonnum]
            _fail.append(
                f"BLANK / NON-NUMERIC child_quantity on {len(_bad_rows):,} routed BOM row(s) "
                f"for IN-PLAN SKUs "
                f"({int(_is_blank.sum()):,} blank, {int(_is_nonnum.sum()):,} non-numeric).\n"
                f"       A BLANK IS NOT A ZERO. float(NaN) does not raise, every NaN "
                f"comparison is False, and NaN is truthy -- so a blank cell silently becomes "
                f"ZERO DEMAND and NOTHING WARNS.\n"
                f"       worst-affected items: "
                f"{sorted(set(_bad_rows['_ch']))[:6]}\n"
                f"       Fix the BOM. I will not guess what the missing number was.")

        # ---- 2. EXPECTED per-tyre rate: SUM of child_quantity over EVERY routed row -----
        # No fillna. If a value were blank we already failed above; reaching here it is a
        # real number. This is the BOM's own identity: use every row, sum the duplicates.
        _b["_cq"] = pd.to_numeric(_b["child quantity"], errors="coerce")
        _rate = _b.groupby(["_sku", "_ch"])["_cq"].sum()          # expected per-tyre qty

        # ---- 3. EXPECTED per-BLOCK demand = rate x the PLAN's OWN block quantity --------
        # Reading Qty back from `cur` is what makes attack (a) (halving the plan's Qty)
        # impossible to hide: the expectation moves with the plan, the output must too.
        _cur = cur.copy()
        _cur["_sku"] = _cur["SKUCode"].astype(str).str.strip()
        _rate_df = _rate.reset_index().rename(columns={"_cq": "_rate"})
        _exp = (_cur[["_sku", "block_id", "Qty"]]
                .merge(_rate_df, on="_sku", how="inner"))
        _exp["exp"] = _exp["_rate"] * _exp["Qty"].astype(float)
        _exp = _exp.set_index(["_sku", "_ch", "block_id"])["exp"]

        # ---- 4. WHAT THE CODE ACTUALLY PRODUCED -- from `demand`, the shipped frame -----
        if demand.empty:
            _got = pd.Series(dtype=float,
                             index=pd.MultiIndex.from_arrays([[], [], []],
                                                             names=["_sku", "_ch", "block_id"]))
        else:
            _d = demand.copy()
            _d["_sku"] = _d["sku"].astype(str).str.strip()
            _d["_ch"]  = _d["item_code"].astype(str).str.strip()
            _got = _d.groupby(["_sku", "_ch", "block_id"])["demand_qty"].sum()

        # ---- 5. COMPARE. An index present on one side and MISSING on the other is a ----
        # FAILURE, not a zero. This is the join that kills attack (b): a SKU whose demand
        # rows vanished is now an index full of MISSING, and missing is not forgiven.
        _cmp = pd.concat([_exp.rename("exp"), _got.rename("got")], axis=1)
        _missing = _cmp["got"].isna()          # expected by the plan+BOM, ABSENT from demand
        _extra   = _cmp["exp"].isna()          # in demand, NOT justified by the plan+BOM
        _both    = ~_missing & ~_extra
        _dv = (_cmp.loc[_both, "exp"] - _cmp.loc[_both, "got"]).abs()
        _tol = 1e-9 * _cmp.loc[_both, "exp"].abs().clip(lower=1.0)
        _wrong = _cmp.loc[_both][_dv > _tol]

        print(f"  DEMAND REGRESSION GATE (validates `demand`, the frame we ship):")
        print(f"    expected (sku,item,block) cells, derived from PLAN x BOM : {len(_exp):,}")
        print(f"    cells produced by the code                               : {len(_got):,}")
        print(f"    MATCH                                                    : "
              f"{int(_both.sum()) - len(_wrong):,}")
        print(f"    MISSING from demand (plan+BOM expected them)             : "
              f"{int(_missing.sum()):,}")
        print(f"    EXTRA in demand (nothing in plan+BOM justifies them)     : "
              f"{int(_extra.sum()):,}")
        print(f"    WRONG VALUE                                              : {len(_wrong):,}")

        if int(_missing.sum()):
            _ms = sorted({s for s, _, _ in _cmp[_missing].index})
            _fail.append(f"{int(_missing.sum()):,} (sku,item,block) demand cells that the PLAN "
                         f"and the BOM BOTH require are MISSING from `demand`.\n"
                         f"       Demand rows have been DROPPED. Affected SKUs "
                         f"({len(_ms)}): {_ms[:6]}")
        if int(_extra.sum()):
            _es = sorted({s for s, _, _ in _cmp[_extra].index})
            _fail.append(f"{int(_extra.sum()):,} demand cells exist that the plan and the BOM "
                         f"do NOT justify. Demand is being INVENTED. SKUs: {_es[:6]}")
        if len(_wrong):
            _w5 = _wrong.reindex((_wrong["exp"] - _wrong["got"]).abs()
                                 .sort_values(ascending=False).index).head(5)
            _lines = "\n".join(
                f"         {s} / {c} / {b}:  expected {r.exp:,.4f}, got {r.got:,.4f}"
                for (s, c, b), r in _w5.iterrows())
            _fail.append(f"{len(_wrong):,} demand cells have the WRONG QUANTITY.\n"
                         f"       Something is DISCARDING or DOUBLE-COUNTING BOM rows, or the "
                         f"block quantity is not the plan's.\n{_lines}")

        # ---- 6. THE BOM MASTER IDENTITY. IT NOW *GATES*. It used to only PRINT. ---------
        # Parent_qty(X) == SUM(child_quantity into X). This validates the BOM MASTER (not
        # the code), and it is the identity CTP DEVIATION #4 rests on -- so if it breaks,
        # the justification for summing rows breaks with it, and we must not proceed on an
        # assumption we can see is false. Only checkable on nodes that are both a parent
        # and a child AND whose units agree; the unmeasurable remainder is reported, never
        # silently counted as a pass.
        _b2 = bom.copy()
        _b2["_pq"] = pd.to_numeric(_b2["Parent qty"], errors="coerce")
        _b2["_cq"] = pd.to_numeric(_b2["child quantity"], errors="coerce")
        _b2["_sku"] = _b2["Super parent"].astype(str).str.strip()
        _b2["_par"] = _b2["Parent"].astype(str).str.strip()
        _b2["_ch"]  = _b2["child"].astype(str).str.strip()
        _b2["_cu"]  = _b2["child Unit"].astype(str).str.strip().str.upper()
        _b2["_pu"]  = _b2["Parent unit"].astype(str).str.strip().str.upper()
        _inflow = (_b2.groupby(["_sku", "_ch"]).agg(i=("_cq", "sum"), u=("_cu", "first"))
                      .reset_index().rename(columns={"_ch": "_node"}))
        _decl = (_b2.groupby(["_sku", "_par"]).agg(d=("_pq", "first"), du=("_pu", "first"))
                    .reset_index().rename(columns={"_par": "_node"}))
        _all = _inflow.merge(_decl, on=["_sku", "_node"], how="inner")
        _zero = int((_all["d"] <= 0).sum())
        _unit = int(((_all["d"] > 0) & (_all["u"] != _all["du"])).sum())
        _m = _all[(_all["d"] > 0) & (_all["u"] == _all["du"])]
        _err = (_m["i"] - _m["d"]).abs() / _m["d"]
        _viol = int((_err > 0.005).sum())
        print(f"  BOM MASTER IDENTITY GATE: {len(_m) - _viol:,}/{len(_m):,} checkable nodes "
              f"satisfy Parent_qty == SUM(child_quantity)  [{_viol} violation(s)]")
        print(f"                            (not checkable: {_zero:,} nodes with Parent_qty == 0 "
              f"[UNUSED ALTERNATIVES -- see MEMORY.md; not a defect], "
              f"{_unit:,} with a unit mismatch)")
        if _viol:
            # NB: use .iterrows(), NOT .itertuples(). itertuples() RENAMES any column whose
            # name is not a valid Python identifier -- and every working column here starts
            # with an underscore, so `row._sku` raises AttributeError. That bug was caught by
            # the adversarial run of attack (c): the gate still stopped the pipeline, but it
            # stopped via the exception handler instead of reporting the violation it had
            # correctly found. Fail-closed saved it; that is luck, not design.
            _bad_nodes = (_m[_err > 0.005].assign(err=_err[_err > 0.005])
                            .sort_values("err", ascending=False).head(5))
            _lines = "\n".join(
                f"         {r['_sku']} / {r['_node']}:  Parent_qty {r['d']:,.4f}, "
                f"SUM(child_quantity) {r['i']:,.4f}  ({r['err']*100:.1f}% off)"
                for _, r in _bad_nodes.iterrows())
            _fail.append(f"{_viol:,} BOM node(s) VIOLATE Parent_qty == SUM(child_quantity).\n"
                         f"       This identity is the EVIDENCE for CTP DEVIATION #4 (sum the "
                         f"rows, do not keep only the first). If it is false, the BOM master "
                         f"is inconsistent and the demand built on it cannot be trusted.\n"
                         f"{_lines}")

        # ---- 7. VERDICT ----------------------------------------------------------------
        if _fail:
            print("\n" + "=" * 72)
            print("  !! DEMAND REGRESSION GATE FAILED. DEMAND IS NOT TRUSTWORTHY.")
            print("=" * 72)
            for i, f in enumerate(_fail, 1):
                print(f"\n  [{i}] {f}")
            print("\n  Refusing to hand corrupt demand to phase 1c. Stopping.")
            return 1
        print(f"  GATE PASSED: every demand cell equals PLAN x BOM, no cell missing, none "
              f"invented, no blank cells.")

    except Exception as _e:
        import traceback as _t
        print(f"\n  !! DEMAND REGRESSION GATE COULD NOT RUN ({_e!r}).")
        _t.print_exc()
        print("     Demand is UNVERIFIED. Refusing to continue silently. Stopping.")
        return 1

    # ══════════════════════════════════════════════════════════════════════════════════
    # PER-UOM SUMMARY  --  FIXED 2026-07-14. (A) DEFECT, REPORTING.
    # ══════════════════════════════════════════════════════════════════════════════════
    # THE OLD LOOP WAS HARD-CODED: `for uom in ("KG", "MM", "NOS")`.
    #
    # **CTP HAS ZERO "MM" ITEMS.** CTP works in METRES (see adapt_inputs.bom docstring:
    # the BOM is `M`, the routing is `M/MIN`, and we deliberately do NOT convert). So the
    # `M` family -- 18,546,027 units, 50.55 m/tyre, THE LARGEST DEMAND FAMILY IN THE PLANT
    # -- was NEVER PRINTED. The summary dutifully reported "MM per tyre: 0.00" instead.
    #
    # Why that is not a cosmetic bug: under attack (c) above, METRE demand collapsed by 86%
    # and this summary still read "KG 22.38 / MM 0.00 / NOS 8.53" -- completely unchanged.
    # THE ONE SUMMARY A HUMAN ACTUALLY READS COULD NOT SHOW A METRE REGRESSION AT ALL.
    #
    # Fix: report the units ACTUALLY PRESENT in the data, sorted by volume. Never again
    # hard-code a unit list that the data does not have to agree with.
    if not demand.empty:
        tot_tyres = int(cur["Qty"].sum())
        _by_uom = (demand.groupby("demand_uom")
                         .agg(items=("item_code", "nunique"),
                              total=("demand_qty", "sum"))
                         .sort_values("total", ascending=False))
        print(f"\n  Per-UOM totals ({len(_by_uom)} unit(s) PRESENT IN THE DATA; "
              f"nothing hard-coded):")
        for uom, r in _by_uom.iterrows():
            per_tyre = (r["total"] / tot_tyres) if tot_tyres else 0.0
            print(f"    {str(uom):6s}  {int(r['items']):5d} items   "
                  f"total {r['total']:18,.1f}   per tyre {per_tyre:12,.2f}")
        # State the absent units explicitly, so "no MM row" reads as a FACT about CTP
        # rather than as a summary that quietly forgot to print one.
        _absent = [u for u in ("KG", "M", "MM", "NOS") if u not in set(_by_uom.index)]
        if _absent:
            print(f"    (units NOT present in CTP demand: {', '.join(_absent)})")

    # Stage 3: cross-SKU consolidation
    # Stage 3: cross-SKU consolidation
    item_consolidated = demand.groupby(["item_code","demand_uom"]).agg(
        n_skus=("sku","nunique"),
        n_blocks=("block_id","nunique"),
        total_qty=("demand_qty","sum"),
    ).reset_index().sort_values("total_qty", ascending=False)

    print(f"  Stage 3: cross-SKU consolidation - {len(item_consolidated):,} items")

    # Guard against OneDrive sync conflicts that leave a directory at the
    # file's path (with the actual file trapped inside). If we don't nuke
    # the directory first, pandas writes inside it and Phase 2 reads stale data.
    import shutil
    csv_path = OUTPUTS / _suff("phase1_demand.csv")
    gz_path  = OUTPUTS / _suff("phase1_demand.csv.gz")
    for _p in (csv_path, gz_path):
        if _p.is_dir():
            print(f"  WARNING: {_p} exists as a directory (OneDrive sync conflict). Removing.")
            shutil.rmtree(_p, ignore_errors=True)

    big = len(demand) > 200000
    if big:
        demand.to_csv(gz_path, index=False, compression="gzip")
        print(f"  Wrote: {gz_path.name} ({len(demand):,} rows)")
    else:
        demand.to_csv(csv_path, index=False)
        print(f"  Wrote: {csv_path.name} ({len(demand):,} rows)")

    sheets = {
        "02_per_SKU_rates":  per_sku,
        "03_per_MG_stats":   mg_stats,
        "04_top_items":      item_consolidated.head(200),
    }
    _stage_xlsx_sheets(sheets, "phase1_demand.xlsx")
    print(f"\n[OK] Phase 1b complete - {len(demand):,} demand rows.")
    return 0


if __name__ == '__main__':
    import sys as _sys
    import traceback as _tb
    try:
        _rc = main()
        raise SystemExit(_rc if _rc is not None else 0)
    except SystemExit:
        raise
    except Exception:
        _sys.stderr.write(chr(10) + '!! PHASE CRASHED !!' + chr(10))
        _sys.stderr.flush()
        _tb.print_exc()
        _sys.exit(1)
