"""
jobs/unapproved_po_alerts.py

Scheduled job: every Monday and Wednesday at 3:00 PM PKT (10:00 UTC).
Reads fin_tlog_receipt_sf_nm_1.xls from the ERP network drive.
Finds all Un-Approved POs where the MRN date is <= today - 3 days (i.e. sitting
unapproved for 3+ days — 2-day buffer, alert fires on day 3 and keeps firing until approved).

Groups line items by P.O. No. and sums the Total Amount per PO.
  - Total < 2,500,000 PKR  → email WAQAS_RECIPIENTS  (< 25 lac)
  - Total >= 2,500,000 PKR → email DIRECTOR_RECIPIENTS (>= 25 lac)

Registered in server.py lifespan via AsyncIOScheduler.
"""

import logging
import os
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
# TODO: replace with real emails before go-live
WAQAS_RECIPIENTS = [
    # {"name": "Waqas",        "email": "waqas@printechpackages.com"},       # TODO
    {"name": "Yusra Faisal", "email": "yusra.faisal@printechpackages.com"},  # testing
]

DIRECTOR_RECIPIENTS = [
    # {"name": "Director",     "email": "director@printechpackages.com"},    # TODO
    {"name": "Yusra Faisal", "email": "yusra.faisal@printechpackages.com"},  # testing
]

# ── File ──────────────────────────────────────────────────────────────────────
MRN_FILE = "fin_tlog_receipt_sf_nm_1.xls"

THRESHOLD_PKR = 2_500_000   # 25 lac = 2,500,000 PKR
APPROVAL_LAG_DAYS = 3        # 2-day buffer; alert fires from day 3 onward


# ── Parser ────────────────────────────────────────────────────────────────────

def _parse_mrn_file(filepath: str) -> list[dict]:
    """
    Parse fin_tlog_receipt_sf_nm_1.xls.
    Returns one dict per Un-Approved item row (skips totals, headers, blank rows).

    Columns detected from the sample data:
      Date | MRN.No. | Supplier | P.O.No. | D.C.No. | Item Code | Item Named |
      PO Type | Quantity | Unit | Rate | Amount | Other Amount | NET Amount |
      GST Amount | Total Amount | Cons.Code | Sub-Category | FOC
    """
    df = pd.read_excel(filepath, engine="xlrd", header=None)

    # ── Find header row ───────────────────────────────────────────────────────
    header_row_idx = None
    for i, row in df.iterrows():
        vals = [str(v).strip().lower() for v in row if pd.notna(v)]
        if "date" in vals and "supplier" in vals:
            header_row_idx = i
            break

    if header_row_idx is None:
        raise ValueError("Could not find header row in MRN file")

    # ── Map columns by header name ────────────────────────────────────────────
    header_row = df.iloc[header_row_idx]
    col_index = {}
    for idx, val in enumerate(header_row):
        if pd.notna(val):
            col_index[str(val).strip().lower()] = idx

    def _ci(name: str) -> int | None:
        """Case-insensitive partial column lookup."""
        for k, v in col_index.items():
            if name.lower() in k:
                return v
        return None

    COL_DATE     = _ci("date")
    COL_MRN      = _ci("mrn")
    COL_SUPPLIER = _ci("supplier")
    COL_PO       = _ci("p.o")       # "P.O. No."
    COL_DC       = _ci("d.c")       # "D.C. No."
    COL_ITEM_CODE= _ci("item code")
    COL_ITEM_NAME= _ci("item named")
    COL_PO_TYPE  = _ci("po type")
    COL_QTY      = _ci("quantity")
    COL_UNIT     = _ci("unit")
    COL_RATE     = _ci("rate")
    COL_TOTAL    = _ci("total")     # "Total Amount" (last money column)

    # Fallback: "Total Amount" may appear after "GST Amount" — grab rightmost "total"
    if COL_TOTAL is None:
        for k, v in col_index.items():
            if "total" in k:
                COL_TOTAL = v  # keeps overwriting → ends up at last match

    rows = []
    in_unapproved_section = False

    for i, row in df.iterrows():
        if i <= header_row_idx:
            continue

        # Detect section header "Un-Approved"
        row_text = " ".join(str(v).strip() for v in row if pd.notna(v))
        if "un-approved" in row_text.lower() and len(row_text.strip()) < 40:
            in_unapproved_section = True
            continue

        # Stop at any other approval-status section (e.g. "Approved")
        if in_unapproved_section:
            first_nonempty = next((str(v).strip() for v in row if pd.notna(v)), "")
            if first_nonempty.lower() in ("approved", "posted") and len(row_text.strip()) < 40:
                in_unapproved_section = False
                continue

        if not in_unapproved_section:
            continue

        # Skip if no date in date column (totals / blank / store-header rows)
        if COL_DATE is None:
            continue
        date_val = row.iloc[COL_DATE] if COL_DATE < len(row) else None
        if pd.isna(date_val):
            continue

        # Date must be a real date
        try:
            if hasattr(date_val, "strftime"):
                mrn_date = date_val.date()
            else:
                mrn_date = pd.to_datetime(str(date_val), dayfirst=True).date()
        except Exception:
            continue

        # Skip "P.V. No." continuation rows — MRN will be 0 or non-numeric
        mrn_val = row.iloc[COL_MRN] if COL_MRN is not None and COL_MRN < len(row) else None
        mrn_str = str(mrn_val).strip() if pd.notna(mrn_val) else ""
        # P.V. No. rows have "P.V. No." as first cell — skip them
        if "p.v" in mrn_str.lower():
            continue
        # Skip document-total rows
        if "document total" in row_text.lower():
            continue

        def _s(col):
            if col is None or col >= len(row):
                return ""
            v = row.iloc[col]
            return "" if pd.isna(v) else str(v).strip()

        def _f(col):
            if col is None or col >= len(row):
                return 0.0
            v = row.iloc[col]
            if pd.isna(v):
                return 0.0
            try:
                return float(str(v).replace(",", ""))
            except Exception:
                return 0.0

        rows.append({
            "date":       mrn_date,
            "mrn_no":     _s(COL_MRN),
            "supplier":   _s(COL_SUPPLIER),
            "po_no":      _s(COL_PO),
            "dc_no":      _s(COL_DC),
            "item_code":  _s(COL_ITEM_CODE),
            "item_name":  _s(COL_ITEM_NAME),
            "po_type":    _s(COL_PO_TYPE),
            "quantity":   _f(COL_QTY),
            "unit":       _s(COL_UNIT),
            "rate":       _f(COL_RATE),
            "total":      _f(COL_TOTAL),
        })

    return rows


