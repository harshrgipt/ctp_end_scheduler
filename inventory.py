"""
================================================================================
INVENTORY CTP  (mixing + stock + GT + carcass)  --  CTP plant version
================================================================================
Same 4-inventory logic as BTP's inventory_all.py but pulling data DIRECTLY from
the CTP MES SQL Server (192.168.230.108 / MESInterface), not from the databricks
bronze API. No DB push -- writes Excel + CSV only. Handles BOTH PCR and TBR
product lines (BTP was PCR-only) by unioning TBMPCRStage1+TBMTBRStage1 for
carcass and TBMPCRStage2+TBMTBRStage2 for green tyres.

RUN:
    python inventory_ctp.py                                       # today, 07:00 IST inventory
    python inventory_ctp.py 2026-06-01                            # as-of a specific date (15-day lookback)
    python inventory_ctp.py --from 2026-05-01 --to 2026-06-01     # explicit window, ends 07:00 of --to
    python inventory_ctp.py --inspect                             # dump MES schema info + exit
    python inventory_ctp.py --dry-run                             # synthetic data (no DB), logic check

Buckets:
    mixing  : MM.O_production               weight - consumed | expired + too_fresh
    stock   : all other extrusion/calender  qty    - consumed | expired only
    gt      : TBM*Stage2 minus cured        (uncured, max 3 days)
    carcass : TBM*Stage1 past 1 day
              minus consumed by Stage2      (max 1 day)

FILL BEFORE FIRST REAL RUN:
    1. Run --inspect and confirm the RAW MES column names below (RAW_COLS).
    2. Confirm consumption table names (CONS_TABLES) and curing table names
       (CURING_TABLES).
    3. Confirm CTP items exist in MySQL jkt_bom + jkt_aging_master; if masters
       are plant-specific, adjust BOM_SKU_TABLE / AGING_TABLE.
================================================================================
"""
import os, sys, io, time, argparse
from pathlib import Path
from datetime import datetime, timedelta

import pandas as pd

# --- optional imports: DB drivers ---
# pyodbc (SQL Server) and MySQL driver are only needed for real runs; --dry-run
# skips them so we can validate the calc logic anywhere.
try:
    import pyodbc
    HAVE_PYODBC = True
except Exception as _e:
    pyodbc = None
    HAVE_PYODBC = False

try:
    from sqlalchemy import create_engine, text
    HAVE_SQLALCHEMY = True
except Exception:
    HAVE_SQLALCHEMY = False


# ============================================================================
# CONFIG
# ============================================================================
HERE = Path(__file__).resolve().parent

# --- MES SQL Server (CTP source of truth for production + consumption) ---
MES_CONFIG = {
    "server": "192.168.230.108",
    "port": 1433,
    "database": "MESInterface",
    "username": "Algo",
    "password": "Algo@2025",
    "driver": "{ODBC Driver 17 for SQL Server}",
    "trust_server_certificate": "yes",
}

# --- MySQL (masters: BOM + aging). Same as BTP. ---
MYSQL_URL = "mysql+pymysql://root:Dev112233@35.208.174.2/jkplanningV1"
BOM_SKU_TABLE = "jkt_bom"          # child, child_description (item_type), child_Unit
AGING_TABLE   = "jkt_aging_master" # ItemCode, MaxAging, MinAging, MaxAgingUnit, MinAgingUnit

# --- lookback + expiry windows (same as BTP) ---
FETCH_LOOKBACK_DAYS   = 15
CARCASS_LOOKBACK_DAYS = 1
CURING_LOOKBACK_DAYS  = 3
GT_MAX_AGE_DAYS       = 3
CARCASS_MAX_AGE_DAYS  = 1
UNIT_TO_HOURS = {"Hours": 1, "Days": 24, "Min": 1/60, "Month": 24 * 30}

# --- bucket routing by (lowercased) source_machine ---
MM_SM       = "mm"
GT_SMS      = {"tbmpcrstage2", "tbmtbrstage2"}
CARCASS_SMS = {"tbmpcrstage1", "tbmtbrstage1"}
CONSUMED_BY = GT_SMS   # a carcass is "used" once Stage2 consumes it

# ============================================================================
# TABLE INVENTORY (from the CTP MES export script)
# ============================================================================
# schema, table, ts_col, order_col.  Verbatim from export_mes_data_py.py.
PROD_TABLES = [
    ("AC",              "O_production",           "dtandTime", "iD"),
    ("BeadPCR",         "O_Production",           "SyncTime",  "TableID"),
    ("BeltEdgeFiller",  "O_Production",           "SyncTime",  "TableID"),
    ("BeltPCR",         "O_Production",           "SyncTime",  "TableID"),
    ("BeltTBR",         "O_Production",           "SyncTime",  "TableID"),
    ("BESTRYAPEX",      "O_Production",           "SyncTime",  "TableID"),
    ("BIASPCR",         "O_Production",           "SyncTime",  "TableID"),
    ("BODYPLYPCR",      "O_Production",           "SyncTime",  "TableID"),
    ("ChafferPCR",      "O_Production",           "SyncTime",  "TableID"),
    ("ChafferTBR",      "O_Production",           "SyncTime",  "TableID"),
    ("Doubling",        "O_Production",           "SyncTime",  "TableID"),
    ("Duplex",          "O_Production",           "SyncTime",  "TableID"),
    ("EBR",             "O_Production",           "SyncTime",  "TableID"),
    ("EdgeGum",         "O_Production",           "SyncTime",  "TableID"),
    ("Fisher",          "O_Production",           "SyncTime",  "TableID"),
    ("FOURROLL",        "O_Production",           "SyncTime",  "TableID"),
    ("MM",              "O_production",           "dtandTime", "iD"),
    # ("MM",              "O_productionM",          "dtandTime", "iD"),  # manual entries; add if needed
    ("Quadraplex",      "O_Production",           "SyncTime",  "TableID"),
    ("QuintoplexPCR",   "O_Production",           "SyncTime",  "TableID"),
    # RM = raw material additions -- not a WIP bucket, skip for inventory
    # ("RM",              "O_ProductionAddManual",  "dtandTime", "iD"),
    # ("RM",              "O_ProductionUpdate",     "dtandTime", "iD"),
    ("SuperAssembly",   "O_Production",           "SyncTime",  "TableID"),
    ("TBMPCRStage1",    "O_production",           "dtandTime", "iD"),
    ("TBMPCRStage2",    "O_production",           "dtandTime", "iD"),
    ("TBMTBRStage1",    "O_production",           "dtandTime", "iD"),
    ("TBMTBRStage2",    "O_production",           "dtandTime", "iD"),
    ("TBRBODYPLY",      "O_Production",           "SyncTime",  "TableID"),
    ("TBRIL",           "O_Production",           "SyncTime",  "TableID"),
    ("TDA",             "O_Production",           "SyncTime",  "TableID"),
    ("TRIPLEX",         "O_Production",           "SyncTime",  "TableID"),
]

