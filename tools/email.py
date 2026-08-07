"""
tools/email.py
All email logic: draft, capture, send, cancel, inline edit.
Simple and clean — no complex resolvers or state store dependencies.
"""
import re
import json
import smtplib
import os
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email.mime.text import MIMEText
from email import encoders

from config import EMAIL_ADDRESS, EMAIL_PASSWORD, EMAIL_SMTP_HOST, EMAIL_SMTP_PORT

# In-memory stores
_pending: dict = {}      # session_key -> pending email draft
_last_pdf: dict = {}     # session_key -> {filepath, filename} of last generated PDF
_last_bulk_pdfs: dict = {}  # session_key -> list of per-customer PDF metadata

_EMAIL_RE = re.compile(r'[\w.+-]+@[\w.-]+\.\w+')


# ── Helpers ──

def extract_emails(text: str) -> list[str]:
    return _EMAIL_RE.findall(text or "")


def _body_to_html(body: str) -> str:
    """Convert plain text / markdown table body to basic HTML."""
    import html as _html
    lines = body.split("\n")
    parts = ['<html><body style="font-family:Arial,sans-serif;font-size:13px;color:#333;padding:20px">']
    i = 0
    while i < len(lines):
        line = lines[i]
        # Markdown table row
        if "|" in line and line.strip().startswith("|"):
            rows = []
            while i < len(lines) and "|" in lines[i]:
                if not re.match(r'^\s*\|[-:| ]+\|\s*$', lines[i]):
                    cols = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                    rows.append(cols)
                i += 1
            if rows:
                parts.append('<table style="border-collapse:collapse;width:100%;margin:12px 0;font-size:12px">')
                for idx, cols in enumerate(rows):
                    if idx == 0:
                        parts.append('<thead><tr style="background:#f0f0f0">')
                        for col in cols:
                            parts.append(f'<th style="border:1px solid #ddd;padding:6px 10px">{_html.escape(col)}</th>')
                        parts.append('</tr></thead><tbody>')
                    else:
                        bg = ' style="background:#f9f9f9"' if idx % 2 == 0 else ""
                        parts.append(f"<tr{bg}>")
                        for col in cols:
                            parts.append(f'<td style="border:1px solid #ddd;padding:5px 10px">{_html.escape(col)}</td>')
                        parts.append("</tr>")
                parts.append("</tbody></table>")
        elif line.strip():
            text = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', line)
            parts.append(f'<p style="margin:5px 0">{text}</p>')
            i += 1
        else:
            i += 1
    parts.append("</body></html>")
    return "\n".join(parts)


def _fix_signature(text: str) -> str:
    return re.sub(
        r'\[(?:Your\s+)?(?:Name|Sender|Your\s+Company|Company\s+Name)[^\]]*\]',
        "PrintTech Packages (Pvt.) Ltd.",
        text, flags=re.IGNORECASE
    )


# ── Draft management ──

def save_draft(session_key: str, to_emails: list, cc_emails: list,
               subject: str, body: str, filepath: str = None, filename: str = None):
    _pending[session_key] = {
        "to_emails": to_emails,
        "cc_emails": cc_emails or [],
        "subject": subject,
        "body": _fix_signature(body),
        "filepath": filepath,
        "filename": filename,
    }

# In-memory bulk draft store: session_key -> list of per-customer draft dicts
_bulk_pending: dict = {}   # session_key -> {"customers": [...], "subject_template": str, "body_template": str}


def save_bulk_draft(session_key: str, customers: list[dict], subject: str, body_template: str):
    """
    Store a bulk email draft.
    customers: list of {"name": str, "email": str, "filepath": str, "filename": str}
    """
    existing = _bulk_pending.get(session_key, {})
    previous_customers = existing.get("customers", [])
    merged_customers = []
    for idx, customer in enumerate(customers):
        previous = previous_customers[idx] if idx < len(previous_customers) else {}
        merged_customers.append({
            **previous,
            **customer,
            "filepath": customer.get("filepath") or previous.get("filepath"),
            "filename": customer.get("filename") or previous.get("filename"),
        })

    _bulk_pending[session_key] = {
        "customers": merged_customers,
        "subject": subject,
        "body_template": _fix_signature(body_template),
    }


