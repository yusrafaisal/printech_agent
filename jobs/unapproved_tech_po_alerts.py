"""
jobs/unapproved_tech_po_alerts.py

Scheduled job: every weekday (Mon-Fri) at 3:00 PM PKT.

Reads fin_tlog_po_sf_tech.xls from the ERP network drive.
Finds all unapproved POs (ApprovedBy column is blank), and escalates each
one through a 4-stage calendar-day cycle:

    Day 1  (1+ days unapproved)  -> Concerned person
    Day 3  (3+ days unapproved)  -> HOD (same person again if HOD == concerned person)
    Day 4  (4+ days unapproved)  -> Finance Head (Imran Yunus)
    Day 10 (10+ days unapproved) -> Director (Anas Habib)

Weekends (Sat/Sun) DO count as a day for this escalation (calendar days,
not business days).

IMPORTANT: the day-count that drives escalation is NOT the PO's real age.
It's measured from `first_seen_at` — the date this job first noticed the PO
unapproved — so a PO that's already old before the job goes live starts its
Stage 1/2/3/4 clock at zero on go-live, instead of jumping straight to
Director/Finance Head before the concerned person/HOD ever got a notice.
The PO's real date is still shown in the email/Excel for context.

Every stage transition is logged to Postgres (tech_po_tracking +
tech_po_escalation_log) so it can feed a Power BI dashboard later
(who gets escalated most, average approval time, etc).

Routing rules:
  PT-1  (01-PT-1):
    Amount <= 50,000              -> Day1: Muhammad, Irshad | Day2: Rafay, Irshad | Day3: Director, Finance
    50,001 <= Amount <= 200,000   -> Day1: Rafay, Irshad    | Day2: same          | Day3: Director, Finance
    Amount > 200,000              -> Day1: (none) | Day2: (none) | Day3: Director, Finance (first notice)

  PT-2  (02-PT-2):
    Amount <= 50,000              -> Day1: Arsalan, Irshad  | Day2: Ali Raghib    | Day3: Director, Finance
    50,001 <= Amount <= 200,000   -> Day1: Ali Raghib, Irshad | Day2: same        | Day3: Director, Finance
    Amount > 200,000              -> Day1: (none) | Day2: (none) | Day3: Director, Finance (first notice)

  PT-3  (03-PT-3):
    Amount <= 50,000              -> Day1: Tabish           | Day2: Irshad        | Day3: Director, Finance
    50,001 <= Amount <= 200,000   -> Day1: Annus, Asad      | Day2: same          | Day3: Director, Finance
    Amount > 200,000              -> Day1: (none) | Day2: (none) | Day3: Director, Finance (first notice)

  Shared Services / Power House (05-PWH, 06-SHARED SERVICES-TECH):
    Amount <= 200,000             -> Day1: Irshad           | Day2: same          | Day3: Director, Finance
    Amount > 200,000              -> Day1: (none) | Day2: (none) | Day3: Director, Finance (first notice)

  Shared Services - Admin (08-SHARED SERVICES-ADMIN):
    All amounts                   -> Day1: Naveed           | Day2: same          | Day3: Director, Finance

  IT (07-I.T.):
    Amount <= 100,000             -> Day1: Waqas            | Day2: same          | Day3: Director, Finance
    Amount > 100,000              -> Day1: (none) | Day2: (none) | Day3: Director, Finance (first notice)

Registered in server.py lifespan via AsyncIOScheduler.
"""

import logging
import os
import smtplib
from datetime import datetime
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from io import BytesIO

import pandas as pd
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter
from sqlalchemy import text

from config import (
    EMAIL_ADDRESS,
    EMAIL_PASSWORD,
    EMAIL_SMTP_HOST,
    EMAIL_SMTP_PORT,
    ERP_REPORTS_BASE_PATH,
)
from database import get_engine

logger = logging.getLogger(__name__)

# ── Recipients ────────────────────────────────────────────────────────────────
TESTING = [
    {"name": "Yusra Faisal", "email": "yusra.faisal@printechpackages.com"},
    # {"name": "Basit Shakeel", "email": "erp.support@printechpackages.com"},
]