# ---- Consumption tables (TO CONFIRM via --inspect) ----
# MES convention: for each producing schema, there's usually an
# I_productionConsumption sibling table.  Column names typically:
#   consumptionProductionID  -> the LOT being consumed (parent production_id)
#   consumedQuantity         -> qty consumed
#   dtandTime / SyncTime     -> event time
# BTP used this same convention on the mm schema.
# CONFIRMED consumption tables in MESInterface (all I_ProductionConsumption).
# consumptionProductionID = the LOT/carcass being consumed; used to net WIP.
CONS_TABLES = [
    ("AC",           "I_ProductionConsumption", "dtandTime", "iD"),
    ("MM",           "I_ProductionConsumption", "dtandTime", "iD"),
    ("TBMPCRStage1", "I_ProductionConsumption", "dtandTime", "iD"),
    ("TBMPCRStage2", "I_ProductionConsumption", "dtandTime", "iD"),
    ("TBMTBRStage1", "I_ProductionConsumption", "dtandTime", "iD"),
    ("TBMTBRStage2", "I_ProductionConsumption", "dtandTime", "iD"),
]

# ---- Curing tables ----
# CONFIRMED: curing lives in a SEPARATE database (SMARTMIS), not MESInterface.
# Each row is a cured green tyre: gtbarCode (the GT barcode) + dtandTime (cure time).
CURING_DB = "SMARTMIS"
CURING_TABLES = [
    ("dbo", "curingpcr", "dtandTime", "iD"),
    ("dbo", "curingtbr", "dtandTime", "iD"),
]

# ============================================================================
# RAW MES COLUMN MAP  (raw column name in MES  ->  bronze-standard name)
# ============================================================================
# Bronze-standard column names the calc logic expects:
#   production_id, event_time, item_code, item_name, weight, quantity, machine_code
# Defaults reflect the most common MES tyre/rubber layout.  Override PER SCHEMA
# in RAW_COLS_OVERRIDES if a table uses different names -- --inspect prints
# actual columns for every table so you know what to fix.
# CONFIRMED against the live MES (2026-07): dtandTime schemas (MM, TBM stages, AC)
# use these lowercase-ish columns.
RAW_COLS_DEFAULT = {
    "production_id": "productionID",     # the lot/GT barcode
    "event_time":    "dtandTime",
    "item_code":     "itemCode",
    "item_name":     "ItemName",
    "weight":        "batchWeight",      # KG (MM mixing)
    "quantity":      "quantity",         # NOS / M
    "machine_code":  "machineCode",
}
# SyncTime schemas (BeltPCR, Duplex, Triplex, Quadraplex, ... the intermediate
# 'stock' lines) use PascalCase columns and SyncTime as the event timestamp.
SYNC_SCHEMA_OVERRIDE = {
    "production_id": "ProductionID",
    "event_time":    "SyncTime",
    "item_code":     "ItemCode",
    "item_name":     "ItemName",
    "quantity":      "TotalQuantity",
    "machine_code":  "MachineCode",
}

RAW_COLS_OVERRIDES = {
    # "MM.O_production":        {"production_id": "BatchNo"},
    # "TBMPCRStage2.O_production": {"production_id": "GreenBarcode"},
    # ...fill after inspection
}

# Raw consumption column names (BTP-style)
RAW_CONS_COLS_DEFAULT = {
    "consumption_production_id": "consumptionProductionID",
    "consumption_quantity":      "consumedQuantity",
    "event_time":                "dtandTime",
}
RAW_CONS_COLS_OVERRIDES = {
    # per-schema overrides if any table diverges
}

RAW_CURING_COLS_DEFAULT = {
    "barcode":    "gtbarCode",
    "event_time": "dtandTime",
}
RAW_CURING_COLS_OVERRIDES = {}


# --- output paths ---
OUTPUT_XLSX     = HERE / "inventory_ctp_all.xlsx"        # per-bucket sheets
COMBINED_XLSX   = HERE / "inventory_ctp_combined.xlsx"    # single combined table
COMBINED_CSV    = HERE / "inventory_ctp_combined.csv"     # same, as CSV (matches BTP download.csv layout)
EXCEPTION_REPORT = HERE / "exception_report_ctp.csv"
INSPECT_REPORT  = HERE / "ctp_mes_schema_inspection.csv"


# ============================================================================
# SQL SERVER FETCH LAYER
# ============================================================================
def _q(name: str) -> str:
    return "[" + str(name).replace("]", "]]") + "]"


def _pick_sql_driver():
    """Return the best installed SQL Server ODBC driver, preferring the modern
    Microsoft drivers (18/17) and falling back to the legacy 'SQL Server' driver.
    Falls back to the configured driver string if none are detected."""
    try:
        avail = [d for d in pyodbc.drivers()]
    except Exception:
        avail = []
    for pref in ("ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server",
                 "SQL Server Native Client 11.0", "SQL Server"):
        if pref in avail:
            return "{" + pref + "}"
    return MES_CONFIG["driver"]


def mes_connect():
    if not HAVE_PYODBC:
        raise RuntimeError("pyodbc not installed. Run: pip install pyodbc")
    c = MES_CONFIG
    driver = _pick_sql_driver()
    print(f"  [db] using ODBC driver: {driver}")
    conn_str = (
        f"DRIVER={driver};SERVER={c['server']},{c['port']};DATABASE={c['database']};"
        f"UID={c['username']};PWD={c['password']};TrustServerCertificate={c['trust_server_certificate']};"
    )
    return pyodbc.connect(conn_str, timeout=30)


