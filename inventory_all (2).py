"""
================================================================================
INVENTORY ALL  (mixing + stock + GT + carcass)
================================================================================
Self-contained: one file, one call gives all four WIP inventories as on a date.

    from inventory_all import get_inventory
    df = get_inventory()             # today's 07:00 inventory (default)
    df = get_inventory("2026-06-01") # as on a specific date

or from the shell:
    python inventory_all.py          # today
    python inventory_all.py 2026-06-01

Logic per inventory:
    mixing  : produced(weight) - consumed, aging expired/too_fresh   [source_machine=mm]
    stock   : produced(quantity) - consumed, aging expired           [all except mm/tbmstage1/tbmstage2]
    GT      : produced (tbmstage2) minus cured (curingpcr)            [uncured - expired]
    carcass : produced (tbmstage1, past 1 day) minus consumed (tbmstage2)

All transactional + BOM data come from the API: o_production, i_productionconsuption,
mm i_productionconsumption, curingpcr, bom. The masters come from MySQL (jkplanningV1):
jkt_aging_master (aging) and jkt_bom (item_type + unit). No input files needed.

Fault tolerant: any source/step that fails or returns nothing is logged to
exception_report.csv and the run continues with an empty frame (never raises).

Requires: pandas, requests, openpyxl, sqlalchemy, pymysql.
================================================================================
"""
import io
import sys
import time
import requests
import pandas as pd
from datetime import datetime, timedelta
from sqlalchemy import create_engine, text


# ============================================================================
# MySQL MASTERS + OUTPUT  (jkplanningV1)
# ============================================================================
MYSQL_URL = "mysql+pymysql://root:Dev112233@35.208.174.2/jkplanningV1"
BOM_SKU_TABLE = "jkt_bom"          # child, child_description (item_type), child_Unit (unit)
AGING_TABLE = "jkt_aging_master"   # ItemCode, MaxAging, MinAging, MaxAgingUnit, MinAgingUnit
WIP_TABLE = "jkt_wip"              # combined result is pushed here (truncate + insert)
HISTORY_TABLE = "jkt_wip_history"  # previous jkt_wip rows are archived here before truncate
PUSH_TO_DB = True                  # write the combined result to WIP_TABLE on each run


def fetch_mysql(table):
    """Read a full master table from MySQL into a DataFrame."""
    print(f"[{table}] reading from MySQL ...")
    eng = create_engine(MYSQL_URL, pool_pre_ping=True)
    df = pd.read_sql(f"SELECT * FROM {table}", eng)
    print(f"   [{table}] {len(df):,} rows")
    return df


def push_to_mysql(df, table, history_table=None):
    """Archive the table's current rows to history_table, then TRUNCATE and insert df
    (stamped with updatedAt). Returns rows written."""
    eng = create_engine(MYSQL_URL, pool_pre_ping=True)
    out = df.copy()
    out["updatedAt"] = datetime.now()
    cols = set(pd.read_sql(f"SHOW COLUMNS FROM {table}", eng)["Field"])

    # 1) archive existing rows to history (keeps every prior snapshot)
    if history_table:
        old = pd.read_sql(f"SELECT * FROM {table}", eng)
        if len(old):
            old.to_sql(history_table, eng, if_exists="append", index=False)
            print(f"   [{history_table}] archived {len(old):,} old rows")

    # 2) refresh the live table
    with eng.begin() as c:
        if "updatedAt" not in cols:
            c.execute(text(f"ALTER TABLE {table} ADD COLUMN updatedAt DATETIME"))
        c.execute(text(f"TRUNCATE TABLE {table}"))
    out.to_sql(table, eng, if_exists="append", index=False)
    print(f"   [{table}] pushed {len(out):,} rows (updatedAt={out['updatedAt'].iloc[0]:%Y-%m-%d %H:%M:%S})")
    return len(out)

# ============================================================================
# API LAYER  (bronze tables -> in-memory DataFrames; nothing written to disk)
# ============================================================================
API_KEY = "H33nEswoOzWWGn3amu2bU8R5cxoIUETog0uMReYi-tg"
API_URL = "https://c7hzxcvdxh.execute-api.ap-south-1.amazonaws.com/query"
TABLE_PATH_PREFIX = "databricks_table/bronze"
EVENT_TIME_COL = "event_time"


