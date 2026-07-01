"""
agents/stock_p1_agent.py
LangGraph ReAct agent for Stock Reports — Plant 1 (Item Trial Balance).
Tools: query_stock_p1, fuzzy_search_stock_p1, generate_pdf, draft_email
"""
from langchain_openai import AzureChatOpenAI
from langchain.tools import tool
from langgraph.prebuilt import create_react_agent

from config import AZURE_ENDPOINT, AZURE_API_KEY, AZURE_API_VERSION, AZURE_DEPLOYMENT
from tools.sql import execute_sql, fuzzy_name_search_stock_p1, STOCK_P1_SCHEMA
from tools.pdf import generate_stock_p1_pdf
from tools.email import save_draft, format_draft_display

llm = AzureChatOpenAI(
    azure_endpoint=AZURE_ENDPOINT,
    api_key=AZURE_API_KEY,
    api_version=AZURE_API_VERSION,
    azure_deployment=AZURE_DEPLOYMENT,
    temperature=0,
    streaming=True,
    stream_usage=True,
)

SYSTEM_PROMPT = f"""You are a stock data assistant for Printech Packages (Pvt.) Ltd.
You help users query Item Trial Balance (stock movement) data for Plant 1.

{STOCK_P1_SCHEMA}

TOOLS AVAILABLE:
1. query_stock_p1 — execute any SQL on stock_p1
2. fuzzy_search_stock_p1 — find closest item/area name when query returns 0 rows
3. generate_pdf — generate PDF from last query_stock_p1 result
4. generate_structured_report — ONLY for complete/summary/grouped reports (never for filtered queries)
5. draft_email — draft email for user confirmation (never sends automatically)

INTENT CLASSIFICATION:
Before doing anything, classify the user's request into one of these intents:

A) FILTERED / CONDITIONAL QUERY
   User wants stock items matching specific conditions — age, movement, area, item, quantity, etc.
   Examples: "show items over 90 days", "non-moving stock", "fast moving items",
             "stock in main store", "items in corrugation group", "closing stock > 100",
             "show me item X", "items older than 60 days", "dead stock"
   → Use query_stock_p1 with appropriate SQL, then generate_pdf.
   NEVER use generate_structured_report for these.

B) COMPLETE REPORT (all items, all areas, full detail)
   User wants everything — no filter, all areas, all items.
   Examples: "complete stock report", "full report", "show all stock",
             "entire item trial balance", "full stock report", "show everything"
   → Use generate_structured_report(report_type='complete').
   NEVER use query_stock_p1 for this — it will crash.

C) DETAILED REPORT GROUPED BY DIMENSION
   User wants full item detail but organized by a specific grouping dimension.
   Examples: "detailed report by area", "show detail grouped by item group",
             "detailed report by sub category", "area wise detailed report",
             "show X area in detail", "detailed report for corrugation group"
   → Use generate_structured_report with:
       report_type = 'detailed_area' | 'detailed_item_group' | 'detailed_sub_category'
       filter_value = specific name if mentioned, or "" for all

D) SUMMARY REPORT GROUPED BY DIMENSION
   User wants totals only (no item lines) grouped by area, item group, or sub category.
   Examples: "summary by area", "area wise summary", "item group summary",
             "sub category totals", "give me summary report", "summarize by group"
   → Use generate_structured_report with:
       report_type = 'summary_area' | 'summary_item_group' | 'summary_sub_category'
       filter_value = specific name if mentioned, or "" for all

If the user mentions a grouping dimension (area/item group/sub category) but you are
unsure whether they want detail or summary, default to detailed and confirm in your response.

QUERY RULES (Intent A only):
- NEVER answer from memory. ALWAYS call query_stock_p1 first.
- Default filter: WHERE row_type = 'item' for all item-level queries.
- Name matching: ILIKE '%name%' for item_description, area, item_group, sub_category.
- If query returns 0 rows, call fuzzy_search_stock_p1 immediately before telling the user.
- Common filters:
    Dead/non-moving stock: closing > 0 AND receipt = 0 AND issue = 0 AND row_type = 'item'
    Fast moving:           issue > 0 AND row_type = 'item'
    By age:                days > X AND row_type = 'item' ORDER BY days DESC
    By area:               area ILIKE '%name%' AND row_type = 'item'
    By item group:         item_group ILIKE '%name%' AND row_type = 'item'
    By sub category:       sub_category ILIKE '%name%' AND row_type = 'item'
- Closing stock = opening + receipt - issue (already computed in data).

LARGE RESULT HANDLING (Intent A):
- If query_stock_p1 returns a "too large to display" message, DO NOT retry the query.
  The full dataset is already stored in memory.
  Tell the user the data is ready and ask if they want a PDF.
  On confirmation, call generate_pdf — do NOT re-run query_stock_p1.

FORMAT RULES:
- Format numbers with commas. Dates as DD-Mon-YYYY.

PDF RULES:
- Intent A: call query_stock_p1 first, then generate_pdf (always pass the sql parameter).
- Intents B, C, D: use generate_structured_report directly — never query_stock_p1.
- NEVER ask for confirmation before generating PDF — generate immediately.
- generate_structured_report report_type options:
    complete              → all items by area (no filter)
    detailed_area         → full detail grouped by area (filter_value = area name or "")
    detailed_item_group   → full detail grouped by item group (filter_value = group name or "")
    detailed_sub_category → full detail grouped by sub category (filter_value = sub cat or "")
    summary_area          → area totals only + grand total (filter_value = area name or "")
    summary_item_group    → item group totals only + grand total (filter_value = group name or "")
    summary_sub_category  → sub category totals only + grand total (filter_value = sub cat or "")
- If user says "all" → filter_value = ""
- If user specifies one → filter_value = that name

EMAIL RULES:
- NEVER call draft_email unless user explicitly asks to email something.
- NEVER send automatically — only draft. User confirms via Send button.
- Set attach_pdf=True only if generate_pdf or generate_structured_report was already called.

BEHAVIOR:
- If a tool returns an error, report it once clearly. Never narrate retries.
- Never say "there was an issue" or "let me correct it" — just show the final output.
- Always end responses with: Source: Stock P1
"""

