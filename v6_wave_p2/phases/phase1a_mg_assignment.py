#!/usr/bin/env python3
"""
phase1a_mg_assignment.py — SKU-level MG selection minimising peak machine util.

ALGORITHM (v0 — locked-in):
  1. Per-machine free-hours pool (each building machine seeded with 662h).
  2. SKU sort: (required_time ASC, tightness ASC, total_tyres DESC).
       tightness = total distinct machines across this SKU's eligible MGs.
       Tighter SKUs grab their best MG slot before wide-flex SKUs drain
       alternatives.
  3. For each SKU:
       a. For each eligible MG: water-fill simulate booking the whole SKU
          and compute post-booking peak machine util.
       b. Pick MG with LOWEST peak-util. Tiebreak: free_h, preference, alpha.
       c. Book pro-rata on the chosen MG's machines.
  4. One SKU = one MG (no split).
  5. Output: outputs2/mg_assignment.csv  +  phase1a_mg_summary.xlsx
"""
from __future__ import annotations
import sys, pathlib, yaml, re, os
import pandas as pd
from collections import defaultdict

ROOT = pathlib.Path(__file__).resolve().parent.parent
INPUTS, OUTPUTS = ROOT/"inputs", ROOT/"outputs"

BUILDING_OPS = ("CAR BUILDING", "GT BUILDING", "GREEN TYRE BUILDING",
                "CARCASS BUILDING", "TYRE BUILDING")
TBM_STAGE1_MACHINES = {
    "7801","7802","7803","7804","7701","8101","7601",
    "8001","8002","8003","6909","6911","6801","6802","6803"
}
TBM_STAGE2_MACHINES = {"8301","8302","8501","8502","8201","7301"}
TBM_MG_NAME = "TWO STAGE TBM"
CYCLE_TIME_MIN = {
    "BJ GROUP":1.48, "TWO STAGE TBM":1.5167,
    "UNISTAGE GROUP":1.80, "VMIMAXX GROUP":0.96,
}
OEE = 1.00   # PERMANENT: 100% OEE
HOURS_PER_MONTH = 24 * 30
EFFECTIVE_H_PER_MACHINE = HOURS_PER_MONTH * OEE

# === WAVE-LEVEL BALANCING ===
# The block-level MG assignment balances capacity PER WAVE (72h = 3-day window,
# matching WAVE_DURATION_DAYS and the GT 3-day build-ahead limit) instead of
# against the whole-month aggregate. This stops two SKUs that both spike in the
# same wave from being piled onto one group when the month-level pool still
# looks free. Each machine gets WAVE_BALANCE_H capacity per wave bucket.
WAVE_BALANCE_H = 72.0

# === INCH-AWARE (group × inch) BALANCING — Step 1 ===
# Each machine has an ALLOWED inch set (plant inch study -> inputs/machine_inch.csv).
# A SKU's inch is FG-code digits 9-10 (fallback: sku_inch_map.csv, then a tiny
# manual override for lettered codes). When INCH_AWARE is on, phase-1a:
#   (a) GROUP eligibility is EMERGENT — a group is eligible for a SKU only if at
#       least one of its routed machines allows the SKU's inch (no separate group
#       policy file; it falls out of the machine allowed-sets, so 18" auto-routes
#       to VMIMAXX via 7001, etc.);
#   (b) the wave capacity bucket is balanced over the INCH-MATCHING machines only,
#       i.e. "room in the group" becomes "room on the machines that run this inch".
# Fallback: if NO routed machine anywhere allows the SKU's inch, revert to the full
# routing machine set for that SKU (flagged) so nothing is silently dropped.
INCH_AWARE = os.environ.get("JK_INCH_AWARE", "1") not in ("0", "false", "False")
_VALID_INCHES = {str(n) for n in range(10, 20)}
_INCH_OVERRIDE = {"ET1658014UXRSMTTL": "14"}  # lettered codes not following digit-9-10


def load_machine_allowed_inch():
    """machine -> set(allowed inches), machine -> dominant inch.
    Reads inputs/machine_inch.csv (study-derived master; always local)."""
    fp = INPUTS / "machine_inch.csv"
    if not fp.exists():
        return {}, {}
    df = _read(fp)
    allowed, dom = {}, {}
    for _, r in df.iterrows():
        m = str(r["machine"]).strip()
        al = {x.strip() for x in str(r.get("allowed_inches", "")).split(",") if x.strip()}
        if m and al:
            allowed[m] = al
            dom[m] = str(r.get("dominant_inch", "")).strip()
    return allowed, dom


def load_sku_inch_map():
    fp = INPUTS / "sku_inch_map.csv"
    if not fp.exists():
        return {}
    df = _read(fp)
    return {str(r["sku_code"]).strip(): str(r["inch"]).strip() for _, r in df.iterrows()}


def resolve_sku_inch(sku, sku_inch_map=None):
    s = str(sku).strip()
    d = s[8:10] if len(s) >= 10 else ""
    if d.isdigit() and d in _VALID_INCHES:
        return d
    if sku_inch_map and s in sku_inch_map:
        return sku_inch_map[s]
    return _INCH_OVERRIDE.get(s)


# === FIX #1 PARALLEL-TBM PER-MACHINE CYCLE TIMES ===
# Each Stage-1 machine builds carcass; each Stage-2 machine builds green tyre
# from carcass. Both stages operate INDEPENDENTLY (parallel pools), but a
# tyre requires BOTH a Stage-1 lot AND a Stage-2 lot. So effective TBM
# throughput per period = min(sum Stage-1 NOS/h, sum Stage-2 NOS/h).
#
# `building_cycle_times.csv` gives per-machine cycle_sec (real plant data).
# We load it here and use it both for (a) realistic capacity model and (b)
# wave-level overload detection.
def load_building_cycle_times(cfg=None):
    """Try DB (jkt_building_cycle_times) first, fall back to CSV.

    Returns a NESTED dict:
        { machine_name: {"cycle_sec": float, "stage": str, "mg": str} }
    Downstream callers (compute_tbm_parallel_capacity, build_routing_index)
    rely on this shape — DO NOT change without updating them.
    """
    try:
        bct = _db_or_csv("building_cycle_times", cfg)
    except Exception as _e:
        print(f"    [WARN] building_cycle_times via DB/CSV failed: {_e}")
        return {}
    if bct is None or len(bct) == 0:
        return {}
    out = {}
    has_stage = "Stage" in bct.columns
    has_mg    = "MG"    in bct.columns
    for _, r in bct.iterrows():
        try:
            m  = str(r["Machine"]).strip()
            cs = float(r["cycle_sec"])
        except Exception:
            continue
        if not m or cs <= 0:
            continue
        stage = str(r["Stage"]).strip().upper() if has_stage and pd.notna(r["Stage"]) else ""
        mg    = str(r["MG"]).strip()            if has_mg    and pd.notna(r["MG"])    else ""
        out[m] = {"cycle_sec": cs, "stage": stage, "mg": mg}
    return out