MUHAMMAD   = {"name": "Muhammad Bin Sharif", "email": "bin.shareef@printechpackages.com"}
IRSHAD     = {"name": "Irshad Hasan",        "email": "irshad.hasan@printechpackages.com"}
RAFAY      = {"name": "Abdul Rafay",         "email": "rafay@printechpackages.com"}
ARSALAN    = {"name": "Arsalan Malik",       "email": "arsalan.malik@printechpackages.com"}
ALI_RAGHIB = {"name": "Ali Raghib",          "email": "ali.raza@printechpackages.com"}
TABISH     = {"name": "Tabish Aazmi",        "email": "tabish.aazmi@printechpackages.com"}
ANNUS      = {"name": "M. Annus",            "email": "m.annus@printechpackages.com"}
ASAD_S     = {"name": "Asad Sultan",         "email": "m.asadsultan@printechpackages.com"}
WAQAS      = {"name": "Syed Waqas Ali",      "email": "Waqasali@printechpackages.com"}
NAVEED     = {"name": "Naveed Shakeel",      "email": "naveedshakeel@printechpackages.com"}
ANAS       = {"name": "Anas Habib",          "email": "anas.habib@printechpackages.com"}
IMRAN      = {"name": "Imran Younus",        "email": "imran.younus@printechpackages.com"}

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

TECH_PO_FILE = "fin_tlog_po_sf_tech.xls"

TEST_MODE = True  # set to False to send to real recipients
TEST_UNIT_FILTER = None  # e.g. "PT1" — when set, only POs for this unit are
                          # parsed/tracked/emailed this run (everything else
                          # in the file is ignored entirely). Leave None to
                          # process every unit as normal. See COST_CENTER_MAP
                          # above for valid values (PT1, PT2, PT3, SHARED,
                          # ADMIN, IT).


# ══════════════════════════════════════════════════════════════════════════════
# ROUTING TABLE — unit -> tier -> stage(1/2/3/4) -> recipients
#
# Mirrors the "Standard" rows of the manager's PO Approval & Escalation Matrix:
#   Stage 1 (Day 1)  -> concerned person
#   Stage 2 (Day 3)  -> HOD (same person again where HOD == concerned person)
#   Stage 3 (Day 4)  -> Finance Head (Imran Yunus) alone
#   Stage 4 (Day 10) -> Director (Anas Habib) alone
#
# The matrix's separate "limit exceeded / PO moved" and "PO is Checked" rows
# (which bypass straight to Director) aren't encoded here — nothing in the
# parsed ERP export currently tells us a PO is in one of those states.
# ══════════════════════════════════════════════════════════════════════════════

ROUTING = {
    "PT1": {
        "low":  {1: [MUHAMMAD],            2: [RAFAY, IRSHAD],       3: [IMRAN], 4: [ANAS]},
        "mid":  {1: [RAFAY, IRSHAD],        2: [RAFAY, IRSHAD],       3: [IMRAN], 4: [ANAS]},
        "high": {1: [RAFAY, IRSHAD],        2: [RAFAY, IRSHAD],       3: [IMRAN], 4: [ANAS]},
    },
    "PT2": {
        "low":  {1: [ARSALAN],              2: [ALI_RAGHIB, IRSHAD], 3: [IMRAN], 4: [ANAS]},
        "mid":  {1: [ALI_RAGHIB, IRSHAD],    2: [ALI_RAGHIB, IRSHAD], 3: [IMRAN], 4: [ANAS]},
        "high": {1: [ALI_RAGHIB, IRSHAD],    2: [ALI_RAGHIB, IRSHAD], 3: [IMRAN], 4: [ANAS]},
    },
    "PT3": {
        "low":  {1: [TABISH],                2: [IRSHAD],              3: [IMRAN], 4: [ANAS]},
        "mid":  {1: [ANNUS, ASAD_S],         2: [ANNUS, ASAD_S],       3: [IMRAN], 4: [ANAS]},
        "high": {1: [ANNUS, ASAD_S],         2: [ANNUS, ASAD_S],       3: [IMRAN], 4: [ANAS]},
    },
    "SHARED": {
        "low":  {1: [IRSHAD],                2: [IRSHAD],              3: [IMRAN], 4: [ANAS]},
        "high": {1: [IRSHAD],                2: [IRSHAD],              3: [IMRAN], 4: [ANAS]},
    },
    "ADMIN": {
        "all":  {1: [NAVEED],                2: [NAVEED],              3: [IMRAN], 4: [ANAS]},
    },
    "IT": {
        "low":  {1: [WAQAS],                 2: [WAQAS],               3: [IMRAN], 4: [ANAS]},
        "high": {1: [WAQAS],                 2: [WAQAS],               3: [IMRAN], 4: [ANAS]},
    },
}

