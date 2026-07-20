#!/usr/bin/env python3
"""
run_pipeline.py — End-to-end V6_wave scheduler orchestrator.

Pipeline order:
  0. (Optional) Phase 0 input validation
  1. Phase 1a  — MG assignment
  2. Phase 1b  — Demand explosion
  3. Phase 1.5 — Wave builder
  4. Phase 1c  — MRP cascading (reads jkt_wip)
  5. Phase 2   — Lot sizing
  6. Phase 3   — DAG construction
  7. Phase 4   — CPM
  8. Phase 5   — Forward placement + writes to jkt_floor_endfwd_schedule,
                 jkt_machine_utilization_updated

Defaults:
  - Reads/writes via MySQL (cfg["data_source"]="db" set in config.yaml)
  - On failure of any step, exits non-zero so the container reports failure.

Usage:
  python run_pipeline.py                 # runs all phases
  python run_pipeline.py --skip phase0   # skip a specific phase
  python run_pipeline.py --only phase5   # run only one phase
  python run_pipeline.py --source db     # force data_source=db
  python run_pipeline.py --source csv    # force data_source=csv

Env vars:
  JK_DATA_SOURCE = "db" | "csv"
  JK_DB_URL      = "mysql+pymysql://user:pass@host/db"
"""
from __future__ import annotations
import argparse
import os
import subprocess
import sys
import time
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent
PHASES_DIR = ROOT / "phases"

# Ordered pipeline — each entry is (phase_id, python_script)
PIPELINE = [
    # Refresh today's WIP into jkt_wip BEFORE anything else
    ("wip",      "inventory_fetch.py"),
    ("phase0",   "phase0_validate_inputs.py"),
    ("phase1a",  "phase1a_mg_assignment.py"),
    ("phase1b",  "phase1b_demand_explosion.py"),
    ("phase1_5", "phase1_5_wave_builder.py"),
    ("phase1c",  "phase1c_mrp_netting.py"),
    ("phase2",   "phase2_lot_sizing.py"),
    ("phase3",   "phase3_dag_construction.py"),
    ("phase4",   "phase4_cpm.py"),
    ("phase5",   "phase5_forward_placement_v2.py"),   # optimized building (was phase5_forward_placement.py)
    ("phase6",   "phase6_curing_revision.py"),
]


def run_phase(phase_id, script):
    """Run one phase as a subprocess. Streams output. Returns exit code."""
    script_path = PHASES_DIR / script
    if not script_path.exists():
        print(f"  [SKIP] {phase_id}: script {script_path.name} not found")
        return 0
    print()
    print("=" * 72)
    print(f"  RUNNING {phase_id}: {script}")
    print("=" * 72, flush=True)
    t0 = time.time()
    proc = subprocess.run(
        [sys.executable, str(script_path)],
        cwd=str(ROOT),
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
    elapsed = time.time() - t0
    if proc.returncode == 0:
        print(f"\n  [OK] {phase_id} completed in {elapsed:.1f}s")
    else:
        print(f"\n  [FAIL] {phase_id} exited with code {proc.returncode} "
              f"after {elapsed:.1f}s", file=sys.stderr)
    return proc.returncode


def main():
    parser = argparse.ArgumentParser(description="V6_wave pipeline runner")
    parser.add_argument("--skip", nargs="+", default=[],
                        help="Phase IDs to skip (e.g. --skip phase0 phase1b)")
    parser.add_argument("--only", nargs="+", default=[],
                        help="Run ONLY these phase IDs (e.g. --only phase5)")
    parser.add_argument("--source", choices=["db", "csv"], default=None,
                        help="Force data_source (overrides config.yaml)")
    parser.add_argument("--stop-on-error", action="store_true",
                        help="Stop pipeline on first failure (default: True)")
    args = parser.parse_args()

    if args.source:
        os.environ["JK_DATA_SOURCE"] = args.source

    print("=" * 72)
    print("  V6_wave SCHEDULER PIPELINE")
    print("=" * 72)
    print(f"  Project root:    {ROOT}")
    print(f"  Data source:     {os.environ.get('JK_DATA_SOURCE', '(from config.yaml)')}")
    print(f"  DB URL override: {'set' if os.environ.get('JK_DB_URL') else 'using config'}")

    pipeline = PIPELINE
    if args.only:
        pipeline = [(pid, scr) for pid, scr in PIPELINE if pid in args.only]
    elif args.skip:
        pipeline = [(pid, scr) for pid, scr in PIPELINE if pid not in args.skip]

    print(f"  Phases to run:   {[p for p, _ in pipeline]}")

    overall_t0 = time.time()
    failed = []
    for phase_id, script in pipeline:
        rc = run_phase(phase_id, script)
        if rc != 0:
            failed.append(phase_id)
            if args.stop_on_error or not args.only:
                print(f"\n[ABORT] {phase_id} failed; halting pipeline.")
                break

    elapsed = time.time() - overall_t0
    print()
    print("=" * 72)
    print(f"  PIPELINE END  (elapsed {elapsed:.1f}s)")
    print("=" * 72)
    if failed:
        print(f"  Failed phases: {failed}")
        sys.exit(1)
    print("  All phases completed successfully.")
    sys.exit(0)


if __name__ == "__main__":
    main()
