"""
jobs/unapproved_tech_po_alerts.py

Scheduled job: every Monday and Wednesday at 3:00 PM PKT (10:00 UTC).

Reads fin_tlog_po_sf_tech.xls from the ERP network drive.
Finds all unapproved POs (ApprovedBy column is blank) where PO date <= today - 3 days.
Routes by Cost Center + Amount to the appropriate recipients.

Routing rules:
  PT-1  (01-PT-1):
    Amount <= 50,000              → Muhammad, Irshad
    50,001 <= Amount <= 200,000   → Rafay, Irshad
    Amount > 200,000              → Directors

  PT-2  (02-PT-2):
    Amount <= 50,000              → Arsalan, Irshad
    50,001 <= Amount <= 200,000   → Ali Raghib, Irshad
    Amount > 200,000              → Directors

  PT-3  (03-PT-3):
    Amount <= 50,000              → Tabish
    50,001 <= Amount <= 200,000   → Annus, Asad
    Amount > 200,000              → Directors

  Shared Services / Power House (05-PWH, 06-SHARED SERVICES-TECH):
    Amount <= 200,000             → Irshad
    Amount > 200,000              → Directors

  Shared Services - Admin (08-SHARED SERVICES-ADMIN):
    All amounts                   → Naveed

  IT (07-I.T.):
    Amount <= 100,000             → Waqas Ali
    Amount > 100,000              → Directors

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
TESTING = [
    {"name": "Yusra Faisal", "email": "yusra.faisal@printechpackages.com"},
    # {"name": "Basit Shakeel", "email": "erp.support@printechpackages.com"},
]

MUHAMMAD  = {"name": "Muhammad Bin Sharif", "email": "bin.shareef@printechpackages.com"}
IRSHAD    = {"name": "Irshad Hasan",    "email": "irshad.hasan@printechpackages.com"}
RAFAY     = {"name": "Abdul Rafay",     "email": "rafay@printechpackages.com"}
ARSALAN   = {"name": "Arsalan Malik",   "email": "arsalan.malik@printechpackages.com"}
ALI_RAGHIB= {"name": "Ali Raghib",      "email": "ali.raza@printechpackages.com"}
TABISH    = {"name": "Tabish Aazmi",    "email": "tabish.aazmi@printechpackages.com"}
ANNUS     = {"name": "M. Annus",        "email": "m.annus@printechpackages.com"}
ASAD_S    = {"name": "Asad Sultan",     "email": "m.asadsultan@printechpackages.com"}
WAQAS     = {"name": "Syed Waqas Ali",  "email": "Waqasali@printechpackages.com"}
NAVEED    = {"name": "Naveed Shakeel",     "email": "naveedshakeel@printechpackages.com"}
# DIRECTORS = [{"name": "Anas Habib",     "email": "anas.habib@printechpackages.com"}]

# Cost center prefix → unit key
COST_CENTER_MAP = {
    "01-PT-1":                   "PT1",
    "02-PT-2":                   "PT2",
    "03-PT-3":                   "PT3",
    "05-PWH":                    "SHARED",
    "06-SHARED SERVICES-TECH":   "SHARED",
    "08-SHARED SERVICES-ADMIN":  "ADMIN",
    "07-I.T.":                   "IT",
}

TECH_PO_FILE      = "fin_tlog_po_sf_tech.xls"
APPROVAL_LAG_DAYS = 3   # 2-day buffer; fires from day 3 onward


# ── Routing logic ─────────────────────────────────────────────────────────────

TEST_MODE = False  # set to False to send to real recipients


def _get_recipients(unit: str, amount: float) -> list[dict]:
    """Return list of recipient dicts based on unit and amount."""
    if TEST_MODE:
        return TESTING

    if unit == "PT1":
        if amount <= 50_000:
            return [MUHAMMAD, IRSHAD] + TESTING
        elif amount <= 200_000:
            return [RAFAY, IRSHAD] + TESTING
        else:
            return DIRECTORS + TESTING

    elif unit == "PT2":
        if amount <= 50_000:
            return [ARSALAN, IRSHAD] + TESTING
        elif amount <= 200_000:
            return [ALI_RAGHIB, IRSHAD] + TESTING
        else:
            return DIRECTORS + TESTING

    elif unit == "PT3":
        if amount <= 50_000:
            return [TABISH] + TESTING
        elif amount <= 200_000:
            return [ANNUS, ASAD_S] + TESTING
        else:
            return DIRECTORS + TESTING

    elif unit == "SHARED":
        if amount <= 200_000:
            return [IRSHAD] + TESTING
        else:
            return DIRECTORS + TESTING

    elif unit == "ADMIN":
        return [NAVEED] + TESTING

    elif unit == "IT":
        if amount <= 100_000:
            return [WAQAS] + TESTING
        else:
            return DIRECTORS + TESTING

    return TESTING  # fallback


# ── Normalise Excel numeric strings ──────────────────────────────────────────

def _norm(val: str) -> str:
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
# PARSER — Tech PO Log  (fin_tlog_po_sf_tech.xls)
# ══════════════════════════════════════════════════════════════════════════════
#
# Column layout (0-indexed, confirmed from screenshot):
#   0  Date           1  PO No.         2  Item Code      3  Item Description
#   4  (blank)        5  P.O. Qty       6  Unit           7  MRN Qty
#   8  Bal. Qty       9  Rate          10  Amount         11  Sales Tax
#  12  ApprovedBy    13  Cost Center   14  Code(supplier) 15  Supplier
#  16  Nature        17  Item_Type     18  Code           19  Machine
#  20  Fixed Type
#
# Unapproved = ApprovedBy (col 12) is blank
# Supplier group header rows: "XXXXXXXX - Supplier Name" in col 0, sparse row

def _parse_tech_po_log(filepath: str, cutoff_date) -> list[dict]:
    """
    Returns list of dicts, one per unapproved item line where PO date <= cutoff.
    """
    df = pd.read_excel(filepath, engine="xlrd", header=None)

    # Find header row: contains "Date" and "ApprovedBy"
    header_row_idx = None
    for i, row in df.iterrows():
        vals = [str(v).strip().lower() for v in row if pd.notna(v)]
        if "date" in vals and any("approved" in v for v in vals):
            header_row_idx = i
            break
    if header_row_idx is None:
        raise ValueError("[tech_po] Header row not found")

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
    current_supplier = ""
    current_po_no    = ""
    current_po_date  = None

    for i, row in df.iterrows():
        if i <= header_row_idx:
            continue

        row_text = " ".join(_sv(row, c) for c in range(min(len(row), 21)))

        # Skip total rows
        if "doc." in row_text.lower() and "total" in row_text.lower():
            continue
        if "supplier" in row_text.lower() and "total" in row_text.lower():
            continue

        # Detect supplier group header: sparse row with "CODE - NAME" in col 0
        nonempty_cols = [c for c in range(min(len(row), 21)) if _sv(row, c)]
        if len(nonempty_cols) <= 2:
            cell_a = _sv(row, 0)
            if " - " in cell_a:
                current_supplier = cell_a.split(" - ", 1)[1].strip()
            continue

        # Update PO No. and date when col 1 has a numeric PO number
        po_val = _norm(_sv(row, 1))
        if po_val and po_val.isdigit():
            current_po_no = po_val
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

        # Apply cutoff
        if current_po_date > cutoff_date:
            continue

        # Must have item code
        item_code = _norm(_sv(row, 2))
        if not item_code:
            continue

        # Unapproved = ApprovedBy (col 12) is blank
        approved_by = _sv(row, 12)
        if approved_by:
            continue

        # Identify unit from Cost Center (col 13)
        cost_center = _sv(row, 13)
        unit = None
        for prefix, unit_key in COST_CENTER_MAP.items():
            if cost_center.upper().startswith(prefix.upper()):
                unit = unit_key
                break
        if unit is None:
            logger.warning(
                f"[tech_po] Unknown cost center '{cost_center}' "
                f"for PO {current_po_no} — skipping"
            )
            continue

        rows.append({
            "po_no":       current_po_no,
            "po_date":     current_po_date,
            "supplier":    current_supplier or _sv(row, 15),
            "cost_center": cost_center,
            "unit":        unit,
            "item_code":   item_code,
            "item_desc":   _sv(row, 3),
            "po_qty":      _fv(row, 5),
            "uom":         _sv(row, 6),
            "mrn_qty":     _fv(row, 7),
            "bal_qty":     _fv(row, 8),
            "rate":        _fv(row, 9),
            "amount":      _fv(row, 10),
            "nature":      _sv(row, 16),
            "item_type":   _sv(row, 17),
            "machine":     _sv(row, 19),
        })

    return rows


# ══════════════════════════════════════════════════════════════════════════════
# EMAIL BUILDER
# ══════════════════════════════════════════════════════════════════════════════

def _fmt(n) -> str:
    if n is None: return "-"
    try: return f"{int(round(float(n))):,}"
    except Exception: return "-"

def _fmtf(n) -> str:
    if n is None: return "-"
    try:
        v = float(n)
        s = f"{v:,.2f}".rstrip("0").rstrip(".")
        return s
    except Exception: return "-"

UNIT_LABELS = {
    "PT1":    "PT-1 (Plant 1)",
    "PT2":    "PT-2 (Plant 2)",
    "PT3":    "PT-3 (Plant 3)",
    "SHARED": "Shared Services / Power House",
    "ADMIN":  "Shared Services - Admin",
    "IT":     "I.T. Purchases",
}


def _build_email_html(
    recipient_name: str,
    po_groups: list[dict],
    unit: str,
    tier_label: str,
    as_on: str,
) -> str:
    """
    po_groups: one dict per PO No.:
      { po_no, supplier, po_date, days_pending, total_amount, items:[...] }

    Mobile-responsive: each item renders as a stacked "card" of label/value
    rows instead of a wide table, so it reads fine on the Outlook phone app
    where wide tables force horizontal scrolling. Uses fluid widths (no
    fixed px table widths) and larger tap-friendly spacing.
    """
    grand_total = sum(g["total_amount"] for g in po_groups)
    unit_label  = UNIT_LABELS.get(unit, unit)
    po_blocks   = ""

    for g in po_groups:
        item_rows = ""
        for it in g["items"]:
            # MRN Total = MRN Qty × Rate (the "Amount" column from the ERP file
            # is the PO total — PO Qty × Rate — not an MRN figure, so it's not used here).
            mrn_total = it["mrn_qty"] * it["rate"]
            item_rows += f"""
            <tr>
              <td class="cell">{it["item_code"]}</td>
              <td class="cell">{it["item_desc"]}</td>
              <td class="cell">{it["cost_center"]}</td>
              <td class="cell">{it["item_type"] or "-"}</td>
              <td class="cell">{it["machine"] or "-"}</td>
              <td class="cell num">{_fmtf(it["po_qty"])} {it["uom"]}</td>
              <td class="cell num">{_fmtf(it["mrn_qty"])}</td>
              <td class="cell num">{_fmtf(it["bal_qty"])}</td>
              <td class="cell num">{_fmt(it["rate"])}</td>
              <td class="cell num" style="font-weight:bold;">PKR {_fmt(mrn_total)}</td>
              <td class="cell">{it["nature"] or "-"}</td>
            </tr>"""

        # Column totals for this PO.
        po_qty_total  = sum(it["po_qty"] for it in g["items"])
        mrn_qty_total = sum(it["mrn_qty"] for it in g["items"])
        bal_qty_total = sum(it["bal_qty"] for it in g["items"])
        mrn_total_total = sum(it["mrn_qty"] * it["rate"] for it in g["items"])

        item_rows += f"""
            <tr class="totals-row">
              <td class="cell" colspan="2">Total</td>
              <td class="cell"></td>
              <td class="cell"></td>
              <td class="cell"></td>
              <td class="cell num">{_fmtf(po_qty_total)}</td>
              <td class="cell num">{_fmtf(mrn_qty_total)}</td>
              <td class="cell num">{_fmtf(bal_qty_total)}</td>
              <td class="cell"></td>
              <td class="cell num">PKR {_fmt(mrn_total_total)}</td>
              <td class="cell"></td>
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
                    <td class="po-amount-cell">PKR {_fmt(g["total_amount"])}</td>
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
                  <th>Item Description</th>
                  <th>Cost Center</th>
                  <th>Item Type</th>
                  <th>Machine</th>
                  <th>PO Qty</th>
                  <th>MRN Qty</th>
                  <th>Bal. Qty</th>
                  <th>Rate</th>
                  <th>MRN Total (PKR)</th>
                  <th>Nature</th>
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
    for <strong>{unit_label}</strong> - <em>{tier_label}</em> - remain
    <strong style="color:#8a1f1f;">Un-Approved</strong> for 3 or more days as on
    <strong>{as_on}</strong>. Kindly review and approve at your earliest.</p>

    {po_blocks}

    <div class="grand-total">Grand Total: PKR {_fmt(grand_total)}</div>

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
    # Deduplicate by email address
    seen = set()
    unique = []
    for r in recipients:
        if r["email"].lower() not in seen:
            seen.add(r["email"].lower())
            unique.append(r)

    sent, failed = [], []
    for r in unique:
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
            logger.info(f"[tech_po_alerts] Sent to {r['name']} <{r['email']}>")
        except Exception as e:
            failed.append(r["email"])
            logger.error(f"[tech_po_alerts] Failed for {r['name']}: {e}")
    return sent, failed


