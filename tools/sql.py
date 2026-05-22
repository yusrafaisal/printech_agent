"""
tools/sql.py
All database query logic for receivables (and payables stubs).
The LLM generates SQL dynamically; this module executes it safely
and provides fuzzy name matching fallback.
"""
from sqlalchemy import text
from database import get_engine

# ── Column order enforced for invoice queries ──
INVOICE_COLUMNS = [
    "invoice_no", "invoice_date", "gst_inv_no", "credit_days", "due_days",
    "invoice_amount", "due_amount", "days_0_30", "days_31_60",
    "days_61_90", "over_90_days", "balance", "customer_name", "salesman_name", "remarks"
]

RECEIVABLES_TABLE = "aging_receivables"
PAYABLES_TABLE = "aging_payables"

# ── Schema info injected into LLM system prompt ──
RECEIVABLES_SCHEMA = """
TABLE: aging_receivables
ROW TYPES (row_type column):
  - 'invoice'        → individual invoice line. line_label = invoice_no
  - 'special_entry'  → advances, credits, sub-group entries. line_label describes them.
  - 'subtotal'       → sub-group totals (DO NOT use for calculations)
    - 'customer_header' → placeholder row for customers with zero invoices under a salesman
  - 'customer_total' → customer-level totals. line_label = 'Customer Total'
  - 'salesman_total' → salesman-level totals. line_label = 'Salesman Total'

COLUMNS:
  id, row_type, invoice_no, invoice_date (timestamp), gst_inv_no,
  credit_days, due_days, invoice_amount, due_amount,
  days_0_30, days_31_60, days_61_90, over_90_days,
  balance, customer_code, customer_name, salesman_code, salesman_name,
  days_1_7, days_8_14, days_15_21, days_21_28,
  remarks, line_label, section_label

SECTION LABELS (section_label column — only on invoice rows):
  - NULL                   → standard invoice (no sub-group)
  - '1 %'                  → 1% sub-group invoices
  - 'Annexure I'           → Annexure I invoices
  - 'Debit Note / Annexure I' → debit notes under Annexure I
  - 'Others'               → other category

KEY RULES:
1. ALWAYS filter row_type. Default for invoice queries: row_type = 'invoice'
2. SECTION LABEL filters:
   - "1% invoices"      → section_label = '1 %' AND row_type = 'invoice'
   - "Annexure invoices"→ section_label ILIKE '%Annexure%' AND row_type = 'invoice'
   - "Debit notes"      → section_label ILIKE '%Debit%' AND row_type = 'invoice'
   - "regular/normal"   → section_label IS NULL AND row_type = 'invoice'
3. PLANT/DEPARTMENT filter via invoice_no suffix:
   - PT-1 → invoice_no LIKE '%-1'
   - PT-2 → invoice_no LIKE '%-2'
   - PT-3 → invoice_no LIKE '%-3'
4. OVERDUE invoices → due_amount > 0 AND row_type = 'invoice'
5. AGING BUCKET queries: filter WHERE days_31_60 > 0 (or relevant bucket)
6. NAME MATCHING (always try this first):
   REGEXP_REPLACE(customer_name, '\\s+', ' ', 'g') ILIKE '%<name>%'
7. ADVANCES are row_type = 'special_entry' with line_label ILIKE '%advance%'
8. For invoice listing, ALWAYS select these columns:
   invoice_no, invoice_date, gst_inv_no, credit_days, due_days,
   invoice_amount, due_amount, days_0_30, days_31_60, days_61_90,
   over_90_days, balance, customer_name, salesman_name, section_label, remarks
9. FORMAT numbers with commas. Dates as DD-Mon-YYYY.
10. NEVER sum without row_type filter.
11. ILIKE for all name/text searches.
"""

PAYABLES_SCHEMA = """
TABLE: aging_payables
ROW TYPES (row_type column):
  - 'invoice'        → individual invoice line. line_label = pv_no
  - 'advance'        → advance payments
  - 'special_entry'  → other entries
  - 'supplier_total' → supplier-level totals. line_label = 'Supplier Total'
  - 'grand_total'    → company-wide total

COLUMNS:
  id, row_type, pv_no, bill_date (timestamp), bill_no, pv_date (timestamp),
  credit_days, due_days, total_invoice_amount, remaining_amount, due_amount,
  days_0_30, over_30_days, balance,
  supplier_code, supplier_name, section_label, category, line_label,
  days_1_7, days_8_14, days_15_21, days_21_28

KEY RULES:
1. ALWAYS filter row_type. Default for invoice queries: row_type = 'invoice'
2. Name matching: REGEXP_REPLACE(supplier_name,'\\s+',' ','g') ILIKE '%name%'
3. PLANT/DEPARTMENT filter via pv_no suffix:
   - PT-1 → pv_no LIKE '%-1'
   - PT-2 → pv_no LIKE '%-2'
   - PT-3 → pv_no LIKE '%-3'
4. OVERDUE: due_amount > 0 AND row_type = 'invoice'
5. COMPLETE AGING: SELECT * FROM aging_payables WHERE supplier_name ILIKE '%name%' ORDER BY id ASC
6. For invoice listing, select: pv_no, bill_date, bill_no, pv_date, credit_days, due_days,
   total_invoice_amount, remaining_amount, due_amount, days_0_30, over_30_days, balance, row_type, line_label,
   supplier_name
7. NEVER sum without row_type filter.
8. Dates as DD-Mon-YY. Numbers with commas.
"""


