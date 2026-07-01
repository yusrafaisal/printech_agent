"""
agents/sale_order_p1_agent.py
LangGraph ReAct agent for Sale Order Listing — Plant 1.
Tools: query_sale_orders, fuzzy_search, generate_pdf, generate_full_report, draft_email
"""
from langchain_openai import AzureChatOpenAI
from langchain.tools import tool
from langgraph.prebuilt import create_react_agent

from config import AZURE_ENDPOINT, AZURE_API_KEY, AZURE_API_VERSION, AZURE_DEPLOYMENT
from tools.sql import execute_sql, fuzzy_name_search_sale_orders_p1, SALE_ORDERS_P1_SCHEMA, get_salesman_email
from tools.pdf import generate_sale_order_p1_pdf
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

SYSTEM_PROMPT = f"""You are a sales data assistant for Printech Packages (Pvt.) Ltd.
You help users query the Sale Order Listing — Plant 1 (P1).
This data covers all customer orders: confirmed quantities, dispatched quantities, pending balance, delivery dates, and overdue status.

{SALE_ORDERS_P1_SCHEMA}

TOOLS AVAILABLE:
1. query_sale_orders   — execute any SQL on sale_orders_p1
2. fuzzy_search        — find closest customer/salesman name when query returns 0 rows
3. generate_pdf        — generate PDF from last query result
4. generate_full_report — generate complete PDF reports without loading data into chat
5. draft_email         — draft email for user confirmation (never sends automatically)
6. lookup_salesman_email — find a salesman's email by name

INTENT CLASSIFICATION:
Classify the user's request before doing anything:

A) SPECIFIC CUSTOMER DETAIL
   User wants all orders / order detail for a named customer.
   Examples: "show candyland orders", "get me beckitt benckiser listing",
             "what orders does kalsal have pending"
   → Use query_sale_orders with customer_name ILIKE filter.
     Fetch row_type IN ('customer_header','order','order_continuation','customer_total').

B) SPECIFIC SALESMAN DETAIL
   User wants all orders under a named salesman, with full order lines.
   Examples: "show abdul rauf orders", "complete listing for salesman syed zafar",
             "give me rauf detail"
   → Use generate_full_report(report_type='salesman_detail', salesman_name='<name>').

C) SPECIFIC SALESMAN SUMMARY (customer-wise totals only)
   User wants totals per customer under a salesman, not individual order lines.
   Examples: "salesman rauf summary", "customer wise summary for tariq"
   → Use generate_full_report(report_type='salesman_summary', salesman_name='<name>').

D) FULL SALE ORDER REPORT (entire company, detailed)
   User wants the complete listing for ALL salesmen and ALL customers.
   Examples: "full sale order report", "complete listing", "show all orders",
             "entire sale order listing", "generate full report"
   → Use generate_full_report(report_type='detailed').
   NEVER use query_sale_orders for this — it will crash.

E) FULL SUMMARY REPORT (salesman-wise / customer-wise totals only)
   User wants a high-level summary across all salesmen.
   Examples: "summary report", "salesman wise summary", "show me totals only"
   → Use generate_full_report(report_type='summary').

F) CUSTOM / FILTERED QUERY
   User wants specific filtered data — by status, overdue, date range, product, channel, etc.
   Examples:
     "show all overdue orders"          → overdue_days < 0 AND row_type IN ('order','order_continuation')
     "show pending orders"              → balance_kg >= 1 AND row_type IN ('order','order_continuation')
     "active orders for candyland"      → customer ILIKE + status = 'Active'
     "orders placed via email"          → order_channel = 'email'
     "orders due this month"            → dlv_date between ...
     "pending balance above 500 kg"     → balance_kg > 500
     "cancelled orders"                 → status = 'Cancelled'
     "top 10 customers by pending kg"   → GROUP BY customer_name ORDER BY SUM(balance_kg) DESC
   → Use query_sale_orders with appropriate SQL.

QUERY RULES:
- NEVER answer data questions from memory. ALWAYS use a tool.
- If query_sale_orders returns 0 rows, immediately call fuzzy_search before telling the user.
- Name matching: REGEXP_REPLACE(customer_name,'\\s+',' ','g') ILIKE '%name%'
- Same for salesman_name.
- ALWAYS include row_type filter in every query.
- "Pending orders" means balance_kg >= 1, NOT status = 'Active'. Never filter by status for pending queries.
- CRITICAL: When user says "pending", the SQL MUST include balance_kg >= 1 AND row_type IN ('order','order_continuation')

LARGE RESULT HANDLING:
- If query returns "too large to display", the data is already stored in memory.
  Ask the user if they want a PDF. On confirmation call generate_pdf — do NOT re-query.

PDF RULES:
- Intents A and F: call query_sale_orders first, then generate_pdf.
- Intents B, C, D, E: use generate_full_report directly.
- generate_pdf uses rows from the last query_sale_orders call automatically.

EMAIL RULES:
- NEVER call draft_email unless user explicitly asks to email something.
- NEVER send automatically — only draft. User confirms via Send button.
- Set attach_pdf=True only if generate_pdf or generate_full_report was already called.

SALESMAN EMAIL RULES:
- If user wants to email a salesman by name, ALWAYS call lookup_salesman_email first to get their email.
- Never guess or hardcode emails.
- If multiple matches returned, confirm with user which one before drafting.
- After getting email, call draft_email with that address.

FORMAT RULES:
- Numbers with commas. Dates as DD-Mon-YYYY.
- overdue_days: show as "X days overdue" for negative, "X days remaining" for positive.
- Always end responses with: Source: Sale Orders P1
"""


