"""
jobs/weekly_receivables.py

Scheduled job: every Monday 10:00 AM PKT (05:00 UTC)
Sends each salesman their aging receivables PDF via email.

Registered in server.py lifespan via AsyncIOScheduler.
"""

import logging
import os
import smtplib
from datetime import datetime
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from config import EMAIL_ADDRESS, EMAIL_PASSWORD, EMAIL_SMTP_HOST, EMAIL_SMTP_PORT
from tools.sql import get_all_salesman_names, get_salesman_detailed_aging, get_salesman_email, get_complete_receivables_detail
from tools.pdf import generate_receivables_pdf
from tools.email import _body_to_html

logger = logging.getLogger(__name__)

# These salesmen receive the full company-wide aging report instead of their own
TEAM_HEADS = {"Babar Rehman", "Raghib Ali", "Basit Shakeel"}

# Always sent the full report regardless of their salesman_emails entry
TEST_RECIPIENTS = [
    {"name": "Yusra Faisal", "email": "yusra.faisal@printechpackages.com"},
]


def _build_email_body(salesman_name: str, as_on: str) -> str:
    return f"""Dear {salesman_name},

Please find attached your Aging Receivables report as on {as_on}.

Kindly review the outstanding balances and follow up with customers accordingly.

Regards,
PrintTech Packages (Pvt.) Ltd."""


def _send_salesman_email(salesman_name: str, email: str, filepath: str, filename: str, as_on: str):
    msg = MIMEMultipart()
    msg["From"] = EMAIL_ADDRESS
    msg["To"] = email
    msg["Subject"] = f"Aging Receivables – {salesman_name} – {as_on}"

    body = _build_email_body(salesman_name, as_on)
    msg.attach(MIMEText(_body_to_html(body), "html", "utf-8"))

    if os.path.exists(filepath):
        with open(filepath, "rb") as f:
            part = MIMEBase("application", "octet-stream")
            part.set_payload(f.read())
        encoders.encode_base64(part)
        part.add_header("Content-Disposition", f'attachment; filename="{filename}"')
        msg.attach(part)

    with smtplib.SMTP(EMAIL_SMTP_HOST, EMAIL_SMTP_PORT) as server:
        server.ehlo()
        server.starttls()
        server.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
        server.sendmail(EMAIL_ADDRESS, [email], msg.as_string())


def send_weekly_receivables_emails():
    """
    Entry point called by APScheduler every Monday 10:00 AM PKT.
    Iterates all salesmen, generates their aging PDF, and sends it.
    """
    as_on = datetime.now().strftime("%d/%m/%Y")
    logger.info(f"[weekly_receivables] Job started — {as_on}")

    if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
        logger.error("[weekly_receivables] Email credentials not configured. Aborting.")
        return

    salesman_names = get_all_salesman_names()
    if not salesman_names:
        logger.warning("[weekly_receivables] No salesmen found in DB. Aborting.")
        return

    sent, skipped, failed = [], [], []

    # Generate full report once — reused for all team heads + test recipients
    full_report_cache: tuple | None = None

    def _get_full_report():
        nonlocal full_report_cache
        if full_report_cache is None:
            logger.info("[weekly_receivables] Generating full company aging report...")
            all_rows = get_complete_receivables_detail()
            full_report_cache = generate_receivables_pdf(all_rows, entity_name="All Salesmen")
        return full_report_cache

    # Send test recipients the full report first
    for recipient in TEST_RECIPIENTS:
        try:
            filepath, filename, _ = _get_full_report()
            _send_salesman_email(recipient["name"], recipient["email"], filepath, filename, as_on)
            sent.append(f"{recipient['name']} [TEST]")
            logger.info(f"[weekly_receivables] Test report sent to {recipient['name']} <{recipient['email']}>")
        except Exception as e:
            logger.error(f"[weekly_receivables] Failed for test recipient {recipient['name']}: {e}")
            failed.append({"name": recipient["name"], "error": str(e)})

    for name in salesman_names:
        try:
            # 1. Resolve email
            matches = get_salesman_email(name)
            if not matches:
                logger.warning(f"[weekly_receivables] No email for: {name}")
                skipped.append(name)
                continue
            email = matches[0]["email"]

            # 2. Team heads get full company report; others get their own
            if name in TEAM_HEADS:
                filepath, filename, _ = _get_full_report()
                logger.info(f"[weekly_receivables] Sending full report to team head: {name}")
            else:
                rows = get_salesman_detailed_aging(name)
                if not rows:
                    logger.warning(f"[weekly_receivables] No data for: {name}")
                    skipped.append(name)
                    continue
                filepath, filename, _ = generate_receivables_pdf(rows, entity_name=name)

            # 3. Send
            _send_salesman_email(name, email, filepath, filename, as_on)
            sent.append(name)
            logger.info(f"[weekly_receivables] Sent to {name} <{email}>")

        except Exception as e:
            logger.error(f"[weekly_receivables] Failed for {name}: {e}")
            failed.append({"name": name, "error": str(e)})

    logger.info(
        f"[weekly_receivables] Done — "
        f"sent: {len(sent)}, skipped: {len(skipped)}, failed: {len(failed)}"
    )
    if failed:
        for f in failed:
            logger.error(f"  ✗ {f['name']}: {f['error']}")