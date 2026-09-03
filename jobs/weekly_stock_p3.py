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
    # {"name": "Asad Sultan",     "email": "m.asadsultan@printechpackages.com"},
    # {"name": "Shahroz Ansari",  "email": "shahroz.ansari@printechpackages.com"},
    # {"name": "Aliza Intekhab",  "email": "alizaintekhab@printechpackages.com"},
    # {"name": "Muhammad Waseem", "email": "store.offset@printechpackages.com"},
    # {"name": "Murtaza Rizvi",   "email": "murtaza@printechpackages.com"},
    # {"name": "ERP Support",     "email": "erp.support@printechpackages.com"},
    # {"name": "Abdul Razzaq",    "email": "abdul.razzaq@printechpackages.com"},
    {"name": "Yusra Faisal",    "email": "yusra.faisal@printechpackages.com"},
]
STOCK_P3_MIN_DAYS = 60
# ─────────────────────────────────────────────────────────────────────────────


def _build_email_body(recipient_name: str, as_on: str, min_days: int) -> str:
    return f"""
<html>
<body style="margin:0;padding:0;background:#f4f4f4;font-family:Arial,sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background:#f4f4f4;padding:30px 0;">
    <tr><td align="center">
      <table width="600" cellpadding="0" cellspacing="0" style="background:#ffffff;border-radius:6px;overflow:hidden;box-shadow:0 2px 8px rgba(0,0,0,0.08);">

        <!-- Header -->
        <tr>
          <td style="background:#1F3166;padding:24px 32px;">
            <p style="margin:0;color:#ffffff;font-size:18px;font-weight:bold;">PRINTECH PACKAGES (Pvt.) Ltd.</p>
            <p style="margin:4px 0 0;color:#a8b8e8;font-size:12px;letter-spacing:1px;">STOCK REPORT NOTIFICATION</p>
          </td>
        </tr>

        <!-- Body -->
        <tr>
          <td style="padding:32px;">
            <p style="margin:0 0 16px;color:#333;font-size:14px;">Dear <strong>{recipient_name}</strong>,</p>
            <p style="margin:0 0 24px;color:#555;font-size:14px;line-height:1.6;">
              Please find attached the <strong>Stock P3 (PT-3) Item Trial Balance</strong> report for the
              <strong>Board Sub-Category</strong>, covering all items with stock aging over
              <strong>{min_days} days</strong> as on <strong>{as_on}</strong>.
            </p>

            <!-- Info box -->
            <table width="100%" cellpadding="0" cellspacing="0" style="background:#f0f4ff;border-left:4px solid #1F3166;border-radius:4px;margin-bottom:24px;">
              <tr>
                <td style="padding:16px 20px;">
                  <p style="margin:0 0 8px;color:#1F3166;font-size:13px;font-weight:bold;">REPORT DETAILS</p>
                  <p style="margin:0 0 4px;color:#444;font-size:13px;">📅 &nbsp;<strong>Report Date:</strong> {as_on}</p>
                  <p style="margin:0 0 4px;color:#444;font-size:13px;">🏭 &nbsp;<strong>Plant:</strong> PT-3 (Plant 3)</p>
                  <p style="margin:0 0 4px;color:#444;font-size:13px;">📦 &nbsp;<strong>Sub Category:</strong> Board</p>
                  <p style="margin:0;color:#444;font-size:13px;">⏱ &nbsp;<strong>Aging Filter:</strong> Items with Days &gt; {min_days}</p>
                </td>
              </tr>
            </table>

            <!-- Attachments -->
            <p style="margin:0 0 10px;color:#1F3166;font-size:13px;font-weight:bold;">ATTACHMENTS</p>
            <table width="100%" cellpadding="0" cellspacing="0" style="margin-bottom:24px;">
              <tr>
                <td width="50%" style="padding:4px 8px 4px 0;">
                  <table width="100%" style="background:#fff8e1;border:1px solid #ffe082;border-radius:4px;">
                    <tr><td style="padding:12px 16px;color:#555;font-size:13px;">
                      📄 &nbsp;<strong>PDF Report</strong><br>
                      <span style="color:#888;font-size:12px;">For printing &amp; review</span>
                    </td></tr>
                  </table>
                </td>
                <td width="50%" style="padding:4px 0 4px 8px;">
                  <table width="100%" style="background:#e8f5e9;border:1px solid #a5d6a7;border-radius:4px;">
                    <tr><td style="padding:12px 16px;color:#555;font-size:13px;">
                      📊 &nbsp;<strong>Excel File</strong><br>
                      <span style="color:#888;font-size:12px;">For further analysis</span>
                    </td></tr>
                  </table>
                </td>
              </tr>
            </table>

            <p style="margin:0 0 24px;color:#555;font-size:14px;">Kindly review and take necessary action.</p>

            <!-- Divider -->
            <hr style="border:none;border-top:1px solid #eee;margin:0 0 20px;">

            <p style="margin:0;color:#333;font-size:13px;"><strong>Regards,</strong></p>
            <p style="margin:4px 0 0;color:#1F3166;font-size:13px;font-weight:bold;">PrintTech Packages (Pvt.) Ltd.</p>
          </td>
        </tr>

        <!-- Footer -->
        <tr>
          <td style="background:#f9f9f9;padding:16px 32px;border-top:1px solid #eee;">
            <p style="margin:0;color:#aaa;font-size:11px;text-align:center;">
              This is an automated report generated by PTP AI &nbsp;|&nbsp; Do not reply to this email
            </p>
          </td>
        </tr>

      </table>
    </td></tr>
  </table>
</body>
</html>"""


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
                msg.attach(MIMEText(body, "html", "utf-8"))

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