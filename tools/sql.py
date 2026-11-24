"""
tools/sql.py
All database query logic for receivables (and payables stubs).
The LLM generates SQL dynamically; this module executes it safely
and provides fuzzy name matching fallback.
"""
from sqlalchemy import text
from database import get_engine


def execute_sql(sql: str, params: dict = None) -> list[dict]:
    """Execute a SQL query and return list of dicts."""
    engine = get_engine()
    with engine.connect() as conn:
        result = conn.execute(text(sql), params or {})
        columns = list(result.keys())
        rows = result.fetchall()
        return [dict(zip(columns, row)) for row in rows]

# ── SALESMAN EMAILING ──

def get_salesman_email(name: str) -> list[dict]:
    sql = """
        SELECT salesman_name, email
        FROM salesman_emails
        WHERE similarity(lower(salesman_name), lower(:name)) > 0.3
        ORDER BY similarity(lower(salesman_name), lower(:name)) DESC
        LIMIT 3
    """
    return execute_sql(sql, {"name": name})

# ── RECEIVABLES ──

INVOICE_COLUMNS = [
    "invoice_no", "invoice_date", "gst_inv_no", "credit_days", "due_days",
    "invoice_amount", "due_amount", "days_0_30", "days_31_60",
    "days_61_90", "over_90_days", "balance", "customer_name", "salesman_name", "remarks"
]

RECEIVABLES_TABLE = "aging_receivables"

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

def fuzzy_name_search_salesman_receivables(name: str, limit: int = 5) -> list[dict]:
    sql = """
        SELECT DISTINCT salesman_name,
               ROUND(similarity(lower(salesman_name), lower(:name))::numeric, 2) AS score
        FROM aging_receivables
        WHERE similarity(lower(salesman_name), lower(:name)) > 0.15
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

def get_customers_under_salesman(salesman_name: str) -> list[str]:
    """Return distinct customer names under a salesman (invoice rows only)."""
    sql = """
        SELECT DISTINCT REGEXP_REPLACE(customer_name, '\\s+', ' ', 'g') AS customer_name
        FROM aging_receivables
        WHERE REGEXP_REPLACE(salesman_name, '\\s+', ' ', 'g') ILIKE :name
          AND row_type = 'invoice'
          AND customer_name IS NOT NULL
        ORDER BY customer_name
    """
    rows = execute_sql(sql, {"name": f"%{salesman_name}%"})
    return [r["customer_name"] for r in rows]


def get_customer_overdue_invoices(name_pattern: str):
    """
    Fetch overdue invoice rows for one customer, for the scheduled aging email.
    overdue_days = due_days - credit_days (days since invoice, minus the
    agreed credit period). Only rows where that's > 0 are overdue.
    Returns rows ordered oldest invoice first.
    """
    sql = """
        SELECT invoice_date, invoice_no, due_amount AS overdue_amount,
               credit_days, due_days,
               (NULLIF(due_days, '')::numeric - NULLIF(credit_days, '')::numeric) AS overdue_days
        FROM aging_receivables
        WHERE REGEXP_REPLACE(customer_name, '\\s+', ' ', 'g') ILIKE :name
          AND row_type = 'invoice'
          AND (NULLIF(due_days, '')::numeric - NULLIF(credit_days, '')::numeric) > 0
        ORDER BY invoice_date ASC
    """
    return execute_sql(sql, {"name": f"%{name_pattern}%"})

# ── PAYABLES ──
PAYABLES_TABLE = "aging_payables"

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


# ── STOCK P1 ──────────────────────────────

STOCK_P1_SCHEMA = """
TABLE: stock_p1
ROW TYPES (row_type column):
  - 'item'        → individual stock line with full movement data
  - 'area_total'  → total for each storage area (DO NOT use for item queries)
  - 'grand_total' → company-wide total row

COLUMNS:
  id, row_type, item_code, item_description, grn_no, grn_date (timestamp),
  days, opening, receipt, issue, closing,
  area, item_group, sub_category

KEY RULES:
1. ALWAYS filter row_type = 'item' for item queries.
2. Name matching: item_description ILIKE '%name%'
3. Area matching: area ILIKE '%name%'
4. Item group: item_group ILIKE '%name%'
5. Sub-category: sub_category ILIKE '%name%'
6. Dead/non-moving stock: closing > 0 AND receipt = 0 AND issue = 0 AND row_type = 'item'
7. Fast-moving stock: issue > 0 AND row_type = 'item'
8. Stock by area: GROUP BY area or WHERE area ILIKE '%name%'
9. Days = number of days the item has been in stock since GRN date.
10. For item listings, select:
    item_code, item_description, grn_no, grn_date, days,
    opening, receipt, issue, closing, area, item_group, sub_category
11. Format numbers with commas. Dates as DD-Mon-YYYY.
12. NEVER sum without row_type = 'item' filter.
"""


def fuzzy_name_search_stock_p1(name: str, limit: int = 5) -> list[dict]:
    """
    Fuzzy search on item_description and area for stock_p1.
    Use as fallback when ILIKE returns 0 rows.
    """
    sql = """
        SELECT DISTINCT item_description,
               ROUND(similarity(lower(item_description), lower(:name))::numeric, 2) AS score
        FROM stock_p1
        WHERE similarity(lower(item_description), lower(:name)) > 0.1
        ORDER BY score DESC
        LIMIT :limit
    """
    results = execute_sql(sql, {"name": name, "limit": limit})
    if not results:
        # fallback: search area names
        sql2 = """
            SELECT DISTINCT area,
                   ROUND(similarity(lower(area), lower(:name))::numeric, 2) AS score
            FROM stock_p1
            WHERE similarity(lower(area), lower(:name)) > 0.1
            ORDER BY score DESC
            LIMIT :limit
        """
        results = execute_sql(sql2, {"name": name, "limit": limit})
    return results

def get_stock_p1_detailed_by_area(filter_area: str = None) -> list[dict]:
    """All item rows + area_total + grand_total, ordered by area then id.
    If filter_area given, returns just that area's items + a computed total."""
    if filter_area:
        sql = """
            SELECT row_type, item_code, item_description, grn_no, grn_date,
                   days, opening, receipt, issue, closing, area, item_group, sub_category
            FROM stock_p1
            WHERE row_type IN ('item', 'area_total') AND area ILIKE :f
            ORDER BY area, id ASC
        """
        return execute_sql(sql, {"f": f"%{filter_area}%"})
    else:
        sql = """
            SELECT row_type, item_code, item_description, grn_no, grn_date,
                   days, opening, receipt, issue, closing, area, item_group, sub_category
            FROM stock_p1
            WHERE row_type IN ('item', 'area_total', 'grand_total')
            ORDER BY id ASC
        """
        return execute_sql(sql)


def get_stock_p1_detailed_by_item_group(filter_group: str = None) -> list[dict]:
    """All item rows grouped by item_group, with computed totals per group."""
    if filter_group:
        sql = """
            SELECT row_type, item_code, item_description, grn_no, grn_date,
                   days, opening, receipt, issue, closing, area, item_group, sub_category
            FROM stock_p1
            WHERE row_type = 'item' AND item_group ILIKE :f
            ORDER BY item_group, id ASC
        """
        return execute_sql(sql, {"f": f"%{filter_group}%"})
    else:
        sql = """
            SELECT row_type, item_code, item_description, grn_no, grn_date,
                   days, opening, receipt, issue, closing, area, item_group, sub_category
            FROM stock_p1
            WHERE row_type = 'item'
            ORDER BY item_group, id ASC
        """
        return execute_sql(sql)


def get_stock_p1_detailed_by_sub_category(filter_sub: str = None) -> list[dict]:
    """All item rows grouped by sub_category, with computed totals per group."""
    if filter_sub:
        sql = """
            SELECT row_type, item_code, item_description, grn_no, grn_date,
                   days, opening, receipt, issue, closing, area, item_group, sub_category
            FROM stock_p1
            WHERE row_type = 'item' AND sub_category ILIKE :f
            ORDER BY sub_category, id ASC
        """
        return execute_sql(sql, {"f": f"%{filter_sub}%"})
    else:
        sql = """
            SELECT row_type, item_code, item_description, grn_no, grn_date,
                   days, opening, receipt, issue, closing, area, item_group, sub_category
            FROM stock_p1
            WHERE row_type = 'item'
            ORDER BY sub_category, id ASC
        """
        return execute_sql(sql)


def get_stock_p1_summary_by_area(filter_area: str = None) -> list[dict]:
    """Area totals only (no item rows). Computes totals from item rows grouped by area."""
    if filter_area:
        sql = """
            SELECT 'area_total' as row_type, NULL as item_code,
                   area as item_description, NULL as grn_no, NULL as grn_date,
                   NULL as days,
                   SUM(opening) as opening, SUM(receipt) as receipt,
                   SUM(issue) as issue, SUM(closing) as closing,
                   area, NULL as item_group, NULL as sub_category
            FROM stock_p1
            WHERE row_type = 'item' AND area ILIKE :f
            GROUP BY area ORDER BY area
        """
        return execute_sql(sql, {"f": f"%{filter_area}%"})
    else:
        sql = """
            SELECT 'area_total' as row_type, NULL as item_code,
                   area as item_description, NULL as grn_no, NULL as grn_date,
                   NULL as days,
                   SUM(opening) as opening, SUM(receipt) as receipt,
                   SUM(issue) as issue, SUM(closing) as closing,
                   area, NULL as item_group, NULL as sub_category
            FROM stock_p1
            WHERE row_type = 'item'
            GROUP BY area ORDER BY area
        """
        return execute_sql(sql)