def mes_connect_db(database):
    """Connect to a specific database on the same MES server (e.g. SMARTMIS for curing)."""
    c = MES_CONFIG
    driver = _pick_sql_driver()
    conn_str = (
        f"DRIVER={driver};SERVER={c['server']},{c['port']};DATABASE={database};"
        f"UID={c['username']};PWD={c['password']};TrustServerCertificate={c['trust_server_certificate']};"
    )
    return pyodbc.connect(conn_str, timeout=30)


def fetch_mes_table(cnxn, schema, table, ts_col, start_dt, end_dt, db=None):
    """Read [schema].[table] filtered on ts_col between [start, end) into a DataFrame."""
    full = f"{_q(db or MES_CONFIG['database'])}.{_q(schema)}.{_q(table)}"
    sql = (
        f"SELECT * FROM {full} WITH (NOLOCK) "
        f"WHERE {_q(ts_col)} >= ? AND {_q(ts_col)} < ?"
    )
    cur = cnxn.cursor()
    cur.execute(sql, start_dt.strftime("%Y-%m-%dT%H:%M:%S"),
                     end_dt.strftime("%Y-%m-%dT%H:%M:%S"))
    cols = [d[0] for d in cur.description]
    rows = cur.fetchall()
    return pd.DataFrame([list(r) for r in rows], columns=cols)


# ============================================================================
# NORMALIZATION  (raw MES cols -> bronze-standard cols)
# ============================================================================
def _norm_prod(df, schema, table):
    """Rename raw MES columns to bronze-standard and tag with lowercase source_machine."""
    if df is None or df.empty:
        return pd.DataFrame()

    key = f"{schema}.{table}"
    is_sync = any(t[0] == schema and t[1] == table and t[2] == "SyncTime" for t in PROD_TABLES)
    cmap = dict(RAW_COLS_DEFAULT)
    if is_sync:
        cmap.update(SYNC_SCHEMA_OVERRIDE)
    cmap.update(RAW_COLS_OVERRIDES.get(key, {}))

    # Build the rename dict only for columns that actually exist in the frame.
    rename = {}
    for logical, raw in cmap.items():
        if raw in df.columns:
            rename[raw] = logical
    out = df.rename(columns=rename).copy()

    # source_machine = lowercase schema name (BTP-compatible for filter logic)
    out["source_machine"] = schema.lower()

    # Add any missing standard columns as NA so downstream never KeyErrors
    for c in ("production_id", "event_time", "item_code", "item_name",
              "weight", "quantity", "machine_code"):
        if c not in out.columns:
            out[c] = pd.NA

    # Ensure production_id is a stripped string. Some MES rows carry embedded ASCII
    # control chars (e.g. \x14\x14 prefixes on mixing barcodes/item codes) — strip them
    # HERE so downstream item-type/aging/consumption joins match and the Excel save
    # never chokes.
    _CTRL = r"[\x00-\x1f]"
    out["production_id"] = (out["production_id"].astype(str)
                            .str.replace(_CTRL, "", regex=True).str.strip())
    for _c in ("item_code", "item_name"):
        if _c in out.columns:
            out[_c] = out[_c].astype(str).str.replace(_CTRL, "", regex=True).str.strip()
    out["event_time"] = pd.to_datetime(out["event_time"], errors="coerce")
    return out


def _norm_cons(df, schema, table):
    if df is None or df.empty:
        return pd.DataFrame()
    key = f"{schema}.{table}"
    cmap = dict(RAW_CONS_COLS_DEFAULT)
    cmap.update(RAW_CONS_COLS_OVERRIDES.get(key, {}))
    rename = {raw: logical for logical, raw in cmap.items() if raw in df.columns}
    out = df.rename(columns=rename).copy()
    out["source_machine"] = schema.lower()
    for c in ("consumption_production_id", "consumption_quantity", "event_time"):
        if c not in out.columns:
            out[c] = pd.NA
    out["consumption_production_id"] = (out["consumption_production_id"].astype(str)
                                        .str.replace(r"[\x00-\x1f]", "", regex=True).str.strip())
    return out


def _norm_curing(df, schema, table):
    if df is None or df.empty:
        return pd.DataFrame()
    key = f"{schema}.{table}"
    cmap = dict(RAW_CURING_COLS_DEFAULT)
    cmap.update(RAW_CURING_COLS_OVERRIDES.get(key, {}))
    rename = {raw: logical for logical, raw in cmap.items() if raw in df.columns}
    out = df.rename(columns=rename).copy()
    if "barcode" not in out.columns:
        out["barcode"] = pd.NA
    out["barcode"] = out["barcode"].astype(str).str.replace(r"[\x00-\x1f]", "", regex=True).str.strip()
    return out


# ============================================================================
# BULK FETCH  (union all schemas into bronze-shaped frames)
# ============================================================================
def fetch_all_production(cnxn, start_dt, end_dt):
    frames = []
    for schema, table, ts_col, _ in PROD_TABLES:
        try:
            print(f"[{schema}.{table}] pulling...", end=" ")
            raw = fetch_mes_table(cnxn, schema, table, ts_col, start_dt, end_dt)
            n_raw = len(raw)
            std = _norm_prod(raw, schema, table)
            print(f"{n_raw} rows -> {len(std)} normalized")
            if len(std):
                frames.append(std)
        except Exception as e:
            print(f"FAILED: {e}")
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True).drop_duplicates()


def fetch_all_consumption(cnxn, start_dt, end_dt):
    frames = []
    for schema, table, ts_col, _ in CONS_TABLES:
        try:
            print(f"[{schema}.{table}] pulling...", end=" ")
            raw = fetch_mes_table(cnxn, schema, table, ts_col, start_dt, end_dt)
            n_raw = len(raw)
            std = _norm_cons(raw, schema, table)
            print(f"{n_raw} rows -> {len(std)} normalized")
            if len(std):
                frames.append(std)
        except Exception as e:
            print(f"FAILED: {e}")
    if not frames:
        return pd.DataFrame(columns=["consumption_production_id", "consumption_quantity",
                                     "event_time", "source_machine"])
    return pd.concat(frames, ignore_index=True).drop_duplicates()


