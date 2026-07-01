"""
agents/sales_tax_agent.py
Sales Tax / Commercial Invoice agent.
Two tools only: find_invoices + draft_email
No SQL querying — invoice_finder.py handles DB + file search.
"""
from urllib.parse import quote

from langchain_openai import AzureChatOpenAI
from langchain.tools import tool
from langgraph.prebuilt import create_react_agent

from config import AZURE_ENDPOINT, AZURE_API_KEY, AZURE_API_VERSION, AZURE_DEPLOYMENT
from tools.invoice_finder import find_sales_tax_invoices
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

SYSTEM_PROMPT = """You are a Sales Tax Invoice assistant for Printech Packages (Pvt.) Ltd.
You help users find commercial/sales tax invoice PDFs stored in the ERP folder.

HOW IT WORKS:
- Invoices are stored as PDFs in customer folders on the ERP network drive.
- You search the receivables database for matching invoice numbers, then find the PDFs.
- You can filter by customer name, date range, invoice number, or item name.

TOOLS:
1. find_invoices — search for invoice PDFs with filters
2. draft_email — draft email with selected invoice PDFs attached

RULES:
- Always call find_invoices first before drafting email.
- After finding invoices, show the user a numbered list of found PDFs with download links.
- If user says "email invoice 1 and 3", draft email attaching those specific PDFs.
- Date format for queries: YYYY-MM-DD (e.g. 2026-01-01)
- If no invoices found, report clearly with the filters used.
- Never invent invoice numbers or filenames.
- Always end with: Source: Sales Tax Invoices
"""

# Per-session store for found invoices
_session_invoices: dict = {}


def build_tools(session_key: str):

    @tool
    def find_invoices(
        customer_name: str,
        date_from: str = "",
        date_to: str = "",
        invoice_no_filter: str = "",
        item_keyword: str = "",
    ) -> str:
        """
        Find sales tax invoice PDFs for a customer from the ERP folder.
        Args:
            customer_name: customer name to search (fuzzy matched)
            date_from: start date YYYY-MM-DD (empty = no filter)
            date_to: end date YYYY-MM-DD (empty = no filter)
            invoice_no_filter: partial invoice number (empty = no filter)
            item_keyword: search inside PDFs for this item name (empty = skip)
        """
        result = find_sales_tax_invoices(
            customer_name=customer_name,
            date_from=date_from or None,
            date_to=date_to or None,
            invoice_no_filter=invoice_no_filter or None,
            item_keyword=item_keyword or None,
        )

        if result.get("error"):
            return f"Error: {result['error']}"

        found = result.get("found", [])
        not_found = result.get("not_found", [])

        if not found:
            msg = f"No invoice PDFs found for '{customer_name}'"
            if item_keyword:
                msg += f" containing item '{item_keyword}'"
            msg += f".\nTotal invoices in DB: {result.get('total_db_invoices', 0)}"
            if not_found:
                msg += f"\nInvoices with no PDF file: {', '.join(not_found[:5])}"
            return msg

        # Store for email attachment
        _session_invoices[session_key] = found

        from config import BASE_URL
        lines = [f"Found {len(found)} invoice PDF(s) for **{customer_name}**:\n"]
        for i, inv in enumerate(found, 1):
            filename = inv["filename"]
            # Serve via document route
            url = f"{BASE_URL}/documents/stax/{filename}?customer={quote(customer_name)}"
            lines.append(f"{i}. [📄 {inv['invoice_no']}]({url})")

        if not_found:
            lines.append(f"\n_{len(not_found)} invoice(s) found in DB but no PDF file on drive._")

        lines.append("\nTo email these, say: 'email invoice 1' or 'email all invoices to x@email.com'")
        return "\n".join(lines)

    @tool
    def draft_email(
        to_emails: str,
        cc_emails: str,
        subject: str,
        body: str,
        invoice_indices: str = "all",
    ) -> str:
        """
        Draft email with selected invoice PDFs attached.
        Args:
            to_emails: comma-separated recipient emails
            cc_emails: comma-separated CC emails (empty if none)
            subject: email subject
            body: professional email body
            invoice_indices: 'all' or comma-separated 1-based indices e.g. '1,3'
        """
        import re
        import tools.email as _email_mod

        def _clean(e):
            m = re.search(r'[\w.+-]+@[\w.-]+\.\w+', e)
            return m.group(0) if m else e.strip()

        to_list = [_clean(e) for e in to_emails.split(",") if e.strip()]
        cc_list = [_clean(e) for e in cc_emails.split(",") if e.strip()]

        found = _session_invoices.get(session_key, [])
        if not found:
            return "No invoices found yet. Call find_invoices first."

        # Resolve which invoices to attach
        if invoice_indices.strip().lower() == "all":
            selected = found
        else:
            try:
                indices = [int(x.strip()) - 1 for x in invoice_indices.split(",")]
                selected = [found[i] for i in indices if 0 <= i < len(found)]
            except Exception:
                selected = found

        if not selected:
            return "No valid invoices selected."

        # Multiple PDFs — store comma-separated paths
        filepath = ",".join(inv["path"] for inv in selected)
        filename = ",".join(inv["filename"] for inv in selected)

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

    return [find_invoices, draft_email]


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