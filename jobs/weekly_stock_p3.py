"""
jobs/weekly_stock_p3.py

Scheduled job: sends Stock P3 sub-category wise report (items with days > 60)
to a configured recipient on a configured schedule.

Registered in server.py lifespan via AsyncIOScheduler.

To configure:
  STOCK_P3_RECIPIENT_NAME  — display name for email greeting
  STOCK_P3_RECIPIENT_EMAIL — destination email address
  Trigger day/time         — set in server.py when registering the job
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
from tools.sql import get_stock_p3_by_sub_category_days_over
from tools.pdf import generate_stock_p1_pdf
from tools.email import _body_to_html

logger = logging.getLogger(__name__)

# ── Config ──────────────────────────────────────────────────────────────────
STOCK_P3_RECIPIENTS = [
    # {"name": "Asad Sultan",      "email": "m.asadsultan@printechpackages.com"},
    # {"name": "Shahroz Ansari",   "email": "shahroz.ansari@printechpackages.com"},
    # {"name": "Aliza Intekhab",   "email": "alizaintekhab@printechpackages.com"},
    # {"name": "Muhammad Waseem",  "email": "store.offset@printechpackages.com"},
    # {"name": "Murtaza Rizvi",    "email": "murtaza@printechpackages.com"},
    # {"name": "ERP Support",      "email": "erp.support@printechpackages.com"},
    # {"name": "Abdul Razzaq",     "email": "abdul.razzaq@printechpackages.com"},
    {"name": "Yusra Faisal",      "email": "yusra.faisal@printechpackages.com"}
]
STOCK_P3_MIN_DAYS = 60
# ─────────────────────────────────────────────────────────────────────────────

def _build_email_body(recipient_name: str, as_on: str, min_days: int) -> str:
    return f"""Dear {recipient_name},

Please find attached the Stock P3 (PT-3) Item Trial Balance report for the Board sub-category, for all items with stock aging over {min_days} days as on {as_on}.

Kindly review and take necessary action.

Regards,
PrintTech Packages (Pvt.) Ltd."""


def send_weekly_stock_p3_email():
    """
    Entry point called by APScheduler on configured schedule.
    Generates Stock P3 sub-category wise PDF (days > STOCK_P3_MIN_DAYS) and emails it.
    """
    as_on = datetime.now().strftime("%d/%m/%Y")
    logger.info(f"[weekly_stock_p3] Job started — {as_on}")

    if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
        logger.error("[weekly_stock_p3] Email credentials not configured. Aborting.")
        return

    if not STOCK_P3_RECIPIENTS:
        logger.error("[weekly_stock_p3] STOCK_P3_RECIPIENTS not configured. Aborting.")
        return

    try:
        # 1. Fetch filtered rows
        logger.info(f"[weekly_stock_p3] Fetching stock_p3 rows with days > {STOCK_P3_MIN_DAYS}...")
        rows = get_stock_p3_by_sub_category_days_over(min_days=STOCK_P3_MIN_DAYS, filter_sub="board")

        if not rows:
            logger.warning(f"[weekly_stock_p3] No items found with days > {STOCK_P3_MIN_DAYS}. Aborting.")
            return

        logger.info(f"[weekly_stock_p3] {len(rows)} items fetched. Generating PDF...")

        # 2. Generate PDF
        filepath, filename, _ = generate_stock_p1_pdf(
            rows=rows,
            report_date=as_on,
            group_by="sub_category",
            is_summary=False,
            prefix="stock_p3",
        )
        logger.info(f"[weekly_stock_p3] PDF generated: {filename}")

        # 3. Send to all recipients
        all_emails = [r["email"] for r in STOCK_P3_RECIPIENTS]
        sent, failed = [], []

        for recipient in STOCK_P3_RECIPIENTS:
            try:
                msg = MIMEMultipart()
                msg["From"]    = EMAIL_ADDRESS
                msg["To"]      = recipient["email"]
                msg["Subject"] = f"Stock P3 – Board Sub Category (Days > {STOCK_P3_MIN_DAYS}) – {as_on}"

                body = _build_email_body(recipient["name"], as_on, STOCK_P3_MIN_DAYS)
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
                    server.sendmail(EMAIL_ADDRESS, [recipient["email"]], msg.as_string())

                sent.append(recipient["email"])
                logger.info(f"[weekly_stock_p3] Sent to {recipient['name']} <{recipient['email']}>")

            except Exception as e:
                failed.append(recipient["email"])
                logger.error(f"[weekly_stock_p3] Failed for {recipient['name']}: {e}")

        logger.info(f"[weekly_stock_p3] Done — sent: {len(sent)}, failed: {len(failed)}")
        if failed:
            for f in failed:
                logger.error(f"  ✗ {f}")

    except Exception as e:
        logger.error(f"[weekly_stock_p3] Failed: {e}")