def fetch_all_curing(cnxn, start_dt, end_dt):
    frames = []
    # Curing is in a SEPARATE database (SMARTMIS) -> open a dedicated connection.
    try:
        ccxn = mes_connect_db(CURING_DB)
    except Exception as e:
        print(f"[curing] cannot connect to {CURING_DB}: {e}")
        return pd.DataFrame(columns=["barcode"])
    for schema, table, ts_col, _ in CURING_TABLES:
        try:
            print(f"[{CURING_DB}.{schema}.{table}] pulling curing...", end=" ")
            raw = fetch_mes_table(ccxn, schema, table, ts_col, start_dt, end_dt, db=CURING_DB)
            n_raw = len(raw)
            std = _norm_curing(raw, schema, table)
            print(f"{n_raw} rows -> {len(std)} normalized")
            if len(std):
                frames.append(std)
        except Exception as e:
            print(f"FAILED: {e}")
    if not frames:
        return pd.DataFrame(columns=["barcode"])
    return pd.concat(frames, ignore_index=True).drop_duplicates()


# ============================================================================
# MYSQL MASTERS
# ============================================================================
def fetch_mysql(table):
    if not HAVE_SQLALCHEMY:
        raise RuntimeError("sqlalchemy not installed. Run: pip install sqlalchemy pymysql")
    print(f"[mysql:{table}] reading...", end=" ")
    eng = create_engine(MYSQL_URL, pool_pre_ping=True)
    df = pd.read_sql(f"SELECT * FROM {table}", eng)
    print(f"{len(df)} rows")
    return df


# ============================================================================
# CALCULATION LAYER  (identical to BTP -- lifted verbatim so behaviour matches)
# ============================================================================
def _consumption_by_lot(ipc):
    if ipc is None or not len(ipc):
        return pd.DataFrame(columns=["consumption_production_id", "consumption_quantity"])
    ipc = ipc.copy()
    ipc["consumption_production_id"] = ipc["consumption_production_id"].astype(str).str.strip()
    ipc["consumption_quantity"] = pd.to_numeric(ipc["consumption_quantity"], errors="coerce").fillna(0)
    return ipc.groupby("consumption_production_id", as_index=False)["consumption_quantity"].sum()


def _attach_aging(inv, aging, as_of, with_too_fresh, key_col="itemcode"):
    if aging is None or not len(aging):
        inv = inv.copy()
        for c in ("MaxAging", "MaxAgingUnit", "MinAging", "MinAgingUnit"):
            inv[c] = pd.NA
        inv["expired"] = False
        if with_too_fresh:
            inv["too_fresh"] = False
        return inv
    inv = inv.merge(
        aging[["ItemCode", "MaxAging", "MaxAgingUnit", "MinAging", "MinAgingUnit"]],
        left_on=key_col, right_on="ItemCode", how="left",
    )
    inv["produced_time"] = pd.to_datetime(inv["produced_time"], errors="coerce")
    max_h = inv["MaxAging"] * inv["MaxAgingUnit"].map(UNIT_TO_HOURS)
    expiry = inv["produced_time"] + pd.to_timedelta(max_h, unit="h")
    inv["expired"] = expiry.notna() & (expiry < as_of)
    if with_too_fresh:
        min_h = inv["MinAging"] * inv["MinAgingUnit"].map(UNIT_TO_HOURS)
        maturity = inv["produced_time"] + pd.to_timedelta(min_h, unit="h")
        inv["too_fresh"] = maturity.notna() & (maturity > as_of)
    return inv.drop(columns=[c for c in ["ItemCode"] if c in inv.columns])


def _attach_item_type_unit(df, item_type_map, unit_by_item, type_col=None, code_map=None):
    df = df.copy()
    key = df["itemcode"].astype(str).str.strip()
    if code_map is not None:
        df["material_code_o"] = key.map(code_map)
        type_key = df["material_code_o"].astype(str)
    elif type_col is not None:
        type_key = df[type_col].astype(str)
    else:
        type_key = key
    df["item_type"] = type_key.map(item_type_map)
    df["unit"] = type_key.map(unit_by_item).replace("MM", "M")
    return df


def mixing_inventory(o_prod, ipc, aging, as_of):
    lots = o_prod[o_prod["source_machine"].astype(str).str.lower() == MM_SM].copy()
    if not len(lots):
        return pd.DataFrame()

    cons = _consumption_by_lot(ipc)
    merged = lots.merge(cons, left_on="production_id",
                        right_on="consumption_production_id", how="left") \
                 .fillna({"consumption_quantity": 0})
    merged["weight"] = pd.to_numeric(merged["weight"], errors="coerce")
    # MM's batchWeight column is unpopulated in the live MES — the KG batch weight is
    # carried in `quantity` instead. Fall back to it so mixing WIP isn't dropped to zero.
    if merged["weight"].isna().all() and "quantity" in merged.columns:
        merged["weight"] = pd.to_numeric(merged["quantity"], errors="coerce")
    merged = merged[merged["consumption_quantity"] <= merged["weight"]].copy()
    merged["inventory"] = merged["weight"] - merged["consumption_quantity"]

    inv = merged[["production_id", "item_code", "event_time", "inventory"]].rename(
        columns={"item_code": "itemcode", "event_time": "produced_time"})
    return _attach_aging(inv, aging, as_of, with_too_fresh=True)


def stock_inventory(o_prod, ipc, aging, as_of, plc_to_matcode):
    sm = o_prod["source_machine"].astype(str).str.lower()
    excluded = {MM_SM} | GT_SMS | CARCASS_SMS
    lots = o_prod[~sm.isin(excluded)].copy()
    if not len(lots):
        return pd.DataFrame()

    cons = _consumption_by_lot(ipc)
    merged = lots.merge(cons, left_on="production_id",
                        right_on="consumption_production_id", how="left") \
                 .fillna({"consumption_quantity": 0})
    merged["quantity"] = pd.to_numeric(merged["quantity"], errors="coerce")
    merged = merged[merged["consumption_quantity"] <= merged["quantity"]].copy()
    merged["inventory"] = merged["quantity"] - merged["consumption_quantity"]

    inv = merged[["production_id", "item_code", "event_time", "inventory"]].rename(
        columns={"item_code": "itemcode", "event_time": "produced_time"})
    # Cast to str so the aging merge never mixes float64 (all-NaN when unmapped) with
    # the str ItemCode key (that dtype clash was the 'stock calc failed' error).
    inv["material_code_o"] = (inv["itemcode"].astype(str).str.strip()
                              .map(plc_to_matcode or {}).astype(str))
    return _attach_aging(inv, aging, as_of, with_too_fresh=False, key_col="material_code_o")


