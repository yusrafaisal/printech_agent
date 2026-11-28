"""
jobs/customer_aging_email.py

Scheduled job: Mon & Thu 9:00 AM PKT (04:00 UTC).
Sends each configured customer their outstanding overdue invoices as an
inline HTML table — read DIRECTLY from the ERP aging receivables Excel
export, bypassing Postgres / load_receivables_to_postgres.py entirely.

This is a temporary workaround: the ERP export currently has its header
labels shifted one column vs. the actual data (ERP support is fixing this
at the source). Column positions below are FIXED based on the real data
layout confirmed from the export, not detected from header text.

Fixed column layout (0-indexed) confirmed from the raw export:
    0  (A)  = invoice_no       (also customer header row: "AC030040 - NAME")
    2  (C)  = invoice_date
    4  (E)  = credit_days
    5  (F)  = due_days          (age of invoice in days, NOT yet net of credit period)
    6  (G)  = invoice_amount
    7  (H)  = due_amount
    22 (W)  = reason / remarks  ("Annexure I", "Debit Note / Annexure I", "1%", etc.)
               — rows with anything in this column are annexure/debit-note/WHT
               lines, not real customer invoices, and are excluded.

Invoice numbers in the export look like "26100140-3" — the suffix after the
dash is an internal unit code and is stripped before the number is shown
to the customer (e.g. "26100140").

"Overdue Days" shown to the customer is the raw due_days value from the
export (NOT due_days - credit_days — that distinction is dropped per
manager feedback; due_days already reflects how overdue the invoice is).

Once ERP support fixes the export, this file should be reverted to query
Postgres via tools.sql.get_customer_overdue_invoices instead.
"""

import logging
import os
import re
import smtplib
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import pandas as pd

from config import (
    EMAIL_ADDRESS,
    EMAIL_PASSWORD,
    EMAIL_SMTP_HOST,
    EMAIL_SMTP_PORT,
    ERP_REPORTS_BASE_PATH,
)

logger = logging.getLogger(__name__)

# Same convention as unapproved_po_alerts.py — base path from config,
# bare filename joined on top of it.
AGING_RECEIVABLES_FILE = "fgl_agingreceivable.xls"

# Fixed column indices (see module docstring)
COL_INVOICE_NO = 0
COL_INVOICE_DATE = 2
COL_CREDIT_DAYS = 4
COL_DUE_DAYS = 5
COL_INVOICE_AMOUNT = 6
COL_DUE_AMOUNT = 7
COL_REASON = 22  # column W — non-empty means annexure/debit-note/WHT row, skip it

INVOICE_PATTERN = re.compile(r'^\d{6,8}-\d+$')
CUSTOMER_CODE_PATTERN = re.compile(r'^(AC\d+)\s*-\s*(.+)$')

# CUSTOMER_RECIPIENTS = [
#     {
#         "display_name": "National Food",
#         "match": "NATIONAL FOODS LIMITED",
#         # "to": ["ali.farhan@nfoods.com"],
#         "to": ["yusra.faisal@printechpackages.com"],
#         "cc": [
#             # "osaidullah.kehar@nfoods.com",
#             # "zunaira.jamil@nfoods.com",
#             # "muhammad.moeenuddin@nfoods.com",
#             # "muneeb.saleem@printechpackages.com",
#             # "ali.raza@printechpackages.com",
#             # "babar.rehman@printechpackages.com",
#         ],
#     },
#     {
#         "display_name": "Mondelez",
#         "match": "MONDELEZ INTERNATIONAL",
#         # "to": ["Hamza.Bashir@mdlz.com"],
#         "to": ["yusra.faisal@printechpackages.com"],
#         "cc": [
#             # "Zaid.Khalid@mdlz.com",
#             # "muneeb.saleem@printechpackages.com",
#             # "ali.raza@printechpackages.com",
#             # "ahsanjabri@printechpackages.com",
#         ],
#     },
#     {
#         "display_name": "Fine Daily",
#         "match": "FINE DAILY PVT LTD",
#         # "to": ["muhammad.osama@finedaily.com"],
#         "to": ["yusra.faisal@printechpackages.com"],
#         "cc": [
#             # "muneeb.saleem@printechpackages.com",
#             # "ali.raza@printechpackages.com",
#             # "babar.rehman@printechpackages.com",
#         ],
#     },
# ]