def execute_sql(sql: str, params: dict = None) -> list[dict]:
    """Execute a SQL query and return list of dicts."""
    engine = get_engine()
    with engine.connect() as conn:
        result = conn.execute(text(sql), params or {})
        columns = list(result.keys())
        rows = result.fetchall()
        return [dict(zip(columns, row)) for row in rows]


def fuzzy_name_search_receivables(name: str, limit: int = 5) -> list[dict]:
    """
    Fuzzy customer name search using pg_trgm similarity.
    Returns top matches with scores. Use as fallback when ILIKE returns 0 rows.
    """
    sql = """
        SELECT DISTINCT customer_name,
               ROUND(similarity(lower(customer_name), lower(:name))::numeric, 2) AS score
        FROM aging_receivables
        WHERE similarity(lower(customer_name), lower(:name)) > 0.1
        ORDER BY score DESC
        LIMIT :limit
    """
    return execute_sql(sql, {"name": name, "limit": limit})

def get_all_customer_names() -> list[str]:
    """Return distinct customer names for context injection."""
    sql = """
        SELECT DISTINCT REGEXP_REPLACE(customer_name, '\\s+', ' ', 'g') AS customer_name
        FROM aging_receivables
        WHERE row_type = 'invoice'
        ORDER BY customer_name
    """
    rows = execute_sql(sql)
    return [r["customer_name"] for r in rows]


def get_all_salesman_names() -> list[str]:
    """Return distinct salesman names for context injection."""
    sql = """
        SELECT DISTINCT salesman_name
        FROM aging_receivables
        WHERE row_type IN ('invoice', 'salesman_total')
          AND salesman_name IS NOT NULL
        ORDER BY salesman_name
    """
    rows = execute_sql(sql)
    return [r["salesman_name"] for r in rows]


def get_complete_receivables_detail() -> list[dict]:
  """All rows ordered by id — full aging report."""
  return execute_sql("SELECT * FROM aging_receivables ORDER BY id ASC")


def get_receivables_summary() -> list[dict]:
    sql = """
        SELECT
            id, row_type,
            salesman_name, salesman_code,
            customer_name, customer_code,
      (SELECT MAX(i.credit_days) FROM aging_receivables i
       WHERE i.customer_code = aging_receivables.customer_code
       AND i.row_type = 'invoice') as credit_days,
            invoice_amount, due_amount,
            days_0_30, days_31_60,
            days_61_90, over_90_days, balance
        FROM aging_receivables
        WHERE row_type IN ('customer_total', 'salesman_total', 'customer_header', 'grand_total')
        ORDER BY id ASC
    """
    return execute_sql(sql)


def get_salesman_summary(salesman_name: str) -> list[dict]:
    """Customer totals + salesman total for one salesman."""
    sql = """
        SELECT
            id, row_type,
            salesman_name, salesman_code,
            customer_name, customer_code,
      (SELECT MAX(i.credit_days) FROM aging_receivables i
       WHERE i.customer_code = aging_receivables.customer_code
       AND i.row_type = 'invoice') as credit_days,
            invoice_amount, due_amount,
            days_0_30, days_31_60,
            days_61_90, over_90_days, balance
        FROM aging_receivables
        WHERE row_type IN ('customer_total', 'salesman_total', 'customer_header')
          AND REGEXP_REPLACE(salesman_name, '\\s+', ' ', 'g') ILIKE :name
        ORDER BY id ASC
    """
    return execute_sql(sql, {"name": f"%{salesman_name}%"})


def get_salesman_detailed_aging(salesman_name: str) -> list[dict]:
    """All aging rows for one salesman, including invoices and totals."""
    sql = """
        SELECT *
        FROM aging_receivables
        WHERE REGEXP_REPLACE(salesman_name, '\\s+', ' ', 'g') ILIKE :name
          AND row_type IN (
            'customer_header', 'customer_total', 'invoice',
            'special_entry', 'subtotal', 'salesman_total'
          )
        ORDER BY id ASC
    """
    return execute_sql(sql, {"name": f"%{salesman_name}%"})


def get_complete_payables_detail() -> list[dict]:
  """All payable rows."""
  return execute_sql("SELECT * FROM aging_payables ORDER BY id ASC")


def get_payables_summary() -> list[dict]:
    """Supplier totals + grand total ordered by id."""
    sql = """
    SELECT 
      s.row_type, s.supplier_code, s.supplier_name,
      (SELECT MAX(i.credit_days) FROM aging_payables i 
       WHERE i.supplier_code = s.supplier_code 
       AND i.row_type = 'invoice') as credit_days,
      s.total_invoice_amount, s.remaining_amount, s.due_amount,
      s.days_0_30, s.over_30_days, s.balance
    FROM aging_payables s
    WHERE s.row_type IN ('supplier_total', 'grand_total')
    ORDER BY s.id
    """
    return execute_sql(sql)


def fuzzy_name_search_payables(name: str, limit: int = 5) -> list[dict]:
    sql = """
        SELECT DISTINCT supplier_name,
               ROUND(similarity(lower(supplier_name), lower(:name))::numeric, 2) AS score
        FROM aging_payables
        WHERE similarity(lower(supplier_name), lower(:name)) > 0.1
        ORDER BY score DESC
        LIMIT :limit
    """
    return execute_sql(sql, {"name": name, "limit": limit})