def get_stock_p1_summary_by_item_group(filter_group: str = None) -> list[dict]:
    """Item group totals only."""
    if filter_group:
        sql = """
            SELECT 'area_total' as row_type, NULL as item_code,
                   item_group as item_description, NULL as grn_no, NULL as grn_date,
                   NULL as days,
                   SUM(opening) as opening, SUM(receipt) as receipt,
                   SUM(issue) as issue, SUM(closing) as closing,
                   NULL as area, item_group, NULL as sub_category
            FROM stock_p1
            WHERE row_type = 'item' AND item_group ILIKE :f
            GROUP BY item_group ORDER BY item_group
        """
        return execute_sql(sql, {"f": f"%{filter_group}%"})
    else:
        sql = """
            SELECT 'area_total' as row_type, NULL as item_code,
                   item_group as item_description, NULL as grn_no, NULL as grn_date,
                   NULL as days,
                   SUM(opening) as opening, SUM(receipt) as receipt,
                   SUM(issue) as issue, SUM(closing) as closing,
                   NULL as area, item_group, NULL as sub_category
            FROM stock_p1
            WHERE row_type = 'item'
            GROUP BY item_group ORDER BY item_group
        """
        return execute_sql(sql)


def get_stock_p1_summary_by_sub_category(filter_sub: str = None) -> list[dict]:
    """Sub-category totals only."""
    if filter_sub:
        sql = """
            SELECT 'area_total' as row_type, NULL as item_code,
                   sub_category as item_description, NULL as grn_no, NULL as grn_date,
                   NULL as days,
                   SUM(opening) as opening, SUM(receipt) as receipt,
                   SUM(issue) as issue, SUM(closing) as closing,
                   NULL as area, NULL as item_group, sub_category
            FROM stock_p1
            WHERE row_type = 'item' AND sub_category ILIKE :f
            GROUP BY sub_category ORDER BY sub_category
        """
        return execute_sql(sql, {"f": f"%{filter_sub}%"})
    else:
        sql = """
            SELECT 'area_total' as row_type, NULL as item_code,
                   sub_category as item_description, NULL as grn_no, NULL as grn_date,
                   NULL as days,
                   SUM(opening) as opening, SUM(receipt) as receipt,
                   SUM(issue) as issue, SUM(closing) as closing,
                   NULL as area, NULL as item_group, sub_category
            FROM stock_p1
            WHERE row_type = 'item'
            GROUP BY sub_category ORDER BY sub_category
        """
        return execute_sql(sql)


def get_stock_p1_grand_total() -> dict:
    """Single grand total row across all items."""
    sql = """
        SELECT 'grand_total' as row_type, NULL as item_code,
               'Grand Total' as item_description, NULL as grn_no, NULL as grn_date,
               NULL as days,
               SUM(opening) as opening, SUM(receipt) as receipt,
               SUM(issue) as issue, SUM(closing) as closing,
               NULL as area, NULL as item_group, NULL as sub_category
        FROM stock_p1 WHERE row_type = 'item'
    """
    rows = execute_sql(sql)
    return rows[0] if rows else {}


# ─────────────────────────────────────────────────────────────────────────────
# ── STOCK P3 ──────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

STOCK_P3_SCHEMA = """
TABLE: stock_p3
ROW TYPES (row_type column):
  - 'item'        → individual stock item line
  - 'grand_total' → overall grand total row

COLUMNS:
  id, row_type, item_code (9-digit), item_description,
  grn_no, grn_date (timestamp), days,
  opening, receipt, issue, closing,
  area (may be NULL or empty for some rows — NOT a reliable grouping key),
  item_group, sub_category

KEY RULES:
1. ALWAYS filter WHERE row_type = 'item' for item-level queries.
2. Name matching: ILIKE '%name%' for item_description, item_group, sub_category.
3. area column is partially populated — do NOT group by area.
   Preferred grouping: item_group or sub_category.
4. closing = opening + receipt - issue (already computed).
5. FORMAT numbers with commas. Dates as DD-Mon-YYYY.
6. NEVER sum without row_type filter.
"""


def fuzzy_name_search_stock_p3(name: str, limit: int = 5) -> list[dict]:
    """Fuzzy item description search for stock_p3 using pg_trgm."""
    sql = """
        SELECT DISTINCT item_description,
               ROUND(similarity(lower(item_description), lower(:name))::numeric, 2) AS score
        FROM stock_p3
        WHERE similarity(lower(item_description), lower(:name)) > 0.1
        ORDER BY score DESC
        LIMIT :limit
    """
    results = execute_sql(sql, {"name": name, "limit": limit})
    if not results:
        # fallback: search item_group
        sql2 = """
            SELECT DISTINCT item_group,
                   ROUND(similarity(lower(item_group), lower(:name))::numeric, 2) AS score
            FROM stock_p3
            WHERE similarity(lower(item_group), lower(:name)) > 0.1
            ORDER BY score DESC
            LIMIT :limit
        """
        results = execute_sql(sql2, {"name": name, "limit": limit})
    return results

def get_stock_p3_all_items_flat() -> list[dict]:
    sql = """
        SELECT row_type, item_code, item_description, grn_no, grn_date,
               days, opening, receipt, issue, closing, area, item_group, sub_category
        FROM stock_p3
        WHERE row_type = 'item'
        ORDER BY id ASC
    """
    return execute_sql(sql)
    
def get_stock_p3_detailed_by_item_group(filter_group: str = None) -> list[dict]:
    """All item rows grouped by item_group."""
    if filter_group:
        sql = """
            SELECT row_type, item_code, item_description, grn_no, grn_date,
                   days, opening, receipt, issue, closing, area, item_group, sub_category
            FROM stock_p3
            WHERE row_type = 'item' AND item_group ILIKE :f
            ORDER BY item_group, id ASC
        """
        return execute_sql(sql, {"f": f"%{filter_group}%"})
    else:
        sql = """
            SELECT row_type, item_code, item_description, grn_no, grn_date,
                   days, opening, receipt, issue, closing, area, item_group, sub_category
            FROM stock_p3
            WHERE row_type = 'item'
            ORDER BY item_group, id ASC
        """
        return execute_sql(sql)


def get_stock_p3_detailed_by_sub_category(filter_sub: str = None) -> list[dict]:
    """All item rows grouped by sub_category."""
    if filter_sub:
        sql = """
            SELECT row_type, item_code, item_description, grn_no, grn_date,
                   days, opening, receipt, issue, closing, area, item_group, sub_category
            FROM stock_p3
            WHERE row_type = 'item' AND sub_category ILIKE :f
            ORDER BY sub_category, id ASC
        """
        return execute_sql(sql, {"f": f"%{filter_sub}%"})
    else:
        sql = """
            SELECT row_type, item_code, item_description, grn_no, grn_date,
                   days, opening, receipt, issue, closing, area, item_group, sub_category
            FROM stock_p3
            WHERE row_type = 'item'
            ORDER BY sub_category, id ASC
        """
        return execute_sql(sql)

def get_stock_p3_by_sub_category_days_over(min_days: int = 60, filter_sub: str = None) -> list[dict]:
    """All stock_p3 item rows with days > min_days, ordered by sub_category."""
    if filter_sub:
        sql = """
            SELECT row_type, item_code, item_description, grn_no, grn_date,
                   days, opening, receipt, issue, closing, area, item_group, sub_category
            FROM stock_p3
            WHERE row_type = 'item'
              AND days > :min_days
              AND sub_category ILIKE :sub
            ORDER BY sub_category, id ASC
        """
        return execute_sql(sql, {"min_days": min_days, "sub": f"%{filter_sub}%"})
    else:
        sql = """
            SELECT row_type, item_code, item_description, grn_no, grn_date,
                   days, opening, receipt, issue, closing, area, item_group, sub_category
            FROM stock_p3
            WHERE row_type = 'item'
              AND days > :min_days
            ORDER BY sub_category, id ASC
        """
        return execute_sql(sql, {"min_days": min_days})


def get_stock_p3_summary_by_item_group(filter_group: str = None) -> list[dict]:
    """Item group totals only for stock_p3."""
    if filter_group:
        sql = """
            SELECT 'area_total' as row_type, NULL as item_code,
                   item_group as item_description, NULL as grn_no, NULL as grn_date,
                   NULL as days,
                   SUM(opening) as opening, SUM(receipt) as receipt,
                   SUM(issue) as issue, SUM(closing) as closing,
                   NULL as area, item_group, NULL as sub_category
            FROM stock_p3
            WHERE row_type = 'item' AND item_group ILIKE :f
            GROUP BY item_group ORDER BY item_group
        """
        return execute_sql(sql, {"f": f"%{filter_group}%"})
    else:
        sql = """
            SELECT 'area_total' as row_type, NULL as item_code,
                   item_group as item_description, NULL as grn_no, NULL as grn_date,
                   NULL as days,
                   SUM(opening) as opening, SUM(receipt) as receipt,
                   SUM(issue) as issue, SUM(closing) as closing,
                   NULL as area, item_group, NULL as sub_category
            FROM stock_p3
            WHERE row_type = 'item'
            GROUP BY item_group ORDER BY item_group
        """
        return execute_sql(sql)


