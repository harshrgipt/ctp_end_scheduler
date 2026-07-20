# =====================================================================
# JK Tyre Production Scheduler — All-in-One Container
# Includes:
#   - V6_wave scheduler pipeline (phases/)
#   - FastAPI dashboard UI (app/)
#   - DB credentials baked in (no .env required)
# Build:   docker build -t v6wave-scheduler .
# Run UI:  docker run -p 8000:8000 v6wave-scheduler
# Run CLI: docker run --rm v6wave-scheduler python run_pipeline.py
# =====================================================================
FROM python:3.11-slim

# ---- System dependencies ---------------------------------------------------
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        default-libmysqlclient-dev \
        pkg-config \
        ca-certificates \
        tzdata \
    && rm -rf /var/lib/apt/lists/*

# Plant timezone
ENV TZ=Asia/Kolkata
RUN ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone

# ---- Python environment ----------------------------------------------------
ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install -r requirements.txt

# ---- Application -----------------------------------------------------------
COPY phases       /app/phases
COPY app          /app/app
COPY config.yaml  /app/config.yaml
COPY run_pipeline.py /app/run_pipeline.py

# DB-only mode: NO inputs/ is baked in. All masters are read from MySQL
# (jkt_bom, jkt_routing, jkt_plan_in_schedule, jkt_aging_master, jkt_itemType_master,
#  jkt_mpq, jkt_mg_preference, jkt_belt_wire_mapping, jkt_building_cycle_times,
#  jkt_planning_max_aging) and WIP is read from jkt_wip (refreshed at run start by
#  phases/inventory_fetch.py).
RUN mkdir -p /app/outputs /app/outputs2 /app/inputs

# ---- Baked-in defaults (no .env needed) ------------------------------------
# DB credentials and source live in config.yaml; these envs simply enforce DB mode.
ENV JK_DATA_SOURCE=db
ENV PYTHONPATH=/app

# ---- Network ---------------------------------------------------------------
EXPOSE 8000

# ---- Entrypoint ------------------------------------------------------------
# Default: serve the dashboard.
# Override examples:
#   docker run ... v6wave-scheduler python run_pipeline.py
#   docker run ... v6wave-scheduler python phases/db_loader.py
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
