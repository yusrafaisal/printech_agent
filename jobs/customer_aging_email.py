"""
jobs/customer_aging_email.py

Scheduled job: every Monday and Thursday at 9:00 AM PKT (04:00 UTC).
Sends each configured customer their outstanding overdue invoices as an
inline HTML table (no PDF attachment), per manager's requested format.

Registered in server.py lifespan via AsyncIOScheduler.
"""

import logging
import smtplib
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from config import EMAIL_ADDRESS, EMAIL_PASSWORD, EMAIL_SMTP_HOST, EMAIL_SMTP_PORT
from tools.sql import get_customer_overdue_invoices

logger = logging.getLogger(__name__)

# Hardcoded recipient config per customer — update as needed.
# "match" is the ILIKE fuzzy pattern used against aging_receivables.customer_name.
CUSTOMER_RECIPIENTS = [
    {
        "display_name": "National Food",
        "match": "NATIONAL FOODS LIMITED",
        # "to": ["ali.farhan@nfoods.com"],
        "to": ["yusra.faisal@printechpackages.com"],
        "cc": [
            # "osaidullah.kehar@nfoods.com",
            # "zunaira.jamil@nfoods.com",
            # "muhammad.moeenuddin@nfoods.com",
            # "muneeb.saleem@printechpackages.com",
            # "ali.raza@printechpackages.com",
            # "babar.rehman@printechpackages.com",
        ],
    },
    {
        "display_name": "Mondelez",
        "match": "MONDELEZ INTERNATIONAL",
        # "to": ["Hamza.Bashir@mdlz.com"],
        "to": ["yusra.faisal@printechpackages.com"],
        "cc": [
            # "Zaid.Khalid@mdlz.com",
            # "muneeb.saleem@printechpackages.com",
            # "ali.raza@printechpackages.com",
            # "ahsanjabri@printechpackages.com",
        ],
    },
    {
        "display_name": "Fine Daily",
        "match": "FINE DAILY PVT LTD",
        # "to": ["muhammad.osama@finedaily.com"],
        "to": ["yusra.faisal@printechpackages.com"],
        "cc": [
            # "muneeb.saleem@printechpackages.com",
            # "ali.raza@printechpackages.com",
            # "babar.rehman@printechpackages.com",
        ],
    },
]


def _build_email_body(customer_display_name: str, rows: list) -> str:
    total = sum((r.get("overdue_amount") or 0) for r in rows)

    table_rows = ""
    for i, r in enumerate(rows, start=1):
        inv_date = r["invoice_date"].strftime("%d-%b-%Y") if r.get("invoice_date") else ""
        table_rows += f"""
          <tr>
            <td style="border:1px solid #333;padding:6px;text-align:center;">{i}</td>
            <td style="border:1px solid #333;padding:6px;text-align:center;">{inv_date}</td>
            <td style="border:1px solid #333;padding:6px;text-align:center;">{r.get('invoice_no','')}</td>
            <td style="border:1px solid #333;padding:6px;text-align:right;">{(r.get('overdue_amount') or 0):,.2f}</td>
            <td style="border:1px solid #333;padding:6px;text-align:center;">{r.get('credit_days') or ''}</td>
            <td style="border:1px solid #333;padding:6px;text-align:center;">{r.get('overdue_days') if r.get('overdue_days') is not None else ''}</td>
          </tr>"""

    return f"""
<html>
<body style="font-family:Arial,sans-serif;font-size:14px;color:#333333;line-height:1.6;">

  <p>Dear Team,</p>

  <p>Please find below the details of your outstanding invoices that have exceeded the agreed credit period.</p>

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
      <td style="border:1px solid #333;padding:6px;text-align:right;">{total:,.2f}</td>
      <td style="border:1px solid #333;padding:6px;"></td>
      <td style="border:1px solid #333;padding:6px;"></td>
    </tr>
  </table>

  <p>Kindly review the outstanding invoices and arrange payment at your earliest convenience.</p>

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
    Sends one email per configured customer with their overdue invoices.
    """
    logger.info("[customer_aging_email] Job started")

    if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
        logger.error("[customer_aging_email] Email credentials not configured. Aborting.")
        return

    sent, skipped, failed = [], [], []

    for cust in CUSTOMER_RECIPIENTS:
        name = cust["display_name"]
        try:
            rows = get_customer_overdue_invoices(cust["match"])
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