# ══════════════════════════════════════════════════════════════════════════════
# MAIN ENTRY POINT
# ══════════════════════════════════════════════════════════════════════════════

# Tier label for subject/body per (unit, tier)
TIER_LABELS = {
    ("PT1",    "low"):    ("≤ PKR 50,000",             "Amount ≤ Rs. 50,000"),
    ("PT1",    "mid"):    ("PKR 51K–200K",              "Amount Rs. 51,000–200,000"),
    ("PT1",    "high"):   ("> PKR 200,000",             "Amount > Rs. 200,000"),
    ("PT2",    "low"):    ("≤ PKR 50,000",             "Amount ≤ Rs. 50,000"),
    ("PT2",    "mid"):    ("PKR 51K–200K",              "Amount Rs. 51,000–200,000"),
    ("PT2",    "high"):   ("> PKR 200,000",             "Amount > Rs. 200,000"),
    ("PT3",    "low"):    ("≤ PKR 50,000",             "Amount ≤ Rs. 50,000"),
    ("PT3",    "mid"):    ("PKR 51K–200K",              "Amount Rs. 51,000–200,000"),
    ("PT3",    "high"):   ("> PKR 200,000",             "Amount > Rs. 200,000"),
    ("SHARED", "low"):    ("≤ PKR 200,000",            "Amount ≤ Rs. 200,000"),
    ("SHARED", "high"):   ("> PKR 200,000",             "Amount > Rs. 200,000"),
    ("ADMIN",  "all"):    ("All Amounts",               "All Amounts"),
    ("IT",     "low"):    ("≤ PKR 100,000",            "Amount ≤ Rs. 100,000"),
    ("IT",     "high"):   ("> PKR 100,000",             "Amount > Rs. 100,000"),
}


