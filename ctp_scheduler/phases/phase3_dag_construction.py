"""
phase3 — DAG construction (producer -> consumer precedence + degrees).

Precedence comes from the SKU's BOM edges: child -> Parent (a component feeds its
assembly) and Parent -> grand_parent (carcass/tread feed the green tyre). After
phase2's consolidation a producer lot may be POOLED (one batch serving many curing
blocks) while its consumers stay per-block builds, so edges are resolved through a
(item, block) -> serving-lot map built from each lot's member_blocks: for every
block, wire the lots serving the child to the lots serving its parent. Pooled lots
shared across blocks collapse to a single deduped edge.
"""
from __future__ import annotations
import os
import json
from collections import defaultdict
import pandas as pd

import common


def _sku_edges(bom: pd.DataFrame, skus) -> tuple[dict, dict]:
    """sku -> set of (parent, child) and (parent, grand_parent) edges."""
    pc, pg = defaultdict(set), defaultdict(set)
    sub = bom[bom["Super_parent"].isin(skus)]
    for s, p, c, g in zip(sub["Super_parent"], sub["Parent"], sub["child"], sub["grand_parent"]):
        if p and c:
            pc[s].add((p, c))
        if p and g and g != p:
            pg[s].add((p, g))
    return pc, pg


def run(ctx: dict, cfg: dict) -> dict:
    lots = ctx["lots"]
    pc, pg = _sku_edges(ctx["bom"], ctx["slice_skus"])
    b2w = ctx["block_to_wave"]
    block_sku = dict(zip(b2w["block_id"], b2w["sku"]))

    # (item_code, block) -> [lot_id]: which lot(s) serve this item for this block.
    serving = defaultdict(list)
    for row in lots.itertuples():
        for blk in json.loads(row.member_blocks):
            serving[(row.item_code, blk)].append(row.lot_id)

    # F1 AGING-AWARE EDGE FILTER — v6 phase3_dag_construction.py:369-420, ported.
    # Sever a producer->consumer edge when the two lots' need_by (v6's first_need) differ by
    # more than the PRODUCER item's shelf life minus an 8h safety, in EITHER direction. A
    # candidate that far out will be served by a different (fresher) batch of the same item.
    # CTP had NO such filter, which is why a pooled cap-strip lot fed a consumer 47.7h out
    # against a 24h shelf. Keyed on the producer item's MAX aging.
    AGING_SAFETY_H = 8.0
    aging_map = ctx["aging_map"]
    lot_item = dict(zip(lots["lot_id"], lots["item_code"]))
    lot_need = {lid: pd.to_datetime(nb, errors="coerce")
                for lid, nb in zip(lots["lot_id"], lots["need_by"])}

    def _keep_edge(producer_lot, consumer_lot):
        mx = aging_map.get(lot_item.get(producer_lot, ""), (0.0, None))[1]
        if mx is None or mx >= 1e6:
            return True                                     # no aging data -> accept (v6:375)
        win_h = max(0.0, float(mx) - AGING_SAFETY_H)
        pn, cn = lot_need.get(producer_lot), lot_need.get(consumer_lot)
        if pn is None or cn is None or pd.isna(pn) or pd.isna(cn):
            return True                                     # v6:409-411 validity guard
        gap_h = (cn - pn).total_seconds() / 3600.0
        return -win_h <= gap_h <= win_h                     # v6:413-420 symmetric window

    edges = set()
    n_aging_skip = 0
    for blk in ctx["slice_blocks"]:
        s = block_sku.get(blk)
        if s is None:
            continue
        for parent, child in pc.get(s, ()):                 # child produces -> parent consumes
            for cl in serving.get((child, blk), ()):
                for pl in serving.get((parent, blk), ()):
                    if (cl, pl) in edges:
                        continue
                    if _keep_edge(cl, pl):
                        edges.add((cl, pl))
                    else:
                        n_aging_skip += 1
        for parent, gp in pg.get(s, ()):                    # parent -> green tyre
            for pl in serving.get((parent, blk), ()):
                for gl in serving.get((gp, blk), ()):
                    if (pl, gl) in edges:
                        continue
                    if _keep_edge(pl, gl):
                        edges.add((pl, gl))
                    else:
                        n_aging_skip += 1
    edges = sorted(edges)

    n_pred, n_succ = defaultdict(int), defaultdict(int)
    for prod, cons in edges:
        n_pred[cons] += 1
        n_succ[prod] += 1

    deg = [{
        "lot_id": lid,
        "n_predecessors": n_pred[lid],
        "n_successors": n_succ[lid],
        "is_terminal": itype == common._GREEN_TYRE,
        "is_root": n_pred[lid] == 0,
    } for lid, itype in zip(lots["lot_id"], lots["item_type"])]
    degrees = pd.DataFrame(deg)

    ctx["dag_edges"] = pd.DataFrame(edges, columns=["producer_lot", "consumer_lot"])
    ctx["degrees"] = degrees
    ctx["dag_edges"].to_csv(os.path.join(ctx["outputs2_dir"], "phase3_dag_edges_updated.csv"), index=False)
    degrees.to_csv(os.path.join(ctx["outputs2_dir"], "phase3_lot_degrees_updated.csv"), index=False)

    print(f"[phase3] edges={len(edges)} | terminals={int(degrees['is_terminal'].sum())} "
          f"| roots={int(degrees['is_root'].sum())} | aging-filtered edges={n_aging_skip}")
    return ctx