STAGE_LABELS = {
    1: "1st Notice",
    2: "2nd Notice - Escalated to HOD",
    3: "3rd Notice - Escalated to Finance Head",
    4: "4th Notice - Escalated to Director",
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


def _get_stage_recipients(unit: str, tier: str, stage: int) -> list[dict]:
    """Recipients for a given unit/tier at a given escalation stage (1, 2 or 3)."""
    if TEST_MODE:
        return TESTING if stage >= 1 else []
    try:
        return ROUTING[unit][tier][stage]
    except KeyError:
        return []


# ── Day helpers ───────────────────────────────────────────────────────────────

def _stage_for_days(days_pending: int) -> int:
    """
    Map elapsed calendar days to an escalation stage, per the manager's
    matrix:  Day 1 -> stage 1, Day 3 -> stage 2, Day 4 -> stage 3,
    Day 10 -> stage 4. Day 2 (and days 5-9) introduce no new stage — the
    PO just stays at whatever stage it already reached.
    """
    if days_pending >= 10:
        return 4
    if days_pending >= 4:
        return 3
    if days_pending >= 3:
        return 2
    if days_pending >= 1:
        return 1
    return 0


def _days_between(start_date, end_date) -> int:
    """
    Count ALL calendar days strictly after start_date, up to and including
    end_date — weekends count too. E.g. a PO created Thursday is 1 day
    pending on Friday, 2 on Saturday, 3 on Sunday.
    """
    if end_date <= start_date:
        return 0
    return (end_date - start_date).days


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
# DATABASE — tracking + escalation log (for Power BI later)
# ══════════════════════════════════════════════════════════════════════════════

def create_tech_po_tables():
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS tech_po_tracking (
                po_no           VARCHAR(50) PRIMARY KEY,
                cost_center     VARCHAR(100),
                unit            VARCHAR(20),
                tier            VARCHAR(10),
                amount          NUMERIC(14,2),
                po_date         DATE,
                first_seen_at   DATE DEFAULT CURRENT_DATE,
                supplier        VARCHAR(255),
                current_stage   SMALLINT NOT NULL DEFAULT 0,
                day1_sent_at    TIMESTAMP,
                day1_recipients TEXT,
                day2_sent_at    TIMESTAMP,
                day2_recipients TEXT,
                day3_sent_at    TIMESTAMP,
                day3_recipients TEXT,
                day4_sent_at    TIMESTAMP,
                day4_recipients TEXT,
                approved_at     TIMESTAMP,
                created_at      TIMESTAMP DEFAULT NOW(),
                updated_at      TIMESTAMP DEFAULT NOW()
            )
        """))
        # Table may already exist from before Stage 4 / first_seen_at were
        # added — CREATE TABLE IF NOT EXISTS won't retrofit columns onto it,
        # so add them explicitly. Any PO already in the table when this ALTER
        # runs gets first_seen_at = today (the deploy date) — i.e. its
        # escalation clock restarts from zero at go-live rather than trusting
        # whatever current_stage/po_date it happened to have from testing.
        conn.execute(text("""
            ALTER TABLE tech_po_tracking
                ADD COLUMN IF NOT EXISTS day4_sent_at    TIMESTAMP,
                ADD COLUMN IF NOT EXISTS day4_recipients TEXT,
                ADD COLUMN IF NOT EXISTS first_seen_at   DATE DEFAULT CURRENT_DATE
        """))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS tech_po_escalation_log (
                id              SERIAL PRIMARY KEY,
                po_no           VARCHAR(50) NOT NULL REFERENCES tech_po_tracking(po_no) ON DELETE CASCADE,
                stage           SMALLINT NOT NULL,
                recipient_name  VARCHAR(255),
                recipient_email VARCHAR(255),
                sent_at         TIMESTAMP DEFAULT NOW()
            )
        """))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_tech_po_stage ON tech_po_tracking(current_stage);"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_tech_po_unit ON tech_po_tracking(unit);"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_tech_po_escalation_po ON tech_po_escalation_log(po_no);"))
        conn.commit()
    logger.info("[tech_po_alerts] DB tables ready")


def _get_tracking_map() -> dict:
    """
    Return {po_no: {"stage": int, "tier": str, "unit": str, "first_seen_at": date}}
    for every PO not yet marked approved.

    `tier` is whatever was locked in the first time this PO was seen (see
    _upsert_tracking_base) — it is NOT recomputed from today's amount, so a
    later edit to the PO (new line item, changed rate/amount) can't bump it
    into a different tier mid-escalation and reroute it to a different person.

    `first_seen_at` is the date THIS JOB first noticed the PO unapproved —
    not the PO's real creation date. Escalation stage is computed from this,
    not from the real PO date, so a PO that was already old before the job
    ever existed doesn't skip straight to Director/Finance Head on day one.
    """
    engine = get_engine()
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT po_no, current_stage, tier, unit, first_seen_at "
            "FROM tech_po_tracking WHERE approved_at IS NULL"
        )).fetchall()
    return {r[0]: {"stage": r[1], "tier": r[2], "unit": r[3], "first_seen_at": r[4]} for r in rows}


