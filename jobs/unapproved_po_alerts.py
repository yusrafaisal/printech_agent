"""
jobs/unapproved_po_alerts.py

Scheduled job: every Monday and Wednesday at 3:00 PM PKT (10:00 UTC).

Two ERP files are read and joined on P.O. No.:

1. fin_tlog_po_sf_1.xls  — PURCHASE ORDER LOG
   Source of truth for: PO date, supplier name, item descriptions, App. Status.
   We read only Un-Approved rows whose PO date is 3+ days old (2-day buffer).

2. fin_tlog_receipt_sf_nm_1.xls  — MRN LISTING (Un-Approved section)
   Source of truth for: Total Amount (PKR) per MRN line.
   Summed per P.O. No. and joined onto the PO log rows.

Threshold split on joined PO total:
  - Total < 2,500,000 PKR  (< 25 lac)  → email WAQAS_RECIPIENTS
  - Total >= 2,500,000 PKR (>= 25 lac) → email DIRECTOR_RECIPIENTS

Keeps firing every Mon/Wed until the PO is approved (file no longer contains it
as Un-Approved, or its date moves within the 2-day buffer).

Registered in server.py lifespan via AsyncIOScheduler.
"""

import logging
import os
import re
import smtplib
from datetime import datetime, timedelta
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

# ── Recipients ────────────────────────────────────────────────────────────────
# TODO: replace placeholder emails before go-live
WAQAS_RECIPIENTS = [
    # {"name": "Waqas",        "email": "waqas@printechpackages.com"},        # TODO
    {"name": "Yusra Faisal", "email": "yusra.faisal@printechpackages.com"}, # testing
]

DIRECTOR_RECIPIENTS = [
    # {"name": "Director",     "email": "director@printechpackages.com"},     # TODO
    {"name": "Yusra Faisal", "email": "yusra.faisal@printechpackages.com"}, # testing
]

# ── Files ─────────────────────────────────────────────────────────────────────
PO_LOG_FILE  = "fin_tlog_po_sf_1.xls"
MRN_FILE     = "fin_tlog_receipt_sf_nm_1.xls"

THRESHOLD_PKR     = 2_500_000  # 25 lac
APPROVAL_LAG_DAYS = 3          # 2-day buffer; alert fires from day 3 onward


# ══════════════════════════════════════════════════════════════════════════════
# PARSER 1 — PO Log  (fin_tlog_po_sf_1.xls)
# ══════════════════════════════════════════════════════════════════════════════
#
# Observed column layout (0-indexed, from screenshot):
#   A=0  Date
#   B=1  PO. No.
#   C=2  Item Code
#   D=3  Item Description
#   E=4  Sch. Date
#   F=5  Days
#   G=6  Rate
#   H=7  P.O. Qty
#   I=8  P.O. KGS
#   J=9  Unit
#   K=10 MRN. Qty.
#   L=11 MRN. KGS
#   M=12 Bal. Qty.
#   N=13 App. Status
#   O=14 Remarks
#
# Structure:
#   - Row with "PURCHASE ORDER LOG" near top → skip until header row
#   - Header row contains "Date", "PO. No.", "App. Status" etc.
#   - Section headers like "GRAVURE" (single non-empty cell, all caps)
#   - Supplier/group headers like "010200030143 - RESIN UNIT"
#   - Data rows: Date in col A (first item of a PO), continuation rows have
#     blank Date and blank PO No. but have Item Code in col C
#   - DOC. Total rows: "DOC.  Total =" text somewhere in row → skip

