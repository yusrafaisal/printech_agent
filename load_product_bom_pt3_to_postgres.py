"""
PrintTech Product BOM PT-3 (fin_item_list_3_cw) — Excel to PostgreSQL
======================================================================
Parses the PT-3 Product Listing report which maps each finished product
to its raw material with dimensions (Width, Height, Gsm).

Unlike PT-1 BOM, there is no material code — matching to stock_p3 is done
at query time via fuzzy name + dimension matching.

Can be run directly:
    python load_product_bom_pt3_to_postgres.py

Or imported by watcher.py:
    from load_product_bom_pt3_to_postgres import load_product_bom_pt3
    load_product_bom_pt3("path/to/fin_item_list_3_cw.xlsx")

Table: product_bom_pt3
Each row = one finished product → one raw material entry
Columns:
    product_code   — ItemCode (11-digit)
    product_name   — Item
    material_name  — Material (raw material type e.g. "Bleach BOARD", "Duplex POLO")
    ups            — Ups
    file_no        — File_No
    width          — Width (mm)
    height         — Height (mm)
    gsm            — Gsm (grams per square meter)
    weight         — Weight
    is_active      — NOT In_Active (True = active product)
"""

import pandas as pd
import re
from sqlalchemy import create_engine, text
from dotenv import load_dotenv
import os
from datetime import datetime

load_dotenv()

DB_USER     = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")
DB_HOST     = os.getenv("DB_HOST", "localhost")
DB_PORT     = os.getenv("DB_PORT", "5432")
DB_NAME     = os.getenv("DB_NAME", "printtech")
TABLE_NAME  = "product_bom_pt3"

# ItemCode is 11 digits — matches data sample "91000100001"
ITEM_CODE_PATTERN = re.compile(r'^\d{11}$')

SKIP_KEYWORDS = [
    "printech packages", "product listing", "item description",
    "printed date", "printed time", "powered by", "www.intellects",
    "itemcode", "in_active",
]


def _to_num(v):
    if v is None:
        return None
    v = str(v).replace(",", "").strip()
    try:
        f = float(v)
        return f if f != 0.0 else None  # treat 0 as None for dimensions
    except Exception:
        return None


def _to_num_allow_zero(v):
    """Like _to_num but keeps 0.0 (for weight, ups etc.)"""
    if v is None:
        return None
    v = str(v).replace(",", "").strip()
    try:
        return float(v)
    except Exception:
        return None


def _to_bool_active(v):
    """In_Active column: TRUE means inactive. We store is_active = NOT In_Active."""
    if v is None:
        return True  # default active if missing
    v = str(v).strip().upper()
    if v in ("TRUE", "1", "YES"):
        return False  # In_Active=TRUE → is_active=False
    return True  # In_Active=FALSE → is_active=True