def update_bulk_pdf_entry(session_key: str, customer_name: str, filepath: str, filename: str):
    """Update one customer's PDF in the bulk session store."""
    bulk = _last_bulk_pdfs.get(session_key)
    if not bulk:
        return False

    from difflib import SequenceMatcher

    for entry in bulk:
        if SequenceMatcher(None, entry["name"].upper(), customer_name.upper()).ratio() > 0.7:
            entry["filepath"] = filepath
            entry["filename"] = filename
            return True
    return False


def get_bulk_draft(session_key: str) -> dict | None:
    return _bulk_pending.get(session_key)


def clear_bulk_draft(session_key: str):
    _bulk_pending.pop(session_key, None)


def format_bulk_draft_display(session_key: str) -> str:
    p = _bulk_pending.get(session_key)
    if not p:
        return "No pending bulk email draft."
    lines = ["---\n[Bulk Email Draft]"]
    for c in p["customers"]:
        line = f"• {c['name']} → {c['email']}"
        if c.get("cc"):
            line += f" | CC: {c['cc']}"
        line += f" | PDF: {c.get('filename', 'None')}"
        lines.append(line)
    lines.append(f"\nSubject: {p['subject']}")
    lines.append(f"Body (same for all):\n{p['body_template']}")
    lines.append(f"\nTotal recipients: {len(p['customers'])}\n---")
    return "\n".join(lines)


def send_bulk_email(session_key: str) -> dict:
    """Send one email per customer in the bulk draft."""
    p = _bulk_pending.get(session_key)
    if not p:
        return {"success": False, "message": "No pending bulk email draft found."}
    if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
        return {"success": False, "message": "Email credentials not configured in .env"}

    results = {"sent": [], "failed": []}
    for c in p["customers"]:
        try:
            msg = MIMEMultipart()
            msg["From"] = EMAIL_ADDRESS
            msg["To"] = c["email"]
            msg["Subject"] = p["subject"]
            cc_value = c.get("cc")
            if cc_value:
                msg["Cc"] = cc_value if isinstance(cc_value, str) else ", ".join(cc_value)
            # Personalise body with customer name
            body = p["body_template"].replace("{customer_name}", c["name"])
            msg.attach(MIMEText(_body_to_html(body), "html", "utf-8"))

            all_recipients = [c["email"]] + extract_emails(cc_value if isinstance(cc_value, str) else ", ".join(cc_value or []))

            filepath = c.get("filepath")
            if filepath and os.path.exists(filepath):
                with open(filepath, "rb") as f:
                    part = MIMEBase("application", "octet-stream")
                    part.set_payload(f.read())
                encoders.encode_base64(part)
                part.add_header("Content-Disposition",
                                f'attachment; filename="{os.path.basename(filepath)}"')
                msg.attach(part)

            with smtplib.SMTP(EMAIL_SMTP_HOST, EMAIL_SMTP_PORT) as server:
                server.ehlo()
                server.starttls()
                server.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
                server.sendmail(EMAIL_ADDRESS, all_recipients, msg.as_string())

            results["sent"].append(c["name"])
        except Exception as e:
            results["failed"].append({"name": c["name"], "error": str(e)})

    clear_bulk_draft(session_key)
    return {"success": True, "sent": results["sent"], "failed": results["failed"]}

def get_draft(session_key: str) -> dict | None:
    return _pending.get(session_key)


def clear_draft(session_key: str):
    _pending.pop(session_key, None)


def format_draft_display(session_key: str) -> str:
    """Return a human-readable draft block for the chat UI."""
    p = _pending.get(session_key)
    if not p:
        return "No pending email draft."
    cc = ", ".join(p.get("cc_emails") or [])
    attachment = p.get("filename") or "None"
    return (
        f"---\n[Email Draft]\n"
        f"To: {', '.join(p.get('to_emails') or [])}\n"
        f"CC: {cc}\n"
        f"Subject: {p.get('subject', '')}\n"
        f"Body:\n{p.get('body', '')}\n"
        f"Attachment: {attachment}\n---"
    )


