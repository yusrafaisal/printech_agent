"""
PrintTech Aging Payables — Excel to PostgreSQL
================================================
Can be run directly:
    python load_payables_to_postgres.py

Or imported by watcher.py:
    from load_payables_to_postgres import load_payables_report
    load_payables_report("path/to/file.xls")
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
TABLE_NAME  = "aging_payables"


def load_payables_report(file_path: str):
    """
    Load an aging payables Excel file into PostgreSQL.
    Called automatically by watcher.py when a new file is detected.
    """

    print(f"\n{'='*50}")
    print(f"Loading PAYABLES report: {file_path}")
    print(f"Started at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*50}")

    # ── STEP 1: READ RAW EXCEL ──
    print("Reading Excel file...")
    raw = pd.read_excel(file_path, header=None, dtype=str, na_filter=False).fillna("")
    print(f"Raw shape: {raw.shape[0]} rows x {raw.shape[1]} columns")

    # ── STEP 2: DETECT COLUMN POSITIONS ──
    header_row_idx = None
    for i, row in raw.iterrows():
        vals = [str(v).strip() for v in row.values]
        joined = " ".join(vals).lower()
        # Payable header has "pv" or "bill" and "balance" and "supplier" or "code"
        if ("pv" in joined or "bill" in joined) and "balance" in joined and ("supplier" in joined or "code" in joined):
            header_row_idx = i
            break

    if header_row_idx is None:
        # Fallback: look for "total invoice" and "remaining"
        for i, row in raw.iterrows():
            vals = [str(v).strip() for v in row.values]
            joined = " ".join(vals).lower()
            if "total invoice" in joined and "remaining" in joined:
                header_row_idx = i
                break

    if header_row_idx is None:
        raise ValueError("Could not find header row in payables file. Check your Excel file.")

    print(f"Header row found at index {header_row_idx}")

    # Merge two header rows (some reports have split headers)
    header_vals = [str(v).strip() for v in raw.iloc[header_row_idx].values]
    header_vals2 = (
        [str(v).strip() for v in raw.iloc[header_row_idx + 1].values]
        if header_row_idx + 1 < len(raw)
        else [""] * len(header_vals)
    )
    merged_headers = [f"{header_vals[i]} {header_vals2[i]}".strip() for i in range(len(header_vals))]

    # Debug: print detected headers
    print("Detected headers:")
    for i, h in enumerate(merged_headers):
        if h:
            print(f"  Col {i}: '{h}'")

    COL = {}
    for i, h in enumerate(merged_headers):
        hl = h.lower()
        if "pv" in hl and "no" in hl:                          COL["pv_no"] = i
        elif "pv" in hl and "date" in hl:                      COL["pv_date"] = i
        elif "bill" in hl and "no" in hl:                      COL["bill_no"] = i
        elif "bill" in hl and "date" in hl:                    COL["bill_date"] = i
        elif "credit" in hl and "day" in hl:                   COL["credit_days"] = i
        elif "due" in hl and "day" in hl:                      COL["due_days"] = i
        elif "total" in hl and "invoice" in hl:                COL["total_invoice_amount"] = i
        elif "remaining" in hl:                                COL["remaining_amount"] = i
        elif "due" in hl and "amount" in hl:                   COL["due_amount"] = i
        elif "0-30" in hl or "0 30" in hl:                    COL["days_0_30"] = i
        elif "over" in hl and "30" in hl:                      COL["over_30_days"] = i
        elif "balance" in hl:                                  COL["balance"] = i
        elif "code" in hl and "supplier" not in hl:            COL["supplier_code"] = i
        elif "supplier" in hl:                                 COL["supplier_name"] = i
        elif "1-7" in hl or "1 7" in hl:                      COL["days_1_7"] = i
        elif "8-14" in hl or "8 14" in hl:                    COL["days_8_14"] = i
        elif "15-21" in hl or "15 21" in hl:                  COL["days_15_21"] = i
        elif "21-28" in hl or "21 28" in hl:                  COL["days_21_28"] = i

    # Fallback column positions based on the PDF/Excel analysis
    # PDF column order: PV.No | Bill Date | Bill No | PV Date | Credit Days | Due Days |
    #   Total Invoice Amount | Remaining Amount | Due Amount | 0-30 | Over 30 | Balance |
    #   Code | Supplier | 1-7 | 8-14 | 15-21 | 21-28
    FALLBACK = {
        "pv_no": 0, "bill_date": 1, "bill_no": 2, "pv_date": 3,
        "credit_days": 4, "due_days": 5,
        "total_invoice_amount": 6, "remaining_amount": 7,
        "due_amount": 8, "days_0_30": 9, "over_30_days": 10,
        "balance": 11, "supplier_code": 12, "supplier_name": 13,
        "days_1_7": 14, "days_8_14": 15, "days_15_21": 16, "days_21_28": 17,
    }
    for k, v in FALLBACK.items():
        if k not in COL:
            COL[k] = v

    print(f"Column mapping: {COL}")

    # DEBUG: Print first few data rows to see actual date formats
    print("\nDEBUG - First 3 data rows (raw values):")
    for debug_i in range(header_row_idx + 2, min(header_row_idx + 10, len(raw))):
        debug_vals = [str(v).strip() for v in raw.iloc[debug_i].values]
        non_empty_debug = [(j, v) for j, v in enumerate(debug_vals) if v not in ("", "nan")]
        if non_empty_debug:
            print(f"  Row {debug_i}: {non_empty_debug[:8]}")
    print()

    # ── Helper functions ──
    def get(vals, key):
        idx = COL.get(key)
        if idx is None or idx >= len(vals):
            return None
        v = str(vals[idx]).strip()
        return v if v not in ("", "nan") else None

    def get_date(vals, key):
        """
        Extract a date value from the specified column.
        Handles multiple formats: datetime objects (from xlrd), date strings, serial numbers.
        """
        idx = COL.get(key)
        if idx is None or idx >= len(vals):
            return None
        v = str(vals[idx]).strip()
        if v in ("", "nan", "0"):
            return None

        # Pattern 1: Already a datetime string like "2026-01-07 00:00:00"
        if re.match(r'^\d{4}-\d{2}-\d{2}', v):
            return v.split(" ")[0]  # Return just the date part

        # Pattern 2: Human-readable like "07-Jan-26" or "07/Jan/26"
        if re.match(r'^\d{1,2}[-/]\w{3,9}[-/]\d{2,4}$', v):
            return v

        # Pattern 3: Excel serial number (xlrd sometimes gives these as floats)
        try:
            num = float(v)
            if 40000 < num < 60000:  # Reasonable Excel date range
                from datetime import datetime, timedelta
                excel_epoch = datetime(1899, 12, 30)
                dt = excel_epoch + timedelta(days=int(num))
                return dt.strftime("%Y-%m-%d")
        except (ValueError, TypeError):
            pass

        return None

    def to_num(v):
        if v is None:
            return None
        v = str(v).replace(",", "").replace(" ", "")
        try:
            return float(v)
        except:
            return None

    # ── STEP 3: PARSE ROWS ──
    print("Parsing rows...")

    # PV number pattern: 8 digits + dash + 1-2 digits (e.g. 26010296-3, 26020262-3)
    pv_pattern = re.compile(r'^\d{6,8}-\d+$')

    # Supplier header pattern: LC followed by digits, dash, then supplier name
    supplier_header_pattern = re.compile(r'^(LC\d+)\s*-\s*(.+)$')

    SKIP_KEYWORDS = [
        "printech packages", "aging payable", "as on", "detailed",
        "pv. no", "pv no", "bill date", "bill no", "printed date", "printed time",
        "powered by", "system :", "financial", "administrator",
        "www.intellects", "1-7 days", "8-14 days", "15-21 days",
        "total invoice", "remaining amount",
    ]

    records = []
    current_supplier_code = ""
    current_supplier_name = ""
    current_section_label = ""  # Sub-group like "FAIZ CHEMI", "ADV PRINT"
    current_category = ""       # Category like "GENERAL ITEMS"
    skipped = 0
    parsed = 0

    def make_record(row_type, vals, label=None):
        return {
            "row_type":              row_type,
            "pv_no":                 None,
            "bill_date":             None,
            "bill_no":               None,
            "pv_date":               None,
            "credit_days":           None,
            "due_days":              None,
            "total_invoice_amount":  to_num(get(vals, "total_invoice_amount")),
            "remaining_amount":      to_num(get(vals, "remaining_amount")),
            "due_amount":            to_num(get(vals, "due_amount")),
            "days_0_30":             to_num(get(vals, "days_0_30")),
            "over_30_days":          to_num(get(vals, "over_30_days")),
            "balance":              to_num(get(vals, "balance")),
            "supplier_code":        current_supplier_code,
            "supplier_name":        current_supplier_name,
            "section_label":        current_section_label or None,
            "category":             current_category or None,
            "days_1_7":             to_num(get(vals, "days_1_7")),
            "days_8_14":            to_num(get(vals, "days_8_14")),
            "days_15_21":           to_num(get(vals, "days_15_21")),
            "days_21_28":           to_num(get(vals, "days_21_28")),
            "line_label":           label or row_type,
        }

    for i, row in raw.iterrows():
        # Skip header rows
        if i <= header_row_idx + 1:
            continue

        vals = [str(v).strip() for v in row.values]
        col0 = vals[0] if vals else ""

        non_empty = [v for v in vals if v not in ("", "nan")]
        if not non_empty:
            continue

        joined_lower = " ".join(non_empty).lower()

        # Skip metadata/header rows
        if any(kw in joined_lower for kw in SKIP_KEYWORDS):
            skipped += 1
            continue

        # ── SUPPLIER HEADER ──
        # e.g. "LC010012 - ALI ENTERPRISES"
        m = supplier_header_pattern.match(col0)
        if m:
            current_supplier_code = m.group(1).strip()
            current_supplier_name = m.group(2).strip()
            current_section_label = ""  # Reset section on new supplier
            continue

        # ── CATEGORY HEADER ──
        # e.g. "GENERAL ITEMS" — standalone text, all caps, no financial data
        if col0.upper() == "GENERAL ITEMS":
            current_category = "GENERAL ITEMS"
            continue

        # ── GRAND TOTAL ──
        if col0.lower() in ("grand total",) or "grand total" in joined_lower:
            rec = make_record("grand_total", vals, "Grand Total")
            rec["supplier_name"] = "ALL SUPPLIERS"
            rec["supplier_code"] = None
            rec["section_label"] = None
            records.append(rec)
            parsed += 1
            continue

        # ── SUPPLIER TOTAL (just "Total") ──
        if col0.lower() == "total" or (len(vals) > 2 and vals[2].strip().lower() == "total"):
            # Check if there's any financial data in this row
            has_data = any(
                to_num(get(vals, col)) is not None
                for col in ["total_invoice_amount", "remaining_amount", "balance"]
            )
            if has_data:
                records.append(make_record("supplier_total", vals, "Supplier Total"))
                parsed += 1
                continue
            else:
                # Empty total row (like for suppliers with no data)
                rec = make_record("supplier_total", vals, "Supplier Total")
                records.append(rec)
                parsed += 1
                continue

        # ── ADVANCE ROW ──
        if col0.lower() == "advance":
            rec = make_record("advance", vals, "Advance")
            rec["pv_no"] = None
            rec["bill_date"] = None
            rec["bill_no"] = None
            rec["pv_date"] = None
            rec["credit_days"] = to_num(get(vals, "credit_days"))
            rec["due_days"] = to_num(get(vals, "due_days"))
            rec["supplier_code"] = current_supplier_code or get(vals, "supplier_code")
            rec["supplier_name"] = current_supplier_name or get(vals, "supplier_name")
            records.append(rec)
            parsed += 1
            continue

        # ── INVOICE / PV ROW ──
        if pv_pattern.match(col0):
            rec = make_record("invoice", vals, col0)
            rec["pv_no"] = col0
            rec["bill_date"] = get_date(vals, "bill_date")
            rec["bill_no"] = get(vals, "bill_no")
            rec["pv_date"] = get_date(vals, "pv_date")
            rec["credit_days"] = to_num(get(vals, "credit_days"))
            rec["due_days"] = to_num(get(vals, "due_days"))
            rec["supplier_code"] = current_supplier_code or get(vals, "supplier_code")
            rec["supplier_name"] = current_supplier_name or get(vals, "supplier_name")
            records.append(rec)
            parsed += 1
            continue

        # ── SECTION LABEL (sub-group within supplier) ──
        # These are text-only rows like "FAIZ CHEMI", "ADV PRINT", "COATINKS", etc.
        # They have NO financial data — just a label in col0
        # Characteristics: short text, all caps or mixed case, no numbers in col0
        has_financial_data = any(
            to_num(get(vals, col)) is not None
            for col in ["total_invoice_amount", "remaining_amount", "balance",
                        "due_amount", "days_0_30", "over_30_days"]
        )

        if not has_financial_data and col0 not in ("", "nan"):
            # Check it's not a supplier header we missed
            if not supplier_header_pattern.match(col0) and col0.lower() not in ("total", "grand total", "advance"):
                # Check it's a reasonable label (not a page number, not too long)
                if len(col0) < 50 and not col0.isdigit():
                    current_section_label = col0.strip()
                    continue

        # ── SPECIAL ENTRY (row with financial data but not matching PV pattern) ──
        if has_financial_data and col0 not in ("", "nan"):
            rec = make_record("special_entry", vals, col0)
            rec["bill_date"] = get_date(vals, "bill_date")
            rec["bill_no"] = get(vals, "bill_no")
            rec["pv_date"] = get_date(vals, "pv_date")
            rec["credit_days"] = to_num(get(vals, "credit_days"))
            rec["due_days"] = to_num(get(vals, "due_days"))
            rec["supplier_code"] = current_supplier_code or get(vals, "supplier_code")
            rec["supplier_name"] = current_supplier_name or get(vals, "supplier_name")
            records.append(rec)
            parsed += 1
            continue

        skipped += 1

    print(f"Parsed: {parsed} rows | Skipped: {skipped} rows")

    # ── STEP 4: BUILD DATAFRAME ──
    df = pd.DataFrame(records)

    # Parse dates
    for date_col in ["bill_date", "pv_date"]:
        if date_col in df.columns:
            df[date_col] = pd.to_datetime(df[date_col], errors="coerce")

    print(f"Final DataFrame: {len(df)} rows")
    print(df["row_type"].value_counts().to_string())

    # ── STEP 5: LOAD TO POSTGRESQL ──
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

    # ── STEP 6: ADD INDEXES ──
    with engine.connect() as conn:
        for idx_sql in [
            f'CREATE INDEX IF NOT EXISTS idx_ap_row_type ON {TABLE_NAME} (row_type)',
            f'CREATE INDEX IF NOT EXISTS idx_ap_supplier_code ON {TABLE_NAME} (supplier_code)',
            f'CREATE INDEX IF NOT EXISTS idx_ap_supplier_name ON {TABLE_NAME} (supplier_name)',
            f'CREATE INDEX IF NOT EXISTS idx_ap_pv_no ON {TABLE_NAME} (pv_no)',
            f'CREATE INDEX IF NOT EXISTS idx_ap_bill_date ON {TABLE_NAME} (bill_date)',
            f'CREATE INDEX IF NOT EXISTS idx_ap_pv_date ON {TABLE_NAME} (pv_date)',
            f'CREATE INDEX IF NOT EXISTS idx_ap_section_label ON {TABLE_NAME} (section_label)',
            f'CREATE INDEX IF NOT EXISTS idx_ap_category ON {TABLE_NAME} (category)',
        ]:
            conn.execute(text(idx_sql))
        conn.commit()
    print("Indexes created!")

    # ── STEP 7: SAVE LAST UPDATED TIMESTAMP ──
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    timestamp_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "last_updated_payables.txt")
    with open(timestamp_file, "w") as f:
        f.write(timestamp)
    print(f"Timestamp saved: {timestamp}")

    return timestamp

# ── Run directly ──
if __name__ == "__main__":
    FILE_PATH = r"Z:\fgl_agingpayable.xls"
    load_payables_report(FILE_PATH)