"""
agents/payable_agent.py
LangGraph ReAct agent for Accounts Payable.
Tools: query_payables, fuzzy_search, generate_pdf, draft_email
"""
from langchain_openai import AzureChatOpenAI
from langchain.tools import tool
from langgraph.prebuilt import create_react_agent

from config import AZURE_ENDPOINT, AZURE_API_KEY, AZURE_API_VERSION, AZURE_DEPLOYMENT
from tools.sql import execute_sql, fuzzy_name_search_payables, PAYABLES_SCHEMA
from tools.pdf import generate_payables_pdf, generate_generic_pdf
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
You help users query Accounts Payable data — money OWED BY the company TO SUPPLIERS.

{PAYABLES_SCHEMA}

TOOLS AVAILABLE:
1. query_payables — execute any SQL on aging_payables
2. fuzzy_search — find closest supplier name when query returns 0 rows
3. generate_pdf — generate PDF from last query result
4. generate_full_report — generate complete PDF report without loading data in chat
5. draft_email — draft email for user confirmation (never sends automatically)

QUERY RULES:
- NEVER answer from memory. ALWAYS call query_payables first.
- Name matching: REGEXP_REPLACE(supplier_name,'\\s+',' ','g') ILIKE '%name%'
- If 0 rows returned, call fuzzy_search immediately.
- For any supplier-specific query (invoices, complete aging, all data):
    SELECT * FROM aging_payables 
    WHERE REGEXP_REPLACE(supplier_name,'\\s+',' ','g') ILIKE '%name%'
    ORDER BY id ASC
    This includes advances, supplier total automatically.
- Only filter row_type when user explicitly asks for ONLY invoices (no totals).
- For invoice listings, ALWAYS include these columns:
    pv_no, bill_date, bill_no, pv_date, credit_days, due_days,
    total_invoice_amount, remaining_amount, due_amount,
    days_0_30, over_30_days, balance, row_type, line_label,
    supplier_name
- For summary/aggregate queries across all suppliers, use row_type filters as needed.
- For large results (>15 rows), suggest generating a PDF.
- Format numbers with commas. Dates as DD-Mon-YY.
- For "complete detailed aging report": call generate_full_report(report_type='detailed').
- For "summary report": call generate_full_report(report_type='summary').
- NEVER call query_payables for full reports — it will exceed context limit.
- These go straight to PDF without showing data in chat.

PDF RULES:
- ALWAYS call query_payables BEFORE generate_pdf.
- For invoice/aging data → ERP-style payables PDF.
- For summary data → dynamic table PDF.
- Full reports MUST use generate_full_report to avoid large context payloads.

EMAIL RULES:
- NEVER call draft_email unless user explicitly asks.
- NEVER send — only draft. User confirms via Send button.

BEHAVIOR:
- Report errors once clearly. Never narrate retries.
- Always end with: Source: Payables
"""


def build_tools(session_key: str):
    _last_rows: list = []

    @tool
    def query_payables(sql: str) -> str:
        """
        Execute a SQL SELECT query on aging_payables.
        Always call this before generate_pdf.
        """
        nonlocal _last_rows
        try:
            rows = execute_sql(sql)
        except Exception as e:
            return f"SQL error: {str(e)}"

        if not rows:
            return "No data found. Try fuzzy_search to find the correct supplier name."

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
        """Fuzzy supplier name search. Use when query_payables returns 0 rows."""
        results = fuzzy_name_search_payables(name)
        if not results:
            return "No matching supplier found in payables."
        lines = ["Did you mean one of these suppliers?"]
        for r in results:
            lines.append(f"- {r['supplier_name']} (score: {r['score']})")
        return "\n".join(lines)

    @tool
    def generate_pdf(entity_name: str, report_title: str = "Payables Report") -> str:
        """
        Generate PDF from last query_payables result.
        Works for invoices, supplier totals, or any query result.
        IMPORTANT: Must call query_payables first.
        """
        nonlocal _last_rows
        if not _last_rows:
            return "No data available. Call query_payables first."

        actual_name = None
        for row in _last_rows:
            name = row.get("supplier_name") or ""
            if name:
                actual_name = name
                break
        if actual_name:
            entity_name = actual_name

        try:
            has_row_type = "row_type" in _last_rows[0]
            payable_row_types = {"invoice", "advance", "special_entry", "supplier_total", "grand_total"}
            is_payable_data = has_row_type and any(
                str(r.get("row_type", "")) in payable_row_types for r in _last_rows
            )

            invoice_columns = {
                "pv_no", "bill_date", "bill_no", "pv_date", "credit_days", "due_days",
                "total_invoice_amount", "remaining_amount", "due_amount",
                "days_0_30", "over_30_days", "balance",
            }
            looks_like_invoice = invoice_columns.issubset(set(_last_rows[0].keys()))

            if not is_payable_data and looks_like_invoice:
                for row in _last_rows:
                    row.setdefault("row_type", "invoice")
                is_payable_data = True

            if is_payable_data:
                filepath, filename, url = generate_payables_pdf(
                    rows=_last_rows,
                    entity_name=entity_name,
                )
            else:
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
    def generate_full_report(report_type: str) -> str:
        """
        Generate complete payables PDF report.
        Args:
            report_type: 'detailed' = all invoices/suppliers/grand total
                         'summary'  = one row per supplier + grand total
        """
        nonlocal _last_rows
        from tools.sql import get_complete_payables_detail, get_payables_summary
        from tools.pdf import generate_payables_pdf, generate_payables_summary_pdf

        if report_type == "summary":
            rows = get_payables_summary()
            if not rows:
                return "No summary data found."
            _last_rows = rows
            try:
                filepath, filename, url = generate_payables_summary_pdf(rows)
                import tools.email as _email_mod
                _email_mod._last_pdf[session_key] = {"filepath": filepath, "filename": filename}
                return f"Summary report generated. [Download PDF]({url})"
            except Exception as e:
                return f"PDF generation failed: {str(e)}"
        else:
            rows = get_complete_payables_detail()
            if not rows:
                return "No data found."
            _last_rows = rows
            try:
                filepath, filename, url = generate_payables_pdf(
                    rows=rows, entity_name="Complete Aging Payables Report"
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
        Draft an email for user confirmation. Does NOT send.
        attach_pdf=True only if generate_pdf was already called.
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

    return [query_payables, fuzzy_search, generate_pdf, generate_full_report, draft_email]


def build_agent(session_key: str):
    return create_react_agent(llm, build_tools(session_key), prompt=SYSTEM_PROMPT)


async def run_agent_stream(session_key: str, messages: list):
    agent = build_agent(session_key)
    async for event in agent.astream_events({"messages": messages}, version="v2"):
        kind = event.get("event")
        if kind == "on_chat_model_stream":
            chunk = event.get("data", {}).get("chunk")
            if chunk and hasattr(chunk, "content") and chunk.content:
                yield chunk.content