def get_stock_p3_summary_by_sub_category(filter_sub: str = None) -> list[dict]:
    """Sub-category totals only for stock_p3."""
    if filter_sub:
        sql = """
            SELECT 'area_total' as row_type, NULL as item_code,
                   sub_category as item_description, NULL as grn_no, NULL as grn_date,
                   NULL as days,
                   SUM(opening) as opening, SUM(receipt) as receipt,
                   SUM(issue) as issue, SUM(closing) as closing,
                   NULL as area, NULL as item_group, sub_category
            FROM stock_p3
            WHERE row_type = 'item' AND sub_category ILIKE :f
            GROUP BY sub_category ORDER BY sub_category
        """
        return execute_sql(sql, {"f": f"%{filter_sub}%"})
    else:
        sql = """
            SELECT 'area_total' as row_type, NULL as item_code,
                   sub_category as item_description, NULL as grn_no, NULL as grn_date,
                   NULL as days,
                   SUM(opening) as opening, SUM(receipt) as receipt,
                   SUM(issue) as issue, SUM(closing) as closing,
                   NULL as area, NULL as item_group, sub_category
            FROM stock_p3
            WHERE row_type = 'item'
            GROUP BY sub_category ORDER BY sub_category
        """
        return execute_sql(sql)


def get_stock_p3_grand_total() -> dict:
    """Single grand total row across all stock_p3 items."""
    sql = """
        SELECT 'grand_total' as row_type, NULL as item_code,
               'Grand Total' as item_description, NULL as grn_no, NULL as grn_date,
               NULL as days,
               SUM(opening) as opening, SUM(receipt) as receipt,
               SUM(issue) as issue, SUM(closing) as closing,
               NULL as area, NULL as item_group, NULL as sub_category
        FROM stock_p3 WHERE row_type = 'item'
    """
    rows = execute_sql(sql)
    return rows[0] if rows else {}

# ─────────────────────────────────────────────────────────────────────────────
# ── SALE ORDERS P1 ───────────────────────
# ─────────────────────────────────────────────────────────────────────────────

SALE_ORDERS_P1_SCHEMA = """
TABLE: sale_orders_p1
ROW TYPES (row_type column):
  - 'order'              → main order line with O.C # (oc_no)
  - 'order_continuation' → additional product lines under same O.C # (no oc_no)
  - 'customer_header'    → placeholder row marking start of a customer block
  - 'customer_total'     → customer-level totals
  - 'salesman_total'     → salesman-level totals
  - 'grand_total'        → overall grand total

COLUMNS:
  id, row_type,
  salesman_name,
  registration_type  ('Registered' or 'Un-Registered'),
  customer_code, customer_name,
  oc_no           (Order Confirmation number, 7-9 digits),
  oc_date         (timestamp — date order was placed),
  cus_po_no       (customer's PO number, NULL if order came via verbal/email/whatsapp),
  order_channel   ('verbal','email','whatsapp','fax','po' — how the order was received),
  code            (internal product/material code),
  product_name,
  dlv_date        (timestamp — committed delivery date),
  remarks         (free text: dispatch ref, "Cancelled", "HOLD", "NEW DEVELOPMENT", etc.),
  rate            (price per piece, PKR),
  pcs_qty         (pieces dispatched so far),
  disp_pcs        (pieces dispatched in this delivery),
  bal_pcs         (balance pieces remaining = pcs_qty - disp_pcs),
  order_qty_kg    (total quantity ordered in KG),
  dispatch_kg     (KG dispatched so far),
  balance_kg      (KG still pending = order_qty_kg - dispatch_kg),
  overdue_days    (days relative to dlv_date: NEGATIVE = overdue by N days, POSITIVE = N days ahead),
  status          ('Active', 'Settled', 'Cancelled'),
  client_code     (customer's internal code at PrintTech),
  prod_line       (production line / job reference number),
  line_label

KEY RULES:
1. ALWAYS filter row_type for data queries:
   - Order detail    → row_type IN ('order', 'order_continuation')
   - Totals only     → row_type IN ('customer_total', 'salesman_total')
   - Grand total     → row_type = 'grand_total'
2. OVERDUE orders   → overdue_days < 0 AND row_type IN ('order','order_continuation')
3. PENDING orders   → balance_kg >= 1 AND row_type IN ('order','order_continuation')
   NOTE: Use >= 1 not > 0. Values between 0 and 1 are rounding noise, not real pending balance.
4. ACTIVE orders    → status = 'Active' AND row_type IN ('order','order_continuation')
5. Name matching    → REGEXP_REPLACE(customer_name,'\\s+',' ','g') ILIKE '%name%'
   Same for salesman → REGEXP_REPLACE(salesman_name,'\\s+',' ','g') ILIKE '%name%'
6. If query returns 0 rows, call fuzzy_search_sale_orders immediately.
7. NEVER sum without row_type filter.
8. FORMAT numbers with commas. Dates as DD-Mon-YYYY.
9. pcs_qty/disp_pcs/bal_pcs are in PIECES. order_qty_kg/dispatch_kg/balance_kg are in KG.
10. order_channel = 'verbal'/'email'/'whatsapp' means no formal PO was raised by the customer.
"""


def fuzzy_name_search_sale_orders_p1(name: str, limit: int = 5) -> list[dict]:
    """Fuzzy customer name search for sale_orders_p1 using pg_trgm."""
    sql = """
        SELECT DISTINCT customer_name,
               ROUND(similarity(lower(customer_name), lower(:name))::numeric, 2) AS score
        FROM sale_orders_p1
        WHERE similarity(lower(customer_name), lower(:name)) > 0.1
        ORDER BY score DESC
        LIMIT :limit
    """
    results = execute_sql(sql, {"name": name, "limit": limit})
    if not results:
        sql2 = """
            SELECT DISTINCT salesman_name,
                   ROUND(similarity(lower(salesman_name), lower(:name))::numeric, 2) AS score
            FROM sale_orders_p1
            WHERE similarity(lower(salesman_name), lower(:name)) > 0.15
            ORDER BY score DESC
            LIMIT :limit
        """
        results = execute_sql(sql2, {"name": name, "limit": limit})
    return results


def get_sale_orders_p1_complete_detail() -> list[dict]:
    """All order rows ordered by id — full sale order listing."""
    return execute_sql(
        "SELECT * FROM sale_orders_p1 ORDER BY id ASC"
    )


def get_sale_orders_p1_summary() -> list[dict]:
    """Customer totals + salesman totals + grand total — summary view."""
    sql = """
        SELECT id, row_type, salesman_name, registration_type,
               customer_code, customer_name,
               order_qty_kg, dispatch_kg, balance_kg,
               pcs_qty, disp_pcs, bal_pcs
        FROM sale_orders_p1
        WHERE row_type IN ('customer_total', 'salesman_total', 'grand_total', 'customer_header')
        ORDER BY id ASC
    """
    return execute_sql(sql)


def get_sale_orders_p1_by_salesman_detail(salesman_name: str) -> list[dict]:
    """All order rows for one salesman including headers and totals."""
    sql = """
        SELECT * FROM sale_orders_p1
        WHERE REGEXP_REPLACE(salesman_name,'\\s+',' ','g') ILIKE :name
          AND row_type IN ('customer_header','order','order_continuation',
                           'customer_total','salesman_total')
        ORDER BY id ASC
    """
    return execute_sql(sql, {"name": f"%{salesman_name}%"})


def get_sale_orders_p1_by_salesman_summary(salesman_name: str) -> list[dict]:
    """Customer totals + salesman total for one salesman."""
    sql = """
        SELECT id, row_type, salesman_name, registration_type,
               customer_code, customer_name,
               order_qty_kg, dispatch_kg, balance_kg,
               pcs_qty, disp_pcs, bal_pcs
        FROM sale_orders_p1
        WHERE REGEXP_REPLACE(salesman_name,'\\s+',' ','g') ILIKE :name
          AND row_type IN ('customer_header','customer_total','salesman_total')
        ORDER BY id ASC
    """
    return execute_sql(sql, {"name": f"%{salesman_name}%"})


def get_sale_orders_p1_by_customer(customer_name: str) -> list[dict]:
    """All rows for a specific customer including continuations and totals."""
    sql = """
        SELECT * FROM sale_orders_p1
        WHERE REGEXP_REPLACE(customer_name,'\\s+',' ','g') ILIKE :name
          AND row_type IN ('customer_header','order','order_continuation','customer_total')
        ORDER BY id ASC
    """
    return execute_sql(sql, {"name": f"%{customer_name}%"})


def get_sale_orders_p1_grand_total() -> dict:
    """Single grand total row."""
    rows = execute_sql(
        "SELECT * FROM sale_orders_p1 WHERE row_type = 'grand_total' LIMIT 1"
    )
    return rows[0] if rows else {}

# ─────────────────────────────────────────────────────────────────────────────
# ── SALE ORDERS P3 ───────────────────────
# ─────────────────────────────────────────────────────────────────────────────

