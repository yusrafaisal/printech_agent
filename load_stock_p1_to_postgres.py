"""
PrintTech Item Trial Balance (Plant 1) — Excel to PostgreSQL
=============================================================
Can be run directly:
    python load_stock_p1_to_postgres.py

Or imported by watcher.py:
    from load_stock_p1_to_postgres import load_stock_p1_report
    load_stock_p1_report("path/to/file.xlsx")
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
TABLE_NAME  = "stock_p1"

# Area header pattern: e.g. "00 - TRANSIT", "01 - MAIN STORE (SITE)"
AREA_PATTERN = re.compile(r'^\d{2}\s*-\s*.+')

SKIP_KEYWORDS = [
    "printech packages", "item trial balance", "from ", "quantity in unit",
    "area wise", "include un-posted", "grn no.", "item description",
    "printed date", "printed time", "powered by", "www.intellects",
]


def _to_num(v):
    if v is None:
        return None
    v = str(v).replace(",", "").strip()
    try:
        return float(v)
    except Exception:
        return None


def load_stock_p1_report(file_path: str):
    """
    Parse the Item Trial Balance Excel for Plant 1 and load into PostgreSQL.
    Called automatically by watcher.py when the file changes.
    """

    print(f"\n{'='*50}")
    print(f"Loading stock report (P1): {file_path}")
    print(f"Started at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*50}")

    # ── STEP 1: READ RAW EXCEL ──────────────────────────────────────────────
    print("Reading Excel file...")
    raw = pd.read_excel(file_path, header=None, dtype=str, na_filter=False).fillna("")
    print(f"Raw shape: {raw.shape[0]} rows x {raw.shape[1]} cols")

    # ── STEP 2: FIND HEADER ROW ─────────────────────────────────────────────
    header_row_idx = None
    for i, row in raw.iterrows():
        vals = [str(v).strip() for v in row.values]
        joined = " ".join(vals).lower()
        if "item description" in joined and "grn no" in joined and "opening" in joined:
            header_row_idx = i
            break

    if header_row_idx is None:
        raise ValueError("Could not find header row. Check the Excel file.")

    print(f"Header row found at index {header_row_idx}")

    # Map column names to indices from the header row
    header_vals = [str(v).strip().lower() for v in raw.iloc[header_row_idx].values]

    COL = {}
    for i, h in enumerate(header_vals):
        if "item description" in h:  COL["item_description"] = i
        elif "grn no" in h:          COL["grn_no"] = i
        elif "grn date" in h:        COL["grn_date"] = i
        elif "days" in h:            COL["days"] = i
        elif "opening" in h:         COL["opening"] = i
        elif "receipt" in h:         COL["receipt"] = i
        elif "issue" in h:           COL["issue"] = i
        elif "closing" in h:         COL["closing"] = i
        elif "area" in h:            COL["area"] = i
        elif "item group" in h:      COL["item_group"] = i
        elif "sub-category" in h or "sub category" in h: COL["sub_category"] = i

    COL["item_description"] = 1

    # Fallback column positions (matches the sample data layout)
    FALLBACK = {
        "item_description": 2,
        "grn_no":           4,
        "grn_date":         5,
        "days":             6,
        "opening":          7,
        "receipt":          8,
        "issue":            9,
        "closing":          10,
        "area":             11,
        "item_group":       12,
        "sub_category":     13,
    }
    for k, v in FALLBACK.items():
        if k not in COL:
            COL[k] = v

    def get(vals, key):
        idx = COL.get(key)
        if idx is None or idx >= len(vals):
            return None
        v = str(vals[idx]).strip()
        return v if v not in ("", "nan") else None

    # ── STEP 3: PARSE ROWS ──────────────────────────────────────────────────
    print("Parsing rows...")

    # Item code pattern: 9-digit numeric code e.g. "002023212"
    item_code_pattern = re.compile(r'^\d{9}$')

    records = []
    current_area = ""
    skipped = 0
    parsed = 0

    for i, row in raw.iterrows():
        if i <= header_row_idx:
            continue

        vals = [str(v).strip() for v in row.values]
        col0 = vals[0] if vals else ""

        non_empty = [v for v in vals if v not in ("", "nan")]
        if not non_empty:
            continue

        joined_lower = " ".join(non_empty).lower()

        # Skip header/meta rows
        if any(kw in joined_lower for kw in SKIP_KEYWORDS):
            skipped += 1
            continue

        # ── Area header row (e.g. "01 - MAIN STORE (SITE)") ──
        if AREA_PATTERN.match(col0):
            current_area = col0
            skipped += 1
            continue

        # ── Grand Total row ──
        if "grand total" in joined_lower:
            rec = {
                "row_type":        "grand_total",
                "item_code":       None,
                "item_description": "Grand Total",
                "grn_no":          None,
                "grn_date":        None,
                "days":            None,
                "opening":         _to_num(get(vals, "opening")),
                "receipt":         _to_num(get(vals, "receipt")),
                "issue":           _to_num(get(vals, "issue")),
                "closing":         _to_num(get(vals, "closing")),
                "area":            None,
                "item_group":      None,
                "sub_category":    None,
            }
            records.append(rec)
            parsed += 1
            continue

        # ── Area Total row (contains "Total" in the row, no item code) ──
        if "total" in joined_lower and not item_code_pattern.match(col0):
            rec = {
                "row_type":        "area_total",
                "item_code":       None,
                "item_description": f"Total - {current_area}",
                "grn_no":          None,
                "grn_date":        None,
                "days":            None,
                "opening":         _to_num(get(vals, "opening")),
                "receipt":         _to_num(get(vals, "receipt")),
                "issue":           _to_num(get(vals, "issue")),
                "closing":         _to_num(get(vals, "closing")),
                "area":            current_area,
                "item_group":      None,
                "sub_category":    None,
            }
            records.append(rec)
            parsed += 1
            continue

        # ── Item row ──
        if item_code_pattern.match(col0):
            # Area can come from the row itself or from current_area tracker
            area_val = get(vals, "area") or current_area
            rec = {
                "row_type":        "item",
                "item_code":       col0,
                "item_description": get(vals, "item_description"),
                "grn_no":          get(vals, "grn_no"),
                "grn_date":        get(vals, "grn_date"),
                "days":            _to_num(get(vals, "days")),
                "opening":         _to_num(get(vals, "opening")),
                "receipt":         _to_num(get(vals, "receipt")),
                "issue":           _to_num(get(vals, "issue")),
                "closing":         _to_num(get(vals, "closing")),
                "area":            area_val,
                "item_group":      get(vals, "item_group"),
                "sub_category":    get(vals, "sub_category"),
            }
            records.append(rec)
            parsed += 1
            continue

        skipped += 1

    print(f"Parsed: {parsed} rows | Skipped: {skipped} rows")

    # ── STEP 4: BUILD DATAFRAME ─────────────────────────────────────────────
    df = pd.DataFrame(records)
    df["grn_date"] = pd.to_datetime(df["grn_date"], errors="coerce", dayfirst=True, format="mixed")
    print(f"Final DataFrame: {len(df)} rows")
    print(df["row_type"].value_counts().to_string())

    # ── STEP 5: LOAD TO POSTGRESQL ──────────────────────────────────────────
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

    # ── STEP 6: ADD INDEXES ─────────────────────────────────────────────────
    with engine.connect() as conn:
        for idx_sql in [
            f"CREATE INDEX IF NOT EXISTS idx_sp1_row_type    ON {TABLE_NAME} (row_type)",
            f"CREATE INDEX IF NOT EXISTS idx_sp1_item_code   ON {TABLE_NAME} (item_code)",
            f"CREATE INDEX IF NOT EXISTS idx_sp1_item_desc   ON {TABLE_NAME} (item_description)",
            f"CREATE INDEX IF NOT EXISTS idx_sp1_area        ON {TABLE_NAME} (area)",
            f"CREATE INDEX IF NOT EXISTS idx_sp1_item_group  ON {TABLE_NAME} (item_group)",
            f"CREATE INDEX IF NOT EXISTS idx_sp1_sub_cat     ON {TABLE_NAME} (sub_category)",
            f"CREATE INDEX IF NOT EXISTS idx_sp1_grn_date    ON {TABLE_NAME} (grn_date)",
        ]:
            conn.execute(text(idx_sql))
        conn.commit()
    print("Indexes created!")

    # ── STEP 7: SAVE TIMESTAMP ──────────────────────────────────────────────
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ts_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "last_updated_stock_p1.txt")
    with open(ts_file, "w") as f:
        f.write(timestamp)
    print(f"Timestamp saved: {timestamp}")

    return timestamp


# ── Run directly ────────────────────────────────────────────────────────────
if __name__ == "__main__":
    FILE_PATH = r"Z:\fin_itemtrialbalance_52.xls"
    load_stock_p1_report(FILE_PATH)