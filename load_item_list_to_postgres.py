"""
PrintTech Item List (Raw Material Master) — Excel to PostgreSQL
===============================================================
Loads item_list.xlsx into the item_list table.
Columns: ItemCode, Item, Sale_Unit, SubCategory, Supplier,
         ItemGroup, CostCentre, Category, Micron, Density, CWC_Size

Run directly:
    python load_item_list_to_postgres.py

Or import:
    from load_item_list_to_postgres import load_item_list
    load_item_list("path/to/item_list.xlsx")
"""

import pandas as pd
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
TABLE_NAME  = "item_list"


def load_item_list(file_path: str):
    print(f"\n{'='*50}")
    print(f"Loading Item List: {file_path}")
    print(f"Started at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*50}")

    # ── STEP 1: READ ────────────────────────────────────────────────────────
    print("Reading Excel file...")
    df = pd.read_excel(file_path, dtype=str, na_filter=False).fillna("")

    print(f"Raw shape: {df.shape}")
    print(f"Columns found: {list(df.columns)}")

    # ── STEP 2: NORMALIZE COLUMN NAMES ─────────────────────────────────────
    df.columns = [c.strip().lower().replace(" ", "_").replace("-", "_") for c in df.columns]

    # Expected columns after normalization:
    # itemcode, item, sale_unit, subcategory, supplier,
    # itemgroup, costcentre, category, micron, density, cwc_size

    rename_map = {
        "itemcode":   "item_code",
        "item":       "item_name",
        "sale_unit":  "sale_unit",
        "subcategory":"sub_category",
        "supplier":   "supplier",
        "itemgroup":  "item_group",
        "costcentre": "cost_centre",
        "category":   "category",
        "micron":     "micron",
        "density":    "density",
        "cwc_size":   "cwc_size",
    }
    df.rename(columns=rename_map, inplace=True)

    # ── STEP 3: PAD ITEM CODE TO 9 DIGITS ──────────────────────────────────
    # item_list has codes like "2008121" — pad to "002008121" to match stock_p1 and product_bom
    df["item_code"] = df["item_code"].apply(
        lambda x: str(x).strip().zfill(9) if str(x).strip().isdigit() else str(x).strip()
    )

    # ── STEP 4: NUMERIC COLUMNS ─────────────────────────────────────────────
    for col in ["micron", "density", "cwc_size"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col].str.replace(",", ""), errors="coerce")

    # ── STEP 5: DROP EMPTY ROWS ─────────────────────────────────────────────
    df = df[df["item_code"].str.strip() != ""]
    print(f"Rows after cleanup: {len(df)}")
    print(df.head(5).to_string())

    # ── STEP 6: LOAD TO POSTGRES ─────────────────────────────────────────────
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

    # ── STEP 7: INDEXES ──────────────────────────────────────────────────────
    with engine.connect() as conn:
        for idx_sql in [
            f"CREATE INDEX IF NOT EXISTS idx_il_item_code   ON {TABLE_NAME} (item_code)",
            f"CREATE INDEX IF NOT EXISTS idx_il_item_name   ON {TABLE_NAME} (item_name)",
            f"CREATE INDEX IF NOT EXISTS idx_il_item_group  ON {TABLE_NAME} (item_group)",
            f"CREATE INDEX IF NOT EXISTS idx_il_sub_cat     ON {TABLE_NAME} (sub_category)",
        ]:
            conn.execute(text(idx_sql))
        conn.commit()
    print("Indexes created!")

    # ── STEP 8: TIMESTAMP ────────────────────────────────────────────────────
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ts_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "last_updated_item_list.txt")
    with open(ts_file, "w") as f:
        f.write(timestamp)
    print(f"Timestamp saved: {timestamp}")

    return timestamp


if __name__ == "__main__":
    FILE_PATH = r"Z:\item_list.xlsx"   # adjust to actual path
    load_item_list(FILE_PATH)
