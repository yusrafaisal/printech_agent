"""
jobs/unapproved_po_alerts.py

Scheduled job: every Monday and Wednesday at 3:00 PM PKT (10:00 UTC).

Logic:
  Base: fin_tlog_po_sf_1.xls (PO Log)
    - Source of PO Date (for 3-day cutoff), PO Qty, PO KGS, Bal Qty, App Status
    - Only Un-Approved rows whose PO date <= today - 3 days

  Enriched with: fin_tlog_receipt_sf_nm_1.xls (MRN Listing, Un-Approved only)
    - Joined on (PO No, Item Code)
    - Each PO+Item can have MULTIPLE MRN rows (partial receipts) — all shown

  Email structure: one block per PO No.
    - Each row = one MRN receipt line
    - Columns: Item Code | Item Name | PO Qty | PO KGS | MRN No. | MRN Date | MRN Qty | Bal Qty | Rate | MRN Total
    - PO Qty, PO KGS, Bal Qty repeated from PO log on every MRN row of that item

  Threshold (per PO): sum of (PO Qty × Rate) across all items in PO log
    < 2,500,000 PKR  → WAQAS_RECIPIENTS
    >= 2,500,000 PKR → DIRECTOR_RECIPIENTS

  Fires every Mon/Wed until PO disappears from Un-Approved in PO log.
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
    {"name": "Basit Shakeel", "email": "erp.support@printechpackages.com"},
    {"name": "Yusra Faisal", "email": "yusra.faisal@printechpackages.com"}, # testing
]

DIRECTOR_RECIPIENTS = [
    # {"name": "Director",     "email": "director@printechpackages.com"},     # TODO
    {"name": "Basit Shakeel", "email": "erp.support@printechpackages.com"},
    {"name": "Yusra Faisal", "email": "yusra.faisal@printechpackages.com"}, # testing
]

MRN_FILE          = "fin_tlog_receipt_sf_nm_1.xls"
PO_LOG_FILE       = "fin_tlog_po_sf_1.xls"
THRESHOLD_PKR     = 2_500_000   # 25 lac — based on PO value (PO Qty × Rate)
APPROVAL_LAG_DAYS = 3           # 2-day buffer; fires from day 3 onward


# ── Normalise Excel numeric strings ──────────────────────────────────────────
def _norm(val: str) -> str:
    """'26110001.0' → '26110001',  '002023422.0' → '2023422' won't happen
    because item codes have leading zeros stored as text in Excel.
    We only strip the .0 float suffix where present."""
    if not val:
        return val
    try:
        f = float(val)
        if f == int(f):
            return str(int(f))
    except Exception:
        pass
    return val


# ══════════════════════════════════════════════════════════════════════════════
# PARSER 1 — PO Log  (fin_tlog_po_sf_1.xls)
# ══════════════════════════════════════════════════════════════════════════════
#
# Column layout (0-indexed, confirmed from screenshot):
#   0  Date        1  PO No.      2  Item Code    3  Item Desc
#   4  Sch. Date   5  Days        6  Rate         7  P.O. Qty
#   8  P.O. KGS    9  Unit       10  MRN Qty      11 MRN KGS
#  12  Bal. Qty   13  App Status 14  Remarks
#
# Returns list of dicts — one per Un-Approved item line, PO date <= cutoff.
# Also returns po_value_map: { po_no: sum(po_qty * rate) } for threshold.

def _parse_po_log(filepath: str, cutoff_date):
    df = pd.read_excel(filepath, engine="xlrd", header=None)

    # Find header row
    header_row_idx = None
    for i, row in df.iterrows():
        vals = [str(v).strip().lower() for v in row if pd.notna(v)]
        if "date" in vals and any("app" in v for v in vals):
            header_row_idx = i
            break
    if header_row_idx is None:
        raise ValueError("[po_log] Header row not found")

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
    po_value_map: dict[str, float] = {}   # po_no → sum(po_qty * rate)
    current_po_no   = ""
    current_po_date = None
    current_supplier = ""

    for i, row in df.iterrows():
        if i <= header_row_idx:
            continue

        row_text = " ".join(_sv(row, c) for c in range(min(len(row), 16)))

        # Skip DOC Total rows
        if "doc." in row_text.lower() and "total" in row_text.lower():
            continue

        # Supplier/group header: pattern like "010200030143 - RESIN UNIT"
        # Can appear in col 0 or col 1 depending on the report layout
        # These rows have very few non-empty cells
        nonempty_count = sum(1 for c in range(min(len(row), 16)) if _sv(row, c))
        if nonempty_count <= 2:
            # Check both col 0 and col 1 for the supplier pattern
            for check_col in (0, 1):
                cell_val = _sv(row, check_col)
                if " - " in cell_val:
                    current_supplier = cell_val.split(" - ", 1)[1].strip()
                    break
            continue

        # Update current PO No. when col 1 has a numeric value
        po_val = _norm(_sv(row, 1))
        if po_val and po_val.isdigit():
            current_po_no = po_val
            # Read PO date from col 0
            date_val = row.iloc[0] if len(row) > 0 else None
            if pd.notna(date_val):
                try:
                    if hasattr(date_val, "date"):
                        current_po_date = date_val.date()
                    else:
                        current_po_date = pd.to_datetime(
                            str(date_val), dayfirst=True
                        ).date()
                except Exception:
                    current_po_date = None

        if not current_po_no or current_po_date is None:
            continue

        # Accumulate PO value for ALL POs (for threshold), regardless of cutoff
        item_code_raw = _sv(row, 2)
        item_code = _norm(item_code_raw)
        if item_code:
            po_qty = _fv(row, 7)
            rate   = _fv(row, 6)
            po_value_map[current_po_no] = (
                po_value_map.get(current_po_no, 0.0) + po_qty * rate
            )

        # For stale unapproved rows only
        app_status = _sv(row, 13)
        if "un-approved" not in app_status.lower():
            continue
        if current_po_date > cutoff_date:
            continue
        if not item_code:
            continue

        rows.append({
            "po_no":       current_po_no,
            "po_date":     current_po_date,
            "supplier":    current_supplier,
            "item_code":   item_code,
            "item_desc":   _sv(row, 3),
            "rate":        _fv(row, 6),
            "po_qty":      _fv(row, 7),
            "po_kgs":      _fv(row, 8),
            "unit":        _sv(row, 9),
            "mrn_qty_po":  _fv(row, 10),   # MRN Qty from PO log (for reference)
            "bal_qty":     _fv(row, 12),
        })

    return rows, po_value_map


# ══════════════════════════════════════════════════════════════════════════════
# PARSER 2 — MRN Listing  (fin_tlog_receipt_sf_nm_1.xls)
# ══════════════════════════════════════════════════════════════════════════════
#
# Column layout (0-indexed, confirmed from screenshot):
#   0  Date      1  MRN No.   2  Supplier   3  P.O. No.
#   4  D.C. No.  5  (blank)   6  Item Code  7  Item Named
#   8  PO Type   9  Quantity 10  Unit       11  Rate
#  12  Amount   13  Other    14  NET        15  GST   16  Total
#
# Returns: { (po_no, item_code): [ {mrn_no, mrn_date, mrn_qty, unit, total}, ... ] }
# Multiple MRN rows per (po_no, item_code) are ALL kept.

def _parse_mrn(filepath: str) -> dict[tuple, list]:
    df = pd.read_excel(filepath, engine="xlrd", header=None)

    # Find header row — contains "MRN. No." or "MRN No." and "Supplier"
    header_row_idx = None
    for i, row in df.iterrows():
        vals = [str(v).strip().lower() for v in row if pd.notna(v)]
        if any("mrn" in v for v in vals) and "supplier" in vals:
            header_row_idx = i
            break
    if header_row_idx is None:
        raise ValueError("[mrn] Header row not found")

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

    result: dict[tuple, list] = {}
    in_unapproved    = False
    current_mrn_no   = ""
    current_supplier = ""
    current_date     = None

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

        # Skip junk rows
        if "p.v" in _sv(row, 0).lower():
            continue
        if "document total" in row_text.lower():
            continue
        if "no. of pallets" in row_text.lower():
            continue

        # Date in col 0 → new MRN block
        # Col layout: 0=Date, 1=MRN No., 2=Supplier, 3=PO No., 4=DC No.,
        #             5=blank, 6=Item Code, 7=Item Name, 8=PO Type,
        #             9=Quantity, 10=Unit, 11=Rate, 12=Amount, 13=Other,
        #             14=NET, 15=GST, 16=Total
        date_val = row.iloc[0] if len(row) > 0 else None
        if pd.notna(date_val):
            try:
                if hasattr(date_val, "date"):
                    current_date = date_val.date()
                else:
                    current_date = pd.to_datetime(
                        str(date_val), dayfirst=True
                    ).date()
                current_mrn_no   = _norm(_sv(row, 1))
                current_supplier = _sv(row, 2)   # Supplier in col C (index 2)
            except Exception:
                pass

        if current_date is None:
            continue

        po_no     = _norm(_sv(row, 3))   # P.O. No. in col D (index 3)
        item_code = _norm(_sv(row, 6))   # Item Code in col G (index 6)
        if not po_no or not item_code:
            continue

        key = (po_no, item_code)
        if key not in result:
            result[key] = []

        result[key].append({
            "mrn_no":   current_mrn_no,
            "mrn_date": current_date,
            "mrn_qty":  _fv(row, 9),    # Quantity col J (index 9)
            "unit":     _sv(row, 10),   # Unit col K (index 10)
            "rate":     _fv(row, 11),   # Rate col L (index 11)
            "total":    _fv(row, 16),   # Total col Q (index 16)
        })

    return result


# ══════════════════════════════════════════════════════════════════════════════
# EMAIL BUILDER
# ══════════════════════════════════════════════════════════════════════════════

def _fmt(n) -> str:
    if n is None: return "-"
    try:
        return f"{int(round(float(n))):,}"
    except Exception:
        return "-"

def _fmtf(n) -> str:
    """Format with 2 decimals for quantities."""
    if n is None: return "-"
    try:
        v = float(n)
        return f"{v:,.2f}".rstrip("0").rstrip(".")
    except Exception:
        return "-"


def _build_email_html(recipient_name: str, po_groups: list[dict], as_on: str) -> str:
    """
    po_groups: one dict per PO No.:
      { po_no, supplier, po_date, days_pending, po_value, items }
    items: list of item dicts:
      { item_code, item_desc, po_qty, po_kgs, bal_qty, rate, unit,
        mrn_rows: [{mrn_no, mrn_date, mrn_qty, unit, total}, ...] }

    Styled to match jobs/unapproved_tech_po_alerts.py — compact header card
    with a left navy accent, muted colors, and a horizontally-scrollable
    item table (scrollbar hidden) for mobile readability.
    """
    grand_po_value = sum(g["po_value"] for g in po_groups)
    po_blocks = ""

    for g in po_groups:
        item_rows = ""
        for it in g["items"]:
            first = True
            rs = len(it["mrn_rows"])  # rowspan value — computed outside f-string
            for mrn in it["mrn_rows"]:
                # Item Code, Item Name, PO Qty, PO KGS, Bal Qty only on first MRN row of item
                if first:
                    item_code_cell = f'<td class="cell" rowspan="{rs}">{it["item_code"]}</td>'
                    item_name_cell = f'<td class="cell" rowspan="{rs}">{it["item_desc"]}</td>'
                    po_qty_cell    = f'<td class="cell num" rowspan="{rs}">{_fmtf(it["po_qty"])} {it["unit"]}</td>'
                    po_kgs_cell    = f'<td class="cell num" rowspan="{rs}">{_fmtf(it["po_kgs"])}</td>'
                    bal_qty_cell   = f'<td class="cell num" rowspan="{rs}">{_fmtf(it["bal_qty"])}</td>'
                    first = False
                else:
                    item_code_cell = item_name_cell = po_qty_cell = po_kgs_cell = bal_qty_cell = ""

                item_rows += f"""
                <tr>
                  {item_code_cell}
                  {item_name_cell}
                  {po_qty_cell}
                  {po_kgs_cell}
                  {bal_qty_cell}
                  <td class="cell">{mrn["mrn_no"]}</td>
                  <td class="cell">{mrn["mrn_date"].strftime("%d/%m/%Y")}</td>
                  <td class="cell num">{_fmtf(mrn["mrn_qty"])} {mrn["unit"]}</td>
                  <td class="cell num">{_fmt(mrn["rate"])}</td>
                  <td class="cell num" style="font-weight:bold;">PKR {_fmt(mrn["total"])}</td>
                </tr>"""

        # Column totals for this PO: PO Qty & Bal Qty summed per item (once each,
        # since they're repeated across an item's MRN rows); MRN Qty & MRN Total
        # summed across every MRN receipt line.
        po_qty_total  = sum(it["po_qty"] for it in g["items"])
        bal_qty_total = sum(it["bal_qty"] for it in g["items"])
        mrn_qty_total   = sum(mrn["mrn_qty"] for it in g["items"] for mrn in it["mrn_rows"])
        mrn_amount_total = sum(mrn["total"] for it in g["items"] for mrn in it["mrn_rows"])

        item_rows += f"""
                <tr class="totals-row">
                  <td class="cell" colspan="2">Total</td>
                  <td class="cell num">{_fmtf(po_qty_total)}</td>
                  <td class="cell"></td>
                  <td class="cell num">{_fmtf(bal_qty_total)}</td>
                  <td class="cell"></td>
                  <td class="cell"></td>
                  <td class="cell num">{_fmtf(mrn_qty_total)}</td>
                  <td class="cell"></td>
                  <td class="cell num">PKR {_fmt(mrn_amount_total)}</td>
                </tr>"""

        days_color = "#9a5b00" if g["days_pending"] >= 5 else "#8a6d00"

        po_blocks += f"""
        <div class="po-block">
          <table width="100%" cellpadding="0" cellspacing="0" class="po-header">
            <tr>
              <td class="po-header-cell">
                <table width="100%" cellpadding="0" cellspacing="0">
                  <tr>
                    <td class="po-no">P.O. No. {g["po_no"]}</td>
                    <td class="po-amount-cell">PKR {_fmt(g["po_value"])}</td>
                  </tr>
                </table>
                <div class="po-meta">
                  <span class="supplier">{g["supplier"] or "-"}</span>
                  <span class="dot">&bull;</span>
                  <span>{g["po_date"].strftime("%d/%m/%Y")}</span>
                  <span class="dot">&bull;</span>
                  <span style="color:{days_color};font-weight:600;">Pending {g["days_pending"]}d</span>
                </div>
              </td>
            </tr>
          </table>
          <div class="table-scroll">
            <table class="item-table" cellpadding="0" cellspacing="0">
              <thead>
                <tr>
                  <th>Item Code</th>
                  <th>Item Name</th>
                  <th>PO Qty</th>
                  <th>PO KGS</th>
                  <th>Bal. Qty</th>
                  <th>MRN No.</th>
                  <th>MRN Date</th>
                  <th>MRN Qty</th>
                  <th>Rate</th>
                  <th>MRN Total (PKR)</th>
                </tr>
              </thead>
              <tbody>{item_rows}
              </tbody>
            </table>
          </div>
        </div>"""

    return f"""
