#!/usr/bin/env python3
"""
app/main.py — FastAPI backend for V6_wave scheduler UI.

Endpoints:
  GET  /                          serve dashboard
  GET  /api/plan                  current plan data from jkt_plan_in_schedule
  GET  /api/plan/filters          distinct values for SKU / date / shift filters
  POST /api/generate              start pipeline (background task)
  GET  /api/status                current pipeline status
  WS   /ws/progress               live progress stream
  GET  /api/download/floor        download jkt_floor_endfwd_schedule as CSV
  GET  /api/download/utilization  download jkt_machine_utilization_updated as CSV
  GET  /api/download/summary      download phase5_summary xlsx
"""
from __future__ import annotations
import asyncio
import json
import os
import pathlib
import subprocess
import sys
import threading
import time
from datetime import datetime
from typing import Optional

from fastapi import FastAPI, BackgroundTasks, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.responses import HTMLResponse, FileResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parent.parent
PHASES_DIR = ROOT / "phases"
APP_DIR = pathlib.Path(__file__).resolve().parent
OUTPUTS = ROOT / "outputs2"

sys.path.insert(0, str(PHASES_DIR))
from db_loader import load_plan, get_engine, _resolve_source, OUTPUT_TABLES  # noqa: E402

app = FastAPI(title="V6_wave Scheduler", version="1.0")
app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")

# ============================================================
# In-memory pipeline state (single-tenant — fine for plant deployment)
# ============================================================
import yaml
CFG = yaml.safe_load((ROOT / "config.yaml").read_text())

PIPELINE = [
    ("wip",      "inventory_fetch.py",          "Refresh WIP (jkt_wip)"),
    ("phase0",   "phase0_validate_inputs.py",   "Input Validation"),
    ("phase1a",  "phase1a_mg_assignment.py",    "MG Assignment"),
    ("phase1b",  "phase1b_demand_explosion.py", "Demand Explosion"),
    ("phase1_5", "phase1_5_wave_builder.py",    "Wave Builder"),
    ("phase1c",  "phase1c_mrp_netting.py",      "MRP Cascade (uses jkt_wip)"),
    ("phase2",   "phase2_lot_sizing.py",        "Lot Sizing"),
    ("phase3",   "phase3_dag_construction.py",  "DAG Construction"),
    ("phase4",   "phase4_cpm.py",               "CPM Analysis"),
    ("phase5",   "phase5_forward_placement.py", "Forward Placement + DB Write"),
    ("phase6",   "phase6_curing_revision.py",   "Curing Schedule Revision"),
]

STATE = {
    "running": False,
    "started_at": None,
    "finished_at": None,
    "current_phase": None,
    "phase_status": {},   # phase_id -> "pending|running|done|failed"
    "phase_elapsed": {},  # phase_id -> seconds
    "log_lines": [],
    "result_code": None,
}
# Async queue for WebSocket broadcast.
# Each entry is (loop, queue). We need the loop so the background pipeline
# THREAD can hand events to the asyncio event loop in a thread-safe way.
EVENTS: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = []


def _push_event(kind: str, payload: dict):
    """Called from any thread. Forwards a JSON event to every open WebSocket
    via loop.call_soon_threadsafe (asyncio.Queue is NOT thread-safe)."""
    msg = json.dumps({"kind": kind, "payload": payload, "ts": datetime.utcnow().isoformat()})
    for loop, q in list(EVENTS):
        try:
            loop.call_soon_threadsafe(q.put_nowait, msg)
        except Exception:
            pass


def _reset_state():
    STATE["running"] = True
    STATE["started_at"] = datetime.utcnow().isoformat()
    STATE["finished_at"] = None
    STATE["current_phase"] = None
    STATE["phase_status"] = {pid: "pending" for pid, _, _ in PIPELINE}
    STATE["phase_elapsed"] = {pid: 0 for pid, _, _ in PIPELINE}
    STATE["log_lines"] = []
    STATE["result_code"] = None


