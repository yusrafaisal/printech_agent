"""
PrintTech Product List (Finished Product Master) — Excel to PostgreSQL
======================================================================
Loads product_list.xlsx into the product_list table.
Columns: ItemCode, Item, AlternateName, FileNo, Client_Code,
         Item_Unit, CustomerCode, Pvt_item, In_Active

Run directly:
    python load_product_list_to_postgres.py

Or import:
    from load_product_list_to_postgres import load_product_list
    load_product_list("path/to/product_list.xlsx")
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
TABLE_NAME  = "product_list"


def load_product_list(file_path: str):
    print(f"\n{'='*50}")
    print(f"Loading Product List: {file_path}")
    print(f"Started at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*50}")

    # ── STEP 1: READ ────────────────────────────────────────────────────────
    print("Reading Excel file...")
    df = pd.read_excel(file_path, dtype=str, na_filter=False).fillna("")

    print(f"Raw shape: {df.shape}")
    print(f"Columns found: {list(df.columns)}")

    # ── STEP 2: NORMALIZE COLUMN NAMES ─────────────────────────────────────
    df.columns = [c.strip().lower().replace(" ", "_").replace("-", "_") for c in df.columns]

    rename_map = {
        "itemcode":      "product_code",
        "item":          "product_name",
        "alternatename": "alternate_name",
        "fileno":        "file_no",
        "client_code":   "client_code",
        "item_unit":     "item_unit",
        "customercode":  "customer_code",
        "pvt_item":      "pvt_item",
        "in_active":     "in_active",
    }
    df.rename(columns=rename_map, inplace=True)

    # ── STEP 3: PAD PRODUCT CODE TO 11 DIGITS ──────────────────────────────
    df["product_code"] = df["product_code"].apply(
        lambda x: str(x).strip().zfill(11) if str(x).strip().isdigit() else str(x).strip()
    )

    # ── STEP 4: CLEAN BOOLEAN ───────────────────────────────────────────────
    if "in_active" in df.columns:
        df["in_active"] = df["in_active"].str.strip().str.upper().map(
            {"TRUE": True, "FALSE": False, "1": True, "0": False}
        )

    # ── STEP 5: DROP EMPTY ROWS ─────────────────────────────────────────────
    df = df[df["product_code"].str.strip() != ""]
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
            f"CREATE INDEX IF NOT EXISTS idx_pl_product_code  ON {TABLE_NAME} (product_code)",
            f"CREATE INDEX IF NOT EXISTS idx_pl_product_name  ON {TABLE_NAME} (product_name)",
            f"CREATE INDEX IF NOT EXISTS idx_pl_client_code   ON {TABLE_NAME} (client_code)",
            f"CREATE INDEX IF NOT EXISTS idx_pl_in_active     ON {TABLE_NAME} (in_active)",
        ]:
            conn.execute(text(idx_sql))
        conn.commit()
    print("Indexes created!")

    # ── STEP 8: TIMESTAMP ────────────────────────────────────────────────────
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ts_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "last_updated_product_list.txt")
    with open(ts_file, "w") as f:
        f.write(timestamp)
    print(f"Timestamp saved: {timestamp}")

    return timestamp


if __name__ == "__main__":
    FILE_PATH = r"Z:\product_list.xlsx"   # adjust to actual path
    load_product_list(FILE_PATH)