<html>
<head>
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <style>
    body {{ font-family: -apple-system, Segoe UI, Arial, Helvetica, sans-serif; font-size: 14px; color: #2b2f3a; line-height: 1.6; margin: 0; padding: 0; background-color: #eef0f3; }}
    .container {{ max-width: 720px; margin: 0 auto; background-color: #ffffff; padding: 22px; }}
    .po-block {{ margin-bottom: 22px; border: 1px solid #dfe2e8; border-radius: 6px; overflow: hidden; }}
    .po-header {{ background-color: #f7f8fa; border-bottom: 1px solid #dfe2e8; border-left: 4px solid #2c3e6e; }}
    .po-header-cell {{ padding: 10px 14px; }}
    .po-no {{ font-size: 15px; font-weight: 700; color: #1a1f33; }}
    .po-amount-cell {{ text-align: right; font-size: 15px; font-weight: 700; color: #1a1f33; }}
    .po-meta {{ font-size: 12.5px; color: #6b7280; margin-top: 4px; }}
    .po-meta .dot {{ margin: 0 6px; color: #c3c7d0; }}
    .po-meta .supplier {{ font-weight: 700; color: #2b2f3a; }}
    tr.totals-row td {{ border-top: 2px solid #2c3e6e; background-color: #f1f2f5; font-weight: 700; }}
    .table-scroll {{ overflow-x: auto; -webkit-overflow-scrolling: touch; scrollbar-width: none; -ms-overflow-style: none; }}
    .table-scroll::-webkit-scrollbar {{ display: none; height: 0; }}
    table.item-table {{ border-collapse: collapse; width: 100%; min-width: 780px; font-size: 13px; }}
    table.item-table thead tr {{ background-color: #f1f2f5; }}
    table.item-table th {{ padding: 9px 10px; text-align: left; color: #44485a; font-weight: 600; border-bottom: 1px solid #dfe2e8; white-space: nowrap; }}
    table.item-table tbody tr:nth-child(odd) {{ background-color: #fafafb; }}
    table.item-table td.cell {{ padding: 9px 10px; border-bottom: 1px solid #edeef1; white-space: nowrap; color: #2b2f3a; }}
    table.item-table td.num {{ text-align: right; }}
    .grand-total {{ border-top: 2px solid #2c3e6e; padding-top: 10px; margin-top: 6px; font-size: 15px; font-weight: 700; text-align: right; color: #1a1f33; }}
    .footer-note {{ font-size: 11.5px; color: #9aa0ab; }}
    @media only screen and (max-width: 600px) {{
      .container {{ padding: 14px; }}
      .po-header-cell {{ padding: 10px 12px; }}
      .po-no, .po-amount-cell {{ font-size: 13.5px; }}
      table.item-table {{ font-size: 12px; min-width: 720px; }}
      table.item-table th, table.item-table td.cell {{ padding: 8px; }}
    }}
  </style>
</head>
<body>
  <div class="container">
    <p>Dear <strong>{recipient_name}</strong>,</p>

    <p>The following <strong>{len(po_groups)} Purchase Order{"s" if len(po_groups) != 1 else ""}</strong>
    remain <strong style="color:#8a1f1f;">Un-Approved</strong> for 3 or more days as on
    <strong>{as_on}</strong>. Kindly review and approve at your earliest.</p>

    {po_blocks}

    <div class="grand-total">Grand Total PO Value: PKR {_fmt(grand_po_value)}</div>

    <br>
    <p>Regards,<br><strong>PTP</strong></p>
    <p class="footer-note">This is an automated alert generated by PTP AI. Please do not reply to this email.</p>
  </div>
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

    1. Parse PO log → stale Un-Approved items (PO date >= 3 days ago)
                   → po_value_map {po_no: PO Qty × Rate} for threshold
    2. Parse MRN listing → {(po_no, item_code): [mrn_rows...]}
    3. Build po_groups: one per PO, items with all their MRN receipts attached
    4. Split on po_value < 25 lac → Waqas, >= 25 lac → Director
    """
    as_on  = datetime.now().strftime("%d/%m/%Y")
    today  = datetime.now().date()
    cutoff = today - timedelta(days=APPROVAL_LAG_DAYS)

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

    # ── 1. PO Log ─────────────────────────────────────────────────────────
    try:
        po_rows, po_value_map = _parse_po_log(po_log_path, cutoff)
    except Exception as e:
        logger.error(f"[unapproved_po_alerts] Failed to parse PO log: {e}")
        return

    if not po_rows:
        logger.info("[unapproved_po_alerts] No stale unapproved PO lines. Nothing to send.")
        return

    logger.info(f"[unapproved_po_alerts] {len(po_rows)} stale unapproved item line(s) from PO log.")

    # ── 2. MRN Listing ────────────────────────────────────────────────────
    try:
        mrn_lookup = _parse_mrn(mrn_path)
    except Exception as e:
        logger.warning(f"[unapproved_po_alerts] Failed to parse MRN file (MRN columns will be empty): {e}")
        mrn_lookup = {}

    logger.info(f"[unapproved_po_alerts] MRN lookup: {len(mrn_lookup)} (PO, item) keys.")

    # ── 3. Build PO groups ────────────────────────────────────────────────
    po_map: dict[str, dict] = {}

    for row in po_rows:
        pno = row["po_no"]
        if pno not in po_map:
            po_map[pno] = {
                "po_no":       pno,
                "supplier":    row["supplier"],
                "po_date":     row["po_date"],
                "po_value":    po_value_map.get(pno, 0.0),
                "items":       [],
            }
        # Keep earliest date, prefer non-empty supplier
        if row["po_date"] < po_map[pno]["po_date"]:
            po_map[pno]["po_date"] = row["po_date"]
        if not po_map[pno]["supplier"] and row["supplier"]:
            po_map[pno]["supplier"] = row["supplier"]

        key = (pno, row["item_code"])
        mrn_rows = mrn_lookup.get(key, [])

        # If no MRN rows yet for this item, show a placeholder so the item still appears
        if not mrn_rows:
            mrn_rows = [{
                "mrn_no":   "-",
                "mrn_date": row["po_date"],
                "mrn_qty":  0.0,
                "unit":     row["unit"],
                "rate":     row["rate"],
                "total":    0.0,
            }]

        po_map[pno]["items"].append({
            "item_code": row["item_code"],
            "item_desc": row["item_desc"],
            "po_qty":    row["po_qty"],
            "po_kgs":    row["po_kgs"],
            "bal_qty":   row["bal_qty"],
            "unit":      row["unit"],
            "rate":      row["rate"],
            "mrn_rows":  mrn_rows,
        })

    for g in po_map.values():
        g["days_pending"] = (today - g["po_date"]).days

    logger.info(f"[unapproved_po_alerts] {len(po_map)} unique PO(s) to alert on.")

    # ── 3b. Drop POs with rate 0 (per manager's request — not shown in email) ──
    zero_rate_pos = [pno for pno, g in po_map.items() if g["po_value"] == 0]
    for pno in zero_rate_pos:
        del po_map[pno]

    if zero_rate_pos:
        logger.info(
            f"[unapproved_po_alerts] Excluded {len(zero_rate_pos)} PO(s) with rate 0: "
            f"{', '.join(sorted(zero_rate_pos))}"
        )

    if not po_map:
        logger.info("[unapproved_po_alerts] All stale unapproved POs had rate 0. Nothing to send.")
        return

    # ── 4. Split by threshold (PO value) ─────────────────────────────────
    waqas_pos    = [g for g in po_map.values() if g["po_value"] <  THRESHOLD_PKR]
    director_pos = [g for g in po_map.values() if g["po_value"] >= THRESHOLD_PKR]

    logger.info(
        f"[unapproved_po_alerts] "
        f"Waqas bucket: {len(waqas_pos)} | Director bucket: {len(director_pos)}"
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