def _upsert_tracking_base(g: dict):
    """Insert a tracking row for a newly-seen PO, or refresh its amount/supplier if it already exists."""
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(text("""
            INSERT INTO tech_po_tracking (po_no, cost_center, unit, tier, amount, po_date, supplier)
            VALUES (:po_no, :cost_center, :unit, :tier, :amount, :po_date, :supplier)
            ON CONFLICT (po_no) DO UPDATE SET
                amount     = EXCLUDED.amount,
                supplier   = EXCLUDED.supplier,
                updated_at = NOW()
        """), {
            "po_no":        g["po_no"],
            "cost_center":  g["cost_center"],
            "unit":         g["unit"],
            "tier":         g["tier"],
            "amount":       g["total_amount"],
            "po_date":      g["po_date"],
            "supplier":     g["supplier"],
        })
        conn.commit()


def _advance_stage(po_no: str, stage: int, recipients: list[dict]):
    """Record that `stage`'s email has gone out (or that the stage was silently passed with no email)."""
    engine = get_engine()
    names = ", ".join(r["name"] for r in recipients) if recipients else None
    col_sent = f"day{stage}_sent_at"
    col_recip = f"day{stage}_recipients"
    with engine.connect() as conn:
        conn.execute(text(f"""
            UPDATE tech_po_tracking
            SET current_stage = :stage,
                {col_sent} = NOW(),
                {col_recip} = :names,
                updated_at = NOW()
            WHERE po_no = :po_no
        """), {"stage": stage, "names": names, "po_no": po_no})
        conn.commit()


def _mark_approved(po_no: str):
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(text("""
            UPDATE tech_po_tracking
            SET approved_at = NOW(), updated_at = NOW()
            WHERE po_no = :po_no AND approved_at IS NULL
        """), {"po_no": po_no})
        conn.commit()


def _log_escalation(po_no: str, stage: int, recipients: list[dict]):
    if not recipients:
        return
    engine = get_engine()
    with engine.connect() as conn:
        for r in recipients:
            conn.execute(text("""
                INSERT INTO tech_po_escalation_log (po_no, stage, recipient_name, recipient_email)
                VALUES (:po_no, :stage, :name, :email)
            """), {"po_no": po_no, "stage": stage, "name": r["name"], "email": r["email"]})
        conn.commit()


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
#
# NOTE: unlike the old version, this no longer filters by a fixed "3+ days"
# cutoff — it returns EVERY currently-unapproved item line, regardless of
# age, because escalation stage is now computed per-PO from its own PO date.