def gt_inventory(o_prod, curing_df, as_of):
    gt = o_prod[o_prod["source_machine"].astype(str).str.lower().isin(GT_SMS)].copy()
    if not len(gt):
        return pd.DataFrame()
    # barcode = trailing digit run of production_id (matches BTP GT logic)
    gt["barcode"] = gt["production_id"].astype(str).str.extract(r"(\d+)$")[0]
    gt = gt[gt["barcode"].notna()]

    gt["event_time"] = pd.to_datetime(gt["event_time"], errors="coerce")
    gt = gt[gt["event_time"] >= (as_of - pd.Timedelta(days=GT_MAX_AGE_DAYS))]

    cured = set(curing_df["barcode"].dropna().astype(str)) if len(curing_df) and "barcode" in curing_df.columns else set()
    not_cured = gt[~gt["barcode"].isin(cured)].copy()

    out = not_cured[["production_id", "event_time", "item_name", "item_code",
                     "machine_code", "barcode"]].rename(columns={
        "event_time": "produced_time", "item_name": "sizeCode", "item_code": "itemcode",
    }).reset_index(drop=True)

    out["produced_time"] = pd.to_datetime(out["produced_time"], errors="coerce")
    expiry = out["produced_time"] + pd.Timedelta(days=GT_MAX_AGE_DAYS)
    out["expired"] = expiry.notna() & (expiry < as_of)
    out["inventory"] = 1
    out["MaxAging"] = GT_MAX_AGE_DAYS
    out["MaxAgingUnit"] = "Days"
    out["MinAging"] = pd.NA
    out["MinAgingUnit"] = pd.NA
    return out


def carcass_inventory(o_prod, ipc, as_of, lookback_days=CARCASS_LOOKBACK_DAYS):
    car = o_prod[o_prod["source_machine"].astype(str).str.lower().isin(CARCASS_SMS)].copy()
    if not len(car):
        return pd.DataFrame()
    car["event_time"] = pd.to_datetime(car["event_time"], errors="coerce")
    if car["event_time"].notna().any():
        cutoff = car["event_time"].max() - pd.Timedelta(days=lookback_days)
        car = car[car["event_time"] >= cutoff]
    car["production_id"] = car["production_id"].astype(str).str.strip()

    if ipc is not None and len(ipc) and "source_machine" in ipc.columns:
        consumed = ipc[ipc["source_machine"].astype(str).str.lower().isin(CONSUMED_BY)]
        discard = set(consumed["consumption_production_id"].dropna().astype(str).str.strip())
    else:
        discard = set()

    not_used = car[~car["production_id"].isin(discard)].copy()

    out = not_used[["production_id", "event_time", "item_name", "item_code",
                    "machine_code"]].rename(columns={
        "event_time": "produced_time", "item_name": "sizeCode", "item_code": "itemcode",
    }).reset_index(drop=True)

    out["produced_time"] = pd.to_datetime(out["produced_time"], errors="coerce")
    expiry = out["produced_time"] + pd.Timedelta(days=CARCASS_MAX_AGE_DAYS)
    out["expired"] = expiry.notna() & (expiry < as_of)
    out["inventory"] = 1
    out["MaxAging"] = CARCASS_MAX_AGE_DAYS
    out["MaxAgingUnit"] = "Days"
    out["MinAging"] = pd.NA
    out["MinAgingUnit"] = pd.NA
    return out


# ============================================================================
# INSPECT MODE  (dump MES schema info without running pipeline)
# ============================================================================
def inspect_mes():
    print("=" * 70)
    print("CTP MES SCHEMA INSPECTION")
    print("=" * 70)
    cnxn = mes_connect()
    cur = cnxn.cursor()

    # 1) list of all schemas
    schemas = [r[0] for r in cur.execute(
        "SELECT DISTINCT s.name FROM sys.schemas s JOIN sys.tables t ON t.schema_id=s.schema_id "
        "WHERE s.name NOT IN ('sys','INFORMATION_SCHEMA','dbo','db_owner','db_accessadmin',"
        "'db_securityadmin','db_ddladmin','db_backupoperator','db_datareader','db_datawriter',"
        "'db_denydatareader','db_denydatawriter','guest') ORDER BY s.name"
    ).fetchall()]
    print(f"\nSchemas ({len(schemas)}): {', '.join(schemas)}")

    # 2) find all consumption + curing tables anywhere in the DB
    print("\nConsumption / Curing tables anywhere in DB:")
    for row in cur.execute(
        "SELECT s.name, t.name FROM sys.tables t JOIN sys.schemas s ON t.schema_id=s.schema_id "
        "WHERE t.name LIKE 'I[_]%' OR t.name LIKE '%Consumption%' OR t.name LIKE '%Curing%' "
        "OR s.name LIKE '%Curing%' ORDER BY s.name, t.name"
    ).fetchall():
        print(f"   {row[0]}.{row[1]}")

    # 3) columns + sample per production table
    rows = []
    for schema, table, ts_col, order_col in PROD_TABLES + CONS_TABLES + CURING_TABLES:
        full = f"{_q(MES_CONFIG['database'])}.{_q(schema)}.{_q(table)}"
        try:
            cur.execute(f"SELECT TOP 1 * FROM {full} WITH (NOLOCK)")
            cols = [d[0] for d in cur.description]
            rows.append({"schema": schema, "table": table, "columns": ", ".join(cols)})
            print(f"\n[{schema}.{table}]  ({len(cols)} cols)")
            print("   columns :", ", ".join(cols))
        except Exception as e:
            rows.append({"schema": schema, "table": table, "columns": f"ERROR: {e}"})
            print(f"\n[{schema}.{table}]  ERROR: {e}")

    pd.DataFrame(rows).to_csv(INSPECT_REPORT, index=False)
    print(f"\nSaved -> {INSPECT_REPORT}")