def _parse_po_log(filepath: str, cutoff_date) -> list[dict]:
    """
    Returns list of dicts, one per Un-Approved item line, filtered to
    POs whose date <= cutoff_date.

    Each dict:
      po_no, po_date, supplier, item_code, item_desc, rate,
      po_qty, unit, mrn_qty, bal_qty, app_status
    """
    df = pd.read_excel(filepath, engine="xlrd", header=None)

    # ── Find header row (contains "Date" and "App. Status") ──────────────────
    header_row_idx = None
    for i, row in df.iterrows():
        vals_lower = [str(v).strip().lower() for v in row if pd.notna(v)]
        if "date" in vals_lower and any("app" in v for v in vals_lower):
            header_row_idx = i
            break

    if header_row_idx is None:
        raise ValueError("[po_log] Could not find header row")

    # Fixed column positions based on observed structure
    C_DATE        = 0
    C_PO_NO       = 1
    C_ITEM_CODE   = 2
    C_ITEM_DESC   = 3
    C_RATE        = 6
    C_PO_QTY      = 7
    C_UNIT        = 9
    C_MRN_QTY     = 10
    C_BAL_QTY     = 12
    C_APP_STATUS  = 13

    def _sv(row, col):
        try:
            v = row.iloc[col]
            return "" if pd.isna(v) else str(v).strip()
        except Exception:
            return ""

    def _fv(row, col):
        try:
            v = row.iloc[col]
            if pd.isna(v):
                return 0.0
            return float(str(v).replace(",", ""))
        except Exception:
            return 0.0

    rows = []
    current_supplier = ""
    current_po_no    = ""
    current_po_date  = None

    for i, row in df.iterrows():
        if i <= header_row_idx:
            continue

        row_text = " ".join(_sv(row, c) for c in range(min(len(row), 16)))

        # Skip DOC. Total rows
        if "doc." in row_text.lower() and "total" in row_text.lower():
            continue

        # Detect supplier/group header rows:
        # Pattern: "XXXXXXXXX - SUPPLIER NAME" in col B (index 1), rest blank
        # or a section header like "GRAVURE" in col A
        nonempty_cols = [c for c in range(min(len(row), 16)) if _sv(row, c)]

        # Single-cell section header (e.g. "GRAVURE", "All")
        if len(nonempty_cols) == 1 and nonempty_cols[0] in (0, 1):
            val = _sv(row, nonempty_cols[0])
            if val.isupper() and len(val) > 2:
                continue  # section divider, skip
            # Check supplier pattern: digits - NAME
            if re.match(r'^\d{12,}\s*-\s*.+', val):
                current_supplier = val.split("-", 1)[1].strip()
                continue

        # Supplier header: col B has "ID - NAME", col A blank
        col_b = _sv(row, 1)
        col_a = _sv(row, 0)
        if col_a == "" and re.match(r'^\d{9,}\s*-\s*.+', col_b):
            current_supplier = col_b.split("-", 1)[1].strip()
            continue

        # Data row: must have App. Status
        app_status = _sv(row, C_APP_STATUS)
        if not app_status:
            continue

        # Only Un-Approved
        if "un-approved" not in app_status.lower():
            continue

        # New PO: has a date in col A and PO No. in col B
        date_val = row.iloc[C_DATE] if C_DATE < len(row) else None
        po_val   = _sv(row, C_PO_NO)

        if pd.notna(date_val) and po_val:
            try:
                if hasattr(date_val, "date"):
                    current_po_date = date_val.date()
                else:
                    current_po_date = pd.to_datetime(str(date_val), dayfirst=True).date()
                current_po_no = po_val
            except Exception:
                pass
        # Continuation row of same PO: blank date/po, but has item code
        # current_po_no / current_po_date carry forward

        if not current_po_no or current_po_date is None:
            continue

        # Apply date cutoff
        if current_po_date > cutoff_date:
            continue

        item_code = _sv(row, C_ITEM_CODE)
        item_desc = _sv(row, C_ITEM_DESC)
        if not item_code and not item_desc:
            continue

        rows.append({
            "po_no":      current_po_no,
            "po_date":    current_po_date,
            "supplier":   current_supplier,
            "item_code":  item_code,
            "item_desc":  item_desc,
            "rate":       _fv(row, C_RATE),
            "po_qty":     _fv(row, C_PO_QTY),
            "unit":       _sv(row, C_UNIT),
            "mrn_qty":    _fv(row, C_MRN_QTY),
            "bal_qty":    _fv(row, C_BAL_QTY),
        })

    return rows