SALE_ORDERS_P3_SCHEMA = """
TABLE: sale_orders_p3
ROW TYPES (row_type column):
  - 'order'              → main order line with O.C # (oc_no)
  - 'order_continuation' → additional product lines under same O.C # (no oc_no)
  - 'customer_header'    → placeholder row marking start of a customer block
  - 'customer_total'     → customer-level totals
  - 'salesman_total'     → salesman-level totals
  - 'grand_total'        → overall grand total

COLUMNS:
  id, row_type,
  salesman_name,
  registration_type  ('Registered' or 'Un-Registered'),
  customer_code, customer_name,
  oc_no           (Order Confirmation number, 7-9 digits),
  oc_date         (timestamp — date order was placed),
  cus_po_no       (customer's PO number, NULL if order came via verbal/email/whatsapp),
  order_channel   ('verbal','email','whatsapp','fax','po' — how the order was received),
  code            (internal product/material code),
  product_name,
  dlv_date        (timestamp — committed delivery date),
  remarks         (free text: dispatch ref, "Cancelled", "HOLD", "NEW DEVELOPMENT", etc.),
  rate            (price per kg, PKR),
  order_qty_kg    (total quantity ordered in KG),
  dispatch_kg     (KG dispatched so far),
  balance_kg      (KG still pending = order_qty_kg - dispatch_kg),
  overdue_days    (days relative to dlv_date: NEGATIVE = overdue by N days, POSITIVE = N days ahead),
  status          ('Active', 'Settled', 'Blocked', 'Cancelled'),
  file_num        (ERP file/job number),
  area            (product/area category e.g. 'CORRUGATION BOXES' — reliable for PT-3),
  line_label

KEY RULES:
1. ALWAYS filter row_type for data queries:
   - Order detail    → row_type IN ('order', 'order_continuation')
   - Totals only     → row_type IN ('customer_total', 'salesman_total')
   - Grand total     → row_type = 'grand_total'
2. OVERDUE orders   → overdue_days < 0 AND row_type IN ('order','order_continuation')
3. PENDING orders   → balance_kg >= 1 AND row_type IN ('order','order_continuation')
   NOTE: Use >= 1 not > 0. Values between 0 and 1 are rounding noise.
4. ACTIVE orders    → status = 'Active' AND row_type IN ('order','order_continuation')
5. Name matching    → REGEXP_REPLACE(customer_name,'\\s+',' ','g') ILIKE '%name%'
   Same for salesman → REGEXP_REPLACE(salesman_name,'\\s+',' ','g') ILIKE '%name%'
6. If query returns 0 rows, call fuzzy_search immediately.
7. NEVER sum without row_type filter.
8. FORMAT numbers with commas. Dates as DD-Mon-YYYY.
9. order_qty_kg/dispatch_kg/balance_kg are in KG. No pcs columns in PT-3.
10. area column is reliable for PT-3 — safe to filter or group by area.
11. order_channel = 'verbal'/'email'/'whatsapp' means no formal PO was raised.
"""


def fuzzy_name_search_sale_orders_p3(name: str, limit: int = 5) -> list[dict]:
    """Fuzzy customer name search for sale_orders_p3 using pg_trgm."""
    sql = """
        SELECT DISTINCT customer_name,
               ROUND(similarity(lower(customer_name), lower(:name))::numeric, 2) AS score
        FROM sale_orders_p3
        WHERE similarity(lower(customer_name), lower(:name)) > 0.1
        ORDER BY score DESC
        LIMIT :limit
    """
    results = execute_sql(sql, {"name": name, "limit": limit})
    if not results:
        sql2 = """
            SELECT DISTINCT salesman_name,
                   ROUND(similarity(lower(salesman_name), lower(:name))::numeric, 2) AS score
            FROM sale_orders_p3
            WHERE similarity(lower(salesman_name), lower(:name)) > 0.15
            ORDER BY score DESC
            LIMIT :limit
        """
        results = execute_sql(sql2, {"name": name, "limit": limit})
    return results


def get_sale_orders_p3_complete_detail() -> list[dict]:
    """All order rows ordered by id — full sale order listing."""
    return execute_sql(
        "SELECT * FROM sale_orders_p3 ORDER BY id ASC"
    )


def get_sale_orders_p3_summary() -> list[dict]:
    """Customer totals + salesman totals + grand total — summary view."""
    sql = """
        SELECT id, row_type, salesman_name, registration_type,
               customer_code, customer_name,
               order_qty_kg, dispatch_kg, balance_kg,
               area
        FROM sale_orders_p3
        WHERE row_type IN ('customer_total', 'salesman_total', 'grand_total', 'customer_header')
        ORDER BY id ASC
    """
    return execute_sql(sql)


def get_sale_orders_p3_by_salesman_detail(salesman_name: str) -> list[dict]:
    """All order rows for one salesman including headers and totals."""
    sql = """
        SELECT * FROM sale_orders_p3
        WHERE REGEXP_REPLACE(salesman_name,'\\s+',' ','g') ILIKE :name
          AND row_type IN ('customer_header','order','order_continuation',
                           'customer_total','salesman_total')
        ORDER BY id ASC
    """
    return execute_sql(sql, {"name": f"%{salesman_name}%"})


def get_sale_orders_p3_by_salesman_summary(salesman_name: str) -> list[dict]:
    """Customer totals + salesman total for one salesman."""
    sql = """
        SELECT id, row_type, salesman_name, registration_type,
               customer_code, customer_name,
               order_qty_kg, dispatch_kg, balance_kg,
               area
        FROM sale_orders_p3
        WHERE REGEXP_REPLACE(salesman_name,'\\s+',' ','g') ILIKE :name
          AND row_type IN ('customer_header','customer_total','salesman_total')
        ORDER BY id ASC
    """
    return execute_sql(sql, {"name": f"%{salesman_name}%"})


def get_sale_orders_p3_by_customer(customer_name: str) -> list[dict]:
    """All rows for a specific customer including continuations and totals."""
    sql = """
        SELECT * FROM sale_orders_p3
        WHERE REGEXP_REPLACE(customer_name,'\\s+',' ','g') ILIKE :name
          AND row_type IN ('customer_header','order','order_continuation','customer_total')
        ORDER BY id ASC
    """
    return execute_sql(sql, {"name": f"%{customer_name}%"})


def get_sale_orders_p3_grand_total() -> dict:
    """Single grand total row."""
    rows = execute_sql(
        "SELECT * FROM sale_orders_p3 WHERE row_type = 'grand_total' LIMIT 1"
    )
    return rows[0] if rows else {}

# ─────────────────────────────────────────────────────────────────────────────
# ── Material Availability PT 1 ───────────────────────
# ─────────────────────────────────────────────────────────────────────────────
MATERIAL_AVAILABILITY_SCHEMA = """
Tables used by the material availability agent:

product_bom — maps each finished product to its required raw materials (BOM), includes micron and density directly
  product_code   TEXT   — 11-digit finished product code  e.g. "95000100001"
  product_name   TEXT   — finished product name           e.g. "CAPPY PULPY ORANGE 1ltr (New)"
  mat_code       TEXT   — 9-digit raw material code       e.g. "002012644"  (matches stock_p1.item_code)
  material_name  TEXT   — raw material name               e.g. "SPET-50u-875mm"
  layer_type     TEXT   — "Printing", "Lamination 1", "Lamination 2", "Lamination 3"
  type_2         TEXT   — "Surface" or "Reverse"
  status         TEXT   — "A" (active) or "U"
  micron         FLOAT  — film thickness in microns (from BOM file directly)
  density        FLOAT  — film density (from BOM file directly)

stock_p1 — current Item Trial Balance for Plant 1
  item_code      TEXT   — 9-digit code (matches product_bom.mat_code)
  closing        FLOAT  — current available stock in Kgs
  row_type       TEXT   — filter to 'item' only

Join pattern:
  product_bom.mat_code = stock_p1.item_code
  micron and density come from product_bom directly — no item_list join needed
  Available stock = SUM(stock_p1.closing) grouped by item_code where row_type = 'item'

GSM formula:
  gsm_per_material  = micron × density
  total_gsm         = SUM(gsm) across all materials for the product
  required_kg       = (gsm_per_material / total_gsm) × order_qty_kg

Sufficiency: closing_stock_kg >= required_kg
"""


def get_materials_for_product(engine, product_name_or_code: str):
    """
    Returns BOM rows with current stock for a product.
    """
    from sqlalchemy import text

    is_code = product_name_or_code.strip().isdigit()
    if is_code:
        where = "b.product_code = :val"
        param = product_name_or_code.strip().zfill(11)
    else:
        where = "b.product_name ILIKE :val"
        param = f"%{product_name_or_code.strip()}%"

    sql = text(f"""
        SELECT
            b.product_code,
            b.product_name,
            b.mat_code,
            b.material_name,
            b.layer_type,
            b.type_2,
            COALESCE(b.micron, 0)   AS micron,
            COALESCE(b.density, 0)  AS density,
            COALESCE(SUM(CASE WHEN s.row_type = 'item' THEN s.closing ELSE 0 END), 0)
                AS closing_stock_kg
        FROM product_bom b
        LEFT JOIN stock_p1 s
            ON s.item_code = b.mat_code
        AND s.row_type = 'item'
        WHERE {where}
        GROUP BY
            b.product_code, b.product_name, b.mat_code, b.material_name,
            b.layer_type, b.type_2, b.micron, b.density
        ORDER BY b.product_code, b.layer_type
    """)

    with engine.connect() as conn:
        rows = conn.execute(sql, {"val": param}).fetchall()

    return [dict(r._mapping) for r in rows]