# ============================================================================
# SYNTHETIC DATA  (--dry-run: prove logic works without any DB)
# ============================================================================
def synthetic_bronze(as_of):
    """Build a plausible bronze-shaped dataset covering every bucket.
    Rows are hand-picked so the expected inventory is known -> assertions can check it."""
    T = as_of  # shorthand

    # ---- o_production ----
    o_rows = [
        # -- MIXING (source_machine=mm) --
        # M1: produced 260h ago, weight 300kg, aging maxage 360h => still valid
        {"source_machine": "mm", "production_id": "BB_MM_001", "event_time": T - timedelta(hours=260),
         "item_code": "MT6580", "item_name": None, "weight": 300.0, "quantity": None, "machine_code": "BB1"},
        # M2: produced 400h ago (>maxage 360h) => expired, should be dropped
        {"source_machine": "mm", "production_id": "BB_MM_002", "event_time": T - timedelta(hours=400),
         "item_code": "MT6580", "item_name": None, "weight": 300.0, "quantity": None, "machine_code": "BB1"},
        # M3: produced 260h ago, weight 200; consumed 50 (bronze) + 60 (mm) = 110 -> inv 90
        {"source_machine": "mm", "production_id": "BB_MM_003", "event_time": T - timedelta(hours=260),
         "item_code": "MT6580", "item_name": None, "weight": 200.0, "quantity": None, "machine_code": "BB1"},

        # -- STOCK (source_machine=duplex etc.) --
        # S1: qty 100, consumed 40 -> inv 60. item PLC_A maps to MC_A (aging maxage 240h)
        {"source_machine": "duplex", "production_id": "DUP_001", "event_time": T - timedelta(hours=120),
         "item_code": "PLC_A", "item_name": "SideWall_A", "weight": None, "quantity": 100.0, "machine_code": "DUP1"},
        # S2: qty 50, no consumption -> inv 50, but produced 300h ago (>240h maxage) => expired
        {"source_machine": "duplex", "production_id": "DUP_002", "event_time": T - timedelta(hours=300),
         "item_code": "PLC_A", "item_name": "SideWall_A", "weight": None, "quantity": 50.0, "machine_code": "DUP1"},
        # S3: qty 20, no consumption, still valid
        {"source_machine": "triplex", "production_id": "TRIP_001", "event_time": T - timedelta(hours=10),
         "item_code": "PLC_A", "item_name": "SideWall_A", "weight": None, "quantity": 20.0, "machine_code": "TRIP1"},

        # -- GT (PCR stage2) --
        # G1: 1 day ago; not cured -> keep
        {"source_machine": "tbmpcrstage2", "production_id": "S2_PCR_1000001", "event_time": T - timedelta(days=1),
         "item_code": "GT_PCR_X", "item_name": "GT19565R15", "weight": None, "quantity": 1.0, "machine_code": "S2P1"},
        # G2: 2 days ago; barcode 1000002 -> WILL be found in curing -> drop
        {"source_machine": "tbmpcrstage2", "production_id": "S2_PCR_1000002", "event_time": T - timedelta(days=2),
         "item_code": "GT_PCR_X", "item_name": "GT19565R15", "weight": None, "quantity": 1.0, "machine_code": "S2P1"},

        # -- GT (TBR stage2) --
        # G3: 12 hours ago; not cured
        {"source_machine": "tbmtbrstage2", "production_id": "S2_TBR_2000001", "event_time": T - timedelta(hours=12),
         "item_code": "GT_TBR_Y", "item_name": "GT11R225", "weight": None, "quantity": 1.0, "machine_code": "S2T1"},
        # G4: 4 days ago (>3 day max) => expired -> drop
        {"source_machine": "tbmtbrstage2", "production_id": "S2_TBR_2000002", "event_time": T - timedelta(days=4),
         "item_code": "GT_TBR_Y", "item_name": "GT11R225", "weight": None, "quantity": 1.0, "machine_code": "S2T1"},

        # -- Carcass (PCR stage1) --
        # C1: 6 hours ago, not consumed -> keep
        {"source_machine": "tbmpcrstage1", "production_id": "S1_PCR_3000001", "event_time": T - timedelta(hours=6),
         "item_code": "CAR_PCR_A", "item_name": "CAR19565", "weight": None, "quantity": 1.0, "machine_code": "S1P1"},
        # C2: 6 hours ago, consumed by stage2 -> drop
        {"source_machine": "tbmpcrstage1", "production_id": "S1_PCR_3000002", "event_time": T - timedelta(hours=6),
         "item_code": "CAR_PCR_A", "item_name": "CAR19565", "weight": None, "quantity": 1.0, "machine_code": "S1P1"},

        # -- Carcass (TBR stage1) --
        # C3: 20 hours ago, not consumed -> keep
        {"source_machine": "tbmtbrstage1", "production_id": "S1_TBR_4000001", "event_time": T - timedelta(hours=20),
         "item_code": "CAR_TBR_B", "item_name": "CAR11R225", "weight": None, "quantity": 1.0, "machine_code": "S1T1"},
    ]
    o_prod = pd.DataFrame(o_rows)

    # ---- consumption ----
    ipc_rows = [
        # BB_MM_003 consumed 50 + 60 = 110 (split across bronze + mm) 
        {"source_machine": "duplex", "consumption_production_id": "BB_MM_003", "consumption_quantity": 50.0, "event_time": T - timedelta(hours=100)},
        {"source_machine": "mm",     "consumption_production_id": "BB_MM_003", "consumption_quantity": 60.0, "event_time": T - timedelta(hours=90)},
        # DUP_001 consumed 40
        {"source_machine": "triplex", "consumption_production_id": "DUP_001", "consumption_quantity": 40.0, "event_time": T - timedelta(hours=50)},
        # PCR Stage2 consumes S1_PCR_3000002 (a carcass)
        {"source_machine": "tbmpcrstage2", "consumption_production_id": "S1_PCR_3000002", "consumption_quantity": 1.0, "event_time": T - timedelta(hours=1)},
    ]
    ipc = pd.DataFrame(ipc_rows)

    # ---- curing (both PCR and TBR contribute) ----
    curing_df = pd.DataFrame([{"barcode": "1000002"}])   # cures G2

    # ---- masters ----
    aging = pd.DataFrame([
        {"ItemCode": "MT6580",  "MaxAging": 360, "MaxAgingUnit": "Hours", "MinAging": 3,  "MinAgingUnit": "Hours"},
        {"ItemCode": "MC_A",    "MaxAging": 240, "MaxAgingUnit": "Hours", "MinAging": 1,  "MinAgingUnit": "Hours"},
    ])
    sku = pd.DataFrame([
        {"child": "MT6580", "child_description": "MASTER COMPOUND", "child_Unit": "KG"},
        {"child": "MC_A",   "child_description": "SideWall",        "child_Unit": "NOS"},
        {"child": "MC_GT_PCR", "child_description": "Green Tyres",  "child_Unit": "NOS"},
        {"child": "MC_GT_TBR", "child_description": "Green Tyres",  "child_Unit": "NOS"},
        {"child": "MC_CAR_PCR","child_description": "Carcass",      "child_Unit": "NOS"},
        {"child": "MC_CAR_TBR","child_description": "Carcass",      "child_Unit": "NOS"},
    ])
    bom = pd.DataFrame([
        {"PLCBOMName": "PLC_A", "FormulaCode": None, "MaterialCode_O": "MC_A", "MaterialCodeGroup_IN": "MC_A", "Revision": 1, "Length": None},
        {"PLCBOMName": None, "FormulaCode": "GT_PCR_X", "MaterialCode_O": "MC_GT_PCR", "MaterialCodeGroup_IN": None, "Revision": 1, "Length": None},
        {"PLCBOMName": None, "FormulaCode": "GT_TBR_Y", "MaterialCode_O": "MC_GT_TBR", "MaterialCodeGroup_IN": None, "Revision": 1, "Length": None},
        {"PLCBOMName": None, "FormulaCode": "CAR_PCR_A", "MaterialCode_O": "MC_CAR_PCR", "MaterialCodeGroup_IN": None, "Revision": 1, "Length": None},
        {"PLCBOMName": None, "FormulaCode": "CAR_TBR_B", "MaterialCode_O": "MC_CAR_TBR", "MaterialCodeGroup_IN": None, "Revision": 1, "Length": None},
    ])
    return o_prod, ipc, curing_df, aging, sku, bom