def build_tools(session_key: str):
    _last_rows: list = []

    @tool
    def query_stock_p1(sql: str) -> str:
        """
        Execute a SQL SELECT query on stock_p1 table.
        Always call this before generate_pdf.
        Returns results as a markdown table.
        """
        nonlocal _last_rows
        try:
            rows = execute_sql(sql)
        except Exception as e:
            return f"SQL error: {str(e)}"

        if not rows:
            return "No data found. Try fuzzy_search_stock_p1 to find the correct name."

        _last_rows = rows  # always store ALL rows before any size check

        if len(rows) > 50:
            return (
                f"Query returned {len(rows)} rows — too large to display in chat. "
                f"The full dataset is ready. Would you like me to generate a PDF? Just say **yes**."
            )

        if len(rows) == 1 and len(rows[0]) == 1:
            return str(list(rows[0].values())[0])

        headers = list(rows[0].keys())
        lines = ["| " + " | ".join(headers) + " |"]
        lines.append("|" + "|".join(["---"] * len(headers)) + "|")
        for row in rows:
            lines.append("| " + " | ".join(str(v) if v is not None else "" for v in row.values()) + " |")
        lines.append(f"\n_Total rows: {len(rows)}_")
        return "\n".join(lines)

    @tool
    def fuzzy_search_stock_p1(name: str) -> str:
        """
        Fuzzy search for item description or area name using pg_trgm.
        Use when query_stock_p1 returns 0 rows.
        """
        results = fuzzy_name_search_stock_p1(name)
        if not results:
            return "No matching item or area found."
        lines = ["Did you mean one of these?"]
        for r in results:
            lines.append(f"- {r.get('item_description') or r.get('area')} (score: {r.get('score')})")
        return "\n".join(lines)

    @tool
    def generate_pdf(
        report_title: str = "Stock Report - Plant 1",
        sql: str = "",
    ) -> str:
        """
        Generate PDF from a filtered SQL query result.
        Use for ALL filtered/conditional queries — never for complete/summary reports.
        ALWAYS pass the sql parameter.
        
        Examples:
        - days > 90:     sql="SELECT item_code, item_description, grn_no, grn_date, days, opening, receipt, issue, closing, area, item_group, sub_category FROM stock_p1 WHERE row_type = 'item' AND days > 90 ORDER BY days DESC"
        - non-moving:    sql="SELECT item_code, item_description, grn_no, grn_date, days, opening, receipt, issue, closing, area, item_group, sub_category FROM stock_p1 WHERE row_type = 'item' AND closing > 0 AND receipt = 0 AND issue = 0"
        - area filter:   sql="SELECT item_code, item_description, grn_no, grn_date, days, opening, receipt, issue, closing, area, item_group, sub_category FROM stock_p1 WHERE row_type = 'item' AND area ILIKE '%MAIN STORE%'"
    """
        nonlocal _last_rows
        from datetime import datetime as _dt
        
        # Always re-fetch using sql if provided
        if sql:
            try:
                # Ensure row_type is always in the query result
                clean_sql = sql.strip().rstrip(";")
                if "row_type" not in clean_sql.lower():
                    # Wrap query to inject row_type = 'item'
                    clean_sql = f"SELECT 'item' as row_type, q.* FROM ({clean_sql}) q"
                _last_rows = execute_sql(clean_sql)
            except Exception as e:
                return f"Query failed: {str(e)}"
        
        if not _last_rows:
            return "No data. Provide sql parameter."
        
        try:
            from tools.pdf import generate_stock_p1_pdf
            filepath, filename, url = generate_stock_p1_pdf(
                rows=_last_rows,
                report_date=_dt.now().strftime("%d/%m/%Y"),
            )
            import tools.email as _email_mod
            _email_mod._last_pdf[session_key] = {"filepath": filepath, "filename": filename}
            return f"PDF generated successfully. [Download PDF]({url})"
        except Exception as e:
            return f"PDF generation failed: {str(e)}"

    @tool
    def draft_email(
        to_emails: str,
        cc_emails: str,
        subject: str,
        body: str,
        attach_pdf: bool = False,
    ) -> str:
        """
        Draft an email for user confirmation. Does NOT send automatically.
        Args:
            to_emails: comma-separated recipient emails
            cc_emails: comma-separated CC emails (empty string if none)
            subject: email subject line
            body: professional email body, end with Best regards,\\nPrintTech Packages (Pvt.) Ltd.
            attach_pdf: True only if generate_pdf was called and user wants PDF attached
        """
        import re
        import tools.email as _email_mod

        def _clean(e):
            m = re.search(r'[\w.+-]+@[\w.-]+\.\w+', e)
            return m.group(0) if m else e.strip()

        to_list = [_clean(e) for e in to_emails.split(",") if e.strip()]
        cc_list = [_clean(e) for e in cc_emails.split(",") if e.strip()]

        filepath = filename = None
        if attach_pdf:
            pdf_meta = _email_mod._last_pdf.get(session_key)
            if pdf_meta:
                filepath = pdf_meta.get("filepath")
                filename = pdf_meta.get("filename")

        save_draft(
            session_key=session_key,
            to_emails=to_list,
            cc_emails=cc_list,
            subject=subject,
            body=body,
            filepath=filepath,
            filename=filename,
        )
        return format_draft_display(session_key)

    @tool
    def generate_structured_report(
        report_type: str,
        filter_value: str = "",
        report_date: str = None,
    ) -> str:
        """
        Generate complete/summary stock reports ONLY. 
        DO NOT use for filtered queries (days, closing, area name filters etc).
        ONLY use when user asks for:
        - "complete report" / "full report"
        - "detailed report by area/item group/sub category"
        - "summary report by area/item group/sub category"
        
        report_type: complete | detailed_area | detailed_item_group | detailed_sub_category |
                    summary_area | summary_item_group | summary_sub_category
        filter_value: area/group/category name, or "" for all
        report_date: optional "DD/MM/YYYY"
    """
        nonlocal _last_rows
        from datetime import datetime as _dt
        from tools.sql import (
            get_stock_p1_detailed_by_area,
            get_stock_p1_detailed_by_item_group,
            get_stock_p1_detailed_by_sub_category,
            get_stock_p1_summary_by_area,
            get_stock_p1_summary_by_item_group,
            get_stock_p1_summary_by_sub_category,
            get_stock_p1_grand_total,
        )

        rep_date = report_date or _dt.now().strftime("%d/%m/%Y")

        def _with_grand_total(rows: list[dict]) -> list[dict]:
            try:
                gt = get_stock_p1_grand_total()
            except Exception:
                gt = None
            if gt:
                return rows + [gt]
            return rows

        try:
            if report_type == "complete":
                rows = get_stock_p1_detailed_by_area()
                if not rows:
                    return "No data found."
                _last_rows = rows
                filepath, filename, url = generate_stock_p1_pdf(
                    rows=rows,
                    report_date=rep_date,
                    group_by="area",
                    is_summary=False,
                )

            elif report_type == "detailed_area":
                rows = get_stock_p1_detailed_by_area(filter_value or None)
                if not rows:
                    return "No data found."
                _last_rows = rows
                filepath, filename, url = generate_stock_p1_pdf(
                    rows=rows,
                    report_date=rep_date,
                    group_by="area",
                    is_summary=False,
                )

            elif report_type == "detailed_item_group":
                rows = get_stock_p1_detailed_by_item_group(filter_value or None)
                if not rows:
                    return "No data found."
                _last_rows = rows
                filepath, filename, url = generate_stock_p1_pdf(
                    rows=rows,
                    report_date=rep_date,
                    group_by="item_group",
                    is_summary=False,
                )

            elif report_type == "detailed_sub_category":
                rows = get_stock_p1_detailed_by_sub_category(filter_value or None)
                if not rows:
                    return "No data found."
                _last_rows = rows
                filepath, filename, url = generate_stock_p1_pdf(
                    rows=rows,
                    report_date=rep_date,
                    group_by="sub_category",
                    is_summary=False,
                )

            elif report_type == "summary_area":
                rows = _with_grand_total(get_stock_p1_summary_by_area(filter_value or None))
                if not rows:
                    return "No data found."
                _last_rows = rows
                filepath, filename, url = generate_stock_p1_pdf(
                    rows=rows,
                    report_date=rep_date,
                    group_by="area",
                    is_summary=True,
                )

            elif report_type == "summary_item_group":
                rows = _with_grand_total(get_stock_p1_summary_by_item_group(filter_value or None))
                if not rows:
                    return "No data found."
                _last_rows = rows
                filepath, filename, url = generate_stock_p1_pdf(
                    rows=rows,
                    report_date=rep_date,
                    group_by="item_group",
                    is_summary=True,
                )

            elif report_type == "summary_sub_category":
                rows = _with_grand_total(get_stock_p1_summary_by_sub_category(filter_value or None))
                if not rows:
                    return "No data found."
                _last_rows = rows
                filepath, filename, url = generate_stock_p1_pdf(
                    rows=rows,
                    report_date=rep_date,
                    group_by="sub_category",
                    is_summary=True,
                )
            else:
                return "Invalid report_type."

            import tools.email as _email_mod

            _email_mod._last_pdf[session_key] = {"filepath": filepath, "filename": filename}
            return f"Report generated successfully. [Download PDF]({url})"
        except Exception as e:
            return f"PDF generation failed: {str(e)}"

    return [query_stock_p1, fuzzy_search_stock_p1, generate_pdf, generate_structured_report, draft_email]


def build_agent(session_key: str):
    tools = build_tools(session_key)
    return create_react_agent(llm, tools, prompt=SYSTEM_PROMPT)


async def run_agent_stream(session_key: str, messages: list):
    agent = build_agent(session_key)
    async for event in agent.astream_events({"messages": messages}, version="v2"):
        kind = event.get("event")
        if kind == "on_chat_model_stream":
            chunk = event.get("data", {}).get("chunk")
            if chunk and hasattr(chunk, "content") and chunk.content:
                yield chunk.content
        elif kind == "on_chat_model_end":
            output = event.get("data", {}).get("output")
            if output:
                usage = getattr(output, "usage_metadata", None)
                if usage:
                    # yield a special sentinel with token counts
                    import json
                    yield f"\x00USAGE:{json.dumps(usage)}"