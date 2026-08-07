"""
agents/receivable_agent.py
LangGraph ReAct agent for Accounts Receivable.
Tools: query_receivables, fuzzy_search, generate_pdf, draft_email
"""
from langchain_openai import AzureChatOpenAI
from langchain.tools import tool
from langgraph.prebuilt import create_react_agent

from config import AZURE_ENDPOINT, AZURE_API_KEY, AZURE_API_VERSION, AZURE_DEPLOYMENT
from tools.sql import execute_sql, fuzzy_name_search_receivables, RECEIVABLES_SCHEMA, get_salesman_email, get_customers_under_salesman, get_salesman_detailed_aging
from tools.pdf import generate_receivables_pdf, generate_generic_pdf
from tools.email import save_draft, format_draft_display, save_bulk_draft, format_bulk_draft_display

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
You help users query Accounts Receivable data — money OWED TO the company BY CUSTOMERS.

{RECEIVABLES_SCHEMA}

TOOLS AVAILABLE:
1. query_receivables — execute any SQL on aging_receivables
2. fuzzy_search — find closest customer/salesman name match when query returns 0 rows
3. generate_pdf — generate PDF from last query result
4. generate_full_report — generate complete PDF report without loading data in chat
5. draft_email — draft email for user confirmation (never sends automatically)
6. lookup_salesman_email — find a salesman's email by name
7. generate_bulk_pdfs — generate one PDF per customer for a salesman
8. bulk_email_customers — draft bulk emails for the generated PDFs
9. update_bulk_pdf_entry — update one customer PDF in the active bulk session

INTENT CLASSIFICATION:
Before doing anything, classify the user's request into one of these intents:

A) SPECIFIC CUSTOMER AGING
   User wants aging/invoices/detail for a named customer.
   Examples: "show continental biscuits aging", "get me ahmed foods invoices",
             "what does xyz owe us", "show rauf detail"
   → Query ALL row_types for that customer (see CUSTOMER QUERY RULES).

B) SPECIFIC SALESMAN AGING
   User wants aging/report/invoices for a named salesman/salesperson.
   Examples: "show ahsan aging", "babar rehman salesman report",
             "give me complete detail for salesman tariq"
   → Always use generate_full_report(report_type='salesman_detailed', salesman_name='<name>').

C) SALESMAN SUMMARY
   User wants a summary (totals only, no invoice detail) for a named salesman.
   Examples: "summary for salesman ahsan", "salesman tariq summary"
   → Always use generate_full_report(report_type='salesman_summary', salesman_name='<name>').

D) FULL RECEIVABLES REPORT (entire company, no specific name)
   User wants the complete aging for ALL customers and ALL salesmen.
   Examples: "show full aging report", "complete receivables", "entire aging",
             "show me everything", "full report", "all receivables aging",
             "generate complete detailed report"
   → Always use generate_full_report(report_type='detailed').
   NEVER use query_receivables for this — it will crash.

E) RECEIVABLES SUMMARY REPORT (entire company, summary only)
   User wants a high-level summary across all salesmen/customers.
   Examples: "summary report", "show me summary", "salesman wise summary"
   → Always use generate_full_report(report_type='summary').

F) CUSTOM / AD-HOC QUERY
   User wants specific data that doesn't fit the above — filtered by date, amount,
   overdue days, specific columns, comparisons, counts, etc.
   Examples: "show all invoices from March", "invoices overdue more than 90 days",
             "how much does customer X owe in total", "top 10 customers by balance"
   → Use query_receivables with appropriate SQL.

G) BULK PDF GENERATION (all customers of a salesman, separate PDFs)
   User wants individual PDFs per customer under a salesman.
   Examples: "generate separate PDFs for all customers of salesman ahsan",
             "make individual PDFs for each customer under tariq"
   → Call generate_bulk_pdfs(salesman_name='<n>').
   → Do NOT use generate_full_report or query_receivables for this.

H) BULK EMAIL TO ALL CUSTOMERS OF A SALESMAN
   User wants to email all customers their individual aging PDFs.
   Examples: "email all customers of salesman X their aging",
             "send each customer their PDF — here are the emails: ..."
   → If generate_bulk_pdfs wasn't already called this session, call it first.
   → Parse the customer→email mapping from the user's message.
   → Call bulk_email_customers with the JSON map, subject, and body_template.
    → Use {{customer_name}} in body_template for personalisation.
   → Never send automatically — the draft must be confirmed via the Send button.
   → After draft is shown, tell the user to click Send to dispatch all emails.
    CRITICAL: If user says "email these PDFs to X@email.com" after generate_bulk_pdfs was called,
    ALWAYS use bulk_email_customers — never draft_email. Map ALL customers to the same email address.
    Build the customer_emails_map JSON with every customer name from the bulk session pointing to
    that single email. Never use draft_email for bulk PDF sending.