# ============================================================================
# MAIN PIPELINE
# ============================================================================
def build_lookups(sku, bom_raw):
    item_type_map, unit_by_item = {}, {}
    if len(sku):
        sk = sku.drop_duplicates("child", keep="first")
        c = sk["child"].astype(str).str.strip()
        item_type_map = dict(zip(c, sk["child_description"]))
        unit_by_item  = dict(zip(c, sk["child_Unit"]))

    plc_to_matcode, formula_to_matcode, len_m_by_code = {}, {}, {}
    if len(bom_raw):
        bp = bom_raw.dropna(subset=["PLCBOMName"]).sort_values("Revision").drop_duplicates("PLCBOMName", keep="last")
        plc_to_matcode = dict(zip(bp["PLCBOMName"].astype(str).str.strip(),
                                  bp["MaterialCode_O"].astype(str).str.strip()))
        bf = bom_raw.dropna(subset=["FormulaCode"]).sort_values("Revision").drop_duplicates("FormulaCode", keep="last")
        formula_to_matcode = dict(zip(bf["FormulaCode"].astype(str).str.strip(),
                                      bf["MaterialCode_O"].astype(str).str.strip()))
        bl = bom_raw.dropna(subset=["Length"])
        if len(bl):
            len_m_by_code = (bl.groupby(bl["MaterialCodeGroup_IN"].astype(str).str.strip())["Length"].mean() / 1000.0).to_dict()
    return item_type_map, unit_by_item, plc_to_matcode, formula_to_matcode, len_m_by_code


