"""
jobs/weekly_stock_p3.py

Scheduled job: sends Stock P3 Board sub-category report (items with days > 60)
to configured recipients on a configured schedule.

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

import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

from config import EMAIL_ADDRESS, EMAIL_PASSWORD, EMAIL_SMTP_HOST, EMAIL_SMTP_PORT
from tools.sql import get_stock_p3_by_sub_category_days_over
from tools.pdf import generate_stock_p1_pdf
from tools.email import _body_to_html

logger = logging.getLogger(__name__)

# ── Config ───────────────────────────────────────────────────────────────────
STOCK_P3_RECIPIENTS = [
    {"name": "Asad Sultan",     "email": "m.asadsultan@printechpackages.com"},
    {"name": "Shahroz Ansari",  "email": "shahroz.ansari@printechpackages.com"},
    {"name": "Aliza Intekhab",  "email": "alizaintekhab@printechpackages.com"},
    {"name": "Muhammad Waseem", "email": "store.offset@printechpackages.com"},
    {"name": "Murtaza Rizvi",   "email": "murtaza@printechpackages.com"},
    {"name": "ERP Support",     "email": "erp.support@printechpackages.com"},
    {"name": "Abdul Razzaq",    "email": "abdul.razzaq@printechpackages.com"},
    {"name": "Yusra Faisal",    "email": "yusra.faisal@printechpackages.com"},
]
STOCK_P3_MIN_DAYS = 60
# ─────────────────────────────────────────────────────────────────────────────


def _build_email_body(recipient_name: str, as_on: str, min_days: int) -> str:
    return f"""Dear {recipient_name},

Please find attached the Stock P3 (PT-3) Item Trial Balance report for the Board sub-category, for all items with stock aging over {min_days} days as on {as_on}.

Two files are attached:
- PDF report for printing/review
- Excel file for further analysis

Kindly review and take necessary action.

Regards,
PrintTech Packages (Pvt.) Ltd."""


def _generate_excel(rows: list, as_on: str) -> tuple[str, str]:
    """Generate Excel file from stock rows. Returns (filepath, filename)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Stock P3 Board"

    # Header styles
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="1F3166", end_color="1F3166", fill_type="solid")

    headers  = ["Item Code", "Item Description", "GRN No.", "GRN Date",
            "Days", "Opening", "Receipt", "Issue", "Closing",
            "Area", "Item Group", "Sub Category"]
    col_keys = ["item_code", "item_description", "grn_no", "grn_date",
                "days", "opening", "receipt", "issue", "closing",
                "area", "item_group", "sub_category"]

    # Write header row
    for col_idx, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_idx, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center")

    # Write data rows
    for row_idx, row in enumerate(rows, 2):
        for col_idx, key in enumerate(col_keys, 1):
            val = row.get(key)
            if key == "grn_date" and val is not None:
                if hasattr(val, "strftime"):
                    val = val.strftime("%d/%m/%Y")
                else:
                    val = str(val).split("T")[0].split(" ")[0]
            if key in ("opening", "receipt", "issue", "closing", "days") and val is not None:
                try:
                    val = float(val)
                except Exception:
                    pass
            ws.cell(row=row_idx, column=col_idx, value=val)

    # Auto column width
    for col_idx in range(1, len(headers) + 1):
        col_letter = get_column_letter(col_idx)
        max_len = max(
            (len(str(ws.cell(row=r, column=col_idx).value or ""))
             for r in range(1, ws.max_row + 1)),
            default=10,
        )
        ws.column_dimensions[col_letter].width = min(max_len + 4, 40)

    # Save to generated_pdfs folder (same as PDFs)
    filename = f"stock_p3_board_{datetime.now().strftime('%Y%m%d')}.xlsx"
    base_dir = os.path.dirname(os.path.abspath(__file__))
    filepath = os.path.join(base_dir, "..", "generated_pdfs", filename)
    filepath = os.path.normpath(filepath)
    wb.save(filepath)
    return filepath, filename


def _attach_file(msg: MIMEMultipart, filepath: str, filename: str):
    """Attach a file to a MIMEMultipart message."""
    if os.path.exists(filepath):
        with open(filepath, "rb") as f:
            part = MIMEBase("application", "octet-stream")
            part.set_payload(f.read())
        encoders.encode_base64(part)
        part.add_header("Content-Disposition", f'attachment; filename="{filename}"')
        msg.attach(part)


def send_weekly_stock_p3_email():
    """
    Entry point called by APScheduler on configured schedule.
    Generates Stock P3 Board sub-category PDF + Excel (days > STOCK_P3_MIN_DAYS)
    and emails both attachments to all recipients.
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
        logger.info(f"[weekly_stock_p3] Fetching stock_p3 board rows with days > {STOCK_P3_MIN_DAYS}...")
        rows = get_stock_p3_by_sub_category_days_over(min_days=STOCK_P3_MIN_DAYS, filter_sub="board")

        if not rows:
            logger.warning(f"[weekly_stock_p3] No items found with days > {STOCK_P3_MIN_DAYS}. Aborting.")
            return

        logger.info(f"[weekly_stock_p3] {len(rows)} items fetched.")

        # 2. Generate PDF
        logger.info("[weekly_stock_p3] Generating PDF...")
        pdf_filepath, pdf_filename, _ = generate_stock_p1_pdf(
            rows=rows,
            report_date=as_on,
            group_by="sub_category",
            is_summary=False,
            prefix="stock_p3",
        )
        logger.info(f"[weekly_stock_p3] PDF generated: {pdf_filename}")

        # 3. Generate Excel
        logger.info("[weekly_stock_p3] Generating Excel...")
        excel_filepath, excel_filename = _generate_excel(rows, as_on)
        logger.info(f"[weekly_stock_p3] Excel generated: {excel_filename}")

        # 4. Send to all recipients
        sent, failed = [], []

        for recipient in STOCK_P3_RECIPIENTS:
            try:
                msg = MIMEMultipart()
                msg["From"]    = EMAIL_ADDRESS
                msg["To"]      = recipient["email"]
                msg["Subject"] = f"Stock P3 – Board Sub Category (Days > {STOCK_P3_MIN_DAYS}) – {as_on}"

                body = _build_email_body(recipient["name"], as_on, STOCK_P3_MIN_DAYS)
                msg.attach(MIMEText(_body_to_html(body), "html", "utf-8"))

                _attach_file(msg, pdf_filepath, pdf_filename)
                _attach_file(msg, excel_filepath, excel_filename)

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