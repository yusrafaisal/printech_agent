"""
jobs/daily_complaints.py

Event-triggered job: reads fgl_customercomplaintlist.xls from the ERP network drive,
finds complaints newer than the last seen Trans. #, and emails them split by C.Unit
(PT-1 → PT1_RECIPIENTS, PT-3 → PT3_RECIPIENTS).

Called directly from watcher.py when the file changes — not scheduled via APScheduler.
"""

import logging
import os
import smtplib
import threading
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import pandas as pd

from config import EMAIL_ADDRESS, EMAIL_PASSWORD, EMAIL_SMTP_HOST, EMAIL_SMTP_PORT

logger = logging.getLogger(__name__)
_send_lock = threading.Lock()

# ── Config ────────────────────────────────────────────────────────────────────
PT1_RECIPIENTS = [
    {"name": "Yusra Faisal", "email": "yusra.faisal@printechpackages.com"},
    {"name": "Basit Shakeel", "email": "erp.support@printechpackages.com"},
    {"name": "Rafay",         "email": "rafay@printechpackages.com"},
    {"name": "Azmat Karim",   "email": "azmat.karim@printechpackages.com"},
    {"name": "Babar Rehman",  "email": "babar.rehman@printechpackages.com"},
    {"name": "Ali Raza",      "email": "ali.raza@printechpackages.com"},
    {"name": "Anas Habib",    "email": "anas.habib@printechpackages.com"},
]

PT3_RECIPIENTS = [
    {"name": "Yusra Faisal", "email": "yusra.faisal@printechpackages.com"},
    {"name": "Basit Shakeel", "email": "erp.support@printechpackages.com"},
    {"name": "M. Annus",      "email": "m.annus@printechpackages.com"},
    {"name": "Asad Sultan",   "email": "m.asadsultan@printechpackages.com"},
    {"name": "Babar Rehman",  "email": "babar.rehman@printechpackages.com"},
    {"name": "Ali Raza",      "email": "Ali.raza@printechpackages.com"},
    {"name": "Anas Habib",    "email": "anas.habib@printechpackages.com"},
    {"name": "Asad Ahsan",    "email": "asad.ahsan@printechpackages.com" }
]

COMPLAINTS_FILE = "fgl_customercomplaintlist.xls"

# Stored in the repo root (same pattern as last_updated_*.txt files)
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LAST_TRANS_FILE = os.path.join(_BASE_DIR, "..", "last_updated_complaints.txt")
LAST_TRANS_FILE = os.path.normpath(LAST_TRANS_FILE)


POWERBI_PT1_LINK = "https://app.powerbi.com/groups/me/reports/c7caf699-a1d5-40c9-90ff-d1d46f9aa829/308d023bd8868c7ed1e4?experience=power-bi&bookmarkGuid=e2486f53eafee4cd5162"
POWERBI_PT3_LINK = "https://app.powerbi.com/groups/me/reports/c7caf699-a1d5-40c9-90ff-d1d46f9aa829/308d023bd8868c7ed1e4?experience=power-bi&bookmarkGuid=3dfafacd1cf46a42ce57"
# ─────────────────────────────────────────────────────────────────────────────


def _read_last_trans_no() -> int:
    """Return the last processed Trans. # as int, or 0 if file doesn't exist."""
    try:
        if os.path.exists(LAST_TRANS_FILE):
            val = open(LAST_TRANS_FILE).read().strip()
            return int(val) if val.isdigit() else 0
    except Exception:
        pass
    return 0


def _write_last_trans_no(trans_no: int):
    try:
        with open(LAST_TRANS_FILE, "w") as f:
            f.write(str(trans_no))
    except Exception as e:
        logger.error(f"[daily_complaints] Failed to write last trans no: {e}")


