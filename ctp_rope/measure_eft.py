#!/usr/bin/env python3
"""measure_eft.py -- one row of the idea-1 (EFT building spread) stats table.

Reads outputs2/ + a run log and prints every accept-criterion the EFT task needs:
  makespan | curing SKU-transitions (must stay 78 verbatim) | blocks moved press |
  press double-book | building-machine changeovers | GT over-24h% |
  GT-code machine spread (concentration fix) | ALL INVARIANTS HOLD

Usage:  python -B _eft_runs/measure_eft.py <label> <run_log_path>
"""
import os, sys, re, json
import pandas as pd, numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
O = os.path.join(HERE, "outputs2") + os.sep
label = sys.argv[1] if len(sys.argv) > 1 else "run"
log = sys.argv[2] if len(sys.argv) > 2 else ""
txt = open(log, encoding="utf-8", errors="ignore").read() if log and os.path.exists(log) else ""

r = {"label": label}

# ---- makespan + GT over-age (phase6 press schedule is the shipped plan) ----
p6 = pd.read_csv(O + "phase6_curing_revision_updated.csv",
                 parse_dates=["startTime", "endTime"])
r["makespan_d"] = round((p6.endTime.max() - p6.startTime.min()).total_seconds() / 86400.0, 2)
g = p6[p6.green_age_h.notna()].copy()
g["age"] = pd.to_numeric(g.green_age_h, errors="coerce")
gg = g[g.age.notna()]
r["gt_over24_pct"] = round(100.0 * gg.loc[gg.age > 24, "qty"].sum() / gg.qty.sum(), 2)
r["gt_median_age_h"] = round(float(gg.age.median()), 1)
r["phantom_blocks"] = int(len(p6[(p6.green_age_h.isna()) & (p6.qty > 0)]))

# ---- curing invariants, re-derived FROM THE WRITTEN FILE (not just the log) ----
# SKU-transitions per press = the mould campaign = "curing changeovers".
d = p6.sort_values(["pressNo", "startTime"], kind="mergesort")
same_press = d["pressNo"].astype(str).eq(d["pressNo"].astype(str).shift(1))
sku = d["skuCode"].astype(str)
r["curing_changeovers"] = int((same_press & sku.ne(sku.shift(1))).sum())
prev_end = d.groupby("pressNo", sort=False)["endTime"].shift(1)
r["press_double_book"] = int(((d["startTime"] < prev_end) & prev_end.notna()).sum())

# ---- blocks moved press ----
# vs THE PLAN: phase6's own F1 gate re-derives this from the WRITTEN FILE vs the ORIGINAL
# PLAN, joined on block_id, as "immutable fields mutated (pressNo/skuCode/qty/cycleTime)".
# A block that changed press mutates pressNo, so that counter IS "blocks moved press".
# It is not a tautology: phase6 ships a self-test that corrupts a block and PROVES the gate
# fires. We read it out of the log below (key `immutable_mutated`).
#
# vs THE CONTROL: an INDEPENDENT cross-run check that can genuinely fail. The building
# assignment must not touch the press plan at all -- only slide start times (never earlier
# than plan). So for every press, the ORDERED sequence of (skuCode, qty, cycleTime) must be
# IDENTICAL to the control run's. If EFT moved a block to another press, reordered a press,
# or dropped/added a block, this fires.
REF = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ref_control_press.csv")


def _press_fingerprint(df):
    d = df.sort_values(["pressNo", "startTime"], kind="mergesort")
    return (d[["pressNo", "skuCode", "qty", "cycleTime"]]
            .astype(str).apply(lambda c: c.str.strip()).reset_index(drop=True))


fp = _press_fingerprint(p6)
if label == "control":
    fp.to_csv(REF, index=False)
    r["press_plan_vs_control"] = "REFERENCE (saved)"
elif os.path.exists(REF):
    ref = pd.read_csv(REF, dtype=str).fillna("")
    cur = fp.fillna("")
    if len(ref) != len(cur):
        r["press_plan_vs_control"] = f"DIFFERS: {len(cur)} blocks vs {len(ref)}"
    else:
        nd = int((ref.values != cur.values).any(axis=1).sum())
        r["press_plan_vs_control"] = "IDENTICAL" if nd == 0 else f"DIFFERS: {nd} blocks"
else:
    r["press_plan_vs_control"] = "no reference"

# ---- building-machine changeovers + placement, from the phase5 log ----
m = re.findall(r"BUILDING CAMPAIGNS: placed ([\d,]+) lots on (\d+) machines \| (\d+) changeovers", txt)
if m:
    r["bld_lots"], r["bld_machines_used"], r["bld_changeovers"] = (
        int(m[-1][0].replace(",", "")), int(m[-1][1]), int(m[-1][2]))
else:
    r["bld_lots"] = r["bld_machines_used"] = r["bld_changeovers"] = "?"
m = re.findall(r"late-vs-curing: ([\d,]+)", txt)
r["bld_late_vs_curing"] = int(m[-1].replace(",", "")) if m else "?"

# ---- invariants from the log ----
m = re.findall(r"PRECEDENCE AUDIT.*?negative-gap (\d+)", txt)
r["precedence_neg_gap"] = int(m[-1]) if m else "?"
r["all_invariants_hold"] = ("YES" if txt.count("--- ALL INVARIANTS HOLD ---") else "NO/ABSENT")
for name, key in [("immutable fields mutated", "immutable_mutated"),
                  ("durations changed", "durations_changed"),
                  ("blocks pulled EARLIER", "pulled_earlier"),
                  ("presses whose sequence changed", "press_seq_changed"),
                  ("SKU-transitions moved", "sku_transitions_moved")]:
    mm = re.findall(re.escape(name) + r"\s*:\s*(\d+)", txt)
    r[key] = int(mm[-1]) if mm else "?"

# ---- THE CONCENTRATION METRIC: GT codes spread vs routing-allowable ----
dbg = pd.read_csv(O + "building_debug.csv")
dbg["machine"] = dbg["machine"].astype(str)
used = dbg.groupby("code")["machine"].nunique()
lots = pd.read_csv(O + "phase2_lots_updated.csv")
lots["item_code"] = lots["item_code"].astype(str)
elig = lots[lots["item_code"].isin(set(used.index))].groupby("item_code")["n_machines"].max()
cmp_ = pd.DataFrame({"used": used, "elig": elig}).dropna()
multi = cmp_[cmp_.elig >= 2]                       # the 30 that CAN spread
r["gt_codes_total"] = int(len(cmp_))
r["gt_codes_multi_eligible"] = int(len(multi))
r["multi_elig_using_ge2"] = int((multi.used >= 2).sum())
r["multi_elig_still_on_1"] = int((multi.used == 1).sum())
r["gt_codes_at_full_eligibility"] = int((cmp_.used >= cmp_.elig).sum())
r["mean_machines_per_multi_code"] = round(float(multi.used.mean()), 2)

print("=" * 78)
print(f"EFT MEASUREMENT -- {label}")
print("=" * 78)
for k, v in r.items():
    print(f"  {k:32s}: {v}")
print("=" * 78)
out = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"stats_{label}.json")
json.dump(r, open(out, "w"), indent=2)
print(f"  -> {out}")