# CUSTOMER_RECIPIENTS = [
#     {
#         "display_name": "National Food",
#         "match": "NATIONAL FOODS LIMITED",
#         "to": ["muneeb.saleem@printechpackages.com"],
#         "cc": [
#             "ali.raza@printechpackages.com",
#             "babar.rehman@printechpackages.com",
#             "erp.support@printechpackages.com",
#             "yusra.faisal@printechpackages.com",
#         ],
#     },
#     {
#         "display_name": "Mondelez",
#         "match": "MONDELEZ INTERNATIONAL",
#         "to": ["muneeb.saleem@printechpackages.com"],
#         "cc": [
#             "ali.raza@printechpackages.com",
#             "babar.rehman@printechpackages.com",
#             "erp.support@printechpackages.com",
#             "yusra.faisal@printechpackages.com",
#         ],
#     },
#     {
#         "display_name": "Fine Daily",
#         "match": "FINE DAILY PVT LTD",
#         "to": ["muneeb.saleem@printechpackages.com"],
#         "cc": [
#            "ali.raza@printechpackages.com",
#             "babar.rehman@printechpackages.com",
#             "erp.support@printechpackages.com",
#             "yusra.faisal@printechpackages.com",
#         ],
#     },
# ]


CUSTOMER_RECIPIENTS = [
    {
        "display_name": "National Food",
        "match": "NATIONAL FOODS LIMITED",
        # "to": ["muneeb.saleem@printechpackages.com"],
        "to": ["yusra.faisal@printechpackages.com"],
        "cc": [
            # "ali.raza@printechpackages.com",
            # "babar.rehman@printechpackages.com",
            # "erp.support@printechpackages.com",
            # "yusra.faisal@printechpackages.com",
        ],
    },
    {
        "display_name": "Mondelez",
        "match": "MONDELEZ INTERNATIONAL",
        # "to": ["muneeb.saleem@printechpackages.com"],
        "to": ["yusra.faisal@printechpackages.com"],
        "cc": [
            # "ali.raza@printechpackages.com",
            # "babar.rehman@printechpackages.com",
            # "erp.support@printechpackages.com",
            # "yusra.faisal@printechpackages.com",
        ],
    },
    {
        "display_name": "Fine Daily",
        "match": "FINE DAILY PVT LTD",
        # "to": ["muneeb.saleem@printechpackages.com"],
        "to": ["yusra.faisal@printechpackages.com"],
        "cc": [
           # "ali.raza@printechpackages.com",
            # "babar.rehman@printechpackages.com",
            # "erp.support@printechpackages.com",
            # "yusra.faisal@printechpackages.com",
        ],
    },
]

def _to_num(v):
    if v is None:
        return None
    v = str(v).replace(",", "").replace(" ", "")
    try:
        return float(v)
    except ValueError:
        return None


def _format_date(date_str):
    """Convert 'YYYY-MM-DD' (or similar) to 'DD-MM-YYYY' for display.
    Falls back to the original string if it doesn't parse."""
    if not date_str:
        return None
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        return dt.strftime("%d-%m-%Y")
    except ValueError:
        return date_str


def _load_all_customer_invoices(file_path: str) -> dict:
    """
    Parse the raw ERP Excel export once and return a dict of
    { customer_name_upper: [row_dict, ...] } containing only overdue
    invoice rows (overdue_days > 0), using fixed column positions.
    Rows marked as annexure / debit note / WHT (non-empty COL_REASON)
    are excluded, since those aren't real invoices to bill the customer on.
    """
    raw = pd.read_excel(file_path, engine="xlrd", header=None, dtype=str, na_filter=False).fillna("")

    result: dict[str, list] = {}
    current_customer_name = None

    for _, row in raw.iterrows():
        vals = [str(v).strip() for v in row.values]
        col0 = vals[0] if vals else ""
        if not col0:
            continue

        m = CUSTOMER_CODE_PATTERN.match(col0)
        if m:
            current_customer_name = m.group(2).strip().upper()
            result.setdefault(current_customer_name, [])
            continue

        if INVOICE_PATTERN.match(col0) and current_customer_name:
            def get(idx):
                return vals[idx] if idx < len(vals) and vals[idx] not in ("", "nan") else None

            # Skip annexure / debit note / WHT rows — anything with a reason
            # marker in column W is not a real customer-facing invoice.
            if get(COL_REASON):
                continue

            credit_days = _to_num(get(COL_CREDIT_DAYS))
            due_days = _to_num(get(COL_DUE_DAYS))
            if credit_days is None or due_days is None:
                continue

            overdue_days = due_days - credit_days
            if overdue_days <= 0:
                continue

            raw_date = (get(COL_INVOICE_DATE) or "").split(" ")[0] or None

            result[current_customer_name].append({
                "invoice_no": col0.split("-")[0],
                "invoice_date": _format_date(raw_date),
                "invoice_date_sort": raw_date,
                "overdue_amount": _to_num(get(COL_DUE_AMOUNT)) or _to_num(get(COL_INVOICE_AMOUNT)) or 0,
                "credit_days": credit_days,
                "due_days": due_days,
                "overdue_days": overdue_days,
            })

    return result