def fuzzy_search_products(engine, query: str):
    """
    pg_trgm fuzzy search on product_bom.product_name. Returns top 10 matches.
    """
    from sqlalchemy import text

    sql = text("""
        SELECT DISTINCT product_code, product_name,
               similarity(product_name, :q) AS score
        FROM product_bom
        WHERE similarity(product_name, :q) > 0.1
           OR product_name ILIKE :like
        ORDER BY score DESC
        LIMIT 10
    """)

    with engine.connect() as conn:
        rows = conn.execute(sql, {"q": query, "like": f"%{query}%"}).fetchall()

    return [dict(r._mapping) for r in rows]


def check_material_availability(engine, product_name_or_code: str, order_qty_kg: float = None):
    """
    Main availability check with GSM-based kg calculation.

    Formula (from Printech standard):
        GSM        = micron × density          (per material)
        total_GSM  = sum of all material GSMs  (for this product)
        required_kg = (material_GSM / total_GSM) × order_qty_kg

    Returns dict with per-material breakdown and overall pass/fail.
    """
    rows = get_materials_for_product(engine, product_name_or_code)

    if not rows:
        return None

    product_code = rows[0]["product_code"]
    product_name = rows[0]["product_name"]

    # ── GSM calculation ───────────────────────────────────────────────────
    for m in rows:
        m["gsm"] = float(m["micron"] or 0) * float(m["density"] or 0)

    total_gsm = sum(m["gsm"] for m in rows)

    # ── Per-material sufficiency ──────────────────────────────────────────
    missing, insufficient, mat_list = [], [], []

    for m in rows:
        stock = float(m["closing_stock_kg"] or 0)
        gsm_ratio = (m["gsm"] / total_gsm) if total_gsm > 0 else 0

        if order_qty_kg:
            required_kg = round(gsm_ratio * order_qty_kg, 2)
            sufficient  = stock >= required_kg
        else:
            required_kg = None
            sufficient  = stock > 0

        if stock <= 0:
            missing.append(m["material_name"])
        elif order_qty_kg and not sufficient:
            insufficient.append({
                "material":  m["material_name"],
                "required":  required_kg,
                "available": round(stock, 2),
                "shortfall": round(required_kg - stock, 2),
            })

        mat_list.append({
            "mat_code":         m["mat_code"],
            "material_name":    m["material_name"],
            "layer_type":       m["layer_type"],
            "type_2":           m.get("type_2"),
            "micron":           float(m["micron"] or 0),
            "density":          float(m["density"] or 0),
            "gsm":              round(m["gsm"], 4),
            "gsm_ratio":        round(gsm_ratio, 4),
            "required_kg":      required_kg,
            "closing_stock_kg": round(stock, 2),
            "sufficient":       sufficient,
        })

    all_ok = len(missing) == 0 and len(insufficient) == 0

    return {
        "product_code":            product_code,
        "product_name":            product_name,
        "order_qty_kg":            order_qty_kg,
        "total_gsm":               round(total_gsm, 4),
        "materials":               mat_list,
        "all_materials_available": all_ok,
        "missing_materials":       missing,
        "insufficient_materials":  insufficient,
    }

def find_substitute_materials(engine, material_name: str, mat_code: str):
    from sqlalchemy import text

    # Step 1 — get original's micron and width from product_bom
    sql_original = text("""
        SELECT micron, width
        FROM product_bom
        WHERE mat_code = :code
          AND micron > 0
          AND width  > 0
        LIMIT 1
    """)

    with engine.connect() as conn:
        orig = conn.execute(sql_original, {"code": mat_code}).fetchone()

    if not orig:
        return None, []

    orig      = dict(orig._mapping)
    micron    = float(orig["micron"] or 0)
    width     = float(orig["width"]  or 0)

    if micron == 0 or width == 0:
        return orig, []

    # Step 2 — extract material prefix (e.g. "PE" from "PE-50U-1020MM")
    # Take everything before the first hyphen-number pattern
    import re
    prefix_match = re.match(r'^([A-Za-z.]+)', material_name.strip())
    prefix = prefix_match.group(1) if prefix_match else material_name[:4]

    # Step 3 — find nearest microns in product_bom for same prefix
    sql_microns = text("""
        SELECT DISTINCT micron
        FROM product_bom
        WHERE material_name ILIKE :prefix
          AND mat_code != :original_code
          AND micron > 0
        ORDER BY micron
    """)

    with engine.connect() as conn:
        all_microns = [
            float(r[0]) for r in
            conn.execute(sql_microns, {
                "prefix":        f"{prefix}%",
                "original_code": mat_code,
            }).fetchall()
        ]

    below_microns = [m for m in all_microns if m <= micron]
    above_microns = [m for m in all_microns if m >  micron]

    nearest_micron_below = below_microns[-1] if below_microns else None
    nearest_micron_above = above_microns[0]  if above_microns else None

    candidate_microns = {micron}
    if nearest_micron_below: candidate_microns.add(nearest_micron_below)
    if nearest_micron_above: candidate_microns.add(nearest_micron_above)

    # Step 4 — find nearest widths for those microns
    sql_widths = text("""
        SELECT DISTINCT width
        FROM product_bom
        WHERE material_name ILIKE :prefix
          AND mat_code != :original_code
          AND micron = ANY(:microns)
          AND width > 0
        ORDER BY width
    """)

    with engine.connect() as conn:
        all_widths = [
            float(r[0]) for r in
            conn.execute(sql_widths, {
                "prefix":        f"{prefix}%",
                "original_code": mat_code,
                "microns":       list(candidate_microns),
            }).fetchall()
        ]

    below_widths = [w for w in all_widths if w <= width]
    above_widths = [w for w in all_widths if w >  width]

    nearest_width_below = below_widths[-1] if below_widths else None
    nearest_width_above = above_widths[0]  if above_widths else None

    candidate_widths = {width}
    if nearest_width_below: candidate_widths.add(nearest_width_below)
    if nearest_width_above: candidate_widths.add(nearest_width_above)

    # Step 5 — fetch distinct materials with stock
    sql_subs = text("""
        SELECT
            b.mat_code,
            b.material_name,
            b.micron,
            b.width,
            COALESCE(SUM(CASE WHEN s.row_type = 'item' THEN s.closing ELSE 0 END), 0)
                AS stock_kg
        FROM product_bom b
        LEFT JOIN stock_p1 s
            ON s.item_code = b.mat_code
           AND s.row_type = 'item'
        WHERE b.material_name ILIKE :prefix
          AND b.mat_code  != :original_code
          AND b.micron     = ANY(:microns)
          AND b.width      = ANY(:widths)
          AND b.micron     > 0
          AND b.width      > 0
        GROUP BY b.mat_code, b.material_name, b.micron, b.width
        ORDER BY
            ABS(b.micron - :micron) ASC,
            ABS(b.width  - :width)  ASC,
            stock_kg DESC
        LIMIT 10
    """)

    with engine.connect() as conn:
        rows = conn.execute(sql_subs, {
            "prefix":        f"{prefix}%",
            "original_code": mat_code,
            "microns":       list(candidate_microns),
            "widths":        list(candidate_widths),
            "micron":        micron,
            "width":         width,
        }).fetchall()

    return orig, [dict(r._mapping) for r in rows]

# ─────────────────────────────────────────────────────────────────────────────
# ── Material Availability PT-3 ────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

MATERIAL_AVAILABILITY_PT3_SCHEMA = """
Tables used by the material availability PT-3 agent:

product_bom_pt3 — maps each PT-3 finished product to its raw material with dimensions
  product_code   TEXT     — 11-digit finished product code  e.g. "91000100001"
  product_name   TEXT     — finished product description    e.g. "FAIR & YOUNG CREAM 85GM JAR"
  material_name  TEXT     — raw material category label     e.g. "Bleach BOARD", "Duplex POLO", "Kraft"
  ups            FLOAT    — number of ups
  file_no        TEXT     — file number
  width          FLOAT    — material width in inches  (NULL if not specified)
  height         FLOAT    — material height in inches (NULL if not specified)
  gsm            FLOAT    — grams per square meter (stored directly — no micron×density formula)
  weight         FLOAT    — weight
  is_active      BOOLEAN  — True = active product

stock_p3 — current Item Trial Balance for Plant 3
  item_code        TEXT   — raw material code
  item_description TEXT   — raw material description e.g. "Board One 14.75x27.25 - 300"
  closing          FLOAT  — current available stock in kg
  item_group       TEXT   — supplier/brand name e.g. "BOARD ONE NATURAL", "BOHI", "BULLEHSHAH"
  sub_category     TEXT   — material type e.g. "Board", "Paper", "Films" ← use for category filtering
  row_type         TEXT   — filter to 'item' only (one item_code may have multiple GRN rows)

KEY DIFFERENCE FROM PT-1:
  No mat_code join — product_bom_pt3 has no material code.
  Matching is tiered:
    Tier 1: pg_trgm name similarity OR keyword ILIKE candidates, constrained to the
            matching sub_category (when known), re-ranked by dimension proximity
            (WxH-GSM parsed from item_description)
    Tier 2: Pure dimension match across sub_category stocks
    Tier 3: sub_category fallback sorted by dimension distance

GSM formula (when order qty provided):
  total_gsm    = SUM(gsm) across all BOM rows for the product
  required_kg  = (material_gsm / total_gsm) × order_qty_kg
  (if single material: required_kg = order_qty_kg)

Sufficiency: SUM(stock_p3.closing) >= required_kg
"""