def _parse_tech_po_log(filepath: str) -> list[dict]:
    """
    Returns list of dicts, one per unapproved item line (any age).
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

TIER_LABELS = {
    ("PT1",    "low"):  "Amount ≤ Rs. 50,000",
    ("PT1",    "mid"):  "Amount Rs. 51,000–200,000",
    ("PT1",    "high"): "Amount > Rs. 200,000",
    ("PT2",    "low"):  "Amount ≤ Rs. 50,000",
    ("PT2",    "mid"):  "Amount Rs. 51,000–200,000",
    ("PT2",    "high"): "Amount > Rs. 200,000",
    ("PT3",    "low"):  "Amount ≤ Rs. 50,000",
    ("PT3",    "mid"):  "Amount Rs. 51,000–200,000",
    ("PT3",    "high"): "Amount > Rs. 200,000",
    ("SHARED", "low"):  "Amount ≤ Rs. 200,000",
    ("SHARED", "high"): "Amount > Rs. 200,000",
    ("ADMIN",  "all"):  "All Amounts",
    ("IT",     "low"):  "Amount ≤ Rs. 100,000",
    ("IT",     "high"): "Amount > Rs. 100,000",
}


STAGE_ROLE_LABELS = {
    2: "the Head of Department",
    3: "the Finance Head",
    4: "the Director",
}


def _escalation_note_html(unit: str, tier: str, stage: int) -> str:
    """Banner telling the recipient who this already went to, for stage 2-4 emails."""
    if stage == 1:
        return ""

    prior_names = []
    for s in range(1, stage):
        prior_names += [r["name"] for r in ROUTING.get(unit, {}).get(tier, {}).get(s, [])]
    seen = []
    for n in prior_names:
        if n and n not in seen:
            seen.append(n)

    role = STAGE_ROLE_LABELS.get(stage, "the next approver")

    if seen:
        who = " and ".join(filter(None, [", ".join(seen[:-1]), seen[-1]])) if len(seen) > 1 else seen[0]
        msg = f"This PO was already sent to <strong>{who}</strong> and remains unapproved. It is now being escalated to you as {role}."
    else:
        msg = f"This PO remains unapproved and is being escalated to you as {role}."

    return f"""
    <div style="background-color:#fdf3e7; border-left:4px solid #b4720c; padding:10px 14px; margin-bottom:16px; font-size:13px; color:#5c4000;">
      {msg}
    </div>"""


EXCEL_COLUMNS = [
    # (header, row-dict key or None for a computed column)
    ("PO No.",            "po_no"),
    ("PO Date",           "po_date"),
    ("Pending (Days)",    "days_pending"),
    ("Supplier",          "supplier"),
    ("Cost Center",       "cost_center"),
    ("Item Code",         "item_code"),
    ("Item Description",  "item_desc"),
    ("Item Type",         "item_type"),
    ("Machine",           "machine"),
    ("Nature",            "nature"),
    ("PO Qty",            "po_qty"),
    ("Unit",              "uom"),
    ("MRN Qty",           "mrn_qty"),
    ("Bal. Qty",          "bal_qty"),
    ("Rate",              "rate"),
    ("MRN Total (PKR)",   "mrn_total"),
]


def _filter_zero_rate_for_display(po_groups: list[dict]) -> list[dict]:
    """
    Drop zero-rate line items from what gets shown to recipients (they carry
    no approval value — PKR 0 either way). A PO whose items are ALL
    zero-rate is dropped entirely from the display/attachment. This only
    affects the email body + Excel attachment — tracking/escalation
    bookkeeping (_log_escalation, _advance_stage) still runs against the
    original, unfiltered po_groups so stage history isn't affected.
    """
    filtered = []
    for g in po_groups:
        items = [it for it in g["items"] if (it["rate"] or 0) > 0]
        if items:
            filtered.append({**g, "items": items})
    return filtered


def _build_po_excel_attachment(po_groups: list[dict]) -> bytes:
    """
    One row per PO line item, filtered to just the POs/items in this
    escalation bucket — a flat sheet laid out like the source ERP export
    (fin_tlog_po_sf_tech.xls), so it can be filtered/sorted directly in
    Excel instead of scrolling a long HTML email.
    """
    rows = []
    for g in po_groups:
        for it in g["items"]:
            rows.append({
                "po_no":        g["po_no"],
                "po_date":      g["po_date"],
                "days_pending": g["days_pending"],
                "supplier":     g["supplier"] or "",
                "cost_center":  it["cost_center"],
                "item_code":    it["item_code"],
                "item_desc":    it["item_desc"],
                "item_type":    it["item_type"] or "",
                "machine":      it["machine"] or "",
                "nature":       it["nature"] or "",
                "po_qty":       it["po_qty"],
                "uom":          it["uom"],
                "mrn_qty":      it["mrn_qty"],
                "bal_qty":      it["bal_qty"],
                "rate":         it["rate"],
                # MRN Total = MRN Qty × Rate (the ERP file's own "Amount" column
                # is PO Qty × Rate, a PO total rather than an MRN figure).
                "mrn_total":    it["mrn_qty"] * it["rate"],
            })

    headers = [h for h, _ in EXCEL_COLUMNS]
    keys    = [k for _, k in EXCEL_COLUMNS]
    df = pd.DataFrame(rows, columns=keys)
    df.columns = headers

    # Totals row across the quantity/amount columns.
    totals = {h: "" for h in headers}
    totals["PO No."] = "TOTAL"
    for h, k in [("PO Qty", "po_qty"), ("MRN Qty", "mrn_qty"), ("Bal. Qty", "bal_qty"), ("MRN Total (PKR)", "mrn_total")]:
        totals[h] = sum(r[k] for r in rows)
    df = pd.concat([df, pd.DataFrame([totals])], ignore_index=True)

    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Unapproved POs")
        ws = writer.sheets["Unapproved POs"]

        for col_idx, header in enumerate(headers, start=1):
            cell = ws.cell(row=1, column=col_idx)
            cell.font = Font(bold=True)
            max_len = max(
                [len(header)] + [len(str(v)) for v in df[header].tolist()]
            )
            ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 2, 40)

        last_row = ws.max_row
        for col_idx in range(1, len(headers) + 1):
            ws.cell(row=last_row, column=col_idx).font = Font(bold=True)

        ws.freeze_panes = "A2"
        for row in ws.iter_rows(min_row=2, max_row=last_row, min_col=1, max_col=len(headers)):
            for cell in row:
                cell.alignment = Alignment(vertical="center")

    return buffer.getvalue()


def _build_po_table_html(po_groups: list[dict]) -> str:
    """
    Same one-row-per-item data as the old Excel attachment (see
    _build_po_excel_attachment / EXCEL_COLUMNS), rendered as an inline HTML
    table in the email body instead. Styles are inline on every cell (not in
    a <style> block) since table styling from <head> is unreliable in
    Outlook's desktop rendering engine.
    """
    header_cells = "".join(
        f'<th align="left" style="padding:6px 8px; font-size:11.5px; text-transform:uppercase; '
        f'letter-spacing:.03em; color:#6b7280; background-color:#f1f3f6; '
        f'border-bottom:2px solid #dfe2e8; white-space:nowrap;">{h}</th>'
        for h, _ in EXCEL_COLUMNS
    )

    def fmt_cell(key: str, g: dict, it: dict):
        if key == "po_no":        return g["po_no"]
        if key == "po_date":      return g["po_date"].strftime("%d-%b-%Y") if g["po_date"] else "-"
        if key == "days_pending": return str(g["days_pending"])
        if key == "supplier":     return g["supplier"] or "-"
        if key == "cost_center":  return it["cost_center"] or "-"
        if key == "item_code":    return it["item_code"] or "-"
        if key == "item_desc":    return it["item_desc"] or "-"
        if key == "item_type":    return it["item_type"] or "-"
        if key == "machine":      return it["machine"] or "-"
        if key == "nature":       return it["nature"] or "-"
        if key == "po_qty":       return _fmtf(it["po_qty"])
        if key == "uom":          return it["uom"] or "-"
        if key == "mrn_qty":      return _fmtf(it["mrn_qty"])
        if key == "bal_qty":      return _fmtf(it["bal_qty"])
        if key == "rate":         return _fmtf(it["rate"])
        if key == "mrn_total":    return _fmt(it["mrn_qty"] * it["rate"])
        return "-"

    numeric_keys = {"days_pending", "po_qty", "mrn_qty", "bal_qty", "rate", "mrn_total"}

    body_rows = []
    row_idx = 0
    totals = {"po_qty": 0.0, "mrn_qty": 0.0, "bal_qty": 0.0, "mrn_total": 0.0}
    for g in po_groups:
        for it in g["items"]:
            bg = "#ffffff" if row_idx % 2 == 0 else "#fafbfc"
            cells = "".join(
                f'<td align="{"right" if key in numeric_keys else "left"}" '
                f'style="padding:6px 8px; font-size:12.5px; border-bottom:1px solid #eef0f3; white-space:nowrap;">'
                f'{fmt_cell(key, g, it)}</td>'
                for _, key in EXCEL_COLUMNS
            )
            body_rows.append(f'<tr style="background-color:{bg};">{cells}</tr>')
            row_idx += 1
            totals["po_qty"] += it["po_qty"] or 0
            totals["mrn_qty"] += it["mrn_qty"] or 0
            totals["bal_qty"] += it["bal_qty"] or 0
            totals["mrn_total"] += (it["mrn_qty"] or 0) * (it["rate"] or 0)

    totals_cells = []
    for h, key in EXCEL_COLUMNS:
        if key == "po_no":
            val = "TOTAL"
        elif key in totals:
            val = _fmtf(totals[key]) if key != "mrn_total" else _fmt(totals[key])
        else:
            val = ""
        align = "right" if key in numeric_keys else "left"
        totals_cells.append(
            f'<td align="{align}" style="padding:7px 8px; font-size:12.5px; font-weight:700; '
            f'color:#1a1f33; border-top:2px solid #dfe2e8; white-space:nowrap;">{val}</td>'
        )

    return f"""
