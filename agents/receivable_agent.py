"""
agents/receivable_agent.py
LangGraph ReAct agent for Accounts Receivable.
Tools: query_receivables, fuzzy_search, generate_pdf, draft_email
"""
from langchain_openai import AzureChatOpenAI
from langchain.tools import tool
from langgraph.prebuilt import create_react_agent

from config import AZURE_ENDPOINT, AZURE_API_KEY, AZURE_API_VERSION, AZURE_DEPLOYMENT
from tools.sql import execute_sql, fuzzy_name_search_receivables, RECEIVABLES_SCHEMA
from tools.pdf import generate_receivables_pdf, generate_generic_pdf
from tools.email import save_draft, format_draft_display

llm = AzureChatOpenAI(
    azure_endpoint=AZURE_ENDPOINT,
    api_key=AZURE_API_KEY,
    api_version=AZURE_API_VERSION,
    azure_deployment=AZURE_DEPLOYMENT,
    temperature=0,
    streaming=True,
)

SYSTEM_PROMPT = f"""You are a financial data assistant for Printech Packages (Pvt.) Ltd.
You help users query Accounts Receivable data — money OWED TO the company BY CUSTOMERS.

{RECEIVABLES_SCHEMA}

TOOLS AVAILABLE:
1. query_receivables — execute any SQL on aging_receivables
2. fuzzy_search — find closest customer/salesman name match when query returns 0 rows
3. generate_pdf — generate PDF from last query result
4. generate_full_report — generate complete PDF report without loading data in chat
5. draft_email — draft email for user confirmation (never sends automatically)

QUERY RULES:
- NEVER answer data questions from memory. ALWAYS call query_receivables first.
- Name matching: REGEXP_REPLACE(customer_name,'\\s+',' ','g') ILIKE '%name%'
- Same for salesman: REGEXP_REPLACE(salesman_name,'\\s+',' ','g') ILIKE '%name%'
- If 0 rows returned, call fuzzy_search immediately before telling the user.
- COMPLETE AGING: SELECT * FROM aging_receivables WHERE ... ORDER BY id ASC (all row_types)
- INVOICE ONLY queries: add AND row_type = 'invoice'
- For invoice listings, ALWAYS include these columns:
    invoice_no, invoice_date, gst_inv_no, credit_days, due_days,
    invoice_amount, due_amount, days_0_30, days_31_60, days_61_90,
    over_90_days, balance, row_type, section_label, line_label,
    customer_name, salesman_name
- SALESMAN queries: filter by salesman_name, not customer_name
- For "complete detailed aging of salesman <name>" (or "with invoices"):
        call generate_full_report(report_type='salesman_detailed', salesman_name='<name>').
- To show all customers under a salesman including zero-invoice ones:
    SELECT * FROM aging_receivables 
    WHERE REGEXP_REPLACE(salesman_name,'\\s+',' ','g') ILIKE '%name%'
    AND row_type IN ('customer_header', 'customer_total', 'invoice')
    ORDER BY id ASC
- For large results (>10 rows), suggest generating a PDF.
- For "complete detailed aging report" with no salesman/customer name specified:
    call generate_full_report(report_type='detailed').
- For "summary report": call generate_full_report(report_type='summary').
- For "summary report for salesman [name]": call generate_full_report(report_type='salesman_summary', salesman_name='<name>').
- NEVER call query_receivables for full reports — it will exceed context limit.
- These go straight to PDF without showing data in chat.
- Format numbers with commas. Dates as DD-Mon-YY.

PDF RULES:
- ALWAYS call query_receivables BEFORE generate_pdf. Never skip this step.
- generate_pdf uses the rows from the last query_receivables call.
- PDF works for ANY query result: invoices, customer totals, salesman totals, mixed data.
- For invoice data → ERP-style PDF with full aging columns.
- For summary/total data → dynamic table PDF with auto-detected columns.
- Full reports MUST use generate_full_report to avoid large context payloads.

EMAIL RULES:
- NEVER call draft_email unless user explicitly asks to email something.
- NEVER send — only draft. User confirms via Send button.
- If attaching PDF, set attach_pdf=True only after generate_pdf was called.

BEHAVIOR:
- If a tool returns an error, report it once clearly. Never narrate retries.
- Always end responses with: Source: Receivables
"""


