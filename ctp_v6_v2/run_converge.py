#!/usr/bin/env python3
"""
run_converge.py -- S2 convenience driver.

Runs the full CTP pipeline with the drum-pinned building->press convergence
(S2). This is exactly `python run_pipeline.py` with converge_building_to_press
ON in config -- the convergence logic lives in run_pipeline.run_convergence().
This wrapper exists only so the intent is obvious from the command line.

    python run_converge.py            # full pipeline + converge
    python run_converge.py --from phase4

If converge_building_to_press is false in config.yaml, this is a plain single
pass (byte-identical to today).
"""
import sys
import run_pipeline

if __name__ == "__main__":
    raise SystemExit(run_pipeline.main())