import re
from sqlalchemy import text

# ── Constants ─────────────────────────────────────────────────────────────────
_DIM_TOLERANCE = 0.20   # ±20% for dimension score
# product_bom_pt3.width/height are already in inches, same unit as the dims
# parsed out of stock_p3.item_description — no unit conversion needed.

# BOM material_name keyword → stock_p3.sub_category
_PT3_MATERIAL_CATEGORY_MAP = {
    "board":  "Board",
    "duplex": "Board",
    "bleach": "Board",
    "polo":   "Board",
    "kraft":  "Paper",
    "paper":  "Paper",
    "ncr":    "Paper",
    "art":    "Paper",
    "film":   "Films",
    "films":  "Films",
}

# Reusable SQL snippet for summing stock per item
_STOCK_SUM = "COALESCE(SUM(CASE WHEN row_type = 'item' THEN closing ELSE 0 END), 0)"


# ── Dimension helpers ─────────────────────────────────────────────────────────

def _parse_dims(desc: str):
    """
    Parse (width_inch, height_inch, gsm) from stock item_description strings.
    Handles two formats:
      WxH format : "Board One 14.75x27.25 - 300"  → (14.75, 27.25, 300)
      Reel format : "Econo Reel 40\" - 280"         → (40.0, None, 280)
                    "Bulleshah Reel 40\" - 300"      → (40.0, None, 300)
    Returns (width_inch, height_inch, gsm) — height is None for reels.
    """
    desc = desc or ""

    # WxH format: two numbers separated by x/X/×
    m = re.search(
        r'(\d+(?:\.\d+)?)\s*[xX×]\s*(\d+(?:\.\d+)?)(?:\s*[-–]\s*(\d+(?:\.\d+)?))?',
        desc
    )
    if m:
        return float(m.group(1)), float(m.group(2)), (float(m.group(3)) if m.group(3) else None)

    # Reel format: single number followed by " (inch mark) and optional - GSM
    m = re.search(
        r'(\d+(?:\.\d+)?)\s*[""\']\s*[-–]?\s*(\d+(?:\.\d+)?)?',
        desc
    )
    if m and m.group(1):
        gsm = float(m.group(2)) if m.group(2) else None
        return float(m.group(1)), None, gsm

    return None, None, None


def _dim_score(bom_w, bom_h, bom_gsm, sw, sh, sg):
    """
    Score 0–1 for how close stock dims are to BOM dims.
    BOM dims and stock dims are both in inches (or None for reels with no height) —
    no unit conversion needed; product_bom_pt3.width/height are already inches.
    Higher = better. 0 = outside tolerance or no comparable dims.
    For reels (sh=None): scores on width + gsm only.
    """
    scores = []
    # Width — always try to compare
    if bom_w and sw:
        scores.append(max(0.0, 1.0 - abs(bom_w - sw) / max(bom_w, 0.001) / _DIM_TOLERANCE))
    # Height — skip if stock has no height (reel format)
    if bom_h and sh:
        scores.append(max(0.0, 1.0 - abs(bom_h - sh) / max(bom_h, 0.001) / _DIM_TOLERANCE))
    # GSM
    if bom_gsm and sg:
        scores.append(max(0.0, 1.0 - abs(bom_gsm - sg) / max(bom_gsm, 0.001) / _DIM_TOLERANCE))
    return sum(scores) / len(scores) if scores else 0.0


def _dim_dist(bom_w, bom_h, bom_gsm, sw, sh, sg):
    """
    Raw dimension distance (lower = closer). Used for last-resort nearest sort.
    BOM and stock dims are both in inches — no unit conversion needed.
    Skips height if stock has no height (reel). Returns inf if nothing to compare.
    """
    dists = []
    if bom_w and sw:
        dists.append(abs(bom_w - sw) / max(bom_w, 0.001))
    if bom_h and sh:
        dists.append(abs(bom_h - sh) / max(bom_h, 0.001))
    if bom_gsm and sg:
        dists.append(abs(bom_gsm - sg) / max(bom_gsm, 0.001))
    return sum(dists) / len(dists) if dists else float("inf")


def _score_and_sort(rows, bom_w, bom_h, bom_gsm, name_sim_key="sim"):
    """
    Enrich a list of stock row dicts with parsed dims + dim_score + combined_score,
    then sort best-first. Mutates rows in place, returns them.
    combined_score = 0.4 * name_sim + 0.6 * dim_score
    """
    has_dims = any(x and x > 0 for x in [bom_w, bom_h, bom_gsm])
    for r in rows:
        sw, sh, sg = _parse_dims(r["item_name"])
        r["parsed_width"]  = sw
        r["parsed_height"] = sh
        r["parsed_gsm"]    = sg
        r["dim_score"]     = _dim_score(bom_w, bom_h, bom_gsm, sw, sh, sg) if has_dims else 0.0
        sim = float(r.get(name_sim_key) or 0)
        r["combined_score"] = 0.4 * sim + 0.6 * r["dim_score"] if has_dims else sim
    rows.sort(key=lambda x: x["combined_score"], reverse=True)
    return rows


def _dim_matches_strict(bom_w, bom_h, bom_gsm, sw, sh, sg, tolerance=_DIM_TOLERANCE):
    """
    True only if EVERY comparable dimension (present on both BOM and stock
    side) is independently within tolerance. Unlike _dim_score — which
    averages across axes, so one close axis can offset two badly-off ones —
    this requires width AND height AND gsm to each pass on their own
    whenever both sides have a value for that axis.

    Used for group-level "does this brand genuinely stock something near
    this size" filtering. NOT used by the tiered item matcher, which
    intentionally keeps the looser averaged score to cast a wide candidate
    net before re-ranking.

    Requires at least one comparable axis to exist; an item with nothing
    comparable to the BOM dims returns False rather than passing by default.
    """
    checked = False
    if bom_w and sw:
        checked = True
        if abs(bom_w - sw) / max(bom_w, 0.001) > tolerance:
            return False
    if bom_h and sh:
        checked = True
        if abs(bom_h - sh) / max(bom_h, 0.001) > tolerance:
            return False
    if bom_gsm and sg:
        checked = True
        if abs(bom_gsm - sg) / max(bom_gsm, 0.001) > tolerance:
            return False
    return checked


def _sub_category_for(material_name: str):
    """Return the stock_p3.sub_category that matches this BOM material_name, or None."""
    lower = material_name.lower()
    return next((v for k, v in _PT3_MATERIAL_CATEGORY_MAP.items() if k in lower), None)


def _rank_rows_by_dimension(rows, bom_w, bom_h, bom_gsm, limit=8):
    """
    Rank stock rows (each needs 'item_name' for dim parsing and
    'total_closing_kg') by closeness to bom_w/bom_h/bom_gsm (inches/gsm,
    same units on both sides — no conversion).

    Gating uses STRICT per-axis tolerance (_dim_matches_strict), never the
    averaged dim_score — averaging lets one close axis (commonly GSM) offset
    two badly-off ones (width/height), which produced a wrong "reliable"
    match in testing (a 21.67x31" item returned for a 36x18.5" requirement,
    purely because its GSM happened to be close). dim_score is still
    computed and used only to ORDER results within a tier, never to decide
    whether an item qualifies for one.

    Returns best-first:
      1) near-exact: every comparable axis within ±10%, if any exist
      2) good: every comparable axis within ±20%, if any exist
      3) nearest by raw distance, uncapped — last resort so the caller always
         gets ranked options rather than an empty result
    No BOM dims given → sorted by stock quantity only.
    """
    if not rows:
        return []

    has_dims = any(x and x > 0 for x in [bom_w, bom_h, bom_gsm])
    if not has_dims:
        return sorted(rows, key=lambda r: float(r.get("total_closing_kg") or 0), reverse=True)[:limit]

    _score_and_sort(rows, bom_w, bom_h, bom_gsm)  # populates parsed_width/height/gsm + dim_score; sorts by combined_score

    near_exact = [r for r in rows if _dim_matches_strict(
        bom_w, bom_h, bom_gsm, r["parsed_width"], r["parsed_height"], r["parsed_gsm"], tolerance=0.10
    )]
    if near_exact:
        return near_exact[:limit]

    good = [r for r in rows if _dim_matches_strict(
        bom_w, bom_h, bom_gsm, r["parsed_width"], r["parsed_height"], r["parsed_gsm"]
    )]
    if good:
        return good[:limit]

    rows_sorted = sorted(rows, key=lambda r: _dim_dist(
        bom_w, bom_h, bom_gsm, r["parsed_width"], r["parsed_height"], r["parsed_gsm"]
    ))
    return rows_sorted[:limit]


def _fetch_stock_rows(engine, sql_str, params):
    """Run a query and return list of dicts."""
    with engine.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(text(sql_str), params).fetchall()]


# ── Core matching ─────────────────────────────────────────────────────────────