# ══════════════════════════════════════════════════════════════════════════════
# PARSER 2 — MRN Receipt file  (fin_tlog_receipt_sf_nm_1.xls)
# ══════════════════════════════════════════════════════════════════════════════
#
# Observed column layout (0-indexed, from screenshot):
#   A=0   Date
#   B=1   MRN. No.
#   C=2   (blank / merged — part of MRN No. display)
#   D=3   Supplier
#   E=4   P.O. No.
#   F=5   D.C. No.
#   G=6   Item Code
#   H=7   Item Named
#   I=8   PO Type
#   J=9   Quantity
#   K=10  Unit
#   L=11  Rate
#   M=12  Amount
#   N=13  Other Amount
#   O=14  NET Amount
#   P=15  GST Amount
#   Q=16  Total Amount   ← we want this
#   R=17  Cons. Code
#   S=18  Code
#   T=19  Sub-Category
#   U=20  FOC
#
# Returns: dict of { po_no -> total_amount } summed across all MRN lines

def _parse_mrn_totals(filepath: str) -> dict[str, float]:
    """
    Parse the MRN receipt file and return {po_no: sum_of_total_amount}
    for all Un-Approved rows only.
    """
    df = pd.read_excel(filepath, engine="xlrd", header=None)

    # Find header row: contains "Date" and "Supplier"
    header_row_idx = None
    for i, row in df.iterrows():
        vals_lower = [str(v).strip().lower() for v in row if pd.notna(v)]
        if "date" in vals_lower and "supplier" in vals_lower:
            header_row_idx = i
            break

    if header_row_idx is None:
        raise ValueError("[mrn] Could not find header row")

    # Fixed column positions
    C_DATE     = 0
    C_MRN_NO   = 1
    C_SUPPLIER = 3
    C_PO_NO    = 4
    C_TOTAL    = 16   # "Total Amount" column

    def _sv(row, col):
        try:
            v = row.iloc[col]
            return "" if pd.isna(v) else str(v).strip()
        except Exception:
            return ""

    def _fv(row, col):
        try:
            v = row.iloc[col]
            if pd.isna(v):
                return 0.0
            return float(str(v).replace(",", ""))
        except Exception:
            return 0.0

    po_totals: dict[str, float] = {}
    in_unapproved = False

    for i, row in df.iterrows():
        if i <= header_row_idx:
            continue

        row_vals = [_sv(row, c) for c in range(min(len(row), 22))]
        row_text = " ".join(row_vals)

        # Section detection
        nonempty = [v for v in row_vals if v]
        if len(nonempty) <= 2:
            joined = " ".join(nonempty).lower()
            if "un-approved" in joined:
                in_unapproved = True
                continue
            if in_unapproved and joined in ("approved", "posted"):
                in_unapproved = False
                continue

        if not in_unapproved:
            continue

        # Skip P.V. No. rows, Document Total rows, store-header rows
        first = _sv(row, 0)
        if "p.v" in first.lower():
            continue
        if "document total" in row_text.lower():
            continue
        if "no. of pallets" in row_text.lower():
            continue

        # Must have a real date
        date_val = row.iloc[C_DATE] if C_DATE < len(row) else None
        if pd.isna(date_val):
            continue
        try:
            if not hasattr(date_val, "date"):
                pd.to_datetime(str(date_val), dayfirst=True)
        except Exception:
            continue

        po_no = _sv(row, C_PO_NO)
        if not po_no:
            continue

        total = _fv(row, C_TOTAL)
        po_totals[po_no] = po_totals.get(po_no, 0.0) + total

    return po_totals


# ══════════════════════════════════════════════════════════════════════════════
# EMAIL BUILDER
# ══════════════════════════════════════════════════════════════════════════════

def _fmt(n: float) -> str:
    return f"{int(round(n)):,}"


