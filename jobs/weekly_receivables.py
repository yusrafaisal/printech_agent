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

# Hardcoded — get full company report, not their own salesman slice
# (they don't appear as salesmen in aging_receivables data)
TEAM_HEADS = [
    {"name": "Babar Rehman",  "email": "babar.rehman@printechpackages.com"},
    {"name": "Raghib Ali",    "email": "ali.raza@printechpackages.com"},
    {"name": "Anas Habib",   "email": "anas.habib@printechpackages.com"},
    {"name": "Basit Shakeel", "email": "erp.support@printechpackages.com"},
]

# Temporary — remove after testing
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
    - TEST_RECIPIENTS: full report (temporary)
    - TEAM_HEADS: full report (permanent, hardcoded emails)
    - All others: their own salesman slice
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

    # Generate full report once — reused for team heads + test recipients
    full_report_cache: tuple | None = None

    def _get_full_report():
        nonlocal full_report_cache
        if full_report_cache is None:
            logger.info("[weekly_receivables] Generating full company aging report...")
            all_rows = get_complete_receivables_detail()
            full_report_cache = generate_receivables_pdf(all_rows, entity_name="All Salesmen")
        return full_report_cache

    # 1. Test recipients
    for recipient in TEST_RECIPIENTS:
        try:
            filepath, filename, _ = _get_full_report()
            _send_salesman_email(recipient["name"], recipient["email"], filepath, filename, as_on)
            sent.append(f"{recipient['name']} [TEST]")
            logger.info(f"[weekly_receivables] Test report sent to {recipient['name']} <{recipient['email']}>")
        except Exception as e:
            logger.error(f"[weekly_receivables] Failed for test recipient {recipient['name']}: {e}")
            failed.append({"name": recipient["name"], "error": str(e)})

    # 2. Team heads — full report, hardcoded emails (not in aging_receivables)
    for head in TEAM_HEADS:
        try:
            filepath, filename, _ = _get_full_report()
            _send_salesman_email(head["name"], head["email"], filepath, filename, as_on)
            sent.append(f"{head['name']} [TEAM HEAD]")
            logger.info(f"[weekly_receivables] Full report sent to team head: {head['name']} <{head['email']}>")
        except Exception as e:
            logger.error(f"[weekly_receivables] Failed for team head {head['name']}: {e}")
            failed.append({"name": head["name"], "error": str(e)})

    # 3. Regular salesmen — their own slice
    TEAM_HEAD_NAMES = {head["name"].upper() for head in TEAM_HEADS}
    for name in salesman_names:
        if name.upper() in TEAM_HEAD_NAMES:
            logger.info(f"[weekly_receivables] Skipping {name} — handled as team head")
            continue
        try:
            matches = get_salesman_email(name)
            if not matches:
                logger.warning(f"[weekly_receivables] No email for: {name}")
                skipped.append(name)
                continue
            email = matches[0]["email"]

            rows = get_salesman_detailed_aging(name)
            if not rows:
                logger.warning(f"[weekly_receivables] No data for: {name}")
                skipped.append(name)
                continue

            filepath, filename, _ = generate_receivables_pdf(rows, entity_name=name)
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