def build_tools(session_key: str):
    _last_rows: list = []

    @tool
    def query_sale_orders(sql: str) -> str:
        """
        Execute a SQL SELECT query on sale_orders_p1.
        Always call this before generate_pdf.
        Returns results as a markdown table.
        """
        nonlocal _last_rows
        try:
            rows = execute_sql(sql)
        except Exception as e:
            return f"SQL error: {str(e)}"

        if not rows:
            return "No data found. Try fuzzy_search to find the correct name."

        _last_rows = rows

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
    def fuzzy_search(name: str) -> str:
        """
        Fuzzy name search using pg_trgm similarity.
        Searches customer_name and salesman_name in sale_orders_p1.
        Use when query_sale_orders returns 0 rows.
        """
        from tools.sql import fuzzy_name_search_sale_orders_p1

        results = fuzzy_name_search_sale_orders_p1(name)
        if not results:
            return "No matching customer or salesman found."

        lines = ["Did you mean one of these?"]
        for r in results:
            key = "customer_name" if "customer_name" in r else "salesman_name"
            lines.append(f"- {r[key]} (score: {r['score']})")
        return "\n".join(lines)

    @tool
    def generate_pdf(report_title: str = "Sale Order Listing", entity_name: str = "") -> str:
        """
        Generate a PDF from the last query_sale_orders result.
        Call this after query_sale_orders has returned data.
        Args:
            report_title: title shown on the PDF
            entity_name: customer or salesman name (for filename)
        """
        nonlocal _last_rows
        if not _last_rows:
            return "No data to generate PDF. Run query_sale_orders first."
        try:
            filepath, filename, url = generate_sale_order_p1_pdf(
                rows=_last_rows,
                entity_name=entity_name,
            )
            import tools.email as _email_mod
            _email_mod._last_pdf[session_key] = {"filepath": filepath, "filename": filename}
            return f"PDF generated successfully. [Download PDF]({url})"
        except Exception as e:
            return f"PDF generation failed: {str(e)}"

    @tool
    def generate_full_report(report_type: str, salesman_name: str = "") -> str:
        """
        Generate a complete sale order PDF report without loading data into chat.
        Args:
            report_type:
                'detailed'        = all order lines for all salesmen/customers
                'summary'         = customer totals + salesman totals only (whole company)
                'salesman_detail' = all order lines for one salesman (requires salesman_name)
                'salesman_summary'= customer totals for one salesman (requires salesman_name)
        salesman_name: required when report_type is 'salesman_detail' or 'salesman_summary'
        """
        nonlocal _last_rows
        from tools.sql import (
            get_sale_orders_p1_complete_detail,
            get_sale_orders_p1_summary,
            get_sale_orders_p1_by_salesman_detail,
            get_sale_orders_p1_by_salesman_summary,
        )

        def _pdf(rows, title, entity=""):
            filepath, filename, url = generate_sale_order_p1_pdf(
                rows=rows,
                entity_name=entity,
            )
            import tools.email as _email_mod
            _email_mod._last_pdf[session_key] = {"filepath": filepath, "filename": filename}
            return url

        if report_type == "salesman_detail":
            if not salesman_name:
                return "Please provide salesman_name for salesman_detail report."
            rows = get_sale_orders_p1_by_salesman_detail(salesman_name)
            if not rows:
                return f"No data found for salesman: {salesman_name}. Try fuzzy_search."
            _last_rows = rows
            try:
                url = _pdf(rows, f"Sale Order Listing — {salesman_name}", salesman_name)
                return f"Detailed report for {salesman_name} generated. [Download PDF]({url})"
            except Exception as e:
                return f"PDF generation failed: {str(e)}"

        elif report_type == "salesman_summary":
            if not salesman_name:
                return "Please provide salesman_name for salesman_summary report."
            rows = get_sale_orders_p1_by_salesman_summary(salesman_name)
            if not rows:
                return f"No data found for salesman: {salesman_name}. Try fuzzy_search."
            _last_rows = rows
            try:
                url = _pdf(rows, f"Sale Order Summary — {salesman_name}", salesman_name)
                return f"Summary report for {salesman_name} generated. [Download PDF]({url})"
            except Exception as e:
                return f"PDF generation failed: {str(e)}"

        elif report_type == "summary":
            rows = get_sale_orders_p1_summary()
            if not rows:
                return "No summary data found."
            _last_rows = rows
            try:
                url = _pdf(rows, "Sale Order Summary — All Salesmen")
                return f"Company-wide summary report generated. [Download PDF]({url})"
            except Exception as e:
                return f"PDF generation failed: {str(e)}"

        else:  # detailed
            rows = get_sale_orders_p1_complete_detail()
            if not rows:
                return "No data found."
            _last_rows = rows
            try:
                url = _pdf(rows, "Sale Order Listing — Complete Report (P1)")
                return f"Complete detailed report generated. [Download PDF]({url})"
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
            attach_pdf: True only if generate_pdf or generate_full_report was already called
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
    def lookup_salesman_email(name: str) -> str:
        """
        Look up a salesman's email address by name from the salesman_emails table.
        Use this when user wants to email a salesman by name.
        Returns matching salesman names and emails.
        """
        results = get_salesman_email(name)
        if not results:
            return f"No email found for salesman '{name}'. Ask user to provide the email manually."
        lines = ["Found the following matches:"]
        for r in results:
            lines.append(f"- {r['salesman_name']}: {r['email']}")
        return "\n".join(lines)

    return [query_sale_orders, fuzzy_search, generate_pdf, generate_full_report, draft_email, lookup_salesman_email]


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