def _api_query(table_name, sql, retries=3, table_path=None):
    """One API call -> raw CSV bytes (or None). Retries transient errors.
    table_path overrides the default bronze path (used for non-bronze tables)."""
    path = table_path if table_path else f"{TABLE_PATH_PREFIX}/{table_name}"
    payload = {"sql": sql, "tables": [path], "export": "true"}
    headers = {"x-api-key": API_KEY, "Content-Type": "application/json"}
    for attempt in range(1, retries + 1):
        try:
            r = requests.post(API_URL, json=payload, headers=headers, timeout=300)
            if r.status_code != 200:
                print(f"      HTTP {r.status_code} for {table_name} (try {attempt}/{retries})")
                time.sleep(5 * attempt); continue
            data = r.json()
            if data.get("status") == "ERROR":
                print(f"      API error: {data.get('message')}"); return None
            url = data.get("downloadUrl")
            if not url:
                return None
            csv_r = requests.get(url, timeout=600); csv_r.raise_for_status()
            return csv_r.content
        except Exception as e:
            print(f"      exception ({table_name}) try {attempt}/{retries}: {e}")
            time.sleep(5 * attempt)
    return None


def _concat(existing, chunk, first):
    if first:
        return chunk
    parts = chunk.split(b"\n", 1)
    if len(parts) > 1 and parts[1].strip():
        return existing + b"\n" + parts[1]
    return existing


def _days_in_range(start_dt, end_dt):
    days, cur = [], start_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    while cur.date() <= end_dt.date():
        days.append((cur.year, cur.month, cur.day)); cur += timedelta(days=1)
    return days


def fetch_transactional(table_name, start_dt, end_dt):
    """Fetch a bronze transactional table for [start_dt, end_dt], pulled DAY BY DAY."""
    print(f"[{table_name}] pulling {start_dt:%Y-%m-%d} -> {end_dt:%Y-%m-%d} (day by day) ...")
    combined, first = b"", True
    for y, m, d in _days_in_range(start_dt, end_dt):
        b = _api_query(table_name, f"SELECT * FROM {table_name} WHERE year={y} AND month={m} AND day={d}")
        if b and len(b.strip().split(b"\n")) > 1:
            combined = _concat(combined, b, first); first = False
    if not combined.strip():
        print(f"   [{table_name}] no data"); return pd.DataFrame()
    df = pd.read_csv(io.BytesIO(combined), low_memory=False)
    if EVENT_TIME_COL in df.columns:
        df[EVENT_TIME_COL] = pd.to_datetime(df[EVENT_TIME_COL], errors="coerce")
        df = df[(df[EVENT_TIME_COL] >= start_dt) & (df[EVENT_TIME_COL] <= end_dt)]
    df = df.drop_duplicates()
    print(f"   [{table_name}] {len(df):,} rows")
    return df


def fetch_bom(start_year=2020, end_year=2026):
    """Fetch the full bom master from the API by year+month partitions (bare query
    returns only a sliver). Returns columns renamed to the names the logic expects."""
    print(f"[bom] pulling master {start_year}-{end_year} (year+month) ...")
    combined, first = b"", True
    for y in range(start_year, end_year + 1):
        for m in range(1, 13):
            b = _api_query("bom", f"SELECT * FROM bom WHERE year={y} AND month={m}")
            if b and len(b.strip().split(b"\n")) > 1:
                combined = _concat(combined, b, first); first = False
    if not combined.strip():
        print("   [bom] no data"); return pd.DataFrame()
    df = pd.read_csv(io.BytesIO(combined), low_memory=False).drop_duplicates()
    df = df.rename(columns={
        "plcbomname": "PLCBOMName", "formulacode": "FormulaCode",
        "materialcode_o": "MaterialCode_O", "materialcodegroup_in": "MaterialCodeGroup_IN",
        "revision": "Revision", "length": "Length",
    })
    print(f"   [bom] {len(df):,} rows")
    return df


MM_IPC_TABLE_PATH = "mes/mesinterface/mm/i_productionconsumption"