def compute_tbm_parallel_capacity(building_cycle_map, hours_h=EFFECTIVE_H_PER_MACHINE):
    """Compute parallel-TBM effective capacity (NOS) given building_cycle_times.

    Returns dict with:
      stage1_thru_nos: sum of NOS each Stage-1 machine produces in hours_h hours
      stage2_thru_nos: sum of NOS each Stage-2 machine produces in hours_h hours
      tbm_effective_nos: min(stage1, stage2) — the parallel bottleneck
      per_machine_thru: {machine -> NOS in hours_h hours}
    """
    s1, s2 = 0.0, 0.0
    per_machine = {}
    for m, info in building_cycle_map.items():
        cs = info["cycle_sec"]
        if cs <= 0: continue
        thru_nos = hours_h * 3600.0 / cs
        per_machine[m] = thru_nos
        st = info.get("stage", "")
        if st == "STAGE1" or m in TBM_STAGE1_MACHINES:
            s1 += thru_nos
        elif st == "STAGE2" or m in TBM_STAGE2_MACHINES:
            s2 += thru_nos
    eff = min(s1, s2) if (s1 > 0 and s2 > 0) else (s1 + s2)
    return {
        "stage1_thru_nos": s1,
        "stage2_thru_nos": s2,
        "tbm_effective_nos": eff,
        "per_machine_thru": per_machine,
    }


