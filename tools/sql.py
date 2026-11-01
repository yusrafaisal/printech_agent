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
  width          FLOAT    — material width in mm  (NULL if not specified)
  height         FLOAT    — material height in mm (NULL if not specified)
  gsm            FLOAT    — grams per square meter (stored directly — no micron×density formula)
  weight         FLOAT    — weight
  is_active      BOOLEAN  — True = active product

stock_p3 — current Item Trial Balance for Plant 3
  item_code        TEXT   — raw material code
  item_description TEXT   — raw material description e.g. "Board One 14.75x27.25 - 300"
  closing          FLOAT  — current available stock in kg
  item_group       TEXT   — e.g. "BOARD ONE NATURAL", "PAPER", "PLATES"
  sub_category     TEXT   — e.g. "Board", "Paper", "Chemicals & Others"
  row_type         TEXT   — filter to 'item' only
  (one item_code may have multiple GRN-level rows — always SUM(closing))

KEY DIFFERENCE FROM PT-1:
  No mat_code join — product_bom_pt3 has no material code.
  Matching is tiered:
    Tier 1: Candidates found by pg_trgm name similarity OR keyword ILIKE,
            then re-ranked by dimension proximity (width, height, gsm parsed
            from item_description pattern "Name WxH - GSM")
    Tier 2: Dimension-only match — parse all stock descriptions and find
            nearest width/height/gsm regardless of name
    Tier 3: item_group category fallback

GSM formula (when order qty provided):
  If a product has multiple BOM rows:
    total_gsm    = SUM(gsm) across all rows for the product
    required_kg  = (material_gsm / total_gsm) × order_qty_kg
  If only one row:
    required_kg  = order_qty_kg