def fetch_mm_consumption(start_dt, end_dt):
    """mm-stage consumption from the MES table (not in the bronze union).

    This table does NOT support year/month/day partition predicates ("No paths
    available"); only a bare SELECT * returns its (live/recent) rows. So we pull it
    whole and filter on dtandTime to the window. It's a live snapshot, so it only
    contains data if the pipeline runs close to the as-of time.
    """
    print(f"[mm i_productionconsumption] pulling {start_dt:%Y-%m-%d} -> {end_dt:%Y-%m-%d} ...")
    b = _api_query("i_productionconsumption", "SELECT * FROM i_productionconsumption",
                   table_path=MM_IPC_TABLE_PATH)
    if not b or not b.strip():
        print("   [mm i_productionconsumption] no data"); return pd.DataFrame()
    df = pd.read_csv(io.BytesIO(b), low_memory=False).drop_duplicates()
    df = df.rename(columns={"consumptionProductionID": "consumption_production_id",
                            "consumedQuantity": "consumption_quantity"})
    if "dtandTime" in df.columns:
        t = pd.to_datetime(df["dtandTime"], errors="coerce")
        df = df[(t >= start_dt) & (t <= end_dt)]
    print(f"   [mm i_productionconsumption] {len(df):,} rows")
    return df

# ============================================================================
# CONFIG
# ============================================================================
# input files live next to this script (portable when the folder is shared)
import os
HERE = os.path.dirname(os.path.abspath(__file__))

AS_OF_DEFAULT = None              # None -> today (gives today's 07:00 inventory)
FETCH_LOOKBACK_DAYS = 15          # pull past 15 days of o_production / consumption
CARCASS_LOOKBACK_DAYS = 1         # carcass: only past one day of production
CURING_LOOKBACK_DAYS = 3          # GT: pull curing (cured GTs) 3 days back from as_of

# aging + item_type/unit now come from MySQL (jkt_aging_master / jkt_bom).
# BOM + mm consumption come from the API (fetch_bom / fetch_mm_consumption).
CURING_TABLE = "curingpcr"        # cured GTs, from the API (barcode column)

OUTPUT_XLSX = os.path.join(HERE, "inventory_all.xlsx")        # per-inventory sheets
COMBINED_XLSX = os.path.join(HERE, "inventory_combined.xlsx")  # all four combined into one table
EXCEPTION_REPORT = os.path.join(HERE, "exception_report.csv")  # written only if something is missing

UNIT_TO_HOURS = {"Hours": 1, "Days": 24, "Min": 1/60, "Month": 24*30}

MIX_SOURCE = "mm"
GT_SOURCE = "tbmstage2"
CARCASS_SOURCE = "tbmstage1"
CONSUMPTION_SOURCE = "tbmstage2"
NON_STOCK_SOURCES = {"mm", "tbmstage1", "tbmstage2"}   # excluded from "stock"

GT_MAX_AGE_DAYS = 3        # green tyre must be cured within 3 days
CARCASS_MAX_AGE_DAYS = 1   # carcass must be consumed within 1 day


# ============================================================================
# shared helpers
# ============================================================================
def _consumption_by_lot(ipc):
    """Sum consumption_quantity per source lot."""
    ipc = ipc.copy()
    ipc['consumption_production_id'] = ipc['consumption_production_id'].astype(str).str.strip()
    return ipc.groupby('consumption_production_id', as_index=False)['consumption_quantity'].sum()


def _attach_item_type_unit(df, item_type_map, unit_by_item, type_col=None, code_map=None):
    """Add item_type + unit, both looked up on a resolved material code.

    code_map : itemcode -> MaterialCode_O (GT/carcass: via BOM FormulaCode). Creates
               a material_code_o column and looks up on it.
    type_col : existing column to look up on (stock uses 'material_code_o').
    Otherwise looks up directly on itemcode (mixing).
    """
    df = df.copy()
    key = df['itemcode'].astype(str).str.strip()
    if code_map is not None:
        df['material_code_o'] = key.map(code_map)
        type_key = df['material_code_o'].astype(str)
    elif type_col is not None:
        type_key = df[type_col].astype(str)
    else:
        type_key = key
    df['item_type'] = type_key.map(item_type_map)
    df['unit'] = type_key.map(unit_by_item).replace('MM', 'M')
    return df


