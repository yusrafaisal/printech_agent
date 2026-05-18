"""
PrintTech Aging Receivables — Excel to PostgreSQL
==================================================
Can be run directly:
    python load_to_postgres.py

Or imported by watcher.py:
    from load_to_postgres import load_report
    load_report("path/to/file.xls")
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
TABLE_NAME  = "aging_receivables"


def load_receivables_report(file_path: str):
    """
    Load an aging receivables Excel file into PostgreSQL.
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

    # STEP 2: DETECT COLUMN POSITIONS
    header_row_idx = None
    for i, row in raw.iterrows():
        vals = [str(v).strip() for v in row.values]
        joined = " ".join(vals).lower()
        if "invoice" in joined and "balance" in joined and "salesman" in joined:
            header_row_idx = i
            break

    if header_row_idx is None:
        raise ValueError("Could not find header row. Check your Excel file.")

    print(f"Header row found at index {header_row_idx}")
    
    header_vals = [str(v).strip() for v in raw.iloc[header_row_idx].values]
    header_vals2 = (
        [str(v).strip() for v in raw.iloc[header_row_idx + 1].values]
        if header_row_idx + 1 < len(raw)
        else [""] * len(header_vals)
    )
    merged_headers = [f"{header_vals[i]} {header_vals2[i]}".strip() for i in range(len(header_vals))]

    COL = {}
    for i, h in enumerate(merged_headers):
        hl = h.lower()
        if "invoice" in hl and "no" in hl:            COL["invoice_no"] = i
        elif "invoice" in hl and "date" in hl:        COL["invoice_date"] = i
        elif "gst" in hl:                             COL["gst_inv_no"] = i
        elif "credit" in hl and "day" in hl:          COL["credit_days"] = i
        elif "due" in hl and "day" in hl:             COL["due_days"] = i
        elif "invoice" in hl and "amount" in hl:      COL["invoice_amount"] = i
        elif "due" in hl and "amount" in hl:          COL["due_amount"] = i
        elif "0-30" in hl or "0 30" in hl:           COL["days_0_30"] = i
        elif "31-60" in hl or "31 60" in hl:         COL["days_31_60"] = i
        elif "61-90" in hl or "61 90" in hl:         COL["days_61_90"] = i
        elif "over 90" in hl or "90 day" in hl:      COL["over_90_days"] = i
        elif "balance" in hl:                         COL["balance"] = i
        elif "code" in hl and "customer" not in hl and "salesman" not in hl and "s." not in hl:
            COL["customer_code"] = i
        elif "customer" in hl and "total" not in hl: COL["customer_name"] = i
        elif "s. code" in hl or "s.code" in hl or ("s." in hl and "code" in hl):
            COL["salesman_code"] = i
        elif "salesman" in hl:                        COL["salesman_name"] = i
        elif "1-7" in hl or "1 7" in hl:             COL["days_1_7"] = i
        elif "8-14" in hl or "8 14" in hl:           COL["days_8_14"] = i
        elif "15-21" in hl or "15 21" in hl:         COL["days_15_21"] = i
        elif "21-28" in hl or "21 28" in hl:         COL["days_21_28"] = i
        elif "remark" in hl or "reason" in hl:        COL["remarks"] = i

    FALLBACK = {
        "invoice_no": 0, "invoice_date": 1, "gst_inv_no": 3,
        "credit_days": 4, "due_days": 5, "invoice_amount": 6,
        "due_amount": 7, "days_0_30": 8, "days_31_60": 9,
        "days_61_90": 10, "over_90_days": 11, "balance": 12,
        "customer_code": 13, "customer_name": 14, "salesman_code": 15,
        "salesman_name": 16, "days_1_7": 17, "days_8_14": 18,
        "days_15_21": 19, "days_21_28": 20, "remarks": 21,
    }
    for k, v in FALLBACK.items():
        if k not in COL:
            COL[k] = v

    for k, v in FALLBACK.items():
        if k not in COL:
            COL[k] = v


    def get(vals, key):
        idx = COL.get(key)
        if idx is None or idx >= len(vals):
            return None
        v = str(vals[idx]).strip()
        return v if v not in ("", "nan") else None

    def get_invoice_date(vals):
        """Scan cols 1 and 2 for a date value — handles Continental Biscuits column shift."""
        date_pattern = re.compile(r'^\d{1,2}[-/]\w{3,9}[-/]\d{2,4}$|^\d{4}-\d{2}-\d{2}$')
        for idx in [COL.get("invoice_date", 1), 1, 2]:
            if idx is None or idx >= len(vals):
                continue
            v = str(vals[idx]).strip()
            if v not in ("", "nan") and date_pattern.match(v):
                return v
        return None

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

    invoice_pattern = re.compile(r'^\d{6,8}-\d+$')
    customer_code_pattern = re.compile(r'^(AC\d+)\s*-\s*(.+)$')

    SKIP_KEYWORDS = [
        "printech packages", "aging receivables", "as on", "detailed",
        "invoice no", "invoice date", "printed date", "printed time",
        "powered by", "system :", "financial", "administrator",
        "www.intellects", "1-7 days", "8-14 days", "15-21 days",
    ]

    records = []
    current_customer_code = ""
    current_customer_name = ""
    current_salesman_code = ""
    current_salesman_name = ""
    skipped = 0
    parsed = 0

    def make_record(row_type, vals, label=None):
        return {
            "row_type":       row_type,
            "invoice_no":     None,
            "invoice_date":   None,
            "gst_inv_no":     None,
            "credit_days":    None,
            "due_days":       None,
            "invoice_amount": to_num(get(vals, "invoice_amount")),
            "due_amount":     to_num(get(vals, "due_amount")),
            "days_0_30":      to_num(get(vals, "days_0_30")),
            "days_31_60":     to_num(get(vals, "days_31_60")),
            "days_61_90":     to_num(get(vals, "days_61_90")),
            "over_90_days":   to_num(get(vals, "over_90_days")),
            "balance":        to_num(get(vals, "balance")),
            "customer_code":  current_customer_code,
            "customer_name":  current_customer_name,
            "salesman_code":  current_salesman_code,
            "salesman_name":  current_salesman_name,
            "days_1_7":       to_num(get(vals, "days_1_7")),
            "days_8_14":      to_num(get(vals, "days_8_14")),
            "days_15_21":     to_num(get(vals, "days_15_21")),
            "days_21_28":     to_num(get(vals, "days_21_28")),
            "remarks":        None,
            "line_label":     label or row_type,
            "section_label":  None,   # will be set per row
        }

    for i, row in raw.iterrows():
        vals = [str(v).strip() for v in row.values]
        col0 = vals[0] if vals else ""

        non_empty = [v for v in vals if v not in ("", "nan")]
        if not non_empty:
            continue

        joined_lower = " ".join(non_empty).lower()
        if any(kw in joined_lower for kw in SKIP_KEYWORDS):
            skipped += 1
            continue

        if re.match(r'^\d{4}$', col0) and len(non_empty) >= 2:
            col1 = vals[1] if len(vals) > 1 else ""
            if col1 and not col1.replace(',', '').replace('.', '').replace('-', '').isdigit():
                current_salesman_code = col0
                current_salesman_name = col1
                continue

        m = customer_code_pattern.match(col0)
        if m:
            current_customer_code = m.group(1).strip()
            current_customer_name = m.group(2).strip()
            # Insert a zero-invoice placeholder so this customer appears in queries
            rec = make_record("customer_header", vals, f"{current_customer_code} - {current_customer_name}")
            rec["customer_code"] = current_customer_code
            rec["customer_name"] = current_customer_name
            rec["invoice_amount"] = 0
            rec["due_amount"] = 0
            records.append(rec)
            parsed += 1
            continue

        if "grand total" in joined_lower:
            print(f"DEBUG grand total row vals: {vals[:6]}")

        col2_val = vals[2].strip() if len(vals) > 2 else ""
        col3_val = vals[3].strip() if len(vals) > 3 else ""
        if (
            col0.lower() in ("grand total",)
            or col2_val.lower() in ("grand total",)
            or col3_val.lower() in ("grand total",)
        ):
            rec = make_record("grand_total", vals, "Grand Total")
            rec["customer_name"] = "ALL CUSTOMERS"
            rec["customer_code"] = None
            rec["salesman_code"] = None
            rec["salesman_name"] = None
            records.append(rec)
            parsed += 1
            continue

        if "salesman total" in col0.lower() or (len(vals) > 2 and "salesman total" in vals[2].lower()):
            records.append(make_record("salesman_total", vals, "Salesman Total"))
            parsed += 1
            continue

        col2 = vals[2].strip() if len(vals) > 2 else ""
        if col2.lower() in ("customer total",) or col0.lower() in ("customer total",):
            records.append(make_record("customer_total", vals, "Customer Total"))
            parsed += 1
            continue

        if col2.strip() in ("Total", " Total") or col0.strip() in ("Total", " Total"):
            records.append(make_record("subtotal", vals, "Subtotal"))
            parsed += 1
            continue

        if invoice_pattern.match(col0):
            rec = make_record("invoice", vals, col0)
            rec["invoice_no"]     = col0
            rec["invoice_date"]   = vals[1] if vals[1] not in ("", "nan") else vals[2] if len(vals) > 2 else None
            rec["gst_inv_no"]     = get(vals, "gst_inv_no")
            rec["credit_days"]    = to_num(get(vals, "credit_days"))
            rec["due_days"]       = to_num(get(vals, "due_days"))
            reason                = get(vals, "remarks")   # "Reason" column
            rec["remarks"]        = reason
            rec["section_label"]  = reason.strip() if reason else None  # ← e.g. "1 %", "Annexure I"
            rec["customer_code"]  = current_customer_code or get(vals, "customer_code")
            rec["customer_name"]  = current_customer_name or get(vals, "customer_name")
            rec["salesman_code"]  = current_salesman_code or get(vals, "salesman_code")
            rec["salesman_name"]  = current_salesman_name or get(vals, "salesman_name")
            records.append(rec)
            parsed += 1
            continue

        has_financial_data = any(
            to_num(get(vals, col)) is not None
            for col in ["invoice_amount", "due_amount", "balance"]
        )
        if has_financial_data and col0 not in ("", "nan"):
            rec = make_record("special_entry", vals, col0)
            rec["invoice_date"]  = get(vals, "invoice_date")
            rec["gst_inv_no"]    = get(vals, "gst_inv_no")
            rec["credit_days"]   = to_num(get(vals, "credit_days"))
            rec["due_days"]      = to_num(get(vals, "due_days"))
            rec["remarks"]       = get(vals, "remarks")
            rec["customer_code"] = current_customer_code or get(vals, "customer_code")
            rec["customer_name"] = current_customer_name or get(vals, "customer_name")
            rec["salesman_code"] = current_salesman_code or get(vals, "salesman_code")
            rec["salesman_name"] = current_salesman_name or get(vals, "salesman_name")
            records.append(rec)
            parsed += 1
            continue

        skipped += 1

    print(f"Parsed: {parsed} rows | Skipped: {skipped} rows")

    # STEP 4: BUILD DATAFRAME
    df = pd.DataFrame(records)
    df["invoice_date"] = pd.to_datetime(df["invoice_date"], errors="coerce")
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
            f'CREATE INDEX IF NOT EXISTS idx_row_type ON {TABLE_NAME} (row_type)',
            f'CREATE INDEX IF NOT EXISTS idx_customer_code ON {TABLE_NAME} (customer_code)',
            f'CREATE INDEX IF NOT EXISTS idx_customer_name ON {TABLE_NAME} (customer_name)',
            f'CREATE INDEX IF NOT EXISTS idx_salesman_name ON {TABLE_NAME} (salesman_name)',
            f'CREATE INDEX IF NOT EXISTS idx_invoice_no ON {TABLE_NAME} (invoice_no)',
            f'CREATE INDEX IF NOT EXISTS idx_invoice_date ON {TABLE_NAME} (invoice_date)',
        ]:
            conn.execute(text(idx_sql))
        conn.commit()
    print("Indexes created!")

    # STEP 7: SAVE LAST UPDATED TIMESTAMP
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    timestamp_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "last_updated.txt")
    with open(timestamp_file, "w") as f:
        f.write(timestamp)
    print(f"Timestamp saved: {timestamp}")

    return timestamp


# ── Run directly ──
if __name__ == "__main__":
    FILE_PATH = r"Z:\fgl_agingreceivable.xls"
    load_receivables_report(FILE_PATH)