def _match_stock_p3_for_material(engine, material_name: str,
                                  bom_width=None, bom_height=None, bom_gsm=None):
    """
    Tiered match of a BOM material_name + dims to stock_p3 items.
    Returns (matches, tier) — matches are dicts sorted best → worst.
    """
    has_dims = any(x and x > 0 for x in [bom_width, bom_height, bom_gsm])
    sub_cat  = _sub_category_for(material_name)

    # ── Tier 1a: pg_trgm fuzzy name, constrained to sub_category when known ─
    cat_filter = "AND sub_category ILIKE :cat" if sub_cat else ""
    t1_params  = {"mat": material_name}
    if sub_cat:
        t1_params["cat"] = f"%{sub_cat}%"

    candidates = _fetch_stock_rows(engine, f"""
        SELECT item_code, item_description AS item_name,
               {_STOCK_SUM} AS total_closing_kg,
               similarity(LOWER(item_description), LOWER(:mat)) AS sim
        FROM stock_p3
        WHERE similarity(LOWER(item_description), LOWER(:mat)) > 0.10
        {cat_filter}
        GROUP BY item_code, item_description
        ORDER BY sim DESC LIMIT 20
    """, t1_params)

    # ── Tier 1b: keyword ILIKE if fuzzy found nothing (same category constraint) ─
    if not candidates:
        keywords = sorted([w for w in material_name.upper().split() if len(w) > 3],
                          key=len, reverse=True)
        for kw in keywords:
            candidates = _fetch_stock_rows(engine, f"""
                SELECT item_code, item_description AS item_name,
                       {_STOCK_SUM} AS total_closing_kg, 0.0 AS sim
                FROM stock_p3
                WHERE UPPER(item_description) LIKE :kw
                {cat_filter}
                GROUP BY item_code, item_description
                ORDER BY total_closing_kg DESC LIMIT 20
            """, {**t1_params, "kw": f"%{kw}%"})
            if candidates:
                break

    # Score + filter if we have BOM dims. Gate on STRICT per-axis tolerance,
    # not averaged dim_score — a candidate whose GSM happens to be close but
    # whose width/height are badly off must NOT pass as a "reliable" Tier 1
    # match (confirmed bug: this previously let e.g. a 21.67x31" item through
    # for a 36x18.5" requirement on GSM-closeness alone). dim_score is still
    # used for ordering, just not for the pass/fail decision.
    if candidates:
        _score_and_sort(candidates, bom_width, bom_height, bom_gsm)
        if has_dims:
            good = [c for c in candidates if _dim_matches_strict(
                bom_width, bom_height, bom_gsm,
                c["parsed_width"], c["parsed_height"], c["parsed_gsm"]
            )]
            if good:
                return good[:5], 1
            # Name matched but dims all wrong — fall through to Tier 2
        else:
            return candidates[:5], 1

    # ── Tier 2: dimension-only across sub_category (or all if no category) ─
    if has_dims:
        cat_filter = "AND sub_category ILIKE :cat" if sub_cat else ""
        params = {"cat": f"%{sub_cat}%"} if sub_cat else {}
        all_rows = _fetch_stock_rows(engine, rf"""
            SELECT item_code, item_description AS item_name,
                   {_STOCK_SUM} AS total_closing_kg, 0.0 AS sim
            FROM stock_p3
            WHERE item_description ~ '[0-9]+(\.[0-9]+)?([xX][0-9]|")'
            {cat_filter}
            GROUP BY item_code, item_description LIMIT 200
        """, params)

        _score_and_sort(all_rows, bom_width, bom_height, bom_gsm)
        # Same strict gate as Tier 1 — `dim_score > 0` was too permissive
        # (near-zero bar, same averaging flaw).
        scored = [r for r in all_rows if _dim_matches_strict(
            bom_width, bom_height, bom_gsm,
            r["parsed_width"], r["parsed_height"], r["parsed_gsm"]
        )]
        if scored:
            return scored[:5], 2

        # Tier 2b: nearest by raw distance — no threshold
        nearest = [r for r in all_rows if r.get("parsed_width") or r.get("parsed_gsm")]
        nearest.sort(key=lambda r: _dim_dist(
            bom_width, bom_height, bom_gsm,
            r["parsed_width"], r["parsed_height"], r["parsed_gsm"]
        ))
        if nearest:
            return nearest[:5], 2

    # ── Tier 3: sub_category fallback sorted by dimension distance ─────────
    if sub_cat:
        t3_rows = _fetch_stock_rows(engine, f"""
            SELECT item_code, item_description AS item_name,
                   {_STOCK_SUM} AS total_closing_kg, 0.0 AS sim
            FROM stock_p3
            WHERE sub_category ILIKE :cat
            GROUP BY item_code, item_description LIMIT 200
        """, {"cat": f"%{sub_cat}%"})

        if t3_rows:
            if has_dims:
                _score_and_sort(t3_rows, bom_width, bom_height, bom_gsm)
                t3_rows.sort(key=lambda r: _dim_dist(
                    bom_width, bom_height, bom_gsm,
                    r["parsed_width"], r["parsed_height"], r["parsed_gsm"]
                ))
            else:
                t3_rows.sort(key=lambda r: r["total_closing_kg"], reverse=True)
            return t3_rows[:5], 3

    return [], 3


# ── Public query functions ────────────────────────────────────────────────────

def fuzzy_search_products_pt3(engine, query: str):
    """pg_trgm fuzzy search on product_bom_pt3.product_name. Returns top 10."""
    rows = _fetch_stock_rows(engine, """
        SELECT DISTINCT product_code, product_name,
               similarity(LOWER(product_name), LOWER(:q)) AS score
        FROM product_bom_pt3
        WHERE similarity(LOWER(product_name), LOWER(:q)) > 0.08
           OR product_name ILIKE :like
        ORDER BY score DESC LIMIT 10
    """, {"q": query, "like": f"%{query}%"})
    return rows


def get_materials_for_product_pt3(engine, product_name_or_code: str):
    """Returns all product_bom_pt3 rows for a product (best match only if name search)."""
    is_code = product_name_or_code.strip().isdigit() and len(product_name_or_code.strip()) == 11
    where   = "product_code = :val" if is_code else "product_name ILIKE :val"
    param   = product_name_or_code.strip() if is_code else f"%{product_name_or_code.strip()}%"

    rows = _fetch_stock_rows(engine, f"""
        SELECT product_code, product_name, material_name,
               width, height, gsm, ups, file_no, weight, is_active
        FROM product_bom_pt3
        WHERE {where}
        ORDER BY product_code
    """, {"val": param})

    if not rows or is_code:
        return rows
    # Name search: clip to best-matching product only
    best_code = rows[0]["product_code"]
    return [r for r in rows if r["product_code"] == best_code]


def check_material_availability_pt3(engine, product_name_or_code: str, order_qty_kg: float = None):
    """
    Main PT-3 availability check. Matches each BOM material to stock_p3
    using dimension-aware tiered matching, then checks sufficiency.
    """
    bom_rows = get_materials_for_product_pt3(engine, product_name_or_code)
    if not bom_rows:
        return None

    product_code    = bom_rows[0]["product_code"]
    product_name    = bom_rows[0]["product_name"]
    total_gsm       = sum(float(r["gsm"] or 0) for r in bom_rows)
    single_material = len(bom_rows) == 1
    missing, insufficient, mat_list = [], [], []

    for r in bom_rows:
        mat_name   = r["material_name"] or ""
        gsm_val    = float(r["gsm"] or 0)
        bom_w, bom_h = r["width"], r["height"]

        if order_qty_kg:
            required_kg = round(order_qty_kg if (single_material or not total_gsm)
                                else (gsm_val / total_gsm) * order_qty_kg, 2)
        else:
            required_kg = None

        stock_matches, tier = _match_stock_p3_for_material(engine, mat_name, bom_w, bom_h, gsm_val)

        if stock_matches:
            best         = stock_matches[0]
            stock_kg     = round(float(best["total_closing_kg"] or 0), 2)
            matched_name = best["item_name"]
            matched_code = best["item_code"]
            dim_score    = best.get("dim_score", 0.0)
        else:
            stock_kg = 0.0; matched_name = matched_code = None; dim_score = 0.0

        if stock_kg <= 0:
            sufficient = False
            missing.append(mat_name)
        elif required_kg is not None and stock_kg < required_kg:
            sufficient = False
            insufficient.append({
                "material": mat_name, "required": required_kg,
                "available": stock_kg, "shortfall": round(required_kg - stock_kg, 2),
            })
        else:
            sufficient = True

        mat_list.append({
            "material_name":     mat_name,
            "gsm":               gsm_val,
            "width":             bom_w,
            "height":            bom_h,
            "required_kg":       required_kg,
            "matched_item_code": matched_code,
            "matched_item_name": matched_name,
            "match_tier":        tier,
            "dim_score":         round(dim_score, 2),
            "alt_matches":       [dict(m) for m in stock_matches[1:5]],
            "closing_stock_kg":  stock_kg,
            "sufficient":        sufficient,
        })

    return {
        "product_code":            product_code,
        "product_name":            product_name,
        "order_qty_kg":            order_qty_kg,
        "total_gsm":               round(total_gsm, 4),
        "materials":               mat_list,
        "all_materials_available": len(missing) == 0 and len(insufficient) == 0,
        "missing_materials":       missing,
        "insufficient_materials":  insufficient,
    }