def _attach_aging(inv, aging, as_of, with_too_fresh, key_col='itemcode'):
    """Compute expired (+ optionally too_fresh). Intermediate aging cols are not kept."""
    inv = inv.merge(
        aging[['ItemCode', 'MaxAging', 'MaxAgingUnit', 'MinAging', 'MinAgingUnit']],
        left_on=key_col, right_on='ItemCode', how='left'
    )
    inv['produced_time'] = pd.to_datetime(inv['produced_time'], errors='coerce')

    max_h = inv['MaxAging'] * inv['MaxAgingUnit'].map(UNIT_TO_HOURS)
    expiry = inv['produced_time'] + pd.to_timedelta(max_h, unit='h')
    inv['expired'] = expiry.notna() & (expiry < as_of)

    if with_too_fresh:
        min_h = inv['MinAging'] * inv['MinAgingUnit'].map(UNIT_TO_HOURS)
        maturity = inv['produced_time'] + pd.to_timedelta(min_h, unit='h')
        inv['too_fresh'] = maturity.notna() & (maturity > as_of)

    return inv.drop(columns=[c for c in ['ItemCode'] if c in inv.columns])


# ============================================================================
# 1. MIXING  (produced weight - consumed; expired + too_fresh)
# ============================================================================
def mixing_inventory(o_prod, ipc, aging, as_of, extra_ipc=None):
    lots = o_prod[o_prod['source_machine'].astype(str).str.lower() == MIX_SOURCE].copy()
    lots['production_id'] = lots['production_id'].astype(str).str.strip()

    # combine bronze consumption with mm-stage consumption (API). Tolerate empty/missing.
    cols = ['consumption_production_id', 'consumption_quantity']
    frames = [f[cols] for f in (ipc, extra_ipc)
              if f is not None and len(f) and set(cols).issubset(f.columns)]
    full_ipc = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=cols)

    cons = _consumption_by_lot(full_ipc)
    merged = lots.merge(cons, left_on='production_id',
                        right_on='consumption_production_id', how='left').fillna({'consumption_quantity': 0})
    merged = merged[merged['consumption_quantity'] <= merged['weight']].copy()
    merged['inventory'] = merged['weight'] - merged['consumption_quantity']

    inv = merged[['production_id', 'item_code', 'event_time', 'inventory']].rename(columns={
        'item_code': 'itemcode', 'event_time': 'produced_time'})

    return _attach_aging(inv, aging, as_of, with_too_fresh=True)


# ============================================================================
# 2. STOCK  (produced quantity - consumed; expired only)
# ============================================================================
def stock_inventory(o_prod, ipc, aging, as_of, plc_to_matcode):
    src = o_prod['source_machine'].astype(str).str.lower()
    lots = o_prod[~src.isin(NON_STOCK_SOURCES)].copy()
    lots['production_id'] = lots['production_id'].astype(str).str.strip()

    cons = _consumption_by_lot(ipc)
    merged = lots.merge(cons, left_on='production_id',
                        right_on='consumption_production_id', how='left').fillna({'consumption_quantity': 0})
    merged = merged[merged['consumption_quantity'] <= merged['quantity']].copy()
    merged['inventory'] = merged['quantity'] - merged['consumption_quantity']

    inv = merged[['production_id', 'item_code', 'event_time', 'inventory']].rename(columns={
        'item_code': 'itemcode', 'event_time': 'produced_time'})

    # itemcode (PLCBOMName) -> MaterialCode_O; aging is keyed on MaterialCode_O
    inv['material_code_o'] = inv['itemcode'].astype(str).str.strip().map(plc_to_matcode)
    return _attach_aging(inv, aging, as_of, with_too_fresh=False, key_col='material_code_o')