<div style="overflow-x:auto; margin:16px 0;">
<table role="presentation" cellpadding="0" cellspacing="0" border="0"
       style="border-collapse:collapse; min-width:100%; border:1px solid #dfe2e8;">
  <tr>{header_cells}</tr>
  {"".join(body_rows)}
  <tr style="background-color:#f7f8fa;">{"".join(totals_cells)}</tr>
</table>
</div>"""


def _build_email_body_html(
    recipient_name: str,
    po_groups: list[dict],
    unit: str,
    tier: str,
    stage: int,
    as_on: str,
) -> str:
    """
    Full notice body — PO/item data is rendered directly as an HTML table in
    the email (see _build_po_table_html) so recipients can review everything
    without opening an attachment.
    """
    grand_total = sum(g["total_amount"] for g in po_groups)
    unit_label  = UNIT_LABELS.get(unit, unit)
    tier_label  = TIER_LABELS.get((unit, tier), tier)
    escalation_note = _escalation_note_html(unit, tier, stage)
    po_word = "Purchase Order" if len(po_groups) == 1 else "Purchase Orders"

    return f"""
<html>
<head>
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <style>
    body, table, td {{ font-family: -apple-system, Segoe UI, Arial, Helvetica, sans-serif; }}
    body {{ font-size: 14px; color: #2b2f3a; line-height: 1.6; margin: 0; padding: 0; background-color: #ffffff; }}
    .footer-note {{ font-size: 11.5px; color: #9aa0ab; }}
  </style>
</head>
<body style="margin:0; padding:0; background-color:#ffffff;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:#ffffff;">
    <tr>
      <td style="padding:22px;">
        <p>Dear <strong>{recipient_name}</strong>,</p>

        {escalation_note}

        <p>The table below lists <strong>{len(po_groups)} {po_word}</strong>
        ({sum(len(g["items"]) for g in po_groups)} item{"s" if sum(len(g["items"]) for g in po_groups) != 1 else ""})
        for <strong>{unit_label}</strong> - <em>{tier_label}</em> - that remain
        <strong style="color:#8a1f1f;">Un-Approved</strong> as on
        <strong>{as_on}</strong>. Kindly review and approve at your earliest.</p>

        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
               style="background-color:#f7f8fa; border:1px solid #dfe2e8; border-left:4px solid #2c3e6e; border-radius:6px; margin:16px 0;">
          <tr>
            <td style="padding:12px 16px; font-size:13.5px;">
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
                <tr>
                  <td style="color:#6b7280; padding:3px 0;">Purchase Orders</td>
                  <td align="right" style="font-weight:700; color:#1a1f33; padding:3px 0;">{len(po_groups)}</td>
                </tr>
                <tr>
                  <td style="color:#6b7280; padding:3px 0;">Grand Total</td>
                  <td align="right" style="font-weight:700; color:#1a1f33; padding:3px 0;">PKR {_fmt(grand_total)}</td>
                </tr>
              </table>
            </td>
          </tr>
        </table>

        {_build_po_table_html(po_groups)}

        <br>
        <p>Regards,<br><strong>PTP</strong></p>
        <p class="footer-note">This is an automated alert generated by PTP AI. Please do not reply to this email.</p>
      </td>
    </tr>
  </table>
</body>
</html>"""


# ══════════════════════════════════════════════════════════════════════════════
# SEND HELPER
# ══════════════════════════════════════════════════════════════════════════════

def _send_to_recipients(
    recipients: list[dict],
    subject: str,
    html_body: str,
    attachment_bytes: bytes | None = None,
    attachment_filename: str | None = None,
):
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
            if attachment_bytes is not None:
                part = MIMEApplication(attachment_bytes, _subtype="xlsx")
                part.add_header(
                    "Content-Disposition", "attachment",
                    filename=attachment_filename or "Unapproved_POs.xlsx",
                )
                msg.attach(part)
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

def send_unapproved_tech_po_alerts():
    """
    Entry point called by APScheduler every weekday (Mon-Fri) at 3:00 PM PKT.

    1. Parse tech PO log -> every currently-unapproved line item (any age)
    2. Group by PO No., compute total amount per PO + calendar days pending
    3. Compare against tech_po_tracking in Postgres:
         - POs that were tracked+open but have now disappeared -> approved
         - POs whose computed stage > their stored stage -> need the next
           escalation email (stage advances silently, with no email, only
           if a unit/tier/stage combo has no configured recipients)
    4. Bucket the POs that need a NEW stage email by (unit, tier, stage)
       -> one email per bucket per recipient
    5. Log every stage transition for the future Power BI dashboard
    """
    as_on  = datetime.now().strftime("%d/%m/%Y")
    today  = datetime.now().date()

    logger.info(f"[tech_po_alerts] Job started — {as_on}")

    if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
        logger.error("[tech_po_alerts] Email credentials not configured. Aborting.")
        return

    filepath = os.path.join(ERP_REPORTS_BASE_PATH, TECH_PO_FILE)
    if not os.path.exists(filepath):
        logger.error(f"[tech_po_alerts] File not found: {filepath}")
        return

    create_tech_po_tables()

    # ── 1. Parse ──────────────────────────────────────────────────────────
    try:
        all_rows = _parse_tech_po_log(filepath)
    except Exception as e:
        logger.error(f"[tech_po_alerts] Failed to parse file: {e}")
        return

    if TEST_UNIT_FILTER:
        all_rows = [r for r in all_rows if r["unit"] == TEST_UNIT_FILTER]
        logger.info(
            f"[tech_po_alerts] TEST_UNIT_FILTER={TEST_UNIT_FILTER} -> "
            f"{len(all_rows)} row(s) in scope; every other unit is skipped entirely this run."
        )

    # ── 2. Group by PO No. ────────────────────────────────────────────────
    po_map: dict[str, dict] = {}
    for row in all_rows:
        key = row["po_no"]
        if key not in po_map:
            po_map[key] = {
                "po_no":        key,
                "supplier":     row["supplier"],
                "po_date":      row["po_date"],
                "cost_center":  row["cost_center"],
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

    # Fetch tracking state BEFORE computing stages, because stage now depends
    # on when the job first saw each PO (tracking_map), not on the PO's real
    # date — see _get_tracking_map()'s docstring for why.
    tracking_map = _get_tracking_map()

    for g in po_map.values():
        # Real age of the PO — kept for display only (email body / Excel
        # "Pending (Days)" column). Does NOT drive escalation timing.
        g["days_pending"] = _days_between(g["po_date"], today)

        # Escalation timing uses first_seen_at instead: the date THIS JOB
        # first noticed the PO unapproved. A PO being seen for the very
        # first time (tracked is None) counts as day 0 today, regardless of
        # how old it actually is — so a backlog of already-overdue POs
        # starts its Stage 1/2/3/4 clock fresh at go-live instead of
        # skipping straight to Director/Finance Head before anyone's
        # concerned person or HOD ever got a notice.
        tracked = tracking_map.get(g["po_no"])
        first_seen = tracked["first_seen_at"] if tracked and tracked.get("first_seen_at") else today
        g["escalation_days"] = _days_between(first_seen, today)
        g["stage"] = _stage_for_days(g["escalation_days"])
        g["tier"] = _get_tier(g["unit"], g["total_amount"])

    logger.info(f"[tech_po_alerts] {len(po_map)} unique unapproved PO(s) in file.")

    # ── 3. Detect approvals (tracked+open POs that vanished from the file) ─
    current_po_nos = set(po_map.keys())
    if TEST_UNIT_FILTER:
        # Only POs belonging to the unit we actually parsed this run can be
        # considered "vanished -> approved". Without this, every real open PO
        # in every OTHER unit would look like it disappeared (since we never
        # parsed it this run) and get wrongly marked approved in the DB.
        approval_candidates = {
            po_no for po_no, t in tracking_map.items() if t.get("unit") == TEST_UNIT_FILTER
        }
    else:
        approval_candidates = set(tracking_map.keys())
    newly_approved = approval_candidates - current_po_nos
    for po_no in newly_approved:
        _mark_approved(po_no)
    if newly_approved:
        logger.info(f"[tech_po_alerts] Marked approved: {sorted(newly_approved)}")

    # ── 4. Work out which POs need a new stage email, and bucket them ──────
    buckets: dict[tuple, list] = {}       # (unit, tier, stage) -> [po groups]
    silent_advance: list[tuple] = []      # (po_no, stage) for empty-recipient stages

    for g in po_map.values():
        _upsert_tracking_base(g)

        tracked = tracking_map.get(g["po_no"])
        db_stage = tracked["stage"] if tracked else 0
        new_stage = g["stage"]

        if new_stage <= db_stage or new_stage < 1:
            continue  # nothing new to send for this PO on this run

        # Route using the tier locked in when this PO was first seen, not a
        # tier recomputed from today's (possibly edited) amount — so adding
        # an item or changing a rate/amount mid-escalation can't silently
        # switch which person/HOD the next stage goes to. The email body
        # below still reflects the current, up-to-date items/amount.
        if tracked and tracked.get("tier"):
            g["tier"] = tracked["tier"]

        recipients = _get_stage_recipients(g["unit"], g["tier"], new_stage)
        if recipients:
            key = (g["unit"], g["tier"], new_stage)
            buckets.setdefault(key, []).append(g)
        else:
            silent_advance.append((g["po_no"], new_stage))

    for po_no, stage in silent_advance:
        _advance_stage(po_no, stage, [])

    # ── 5. Send ───────────────────────────────────────────────────────────
    total_sent = 0
    for (unit, tier, stage), po_groups in buckets.items():
        recipients = _get_stage_recipients(unit, tier, stage)
        unit_label = UNIT_LABELS.get(unit, unit)
        stage_label = STAGE_LABELS.get(stage, f"Stage {stage}")
        subject = f"Action Required ({stage_label}): Unapproved POs – {unit_label} – {as_on}"

        logger.info(
            f"[tech_po_alerts] Bucket ({unit}, {tier}, stage {stage}): "
            f"{len(po_groups)} PO(s) -> {len(recipients)} recipient(s)"
        )

        # Zero-rate line items carry no approval value — don't show them to
        # recipients. Tracking below still runs on the full, unfiltered
        # po_groups so stage history/escalation logs aren't affected.
        display_po_groups = _filter_zero_rate_for_display(po_groups)
        if not display_po_groups:
            logger.info(
                f"[tech_po_alerts] Bucket ({unit}, {tier}, stage {stage}): "
                f"all items zero-rate — nothing to send, but still advancing tracking."
            )
        else:
            # PO/item data is now rendered as a table in the email body
            # itself (_build_po_table_html) — no Excel attachment needed.
            # Only the greeting in the body text differs per recipient.
            for r in recipients:
                html = _build_email_body_html(r["name"], display_po_groups, unit, tier, stage, as_on)
                sent, _ = _send_to_recipients([r], subject, html)
                total_sent += len(sent)

        for g in po_groups:
            _log_escalation(g["po_no"], stage, recipients)
            _advance_stage(g["po_no"], stage, recipients)

    logger.info(f"[tech_po_alerts] Done. Total emails sent: {total_sent}.")