def _build_email_html(recipient_name: str, po_groups: list[dict], as_on: str) -> str:
    """
    po_groups: list of dicts, one per PO:
      { po_no, supplier, po_date, days_pending, items:[...], total_amount }
    Each item: { item_code, item_desc, rate, po_qty, unit, mrn_qty, bal_qty }
    """
    grand_total = sum(g["total_amount"] for g in po_groups)
    po_blocks = ""

    for g in po_groups:
        item_rows = ""
        for it in g["items"]:
            item_rows += f"""
            <tr>
              <td style="padding:5px 8px;border:1px solid #ddd;">{it["item_code"]}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;">{it["item_desc"]}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;text-align:right;">{_fmt(it["po_qty"])} {it["unit"]}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;text-align:right;">{_fmt(it["mrn_qty"])}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;text-align:right;">{_fmt(it["bal_qty"])}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;text-align:right;">{_fmt(it["rate"])}</td>
            </tr>"""

        days_color = "#c0392b" if g["days_pending"] >= 5 else "#e67e22"
        total_str  = f"PKR {_fmt(g['total_amount'])}" if g["total_amount"] > 0 else "—"

        po_blocks += f"""
        <div style="margin-bottom:28px;">
          <table style="width:100%;border-collapse:collapse;margin-bottom:6px;">
            <tr>
              <td style="font-size:13px;">
                <strong>P.O. No.:</strong> {g["po_no"]} &nbsp;|&nbsp;
                <strong>Supplier:</strong> {g["supplier"] or "—"} &nbsp;|&nbsp;
                <strong>PO Date:</strong> {g["po_date"].strftime("%d/%m/%Y")} &nbsp;|&nbsp;
                <strong style="color:{days_color};">
                  Pending: {g["days_pending"]} day{"s" if g["days_pending"] != 1 else ""}
                </strong>
              </td>
              <td style="text-align:right;font-size:13px;">
                <strong>PO Total: {total_str}</strong>
              </td>
            </tr>
          </table>
          <table style="border-collapse:collapse;width:100%;font-size:12px;">
            <thead>
              <tr style="background-color:#1F3166;color:#fff;">
                <th style="padding:6px 8px;border:1px solid #ccc;text-align:left;">Item Code</th>
                <th style="padding:6px 8px;border:1px solid #ccc;text-align:left;">Item Description</th>
                <th style="padding:6px 8px;border:1px solid #ccc;text-align:right;">PO Qty</th>
                <th style="padding:6px 8px;border:1px solid #ccc;text-align:right;">MRN Qty</th>
                <th style="padding:6px 8px;border:1px solid #ccc;text-align:right;">Bal. Qty</th>
                <th style="padding:6px 8px;border:1px solid #ccc;text-align:right;">Rate</th>
              </tr>
            </thead>
            <tbody>{item_rows}
            </tbody>
          </table>
        </div>"""

    return f"""
<html>
<body style="font-family:Arial,sans-serif;font-size:13px;color:#333;line-height:1.7;padding:28px;">

  <p>Dear <strong>{recipient_name}</strong>,</p>

  <p>The following <strong>{len(po_groups)} Purchase Order{"s" if len(po_groups) != 1 else ""}</strong>
  remain <strong style="color:#c0392b;">Un-Approved</strong> for 3 or more days as on
  <strong>{as_on}</strong>. Kindly review and approve at your earliest.</p>

  {po_blocks}

  <table style="width:100%;border-top:2px solid #1F3166;padding-top:8px;margin-top:4px;">
    <tr>
      <td style="font-size:14px;font-weight:bold;text-align:right;">
        Grand Total (All Pending POs): PKR {_fmt(grand_total)}
      </td>
    </tr>
  </table>

  <br>
  <p>Regards,<br><strong>PTP</strong></p>
  <p style="font-size:11px;color:#999;">
    This is an automated alert generated by PTP AI. Please do not reply to this email.
  </p>

</body>
</html>"""


# ══════════════════════════════════════════════════════════════════════════════
# SEND HELPER
# ══════════════════════════════════════════════════════════════════════════════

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
            logger.info(f"[unapproved_po_alerts] Sent to {r['name']} <{r['email']}>")
        except Exception as e:
            failed.append(r["email"])
            logger.error(f"[unapproved_po_alerts] Failed for {r['name']}: {e}")
    return sent, failed


# ══════════════════════════════════════════════════════════════════════════════
# MAIN ENTRY POINT
# ══════════════════════════════════════════════════════════════════════════════