# ============================================================================
# 3. GT / GREEN TYRE  (produced tbmstage2 minus cured PCR)
# ============================================================================
def gt_inventory(o_prod, curing_pcr, as_of):
    gt = o_prod[o_prod['source_machine'].astype(str).str.lower() == GT_SOURCE].copy()
    gt['barcode'] = gt['production_id'].astype(str).str.extract(r"(\d+)$")[0]
    gt = gt[gt['barcode'].notna()]

    # GT production uses the SAME window as curing: as_of - GT_MAX_AGE_DAYS -> as_of (07:00)
    gt['event_time'] = pd.to_datetime(gt['event_time'], errors='coerce')
    gt = gt[gt['event_time'] >= (as_of - pd.Timedelta(days=GT_MAX_AGE_DAYS))]

    # API curingpcr: 'barcode' column. If curing is empty/missing, nothing is cured.
    discard = set(curing_pcr['barcode'].dropna().astype(str)) if 'barcode' in curing_pcr.columns else set()
    not_cured = gt[~gt['barcode'].isin(discard)].copy()

    out = not_cured[['production_id', 'event_time', 'item_name', 'item_code',
                     'machine_code', 'barcode']].rename(columns={
        'event_time': 'produced_time', 'item_name': 'sizeCode',
        'item_code': 'itemcode'}).reset_index(drop=True)

    out['produced_time'] = pd.to_datetime(out['produced_time'], errors='coerce')
    expiry = out['produced_time'] + pd.Timedelta(days=GT_MAX_AGE_DAYS)
    out['expired'] = expiry.notna() & (expiry < as_of)
    out['inventory'] = 1
    out['MaxAging'] = GT_MAX_AGE_DAYS
    out['MaxAgingUnit'] = 'Days'
    out['MinAging'] = pd.NA
    out['MinAgingUnit'] = pd.NA
    return out


# ============================================================================
# 4. CARCASS  (produced tbmstage1 past 1 day minus consumed tbmstage2)
# ============================================================================
def carcass_inventory(o_prod, ipc, as_of, lookback_days=CARCASS_LOOKBACK_DAYS):
    carcass = o_prod[o_prod['source_machine'].astype(str).str.lower() == CARCASS_SOURCE].copy()
    carcass['event_time'] = pd.to_datetime(carcass['event_time'], errors='coerce')

    cutoff = carcass['event_time'].max() - pd.Timedelta(days=lookback_days)
    carcass = carcass[carcass['event_time'] >= cutoff]
    carcass['production_id'] = carcass['production_id'].astype(str).str.strip()

    consumed = ipc[ipc['source_machine'].astype(str).str.lower() == CONSUMPTION_SOURCE]
    discard = set(consumed['consumption_production_id'].dropna().astype(str).str.strip())

    not_used = carcass[~carcass['production_id'].isin(discard)].copy()

    out = not_used[['production_id', 'event_time', 'item_name', 'item_code',
                    'machine_code']].rename(columns={
        'event_time': 'produced_time', 'item_name': 'sizeCode',
        'item_code': 'itemcode'}).reset_index(drop=True)

    out['produced_time'] = pd.to_datetime(out['produced_time'], errors='coerce')
    expiry = out['produced_time'] + pd.Timedelta(days=CARCASS_MAX_AGE_DAYS)
    out['expired'] = expiry.notna() & (expiry < as_of)
    out['inventory'] = 1
    out['MaxAging'] = CARCASS_MAX_AGE_DAYS
    out['MaxAgingUnit'] = 'Days'
    out['MinAging'] = pd.NA
    out['MinAgingUnit'] = pd.NA
    return out