def _build_email_body(customer_display_name: str, rows: list) -> str:
    total = sum((r.get("overdue_amount") or 0) for r in rows)

    # Oldest invoice first, descending down to most recent.
    rows = sorted(rows, key=lambda r: r.get("invoice_date_sort") or "")

    table_rows = ""
    for i, r in enumerate(rows, start=1):
        table_rows += f"""
          <tr>
            <td style="border:1px solid #333;padding:6px;text-align:center;">{i}</td>
            <td style="border:1px solid #333;padding:6px;text-align:center;">{r.get('invoice_date') or ''}</td>
            <td style="border:1px solid #333;padding:6px;text-align:center;">{r.get('invoice_no','')}</td>
            <td style="border:1px solid #333;padding:6px;text-align:right;">{(r.get('overdue_amount') or 0):,.0f}</td>
            <td style="border:1px solid #333;padding:6px;text-align:center;">{int(r.get('credit_days')) if r.get('credit_days') is not None else ''}</td>
            <td style="border:1px solid #333;padding:6px;text-align:center;">{int(r.get('due_days'))}</td>
          </tr>"""

    return f"""
<html>
<body style="font-family:Arial,sans-serif;font-size:14px;color:#333333;line-height:1.6;">

  <p>Dear Team,</p>

  <p>Please find below the details of your outstanding invoices that have exceeded the agreed credit period.</p>

  <p>Kindly review the outstanding invoices and arrange payment at your earliest convenience.</p>

  <table style="border-collapse:collapse;width:100%;max-width:700px;">
    <tr style="background:#f2f2f2;font-weight:bold;">
      <td style="border:1px solid #333;padding:6px;text-align:center;">S#</td>
      <td style="border:1px solid #333;padding:6px;text-align:center;">Invoice Date</td>
      <td style="border:1px solid #333;padding:6px;text-align:center;">Invoice #</td>
      <td style="border:1px solid #333;padding:6px;text-align:center;">Overdue Amount</td>
      <td style="border:1px solid #333;padding:6px;text-align:center;">Credit Days</td>
      <td style="border:1px solid #333;padding:6px;text-align:center;">Overdue Days</td>
    </tr>
    {table_rows}
    <tr style="font-weight:bold;">
      <td colspan="3" style="border:1px solid #333;padding:6px;text-align:center;">Total Overdue Amount</td>
      <td style="border:1px solid #333;padding:6px;text-align:right;">{total:,.0f}</td>
      <td style="border:1px solid #333;padding:6px;"></td>
      <td style="border:1px solid #333;padding:6px;"></td>
    </tr>
  </table>

  <p>Regards,<br>
  Printech Packages (Pvt.) Ltd.</p>

</body>
</html>"""


def _send_customer_email(display_name: str, to: list, cc: list, body: str):
    msg = MIMEMultipart()
    msg["From"] = EMAIL_ADDRESS
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)
    msg["Subject"] = f'Outstanding Overdue Invoices – "{display_name}"'
    msg.attach(MIMEText(body, "html", "utf-8"))

    all_recipients = to + cc
    with smtplib.SMTP(EMAIL_SMTP_HOST, EMAIL_SMTP_PORT) as server:
        server.ehlo()
        server.starttls()
        server.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
        server.sendmail(EMAIL_ADDRESS, all_recipients, msg.as_string())


def send_customer_aging_emails():
    """
    Entry point for APScheduler — Mon & Thu 9:00 AM PKT.
    Parses the raw ERP Excel export directly and sends one email per
    configured customer with their overdue invoices.
    """
    logger.info("[customer_aging_email] Job started")

    if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
        logger.error("[customer_aging_email] Email credentials not configured. Aborting.")
        return

    file_path = os.path.join(ERP_REPORTS_BASE_PATH, AGING_RECEIVABLES_FILE)
    if not os.path.exists(file_path):
        logger.error(f"[customer_aging_email] Aging receivables file not found: {file_path}")
        return

    try:
        all_rows = _load_all_customer_invoices(file_path)
    except Exception as e:
        logger.error(f"[customer_aging_email] Failed to read Excel export: {e}")
        return

    sent, skipped, failed = [], [], []

    for cust in CUSTOMER_RECIPIENTS:
        name = cust["display_name"]
        try:
            rows = all_rows.get(cust["match"].upper(), [])
            if not rows:
                logger.info(f"[customer_aging_email] No overdue invoices for {name} — skipping.")
                skipped.append(name)
                continue

            body = _build_email_body(name, rows)
            _send_customer_email(name, cust["to"], cust["cc"], body)
            sent.append(name)
            logger.info(f"[customer_aging_email] Sent to {name} ({len(rows)} invoices)")

        except Exception as e:
            logger.error(f"[customer_aging_email] Failed for {name}: {e}")
            failed.append({"name": name, "error": str(e)})

    logger.info(
        f"[customer_aging_email] Done — sent: {len(sent)}, skipped: {len(skipped)}, failed: {len(failed)}"
    )
    if failed:
        for f in failed:
            logger.error(f"  ✗ {f['name']}: {f['error']}")