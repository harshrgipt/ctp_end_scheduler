"""Standalone helper: produce phase3_dag_edges_updated.csv.gz directly,
using the existing phase3 helpers but skipping degrees/depth/xlsx."""
import sys, os, time
sys.path.insert(0, "/sessions/pensive-laughing-feynman/mnt/V6_wave/phases")
import phase3_dag_construction as p3
import pandas as pd
import pathlib

p3.OUTPUTS  # ensure path
ROOT = pathlib.Path("/sessions/pensive-laughing-feynman/mnt/V6_wave")
OUTPUTS = ROOT/"outputs2"

t0 = time.time()
cfg = p3.load_cfg()
fp = cfg["files"]
INPUTS = ROOT/"inputs"

print(f"[+{time.time()-t0:.1f}s] Loading bom + lots + mg_assignment ...", flush=True)
bom = p3._read(INPUTS/fp["bom"]).rename(columns={
    "Super_parent":"Super parent","Parent_qty":"Parent qty",
    "Parent_unit":"Parent unit","child_quantity":"child quantity",
    "child_Unit":"child Unit"})
lots = p3.load_lots()
from collections import defaultdict
mga = pd.read_csv(p3.PRIOR_OUTPUTS/"mg_assignment.csv")
mg_assign = defaultdict(set)
for s, m in zip(mga["sku"].astype(str).str.strip(), mga["MG"].astype(str).str.strip().str.upper()):
    mg_assign[s].add(m)
bm_csv = p3.PRIOR_OUTPUTS/"mg_assignment_blocks.csv"
if bm_csv.exists():
    bmg = pd.read_csv(bm_csv)
    for s, m in zip(bmg["sku"].astype(str).str.strip(), bmg["MG"].astype(str).str.strip().str.upper()):
        mg_assign[s].add(m)

print(f"[+{time.time()-t0:.1f}s] BOM rows={len(bom):,} lots={len(lots):,} mg_assign={len(mg_assign):,}", flush=True)

print(f"[+{time.time()-t0:.1f}s] Step 1: build BOM edges...", flush=True)
edges_by_sku_mg, child_to_parents, parent_to_children = p3.build_bom_edges(bom, mg_assign)
print(f"[+{time.time()-t0:.1f}s] child_to_parents keys: {len(child_to_parents):,}", flush=True)

print(f"[+{time.time()-t0:.1f}s] Step 2a: load skus_per_lot...", flush=True)
skus_per_lot = p3.load_lot_skus()
print(f"[+{time.time()-t0:.1f}s] skus_per_lot loaded ({len(skus_per_lot):,})", flush=True)

print(f"[+{time.time()-t0:.1f}s] Step 2c: load blocks_per_lot...", flush=True)
blocks_per_lot = p3.load_blocks_per_lot()

print(f"[+{time.time()-t0:.1f}s] Step 2b: index lots...", flush=True)
lots_by_item = p3.index_lots(lots, skus_per_lot, blocks_per_lot)
print(f"[+{time.time()-t0:.1f}s] Distinct items: {len(lots_by_item):,}", flush=True)

print(f"[+{time.time()-t0:.1f}s] Step 3: build DAG edges...", flush=True)
edges = p3.build_dag_edges(lots_by_item, child_to_parents, mg_assign)
print(f"[+{time.time()-t0:.1f}s] Edges: {len(edges):,}", flush=True)

print(f"[+{time.time()-t0:.1f}s] Writing edges file...", flush=True)
edges.to_csv(OUTPUTS/"phase3_dag_edges_updated.csv.gz", index=False, compression={"method":"gzip","compresslevel":1})
print(f"[+{time.time()-t0:.1f}s] DONE", flush=True)
