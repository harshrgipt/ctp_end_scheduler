"""
scoreboard.py -- run each correction version and print ONE table.

For each named config it runs the full pipeline and measures the numbers that decide
whether a schedule is CORRECT (not fast). The user's rule: 34-35 days is fine; the
schedule must be 100% correct.

    python scoreboard.py
"""
import os, sys, subprocess, collections, io, re
import pandas as pd
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
H0 = pd.Timestamp("2026-06-01 07:00")
H1 = pd.Timestamp("2026-07-01 07:00")
PLAN = 366902
env = dict(os.environ, PYTHONIOENCODING="utf-8")

# each version = a dict of config-key -> value, applied on top of the base.
# Everything not listed keeps whatever the file already has; we set the ones that matter.
BASE = {
    "schedule_open_h": 0,
    "enable_short_life_resync": "true",
    "building_time_phased": "true",
    "wip_netting_chronological": "true",
    "green_tyre_max_age_h": 24,
    "balance_building_load": "false",
    "resync_chain_mode": "false",
    "reinsert_changeover_blocks": "false",
    "building_level": "false",
    "converge_building_to_press": "false",
    "dispatch_priority": "lft",
}
VERSIONS = [
    ("v6 (all flags at v6 default)", {
        "building_time_phased": "false", "wip_netting_chronological": "false",
        "green_tyre_max_age_h": 72, "dispatch_priority": "item_code",
        "seed_kitpool_from_inventory": "false"}),
    ("v2 SHIPPED (lead 0h)", {}),
    ("+ balance_building_load", {"balance_building_load": "true"}),
    ("+ resync_chain_mode", {"resync_chain_mode": "true"}),
    ("+ reinsert_changeover", {"reinsert_changeover_blocks": "true"}),
    ("+ CONVERGE building->press", {"converge_building_to_press": "true"}),
]


def set_cfg(overrides):
    s = io.open(os.path.join(HERE, "config.yaml"), encoding="utf-8").read()
    d = dict(BASE)
    d.update(overrides)
    for k, v in d.items():
        if re.search(rf"^{k}\s*:", s, re.M):
            s = re.sub(rf"^{k}\s*:.*$", f"{k}: {v}", s, flags=re.M)
        else:
            s += f"\n{k}: {v}\n"
    io.open(os.path.join(HERE, "config.yaml"), "w", encoding="utf-8").write(s)


def run():
    r = subprocess.run([sys.executable, "run_pipeline.py"], cwd=HERE,
                       capture_output=True, text=True, encoding="utf-8", env=env,
                       timeout=1200)
    return r.returncode == 0