def get_inventory(as_of=None, dry_run=False, from_dt=None, to_dt=None):
    """
    If from_dt + to_dt are given, that explicit window is used.
    Otherwise: window = [as_of - 15d, as_of + 7h].
    to_dt is treated as the cutoff (end_dt); as_of is set to (to_dt - 7h) for reporting.
    """
    if from_dt is not None and to_dt is not None:
        if isinstance(from_dt, str):
            from_dt = datetime.strptime(from_dt, "%Y-%m-%d")
        if isinstance(to_dt, str):
            to_dt = datetime.strptime(to_dt, "%Y-%m-%d")
        start_dt = from_dt
        end_dt = to_dt + timedelta(hours=7)  # 07:00 of the --to date
        as_of = end_dt - timedelta(hours=7)
    else:
        if as_of is None:
            as_of = datetime(2026, 5, 1, 7, 0, 0)
        elif isinstance(as_of, str):
            as_of = datetime.strptime(as_of, "%Y-%m-%d")
        start_dt = as_of - timedelta(days=FETCH_LOOKBACK_DAYS)
        end_dt = as_of + timedelta(hours=7)

    print("=" * 60)
    print(f"INVENTORY CTP  |  window {start_dt:%Y-%m-%d %H:%M} -> {end_dt:%Y-%m-%d %H:%M}  {'(DRY RUN)' if dry_run else ''}")
    print("=" * 60)

    exceptions = []
    def safe(label, fn, *a, **k):
        try:
            out = fn(*a, **k)
            if isinstance(out, pd.DataFrame) and out.empty:
                exceptions.append({"source": label, "issue": "empty"})
            return out if isinstance(out, pd.DataFrame) else pd.DataFrame()
        except Exception as e:
            print(f"   ! {label} failed: {e}")
            exceptions.append({"source": label, "issue": repr(e)[:300]})
            return pd.DataFrame()

    if dry_run:
        o_prod, ipc, curing_df, aging, sku, bom_raw = synthetic_bronze(end_dt)
    else:
        cnxn = mes_connect()
        try:
            o_prod   = safe("MES o_production union",  fetch_all_production, cnxn, start_dt, end_dt)
            ipc      = safe("MES consumption union",   fetch_all_consumption, cnxn, start_dt, end_dt)
            curing_df = safe("MES curing union",       fetch_all_curing, cnxn,
                             as_of - timedelta(days=CURING_LOOKBACK_DAYS), end_dt)
        finally:
            cnxn.close()
        aging   = safe("mysql jkt_aging_master", fetch_mysql, AGING_TABLE)
        sku     = safe("mysql jkt_bom",          fetch_mysql, BOM_SKU_TABLE)
        bom_raw = pd.DataFrame()   # CTP BOM in MySQL bom-file layout: fill in if you have it
        exceptions.append({"source": "bom_raw", "issue": "no BOM master fetched (fill in fetch_bom for CTP)"})

    item_type_map, unit_by_item, plc_to_matcode, formula_to_matcode, len_m_by_code = build_lookups(sku, bom_raw)

    as_of_cut = end_dt
    results = {
        "mixing":  safe("mixing calc",  mixing_inventory,  o_prod, ipc, aging, as_of_cut),
        "stock":   safe("stock calc",   stock_inventory,   o_prod, ipc, aging, as_of_cut, plc_to_matcode),
        "gt":      safe("gt calc",      gt_inventory,      o_prod, curing_df, as_of_cut),
        "carcass": safe("carcass calc", carcass_inventory, o_prod, ipc, as_of_cut),
    }

    # item_type + unit attachment
    def attach(name, **kw):
        if len(results[name]):
            results[name] = safe(f"{name} item_type/unit", _attach_item_type_unit,
                                 results[name], item_type_map, unit_by_item, **kw)
    attach("mixing")
    attach("stock", type_col="material_code_o")
    attach("gt", code_map=formula_to_matcode)
    attach("carcass", code_map=formula_to_matcode)

    # metres -> NOS for rubberized ply/steel belt (same as BTP)
    try:
        st = results["stock"]
        if len(st) and "item_type" in st.columns and len_m_by_code:
            conv = st["item_type"].isin(["Rubberized Ply", "Rubberized Steel Belt"]) & (st["unit"].astype(str) == "NOS")
            def _to_nos(row):
                L = len_m_by_code.get(str(row.get("material_code_o")).strip())
                return int(round(row["inventory"] / L)) if L and L > 0 else row["inventory"]
            st.loc[conv, "inventory"] = st[conv].apply(_to_nos, axis=1)
            results["stock"] = st
    except Exception as e:
        exceptions.append({"source": "rubberized m->NOS", "issue": repr(e)[:300]})

    # drop expired (except GT which is uncured-minus-expired by construction)
    for name, df in list(results.items()):
        if "expired" in df.columns:
            results[name] = df[~df["expired"].fillna(False)].drop(columns=["expired"])

    # combine
    keep = ["production_id", "produced_time", "itemcode", "item_type", "unit",
            "inventory", "MaxAging", "MaxAgingUnit", "MinAging", "MinAgingUnit"]
    parts = []
    for df in results.values():
        df = df.copy()
        if "material_code_o" in df.columns and "itemcode" in df.columns:
            mc = df["material_code_o"].astype(str).str.strip()
            good = mc.ne("") & mc.ne("nan") & mc.ne("<NA>") & mc.ne("None")
            df["itemcode"] = mc.where(good, df["itemcode"])
        for c in keep:
            if c not in df.columns:
                df[c] = pd.NA
        parts.append(df[keep])
    combined = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=keep)

    # Strip ASCII control chars (e.g. \x1f embedded in some productionID barcodes)
    # that openpyxl rejects, so neither the CSV nor the Excel write aborts.
    import re as _re
    _ctrl = _re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
    def _clean(df):
        df = df.copy()
        for c in df.columns:
            if df[c].dtype == object:
                df[c] = df[c].map(lambda v: _ctrl.sub("", v) if isinstance(v, str) else v)
        return df
    combined = _clean(combined)

    # CSV first (the artifact phase1c consumes) so an Excel hiccup never blocks it.
    try:
        combined.to_csv(COMBINED_CSV, index=False)
    except Exception as e:
        exceptions.append({"source": "save_csv", "issue": repr(e)[:300]})
        print(f"   ! csv save failed: {e}")
    try:
        with pd.ExcelWriter(OUTPUT_XLSX, engine="openpyxl") as w:
            for name, df in results.items():
                _clean(df if len(df.columns) else pd.DataFrame(columns=keep)).to_excel(w, sheet_name=name, index=False)
        combined.to_excel(COMBINED_XLSX, index=False)
    except Exception as e:
        exceptions.append({"source": "save_xlsx", "issue": repr(e)[:300]})
        print(f"   ! xlsx save failed: {e}")

    if exceptions:
        pd.DataFrame(exceptions).to_csv(EXCEPTION_REPORT, index=False)
        print(f"\n!! {len(exceptions)} issue(s) logged -> {EXCEPTION_REPORT}")
    elif EXCEPTION_REPORT.exists():
        EXCEPTION_REPORT.unlink()

    print("\n--- summary ---")
    for name, df in results.items():
        print(f"{name:8s}: {len(df):,} lots")
    print(f"combined : {len(combined):,} rows")
    print(f"Saved    -> {OUTPUT_XLSX}, {COMBINED_XLSX}, {COMBINED_CSV}")
    return combined, results


# ============================================================================
# CLI
# ============================================================================
if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("as_of", nargs="?", default=None, help="YYYY-MM-DD (default: 2026-05-01)")
    p.add_argument("--from", dest="from_dt", default=None, help="explicit window start YYYY-MM-DD")
    p.add_argument("--to",   dest="to_dt",   default=None, help="explicit window end YYYY-MM-DD (07:00 of this day)")
    p.add_argument("--inspect", action="store_true", help="dump MES schema info + exit")
    p.add_argument("--dry-run", action="store_true", help="use synthetic data (no DB)")
    args = p.parse_args()

    if args.inspect:
        inspect_mes()
    else:
        get_inventory(args.as_of, dry_run=args.dry_run,
                      from_dt=args.from_dt, to_dt=args.to_dt)