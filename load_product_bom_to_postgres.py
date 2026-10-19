"""
PrintTech Product BOM (fin_item_list_1_cw) — Excel to PostgreSQL
=================================================================
Parses the Product Listing report which maps each finished product
to its raw material(s) with layer type (Printing, Lamination 1, etc.)

Can be run directly:
    python load_product_bom_to_postgres.py

Or imported by watcher.py:
    from load_product_bom_to_postgres import load_product_bom
    load_product_bom("path/to/fin_item_list_1_cw.xls")

Table: product_bom
Each row = one product → one raw material (one-to-many per product)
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
TABLE_NAME  = "product_bom"

# Matches: "95000100001 - CAPPY PULPY ORANGE 1ltr (New)"
PRODUCT_ROW_PATTERN = re.compile(r'^(\d{11})\s*-\s*(.+)$')

SKIP_KEYWORDS = [
    "printech packages", "product listing", "item description",
    "printed date", "printed time", "powered by", "www.intellects",
    "s.t. %", "status", "u / s", "gravure", "laminated", "duplex",
]

def _to_num(v):
    if v is None:
        return None
    v = str(v).replace(",", "").strip()
    try:
        return float(v)
    except Exception:
        return None

def _clean_code(v):
    """Strip whitespace, return None if empty."""
    if v is None:
        return None
    v = str(v).strip()
    return v if v not in ("", "nan") else None


def _pad_material_code(code):
    """Ensure material code is 9 digits with leading zeros to match stock_p1.item_code."""
    if code is None:
        return None
    code = str(code).strip().lstrip("'")
    # Already numeric string — pad to 9
    if code.isdigit():
        return code.zfill(9)
    return code


def load_product_bom(file_path: str):
    """
    Parse the Product Listing Excel and load into product_bom table in PostgreSQL.
    """

    print(f"\n{'='*50}")
    print(f"Loading Product BOM: {file_path}")
    print(f"Started at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*50}")

    # ── STEP 1: READ RAW EXCEL ──────────────────────────────────────────────
    print("Reading Excel file...")
    raw = pd.read_excel(file_path, header=None, dtype=str, na_filter=False).fillna("")
    print(f"Raw shape: {raw.shape[0]} rows x {raw.shape[1]} cols")

    # ── STEP 2: FIND HEADER ROW ─────────────────────────────────────────────
    header_row_idx = None
    for i, row in raw.iterrows():
        vals = [str(v).strip().lower() for v in row.values]
        joined = " ".join(vals)
        if "item description" in joined and ("mat. code" in joined or "material" in joined):
            header_row_idx = i
            break

    if header_row_idx is None:
        raise ValueError("Could not find header row. Expected 'Item Description' and 'Mat. Code' columns.")

    print(f"Header row found at index {header_row_idx}")

    # ── STEP 3: MAP COLUMN INDICES ──────────────────────────────────────────
    header_vals = [str(v).strip().lower() for v in raw.iloc[header_row_idx].values]

    COL = {}
    for i, h in enumerate(header_vals):
        if "item description" in h:         COL["item_description"] = i
        elif "s.t" in h or "st%" in h:      COL["st_pct"] = i
        elif "status" in h:                 COL["status"] = i
        elif "u / s" in h or "u/s" in h:   COL["unit"] = i
        elif "price" in h:                  COL["price"] = i
        elif "mat. code" in h or "mat code" in h: COL["mat_code"] = i
        elif "material" in h and "mat" not in h:  COL["material_name"] = i
        elif h == "type" or h == "type 1":  COL["layer_type"] = i
        elif "type 2" in h:                 COL["type_2"] = i
        elif "micron" in h:    COL["micron"] = i
        elif "density" in h:   COL["density"] = i
        elif "width" in h:     COL["width"] = i

    # Fallback positions based on sample layout
    FALLBACK = {
        "item_description": 0,
        "st_pct":           4,
        "status":           5,
        "unit":             6,
        "price":            7,
        "mat_code":         8,
        "material_name":    9,
        "layer_type":       10,
        "type_2":           11,
        "micron":  12,
        "density": 13,
        "width": 15,   # column P in the file — adjust index if needed
    }
    for k, v in FALLBACK.items():
        if k not in COL:
            COL[k] = v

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

        # Skip header/meta/section rows
        if any(kw in joined_lower for kw in SKIP_KEYWORDS):
            skipped += 1
            continue

        # The item description column contains "95000100001 - CAPPY PULPY ORANGE..."
        item_desc_raw = get_col(vals, "item_description") or ""
        match = PRODUCT_ROW_PATTERN.match(item_desc_raw)
        if not match:
            skipped += 1
            continue

        product_code = match.group(1).strip()       # "95000100001"
        product_name = match.group(2).strip()       # "CAPPY PULPY ORANGE 1ltr (New)"

        mat_code_raw = get_col(vals, "mat_code")
        mat_code = _pad_material_code(mat_code_raw)  # "002012644"

        if not mat_code:
            # Product row with no material — skip (section headers etc.)
            skipped += 1
            continue

        rec = {
            "product_code":   product_code,
            "product_name":   product_name,
            "mat_code":       mat_code,          # matches stock_p1.item_code
            "material_name":  get_col(vals, "material_name"),
            "layer_type":     get_col(vals, "layer_type"),   # Printing / Lamination 1 / Lamination 2 / Lamination 3
            "type_2":         get_col(vals, "type_2"),       # Surface / Reverse
            "status":         get_col(vals, "status"),       # A / U
            "unit":           get_col(vals, "unit"),
            "micron":  _to_num(get_col(vals, "micron")),
            "density": _to_num(get_col(vals, "density")),
            "width": _to_num(get_col(vals, "width")),
        }
        records.append(rec)
        parsed += 1

    print(f"Parsed: {parsed} BOM rows | Skipped: {skipped} rows")

    if not records:
        raise ValueError("No BOM records parsed. Check column mapping or file format.")

    # ── STEP 5: BUILD DATAFRAME ─────────────────────────────────────────────
    df = pd.DataFrame(records)
    print(f"\nSample parsed data:")
    print(df.head(10).to_string())
    print(f"\nUnique products: {df['product_code'].nunique()}")
    print(f"Unique raw materials: {df['mat_code'].nunique()}")
    print(f"Layer types: {df['layer_type'].value_counts().to_dict()}")

    # ── STEP 6: LOAD TO POSTGRESQL ──────────────────────────────────────────
    print("\nConnecting to PostgreSQL...")
    engine = create_engine(
        f"postgresql+psycopg2://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"
    )
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    print("Connected!")

    print(f"Loading {len(df)} rows into '{TABLE_NAME}'...")
    df.to_sql(TABLE_NAME, engine, if_exists="replace", index=True, index_label="id")
    print("Data loaded!")

    # ── STEP 7: ADD INDEXES ─────────────────────────────────────────────────
    with engine.connect() as conn:
        for idx_sql in [
            f"CREATE INDEX IF NOT EXISTS idx_bom_product_code  ON {TABLE_NAME} (product_code)",
            f"CREATE INDEX IF NOT EXISTS idx_bom_mat_code      ON {TABLE_NAME} (mat_code)",
            f"CREATE INDEX IF NOT EXISTS idx_bom_layer_type    ON {TABLE_NAME} (layer_type)",
            f"CREATE INDEX IF NOT EXISTS idx_bom_status        ON {TABLE_NAME} (status)",
        ]:
            conn.execute(text(idx_sql))
        conn.commit()
    print("Indexes created!")

    # ── STEP 8: SAVE TIMESTAMP ──────────────────────────────────────────────
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ts_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "last_updated_product_bom.txt")
    with open(ts_file, "w") as f:
        f.write(timestamp)
    print(f"Timestamp saved: {timestamp}")

    return timestamp


# ── Run directly ────────────────────────────────────────────────────────────
if __name__ == "__main__":
    FILE_PATH = r"Z:\fin_item_list_1_cw.xls"
    load_product_bom(FILE_PATH)