def _get_tier(unit: str, amount: float) -> str:
    if unit in ("PT1", "PT2", "PT3"):
        if amount <= 50_000:   return "low"
        if amount <= 200_000:  return "mid"
        return "high"
    elif unit == "SHARED":
        return "low" if amount <= 200_000 else "high"
    elif unit == "ADMIN":
        return "all"
    elif unit == "IT":
        return "low" if amount <= 100_000 else "high"
    return "high"


def send_unapproved_tech_po_alerts():
    """
    Entry point called by APScheduler every Mon/Wed at 3:00 PM PKT.

    1. Parse tech PO log → unapproved rows, PO date >= 3 days ago
    2. Group by PO No., compute total amount per PO
    3. Determine unit + tier per PO → recipients
    4. Bucket POs by (unit, tier) → one email per bucket per recipient
    """
    as_on  = datetime.now().strftime("%d/%m/%Y")
    today  = datetime.now().date()
    cutoff = today - timedelta(days=APPROVAL_LAG_DAYS)

    logger.info(f"[tech_po_alerts] Job started — {as_on} | cutoff: {cutoff}")

    if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
        logger.error("[tech_po_alerts] Email credentials not configured. Aborting.")
        return

    filepath = os.path.join(ERP_REPORTS_BASE_PATH, TECH_PO_FILE)
    if not os.path.exists(filepath):
        logger.error(f"[tech_po_alerts] File not found: {filepath}")
        return

    # ── 1. Parse ──────────────────────────────────────────────────────────
    try:
        all_rows = _parse_tech_po_log(filepath, cutoff)
    except Exception as e:
        logger.error(f"[tech_po_alerts] Failed to parse file: {e}")
        return

    if not all_rows:
        logger.info("[tech_po_alerts] No stale unapproved tech PO lines. Nothing to send.")
        return

    logger.info(f"[tech_po_alerts] {len(all_rows)} stale unapproved item line(s).")

    # ── 2. Group by PO No. ────────────────────────────────────────────────
    po_map: dict[str, dict] = {}
    for row in all_rows:
        key = row["po_no"]
        if key not in po_map:
            po_map[key] = {
                "po_no":        key,
                "supplier":     row["supplier"],
                "po_date":      row["po_date"],
                "unit":         row["unit"],
                "total_amount": 0.0,
                "items":        [],
            }
        po_map[key]["items"].append(row)
        po_map[key]["total_amount"] += row["amount"]
        if row["po_date"] < po_map[key]["po_date"]:
            po_map[key]["po_date"] = row["po_date"]
        if not po_map[key]["supplier"] and row["supplier"]:
            po_map[key]["supplier"] = row["supplier"]

    for g in po_map.values():
        g["days_pending"] = (today - g["po_date"]).days
        g["tier"] = _get_tier(g["unit"], g["total_amount"])

    logger.info(f"[tech_po_alerts] {len(po_map)} unique PO(s) to alert on.")

    # ── 3. Bucket by (unit, tier) ─────────────────────────────────────────
    # Each bucket → one email (personalised per recipient)
    buckets: dict[tuple, list] = {}
    for g in po_map.values():
        key = (g["unit"], g["tier"])
        if key not in buckets:
            buckets[key] = []
        buckets[key].append(g)

    # ── 4. Send ───────────────────────────────────────────────────────────
    total_sent = 0
    for (unit, tier), po_groups in buckets.items():
        recipients  = _get_recipients(unit, po_groups[0]["total_amount"])
        subj_short, tier_label = TIER_LABELS.get((unit, tier), (tier, tier))
        unit_label  = UNIT_LABELS.get(unit, unit)
        subject     = f"Action Required: Unapproved POs – {unit_label} ({subj_short}) – {as_on}"

        logger.info(
            f"[tech_po_alerts] Bucket ({unit}, {tier}): "
            f"{len(po_groups)} PO(s) → {len(recipients)} recipient(s)"
        )

        for r in recipients:
            html = _build_email_html(r["name"], po_groups, unit, tier_label, as_on)
            sent, _ = _send_to_recipients([r], subject, html)
            total_sent += len(sent)

    logger.info(f"[tech_po_alerts] Done. Total emails sent: {total_sent}.")