If you are unsure between B and A (name could be customer or salesman), call fuzzy_search
with the name — it returns both customer and salesman matches. Present both to the user
and confirm before proceeding.

QUERY RULES:
- NEVER answer data questions from memory. ALWAYS use a tool.
- Name matching: REGEXP_REPLACE(customer_name,'\\s+',' ','g') ILIKE '%name%'
- Same for salesman: REGEXP_REPLACE(salesman_name,'\\s+',' ','g') ILIKE '%name%'
- If query_receivables returns 0 rows, call fuzzy_search immediately before telling the user.

CUSTOMER QUERY RULES (Intent A):
- ALWAYS fetch ALL row_types — never filter by row_type = 'invoice' alone:
    SELECT * FROM aging_receivables
    WHERE REGEXP_REPLACE(customer_name,'\\s+',' ','g') ILIKE '%name%'
    ORDER BY id ASC
  This ensures subtotals, section totals, and customer totals are included in the PDF.
- Only use AND row_type = 'invoice' if user explicitly says "invoices only" or "only invoices".

LARGE RESULT HANDLING:
- If query_receivables returns a "too large to display" message, DO NOT retry the query.
  The full dataset is already stored in memory.
  Tell the user the data is ready and ask if they want a PDF.
  On confirmation, call generate_pdf — do NOT re-run query_receivables.

FORMAT RULES:
- Format numbers with commas. Dates as DD-Mon-YY.

PDF RULES:
- For intents A and F: call query_receivables first, then generate_pdf.
- For intents B, C, D, E: use generate_full_report directly — never query_receivables.
- generate_pdf uses rows from the last query_receivables call automatically.
- Full reports go straight to PDF without showing data in chat.

EMAIL RULES:
- NEVER call draft_email unless user explicitly asks to email something.
- NEVER send automatically — only draft. User confirms via Send button.
- Set attach_pdf=True only if generate_pdf or generate_full_report was already called.
- For bulk emails, use bulk_email_customers tool, NOT draft_email.
- bulk_email_customers requires generate_bulk_pdfs to have been called first in the same session.
- Always include {{customer_name}} in the body_template so each email is personalised.
- After regenerating a PDF for a customer that was part of a bulk generate_bulk_pdfs call,
  ALWAYS call update_bulk_pdf_entry to update the session store before bulk_email_customers.
- If user asks to "send all PDFs" after a regeneration, use bulk_email_customers NOT draft_email.

