"""
PrintTech Sale Order Log — Excel to PostgreSQL
===============================================
Can be run directly:
    python load_sale_orders_to_postgres.py

Or imported by watcher.py:
    from load_sale_orders_to_postgres import load_sale_orders_report
    load_sale_orders_report("path/to/file.xls")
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
TABLE_NAME  = "sale_orders_p1"


def load_sale_orders_p1_report(file_path: str):
    """
    Load a Sale Order Log Excel file into PostgreSQL.
    Called automatically by watcher.py when a new file is detected.
    """

    print(f"\n{'='*50}")
    print(f"Loading report: {file_path}")
    print(f"Started at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*50}")

    # STEP 1: READ RAW EXCEL
    print("Reading Excel file...")
    raw = pd.read_excel(file_path, header=None, dtype=str, na_filter=False).fillna("")
    print(f"Raw shape: {raw.shape[0]} rows x {raw.shape[1]} columns")

    # STEP 2: DETECT HEADER ROW
    # Look for the row containing "O.C" and "Product" and "Status"
    header_row_idx = None
    for i, row in raw.iterrows():
        vals = [str(v).strip() for v in row.values]
        joined = " ".join(vals).lower()
        if "o.c" in joined and "product" in joined and "status" in joined:
            header_row_idx = i
            break

    if header_row_idx is None:
        raise ValueError("Could not find header row. Check your Excel file.")

    print(f"Header row found at index {header_row_idx}")

    header_vals = [str(v).strip() for v in raw.iloc[header_row_idx].values]

    # Map columns by header content
    COL = {}
    for i, h in enumerate(header_vals):
        hl = h.lower()
        if "o.c #" in hl or (hl == "o.c"):                    COL["oc_no"] = i
        elif "o.c date" in hl or hl == "o.c date":            COL["oc_date"] = i
        elif "cus.po" in hl or "po no" in hl:                 COL["cus_po_no"] = i
        elif hl == "code":                                     COL["code"] = i
        elif "product name" in hl:                             COL["product_name"] = i
        elif "dlv" in hl and "date" in hl:                    COL["dlv_date"] = i
        elif "remark" in hl:                                   COL["remarks"] = i
        elif hl == "rate":                                     COL["rate"] = i
        elif "pcs qty" in hl:                                  COL["pcs_qty"] = i
        elif "disp. pcs" in hl or "disp pcs" in hl:           COL["disp_pcs"] = i
        elif "bal. pcs" in hl or "bal pcs" in hl:             COL["bal_pcs"] = i
        elif "order qty" in hl:                                COL["order_qty_kg"] = i
        elif hl == "dispatch":                                 COL["dispatch_kg"] = i
        elif hl == "balance":                                  COL["balance_kg"] = i
        elif "over due" in hl or "overdue" in hl:             COL["overdue_days"] = i
        elif hl == "status":                                   COL["status"] = i
        elif "client code" in hl:                             COL["client_code"] = i
        elif "prod. line" in hl or "prod line" in hl:         COL["prod_line"] = i

    # Fallback column positions (from screenshot: row 9 = index ~8)
    FALLBACK = {
        "oc_no": 0, "oc_date": 1, "cus_po_no": 2, "code": 3,
        "product_name": 4, "dlv_date": 5, "remarks": 6, "rate": 7,
        "pcs_qty": 8, "disp_pcs": 9, "bal_pcs": 10, "order_qty_kg": 11,
        "dispatch_kg": 12, "balance_kg": 13, "overdue_days": 14,
        "status": 15, "client_code": 16, "prod_line": 17,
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

    def to_num(v):
        if v is None:
            return None
        v = str(v).replace(",", "").replace(" ", "")
        try:
            return float(v)
        except:
            return None

    # STEP 3: PARSE ROWS
    print("Parsing rows...")

    # O.C # pattern: 8-digit number e.g. 26040545
    oc_pattern = re.compile(r'^\d{7,9}$')
    # Customer header pattern: e.g. "AC030324 - BECKITT BENCKISER PAKISTAN LIMITED"
    # Also handles: "010200030003 - CANDYLAND (GRAVIOUR)"
    customer_pattern = re.compile(r'^([A-Z0-9]{5,15})\s*-\s*(.+)$')

    SKIP_KEYWORDS = [
        "printech packages", "sale order listing", "from date", "to date",
        "o.c #", "o.c date", "printed date", "printed time",
        "powered by", "www.intellects", "administrator",
    ]

    records = []
    current_salesman_name    = ""
    current_registration     = ""   # "Registered" or "Un-Registered"
    current_customer_code    = ""
    current_customer_name    = ""
    skipped = 0
    parsed  = 0

    def make_record(row_type, vals, label=None):
        return {
            "row_type":            row_type,
            "salesman_name":       current_salesman_name,
            "registration_type":   current_registration,
            "customer_code":       current_customer_code,
            "customer_name":       current_customer_name,
            "oc_no":               None,
            "oc_date":             None,
            "cus_po_no":           None,
            "order_channel":       None,   # parsed from cus_po_no
            "code":                None,
            "product_name":        None,
            "dlv_date":            None,
            "remarks":             None,
            "rate":                to_num(get(vals, "rate")),
            "pcs_qty":             to_num(get(vals, "pcs_qty")),
            "disp_pcs":            to_num(get(vals, "disp_pcs")),
            "bal_pcs":             to_num(get(vals, "bal_pcs")),
            "order_qty_kg":        to_num(get(vals, "order_qty_kg")),
            "dispatch_kg":         to_num(get(vals, "dispatch_kg")),
            "balance_kg":          to_num(get(vals, "balance_kg")),
            "overdue_days":        to_num(get(vals, "overdue_days")),
            "status":              None,
            "client_code":         None,
            "prod_line":           None,
            "line_label":          label or row_type,
        }

    def parse_order_channel(cus_po_val):
        """
        If cus_po_no is verbal/email/whatsapp/etc., treat as order channel.
        Otherwise it's an actual PO number — channel is 'po'.
        """
        if cus_po_val is None:
            return cus_po_val, None
        v = cus_po_val.strip().lower()
        CHANNELS = {"verbal", "email", "whatsapp", "fax", "phone", "sms", "call"}
        if v in CHANNELS:
            return None, v          # no PO number, just a channel
        return cus_po_val, "po"     # actual PO number, channel = po

    for i, row in raw.iterrows():
        if i <= header_row_idx:
            continue

        vals = [str(v).strip() for v in row.values]
        col0 = vals[0] if vals else ""

        non_empty = [v for v in vals if v not in ("", "nan")]
        if not non_empty:
            continue

        joined_lower = " ".join(non_empty).lower()

        # Skip header/title rows
        if any(kw in joined_lower for kw in SKIP_KEYWORDS):
            skipped += 1
            continue

        # ── GRAND TOTAL ──
        if "grand total" in joined_lower:
            rec = make_record("grand_total", vals, "Grand Total")
            rec["customer_code"] = None
            rec["customer_name"] = "ALL"
            rec["salesman_name"] = None
            records.append(rec)
            parsed += 1
            continue

        # ── SALESMAN TOTAL ──
        if "salesman total" in joined_lower:
            records.append(make_record("salesman_total", vals, "Salesman Total"))
            parsed += 1
            continue

        # ── CUSTOMER TOTAL ──
        # Appears as "Total" in the remarks/col-G area with no O.C #
        col6 = vals[6].strip() if len(vals) > 6 else ""
        col5 = vals[5].strip() if len(vals) > 5 else ""
        if col0 == "" and (col6.lower() == "total" or col5.lower() == "total"):
            records.append(make_record("customer_total", vals, "Customer Total"))
            parsed += 1
            continue

        # ── REGISTRATION TYPE HEADER ── e.g. "Registered" / "Un-Registered"
        if col0.lower() in ("registered", "un-registered", "unregistered"):
            current_registration = col0
            continue

        # ── SALESMAN HEADER ── bold name row, col0 non-empty, no digits, no dash
        # Salesman names are all-caps like "ABDUL RAUF", "SYED ZAFAR ALI SHAH"
        if (
            col0
            and col0 == col0.upper()
            and not any(c.isdigit() for c in col0)
            and "-" not in col0
            and len(non_empty) == 1       # salesman header row has only 1 non-empty cell
        ):
            current_salesman_name = col0
            current_registration  = ""    # reset for next salesman block
            current_customer_code = ""
            current_customer_name = ""
            continue

        # ── CUSTOMER HEADER ── e.g. "AC030324 - BECKITT BENCKISER..."
        m = customer_pattern.match(col0)
        if m and len(non_empty) <= 2:     # customer header rows have very few non-empty cells
            current_customer_code = m.group(1).strip()
            current_customer_name = m.group(2).strip()
            rec = make_record("customer_header", vals, f"{current_customer_code} - {current_customer_name}")
            rec["customer_code"] = current_customer_code
            rec["customer_name"] = current_customer_name
            records.append(rec)
            parsed += 1
            continue

        # ── ORDER ROW ── O.C # is a 7-9 digit number
        if oc_pattern.match(col0):
            cus_po_raw = get(vals, "cus_po_no")
            cus_po, channel = parse_order_channel(cus_po_raw)

            rec = make_record("order", vals, col0)
            rec["oc_no"]         = col0
            rec["oc_date"]       = get(vals, "oc_date")
            rec["cus_po_no"]     = cus_po
            rec["order_channel"] = channel
            rec["code"]          = get(vals, "code")
            rec["product_name"]  = get(vals, "product_name")
            rec["dlv_date"]      = get(vals, "dlv_date")
            rec["remarks"]       = get(vals, "remarks")
            rec["status"]        = get(vals, "status")
            rec["client_code"]   = get(vals, "client_code")
            rec["prod_line"]     = get(vals, "prod_line")
            # overdue_days: negative = overdue, positive = days remaining
            rec["overdue_days"]  = to_num(get(vals, "overdue_days"))
            records.append(rec)
            parsed += 1
            continue

        # ── CONTINUATION ROW ── Same O.C #, additional product lines (col0 empty, has product data)
        # These rows have code/product_name but no O.C #
        if col0 == "" and get(vals, "code") and get(vals, "product_name"):
            rec = make_record("order_continuation", vals, "continuation")
            rec["code"]         = get(vals, "code")
            rec["product_name"] = get(vals, "product_name")
            rec["dlv_date"]     = get(vals, "dlv_date")
            rec["remarks"]      = get(vals, "remarks")
            rec["status"]       = get(vals, "status")
            rec["client_code"]  = get(vals, "client_code")
            rec["prod_line"]    = get(vals, "prod_line")
            rec["overdue_days"] = to_num(get(vals, "overdue_days"))
            records.append(rec)
            parsed += 1
            continue

        skipped += 1

    print(f"Parsed: {parsed} rows | Skipped: {skipped} rows")

    # STEP 4: BUILD DATAFRAME
    df = pd.DataFrame(records)

    # Parse dates
    df["oc_date"]  = pd.to_datetime(df["oc_date"],  errors="coerce")
    df["dlv_date"] = pd.to_datetime(df["dlv_date"], errors="coerce")

    print(f"Final DataFrame: {len(df)} rows")
    print(df["row_type"].value_counts().to_string())

    # STEP 5: LOAD TO POSTGRESQL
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

    # STEP 6: ADD INDEXES
    with engine.connect() as conn:
        for idx_sql in [
            f'CREATE INDEX IF NOT EXISTS idx_so_p1_row_type        ON {TABLE_NAME} (row_type)',
            f'CREATE INDEX IF NOT EXISTS idx_so_p1_salesman        ON {TABLE_NAME} (salesman_name)',
            f'CREATE INDEX IF NOT EXISTS idx_so_p1_customer_code   ON {TABLE_NAME} (customer_code)',
            f'CREATE INDEX IF NOT EXISTS idx_so_p1_customer_name   ON {TABLE_NAME} (customer_name)',
            f'CREATE INDEX IF NOT EXISTS idx_so_p1_oc_no           ON {TABLE_NAME} (oc_no)',
            f'CREATE INDEX IF NOT EXISTS idx_so_p1_oc_date         ON {TABLE_NAME} (oc_date)',
            f'CREATE INDEX IF NOT EXISTS idx_so_p1_status          ON {TABLE_NAME} (status)',
            f'CREATE INDEX IF NOT EXISTS idx_so_p1_registration    ON {TABLE_NAME} (registration_type)',
            f'CREATE INDEX IF NOT EXISTS idx_so_p1_overdue         ON {TABLE_NAME} (overdue_days)',
        ]:
            conn.execute(text(idx_sql))
        conn.commit()
    print("Indexes created!")

    # STEP 7: SAVE TIMESTAMP
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    timestamp_file = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "last_updated_sale_orders_p1.txt"
    )
    with open(timestamp_file, "w") as f:
        f.write(timestamp)
    print(f"Timestamp saved: {timestamp}")

    return timestamp


# ── Run directly ──
if __name__ == "__main__":
    FILE_PATH = r"Z:\fin_saleorderlog.xls"
    load_sale_orders_p1_report(FILE_PATH)