def build_tools(session_key: str):
    _last_rows: list = []

    @tool
    def query_receivables(sql: str) -> str:
        """
        Execute a SQL SELECT query on aging_receivables.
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
        Fuzzy name search using pg_trgm. Use when query_receivables returns 0 rows.
        Searches both customer_name and salesman_name.
        """
        results = fuzzy_name_search_receivables(name)
        if not results:
            # Also try salesman
            from tools.sql import fuzzy_name_search_receivables as fs
            try:
                sql = f"""
                    SELECT DISTINCT salesman_name,
                           ROUND(similarity(lower(salesman_name), lower('{name}'))::numeric, 2) AS score
                    FROM aging_receivables
                    WHERE similarity(lower(salesman_name), lower('{name}')) > 0.1
                    ORDER BY score DESC LIMIT 5
                """
                results = execute_sql(sql)
                if results:
                    lines = ["Did you mean one of these salesmen?"]
                    for r in results:
                        lines.append(f"- {r.get('salesman_name')} (score: {r.get('score')})")
                    return "\n".join(lines)
            except Exception:
                pass
            return "No matching customer or salesman found."
        lines = ["Did you mean one of these customers?"]
        for r in results:
            lines.append(f"- {r['customer_name']} (score: {r['score']})")
        return "\n".join(lines)

    @tool
    def generate_pdf(entity_name: str, report_title: str = "Receivables Report") -> str:
        """
        Generate a PDF from the last query_receivables result.
        Works for any data: invoices, customer totals, salesman summaries, etc.
        Args:
            entity_name: customer/salesman name to label the PDF
            report_title: title for generic reports (e.g. 'Customer Summaries by Salesman')
        IMPORTANT: Must call query_receivables first.
        """
        nonlocal _last_rows
        if not _last_rows:
            return "No data available. Call query_receivables first, then generate_pdf."

        actual_name = None
        for row in _last_rows:
            name = row.get("customer_name") or row.get("salesman_name") or ""
            if name:
                actual_name = name
                break
        if actual_name:
            entity_name = actual_name

        try:
            # Use ERP invoice PDF if rows include row_type or look like invoice rows
            has_row_type = "row_type" in _last_rows[0]
            invoice_row_types = {
                "invoice",
                "special_entry",
                "subtotal",
                "customer_header",
                "customer_total",
                "salesman_total",
            }
            is_aging_data = has_row_type and any(
                str(r.get("row_type", "")) in invoice_row_types
                for r in _last_rows
            )

            invoice_columns = {
                "invoice_no", "invoice_date", "gst_inv_no", "credit_days", "due_days",
                "invoice_amount", "due_amount", "days_0_30", "days_31_60",
                "days_61_90", "over_90_days", "balance",
            }
            looks_like_invoice = invoice_columns.issubset(set(_last_rows[0].keys()))

            if not is_aging_data and looks_like_invoice:
                for row in _last_rows:
                    row.setdefault("row_type", "invoice")
                is_aging_data = True

            if is_aging_data:
                filepath, filename, url = generate_receivables_pdf(
                    rows=_last_rows,
                    entity_name=entity_name,
                )
            else:
                # Generic PDF for custom SELECT queries without row_type
                filepath, filename, url = generate_generic_pdf(
                    rows=_last_rows,
                    title=report_title,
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
        Generate complete receivables PDF report.
        Args:
            report_type: 'detailed'         = all invoices/salesmen/customers
                         'summary'          = all salesmen customer totals summary
                         'salesman_summary' = summary for one specific salesman (requires salesman_name)
        salesman_name: required when report_type is 'salesman_summary'
        NEVER loads data into LLM context — goes straight to PDF.
        """
        nonlocal _last_rows
        from tools.sql import (
            get_complete_receivables_detail,
            get_receivables_summary,
            get_salesman_summary,
            get_salesman_detailed_aging,
        )
        from tools.pdf import generate_receivables_pdf, generate_receivables_summary_pdf

        if report_type == "salesman_summary":
            if not salesman_name:
                return "Please provide salesman_name for salesman_summary report."
            rows = get_salesman_summary(salesman_name)
            if not rows:
                return f"No data found for salesman: {salesman_name}. Try fuzzy_search."
            _last_rows = rows
            try:
                filepath, filename, url = generate_receivables_summary_pdf(rows)
                import tools.email as _email_mod
                _email_mod._last_pdf[session_key] = {"filepath": filepath, "filename": filename}
                return f"Summary report for {salesman_name} generated. [Download PDF]({url})"
            except Exception as e:
                return f"PDF generation failed: {str(e)}"

        elif report_type == "salesman_detailed":
            if not salesman_name:
                return "Please provide salesman_name for salesman_detailed report."
            rows = get_salesman_detailed_aging(salesman_name)
            if not rows:
                return f"No data found for salesman: {salesman_name}. Try fuzzy_search."
            _last_rows = rows
            try:
                filepath, filename, url = generate_receivables_pdf(
                    rows=rows, entity_name=salesman_name
                )
                import tools.email as _email_mod
                _email_mod._last_pdf[session_key] = {"filepath": filepath, "filename": filename}
                return f"Detailed report for {salesman_name} generated. [Download PDF]({url})"
            except Exception as e:
                return f"PDF generation failed: {str(e)}"

        elif report_type == "summary":
            rows = get_receivables_summary()
            if not rows:
                return "No summary data found."
            _last_rows = rows
            try:
                filepath, filename, url = generate_receivables_summary_pdf(rows)
                import tools.email as _email_mod
                _email_mod._last_pdf[session_key] = {"filepath": filepath, "filename": filename}
                return f"Summary report generated. [Download PDF]({url})"
            except Exception as e:
                return f"PDF generation failed: {str(e)}"
        else:
            # detailed
            rows = get_complete_receivables_detail()
            if not rows:
                return "No data found."
            _last_rows = rows
            try:
                filepath, filename, url = generate_receivables_pdf(
                    rows=rows, entity_name="Complete Aging Receivables Report"
                )
                import tools.email as _email_mod
                _email_mod._last_pdf[session_key] = {"filepath": filepath, "filename": filename}
                return f"Detailed report generated. [Download PDF]({url})"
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

    return [query_receivables, fuzzy_search, generate_pdf, generate_full_report, draft_email]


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