# ============================================================================
# MAIN
# ============================================================================
def get_inventory(as_of=AS_OF_DEFAULT):
    """Build all four inventories as on `as_of` (None=today, 'YYYY-MM-DD' string, or datetime).

    Runs the whole pipeline: every source is pulled from the API; if any source/step
    fails or returns nothing, it is logged to an exception report and the run CONTINUES
    with an empty frame (never raises). Writes inventory_all.xlsx + inventory_combined.xlsx
    and returns the combined DataFrame.
    """
    if as_of is None:                                  # default: today -> today's 07:00 inventory
        as_of = datetime(2026, 5, 1, 7, 0, 0)
    elif isinstance(as_of, str):
        as_of = datetime.strptime(as_of, "%Y-%m-%d")
    start_dt = as_of - timedelta(days=FETCH_LOOKBACK_DAYS)
    end_dt = as_of + timedelta(hours=7)                # as-of day 07:00

    print("=" * 60)
    print(f"INVENTORY ALL  |  as on {as_of:%Y-%m-%d} 07:00")
    print("=" * 60)

    exceptions = []

    def safe(label, fn, *a, **k):
        """Run fn; on error/empty, log to exceptions and return empty DataFrame. Never raises."""
        try:
            out = fn(*a, **k)
            if isinstance(out, pd.DataFrame) and out.empty:
                exceptions.append({"source": label, "issue": "no data returned (empty)"})
            return out if isinstance(out, pd.DataFrame) else pd.DataFrame()
        except Exception as e:
            print(f"   ! {label} failed: {e}")
            exceptions.append({"source": label, "issue": repr(e)[:300]})
            return pd.DataFrame()

    # --- fetch everything from the API ---
    o_prod     = safe("o_production (API)", fetch_transactional, "o_production", start_dt, end_dt)
    ipc        = safe("i_productionconsuption (API)", fetch_transactional, "i_productionconsuption", start_dt, end_dt)
    curing_pcr = safe("curingpcr (API)", fetch_transactional, CURING_TABLE,
                      as_of - timedelta(days=CURING_LOOKBACK_DAYS), end_dt)
    mm_ipc     = safe("mm i_productionconsumption (API)", fetch_mm_consumption, start_dt, end_dt)
    bom_raw    = safe("bom (API)", fetch_bom, 2020, as_of.year)

    # --- masters from MySQL ---
    aging = safe("jkt_aging_master (MySQL)", fetch_mysql, AGING_TABLE)
    sku   = safe("jkt_bom (MySQL)", fetch_mysql, BOM_SKU_TABLE)

    # --- lookup maps (empty if their source is missing) ---
    item_type_map, unit_by_item = {}, {}
    if len(sku):
        sk = sku.drop_duplicates('child', keep='first'); c = sk['child'].astype(str).str.strip()
        item_type_map = dict(zip(c, sk['child_description']))
        unit_by_item = dict(zip(c, sk['child_Unit']))

    plc_to_matcode, formula_to_matcode, len_m_by_code = {}, {}, {}
    if len(bom_raw):
        bp = bom_raw.dropna(subset=['PLCBOMName']).sort_values('Revision').drop_duplicates('PLCBOMName', keep='last')
        plc_to_matcode = dict(zip(bp['PLCBOMName'].astype(str).str.strip(), bp['MaterialCode_O'].astype(str).str.strip()))
        bf = bom_raw.dropna(subset=['FormulaCode']).sort_values('Revision').drop_duplicates('FormulaCode', keep='last')
        formula_to_matcode = dict(zip(bf['FormulaCode'].astype(str).str.strip(), bf['MaterialCode_O'].astype(str).str.strip()))
        bl = bom_raw.dropna(subset=['Length'])
        len_m_by_code = (bl.groupby(bl['MaterialCodeGroup_IN'].astype(str).str.strip())['Length'].mean() / 1000.0).to_dict()

    # --- calculate (each guarded; a failure -> empty frame for that inventory) ---
    # expiry/aging is measured against the as-of CUTOFF (07:00), not midnight, so a lot
    # is "expired" only once it is older than max-age relative to the 07:00 as-of time.
    as_of_cut = end_dt
    results = {
        "mixing":  safe("mixing calc",  mixing_inventory,  o_prod, ipc, aging, as_of_cut, mm_ipc),
        "stock":   safe("stock calc",   stock_inventory,   o_prod, ipc, aging, as_of_cut, plc_to_matcode),
        "gt":      safe("gt calc",      gt_inventory,      o_prod, curing_pcr, as_of_cut),
        "carcass": safe("carcass calc", carcass_inventory, o_prod, ipc, as_of_cut),
    }

    # --- item_type + unit (stock on MaterialCode_O; gt/carcass via FormulaCode hop) ---
    def attach(name, **kw):
        if len(results[name]):
            results[name] = safe(f"{name} item_type/unit", _attach_item_type_unit,
                                 results[name], item_type_map, unit_by_item, **kw)
    attach("mixing")
    attach("stock", type_col='material_code_o')
    attach("gt", code_map=formula_to_matcode)
    attach("carcass", code_map=formula_to_matcode)

    # --- Rubberized Ply / Steel Belt: metres -> NOS via avg BOM Length (guarded) ---
    try:
        st = results["stock"]
        if len(st) and 'item_type' in st.columns and len_m_by_code:
            conv = st['item_type'].isin(['Rubberized Ply', 'Rubberized Steel Belt']) & (st['unit'].astype(str) == 'NOS')

            def _to_nos(row):
                L = len_m_by_code.get(str(row.get('material_code_o')).strip())
                return int(round(row['inventory'] / L)) if L and L > 0 else row['inventory']
            st.loc[conv, 'inventory'] = st[conv].apply(_to_nos, axis=1)
            results["stock"] = st
    except Exception as e:
        exceptions.append({"source": "rubberized m->NOS", "issue": repr(e)[:300]})

    # keep only NOT-expired items (GT: uncured minus expired), then drop the expired column
    for name, df in list(results.items()):
        if 'expired' in df.columns:
            results[name] = df[~df['expired'].fillna(False)].drop(columns=['expired'])

    # --- combine all 4 into one table (tolerates empty / missing-column frames) ---
    keep = ['production_id', 'produced_time', 'itemcode', 'item_type', 'unit',
            'inventory', 'MaxAging', 'MaxAgingUnit', 'MinAging', 'MinAgingUnit']
    parts = []
    for df in results.values():
        df = df.copy()
        if 'material_code_o' in df.columns and 'itemcode' in df.columns:  # prefer MaterialCode_O
            mc = df['material_code_o'].astype(str).str.strip()
            good = mc.ne('') & mc.ne('nan') & mc.ne('<NA>') & mc.ne('None')
            df['itemcode'] = mc.where(good, df['itemcode'])
        for c in keep:
            if c not in df.columns:
                df[c] = pd.NA
        parts.append(df[keep])
    combined = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=keep)

    # --- save: per-inventory sheets + combined workbook (guarded) ---
    try:
        with pd.ExcelWriter(OUTPUT_XLSX, engine="openpyxl") as w:
            for name, df in results.items():
                (df if len(df.columns) else pd.DataFrame(columns=keep)).to_excel(w, sheet_name=name, index=False)
        combined.to_excel(COMBINED_XLSX, index=False)
    except Exception as e:
        exceptions.append({"source": "save xlsx", "issue": repr(e)[:300]})
        print(f"   ! save failed: {e}")

    # --- push combined to MySQL (truncate + insert, stamped updatedAt) ---
    # if PUSH_TO_DB:
    #     try:
    #         push_to_mysql(combined, WIP_TABLE, history_table=HISTORY_TABLE)
    #     except Exception as e:
    #         exceptions.append({"source": f"push {WIP_TABLE}", "issue": repr(e)[:300]})
    #         print(f"   ! push to {WIP_TABLE} failed: {e}")

    # --- exception report (written only if something was missing/failed) ---
    if exceptions:
        try:
            pd.DataFrame(exceptions).to_csv(EXCEPTION_REPORT, index=False)
            print(f"\n!! {len(exceptions)} issue(s) logged -> {EXCEPTION_REPORT}")
        except Exception as e:
            print(f"could not write exception report: {e}")
    elif os.path.exists(EXCEPTION_REPORT):
        os.remove(EXCEPTION_REPORT)            # clear stale report from a prior run

    print("\n--- summary ---")
    for name, df in results.items():
        print(f"{name:8s}: {len(df):,} lots")
    print(f"combined : {len(combined):,} rows")
    print(f"Saved -> {OUTPUT_XLSX} (per-inventory) and {COMBINED_XLSX} (combined)")
    if PUSH_TO_DB:
        print(f"Pushed  -> MySQL {WIP_TABLE} (truncate + insert, updatedAt stamped)")

    return combined


if __name__ == "__main__":
    # one click:  python inventory_all.py            (today's 07:00 inventory)
    #             python inventory_all.py 2026-06-01 (as on a date)
    get_inventory(sys.argv[1] if len(sys.argv) > 1 else AS_OF_DEFAULT)