def load_product_bom_pt3(file_path: str):
    """
    Parse the PT-3 Product Listing Excel and load into product_bom_pt3 table.
    """

    print(f"\n{'='*55}")
    print(f"Loading PT-3 Product BOM: {file_path}")
    print(f"Started at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*55}")

    # ── STEP 1: READ RAW EXCEL ──────────────────────────────────────────────
    print("Reading Excel file...")
    # Support both .xls and .xlsx
    engine_arg = "openpyxl" if str(file_path).lower().endswith(".xlsx") else None
    read_kwargs = dict(header=None, dtype=str, na_filter=False)
    if engine_arg:
        read_kwargs["engine"] = engine_arg

    raw = pd.read_excel(file_path, **read_kwargs).fillna("")
    print(f"Raw shape: {raw.shape[0]} rows x {raw.shape[1]} cols")

    # ── STEP 2: FIND HEADER ROW ─────────────────────────────────────────────
    # Look for a row containing "ItemCode" and "Material" (or "Item")
    header_row_idx = None
    for i, row in raw.iterrows():
        vals = [str(v).strip().lower() for v in row.values]
        joined = " ".join(vals)
        if ("itemcode" in joined or "item code" in joined) and ("material" in joined or "item" in joined):
            header_row_idx = i
            break

    if header_row_idx is None:
        # Fallback: first non-empty row
        for i, row in raw.iterrows():
            vals = [str(v).strip() for v in row.values]
            non_empty = [v for v in vals if v not in ("", "nan")]
            if len(non_empty) >= 4:
                header_row_idx = i
                print(f"Warning: Header detection fallback — using row {i}")
                break

    if header_row_idx is None:
        raise ValueError("Could not find header row in PT-3 BOM file.")

    print(f"Header row found at index {header_row_idx}")

    # ── STEP 3: MAP COLUMN INDICES ──────────────────────────────────────────
    header_vals = [str(v).strip().lower() for v in raw.iloc[header_row_idx].values]
    print(f"Header columns: {header_vals}")

    COL = {}
    for i, h in enumerate(header_vals):
        h = h.replace(" ", "").replace("_", "").replace(".", "")  # normalize
        if h in ("itemcode", "item_code"):     COL["product_code"] = i
        elif h == "item":                       COL["product_name"] = i
        elif h == "material":                   COL["material_name"] = i
        elif h == "ups":                        COL["ups"] = i
        elif h in ("fileno", "file_no", "fno"): COL["file_no"] = i
        elif h == "width":                      COL["width"] = i
        elif h == "height":                     COL["height"] = i
        elif h == "gsm":                        COL["gsm"] = i
        elif h == "weight":                     COL["weight"] = i
        elif h in ("inactive", "in_active"):    COL["in_active"] = i

    # Fallback positions based on sample data column order:
    # ItemCode(0) Item(1) Material(2) Ups(3) File_No(4) Width(5) Height(6) Gsm(7) Weight(8) In_Active(9)
    FALLBACK = {
        "product_code":  0,
        "product_name":  1,
        "material_name": 2,
        "ups":           3,
        "file_no":       4,
        "width":         5,
        "height":        6,
        "gsm":           7,
        "weight":        8,
        "in_active":     9,
    }
    for k, v in FALLBACK.items():
        if k not in COL:
            COL[k] = v
            print(f"  Column '{k}' not detected — using fallback index {v}")

    print(f"Column mapping: {COL}")

    def get_col(vals, key):
        idx = COL.get(key)
        if idx is None or idx >= len(vals):
            return None
        v = str(vals[idx]).strip()
        return v if v not in ("", "nan") else None

    # ── STEP 4: PARSE ROWS ──────────────────────────────────────────────────
    print("Parsing rows...")
    records = []
    skipped = 0
    parsed = 0

    for i, row in raw.iterrows():
        if i <= header_row_idx:
            continue

        vals = [str(v).strip() for v in row.values]
        non_empty = [v for v in vals if v not in ("", "nan")]
        if not non_empty:
            continue

        joined_lower = " ".join(non_empty).lower()
        if any(kw in joined_lower for kw in SKIP_KEYWORDS):
            skipped += 1
            continue

        # product_code must be an 11-digit numeric code
        product_code_raw = get_col(vals, "product_code") or ""
        product_code_clean = product_code_raw.strip().replace("'", "")
        if not ITEM_CODE_PATTERN.match(product_code_clean):
            skipped += 1
            continue

        material_name = get_col(vals, "material_name")
        if not material_name:
            # Skip rows with no material — could be totals/headers
            skipped += 1
            continue

        rec = {
            "product_code":  product_code_clean,
            "product_name":  get_col(vals, "product_name"),
            "material_name": material_name,
            "ups":           _to_num_allow_zero(get_col(vals, "ups")),
            "file_no":       get_col(vals, "file_no"),
            "width":         _to_num(get_col(vals, "width")),    # None if 0
            "height":        _to_num(get_col(vals, "height")),   # None if 0
            "gsm":           _to_num_allow_zero(get_col(vals, "gsm")),
            "weight":        _to_num_allow_zero(get_col(vals, "weight")),
            "is_active":     _to_bool_active(get_col(vals, "in_active")),
        }
        records.append(rec)
        parsed += 1

    print(f"Parsed: {parsed} BOM rows | Skipped: {skipped} rows")

    if not records:
        raise ValueError(
            "No BOM records parsed. Check column mapping.\n"
            f"Detected COL map: {COL}\n"
            f"First 5 data rows after header:\n"
            + raw.iloc[header_row_idx + 1 : header_row_idx + 6].to_string()
        )

    # ── STEP 5: BUILD DATAFRAME ─────────────────────────────────────────────
    df = pd.DataFrame(records)
    print(f"\nSample parsed data:")
    print(df.head(10).to_string())
    print(f"\nUnique products : {df['product_code'].nunique()}")
    print(f"Unique materials: {df['material_name'].nunique()}")
    print(f"Active products : {df[df['is_active']]['product_code'].nunique()}")
    print(f"Material types  : {df['material_name'].value_counts().head(15).to_dict()}")

    # ── STEP 6: LOAD TO POSTGRESQL ──────────────────────────────────────────
    print("\nConnecting to PostgreSQL...")
    db_engine = create_engine(
        f"postgresql+psycopg2://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"
    )
    with db_engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    print("Connected!")

    print(f"Loading {len(df)} rows into '{TABLE_NAME}'...")
    df.to_sql(TABLE_NAME, db_engine, if_exists="replace", index=True, index_label="id")
    print("Data loaded!")

    # ── STEP 7: ADD INDEXES ─────────────────────────────────────────────────
    with db_engine.connect() as conn:
        for idx_sql in [
            f"CREATE INDEX IF NOT EXISTS idx_bom_pt3_product_code   ON {TABLE_NAME} (product_code)",
            f"CREATE INDEX IF NOT EXISTS idx_bom_pt3_material_name  ON {TABLE_NAME} (material_name)",
            f"CREATE INDEX IF NOT EXISTS idx_bom_pt3_is_active       ON {TABLE_NAME} (is_active)",
            f"CREATE INDEX IF NOT EXISTS idx_bom_pt3_gsm             ON {TABLE_NAME} (gsm)",
            f"CREATE INDEX IF NOT EXISTS idx_bom_pt3_width           ON {TABLE_NAME} (width)",
            f"CREATE INDEX IF NOT EXISTS idx_bom_pt3_height          ON {TABLE_NAME} (height)",
        ]:
            conn.execute(text(idx_sql))
        conn.commit()
    print("Indexes created!")

    # ── STEP 8: ENSURE pg_trgm EXTENSION (for fuzzy search at query time) ──
    with db_engine.connect() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        conn.commit()
    print("pg_trgm extension ensured!")

    # ── STEP 9: SAVE TIMESTAMP ──────────────────────────────────────────────
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ts_file = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "last_updated_product_bom_pt3.txt"
    )
    with open(ts_file, "w") as f:
        f.write(timestamp)
    print(f"Timestamp saved: {timestamp}")
    print(f"{'='*55}")

    return timestamp


# ── Run directly ────────────────────────────────────────────────────────────
if __name__ == "__main__":
    FILE_PATH = r"Z:\fin_item_list_3_cw.xlsx"
    load_product_bom_pt3(FILE_PATH)