def _parse_complaints(filepath: str) -> list[dict]:
    """
    Parse fgl_customercomplaintlist.xls.
    Returns list of dicts, one per data row (including duplicate Trans. # rows
    with different operators — all rows are kept).
    """
    df = pd.read_excel(filepath, engine="xlrd", header=None)

    # Find the header row — look for 'Trans. #' in any cell
    header_row_idx = None
    for i, row in df.iterrows():
        if any(str(v).strip().lower() == "trans. #" for v in row if pd.notna(v)):
            header_row_idx = i
            break

    if header_row_idx is None:
        raise ValueError("Could not find header row in complaints file")

    # Column positions (0-indexed) based on observed structure:
    # 0=Trans.#, 1=TransDate, 2=Time, 3=C.Unit, 4=DCNo, 5=Customer,
    # 7=Item, 10=Complaint Reasons, 12=Narration, 14=Supervisor,
    # 15=Operator, 17=Quality Checker
    COL_MAP = {
        "trans_no":         0,
        "trans_date":       1,
        "time":             2,
        "c_unit":           3,
        "dc_no":            4,
        "customer":         5,
        "item":             7,
        "complaint_reason": 9,
        "narration":        11,
        "supervisor":       14,
        "operator":         15,
        "quality_checker":  16,
        "quantity":         18,
        "source":           19,
    }

    rows = []
    for i, row in df.iterrows():
        if i <= header_row_idx:
            continue

        trans_raw = row.iloc[COL_MAP["trans_no"]]
        if pd.isna(trans_raw):
            continue

        trans_str = str(trans_raw).strip()

        # Skip footer rows (e.g. "System : Financial | User : Administrator")
        if not trans_str.isdigit():
            continue

        c_unit = str(row.iloc[COL_MAP["c_unit"]] or "").strip()
        if c_unit not in ("PT-1", "PT-3"):
            continue

        def _s(col_key):
            val = row.iloc[COL_MAP[col_key]]
            if pd.isna(val):
                return ""
            if hasattr(val, "strftime"):
                return val.strftime("%d/%m/%Y")
            return str(val).strip()

        rows.append({
            "trans_no":         int(trans_str),
            "trans_date":       _s("trans_date"),
            "time":             _s("time"),
            "c_unit":           c_unit,
            "dc_no":            _s("dc_no"),
            "customer":         _s("customer"),
            "item":             _s("item"),
            "complaint_reason": _s("complaint_reason"),
            "narration":        _s("narration"),
            "supervisor":       _s("supervisor"),
            "operator":         _s("operator"),
            "quality_checker":  _s("quality_checker"),
            "quantity":         _s("quantity"),
            "source":           _s("source"),
        })

    return rows


def _build_email_html(recipient_name: str, complaints: list[dict], unit: str, as_on: str, dashboard_link: str = "") -> str:
    # Build table rows
    table_rows = ""
    for c in complaints:
        narration = c["narration"] if c["narration"] else "—"
        supervisor = c["supervisor"] if c["supervisor"] else "—"
        operator   = c["operator"]   if c["operator"]   else "—"
        qc         = c["quality_checker"] if c["quality_checker"] else "—"
        quantity   = c["quantity"]        if c["quantity"]        else "—"
        source     = c["source"]          if c["source"]          else "—"
        table_rows += f"""
        <tr>
          <td style="padding:6px 8px;border:1px solid #ddd;">{c["trans_no"]:06d}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;">{c["trans_date"]}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;">{c["time"]}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;">{c["dc_no"]}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;">{c["customer"]}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;">{c["item"]}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;color:#c0392b;font-weight:bold;">{c["complaint_reason"]}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;">{narration}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;">{supervisor}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;">{operator}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;">{qc}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;">{quantity}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;">{source}</td>
        </tr>"""

    count = len(complaints)
    unit_label = "PT-1 (Plant 1)" if unit == "PT-1" else "PT-3 (Plant 3)"

    return f"""
<html>
<body style="font-family:Arial,sans-serif;font-size:13px;color:#333;line-height:1.7;padding:28px;">

  <p>Dear <strong>{recipient_name}</strong>,</p>

  <p>The following <strong>{count} new customer complaint{"s" if count != 1 else ""}</strong>
  have been registered for <strong>{unit_label}</strong> as on <strong>{as_on}</strong>.</p>

  <table style="border-collapse:collapse;width:100%;font-size:12px;">
    <thead>
      <tr style="background-color:#1F3166;color:#fff;">
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">Trans. #</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">Date</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">Time</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">DC No.</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">Customer</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">Item</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">Complaint Reason</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">Narration</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">Supervisor</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">Operator</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">QC</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">Quantity</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">Source</th>
      </tr>
    </thead>
    <tbody>{table_rows}
    </tbody>
  </table>

  <br>
    <p style="font-size:10px;"><a href="{dashboard_link}" style="color:#1F3166;font-weight:bold;">View Customer Complaint Dashboard ({unit})</a></p>
  <p>Regards,<br><strong>PTP</strong></p>
  <p style="font-size:11px;color:#999;">This is an automated alert generated by PTP AI. Please do not reply to this email.</p>

</body>
</html>"""