def capture_draft_from_llm_output(answer: str, session_key: str, pdf_filepath: str = None, pdf_filename: str = None):
    """
    Parse LLM output for a draft email JSON or structured block and save it.
    Called after LLM responds with a draft.
    """
    data = None

    # Try JSON block first
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", answer, re.DOTALL)
    if fence:
        try:
            data = json.loads(fence.group(1))
        except Exception:
            pass

    if not data:
        obj = re.search(r'(\{"to_emails".*?\})', answer, re.DOTALL)
        if obj:
            try:
                data = json.loads(obj.group(1))
            except Exception:
                pass

    # Fallback: parse [Email Draft] text block
    if not data:
        to_m = re.search(r"^To:\s*(.*)$", answer, re.MULTILINE)
        sub_m = re.search(r"^Subject:\s*(.*)$", answer, re.MULTILINE)
        body_m = re.search(r"Body:\n(.*?)(?:\nAttachment:|\Z)", answer, re.DOTALL)
        cc_m = re.search(r"^CC:\s*(.*)$", answer, re.MULTILINE)
        if to_m and sub_m and body_m:
            data = {
                "to_emails": extract_emails(to_m.group(1)),
                "cc_emails": extract_emails(cc_m.group(1)) if cc_m else [],
                "subject": sub_m.group(1).strip(),
                "body": body_m.group(1).strip(),
            }

    if not data:
        return  # nothing to capture

    save_draft(
        session_key=session_key,
        to_emails=data.get("to_emails", []),
        cc_emails=data.get("cc_emails", []),
        subject=data.get("subject", ""),
        body=data.get("body", ""),
        filepath=pdf_filepath or data.get("attachment_filepath"),
        filename=pdf_filename or data.get("attachment_filename"),
    )


# ── Send ──

def send_email(session_key: str) -> dict:
    """Send the pending draft for this session."""
    p = _pending.get(session_key)
    if not p:
        return {"success": False, "message": "No pending email draft found."}

    if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
        return {"success": False, "message": "Email credentials not configured in .env"}

    try:
        msg = MIMEMultipart()
        msg["From"] = EMAIL_ADDRESS
        msg["To"] = ", ".join(p["to_emails"])
        if p.get("cc_emails"):
            msg["Cc"] = ", ".join(p["cc_emails"])
        msg["Subject"] = p["subject"]
        msg.attach(MIMEText(_body_to_html(p["body"]), "html", "utf-8"))

        # Attach PDF if present
        filepath = p.get("filepath")
        if filepath:
            paths = [x.strip() for x in filepath.split(",") if x.strip()]
            for path in paths:
                if os.path.exists(path):
                    with open(path, "rb") as f:
                        part = MIMEBase("application", "octet-stream")
                        part.set_payload(f.read())
                    encoders.encode_base64(part)
                    part.add_header("Content-Disposition",
                                    f'attachment; filename="{os.path.basename(path)}"')
                    msg.attach(part)

        all_recipients = p["to_emails"] + (p.get("cc_emails") or [])
        with smtplib.SMTP(EMAIL_SMTP_HOST, EMAIL_SMTP_PORT) as server:
            server.ehlo()
            server.starttls()
            server.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
            server.sendmail(EMAIL_ADDRESS, all_recipients, msg.as_string())

        clear_draft(session_key)
        return {"success": True, "message": f"Email sent to {', '.join(p['to_emails'])}"}

    except smtplib.SMTPAuthenticationError:
        return {"success": False, "message": "SMTP authentication failed. Check EMAIL_ADDRESS and EMAIL_PASSWORD."}
    except Exception as e:
        return {"success": False, "message": f"Failed to send email: {str(e)}"}


def cancel_email(session_key: str) -> str:
    clear_draft(session_key)
    return "Email cancelled."