def search_stock_p3_direct(engine, query: str,
                            width: float = None, height: float = None, gsm: float = None,
                            limit: int = 8):
    """
    Direct fuzzy search of stock_p3 by item_description.
    Constrained to the matching sub_category when the query resolves to one
    (same mapping used by the tiered BOM matcher), so a brand/group name that
    happens to share a word with the query (e.g. "Board One") doesn't leak in
    for an unrelated category.

    If width/height/gsm are given, the candidate pool is additionally ranked
    by dimension closeness via _rank_rows_by_dimension (same strict, tiered
    fallback standard used everywhere else in this module) — this is the
    path used for a material whose name doesn't resolve to a known category
    (sub_cat is None), which previously returned a flat, unranked list even
    when the caller had real dims to rank against. Without dims, behavior is
    unchanged (text-similarity/stock-quantity order only).
    """
    sub_cat  = _sub_category_for(query)
    has_dims = any(x and x > 0 for x in [width, height, gsm])
    # Dimension ranking needs a wider candidate pool than the final result
    # count — pulling only `limit` sim-ranked rows up front would throw away
    # items that score low on text similarity but are actually the closest
    # dimension match (exactly the WTL-style gap this fix addresses).
    fetch_limit = 200 if has_dims else limit

    if sub_cat:
        # The query is a BOM category label (e.g. "DUPLEX BOARD IMPORTED"), not a
        # real stock item name — it won't share text with most brands in that
        # category (ECONO REELS, BULLEHSHAH, etc). Once we know the category,
        # that IS the relevance signal: pull every item in it, no text-similarity
        # gate on top. sim is still computed so same-text matches (e.g. "Board
        # One") sort first when there are no dims to rank by instead.
        rows = _fetch_stock_rows(engine, f"""
            SELECT item_code, item_description AS item_name,
                   {_STOCK_SUM} AS total_closing_kg,
                   item_group, sub_category,
                   similarity(LOWER(item_description), LOWER(:q)) AS sim
            FROM stock_p3
            WHERE sub_category ILIKE :cat
            GROUP BY item_code, item_description, sub_category, item_group
            ORDER BY sim DESC, total_closing_kg DESC LIMIT :lim
        """, {"q": query, "cat": f"%{sub_cat}%", "lim": fetch_limit})
        if rows:
            return _rank_rows_by_dimension(rows, width, height, gsm, limit) if has_dims else rows[:limit]
        # Category resolved but nothing in stock for it — fall through to the
        # unconstrained text search below rather than returning nothing.

    rows = _fetch_stock_rows(engine, f"""
        SELECT item_code, item_description AS item_name,
               {_STOCK_SUM} AS total_closing_kg,
               item_group, sub_category,
               similarity(LOWER(item_description), LOWER(:q)) AS sim
        FROM stock_p3
        WHERE similarity(LOWER(item_description), LOWER(:q)) > 0.05
           OR LOWER(item_description) LIKE LOWER(:like)
        GROUP BY item_code, item_description, sub_category, item_group
        ORDER BY sim DESC LIMIT :lim
    """, {"q": query, "like": f"%{query}%", "lim": fetch_limit})
    return _rank_rows_by_dimension(rows, width, height, gsm, limit) if has_dims else rows


def get_item_groups_for_material_pt3(engine, material_name: str,
                                      bom_width=None, bom_height=None, bom_gsm=None):
    """
    Resolve a BOM material_name to its stock_p3 sub_category, then return the
    distinct item_group brands stocked in that category — each with item
    count and total closing stock, best-stocked first.

    When bom_width/height/gsm are given, counts/sums ONLY the items in each
    group where EVERY comparable dimension independently falls within ±20%
    tolerance (strict AND — not an averaged score, so an item can't pass by
    being close on only one axis while badly off on the others) — NOT every
    item the brand carries. A brand with huge stock in an unrelated size
    should not outrank a brand that actually stocks something close to the
    needed dimension. Without dims, falls back to totalling every item in the
    group (nothing to filter by).

    Used as step 1 of the group-first matching flow: when a direct name+dim
    match isn't confident, show the user which brands have stock NEAR this
    size (e.g. BOHI, BULLEHSHAH, POLO for "Board") so they can pick one,
    instead of dumping every item across every brand regardless of size.

    Returns (sub_cat, rows) — sub_cat is None if material_name doesn't map to
    a known category; rows is empty if nothing near that size is in stock.
    """
    sub_cat = _sub_category_for(material_name)
    if not sub_cat:
        return None, []

    raw_rows = _fetch_stock_rows(engine, f"""
        SELECT item_code, item_description AS item_name, item_group,
               {_STOCK_SUM} AS total_closing_kg
        FROM stock_p3
        WHERE row_type = 'item' AND sub_category ILIKE :cat
        GROUP BY item_code, item_description, item_group
    """, {"cat": f"%{sub_cat}%"})

    has_dims = any(x and x > 0 for x in [bom_width, bom_height, bom_gsm])
    if has_dims:
        near = []
        for r in raw_rows:
            sw, sh, sg = _parse_dims(r["item_name"])
            if _dim_matches_strict(bom_width, bom_height, bom_gsm, sw, sh, sg):
                near.append(r)
        raw_rows = near

    groups = {}
    for r in raw_rows:
        g = r["item_group"] or "(none)"
        entry = groups.setdefault(g, {"item_group": g, "n_items": 0, "total_closing_kg": 0.0})
        entry["n_items"] += 1
        entry["total_closing_kg"] += float(r["total_closing_kg"] or 0)

    rows = [g for g in groups.values() if g["total_closing_kg"] > 0]
    rows.sort(key=lambda x: x["total_closing_kg"], reverse=True)
    return sub_cat, rows


def match_stock_p3_by_group_dimension(engine, item_group: str,
                                       bom_width=None, bom_height=None, bom_gsm=None,
                                       limit: int = 8):
    """
    Step 2 of the group-first matching flow: within ONE chosen item_group
    (brand the user picked, e.g. "BOHI"), rank stock_p3 items by closeness to
    the BOM material's width/height/gsm (all inches — same unit as
    product_bom_pt3 and as parsed stock dims; no conversion needed).

    Delegates to _rank_rows_by_dimension: near-exact (all axes within ±10%)
    first if any exist, else "good" (all axes within ±20%), else nearest by
    raw distance as a last resort — strict per-axis gating, not an averaged
    score, so the user always gets ranked options within the group they
    picked and never a match that's only close on one axis. No dims given →
    falls back to sorting by stock quantity.
    """
    rows = _fetch_stock_rows(engine, f"""
        SELECT item_code, item_description AS item_name,
               {_STOCK_SUM} AS total_closing_kg, item_group, sub_category, 0.0 AS sim
        FROM stock_p3
        WHERE row_type = 'item' AND item_group ILIKE :grp
        GROUP BY item_code, item_description, item_group, sub_category
    """, {"grp": f"%{item_group}%"})

    return _rank_rows_by_dimension(rows, bom_width, bom_height, bom_gsm, limit)


def find_substitute_materials_pt3(engine, material_name: str,
                                   bom_width=None, bom_height=None, bom_gsm=None):
    """
    Find substitutes for an out-of-stock PT-3 material, within the same
    sub_category.

    ALWAYS pass bom_width/height/gsm when the caller has them (from
    get_product_bom_pt3 / check_availability_pt3) — without them this
    previously sorted purely by stock quantity with zero size awareness,
    which surfaced e.g. a 57"-wide reel as the top "substitute" for a
    36"-wide requirement. With dims given, results are ranked by
    _rank_rows_by_dimension (strict per-axis tolerance, nearest-distance
    fallback) — the same standard used everywhere else in this module.

    Returns (material_name, rows).
    """
    sub_cat = _sub_category_for(material_name)

    if sub_cat:
        raw_rows = _fetch_stock_rows(engine, f"""
            SELECT item_code, item_description AS item_name,
                   {_STOCK_SUM} AS total_closing_kg, sub_category
            FROM stock_p3
            WHERE row_type = 'item' AND sub_category ILIKE :cat
            GROUP BY item_code, item_description, sub_category
            HAVING {_STOCK_SUM} > 0
        """, {"cat": f"%{sub_cat}%"})
        rows = _rank_rows_by_dimension(raw_rows, bom_width, bom_height, bom_gsm, limit=8)
    else:
        # Keyword fallback when the category can't be resolved at all.
        # No sub_category to scope by, so dimension ranking isn't meaningful
        # here either — keep this path as a plain stock-quantity sort.
        keywords = sorted([w for w in material_name.upper().split() if len(w) > 3],
                          key=len, reverse=True)
        rows = []
        for kw in keywords:
            rows = _fetch_stock_rows(engine, f"""
                SELECT item_code, item_description AS item_name,
                       {_STOCK_SUM} AS total_closing_kg, sub_category
                FROM stock_p3
                WHERE row_type = 'item' AND UPPER(item_description) LIKE :kw
                GROUP BY item_code, item_description, sub_category
                HAVING {_STOCK_SUM} > 0
                ORDER BY total_closing_kg DESC LIMIT 8
            """, {"kw": f"%{kw}%"})
            if rows:
                break

    return material_name, rows