def _send_to_recipients(recipients: list[dict], subject: str, html_body: str):
    sent, failed = [], []
    for r in recipients:
        try:
            msg = MIMEMultipart()
            msg["From"]    = EMAIL_ADDRESS
            msg["To"]      = r["email"]
            msg["Subject"] = subject
            msg.attach(MIMEText(html_body, "html", "utf-8"))

            with smtplib.SMTP(EMAIL_SMTP_HOST, EMAIL_SMTP_PORT) as server:
                server.ehlo()
                server.starttls()
                server.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
                server.sendmail(EMAIL_ADDRESS, [r["email"]], msg.as_string())

            sent.append(r["email"])
            logger.info(f"[daily_complaints] Sent to {r['name']} <{r['email']}>")
        except Exception as e:
            failed.append(r["email"])
            logger.error(f"[daily_complaints] Failed for {r['name']}: {e}")
    return sent, failed


def send_new_complaints_email(filepath: str):
    """
    Entry point called from watcher.py when fgl_customercomplaintlist.xls changes.
    Reads the file, finds complaints with Trans. # > last seen, emails by unit.
    """
    if not _send_lock.acquire(blocking=False):
        logger.info("[daily_complaints] Already processing a file change; skipping duplicate trigger.")
        return

    try:
        _send_new_complaints_email(filepath)
    finally:
        _send_lock.release()


def _send_new_complaints_email(filepath: str):
    as_on = datetime.now().strftime("%d/%m/%Y")
    logger.info(f"[daily_complaints] Triggered — {as_on}")

    if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
        logger.error("[daily_complaints] Email credentials not configured. Aborting.")
        return

    try:
        all_rows = _parse_complaints(filepath)
    except Exception as e:
        logger.error(f"[daily_complaints] Failed to parse complaints file: {e}")
        return

    if not all_rows:
        logger.warning("[daily_complaints] No complaint rows found in file.")
        return

    last_trans = _read_last_trans_no()
    logger.info(f"[daily_complaints] Last processed Trans. #: {last_trans}")

    new_rows = [r for r in all_rows if r["trans_no"] > last_trans]

    if not new_rows:
        logger.info("[daily_complaints] No new complaints since last run.")
        return

    logger.info(f"[daily_complaints] {len(new_rows)} new complaint rows found.")

    # Split by unit
    pt1_rows = [r for r in new_rows if r["c_unit"] == "PT-1"]
    pt3_rows = [r for r in new_rows if r["c_unit"] == "PT-3"]

    total_sent = 0

    # ── PT-1 ──
    if pt1_rows and PT1_RECIPIENTS:
        logger.info(f"[daily_complaints] Sending {len(pt1_rows)} PT-1 complaints...")
        subject = f"New Customer Complaints – PT-1 – {as_on}"
        for r in PT1_RECIPIENTS:
            # PT-1
            personalized = _build_email_html(r["name"], pt1_rows, "PT-1", as_on, POWERBI_PT1_LINK)
            sent, failed = _send_to_recipients([r], subject, personalized)
            total_sent += len(sent)
    elif pt1_rows:
        logger.warning("[daily_complaints] PT1_RECIPIENTS is empty — skipping PT-1 emails.")

    # ── PT-3 ──
    if pt3_rows and PT3_RECIPIENTS:
        logger.info(f"[daily_complaints] Sending {len(pt3_rows)} PT-3 complaints...")
        subject = f"New Customer Complaints – PT-3 – {as_on}"
        for r in PT3_RECIPIENTS:
            personalized = _build_email_html(r["name"], pt3_rows, "PT-3", as_on, POWERBI_PT3_LINK)
            sent, failed = _send_to_recipients([r], subject, personalized)
            total_sent += len(sent)
    elif pt3_rows:
        logger.warning("[daily_complaints] PT3_RECIPIENTS is empty — skipping PT-3 emails.")

    # ── Update watermark ──
    max_trans = max(r["trans_no"] for r in new_rows)
    _write_last_trans_no(max_trans)
    logger.info(f"[daily_complaints] Updated last Trans. # to {max_trans}. Total emails sent: {total_sent}.")