def _run_pipeline_sync():
    """Run all phases sequentially. Pushes WebSocket events for each step."""
    try:
        for phase_id, script, label in PIPELINE:
            STATE["current_phase"] = phase_id
            STATE["phase_status"][phase_id] = "running"
            _push_event("phase_start", {"phase": phase_id, "label": label})
            t0 = time.time()
            script_path = PHASES_DIR / script
            if not script_path.exists():
                STATE["phase_status"][phase_id] = "skipped"
                _push_event("phase_skip", {"phase": phase_id, "reason": "script missing"})
                continue
            env = os.environ.copy()
            # Ensure phases see DB mode
            env.setdefault("JK_DATA_SOURCE", "db")
            proc = subprocess.Popen(
                [sys.executable, "-u", str(script_path)],
                cwd=str(ROOT),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            for line in proc.stdout:
                line = line.rstrip()
                if not line:
                    continue
                STATE["log_lines"].append(f"[{phase_id}] {line}")
                if len(STATE["log_lines"]) > 2000:
                    STATE["log_lines"] = STATE["log_lines"][-1500:]
                _push_event("log", {"phase": phase_id, "line": line})
            rc = proc.wait()
            elapsed = round(time.time() - t0, 1)
            STATE["phase_elapsed"][phase_id] = elapsed
            if rc == 0:
                STATE["phase_status"][phase_id] = "done"
                _push_event("phase_done", {"phase": phase_id, "elapsed": elapsed})
            else:
                STATE["phase_status"][phase_id] = "failed"
                _push_event("phase_failed", {"phase": phase_id, "code": rc, "elapsed": elapsed})
                STATE["result_code"] = rc
                break
        STATE["finished_at"] = datetime.utcnow().isoformat()
        STATE["running"] = False
        STATE["result_code"] = STATE["result_code"] or 0
        _push_event("pipeline_end", {"code": STATE["result_code"]})
    except Exception as e:
        STATE["running"] = False
        STATE["finished_at"] = datetime.utcnow().isoformat()
        STATE["result_code"] = -1
        _push_event("error", {"message": str(e)})


# ============================================================
# Routes
# ============================================================
@app.get("/", response_class=HTMLResponse)
def index():
    return (APP_DIR / "static" / "index.html").read_text(encoding="utf-8")


@app.get("/api/plan")
def get_plan(limit: int = 100000, sku: Optional[str] = None,
             date_from: Optional[str] = None, date_to: Optional[str] = None,
             shift: Optional[str] = None):
    """Return plan rows from jkt_plan_in_schedule with optional filters."""
    try:
        plan = load_plan(CFG)
        df = plan.copy()
        # Ensure datetime columns are strings for JSON
        for col in ("startTime", "endTime", "createdAt"):
            if col in df.columns:
                df[col] = pd.to_datetime(df[col], errors="coerce").dt.strftime("%Y-%m-%d %H:%M:%S")
        for col in ("date",):
            if col in df.columns:
                df[col] = pd.to_datetime(df[col], errors="coerce").dt.strftime("%Y-%m-%d")
        # Filters
        if sku:
            df = df[df["skuCode"].astype(str).str.contains(sku, case=False, na=False)]
        if date_from:
            df = df[df["date"] >= date_from]
        if date_to:
            df = df[df["date"] <= date_to]
        if shift:
            df = df[df["shift"].astype(str).str.upper() == shift.upper()]
        df = df.fillna("")
        total = len(df)
        rows = df.head(limit).to_dict(orient="records")
        plan_meta = {
            "total_rows": int(total),
            "total_qty": int(pd.to_numeric(df["qty"], errors="coerce").fillna(0).sum()) if "qty" in df.columns else 0,
            "distinct_skus": int(df["skuCode"].nunique()) if "skuCode" in df.columns else 0,
            "date_min": df["date"].min() if "date" in df.columns and not df.empty else None,
            "date_max": df["date"].max() if "date" in df.columns and not df.empty else None,
        }
        return {"rows": rows, "meta": plan_meta}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Plan load failed: {e}")


@app.get("/api/plan/filters")
def plan_filters():
    """Return distinct values for SKU + date + shift filters."""
    try:
        plan = load_plan(CFG)
        return {
            "skus":   sorted(plan["skuCode"].dropna().astype(str).unique().tolist()) if "skuCode" in plan.columns else [],
            "shifts": sorted(plan["shift"].dropna().astype(str).unique().tolist()) if "shift" in plan.columns else [],
            "date_min": str(pd.to_datetime(plan["date"], errors="coerce").min().date()) if "date" in plan.columns else None,
            "date_max": str(pd.to_datetime(plan["date"], errors="coerce").max().date()) if "date" in plan.columns else None,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/generate")
def generate(background: BackgroundTasks):
    """Start the full pipeline as a background task."""
    if STATE["running"]:
        raise HTTPException(status_code=409, detail="Pipeline is already running.")
    _reset_state()
    # Run sync function in a background THREAD (not asyncio task — pipeline is blocking)
    threading.Thread(target=_run_pipeline_sync, daemon=True).start()
    _push_event("pipeline_start", {"phases": [pid for pid, _, _ in PIPELINE]})
    return {"started": True, "phases": [{"id": pid, "label": lbl} for pid, _, lbl in PIPELINE]}


@app.get("/api/status")
def get_status():
    return STATE


@app.websocket("/ws/progress")
async def ws_progress(websocket: WebSocket):
    await websocket.accept()
    q: asyncio.Queue = asyncio.Queue(maxsize=10000)
    loop = asyncio.get_running_loop()
    entry = (loop, q)
    EVENTS.append(entry)
    try:
        # First, send current state
        await websocket.send_text(json.dumps({"kind": "state", "payload": STATE}))
        while True:
            try:
                # 25 s heartbeat — keeps proxies / browsers from idle-closing
                msg = await asyncio.wait_for(q.get(), timeout=25.0)
                await websocket.send_text(msg)
            except asyncio.TimeoutError:
                await websocket.send_text(json.dumps({"kind": "ping",
                                                      "payload": {"running": STATE["running"]}}))
    except WebSocketDisconnect:
        pass
    except Exception:
        # Any other error — let the finally block clean up
        pass
    finally:
        try:
            EVENTS.remove(entry)
        except ValueError:
            pass


# ============================================================
# Downloads
# ============================================================
def _df_to_csv_response(df: pd.DataFrame, filename: str):
    buf = df.to_csv(index=False)
    return StreamingResponse(
        iter([buf]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/download/floor")
def download_floor():
    """Download the floor schedule CSV (preferring DB, falling back to file)."""
    try:
        if _resolve_source(CFG) == "db":
            eng = get_engine(CFG)
            df = pd.read_sql(f"SELECT * FROM {OUTPUT_TABLES['floor_schedule']}", eng)
            return _df_to_csv_response(df, "floor_schedule.csv")
    except Exception:
        pass
    fp = OUTPUTS / "phase5_floor_schedule_updated.csv"
    if fp.exists():
        return FileResponse(fp, media_type="text/csv", filename="floor_schedule.csv")
    raise HTTPException(status_code=404, detail="No floor schedule yet — run pipeline first.")


@app.get("/api/download/dag_edges")
def download_dag_edges():
    """Stream phase3_dag_edges_updated.csv wrapped in a ZIP archive."""
    import io, zipfile, gzip
    candidates = [
        OUTPUTS / "phase3_dag_edges_updated.csv",
        OUTPUTS / "phase3_dag_edges.csv",
        OUTPUTS / "phase3_dag_edges_updated.csv.gz",
        OUTPUTS / "phase3_dag_edges.csv.gz",
    ]
    src = next((p for p in candidates if p.exists()), None)
    if src is None:
        raise HTTPException(status_code=404,
                            detail="No DAG edges file yet - run pipeline first.")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        if src.suffix == ".gz":
            with gzip.open(src, "rb") as gz:
                zf.writestr("phase3_dag_edges.csv", gz.read())
        else:
            zf.write(src, arcname="phase3_dag_edges.csv")
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="phase3_dag_edges.zip"'},
    )


@app.get("/api/download/curing")
def download_curing():
    """Revised curing schedule (Phase 6) as CSV."""
    try:
        if _resolve_source(CFG) == "db":
            eng = get_engine(CFG)
            df = pd.read_sql("SELECT * FROM jkt_curing_schedule_revised", eng)
            return _df_to_csv_response(df, "curing_schedule_revised.csv")
    except Exception:
        pass
    fp = OUTPUTS / "phase6_curing_revision_updated.csv"
    if fp.exists():
        return FileResponse(fp, media_type="text/csv",
                            filename="curing_schedule_revised.csv")
    raise HTTPException(status_code=404,
                        detail="No revised curing schedule yet - run pipeline first.")


@app.get("/api/download/utilization")
def download_utilization():
    try:
        if _resolve_source(CFG) == "db":
            eng = get_engine(CFG)
            df = pd.read_sql(f"SELECT * FROM {OUTPUT_TABLES['machine_utilization']}", eng)
            return _df_to_csv_response(df, "machine_utilization.csv")
    except Exception:
        pass
    fp = OUTPUTS / "phase5_machine_utilization_updated.csv"
    if fp.exists():
        return FileResponse(fp, media_type="text/csv", filename="machine_utilization.csv")
    raise HTTPException(status_code=404, detail="No utilization data yet.")


@app.get("/api/download/summary")
def download_summary():
    fp = OUTPUTS / "phase5_summary_updated.xlsx"
    if fp.exists():
        return FileResponse(
            fp,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            filename="phase5_summary.xlsx",
        )
    raise HTTPException(status_code=404, detail="No summary yet.")


@app.get("/api/health")
def health():
    return {"ok": True, "data_source": _resolve_source(CFG)}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=False)