Sufficiency: SUM(stock_p3.closing) >= required_kg
"""

# ── Category map for Tier 3 fallback ─────────────────────────────────────────
_PT3_MATERIAL_CATEGORY_MAP = {
    "board":   "BOARD",
    "duplex":  "BOARD",
    "bleach":  "BOARD",
    "polo":    "BOARD",
    "kraft":   "PAPER",
    "paper":   "PAPER",
    "ncr":     "PAPER",
    "art":     "PAPER",
}

# Dimension tolerance: ±20% (loose because BOM dims are in mm, stock dims are in inches)
# BOM width/height are in mm; stock descriptions use inches.
# 1 inch = 25.4 mm — conversion applied before comparison.
_DIM_TOLERANCE = 0.20
_MM_TO_INCH = 1 / 25.4


def _parse_dims_from_description(desc: str):
    """
    Parse width, height, gsm from stock item_description strings like:
      "Board One 14.75x27.25 - 300"
      "Art Paper 20x30 - 115 chenming gloss"
      "Board One 14.75x27.25 - 300"
    Returns (width_inch, height_inch, gsm) or (None, None, None) if no match.
    """
    import re
    # Pattern: two numbers separated by x, optionally followed by - and a number
    m = re.search(r'(\d+(?:\.\d+)?)\s*[xX×]\s*(\d+(?:\.\d+)?)(?:\s*[-–]\s*(\d+(?:\.\d+)?))?', desc)
    if not m:
        return None, None, None
    w = float(m.group(1))
    h = float(m.group(2))
    g = float(m.group(3)) if m.group(3) else None
    return w, h, g


def _dimension_score(bom_w_mm, bom_h_mm, bom_gsm, stock_w_inch, stock_h_inch, stock_gsm):
    """
    Returns a score 0.0–1.0 based on how close stock dimensions are to BOM dimensions.
    BOM is in mm, stock is in inches — convert BOM to inches first.
    Higher = better match. Returns 0 if all dims are None/missing.
    """
    scores = []

    if bom_w_mm and stock_w_inch:
        bom_w_inch = bom_w_mm * _MM_TO_INCH
        diff = abs(bom_w_inch - stock_w_inch) / max(bom_w_inch, 0.001)
        scores.append(max(0.0, 1.0 - diff / _DIM_TOLERANCE))

    if bom_h_mm and stock_h_inch:
        bom_h_inch = bom_h_mm * _MM_TO_INCH
        diff = abs(bom_h_inch - stock_h_inch) / max(bom_h_inch, 0.001)
        scores.append(max(0.0, 1.0 - diff / _DIM_TOLERANCE))

    if bom_gsm and stock_gsm:
        diff = abs(bom_gsm - stock_gsm) / max(bom_gsm, 0.001)
        scores.append(max(0.0, 1.0 - diff / _DIM_TOLERANCE))

    return sum(scores) / len(scores) if scores else 0.0


def _dimension_distance(bom_w_mm, bom_h_mm, bom_gsm, stock_w_inch, stock_h_inch, stock_gsm):
    """
    Returns total relative distance across available dimensions (lower = closer).
    Used as a last-resort sort key when no item scores above 0 in _dimension_score.
    Converts BOM mm to inches before comparing.
    Returns infinity if no dimensions available to compare.
    """
    dists = []
    if bom_w_mm and stock_w_inch:
        bom_w_inch = bom_w_mm * _MM_TO_INCH
        dists.append(abs(bom_w_inch - stock_w_inch) / max(bom_w_inch, 0.001))
    if bom_h_mm and stock_h_inch:
        bom_h_inch = bom_h_mm * _MM_TO_INCH
        dists.append(abs(bom_h_inch - stock_h_inch) / max(bom_h_inch, 0.001))
    if bom_gsm and stock_gsm:
        dists.append(abs(bom_gsm - stock_gsm) / max(bom_gsm, 0.001))
    return sum(dists) / len(dists) if dists else float("inf")


def _match_stock_p3_for_material(engine, material_name: str,
                                  bom_width=None, bom_height=None, bom_gsm=None):
    """
    Tiered matching of a BOM material_name + dimensions to stock_p3 items.

    Strategy:
      Tier 1: Get name candidates (pg_trgm OR keyword ILIKE), then re-rank
              by dimension proximity (parse WxH-GSM from item_description).
              Best combined score wins.
      Tier 2: If no name candidates, find nearest dimensions across ALL stock items
              in the same category — pure dimension match.
      Tier 3: Category fallback (item_group) ordered by stock qty.

    Returns: (matches, tier)
      matches — list of dicts with item_code, item_name, total_closing_kg,
                parsed_width, parsed_height, parsed_gsm, dim_score
      tier    — 1, 2, or 3
    """
    from sqlalchemy import text

    has_dims = any(x is not None and x > 0 for x in [bom_width, bom_height, bom_gsm])

    # ── Step 1: Get name candidates (fuzzy OR keyword) ────────────────────
    sql_name = text("""
        SELECT item_code, item_description AS item_name,
               COALESCE(SUM(CASE WHEN row_type = 'item' THEN closing ELSE 0 END), 0)
                   AS total_closing_kg,
               similarity(LOWER(item_description), LOWER(:mat)) AS sim
        FROM stock_p3
        WHERE similarity(LOWER(item_description), LOWER(:mat)) > 0.10
        GROUP BY item_code, item_description
        ORDER BY sim DESC
        LIMIT 20
    """)
    with engine.connect() as conn:
        name_candidates = conn.execute(sql_name, {"mat": material_name}).fetchall()
    name_candidates = [dict(r._mapping) for r in name_candidates]

    # If name fuzzy failed, try keyword ILIKE
    if not name_candidates:
        keywords = sorted(
            [w for w in material_name.upper().split() if len(w) > 3],
            key=len, reverse=True
        )
        for kw in keywords:
            sql_kw = text("""
                SELECT item_code, item_description AS item_name,
                       COALESCE(SUM(CASE WHEN row_type = 'item' THEN closing ELSE 0 END), 0)
                           AS total_closing_kg,
                       0.0 AS sim
                FROM stock_p3
                WHERE UPPER(item_description) LIKE :kw
                GROUP BY item_code, item_description
                ORDER BY total_closing_kg DESC
                LIMIT 20
            """)
            with engine.connect() as conn:
                kw_rows = conn.execute(sql_kw, {"kw": f"%{kw}%"}).fetchall()
            if kw_rows:
                name_candidates = [dict(r._mapping) for r in kw_rows]
                break

    # ── Step 2: Re-rank name candidates by dimension score ────────────────
    if name_candidates:
        for c in name_candidates:
            sw, sh, sg = _parse_dims_from_description(c["item_name"])
            c["parsed_width"]  = sw
            c["parsed_height"] = sh
            c["parsed_gsm"]    = sg

            if has_dims:
                c["dim_score"] = _dimension_score(
                    bom_width, bom_height, bom_gsm, sw, sh, sg
                )
                # Combined score: 40% name similarity + 60% dimension match
                c["combined_score"] = 0.4 * float(c["sim"]) + 0.6 * c["dim_score"]
            else:
                c["dim_score"]      = 0.0
                c["combined_score"] = float(c["sim"])

        # Sort by combined score descending
        name_candidates.sort(key=lambda x: x["combined_score"], reverse=True)

        # If we have BOM dimensions, reject candidates where dim_score is too low
        # (name matched but dimensions are completely wrong — don't trust it)
        if has_dims:
            good = [c for c in name_candidates if c["dim_score"] >= 0.1]
            if good:
                return good[:5], 1
            # All name candidates had bad dimension scores — fall through to Tier 2
        else:
            return name_candidates[:5], 1

    # ── Tier 2: Dimension-only match across category ──────────────────────
    if has_dims:
        mat_lower = material_name.lower()
        category = next(
            (v for k, v in _PT3_MATERIAL_CATEGORY_MAP.items() if k in mat_lower),
            None
        )
        cat_filter = f"AND UPPER(item_group) LIKE '%{category}%'" if category else ""

        sql_all = text(f"""
            SELECT item_code, item_description AS item_name,
                   COALESCE(SUM(CASE WHEN row_type = 'item' THEN closing ELSE 0 END), 0)
                       AS total_closing_kg
            FROM stock_p3
            WHERE item_description ~ '[0-9]+\.?[0-9]*[xX][0-9]+\.?[0-9]*'
            {cat_filter}
            GROUP BY item_code, item_description
            HAVING COALESCE(SUM(CASE WHEN row_type = 'item' THEN closing ELSE 0 END), 0) >= 0
            LIMIT 200
        """)
        with engine.connect() as conn:
            all_rows = conn.execute(sql_all).fetchall()

        scored = []
        for r in all_rows:
            sw, sh, sg = _parse_dims_from_description(r[1])
            ds = _dimension_score(bom_width, bom_height, bom_gsm, sw, sh, sg)
            if ds > 0:
                scored.append({
                    "item_code":        r[0],
                    "item_name":        r[1],
                    "total_closing_kg": float(r[2]),
                    "parsed_width":     sw,
                    "parsed_height":    sh,
                    "parsed_gsm":       sg,
                    "dim_score":        ds,
                    "combined_score":   ds,
                    "sim":              0.0,
                })

        if scored:
            scored.sort(key=lambda x: x["combined_score"], reverse=True)
            return scored[:5], 2

        # ── Tier 2b: Nearest by raw dimension distance (no score threshold) ──
        # all_rows had parseable dimensions but none scored > 0 (too far out of
        # tolerance). Return the closest ones anyway — better than category fallback.
        if all_rows:
            nearest = []
            for r in all_rows:
                sw, sh, sg = _parse_dims_from_description(r[1])
                dist = _dimension_distance(bom_width, bom_height, bom_gsm, sw, sh, sg)
                if dist < float("inf"):
                    nearest.append({
                        "item_code":        r[0],
                        "item_name":        r[1],
                        "total_closing_kg": float(r[2]),
                        "parsed_width":     sw,
                        "parsed_height":    sh,
                        "parsed_gsm":       sg,
                        "dim_score":        0.0,   # beyond tolerance but nearest available
                        "combined_score":   0.0,
                        "sim":              0.0,
                    })
            if nearest:
                nearest.sort(key=lambda x: _dimension_distance(
                    bom_width, bom_height, bom_gsm,
                    x["parsed_width"], x["parsed_height"], x["parsed_gsm"]
                ))
                return nearest[:5], 2

    # ── Tier 3: Category fallback ─────────────────────────────────────────
    mat_lower = material_name.lower()
    category = next(
        (v for k, v in _PT3_MATERIAL_CATEGORY_MAP.items() if k in mat_lower),
        None
    )
    if category:
        sql_t3 = text("""
            SELECT item_code, item_description AS item_name,
                   COALESCE(SUM(CASE WHEN row_type = 'item' THEN closing ELSE 0 END), 0)
                       AS total_closing_kg
            FROM stock_p3
            WHERE UPPER(item_group) LIKE :cat
            GROUP BY item_code, item_description
            LIMIT 200
        """)
        with engine.connect() as conn:
            t3_rows = conn.execute(sql_t3, {"cat": f"%{category}%"}).fetchall()

        if t3_rows:
            if has_dims:
                # Sort by dimension distance if BOM dims available
                t3_scored = []
                for r in t3_rows:
                    sw, sh, sg = _parse_dims_from_description(r[1])
                    dist = _dimension_distance(bom_width, bom_height, bom_gsm, sw, sh, sg)
                    t3_scored.append({
                        "item_code":        r[0],
                        "item_name":        r[1],
                        "total_closing_kg": float(r[2]),
                        "parsed_width":     sw,
                        "parsed_height":    sh,
                        "parsed_gsm":       sg,
                        "dim_score":        0.0,
                        "combined_score":   0.0,
                        "sim":              0.0,
                        "_dist":            dist,
                    })
                t3_scored.sort(key=lambda x: x["_dist"])
                return t3_scored[:5], 3
            else:
                # No dims — fall back to most stocked
                result = [{"item_code": r[0], "item_name": r[1],
                           "total_closing_kg": float(r[2]),
                           "parsed_width": None, "parsed_height": None,
                           "parsed_gsm": None, "dim_score": 0.0,
                           "combined_score": 0.0, "sim": 0.0}
                          for r in t3_rows]
                result.sort(key=lambda x: x["total_closing_kg"], reverse=True)
                return result[:5], 3

    return [], 3


def fuzzy_search_products_pt3(engine, query: str):
    """pg_trgm fuzzy search on product_bom_pt3.product_name. Returns top 10."""
    from sqlalchemy import text
    sql = text("""
        SELECT DISTINCT product_code, product_name,
               similarity(LOWER(product_name), LOWER(:q)) AS score
        FROM product_bom_pt3
        WHERE similarity(LOWER(product_name), LOWER(:q)) > 0.08
           OR product_name ILIKE :like
        ORDER BY score DESC
        LIMIT 10
    """)
    with engine.connect() as conn:
        rows = conn.execute(sql, {"q": query, "like": f"%{query}%"}).fetchall()
    return [dict(r._mapping) for r in rows]


def get_materials_for_product_pt3(engine, product_name_or_code: str):
    """Returns all product_bom_pt3 rows for a product."""
    from sqlalchemy import text

    if product_name_or_code.strip().isdigit() and len(product_name_or_code.strip()) == 11:
        where = "product_code = :val"
        param = product_name_or_code.strip()
    else:
        where = "product_name ILIKE :val"
        param = f"%{product_name_or_code.strip()}%"

    sql = text(f"""
        SELECT product_code, product_name, material_name,
               width, height, gsm, ups, file_no, weight, is_active
        FROM product_bom_pt3
        WHERE {where}
        ORDER BY product_code
    """)
    with engine.connect() as conn:
        rows = conn.execute(sql, {"val": param}).fetchall()

    if not rows:
        return []

    result = [dict(r._mapping) for r in rows]
    if not product_name_or_code.strip().isdigit():
        best_code = result[0]["product_code"]
        result = [r for r in result if r["product_code"] == best_code]

    return result


def check_material_availability_pt3(engine, product_name_or_code: str, order_qty_kg: float = None):
    """
    Main PT-3 availability check with dimension-aware matching.
    Passes BOM width/height/gsm into _match_stock_p3_for_material so
    dimension proximity is factored into candidate ranking.
    """
    bom_rows = get_materials_for_product_pt3(engine, product_name_or_code)
    if not bom_rows:
        return None

    product_code = bom_rows[0]["product_code"]
    product_name = bom_rows[0]["product_name"]

    total_gsm = sum(float(r["gsm"] or 0) for r in bom_rows)
    single_material = len(bom_rows) == 1

    missing, insufficient, mat_list = [], [], []

    for r in bom_rows:
        mat_name   = r["material_name"] or ""
        gsm_val    = float(r["gsm"] or 0)
        bom_width  = r["width"]
        bom_height = r["height"]

        # Required kg
        if order_qty_kg:
            if single_material or total_gsm == 0:
                required_kg = round(order_qty_kg, 2)
            else:
                required_kg = round((gsm_val / total_gsm) * order_qty_kg, 2)
        else:
            required_kg = None

        # Match to stock_p3 — pass BOM dims for dimension-aware ranking
        stock_matches, tier = _match_stock_p3_for_material(
            engine, mat_name, bom_width, bom_height, gsm_val
        )

        if stock_matches:
            best         = stock_matches[0]
            stock_kg     = round(float(best["total_closing_kg"] or 0), 2)
            matched_name = best["item_name"]
            matched_code = best["item_code"]
            dim_score    = best.get("dim_score", 0.0)
        else:
            stock_kg     = 0.0
            matched_name = None
            matched_code = None
            dim_score    = 0.0

        # Sufficiency
        if stock_kg <= 0:
            sufficient = False
            missing.append(mat_name)
        elif required_kg is not None and stock_kg < required_kg:
            sufficient = False
            insufficient.append({
                "material":  mat_name,
                "required":  required_kg,
                "available": stock_kg,
                "shortfall": round(required_kg - stock_kg, 2),
            })
        else:
            sufficient = True

        mat_list.append({
            "material_name":     mat_name,
            "gsm":               gsm_val,
            "width":             bom_width,
            "height":            bom_height,
            "required_kg":       required_kg,
            "matched_item_code": matched_code,
            "matched_item_name": matched_name,
            "match_tier":        tier,
            "dim_score":         round(dim_score, 2),
            "alt_matches":       [dict(m) for m in stock_matches[1:5]],  # up to 4 alts (5 total)
            "closing_stock_kg":  stock_kg,
            "sufficient":        sufficient,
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


def search_stock_p3_direct(engine, query: str, limit: int = 8):
    """Direct fuzzy search of stock_p3 by item_description."""
    from sqlalchemy import text
    sql = text("""
        SELECT item_code, item_description AS item_name,
               COALESCE(SUM(CASE WHEN row_type = 'item' THEN closing ELSE 0 END), 0)
                   AS total_closing_kg,
               item_group, sub_category,
               similarity(LOWER(item_description), LOWER(:q)) AS sim
        FROM stock_p3
        WHERE similarity(LOWER(item_description), LOWER(:q)) > 0.05
           OR LOWER(item_description) LIKE LOWER(:like)
        GROUP BY item_code, item_description, item_group, sub_category
        ORDER BY sim DESC
        LIMIT :lim
    """)
    with engine.connect() as conn:
        rows = conn.execute(sql, {"q": query, "like": f"%{query}%", "lim": limit}).fetchall()
    return [dict(r._mapping) for r in rows]


def find_substitute_materials_pt3(engine, material_name: str):
    """
    Find substitute materials in stock_p3 for an out-of-stock PT-3 material.
    Searches by item_group category, ordered by stock qty DESC.
    Returns: (original_material_name, substitute_rows)
    """
    from sqlalchemy import text

    mat_lower = material_name.lower()
    item_group_filter = next(
        (v for k, v in _PT3_MATERIAL_CATEGORY_MAP.items() if k in mat_lower),
        None
    )

    if not item_group_filter:
        keywords = [w for w in material_name.upper().split() if len(w) > 3]
        if not keywords:
            return material_name, []
        kw = keywords[0]
        sql_kw = text("""
            SELECT item_code, item_description AS item_name,
                   COALESCE(SUM(CASE WHEN row_type = 'item' THEN closing ELSE 0 END), 0)
                       AS total_closing_kg,
                   item_group
            FROM stock_p3
            WHERE UPPER(item_description) LIKE :kw
            GROUP BY item_code, item_description, item_group
            HAVING SUM(CASE WHEN row_type = 'item' THEN closing ELSE 0 END) > 0
            ORDER BY total_closing_kg DESC
            LIMIT 8
        """)
        with engine.connect() as conn:
            rows = conn.execute(sql_kw, {"kw": f"%{kw}%"}).fetchall()
        return material_name, [dict(r._mapping) for r in rows]

    sql_sub = text("""
        SELECT item_code, item_description AS item_name,
               COALESCE(SUM(CASE WHEN row_type = 'item' THEN closing ELSE 0 END), 0)
                   AS total_closing_kg,
               item_group
        FROM stock_p3
        WHERE UPPER(item_group) LIKE :grp
        GROUP BY item_code, item_description, item_group
        HAVING SUM(CASE WHEN row_type = 'item' THEN closing ELSE 0 END) > 0
        ORDER BY total_closing_kg DESC
        LIMIT 8
    """)
    with engine.connect() as conn:
        rows = conn.execute(sql_sub, {"grp": f"%{item_group_filter}%"}).fetchall()

    return material_name, [dict(r._mapping) for r in rows]