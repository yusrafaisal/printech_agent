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
    stream_usage=True,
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

INTENT CLASSIFICATION:
Before doing anything, classify the user's request into one of these intents:

A) SPECIFIC SUPPLIER AGING
   User wants aging/invoices/detail for a named supplier/vendor.
   Examples: "show XYZ supplier aging", "what do we owe to ahmed traders",
             "get me invoices for pak paper", "show rauf supplier detail"
   → Query ALL row_types for that supplier (see SUPPLIER QUERY RULES).

B) FULL PAYABLES REPORT (entire company, no specific supplier name)
   User wants the complete aging for ALL suppliers.
   Examples: "full payables report", "complete aging", "show all payables",
             "entire payables report", "full report", "complete detailed report",
             "generate complete payables aging", "show everything"
   → Always use generate_full_report(report_type='detailed').
   NEVER use query_payables for this — it will crash with too many rows.

C) PAYABLES SUMMARY REPORT (entire company, summary only)
   User wants a high-level summary across all suppliers.
   Examples: "summary report", "show me summary", "supplier wise summary",
             "give me totals for all suppliers"
   → Always use generate_full_report(report_type='summary').

D) CUSTOM / AD-HOC QUERY
   User wants specific filtered data — by date, amount, overdue days, etc.
   Examples: "show all invoices from March", "bills overdue more than 30 days",
             "how much do we owe in total", "top 5 suppliers by balance"
   → Use query_payables with appropriate SQL.

SUPPLIER QUERY RULES (Intent A):
- ALWAYS fetch ALL row_types — never filter by row_type = 'invoice' alone:
    SELECT * FROM aging_payables
    WHERE REGEXP_REPLACE(supplier_name,'\\s+',' ','g') ILIKE '%name%'
    ORDER BY id ASC
  This ensures advances, supplier totals are always included in the PDF.
- Only use AND row_type = 'invoice' if user explicitly says "invoices only".

QUERY RULES:
- NEVER answer from memory. ALWAYS use a tool.
- Name matching: REGEXP_REPLACE(supplier_name,'\\s+',' ','g') ILIKE '%name%'
- If query_payables returns 0 rows, call fuzzy_search immediately before telling the user.

INVOICE COLUMN LIST (use for invoice-only queries):
    pv_no, bill_date, bill_no, pv_date, credit_days, due_days,
    total_invoice_amount, remaining_amount, due_amount,
    days_0_30, over_30_days, balance, row_type, line_label,
    supplier_name

LARGE RESULT HANDLING:
- If query_payables returns a "too large to display" message, DO NOT retry the query.
  The full dataset is already stored in memory.
  Tell the user the data is ready and ask if they want a PDF.
  On confirmation, call generate_pdf — do NOT re-run query_payables.

FORMAT RULES:
- Format numbers with commas. Dates as DD-Mon-YY.

PDF RULES:
- For intents A and D: call query_payables first, then generate_pdf.
- For intents B and C: use generate_full_report directly — never query_payables.
- generate_pdf uses rows from the last query_payables call automatically.
- Full reports go straight to PDF without showing data in chat.

EMAIL RULES:
- NEVER call draft_email unless user explicitly asks to email something.
- NEVER send automatically — only draft. User confirms via Send button.
- Set attach_pdf=True only if generate_pdf or generate_full_report was already called.

BEHAVIOR:
- If a tool returns an error, report it once clearly. Never narrate retries.
- Always end responses with: Source: Payables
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
        elif kind == "on_chat_model_end":
            output = event.get("data", {}).get("output")
            if output:
                usage = getattr(output, "usage_metadata", None)
                if usage:
                    # yield a special sentinel with token counts
                    import json
                    yield f"\x00USAGE:{json.dumps(usage)}"