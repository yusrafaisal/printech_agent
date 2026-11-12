"""
jobs/unapproved_po_alerts.py

Scheduled job: every Monday and Wednesday at 3:00 PM PKT (10:00 UTC).

Base: fin_tlog_receipt_sf_nm_1.xls (MRN Listing, Un-Approved section)
  - MRN date used for 3-day cutoff rule
  - Columns: Date, MRN No., Supplier, PO No., DC No., Item Code, Item Name,
             PO Type, Quantity, Unit, Rate, Amount, Other, NET, GST, Total

Enriched with: fin_tlog_po_sf_1.xls (Purchase Order Log)
  - Joined on PO No. + Item Code
  - Adds: PO Qty, PO KGS, Bal. Qty

Threshold split on Total Amount per PO No. (summed from MRN Total column):
  < 2,500,000 PKR  (< 25 lac)  → WAQAS_RECIPIENTS
  >= 2,500,000 PKR (>= 25 lac) → DIRECTOR_RECIPIENTS

Fires every Mon/Wed until PO disappears from the Un-Approved section.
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
WAQAS_RECIPIENTS = [
    # {"name": "Waqas",        "email": "waqas@printechpackages.com"},        # TODO
    {"name": "Yusra Faisal", "email": "yusra.faisal@printechpackages.com"}, # testing
]

DIRECTOR_RECIPIENTS = [
    # {"name": "Director",     "email": "director@printechpackages.com"},     # TODO
    {"name": "Yusra Faisal", "email": "yusra.faisal@printechpackages.com"}, # testing
]

MRN_FILE     = "fin_tlog_receipt_sf_nm_1.xls"
PO_LOG_FILE  = "fin_tlog_po_sf_1.xls"

THRESHOLD_PKR     = 2_500_000  # 25 lac
APPROVAL_LAG_DAYS = 3          # 2-day buffer; fires from day 3 onward


# ══════════════════════════════════════════════════════════════════════════════
# PARSER 1 — MRN Listing  (base file)
# ══════════════════════════════════════════════════════════════════════════════
#
# Fixed column positions (0-indexed) from screenshot of receipt file:
#   Col 0  = Date          (blank on P.V. rows)
#   Col 1  = MRN No.       (blank on P.V. rows)
#   Col 2  = (blank/merge)
#   Col 3  = Supplier
#   Col 4  = P.O. No.
#   Col 5  = D.C. No.
#   Col 6  = Item Code
#   Col 7  = Item Named
#   Col 8  = PO Type
#   Col 9  = Quantity
#   Col 10 = Unit
#   Col 11 = Rate
#   Col 12 = Amount
#   Col 13 = Other Amount
#   Col 14 = NET Amount
#   Col 15 = GST Amount
#   Col 16 = Total Amount   ← threshold source

def _parse_mrn(filepath: str, cutoff_date) -> list[dict]:
    """
    Returns one dict per Un-Approved MRN line where MRN date <= cutoff_date.
    Skips P.V. No. rows, Document Total rows, store-header rows.
    """
    df = pd.read_excel(filepath, engine="xlrd", header=None)

    # Find header row: has "Supplier" and "P.O. No." in it
    header_row_idx = None
    for i, row in df.iterrows():
        vals = [str(v).strip().lower() for v in row if pd.notna(v)]
        if "supplier" in vals and any("p.o" in v for v in vals):
            header_row_idx = i
            break
    if header_row_idx is None:
        raise ValueError("[mrn] Could not find header row")

    def _sv(row, col):
        try:
            v = row.iloc[col]
            return "" if pd.isna(v) else str(v).strip()
        except Exception:
            return ""

    def _fv(row, col):
        try:
            v = row.iloc[col]
            if pd.isna(v): return 0.0
            return float(str(v).replace(",", ""))
        except Exception:
            return 0.0

    rows = []
    in_unapproved = False
    current_mrn_no   = ""
    current_supplier = ""
    current_date     = None

    for i, row in df.iterrows():
        if i <= header_row_idx:
            continue

        row_vals = [_sv(row, c) for c in range(min(len(row), 22))]
        row_text = " ".join(row_vals)

        # ── Section detection ─────────────────────────────────────────────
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

        # ── Skip junk rows ────────────────────────────────────────────────
        if "p.v" in _sv(row, 0).lower():
            continue
        if "document total" in row_text.lower():
            continue
        if "no. of pallets" in row_text.lower():
            continue

        # ── Date: col 0 ───────────────────────────────────────────────────
        date_val = row.iloc[0] if len(row) > 0 else None
        if pd.notna(date_val):
            try:
                if hasattr(date_val, "date"):
                    current_date = date_val.date()
                else:
                    current_date = pd.to_datetime(str(date_val), dayfirst=True).date()
                raw_mrn = _sv(row, 1)
                try:
                    current_mrn_no = str(int(float(raw_mrn))) if raw_mrn else ""
                except Exception:
                    current_mrn_no = raw_mrn
                current_supplier = _sv(row, 3)
            except Exception:
                pass  # not a date cell, carry forward

        if current_date is None:
            continue

        # Apply 3-day cutoff on MRN date
        if current_date > cutoff_date:
            continue

        # Must have PO No. and Item Code — normalise Excel float strings
        raw_po   = _sv(row, 4)
        raw_item = _sv(row, 6)
        try:
            po_no = str(int(float(raw_po))) if raw_po else ""
        except Exception:
            po_no = raw_po
        try:
            item_code = str(int(float(raw_item))) if raw_item else ""
        except Exception:
            item_code = raw_item
        if not po_no or not item_code:
            continue

        rows.append({
            "mrn_date":   current_date,
            "mrn_no":     current_mrn_no,
            "supplier":   current_supplier,
            "po_no":      po_no,
            "dc_no":      _sv(row, 5),
            "item_code":  item_code,
            "item_name":  _sv(row, 7),
            "quantity":   _fv(row, 9),
            "unit":       _sv(row, 10),
            "rate":       _fv(row, 11),
            "total":      _fv(row, 16),
            # enrichment placeholders
            "po_qty":     None,
            "po_kgs":     None,
            "bal_qty":    None,
        })

    return rows


# ══════════════════════════════════════════════════════════════════════════════
# PARSER 2 — PO Log  (enrichment source)
# ══════════════════════════════════════════════════════════════════════════════
#
# Fixed column positions (0-indexed) from screenshot of PO log:
#   Col 0  = Date
#   Col 1  = PO. No.
#   Col 2  = Item Code
#   Col 3  = Item Description
#   Col 6  = Rate
#   Col 7  = P.O. Qty
#   Col 8  = P.O. KGS
#   Col 9  = Unit
#   Col 10 = MRN. Qty.
#   Col 11 = MRN. KGS
#   Col 12 = Bal. Qty.
#   Col 13 = App. Status

def _parse_po_log_lookup(filepath: str) -> dict[tuple, dict]:
    """
    Returns { (po_no, item_code): { po_qty, po_kgs, bal_qty } }
    for ALL rows (approved + unapproved) so we can enrich the MRN base.
    """
    df = pd.read_excel(filepath, engine="xlrd", header=None)

    # Find header row
    header_row_idx = None
    for i, row in df.iterrows():
        vals = [str(v).strip().lower() for v in row if pd.notna(v)]
        if "date" in vals and any("app" in v for v in vals):
            header_row_idx = i
            break
    if header_row_idx is None:
        raise ValueError("[po_log] Could not find header row")

    def _sv(row, col):
        try:
            v = row.iloc[col]
            return "" if pd.isna(v) else str(v).strip()
        except Exception:
            return ""

    def _fv(row, col):
        try:
            v = row.iloc[col]
            if pd.isna(v): return 0.0
            return float(str(v).replace(",", ""))
        except Exception:
            return 0.0

    lookup: dict[tuple, dict] = {}
    current_po_no = ""

    for i, row in df.iterrows():
        if i <= header_row_idx:
            continue

        row_text = " ".join(_sv(row, c) for c in range(min(len(row), 16)))

        # Skip totals
        if "doc." in row_text.lower() and "total" in row_text.lower():
            continue

        # Track current PO No. from col 1 when it appears
        # Excel stores numbers as floats so "26110001" comes in as "26110001.0"
        po_val = _sv(row, 1)
        if po_val:
            # Normalise: strip trailing .0 so "26110001.0" → "26110001"
            try:
                po_val_norm = str(int(float(po_val)))
            except Exception:
                po_val_norm = po_val
            # Only update if it looks like a PO number (all digits)
            if po_val_norm.isdigit():
                current_po_no = po_val_norm

        # Normalise item code the same way
        raw_item = _sv(row, 2)
        try:
            item_code = str(int(float(raw_item))) if raw_item else ""
        except Exception:
            item_code = raw_item

        if not item_code or not current_po_no:
            continue

        key = (current_po_no, item_code)
        # First occurrence wins (should be unique)
        if key not in lookup:
            lookup[key] = {
                "po_qty": _fv(row, 7),
                "po_kgs": _fv(row, 8),
                "bal_qty": _fv(row, 12),
            }

    return lookup


# ══════════════════════════════════════════════════════════════════════════════
# EMAIL BUILDER
# ══════════════════════════════════════════════════════════════════════════════

def _fmt(n) -> str:
    if n is None:
        return "—"
    try:
        return f"{int(round(float(n))):,}"
    except Exception:
        return "—"


def _build_email_html(recipient_name: str, po_groups: list[dict], as_on: str) -> str:
    """
    po_groups: one dict per PO No.:
      { po_no, supplier, earliest_date, days_pending, total_amount, items:[...] }
    Each item is a raw MRN row dict (with po_qty/po_kgs/bal_qty enriched).
    """
    grand_total = sum(g["total_amount"] for g in po_groups)
    po_blocks = ""

    for g in po_groups:
        item_rows = ""
        for it in g["items"]:
            item_rows += f"""
            <tr>
              <td style="padding:5px 8px;border:1px solid #ddd;">{it["mrn_no"]}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;">{it["mrn_date"].strftime("%d/%m/%Y")}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;">{it["dc_no"] or "—"}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;">{it["item_code"]}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;">{it["item_name"]}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;text-align:right;">{_fmt(it["quantity"])} {it["unit"]}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;text-align:right;">{_fmt(it["po_qty"])}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;text-align:right;">{_fmt(it["po_kgs"])}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;text-align:right;">{_fmt(it["bal_qty"])}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;text-align:right;">{_fmt(it["rate"])}</td>
              <td style="padding:5px 8px;border:1px solid #ddd;text-align:right;font-weight:bold;">PKR {_fmt(it["total"])}</td>
            </tr>"""

        days_color = "#c0392b" if g["days_pending"] >= 5 else "#e67e22"

        po_blocks += f"""
        <div style="margin-bottom:28px;">
          <table style="width:100%;border-collapse:collapse;margin-bottom:6px;">
            <tr>
              <td style="font-size:13px;">
                <strong>P.O. No.:</strong> {g["po_no"]} &nbsp;|&nbsp;
                <strong>Supplier:</strong> {g["supplier"] or "—"} &nbsp;|&nbsp;
                <strong>MRN Date:</strong> {g["earliest_date"].strftime("%d/%m/%Y")} &nbsp;|&nbsp;
                <strong style="color:{days_color};">
                  Pending: {g["days_pending"]} day{"s" if g["days_pending"] != 1 else ""}
                </strong>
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
                <th style="padding:6px 8px;border:1px solid #ccc;text-align:left;">DC No.</th>
                <th style="padding:6px 8px;border:1px solid #ccc;text-align:left;">Item Code</th>
                <th style="padding:6px 8px;border:1px solid #ccc;text-align:left;">Item Name</th>
                <th style="padding:6px 8px;border:1px solid #ccc;text-align:right;">MRN Qty</th>
                <th style="padding:6px 8px;border:1px solid #ccc;text-align:right;">PO Qty</th>
                <th style="padding:6px 8px;border:1px solid #ccc;text-align:right;">PO KGS</th>
                <th style="padding:6px 8px;border:1px solid #ccc;text-align:right;">Bal. Qty</th>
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

    1. Parse MRN listing → stale Un-Approved lines (MRN date >= 3 days ago)
    2. Parse PO log → lookup { (po_no, item_code): {po_qty, po_kgs, bal_qty} }
    3. Enrich MRN rows with PO columns
    4. Group by PO No., sum Total from MRN for threshold
    5. Split < 25 lac → Waqas, >= 25 lac → Director
    """
    as_on  = datetime.now().strftime("%d/%m/%Y")
    today  = datetime.now().date()
    cutoff = today - timedelta(days=APPROVAL_LAG_DAYS)

    logger.info(f"[unapproved_po_alerts] Job started — {as_on} | cutoff: {cutoff}")

    if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
        logger.error("[unapproved_po_alerts] Email credentials not configured. Aborting.")
        return

    mrn_path    = os.path.join(ERP_REPORTS_BASE_PATH, MRN_FILE)
    po_log_path = os.path.join(ERP_REPORTS_BASE_PATH, PO_LOG_FILE)

    for label, path in [("MRN file", mrn_path), ("PO Log", po_log_path)]:
        if not os.path.exists(path):
            logger.error(f"[unapproved_po_alerts] {label} not found: {path}")
            return

    # ── 1. Parse MRN base ─────────────────────────────────────────────────
    try:
        mrn_rows = _parse_mrn(mrn_path, cutoff)
    except Exception as e:
        logger.error(f"[unapproved_po_alerts] Failed to parse MRN file: {e}")
        return

    if not mrn_rows:
        logger.info("[unapproved_po_alerts] No stale unapproved MRN rows found. Nothing to send.")
        return

    logger.info(f"[unapproved_po_alerts] {len(mrn_rows)} stale MRN line(s) found.")

    # ── 2. Parse PO log for enrichment ───────────────────────────────────
    try:
        po_lookup = _parse_po_log_lookup(po_log_path)
    except Exception as e:
        logger.warning(f"[unapproved_po_alerts] Failed to parse PO log (PO Qty/KGS/Bal will be —): {e}")
        po_lookup = {}

    logger.info(f"[unapproved_po_alerts] PO log lookup loaded: {len(po_lookup)} (PO, item) keys.")

    # ── 3. Enrich MRN rows ────────────────────────────────────────────────
    for row in mrn_rows:
        key = (row["po_no"], row["item_code"])
        enrich = po_lookup.get(key, {})
        row["po_qty"]  = enrich.get("po_qty")
        row["po_kgs"]  = enrich.get("po_kgs")
        row["bal_qty"] = enrich.get("bal_qty")

    # ── 4. Group by PO No. ────────────────────────────────────────────────
    po_map: dict[str, dict] = {}
    for row in mrn_rows:
        key = row["po_no"]
        if key not in po_map:
            po_map[key] = {
                "po_no":        key,
                "supplier":     row["supplier"],
                "earliest_date": row["mrn_date"],
                "total_amount": 0.0,
                "items":        [],
            }
        po_map[key]["items"].append(row)
        po_map[key]["total_amount"] += row["total"]
        if row["mrn_date"] < po_map[key]["earliest_date"]:
            po_map[key]["earliest_date"] = row["mrn_date"]
        if not po_map[key]["supplier"] and row["supplier"]:
            po_map[key]["supplier"] = row["supplier"]

    for g in po_map.values():
        g["days_pending"] = (today - g["earliest_date"]).days

    logger.info(f"[unapproved_po_alerts] {len(po_map)} unique PO(s) to alert on.")

    # ── 5. Split and send ─────────────────────────────────────────────────
    waqas_pos    = [g for g in po_map.values() if g["total_amount"] <  THRESHOLD_PKR]
    director_pos = [g for g in po_map.values() if g["total_amount"] >= THRESHOLD_PKR]

    logger.info(
        f"[unapproved_po_alerts] "
        f"Waqas bucket: {len(waqas_pos)} PO(s) | "
        f"Director bucket: {len(director_pos)} PO(s)"
    )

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