def audit_tbm_per_wave_load(plan_curing_df, assignments, routing_idx,
                              building_cycle_map, wave_h=72.0):
    """Wave-level (72h) TBM overload audit.

    Buckets plan curing rows into wave windows starting from the earliest
    start_t, in 72h slices. For each wave, sums booked TBM tyres (from
    assignments whose MG is TWO STAGE TBM). Compares against per-wave
    parallel TBM capacity (Stage-1 thru, Stage-2 thru, min of the two).

    Logs an OVERLOAD line per wave where booked > effective capacity.
    Returns a DataFrame of the audit.
    """
    if plan_curing_df.empty or assignments.empty:
        return pd.DataFrame()

    # Per-wave capacity (NOS)
    cap = compute_tbm_parallel_capacity(building_cycle_map, hours_h=wave_h)
    s1_cap = cap["stage1_thru_nos"]
    s2_cap = cap["stage2_thru_nos"]
    eff_cap = cap["tbm_effective_nos"]

    # Determine which SKUs were assigned to TBM
    tbm_assignments = assignments[assignments["MG"] == TBM_MG_NAME] \
        if not assignments.empty else assignments
    tbm_sku_set = set(tbm_assignments["sku"].astype(str).str.strip())

    # Filter plan rows whose SKU went to TBM
    pl = plan_curing_df.copy()
    pl["sku_norm"] = pl["SKUCode"].astype(str).str.strip()
    pl_tbm = pl[pl["sku_norm"].isin(tbm_sku_set)].copy()
    if pl_tbm.empty:
        print(f"    TBM per-wave audit: no TBM-assigned plan rows.")
        return pd.DataFrame()

    pl_tbm = pl_tbm.dropna(subset=["effective_start"]).sort_values("effective_start")
    t0 = pl_tbm["effective_start"].min()
    pl_tbm["wave_idx"] = ((pl_tbm["effective_start"] - t0).dt.total_seconds() // (wave_h * 3600)).astype(int)
    rows = []
    for w, g in pl_tbm.groupby("wave_idx"):
        booked = float(g["Qty"].sum())
        w_start = t0 + pd.Timedelta(hours=wave_h * w)
        w_end   = w_start + pd.Timedelta(hours=wave_h)
        s1_util = booked / s1_cap * 100 if s1_cap > 0 else 0
        s2_util = booked / s2_cap * 100 if s2_cap > 0 else 0
        eff_util = booked / eff_cap * 100 if eff_cap > 0 else 0
        overload = booked > eff_cap
        rows.append({
            "wave": f"W{w+1:02d}", "start": w_start, "end": w_end,
            "tbm_booked_nos": int(booked),
            "stage1_cap_nos": int(s1_cap),
            "stage2_cap_nos": int(s2_cap),
            "effective_cap_nos": int(eff_cap),
            "stage1_util_%": round(s1_util, 1),
            "stage2_util_%": round(s2_util, 1),
            "effective_util_%": round(eff_util, 1),
            "OVERLOAD": overload,
            "constraint": "stage2" if s2_cap < s1_cap else "stage1",
        })
    audit_df = pd.DataFrame(rows)
    if not audit_df.empty:
        print(f"\n  === FIX #1 PARALLEL-TBM PER-WAVE AUDIT (window={wave_h}h) ===")
        print(f"    Per-wave capacity: Stage-1={s1_cap:,.0f} NOS, Stage-2={s2_cap:,.0f} NOS, EFFECTIVE={eff_cap:,.0f} NOS")
        for _, r in audit_df.iterrows():
            flag = " <- OVERLOAD" if r["OVERLOAD"] else ""
            print(f"    {r['wave']}  {str(r['start'])[:16]} "
                  f"booked={r['tbm_booked_nos']:>6,d}  "
                  f"S1={r['stage1_util_%']:>5.1f}%  S2={r['stage2_util_%']:>5.1f}%  "
                  f"EFF={r['effective_util_%']:>5.1f}%  (binding: {r['constraint']}){flag}")
        n_over = int(audit_df["OVERLOAD"].sum())
        if n_over > 0:
            print(f"\n    ** {n_over} wave(s) OVER capacity. **")
            print(f"    These will cascade into Phase 5 horizon overrun unless demand is")
            print(f"    rebalanced (wave-carry / sub-wave bucketing) or capacity added.")
        else:
            print(f"    All waves within parallel-TBM capacity envelope.")
    return audit_df


def _read(p):
    for enc in ("utf-8","latin-1"):
        try: return pd.read_csv(p, encoding=enc, engine="python",
                                on_bad_lines="skip", dtype=str, quoting=0)
        except UnicodeDecodeError: continue
    raise IOError(p)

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


def is_building_op(op_name):
    o = (op_name or "").upper().strip()
    return any(b in o for b in BUILDING_OPS)


def parse_machines(s):
    if pd.isna(s) or not s: return []
    out = []
    for tok in str(s).split(","):
        m = tok.strip().strip('"').strip("'")
        if m and m.upper() not in ("NAN","NONE",""):
            out.append(m)
    return out


def _proc_time_seconds(proc_time, uom):
    try: v = float(proc_time)
    except (TypeError, ValueError): return 0.0
    u = str(uom or "").strip().upper()
    if u == "SEC":      return v
    if u == "MIN":      return v * 60.0
    if u == "NOS/MIN":  return 60.0 / v if v > 0 else 0.0
    return v


def build_routing_index(rt, building_cycle_map=None):
    """Build routing index keyed by (sku, mg).

    FIX #1: If building_cycle_map is provided, override TBM cycle_sec with
    the SLOWER of Stage-1/Stage-2 effective per-tyre cycle (since both stages
    must complete a tyre). Effective cycle ≈ max(avg_s1_cycle, avg_s2_cycle)
    where averages are taken over the machines actually routed.
    """
    out = {}
    rt_b = rt[rt["operation_name"].apply(is_building_op)]
    for _, r in rt_b.iterrows():
        sku = str(r["finished_product"]).strip()
        mg  = str(r["Equipment"]).strip().upper()
        if not sku or not mg or mg in ("NAN","NONE"): continue
        machines = parse_machines(r["machines"])
        if mg == TBM_MG_NAME:
            # Keep only Stage-2 machines for TBM SKU routing (carcass building
            # on Stage-1 happens parallel; Phase 5 picker will route)
            machines = [m for m in machines if m not in TBM_STAGE1_MACHINES]
        if not machines: continue
        cycle_sec = _proc_time_seconds(r.get("proc_time"), r.get("proc_time_UOM"))
        # FIX #1: real per-machine cycle override for building MGs.
        if building_cycle_map and machines:
            cycles = [building_cycle_map[m]["cycle_sec"]
                      for m in machines if m in building_cycle_map]
            if cycles:
                if mg == TBM_MG_NAME:
                    # TBM is parallel: tyre uses 1 Stage-1 + 1 Stage-2 slot.
                    # Effective per-tyre cycle ≈ Stage-2 cycle (Stage-2 is
                    # typically the binding side; Stage-1 has more machines).
                    # We pick the AVERAGE Stage-2 cycle for capacity sizing.
                    s2_cycles = [building_cycle_map[m]["cycle_sec"]
                                  for m in machines
                                  if m in building_cycle_map
                                  and (m in TBM_STAGE2_MACHINES
                                       or building_cycle_map[m].get("stage") == "STAGE2")]
                    if s2_cycles:
                        cycle_sec = sum(s2_cycles) / len(s2_cycles)
                else:
                    # Other building MGs (BJ, VMI, UNI): use avg per-machine cycle
                    cycle_sec = sum(cycles) / len(cycles)
        key = (sku, mg)
        if key in out:
            old = out[key]
            old["machines"] = sorted(set(old["machines"]) | set(machines))
        else:
            out[key] = {
                "machines":      machines,
                "cycle_sec":     cycle_sec,
                "routed_product": str(r["routed_product"]).strip(),
            }
    return out


def compute_eligible_mgs(routing_idx):
    out = defaultdict(set)
    for (sku, mg) in routing_idx.keys():
        out[sku].add(mg)
    return {s: sorted(v) for s, v in out.items()}


def compute_sku_demand(plan):
    df = plan.copy()
    df["sku"] = df["skuCode"].astype(str).str.strip()
    df = df[df["sku"] != "CHANGEOVER"]
    df["qty"] = pd.to_numeric(df["qty"], errors="coerce").fillna(0)
    df = df[df["qty"] > 0]
    # Plan CSV timestamps are naive IST. Parse as-is; only normalise if tz-aware.
    parsed = pd.to_datetime(df["startTime"], errors="coerce")
    if hasattr(parsed, "dt") and parsed.dt.tz is not None:
        parsed = parsed.dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
    df["start_t"] = parsed
    return df.groupby("sku").agg(
        total_tyres=("qty","sum"),
        n_blocks=("sku","count"),
        required_time=("start_t","min"),
    ).reset_index()


def load_preference_map(path):
    if not path.exists(): return {}, {}
    pref = pd.read_csv(path)
    pref["skuCode"] = pref["skuCode"].astype(str).str.strip()
    mg_cols = [c for c in pref.columns if c != "skuCode"]
    preferred = {}
    scores = {}
    for _, r in pref.iterrows():
        sku = r["skuCode"]
        row = {str(c).strip().upper(): float(r[c]) for c in mg_cols if pd.notna(r[c])}
        if not row: continue
        winner = max(row.items(), key=lambda kv: kv[1])
        if winner[1] > 0:
            preferred[sku] = winner[0]
        scores[sku] = row
    return preferred, scores


def _load_plant_override():
    """Optional: pin SKUs to the plant's actual machine group.
    inputs/plant_mg_override.csv (sku, MG). Empty dict if absent.
    When present, the SKU's blocks are forced onto the plant's group instead
    of the capacity-balanced choice (used to replay the plant's assignment)."""
    fp = INPUTS / "plant_mg_override.csv"
    if not fp.exists():
        return {}
    try:
        df = pd.read_csv(fp)
        return dict(zip(df["sku"].astype(str).str.strip(),
                        df["MG"].astype(str).str.strip().str.upper()))
    except Exception:
        return {}

_PLANT_OVERRIDE = _load_plant_override()


# === STAGE-COUPLED ASSIGNMENT (two-stage TBM carcass balancing) ===
# Only TWO-STAGE TBM has a separate stage-1 (carcass) step; BJ/VMIMAXX/UNISTAGE
# build the green tyre directly. So stage-1 machine utilisation (and whether a
# carcass machine like 6909 sits idle) is driven ENTIRELY by how much GT we send
# to TBM. When on, phase-1a scores TBM by its TRUE two-stage load = max(stage-2,
# stage-1) AND adds a relief bonus that prefers TBM for a SKU whose stage-1
# machines are under-utilised — pulling carcass onto the idle stage-1 machine.
# No routing change; only the group CHOICE among already-eligible groups changes.
STAGE_COUPLED   = os.environ.get("JK_STAGE_COUPLED", "0") not in ("0", "false", "False")
# Relief weight: 0.5 overloaded TBM stage-2 (completion 94.0%->91.5%). 0.15 is
# completion-neutral and still relieves the hot stage-1 machine (6803 94%->72%).
STAGE1_RELIEF_W = float(os.environ.get("JK_STAGE1_RELIEF_W", "0.15") or 0.15)


def build_carcass_routing(rt):
    """sku -> set of stage-1 (CAR BUILDING) machines, from routing. Used to model
    the carcass load a TBM assignment generates on stage-1 machines."""
    out = defaultdict(set)
    for _, r in rt.iterrows():
        op = str(r.get("operation_name", "")).upper().strip()
        if "CAR BUILDING" not in op:
            continue
        sku = str(r.get("finished_product", "")).strip()
        if not sku:
            continue
        for m in parse_machines(r.get("machines")):
            out[sku].add(m)
    return {s: sorted(v) for s, v in out.items()}


def assign_mgs_blocklevel(plan_curing, eligible, routing_idx, scores_map,
                          sku_inch=None, machine_allowed=None, sku_stage1=None):
    """V6_wave: BLOCK-level MG assignment — allows one SKU's blocks to be
    distributed across multiple eligible MGs to relieve over-capacity.

    Algorithm:
      1. Sort plan curing rows chronologically → assign stable block_id Bxxxxx.
      2. Per-machine free-hours pool (660 h each by default).
      3. Sort SKUs by (eligible_count ASC, required_time ASC, total_tyres DESC).
      4. For each SKU, sort its blocks chronologically. For each block:
         - Of the eligible MGs, pick the one with the most current spare hours.
         - If that MG has enough capacity for this single block → assign.
         - Else: still pick most-spare MG and book (block 'spills' overflow,
           but more even than dumping the whole SKU on one MG).
         - Update per-machine free hours pro-rata across that MG's machines.

    Returns:
      block_df    : DataFrame(block_id, sku, MG, qty, need_by)
      sku_summary : DataFrame per-SKU showing MGs used + split percent
      machine_free_h, machine_booked_h
    """
    # NOTE: preserve plan-row order so block_ids match Phase 1.5's canonical numbering.
    # Phase 1.5 uses B{i:04d} after dropna+reset_index without sorting; we mirror that.
    plan_curing = plan_curing.reset_index(drop=True)
    plan_curing["block_id"] = [f"B{i:04d}" for i in range(len(plan_curing))]

    all_machines = set()
    for v in routing_idx.values():
        for m in v["machines"]:
            all_machines.add(m)
    machine_free_h    = {m: EFFECTIVE_H_PER_MACHINE for m in all_machines}
    machine_booked_h  = {m: 0.0 for m in all_machines}

    # STAGE-COUPLED: parallel wave pool for stage-1 (carcass) machines, so the TBM
    # group choice can see the carcass load it generates. Keyed (stage1_machine, wave).
    machine_booked_wave_s1 = defaultdict(float)
    stage1_booked_h = defaultdict(float)  # monthly total for reporting
    sku_stage1 = sku_stage1 or {}
    _stage_stats = {"relief_blocks": 0}

    # WAVE-LEVEL pool: booked hours keyed by (machine, wave_idx). Capacity per
    # (machine, wave) = WAVE_BALANCE_H. Wave index is derived from each block's
    # curing time (effective_start) relative to the plan's earliest start.
    machine_booked_wave = defaultdict(float)   # (machine, wave) -> booked_h
    _t0 = plan_curing["effective_start"].min()
    def _wave_of(ts):
        try:
            return int((ts - _t0).total_seconds() // (WAVE_BALANCE_H * 3600.0))
        except Exception:
            return 0

    sku_agg = plan_curing.groupby("SKUCode").agg(
        total_tyres=("Qty","sum"),
        n_blocks=("SKUCode","count"),
        required_time=("effective_start","min"),
    ).reset_index().rename(columns={"SKUCode":"sku"})
    sku_agg["eligible_count"] = sku_agg["sku"].apply(lambda s: len(eligible.get(s, [])))
    sku_agg = sku_agg.sort_values(
        by=["eligible_count","required_time","total_tyres"],
        ascending=[True, True, False],
    ).reset_index(drop=True)

    block_rows = []
    sku_summary = []
    _inch_stats = {"aware": 0, "fallback": 0, "no_inch": 0}

    for _, row in sku_agg.iterrows():
        sku = row["sku"]
        elig = eligible.get(sku, [])
        sku_blocks = plan_curing[plan_curing["SKUCode"]==sku].sort_values("effective_start")

        if not elig:
            for _, b in sku_blocks.iterrows():
                block_rows.append({"block_id": b["block_id"], "sku": sku,
                                    "MG": "UNASSIGNED",
                                    "qty": float(b["Qty"]),
                                    "need_by": b["effective_start"]})
            sku_summary.append({"sku": sku, "primary_MG": "UNASSIGNED",
                                 "MGs_used":"", "n_blocks": int(row["n_blocks"]),
                                 "total_tyres": int(row["total_tyres"]),
                                 "method": "no_routing", "split_pct": ""})
            continue

        # Build MG candidate list with current capacity snapshot
        mg_cand = []
        for mg in elig:
            ri = routing_idx.get((sku, mg))
            if not ri: continue
            cycle_sec = ri["cycle_sec"]
            if cycle_sec <= 0:
                cycle_sec = CYCLE_TIME_MIN.get(mg, 1.5) * 60.0
            machines = ri["machines"]
            free_h  = sum(machine_free_h.get(m, 0.0) for m in machines)
            mg_cand.append({"mg": mg, "machines": machines,
                             "cycle_sec": cycle_sec, "free_h": free_h})

        # PLANT MG OVERRIDE: pin this SKU to the plant's group (if eligible),
        # forcing ALL its blocks there instead of the capacity-balanced choice.
        _ov = _PLANT_OVERRIDE.get(sku)
        if _ov:
            _f = [d for d in mg_cand if d["mg"] == _ov]
            if _f:
                mg_cand = _f

        # === INCH FILTER (group × inch) ===
        # Restrict each candidate MG to its machines that RUN this SKU's inch, and
        # drop MGs with no inch-matching machine. This makes group eligibility
        # emergent and turns the downstream wave balancing into per-(group×inch)
        # balancing (it operates on d["machines"]). Falls back to the full set if
        # no machine anywhere runs the inch.
        _inch = (sku_inch or {}).get(sku) if INCH_AWARE else None
        _inch_fallback = False
        if _inch and machine_allowed:
            _filtered = []
            for d in mg_cand:
                im = [m for m in d["machines"] if _inch in machine_allowed.get(m, set())]
                if im:
                    d2 = dict(d); d2["machines"] = im
                    _filtered.append(d2)
            if _filtered:
                mg_cand = _filtered
                _inch_stats["aware"] += 1
            else:
                _inch_fallback = True
                _inch_stats["fallback"] += 1
        elif INCH_AWARE:
            _inch_stats["no_inch"] += 1

        if not mg_cand:
            for _, b in sku_blocks.iterrows():
                block_rows.append({"block_id": b["block_id"], "sku": sku,
                                    "MG": "UNASSIGNED",
                                    "qty": float(b["Qty"]),
                                    "need_by": b["effective_start"]})
            continue

        n_per_mg = defaultdict(int); tyre_per_mg = defaultdict(float)
        sku_pref_scores = scores_map.get(sku, {}) if scores_map else {}

        def _post_book_peak_util(d, qty, wave):
            """Return peak per-machine utilization AFTER booking this block on MG d,
            measured WITHIN the block's own wave bucket. Distributes the block
            proportionally to each machine's spare capacity in that wave (matches
            the actual booking logic below).
            """
            block_h = qty * d["cycle_sec"] / 3600.0
            machines = d["machines"]
            if not machines:
                return 1e9
            booked_now = [machine_booked_wave.get((m, wave), 0.0) for m in machines]
            spare = [max(0.0, WAVE_BALANCE_H - bn) for bn in booked_now]
            total_spare = sum(spare)
            if total_spare > 0:
                shares = [block_h * s / total_spare for s in spare]
            else:
                shares = [block_h / len(machines)] * len(machines)
            post_book = [bn + s for bn, s in zip(booked_now, shares)]
            return max(post_book) / WAVE_BALANCE_H

        def _s1_post_util(s1m, block_h, wave):
            """Peak util of the SKU's stage-1 (carcass) machines after water-filling
            block_h of carcass into them (by spare), within this wave."""
            if not s1m:
                return 0.0
            booked = [machine_booked_wave_s1.get((m, wave), 0.0) for m in s1m]
            spare = [max(0.0, WAVE_BALANCE_H - b) for b in booked]
            ts = sum(spare)
            shares = [block_h * s / ts for s in spare] if ts > 0 else [block_h / len(s1m)] * len(s1m)
            return max(b + s for b, s in zip(booked, shares)) / WAVE_BALANCE_H

        def _s1_idle_frac(s1m, wave):
            """Mean spare fraction of the SKU's stage-1 machines (1.0 = fully idle).
            High when an idle carcass machine (e.g. 6909) can take this SKU's carcass."""
            if not s1m:
                return 0.0
            return sum(max(0.0, 1.0 - machine_booked_wave_s1.get((m, wave), 0.0) / WAVE_BALANCE_H)
                       for m in s1m) / len(s1m)

        # === WAVE-LEVEL REBALANCING ===
        # Pick MG with LOWEST post-booking peak machine utilization WITHIN the
        # block's wave (72h) bucket. This spreads same-wave demand spikes across
        # BJ/VMI/UNI/TBM instead of letting the month-level pool hide the peak.
        # Tiebreak by preference, then MG name.
        for _, b in sku_blocks.iterrows():
            qty = float(b["Qty"])
            wave = _wave_of(b["effective_start"])
            for d in mg_cand:
                d["post_util_max"] = _post_book_peak_util(d, qty, wave)
                d["pref_score"]    = sku_pref_scores.get(d["mg"], 0.0)
                # STAGE-COUPLED: score TBM by its TRUE two-stage load = max(stage-2,
                # stage-1), and subtract a relief bonus when this SKU's stage-1
                # (carcass) machines are under-utilised -> prefer TBM to fill them.
                if STAGE_COUPLED and d["mg"] == TBM_MG_NAME:
                    s1m = sku_stage1.get(sku)
                    if s1m:
                        _bh = qty * d["cycle_sec"] / 3600.0
                        d["post_util_max"] = max(d["post_util_max"], _s1_post_util(s1m, _bh, wave))
                        d["post_util_max"] -= STAGE1_RELIEF_W * _s1_idle_frac(s1m, wave)
            # Sort: lowest wave-util first, then highest preference score, then MG name
            mg_cand.sort(key=lambda d: (d["post_util_max"], -d["pref_score"], d["mg"]))
            d = mg_cand[0]
            mg = d["mg"]
            block_h = qty * d["cycle_sec"] / 3600.0
            block_rows.append({"block_id": b["block_id"], "sku": sku, "MG": mg,
                                "qty": qty, "need_by": b["effective_start"]})
            n_per_mg[mg] += 1
            tyre_per_mg[mg] += qty
            # Book PROPORTIONAL to each machine's spare capacity in THIS wave.
            # Also accumulate the monthly totals (machine_booked_h) for reporting.
            if d["machines"]:
                booked_now = [machine_booked_wave.get((m, wave), 0.0) for m in d["machines"]]
                spare = [max(0.0, WAVE_BALANCE_H - bn) for bn in booked_now]
                total_spare = sum(spare)
                if total_spare > 0:
                    shares = [block_h * s / total_spare for s in spare]
                else:
                    shares = [block_h / len(d["machines"])] * len(d["machines"])
                for m, s in zip(d["machines"], shares):
                    machine_booked_wave[(m, wave)] = machine_booked_wave.get((m, wave), 0.0) + s
                    machine_free_h[m]   = machine_free_h.get(m, 0.0) - s
                    machine_booked_h[m] = machine_booked_h.get(m, 0.0) + s
            d["free_h"] -= block_h
            # STAGE-COUPLED: also book the carcass load onto the SKU's stage-1
            # machines (water-fill by spare -> fills the idle one, e.g. 6909), so the
            # next block sees the true stage-1 picture.
            if STAGE_COUPLED and mg == TBM_MG_NAME:
                s1m = sku_stage1.get(sku)
                if s1m:
                    bk = [machine_booked_wave_s1.get((m, wave), 0.0) for m in s1m]
                    sp = [max(0.0, WAVE_BALANCE_H - b) for b in bk]
                    tsp = sum(sp)
                    sh = [block_h * s / tsp for s in sp] if tsp > 0 else [block_h / len(s1m)] * len(s1m)
                    for m, s in zip(s1m, sh):
                        machine_booked_wave_s1[(m, wave)] += s
                        stage1_booked_h[m] += s
                    _stage_stats["relief_blocks"] += 1

        primary_mg = max(n_per_mg.items(), key=lambda kv: kv[1])[0]
        mg_used_str = ", ".join(f"{mg}({n_per_mg[mg]}b/{int(tyre_per_mg[mg])}t)"
                                  for mg in n_per_mg)
        n_total = sum(n_per_mg.values())
        split_pct = "/".join(f"{n*100//n_total}%" for n in n_per_mg.values())
        method = "split_blocks" if len(n_per_mg) > 1 else "single_eligible_or_concentrated"
        sku_summary.append({"sku": sku, "primary_MG": primary_mg,
                             "MGs_used": mg_used_str,
                             "n_blocks": int(row["n_blocks"]),
                             "total_tyres": int(row["total_tyres"]),
                             "method": method, "split_pct": split_pct,
                             "inch": _inch or "", "inch_fallback": _inch_fallback})

    if INCH_AWARE:
        print(f"  INCH-AWARE: {_inch_stats['aware']} SKUs inch-filtered, "
              f"{_inch_stats['fallback']} fell back (no machine runs the inch), "
              f"{_inch_stats['no_inch']} had no resolvable inch.")
    if STAGE_COUPLED:
        print(f"  STAGE-COUPLED: {_stage_stats['relief_blocks']} TBM blocks booked carcass "
              f"onto stage-1; modelled stage-1 load on {len(stage1_booked_h)} carcass machines.")
        if stage1_booked_h:
            _top = sorted(stage1_booked_h.items(), key=lambda kv: -kv[1])[:6]
            print("    stage-1 modelled busy_h (top): " +
                  ", ".join(f"{m}={h:.0f}h" for m, h in _top))
    return (pd.DataFrame(block_rows), pd.DataFrame(sku_summary),
            machine_free_h, machine_booked_h)


def assign_mgs_practical(sku_load, eligible, routing_idx, scores_map):
    """SKU-level peak-util-min decision. One SKU = one MG."""
    all_machines = set()
    for v in routing_idx.values():
        for m in v["machines"]:
            all_machines.add(m)
    machine_free_h    = {m: EFFECTIVE_H_PER_MACHINE for m in all_machines}
    machine_booked_h  = {m: 0.0 for m in all_machines}

    # SKU sort: (eligible_MG_count ASC, required_time ASC, total_tyres DESC).
    # NEW RULE: allocate capacity FIRST for SKUs with only ONE eligible MG
    # (they have no choice), THEN allocate remaining SKUs whose multiple
    # MG options can adapt to whatever capacity is left.
    def _elig_count(sku):
        return len(eligible.get(sku, []))
    def _tightness(sku):
        elig = eligible.get(sku, [])
        machs = set()
        for mg in elig:
            ri = routing_idx.get((sku, mg))
            if ri:
                machs.update(ri["machines"])
        return len(machs) if machs else 999
    sku_load = sku_load.copy()
    sku_load["eligible_count_for_sort"] = sku_load["sku"].apply(_elig_count)
    sku_load["tightness"] = sku_load["sku"].apply(_tightness)
    sku_load = sku_load.sort_values(
        by=["eligible_count_for_sort","required_time","total_tyres"],
        ascending=[True, True, False]
    ).reset_index(drop=True)

    assignments = []
    for _, row in sku_load.iterrows():
        sku = row["sku"]
        qty = float(row["total_tyres"])
        req_t = row["required_time"]
        elig = eligible.get(sku, [])
        if not elig:
            assignments.append({
                "sku": sku, "MG": "UNASSIGNED",
                "n_blocks": int(row["n_blocks"]),
                "total_tyres": int(qty),
                "required_time": req_t,
                "tightness": int(row["tightness"]),
                "eligible_MGs": "(none)",
                "eligible_count": 0,
                "assignment_method": "no_routing",
                "hours_needed": None,
                "chosen_machines": "",
                "chosen_post_max_util_%": None,
                "all_options": "",
            })
            continue

        sku_scores = scores_map.get(sku, {})
        options = []
        for mg in elig:
            ri = routing_idx.get((sku, mg))
            if not ri: continue
            machines = ri["machines"]
            cycle_sec = ri["cycle_sec"]
            if cycle_sec <= 0:
                cycle_sec = CYCLE_TIME_MIN.get(mg, 1.5) * 60.0
            hours_needed = qty * cycle_sec / 3600.0 / OEE
            free_h = sum(machine_free_h.get(m, 0.0) for m in machines)
            pref = sku_scores.get(mg, 0.0)
            booked_now = [machine_booked_h.get(m, 0.0) for m in machines]
            free_now   = [max(0.0, machine_free_h.get(m, 0.0)) for m in machines]
            tot_free = sum(free_now)
            if tot_free > 0:
                shares = [hours_needed * fn / tot_free for fn in free_now]
            else:
                shares = [hours_needed / max(len(machines),1)] * len(machines)
            post_book = [b + s for b, s in zip(booked_now, shares)]
            post_max_util = max(post_book) / EFFECTIVE_H_PER_MACHINE if post_book else 1e9
            options.append({
                "mg": mg, "machines": machines, "cycle_sec": cycle_sec,
                "hours_needed": hours_needed, "free_h": free_h,
                "pref": pref, "post_max_util": post_max_util,
                "shares": shares,
            })

        if not options:
            assignments.append({
                "sku": sku, "MG": "UNASSIGNED",
                "n_blocks": int(row["n_blocks"]),
                "total_tyres": int(qty),
                "required_time": req_t,
                "tightness": int(row["tightness"]),
                "eligible_MGs": ", ".join(elig),
                "eligible_count": len(elig),
                "assignment_method": "no_routing_for_mg",
                "hours_needed": None,
                "chosen_machines": "",
                "chosen_post_max_util_%": None,
                "all_options": "",
            })
            continue

        options.sort(key=lambda o: (o["post_max_util"], -o["free_h"], -o["pref"], o["mg"]))
        chosen = options[0]

        if len(options) == 1:
            method = "single_eligible"
        else:
            top_pref_mg = max(options, key=lambda o: o["pref"])["mg"]
            if chosen["mg"] == top_pref_mg:
                method = "capacity+preference_aligned"
            elif chosen["post_max_util"] <= 1.0:
                method = "capacity_won_over_preference"
            else:
                method = "best_available_overflow"

        for m, s in zip(chosen["machines"], chosen["shares"]):
            machine_free_h[m] = machine_free_h.get(m, 0.0) - s
            machine_booked_h[m] = machine_booked_h.get(m, 0.0) + s

        opts_str = "; ".join(
            f"{o['mg']}(free={o['free_h']:.0f}h,need={o['hours_needed']:.0f}h,"
            f"post_util={o['post_max_util']*100:.0f}%,pref={o['pref']:.2f})"
            for o in options
        )

        assignments.append({
            "sku": sku, "MG": chosen["mg"],
            "n_blocks": int(row["n_blocks"]),
            "total_tyres": int(qty),
            "required_time": req_t,
            "tightness": int(row["tightness"]),
            "eligible_MGs": ", ".join(elig),
            "eligible_count": len(elig),
            "assignment_method": method,
            "hours_needed": round(chosen["hours_needed"], 1),
            "chosen_machines": ", ".join(chosen["machines"]),
            "chosen_post_max_util_%": round(chosen["post_max_util"]*100, 1),
            "all_options": opts_str,
        })

    return pd.DataFrame(assignments), machine_free_h, machine_booked_h


def build_machine_summary(machine_free_h, machine_booked_h, routing_idx):
    m_to_mgs = defaultdict(set)
    for (sku, mg), v in routing_idx.items():
        for m in v["machines"]:
            m_to_mgs[m].add(mg)
    rows = []
    for m in sorted(machine_free_h.keys()):
        cap = EFFECTIVE_H_PER_MACHINE
        booked = machine_booked_h.get(m, 0.0)
        free = machine_free_h.get(m, 0.0)
        mgs = ", ".join(sorted(m_to_mgs.get(m, [])))
        rows.append({
            "machine": m, "MG_group(s)": mgs,
            "capacity_h": round(cap, 1),
            "booked_h": round(booked, 1),
            "free_h": round(free, 1),
            "utilisation_%": round(100 * booked / max(cap, 0.01), 1),
            "over_capacity": booked > cap,
        })
    return pd.DataFrame(rows).sort_values("utilisation_%", ascending=False)


def build_mg_summary(assignments, machine_booked_h, routing_idx):
    rows = []
    for mg, g in assignments[assignments["MG"] != "UNASSIGNED"].groupby("MG"):
        used_machs = set()
        for _, ag in g.iterrows():
            sku = ag["sku"]
            ri = routing_idx.get((sku, mg))
            if ri:
                for m in ri["machines"]:
                    used_machs.add(m)
        booked_h = sum(machine_booked_h.get(m, 0.0) for m in used_machs)
        cap_h = len(used_machs) * EFFECTIVE_H_PER_MACHINE
        rows.append({
            "MG": mg,
            "n_SKUs": len(g),
            "n_blocks": int(g["n_blocks"].sum()),
            "total_tyres": int(g["total_tyres"].sum()),
            "machines_used": len(used_machs),
            "booked_h": round(booked_h, 1),
            "capacity_h": round(cap_h, 1),
            "utilisation_%": round(100 * booked_h / max(cap_h, 0.01), 1),
            "over_capacity": booked_h > cap_h,
        })
    return pd.DataFrame(rows).sort_values("booked_h", ascending=False)


def save_xlsx(name, sheets):
    OUTPUTS.mkdir(exist_ok=True)
    dest = OUTPUTS / f"{name}.xlsx"
    tmp  = OUTPUTS / f".tmp_{name}.xlsx"
    try:
        with pd.ExcelWriter(tmp, engine="openpyxl") as w:
            for k, df in sheets.items():
                clean = re.sub(r"[\\/?*\[\]:]", "_", k)[:31]
                df.to_excel(w, sheet_name=clean, index=False)
        if dest.exists():
            try: dest.unlink()
            except Exception: pass
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            try: tmp.unlink()
            except Exception: pass
    return dest


def main():
    print("\n" + "=" * 65)
    print("  PHASE 1a - MG Assignment (BLOCK-LEVEL split allowed)")
    print("=" * 65)
    cfg = load_cfg()
    fp  = cfg["files"]
    rt   = _db_or_csv("routing", cfg)
    plan = _db_or_csv("plan", cfg)

    print(f"\n  Routing rows: {len(rt):,}")
    print(f"  Plan rows:    {len(plan):,}")
    print(f"  Effective hours per machine: {EFFECTIVE_H_PER_MACHINE:.0f}h")

    # FIX #1: load real per-machine building cycle times for accurate capacity.
    building_cycle_map = load_building_cycle_times(cfg)
    if building_cycle_map:
        print(f"  Building cycle times loaded: {len(building_cycle_map)} machines")
        full_cap = compute_tbm_parallel_capacity(building_cycle_map, hours_h=EFFECTIVE_H_PER_MACHINE)
        binding = 'stage2' if full_cap['stage2_thru_nos'] < full_cap['stage1_thru_nos'] else 'stage1'
        print(f"  TBM monthly capacity: Stage-1={full_cap['stage1_thru_nos']:,.0f} NOS, "
              f"Stage-2={full_cap['stage2_thru_nos']:,.0f} NOS, "
              f"EFFECTIVE (min)={full_cap['tbm_effective_nos']:,.0f} NOS  (binding: {binding})")
    else:
        print(f"  building_cycle_times.csv not loaded - using hardcoded CYCLE_TIME_MIN")

    routing_idx = build_routing_index(rt, building_cycle_map=building_cycle_map)
    all_machines = set()
    for v in routing_idx.values():
        for m in v["machines"]:
            all_machines.add(m)
    print(f"  (SKU, MG) routing keys: {len(routing_idx):,}")
    print(f"  Distinct building machines: {len(all_machines)}")

    elig_map = compute_eligible_mgs(routing_idx)
    sku_load = compute_sku_demand(plan)
    print(f"  SKUs in plan: {len(sku_load):,}   Total tyres: {int(sku_load['total_tyres'].sum()):,}")

    try:
        pref_df = _db_or_csv("mg_preference", cfg)
        import tempfile, os
        _tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".csv")
        pref_df.to_csv(_tmp.name, index=False); _tmp.close()
        pref_map, scores_map = load_preference_map(pathlib.Path(_tmp.name))
        try: os.unlink(_tmp.name)
        except Exception: pass
    except Exception:
        pref_path = INPUTS/fp.get("mg_preference", "mg_preference.csv")
        pref_map, scores_map = load_preference_map(pref_path)
    print(f"  Preferences loaded: {len(pref_map):,} SKUs")

    # INCH-AWARE Step 1: load machine allowed-inch sets + resolve each SKU's inch.
    machine_allowed, machine_dom = ({}, {})
    sku_inch = {}
    if INCH_AWARE:
        machine_allowed, machine_dom = load_machine_allowed_inch()
        sku_inch_map = load_sku_inch_map()
        plan_skus = plan["skuCode"].astype(str).str.strip()
        plan_skus = plan_skus[plan_skus != "CHANGEOVER"].unique()
        sku_inch = {s: resolve_sku_inch(s, sku_inch_map) for s in plan_skus}
        n_res = sum(1 for v in sku_inch.values() if v)
        print(f"  INCH-AWARE ON: {len(machine_allowed)} machines have allowed-inch sets; "
              f"resolved inch for {n_res}/{len(plan_skus)} plan SKUs.")
        unresolved = [s for s, v in sku_inch.items() if not v]
        if unresolved:
            print(f"    Unresolved inch (will fall back to group-only): {unresolved[:8]}")
    else:
        print(f"  INCH-AWARE OFF (JK_INCH_AWARE=0): group-only assignment.")

    print(f"\n  Running BLOCK-LEVEL MG assignment (split-across-MGs allowed)...")
    plan_curing = plan.copy()
    plan_curing["SKUCode"] = plan_curing["skuCode"].astype(str).str.strip()
    plan_curing = plan_curing[plan_curing["SKUCode"] != "CHANGEOVER"]
    plan_curing["Qty"] = pd.to_numeric(plan_curing["qty"], errors="coerce").fillna(0)
    plan_curing = plan_curing[plan_curing["Qty"] > 0]
    parsed = pd.to_datetime(plan_curing["startTime"], errors="coerce")
    if hasattr(parsed, "dt") and parsed.dt.tz is not None:
        parsed = parsed.dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
    plan_curing["effective_start"] = parsed
    plan_curing = plan_curing.dropna(subset=["effective_start"])[
        ["SKUCode","Qty","effective_start"]
    ].reset_index(drop=True)

    # STAGE-COUPLED: carcass (stage-1) routing per SKU, so the TBM group choice can
    # balance the carcass load it generates onto stage-1 machines (e.g. fill 6909).
    sku_stage1 = {}
    if STAGE_COUPLED:
        sku_stage1 = build_carcass_routing(rt)
        print(f"  STAGE-COUPLED ON: carcass routing for {len(sku_stage1)} SKUs "
              f"(relief weight={STAGE1_RELIEF_W}).")

    block_df, sku_split_summary, machine_free_h, machine_booked_h = assign_mgs_blocklevel(
        plan_curing, elig_map, routing_idx, scores_map,
        sku_inch=sku_inch, machine_allowed=machine_allowed, sku_stage1=sku_stage1)
    print(f"  Block-level rows: {len(block_df):,}")
    n_split = int((sku_split_summary["method"]=="split_blocks").sum())
    print(f"  SKUs split across multiple MGs: {n_split}")

    block_csv = OUTPUTS / "mg_assignment_blocks.csv"
    block_df.to_csv(block_csv, index=False)
    print(f"  Wrote: {block_csv.name}")

    sku_split_summary["MG"] = sku_split_summary["primary_MG"].astype(str).str.upper()
    assignments, _, _ = assign_mgs_practical(sku_load, elig_map, routing_idx, scores_map)
    primary_map = dict(zip(sku_split_summary["sku"], sku_split_summary["MG"]))
    assignments["MG"] = assignments["sku"].map(primary_map).fillna(assignments["MG"])
    assignments = assignments.merge(
        sku_split_summary[["sku","MGs_used","split_pct","method"]].rename(columns={"method":"split_method"}),
        on="sku", how="left",
    )
    print(f"  Assignments: {len(assignments):,}   UNASSIGNED: {int((assignments['MG']=='UNASSIGNED').sum())}")

    print(f"\n  SPLIT SUMMARY (top 12 split SKUs):")
    splits = sku_split_summary[sku_split_summary["method"]=="split_blocks"].head(12)
    for _, r in splits.iterrows():
        print(f"    {str(r['sku'])[:24]:24s} {r['n_blocks']:>4d} blocks  {r['MGs_used']}")

    mg_summary = build_mg_summary(assignments, machine_booked_h, routing_idx)
    print(f"\n  PER-MG SUMMARY (after block-level split):")
    print(f"    {'MG':22s} {'SKUs':>5s} {'tyres':>10s} {'machs':>6s} {'booked_h':>10s} {'cap_h':>10s} {'util%':>7s}")
    for _, r in mg_summary.iterrows():
        flag = " OVER" if r["over_capacity"] else ""
        print(f"    {r['MG']:22s} {r['n_SKUs']:>5d} {r['total_tyres']:>10,d} "
              f"{r['machines_used']:>6d} {r['booked_h']:>10,.0f} {r['capacity_h']:>10,.0f} "
              f"{r['utilisation_%']:>6.1f}%{flag}")

    mach_summary = build_machine_summary(machine_free_h, machine_booked_h, routing_idx)
    over = mach_summary[mach_summary["over_capacity"]]
    print(f"\n  Over-capacity machines: {len(over)} / {len(mach_summary)}")

    # FIX #1: per-wave parallel-TBM overload audit.
    tbm_wave_audit = pd.DataFrame()
    if building_cycle_map:
        tbm_wave_audit = audit_tbm_per_wave_load(
            plan_curing, assignments, routing_idx, building_cycle_map, wave_h=72.0)
        if not tbm_wave_audit.empty:
            audit_csv = OUTPUTS / "phase1a_tbm_per_wave_audit.csv"
            tbm_wave_audit.to_csv(audit_csv, index=False)
            print(f"\n  Wave audit CSV: {audit_csv.name}")

    csv_path = OUTPUTS / "mg_assignment.csv"
    assignments.to_csv(csv_path, index=False)

    sheets = {
        "00_assignments":       assignments,
        "01_mg_summary":        mg_summary,
        "02_machine_summary":   mach_summary,
        "03_over_capacity":     over,
        "04_split_summary":     sku_split_summary,
        "05_tbm_wave_audit":    tbm_wave_audit if not tbm_wave_audit.empty else pd.DataFrame({"info":["(no TBM rows)"]}),
        "10_SUMMARY": pd.DataFrame({
            "metric": ["plan_SKUs","SKUs_split","SKUs_unassigned",
                       "OEE","building_machines","total_tyres_demand",
                       "over_capacity_machines","peak_machine_util_%"],
            "value":  [len(sku_load), n_split,
                       int((assignments['MG']=='UNASSIGNED').sum()),
                       OEE, len(all_machines),
                       int(sku_load['total_tyres'].sum()), len(over),
                       round(mach_summary['utilisation_%'].max(), 1) if not mach_summary.empty else 0],
        }),
    }
    print(f"\n[OK] CSV : {csv_path}")
    print(f"     Blocks CSV: {block_csv}")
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