# ── Email builder ─────────────────────────────────────────────────────────────

def _fmt(n: float) -> str:
    """Format number with commas, no decimals."""
    return f"{int(round(n)):,}"


def _build_email_html(
    recipient_name: str,
    po_groups: list[dict],
    as_on: str,
) -> str:
    """
    po_groups: list of dicts, one per PO:
      { po_no, supplier, date, days_pending, items: [...], total_amount }
    """
    po_blocks = ""
    grand_total = sum(g["total_amount"] for g in po_groups)

    for g in po_groups:
        item_rows = ""
        for it in g["items"]:
            item_rows += f"""
            <tr>
              <td style="padding:5px 8px;border:1px solid #ddd;">{it["mrn_no"]}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;">{it["date"].strftime("%d/%m/%Y")}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;">{it["item_code"]}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;">{it["item_name"]}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;text-align:right;">{_fmt(it["quantity"])} {it["unit"]}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;text-align:right;">{_fmt(it["rate"])}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;text-align:right;font-weight:bold;">
                PKR {_fmt(it["total"])}
              </td>
            </tr>"""

        days_color = "#c0392b" if g["days_pending"] >= 4 else "#e67e22"
        po_blocks += f"""
        <div style="margin-bottom:28px;">
          <table style="width:100%;border-collapse:collapse;margin-bottom:4px;">
            <tr>
              <td style="font-size:13px;">
                <strong>P.O. No.:</strong> {g["po_no"]} &nbsp;|&nbsp;
                <strong>Supplier:</strong> {g["supplier"]} &nbsp;|&nbsp;
                <strong>MRN Date:</strong> {g["date"].strftime("%d/%m/%Y")} &nbsp;|&nbsp;
                <strong style="color:{days_color};">Pending: {g["days_pending"]} day{"s" if g["days_pending"] != 1 else ""}</strong>
              </td>
              <td style="text-align:right;font-size:13px;">
                <strong>PO Total: PKR {_fmt(g["total_amount"])}</strong>
              </td>
            </tr>
          </table>
          <table style="border-collapse:collapse;width:100%;font-size:12px;">
            <thead>
              <tr style="background-color:#1F3166;color:#fff;">
                <th style="padding:6px 8px;border:1px solid #ccc;text-align:left;">MRN No.</th>
                <th style="padding:6px 8px;border:1px solid #ccc;text-align:left;">Date</th>
                <th style="padding:6px 8px;border:1px solid #ccc;text-align:left;">Item Code</th>
                <th style="padding:6px 8px;border:1px solid #ccc;text-align:left;">Item Name</th>
                <th style="padding:6px 8px;border:1px solid #ccc;text-align:right;">Qty</th>
                <th style="padding:6px 8px;border:1px solid #ccc;text-align:right;">Rate</th>
                <th style="padding:6px 8px;border:1px solid #ccc;text-align:right;">Total (PKR)</th>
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
  remain <strong style="color:#c0392b;">Un-Approved</strong> for 3 or more days as on <strong>{as_on}</strong>.
  Kindly review and approve at your earliest.</p>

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


# ── Send helper ───────────────────────────────────────────────────────────────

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


# ── Main entry point ──────────────────────────────────────────────────────────

def send_unapproved_po_alerts():
    """
    Entry point called by APScheduler every Mon/Wed at 3:00 PM PKT.
    Reads the MRN file, finds unapproved POs older than APPROVAL_LAG_DAYS,
    groups by P.O. No., splits by 25 lac threshold, emails accordingly.
    """
    as_on = datetime.now().strftime("%d/%m/%Y")
    today = datetime.now().date()
    cutoff_date = today - timedelta(days=APPROVAL_LAG_DAYS)  # MRN date must be <= this

    logger.info(f"[unapproved_po_alerts] Job started — {as_on} | cutoff date: {cutoff_date}")

    if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
        logger.error("[unapproved_po_alerts] Email credentials not configured. Aborting.")
        return

    filepath = os.path.join(ERP_REPORTS_BASE_PATH, MRN_FILE)
    if not os.path.exists(filepath):
        logger.error(f"[unapproved_po_alerts] File not found: {filepath}")
        return

    # ── Parse ──────────────────────────────────────────────────────────────
    try:
        all_rows = _parse_mrn_file(filepath)
    except Exception as e:
        logger.error(f"[unapproved_po_alerts] Failed to parse MRN file: {e}")
        return

    if not all_rows:
        logger.info("[unapproved_po_alerts] No Un-Approved rows found in file.")
        return

    # ── Filter: only rows where date <= cutoff (2+ days old) ──────────────
    stale_rows = [r for r in all_rows if r["date"] <= cutoff_date]

    if not stale_rows:
        logger.info(f"[unapproved_po_alerts] No unapproved POs older than {APPROVAL_LAG_DAYS} days. Nothing to send.")
        return

    logger.info(f"[unapproved_po_alerts] {len(stale_rows)} stale unapproved line items found across POs.")

    # ── Group by P.O. No. ──────────────────────────────────────────────────
    po_map: dict[str, dict] = {}
    for row in stale_rows:
        key = row["po_no"] or row["mrn_no"]  # fallback to MRN if PO is blank
        if key not in po_map:
            po_map[key] = {
                "po_no":        row["po_no"],
                "supplier":     row["supplier"],
                "date":         row["date"],       # earliest date in PO
                "items":        [],
                "total_amount": 0.0,
            }
        po_map[key]["items"].append(row)
        po_map[key]["total_amount"] += row["total"]
        # Keep earliest date as the PO date
        if row["date"] < po_map[key]["date"]:
            po_map[key]["date"] = row["date"]

    # Compute days pending per PO
    for g in po_map.values():
        g["days_pending"] = (today - g["date"]).days

    # ── Split by threshold ─────────────────────────────────────────────────
    waqas_pos    = [g for g in po_map.values() if g["total_amount"] <  THRESHOLD_PKR]
    director_pos = [g for g in po_map.values() if g["total_amount"] >= THRESHOLD_PKR]

    logger.info(
        f"[unapproved_po_alerts] "
        f"Waqas bucket: {len(waqas_pos)} PO(s) | "
        f"Director bucket: {len(director_pos)} PO(s)"
    )

    # ── Send emails ────────────────────────────────────────────────────────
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