def send_unapproved_po_alerts():
    """
    Entry point called by APScheduler every Mon/Wed at 3:00 PM PKT.

    1. Parse PO Log → unapproved POs older than APPROVAL_LAG_DAYS
    2. Parse MRN receipt file → {po_no: total_amount}
    3. Join: attach total_amount from MRN onto each PO group
    4. Split by THRESHOLD_PKR → email Waqas or Director
    """
    as_on    = datetime.now().strftime("%d/%m/%Y")
    today    = datetime.now().date()
    cutoff   = today - timedelta(days=APPROVAL_LAG_DAYS)

    logger.info(f"[unapproved_po_alerts] Job started — {as_on} | cutoff: {cutoff}")

    if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
        logger.error("[unapproved_po_alerts] Email credentials not configured. Aborting.")
        return

    po_log_path = os.path.join(ERP_REPORTS_BASE_PATH, PO_LOG_FILE)
    mrn_path    = os.path.join(ERP_REPORTS_BASE_PATH, MRN_FILE)

    for label, path in [("PO Log", po_log_path), ("MRN file", mrn_path)]:
        if not os.path.exists(path):
            logger.error(f"[unapproved_po_alerts] {label} not found: {path}")
            return

    # ── 1. Parse PO log ───────────────────────────────────────────────────
    try:
        po_rows = _parse_po_log(po_log_path, cutoff)
    except Exception as e:
        logger.error(f"[unapproved_po_alerts] Failed to parse PO log: {e}")
        return

    if not po_rows:
        logger.info("[unapproved_po_alerts] No stale unapproved PO lines found. Nothing to send.")
        return

    logger.info(f"[unapproved_po_alerts] {len(po_rows)} unapproved PO line(s) from PO log.")

    # ── 2. Parse MRN receipt file → PO totals ────────────────────────────
    try:
        mrn_totals = _parse_mrn_totals(mrn_path)
    except Exception as e:
        logger.warning(f"[unapproved_po_alerts] Failed to parse MRN file (amounts will show as 0): {e}")
        mrn_totals = {}

    logger.info(f"[unapproved_po_alerts] MRN totals found for {len(mrn_totals)} PO(s).")

    # ── 3. Group PO log rows by PO No. ───────────────────────────────────
    po_map: dict[str, dict] = {}
    for row in po_rows:
        key = row["po_no"]
        if key not in po_map:
            po_map[key] = {
                "po_no":        key,
                "supplier":     row["supplier"],
                "po_date":      row["po_date"],
                "items":        [],
                "total_amount": mrn_totals.get(key, 0.0),  # from MRN file
            }
        po_map[key]["items"].append(row)
        # Keep earliest date
        if row["po_date"] < po_map[key]["po_date"]:
            po_map[key]["po_date"] = row["po_date"]
        # Keep supplier if not yet set
        if not po_map[key]["supplier"] and row["supplier"]:
            po_map[key]["supplier"] = row["supplier"]

    # Compute days pending
    for g in po_map.values():
        g["days_pending"] = (today - g["po_date"]).days

    logger.info(f"[unapproved_po_alerts] {len(po_map)} unique stale unapproved PO(s).")

    # ── 4. Split by threshold ─────────────────────────────────────────────
    waqas_pos    = [g for g in po_map.values() if g["total_amount"] <  THRESHOLD_PKR]
    director_pos = [g for g in po_map.values() if g["total_amount"] >= THRESHOLD_PKR]

    # POs with no MRN amount yet (0.0) — treat as < threshold (goes to Waqas)
    logger.info(
        f"[unapproved_po_alerts] "
        f"Waqas bucket: {len(waqas_pos)} PO(s) | "
        f"Director bucket: {len(director_pos)} PO(s)"
    )

    # ── 5. Send ───────────────────────────────────────────────────────────
    total_sent = 0

    if waqas_pos:
        subject = f"Action Required: Unapproved POs (< PKR 25 Lac) – {as_on}"
        for r in WAQAS_RECIPIENTS:
            html = _build_email_html(r["name"], waqas_pos, as_on)
            sent, _ = _send_to_recipients([r], subject, html)
            total_sent += len(sent)

    if director_pos:
        subject = f"Action Required: Unapproved POs (≥ PKR 25 Lac) – {as_on}"
        for r in DIRECTOR_RECIPIENTS:
            html = _build_email_html(r["name"], director_pos, as_on)
            sent, _ = _send_to_recipients([r], subject, html)
            total_sent += len(sent)

    logger.info(f"[unapproved_po_alerts] Done. Total emails sent: {total_sent}.")