def measure():
    c = pd.read_csv(os.path.join(HERE, "outputs2/phase6_curing_revision_updated.csv"),
                    parse_dates=["startTime", "endTime"])
    s = pd.read_csv(os.path.join(HERE, "outputs2/phase5_schedule_updated.csv"),
                    parse_dates=["scheduled_start", "scheduled_finish"])
    l = pd.read_csv(os.path.join(HERE, "outputs2/phase2_lots_updated.csv"))
    e = pd.read_csv(os.path.join(HERE, "outputs2/phase3_dag_edges_updated.csv"))
    p = pd.read_csv(os.path.join(HERE, "inputs/plan.csv"),
                    parse_dates=["startTime", "endTime"])
    p = p[(p.skuCode.astype(str).str.upper() != "CHANGEOVER") & (p.qty > 0)]

    m = {}
    m["makespan"] = (c.endTime.max() - H0).total_seconds() / 86400
    m["d30"] = 100 * c.loc[c.endTime <= H0 + pd.Timedelta(days=30), "qty"].sum() / PLAN
    m["d35"] = 100 * c.loc[c.endTime <= H0 + pd.Timedelta(days=35), "qty"].sum() / PLAN
    # green tyre age (phase6's own oldest-tyre column)
    g = c[c.green_age_h.notna()]
    m["gt_med"] = g.green_age_h.median()
    m["gt_over"] = 100 * g.loc[g.green_age_h > 24, "qty"].sum() / g.qty.sum()
    # phantom (SHORT/UNKNOWN)
    sh = c[c.get("kit_status", pd.Series(dtype=str)).isin(["SHORT", "UNKNOWN"])] \
        if "kit_status" in c.columns else c.iloc[0:0]
    m["phantom"] = int(sh.qty.sum())
    # ---- independent safety checks (from output files) ----
    fin = dict(zip(s.lot_id, s.scheduled_finish))
    srt = dict(zip(s.lot_id, s.scheduled_start))
    item = dict(zip(l.lot_id, l.item_code))
    qty = dict(zip(l.lot_id, l.lot_qty))
    # machine overlap
    def ov(df, key, a, b):
        n = 0
        for _, gg in df.sort_values(a).groupby(key):
            pe = None
            for _, r in gg.iterrows():
                if pe is not None and r[a] < pe - pd.Timedelta(seconds=1):
                    n += 1
                pe = max(pe, r[b]) if pe is not None else r[b]
        return n
    m["mc_ov"] = ov(s, "machine", "scheduled_start", "scheduled_finish")
    m["press_ov"] = ov(c, "pressNo", "startTime", "endTime")
    m["neg_gap"] = sum(1 for pr, co in zip(e.producer_lot, e.consumer_lot)
                       if pr in fin and co in srt
                       and (srt[co] - fin[pr]).total_seconds() < -1e-6)
    grp = collections.defaultdict(list)
    for pr, co in zip(e.producer_lot, e.consumer_lot):
        grp[(co, item.get(pr))].append(pr)
    inc = 0
    for (co, it), prods in grp.items():
        if co not in srt:
            continue
        tot = sum(qty.get(x, 0) or 0 for x in prods)
        rdy = sum((qty.get(x, 0) or 0) for x in prods
                  if fin.get(x) is not None and fin[x] <= srt[co])
        if tot > 0 and rdy < tot - 1e-6:
            inc += 1
    m["incomplete"] = inc
    def tr(df):
        n = 0
        for _, gg in df.sort_values("startTime").groupby("pressNo"):
            sk = list(gg["skuCode"])
            n += sum(1 for a, b in zip(sk, sk[1:]) if a != b)
        return n
    m["mould_plan"] = tr(p)
    m["mould_out"] = tr(c)
    # component lots dead before first consumer
    m2 = s.merge(l[["lot_id", "item_type", "max_aging_h"]], on="lot_id", how="left")
    first = collections.defaultdict(lambda: pd.Timestamp.max)
    for pr, co in zip(e.producer_lot, e.consumer_lot):
        if co in srt and srt[co] < first[pr]:
            first[pr] = srt[co]
    dead = tot_l = 0
    for _, r in m2.iterrows():
        fc = first.get(r.lot_id)
        if fc is None or fc == pd.Timestamp.max:
            continue
        tot_l += 1
        if (fc - r.scheduled_finish).total_seconds() / 3600 > (r.max_aging_h or 72):
            dead += 1
    m["lots_dead"] = 100 * dead / tot_l if tot_l else 0
    return m


if __name__ == "__main__":
    cfg0 = io.open(os.path.join(HERE, "config.yaml"), encoding="utf-8").read()
    rows = []
    try:
        for name, ov_ in VERSIONS:
            set_cfg(ov_)
            print(f"  running: {name} ...", flush=True)
            ok = run()
            if not ok:
                rows.append((name, None))
                print(f"     FAILED", flush=True)
                continue
            rows.append((name, measure()))
    finally:
        io.open(os.path.join(HERE, "config.yaml"), "w", encoding="utf-8").write(cfg0)

    print("\n" + "=" * 118)
    print("  CTP SCHEDULER -- EVERY CORRECTION VERSION.  (user rule: 34-35 days is FINE; must be 100% CORRECT)")
    print("=" * 118)
    hdr = (f"{'VERSION':<30}{'make':>6}{'d30':>7}{'GT>24h':>8}{'GTmed':>7}"
           f"{'lotsDead':>9}{'phantom':>9}{'mc_ov':>6}{'prs_ov':>7}{'negGap':>7}"
           f"{'incompl':>8}{'mould':>7}")
    print(hdr)
    print("-" * 118)
    for name, m in rows:
        if m is None:
            print(f"{name:<30}  FAILED")
            continue
        print(f"{name:<30}{m['makespan']:>5.1f}d{m['d30']:>6.1f}%{m['gt_over']:>7.1f}%"
              f"{m['gt_med']:>6.0f}h{m['lots_dead']:>8.1f}%{m['phantom']:>9,}"
              f"{m['mc_ov']:>6}{m['press_ov']:>7}{m['neg_gap']:>7}{m['incomplete']:>8}"
              f"{str(m['mould_out'])+'/'+str(m['mould_plan']):>7}")
    print("=" * 118)
    print("  GT>24h = % of tyres cured from a green tyre PAST its 24h shelf life. THIS IS THE NUMBER THAT MUST -> 0.")
    print("  phantom = tyres cured with NO green tyre built (routing hole). mc_ov/prs_ov/negGap/incompl MUST all be 0.")
    print("  mould = SKU transitions out/plan -- must be 56/56.")