SALESMAN EMAIL RULES:
- If user wants to email a salesman by name, ALWAYS call lookup_salesman_email first to get their email.
- Never guess or hardcode emails.
- If multiple matches returned, confirm with user which one before drafting.
- After getting email, call draft_email with that address.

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
        Fuzzy name search using pg_trgm. Use when query_receivables returns 0 rows.
        Searches both customer_name and salesman_name and returns both sets of matches.
        """
        from tools.sql import fuzzy_name_search_receivables, fuzzy_name_search_salesman_receivables

        customer_results = fuzzy_name_search_receivables(name)
        salesman_results = fuzzy_name_search_salesman_receivables(name)

        if not customer_results and not salesman_results:
            return "No matching customer or salesman found."

        lines = []
        if salesman_results:
            lines.append("Did you mean one of these **salesmen**?")
            for r in salesman_results:
                lines.append(f"- {r['salesman_name']} (score: {r['score']})")

        if customer_results:
            lines.append("\nDid you mean one of these **customers**?")
            for r in customer_results:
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
            if actual_name:
                _email_mod.update_bulk_pdf_entry(session_key, actual_name, filepath, filename)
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

    @tool
    def generate_bulk_pdfs(salesman_name: str) -> str:
        """
        Generate one separate PDF per customer under a given salesman.
        Use when user asks for 'separate PDFs for all customers of salesman X'.
        Returns download links for all generated PDFs and stores them for bulk email.
        """
        import json
        from tools.sql import get_customers_under_salesman, get_salesman_detailed_aging
        import tools.email as _email_mod

        customers = get_customers_under_salesman(salesman_name)
        if not customers:
            return f"No customers found under salesman '{salesman_name}'. Try fuzzy_search."

        links = []
        bulk_pdfs = []  # store for later bulk_email_customers call
        failed = []

        for cname in customers:
            try:
                rows = execute_sql(
                    """
                    SELECT * FROM aging_receivables
                    WHERE REGEXP_REPLACE(customer_name, '\\s+', ' ', 'g') ILIKE :name
                      AND row_type NOT IN ('salesman_total', 'grand_total')
                    ORDER BY id ASC
                    """,
                    {"name": f"%{cname}%"}
                )
                if not rows:
                    failed.append(cname)
                    continue
                filepath, filename, url = generate_receivables_pdf(rows=rows, entity_name=cname)
                links.append(f"• {cname}: [Download PDF]({url})")
                bulk_pdfs.append({"name": cname, "filepath": filepath, "filename": filename})
            except Exception as e:
                failed.append(f"{cname} (error: {str(e)})")

        # Store bulk PDF metadata on session for bulk_email_customers to use
        _email_mod._last_bulk_pdfs = getattr(_email_mod, "_last_bulk_pdfs", {})
        _email_mod._last_bulk_pdfs[session_key] = bulk_pdfs

        result_lines = [f"Generated {len(bulk_pdfs)} PDF(s) for customers under **{salesman_name}**:\n"]
        result_lines += links
        result_lines.append(f"\nBULK_SESSION_CUSTOMERS: {json.dumps([p['name'] for p in bulk_pdfs])}")
        if failed:
            result_lines.append(f"\nFailed: {', '.join(failed)}")
        return "\n".join(result_lines)


    @tool
    def bulk_email_customers(
        customer_emails_map: str,
        subject: str,
        body_template: str,
    ) -> str:
        """
        Draft bulk emails to all customers with their individual PDFs.
        Must call generate_bulk_pdfs first.
        Args:
            customer_emails_map: JSON string mapping customer name → email.
                                e.g. '{"ACME LTD": "acme@x.com", "BETA CO": "beta@y.com"}'
                                Names must loosely match those returned by generate_bulk_pdfs.
            subject: email subject (same for all)
            body_template: email body. Use {customer_name} as placeholder for personalisation.
        """
        import json
        import tools.email as _email_mod

        bulk_pdfs = getattr(_email_mod, "_last_bulk_pdfs", {}).get(session_key)
        if not bulk_pdfs:
            return "No bulk PDFs found for this session. Call generate_bulk_pdfs first."

        try:
            email_map = json.loads(customer_emails_map)
        except Exception:
            return "Invalid customer_emails_map JSON. Provide a valid JSON object."

        # Normalize keys for matching
        def _norm(s): return s.upper().strip()
        norm_map = {_norm(k): v for k, v in email_map.items()}

        customers = []
        unmatched = []
        for pdf in bulk_pdfs:
            email = norm_map.get(_norm(pdf["name"]))
            if not email:
                # Try partial match
                for k, v in norm_map.items():
                    if k in _norm(pdf["name"]) or _norm(pdf["name"]) in k:
                        email = v
                        break
            if email:
                customers.append({
                    "name": pdf["name"],
                    "email": email,
                    "filepath": pdf["filepath"],
                    "filename": pdf["filename"],
                })
            else:
                unmatched.append(pdf["name"])

        if not customers:
            return "Could not match any customer names to provided emails."

        save_bulk_draft(
            session_key=session_key,
            customers=customers,
            subject=subject,
            body_template=body_template,
        )

        result = format_bulk_draft_display(session_key)
        if unmatched:
            result += f"\n\n⚠️ No email provided for: {', '.join(unmatched)} — they will be skipped."
        return result

    @tool
    def update_bulk_pdf_entry(customer_name: str, filepath: str, filename: str) -> str:
        """
        After regenerating a single customer PDF, call this to update the bulk session store
        so bulk_email_customers uses the new PDF.
        Args:
            customer_name: the customer whose PDF was regenerated
            filepath: new absolute filepath
            filename: new filename
        """
        import tools.email as _email_mod

        updated = _email_mod.update_bulk_pdf_entry(session_key, customer_name, filepath, filename)
        if updated:
            return f"Updated bulk store: {customer_name} → {filename}"
        return f"Customer '{customer_name}' not found in bulk session."

    return [query_receivables, fuzzy_search, generate_pdf, generate_full_report, draft_email, lookup_salesman_email, generate_bulk_pdfs, bulk_email_customers, update_bulk_pdf_entry]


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