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

The day-count that drives escalation IS the PO's real age (today minus its
PO date) — not when this job first happened to notice it. Any backlog of
already-unapproved POs is expected to be cleared manually before go-live, so
a PO that's genuinely 10+ days old on day one correctly goes straight to the
Director; there's no separate "day zero" grace period. (tech_po_tracking
still has a `first_seen_at` column from an earlier approach — it's no longer
read for escalation timing, just unused metadata.)

Every stage transition is logged to Postgres (tech_po_tracking +
tech_po_escalation_log) so it can feed a Power BI dashboard later
(who gets escalated most, average approval time, etc).

Routing rules:
  PT-1  (01-PT-1):
    Amount <= 50,000              -> Day1: Muhammad, Irshad | Day2: Rafay, Irshad | Day3: Director, Finance
    50,001 <= Amount <= 200,000   -> Day1: Rafay, Irshad    | Day2: same          | Day3: Director, Finance
    Amount > 200,000              -> Day1: check-request email (Rafay, Irshad) — no budget cap needed |
                                      ladder continues in parallel until Checked By is filled |
                                      Director notice once fully checked (3 days later)

  PT-2  (02-PT-2):
    Amount <= 50,000              -> Day1: Arsalan, Irshad  | Day2: Ali Raghib    | Day3: Director, Finance
    50,001 <= Amount <= 200,000   -> Day1: Ali Raghib, Irshad | Day2: same        | Day3: Director, Finance
    Amount > 200,000              -> Day1: check-request email (Ali Raghib, Irshad) — no budget cap needed |
                                      ladder continues in parallel until Checked By is filled |
                                      Director notice once fully checked (3 days later)

  PT-3  (03-PT-3):
    Amount <= 50,000              -> Day1: Tabish           | Day2: Irshad        | Day3: Director, Finance
    50,001 <= Amount <= 200,000   -> Day1: Annus, Asad      | Day2: same          | Day3: Director, Finance
    Amount > 200,000              -> Day1: check-request email (Annus, Asad) — no budget cap needed |
                                      ladder continues in parallel until Checked By is filled |
                                      Director notice once fully checked (3 days later)

  Shared Services / Power House (05-PWH, 06-SHARED SERVICES-TECH):
    Amount <= 200,000             -> Day1: Irshad           | Day2: same          | Day3: Director, Finance
    Amount > 200,000              -> Day1: check-request email (Irshad) — no budget cap needed |
                                      ladder continues in parallel until Checked By is filled |
                                      Director notice once fully checked (3 days later)

  Shared Services - Admin (08-SHARED SERVICES-ADMIN):
    All amounts                   -> Day1: Naveed           | Day2: same          | Day3: Director, Finance

  IT (07-I.T.):
    Amount <= 100,000             -> Day1: Waqas            | Day2: same          | Day3: Director, Finance
    Amount > 100,000              -> Day1: check-request email (Waqas) — no budget cap needed |
                                      ladder continues in parallel until Checked By is filled |
                                      Director notice once fully checked (3 days later)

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
# TEST_MODE, PT1-only internal test run: every stage's real recipients keep
# their real NAME in the email (so you can tell who it's "for"), but the
# ADDRESS is redirected to whichever team member is standing in for that
# role this round — fill in the 4 real inboxes below.
#   stage 1 (Day 1, first-tier person)  -> TEST_STAGE_RECIPIENTS[1]
#   stage 2 (Day 2, HOD)                -> TEST_STAGE_RECIPIENTS[2]
#   stage 3 (Day 3, Finance / Imran)    -> TEST_STAGE_RECIPIENTS[3]  (you)
#   stage 4 (Day 4, Director)           -> TEST_STAGE_RECIPIENTS[4]  (your manager)
# TODO: paste in the 2 missing addresses (first-tier person, HOD) once you
# have them from your teammates.
TEST_STAGE_RECIPIENTS = {
    1: {"name": "First-tier tester",  "email": "abdul.razzaq@printechpackages.com"},
    2: {"name": "HOD tester",         "email": "Arbaaz.shakir@printechpackages.com"},
    3: {"name": "Finance tester",     "email": "yusra.faisal@printechpackages.com"},  # you, standing in for Imran
    4: {"name": "Director tester",    "email": "erp.support@printechpackages.com"},           # your manager
}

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
TEST_UNIT_FILTER = "PT1"  # internal test round: only PT1 is parsed/tracked/
                          # emailed this run (everything else in the file is
                          # ignored entirely). Set back to None to process
                          # every unit as normal. See COST_CENTER_MAP above
                          # for other valid values (PT2, PT3, SHARED, ADMIN, IT).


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
        "fixed":         {1: [NAVEED],       2: [NAVEED],              3: [IMRAN], 4: [ANAS]},
        "nonfixed_low":  {1: [NAVEED],       2: [NAVEED],              3: [IMRAN], 4: [ANAS]},
        "nonfixed_high": {1: [NAVEED],       2: [NAVEED],              3: [IMRAN], 4: [ANAS]},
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


# ══════════════════════════════════════════════════════════════════════════════
# BUDGET / OVERFLOW CONFIG  (manager's "limit exceeded" + "PO is Checked" rows)
#
# Each person/pair who is the standard Day-1 recipient for a tier has a cap
# on how much *currently-unapproved* PO value may sit with them. Per PO
# group this is evaluated FIFO by PO date: the oldest unapproved POs in a
# bucket stay "standard" first; once the running total would cross the
# limit, that PO and every PO after it (by date) become overflow and are
# excluded from the bucket's running total going forward (someone else now
# owns getting them moving). Once a PO is flagged overflow it is STICKY —
# it stays on that track for the rest of its life, even if the bucket later
# drops back under budget.
#
# overflow == "moved":   the PO is fully re-routed onto the target tier's
#                         standard escalation (Day1/3/4/10, using that
#                         tier's own recipients) — i.e. it behaves exactly
#                         like a PO that was always in `move_to`'s tier.
# overflow == "checked":  there's no one else to hand it to — the Day1
#                         recipient(s) must mark every line item's
#                         "Checked By" before anything else happens. No
#                         automated email goes out until that happens; once
#                         every item is checked, the PO gets ONE notice to
#                         the Director 3 calendar days after the check date
#                         (if it's still unapproved then), and nothing
#                         further after that.
# ══════════════════════════════════════════════════════════════════════════════

BUDGET_TIERS = {
    # (unit, budget_tier) -> {"limit": PKR cap, "overflow": "moved"|"checked", "move_to": target tier or None}
    ("PT1", "low"):  {"limit": 400_000,   "overflow": "moved",   "move_to": "mid"},
    ("PT1", "mid"):  {"limit": 1_000_000, "overflow": "checked", "move_to": None},
    ("PT2", "low"):  {"limit": 200_000,   "overflow": "moved",   "move_to": "mid"},
    ("PT2", "mid"):  {"limit": 400_000,   "overflow": "checked", "move_to": None},
    ("PT3", "low"):  {"limit": 500_000,   "overflow": "moved",   "move_to": "mid"},
    ("PT3", "mid"):  {"limit": 1_000_000, "overflow": "checked", "move_to": None},
    ("SHARED", "low"):         {"limit": 150_000,   "overflow": "checked", "move_to": None},
    ("IT", "low"):              {"limit": 287_550,   "overflow": "checked", "move_to": None},
    ("ADMIN", "fixed"):         {"limit": 2_011_600, "overflow": "checked", "move_to": None},
    ("ADMIN", "nonfixed_low"):  {"limit": 363_400,   "overflow": "checked", "move_to": None},
}

# Tiers with NO entry above (PT1/2/3 "high", SHARED/IT "high",
# ADMIN "nonfixed_high") carry no budget cap, so nothing can "cross" it —
# but these POs still need to go through the same checked track as the
# budget-forced ones. The Day-1 recipient(s) get the one-off "please check"
# email the first time the PO is seen in this tier (no budget crossing
# needed to trigger it), the normal ladder keeps escalating in parallel
# until every item is marked Checked By, and then the PO gets the same
# one-off Director notice 3 days later, regardless of amount. This set says
# which (unit, routing-tier) pairs get that unconditional check-request +
# Director-notice treatment.
# Per-person monthly approval thresholds (distinct from BUDGET_TIERS, which
# is the shared "unapproved PO" cap per tier/bucket). These are each HOD's
# own individual cap on how much THEY personally approve in a month —
# used only to show "approved so far / their own threshold" in emails.
# Keyed by unit -> {full name (matches the NAME dicts above) -> Rs amount}.
# ADMIN is special-cased separately below since Naveed has two different
# thresholds depending on Fixed/Non-Fixed.
INDIVIDUAL_THRESHOLDS = {
    "PT1":    {MUHAMMAD["name"]: 400_000, RAFAY["name"]: 500_000, IRSHAD["name"]: 500_000},
    "PT2":    {ARSALAN["name"]: 200_000, IRSHAD["name"]: 200_000, ALI_RAGHIB["name"]: 200_000},
    "PT3":    {TABISH["name"]: 500_000, ANNUS["name"]: 500_000, ASAD_S["name"]: 500_000},
    "SHARED": {IRSHAD["name"]: 150_000},
    "IT":     {WAQAS["name"]: 287_550},
}
# ADMIN: Naveed's individual threshold depends on the PO's Fixed/Non-Fixed
# type, same split as BUDGET_TIERS' ("ADMIN", "fixed") / ("ADMIN", "nonfixed_low").
INDIVIDUAL_THRESHOLDS_ADMIN_BY_TIER = {
    "fixed":        {NAVEED["name"]: 2_011_600},
    "nonfixed_low": {NAVEED["name"]: 363_400},
}


def _individual_thresholds_for(unit: str, tier: str) -> dict:
    """{recipient full name -> their own monthly approval threshold}, for this unit/tier."""
    if unit == "ADMIN":
        return INDIVIDUAL_THRESHOLDS_ADMIN_BY_TIER.get(tier, {})
    return INDIVIDUAL_THRESHOLDS.get(unit, {})


OPTIONAL_CHECK_TIERS = {
    ("PT1", "high"), ("PT2", "high"), ("PT3", "high"),
    ("SHARED", "high"), ("IT", "high"), ("ADMIN", "nonfixed_high"),
}

CHECKED_NOTICE_DELAY_DAYS = 3


def _is_fixed_po(fixed_type: str) -> bool:
    """
    True if the "Fixed Type" column marks this line as a Fixed PO.
    ASSUMPTION (please confirm against real data): the column holds the
    literal text "Fixed" for fixed POs and something else/blank otherwise.
    Adjust this if the real values look different once you see live data.
    """
    val = (fixed_type or "").strip().lower()
    return val == "fixed"


def _get_tier(unit: str, amount: float, fixed_type: str = "") -> str:
    if unit in ("PT1", "PT2", "PT3"):
        if amount <= 50_000:   return "low"
        if amount <= 200_000:  return "mid"
        return "high"
    elif unit == "SHARED":
        return "low" if amount <= 200_000 else "high"
    elif unit == "ADMIN":
        if _is_fixed_po(fixed_type):
            return "fixed"
        return "nonfixed_low" if amount <= 50_000 else "nonfixed_high"
    elif unit == "IT":
        return "low" if amount <= 100_000 else "high"
    return "high"


def _po_is_fully_checked(g: dict) -> bool:
    """
    True once EVERY line item on this PO has a non-blank "Checked By"
    (per your call: any single unchecked item means the PO isn't checked
    yet).
    """
    items = g.get("items") or []
    return bool(items) and all((it.get("checked_by") or "").strip() for it in items)


def _budget_bucket_key(g: dict) -> tuple:
    """
    Budget is monthly, not lifetime: each person's/pair's cap resets every
    calendar month, counting only the POs dated in that same month (e.g.
    December's budget only sums POs dated 1-30 Dec). The bucket is keyed
    by the PO's own date, so it never shifts once set.
    """
    return (g["unit"], g["budget_tier"], g["po_date"].year, g["po_date"].month)


def _overflow_one_round(pending_groups: list[dict]) -> dict:
    """
    One FIFO pass: for each (unit, budget_tier, year, month) bucket that
    has a configured budget, walk its POs oldest-PO-date-first and
    accumulate total_amount; the first PO that would push the running
    total past the limit — and every PO after it in date order — is
    flagged overflow and excluded from the running total from then on.
    Returns {po_no: "moved" | "checked"} for POs newly flagged this round.
    """
    by_bucket: dict[tuple, list] = {}
    for g in pending_groups:
        cfg = BUDGET_TIERS.get((g["unit"], g["budget_tier"]))
        if not cfg:
            continue  # no budget on this tier — handled via OPTIONAL_CHECK_TIERS only
        by_bucket.setdefault(_budget_bucket_key(g), []).append(g)

    newly_flagged: dict[str, str] = {}
    for bucket_key, groups in by_bucket.items():
        unit, budget_tier = bucket_key[0], bucket_key[1]
        cfg = BUDGET_TIERS[(unit, budget_tier)]
        running = 0.0
        for g in sorted(groups, key=lambda x: x["po_date"]):
            if running + g["total_amount"] > cfg["limit"]:
                newly_flagged[g["po_no"]] = cfg["overflow"]
                # Snapshot the numbers at the exact moment of overflow, for
                # display in the check-request email — this is the only
                # point where "limit" and "already consumed before this PO"
                # are both in scope together. Only meaningful for
                # overflow == "checked" (round 2 output); a "moved" PO
                # doesn't get a check-request email, so these are harmless
                # if overwritten by round 2's own flagging of the same PO.
                g["budget_limit"] = cfg["limit"]
                g["budget_consumed_before"] = running
            else:
                running += g["total_amount"]
    return newly_flagged


def _apply_budget_overflow(pending_groups: list[dict]) -> dict:
    """
    pending_groups: every PO group that is STILL on "standard" routing
    (i.e. not already sticky-flagged "checked" from a previous run), each
    carrying its "unit" and "budget_tier".

    Runs the FIFO budget check in two cascading rounds so that a PO moved
    off a "low" budget onto a tier's pair (e.g. Muhammad -> Rafay+Irshad)
    also counts toward THAT tier's own combined budget, and can itself tip
    it into the "checked" track:

      Round 1 ("moved" tiers): POs that cross their single-person budget
      are reassigned onto the paired tier (budget_tier/tier updated) and
      stay "standard" so they're eligible for round 2.

      Round 2 ("checked" tiers): re-grouped with the round-1 arrivals
      folded in, POs that cross the combined budget are flagged "checked"
      for good (sticky, terminal).

    Returns {po_no: "moved" | "checked"} — "moved" entries are informational
    (budget_tier/tier have already been updated on the group in place);
    "checked" entries are the ones the caller needs to act on (send the
    one-off check-request notice).
    """
    # Round 1
    round1_flags = _overflow_one_round(pending_groups)
    all_flags = dict(round1_flags)
    for po_no, mode in round1_flags.items():
        if mode != "moved":
            continue
        g = next(x for x in pending_groups if x["po_no"] == po_no)
        cfg = BUDGET_TIERS[(g["unit"], g["budget_tier"])]
        g["budget_tier"] = cfg["move_to"]
        g["tier"] = cfg["move_to"]

    # Round 2 — only POs not already terminal from round 1 are re-evaluated;
    # round-1 "moved" POs now sit in their new (reassigned) bucket.
    round2_candidates = [g for g in pending_groups if all_flags.get(g["po_no"]) != "checked"]
    round2_flags = _overflow_one_round(round2_candidates)
    for po_no, mode in round2_flags.items():
        all_flags[po_no] = mode  # "checked" always wins / overwrites a round-1 "moved"

    return all_flags


def _test_recipient_for_stage(stage: int) -> dict:
    """
    This test round maps by ROLE (stage), not by individual person:
    whoever is the real stage-1/2/3/4 recipient, the address goes to
    whichever teammate is standing in for that role (TEST_STAGE_RECIPIENTS).
    """
    return TEST_STAGE_RECIPIENTS.get(stage, TEST_STAGE_RECIPIENTS[1])


def _get_stage_recipients(unit: str, tier: str, stage: int) -> list[dict]:
    """Recipients for a given unit/tier at a given escalation stage (1-4)."""
    if TEST_MODE:
        if stage < 1:
            return []
        try:
            real = ROUTING[unit][tier][stage]
        except KeyError:
            return []
        # Keep the real person's name (so the email text/subject still shows
        # who it's "for"), but redirect the address to whichever teammate is
        # standing in for this stage's role this test round. If a stage has
        # 2 real recipients (e.g. an HOD pair), both get the same test
        # address — _send_to_recipients dedupes it to one email, with both
        # real names still shown in the joint greeting.
        test_recipient = _test_recipient_for_stage(stage)
        return [
            {"name": r["name"], "email": test_recipient["email"]}
            for r in real
        ]
    try:
        return ROUTING[unit][tier][stage]
    except KeyError:
        return []


# ── Day helpers ───────────────────────────────────────────────────────────────

def _stage_for_days(days_pending: int) -> int:
    """
    Map elapsed calendar days to an escalation stage — internal test
    round: Day 1 -> stage 1, Day 2 -> stage 2, Day 3 -> stage 3,
    Day 4 -> stage 4 (production matrix is Day 1/3/4/10; restore that
    before going live — see the commented-out block below).
    """
    if days_pending >= 4:
        return 4
    if days_pending >= 3:
        return 3
    if days_pending >= 2:
        return 2
    if days_pending >= 1:
        return 1
    return 0
    # Production matrix (Day 1/3/4/10) — restore this when done testing:
    # if days_pending >= 10:
    #     return 4
    # if days_pending >= 4:
    #     return 3
    # if days_pending >= 3:
    #     return 2
    # if days_pending >= 1:
    #     return 1
    # return 0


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
                tier            VARCHAR(20),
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
                ADD COLUMN IF NOT EXISTS day4_sent_at           TIMESTAMP,
                ADD COLUMN IF NOT EXISTS day4_recipients        TEXT,
                ADD COLUMN IF NOT EXISTS first_seen_at          DATE DEFAULT CURRENT_DATE,
                ADD COLUMN IF NOT EXISTS budget_tier             VARCHAR(20),
                ADD COLUMN IF NOT EXISTS routing_mode            VARCHAR(10) NOT NULL DEFAULT 'standard',
                ADD COLUMN IF NOT EXISTS check_request_sent_at   TIMESTAMP,
                ADD COLUMN IF NOT EXISTS checked_at              DATE,
                ADD COLUMN IF NOT EXISTS checked_notice_sent_at  TIMESTAMP,
                ADD COLUMN IF NOT EXISTS escalation_final        BOOLEAN NOT NULL DEFAULT FALSE,
                ALTER COLUMN tier TYPE VARCHAR(20)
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
    Return {po_no: {...}} for every PO not yet marked approved. Fields:

    `tier` is the ROUTING-lookup tier — whatever was locked in the first
    time this PO was seen, EXCEPT that a "moved" PO has this overridden to
    its target tier (e.g. a PT1 "low" PO that blew Muhammad's budget has
    tier="mid" here, so it's routed exactly like a normal mid-tier PO).
    It is NOT recomputed from today's amount, so a later edit to the PO
    can't bump it into a different tier mid-escalation.

    `budget_tier` is the PO's own amount/type bucket (low/mid/high,
    fixed/nonfixed_...) — used to group it for budget-overflow purposes.
    This stays the PO's real bucket even after it's "moved" elsewhere.

    `routing_mode` is "standard", "moved" or "checked" — sticky once it
    leaves "standard" (see BUDGET_TIERS docstring above).

    `checked_at` / `checked_notice_sent_at` / `escalation_final` track the
    "PO is Checked" fast-track: the date every item first had a Checked By
    name, when the resulting one-off Director notice was sent, and whether
    this PO's automated escalation is done for good (no more emails ever).

    `first_seen_at` is the date this job first noticed the PO unapproved.
    It's no longer used to compute escalation stage and is kept only as
    historical metadata.
    """
    engine = get_engine()
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT po_no, current_stage, tier, unit, first_seen_at, "
            "budget_tier, routing_mode, check_request_sent_at, checked_at, "
            "checked_notice_sent_at, escalation_final "
            "FROM tech_po_tracking WHERE approved_at IS NULL"
        )).fetchall()
    return {
        r[0]: {
            "stage": r[1], "tier": r[2], "unit": r[3], "first_seen_at": r[4],
            "budget_tier": r[5], "routing_mode": r[6], "check_request_sent_at": r[7],
            "checked_at": r[8], "checked_notice_sent_at": r[9], "escalation_final": r[10],
        }
        for r in rows
    }


def _upsert_tracking_base(g: dict):
    """
    Insert a tracking row for a newly-seen PO, or refresh its amount/
    supplier/budget-overflow state if it already exists. tier/budget_tier/
    routing_mode are only ever written here from what's already been
    decided for `g` this run (fresh for a new PO, carried forward sticky
    for a tracked one) — see send_unapproved_tech_po_alerts.
    """
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(text("""
            INSERT INTO tech_po_tracking
                (po_no, cost_center, unit, tier, budget_tier, routing_mode, amount, po_date, supplier)
            VALUES
                (:po_no, :cost_center, :unit, :tier, :budget_tier, :routing_mode, :amount, :po_date, :supplier)
            ON CONFLICT (po_no) DO UPDATE SET
                amount       = EXCLUDED.amount,
                supplier     = EXCLUDED.supplier,
                tier         = EXCLUDED.tier,
                budget_tier  = EXCLUDED.budget_tier,
                routing_mode = EXCLUDED.routing_mode,
                updated_at   = NOW()
        """), {
            "po_no":        g["po_no"],
            "cost_center":  g["cost_center"],
            "unit":         g["unit"],
            "tier":         g["tier"],
            "budget_tier":  g["budget_tier"],
            "routing_mode": g["routing_mode"],
            "amount":       g["total_amount"],
            "po_date":      g["po_date"],
            "supplier":     g["supplier"],
        })
        conn.commit()


def _mark_checked(po_no: str, checked_date):
    """Record the date every line item on this PO first had a Checked By name."""
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(text("""
            UPDATE tech_po_tracking
            SET checked_at = :checked_date, updated_at = NOW()
            WHERE po_no = :po_no AND checked_at IS NULL
        """), {"po_no": po_no, "checked_date": checked_date})
        conn.commit()


def _mark_check_requested(po_no: str):
    """Record that the one-off 'this PO needs your Checked By' request has gone out."""
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(text("""
            UPDATE tech_po_tracking
            SET check_request_sent_at = NOW(),
                updated_at = NOW()
            WHERE po_no = :po_no
        """), {"po_no": po_no})
        conn.commit()


def _send_checked_notice(po_no: str, recipients: list[dict]):
    """Record that the one-off post-check Director notice went out, and close the PO out for good."""
    engine = get_engine()
    names = ", ".join(r["name"] for r in recipients) if recipients else None
    with engine.connect() as conn:
        conn.execute(text("""
            UPDATE tech_po_tracking
            SET checked_notice_sent_at = NOW(),
                escalation_final = TRUE,
                day3_sent_at = NOW(),
                day3_recipients = :names,
                updated_at = NOW()
            WHERE po_no = :po_no
        """), {"po_no": po_no, "names": names})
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
#  20  Fixed Type    21  Checked By (NEW - added by manager, Dec 2026)
#
# Unapproved = ApprovedBy (col 12) is blank. "Checked By" (col 21) is a
# per-line-item field; a PO only counts as "checked" once every one of its
# item lines carries a name there (see _po_is_fully_checked).
# Supplier group header rows: "XXXXXXXX - Supplier Name" in col 0, sparse row
#
# NOTE: unlike the old version, this no longer filters by a fixed "3+ days"
# cutoff — it returns EVERY currently-unapproved item line, regardless of
# age, because escalation stage is now computed per-PO from its own PO date.

def _parse_tech_po_log(filepath: str, current_year: int = None, current_month: int = None):
    """
    Returns (rows, approved_this_month):
      - rows: list of dicts, one per unapproved item line (any age).
      - approved_this_month: {raw ApprovedBy name -> sum of Amount} for every
        line item that IS approved and whose PO Date falls in
        (current_year, current_month). Used to show each HOD how much
        they've personally approved so far this month. Pass current_year/
        current_month=None to skip this accumulation (returns {}).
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
    approved_this_month: dict[str, float] = {}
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
            # Approved line — doesn't count toward any unapproved bucket,
            # but tally it against the approver's personal monthly total
            # (used for the "how much has each HOD approved this month"
            # line in the overflow/check-request emails).
            if (
                current_year is not None
                and current_month is not None
                and current_po_date is not None
                and current_po_date.year == current_year
                and current_po_date.month == current_month
            ):
                approved_this_month[approved_by] = (
                    approved_this_month.get(approved_by, 0.0) + _fv(row, 10)
                )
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
            "fixed_type":  _sv(row, 20),
            "checked_by":  _sv(row, 21),
        })

    return rows, approved_this_month


def _approved_amount_for(approved_this_month: dict, recipient_name: str) -> float:
    """
    Matches a recipient's full name (e.g. "Abdul Rafay", "Irshad Hasan")
    against however their name is written in the ERP's ApprovedBy column
    (often just a first/short name, e.g. "Rafay", "Irshad") by checking for
    a shared whole word, and sums every matching entry.
    """
    recipient_words = {w.lower() for w in recipient_name.split()}
    total = 0.0
    for raw_name, amount in approved_this_month.items():
        raw_words = {w.lower() for w in raw_name.split()}
        if recipient_words & raw_words:
            total += amount
    return total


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
    ("ADMIN",  "fixed"):         "Fixed PO - All Amounts",
    ("ADMIN",  "nonfixed_low"):  "Non-Fixed PO - Amount \u2264 Rs. 50,000",
    ("ADMIN",  "nonfixed_high"): "Non-Fixed PO - Amount > Rs. 50,000",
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
    ("PO Amount (PKR)",   "po_amount"),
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
                # PO Amount = PO Qty × Rate (the full PO-level value).
                "po_amount":    it["po_qty"] * it["rate"],
                # MRN Total = MRN Qty × Rate (what's actually been received so far).
                "mrn_total":    it["mrn_qty"] * it["rate"],
            })

    headers = [h for h, _ in EXCEL_COLUMNS]
    keys    = [k for _, k in EXCEL_COLUMNS]
    df = pd.DataFrame(rows, columns=keys)
    df.columns = headers

    # Totals row across the quantity/amount columns.
    totals = {h: "" for h in headers}
    totals["PO No."] = "TOTAL"
    for h, k in [("PO Qty", "po_qty"), ("MRN Qty", "mrn_qty"), ("Bal. Qty", "bal_qty"), ("PO Amount (PKR)", "po_amount"), ("MRN Total (PKR)", "mrn_total")]:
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
        if key == "po_amount":    return _fmt(it["po_qty"] * it["rate"])
        if key == "mrn_total":    return _fmt(it["mrn_qty"] * it["rate"])
        return "-"

    numeric_keys = {"days_pending", "po_qty", "mrn_qty", "bal_qty", "rate", "po_amount", "mrn_total"}

    body_rows = []
    row_idx = 0
    totals = {"po_qty": 0.0, "mrn_qty": 0.0, "bal_qty": 0.0, "po_amount": 0.0, "mrn_total": 0.0}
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
            totals["po_amount"] += (it["po_qty"] or 0) * (it["rate"] or 0)
            totals["mrn_total"] += (it["mrn_qty"] or 0) * (it["rate"] or 0)

    totals_cells = []
    for h, key in EXCEL_COLUMNS:
        if key == "po_no":
            val = "TOTAL"
        elif key in totals:
            val = _fmtf(totals[key]) if key not in ("po_amount", "mrn_total") else _fmt(totals[key])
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
    recipients: list[dict] = None,
    approved_this_month: dict = None,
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

        {_individual_approved_html(recipients, approved_this_month, tier_limit=BUDGET_TIERS.get((unit, tier), {}).get("limit"), individual_limits=_individual_thresholds_for(unit, tier))}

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


def _get_checked_notice_recipients() -> list[dict]:
    """Recipient(s) for the one-off 'checked, still unapproved 3 days later' notice: always the Director."""
    if TEST_MODE:
        return [{"name": ANAS["name"], "email": _test_recipient_for_stage(4)["email"]}]
    return [ANAS]


def _individual_approved_html(
    recipients: list[dict],
    approved_this_month: dict,
    tier_limit: float = None,
    individual_limits: dict = None,
) -> str:
    """
    'Approved this month so far' line, one amount per recipient, for a
    joint email — so each HOD can see both the combined overflow AND
    their own personal running total since the start of the month,
    against their OWN individual threshold (INDIVIDUAL_THRESHOLDS) —
    not the shared tier budget, since each person on a tier can have a
    different personal cap (e.g. PT1: Muhammad 400k, Rafay/Irshad 500k).

    individual_limits: {recipient name -> their own threshold}, from
    _individual_thresholds_for(unit, tier). Falls back to tier_limit
    (the shared BUDGET_TIERS cap) for any recipient with no individual
    threshold on file. If neither is available, shows the amount alone.

    Returns "" if there's nothing to show (no recipients / no data).
    """
    if not recipients or approved_this_month is None:
        return ""
    individual_limits = individual_limits or {}
    parts = []
    for r in recipients:
        amt = _approved_amount_for(approved_this_month, r["name"])
        limit = individual_limits.get(r["name"], tier_limit)
        if limit is not None:
            parts.append(f'{r["name"]}: <strong>Rs. {amt:,.0f}</strong> / Rs. {limit:,.0f}')
        else:
            parts.append(f'{r["name"]}: <strong>Rs. {amt:,.0f}</strong> (no cap on file)')
    if not parts:
        return ""
    return (
        f'<div style="margin-top:8px; font-size:12.5px; color:#5c4000;">'
        f'Approved this month so far (since the 1st) — {" | ".join(parts)}'
        f'</div>'
    )


def _build_check_request_email_html(
    recipient_name: str,
    g: dict,
    unit: str,
    as_on: str,
    recipients: list[dict] = None,
    approved_this_month: dict = None,
) -> str:
    """
    The one-off notice sent the moment a PO needs its "Checked By" review —
    either because it crossed its monthly budget and moved onto the
    "checked" track (routing_mode == "checked"), or because it's simply in
    a no-cap/optional-fast-track tier (OPTIONAL_CHECK_TIERS) where every PO
    needs checking regardless of amount. Tells the recipient(s) this PO
    needs every line item marked Checked By, and that it'll go straight to
    the Director if it's still unapproved {CHECKED_NOTICE_DELAY_DAYS} days
    after that. The reason given for WHY it needs checking differs between
    the two cases — a no-cap tier never "exceeds a budget", there isn't one.
    For the budget-overflow case, also shows the tier's monthly limit and
    how much was already unapproved before this PO (snapshotted onto the
    group by _overflow_one_round at the exact moment it was flagged).
    """
    unit_label = UNIT_LABELS.get(unit, unit)
    display_groups = _filter_zero_rate_for_display([g])
    table_html = _build_po_table_html(display_groups) if display_groups else ""

    if g.get("routing_mode") == "checked":
        limit = g.get("budget_limit")
        consumed_before = g.get("budget_consumed_before")
        if limit is not None and consumed_before is not None:
            total_with_this_po = consumed_before + g["total_amount"]
            over_by = total_with_this_po - limit
            reason_html = (
                f'PO <strong>{g["po_no"]}</strong> ({unit_label}) has pushed this month\'s unapproved-PO '
                f'total past the budget for your tier.'
                f'<div style="margin-top:8px; font-size:12.5px; color:#5c4000;">'
                f'Monthly budget for your tier: <strong>Rs. {limit:,.0f}</strong><br>'
                f'Already unapproved this month (before this PO): <strong>Rs. {consumed_before:,.0f}</strong><br>'
                f'This PO: <strong>Rs. {g["total_amount"]:,.0f}</strong><br>'
                f'Total if this PO is included: <strong>Rs. {total_with_this_po:,.0f}</strong> '
                f'(over budget by <strong>Rs. {over_by:,.0f}</strong>)'
                f'</div>'
                f'{_individual_approved_html(recipients, approved_this_month, tier_limit=limit, individual_limits=_individual_thresholds_for(unit, g["tier"]))}'
            )
        else:
            # Shouldn't normally happen for routing_mode == "checked", but
            # don't let a missing snapshot break the email — fall back to
            # the plain statement with no numbers.
            reason_html = (
                f'PO <strong>{g["po_no"]}</strong> ({unit_label}) has pushed this month\'s unapproved-PO '
                f'total past the budget for your tier.'
            )
    else:
        reason_html = (
            f'PO <strong>{g["po_no"]}</strong> ({unit_label}) is above this tier\'s threshold and '
            f'requires review regardless of this month\'s unapproved-PO total — this tier has no '
            f'monthly budget cap.'
            f'{_individual_approved_html(recipients, approved_this_month, individual_limits=_individual_thresholds_for(unit, g["tier"]))}'
        )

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
        <div style="background-color:#fdf3e7; border-left:4px solid #b4720c; padding:10px 14px; margin-bottom:16px; font-size:13px; color:#5c4000;">
          {reason_html} Kindly mark <strong>Checked By</strong> on
          every item of this PO once reviewed. If it is still
          <strong style="color:#8a1f1f;">Un-Approved</strong> {CHECKED_NOTICE_DELAY_DAYS} days after
          it is fully checked, it will be escalated directly to the Director.
        </div>
        <p>As on <strong>{as_on}</strong>.</p>
        {table_html}
        <br>
        <p>Regards,<br><strong>PTP</strong></p>
        <p class="footer-note">This is an automated alert generated by PTP AI. Please do not reply to this email.</p>
      </td>
    </tr>
  </table>
</body>
</html>"""


def _build_checked_notice_email_html(recipient_name: str, g: dict, unit: str, checked_at, as_on: str) -> str:
    """
    The single notice sent once a 'PO is Checked' PO is still unapproved
    CHECKED_NOTICE_DELAY_DAYS after every item on it was marked Checked By.
    Reuses the same PO table as the normal stage emails.
    """
    unit_label = UNIT_LABELS.get(unit, unit)
    display_groups = _filter_zero_rate_for_display([g])
    table_html = _build_po_table_html(display_groups) if display_groups else ""
    checked_label = checked_at.strftime("%d-%b-%Y") if checked_at else "-"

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
        <div style="background-color:#fdf3e7; border-left:4px solid #b4720c; padding:10px 14px; margin-bottom:16px; font-size:13px; color:#5c4000;">
          PO <strong>{g["po_no"]}</strong> ({unit_label}) was checked and marked by the
          concerned approver(s) on <strong>{checked_label}</strong> and remains
          <strong style="color:#8a1f1f;">Un-Approved</strong> {CHECKED_NOTICE_DELAY_DAYS} days later.
          It is being escalated directly to you as the Director.
        </div>
        <p>Kindly review and approve at your earliest, as on <strong>{as_on}</strong>.</p>
        {table_html}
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
    """
    Sends ONE joint email with every recipient on the To: line together
    (so a pair like Abdul Rafay + Irshad both see each other on the same
    email and are "in the loop" — not two separate, private emails).
    Still dedupes by address first.
    """
    # Deduplicate by email address
    seen = set()
    unique = []
    for r in recipients:
        if r["email"].lower() not in seen:
            seen.add(r["email"].lower())
            unique.append(r)

    if not unique:
        return [], []

    to_addresses = [r["email"] for r in unique]
    try:
        msg = MIMEMultipart()
        msg["From"]    = EMAIL_ADDRESS
        msg["To"]      = ", ".join(to_addresses)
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
            server.sendmail(EMAIL_ADDRESS, to_addresses, msg.as_string())
        sent = to_addresses
        names_str = ", ".join(f"{r['name']} <{r['email']}>" for r in unique)
        logger.info(f"[tech_po_alerts] Sent joint email to {names_str}")
        failed = []
    except Exception as e:
        sent, failed = [], to_addresses
        logger.error(f"[tech_po_alerts] Failed to send joint email to {', '.join(to_addresses)}: {e}")
    return sent, failed


def _joint_greeting_name(recipients: list[dict]) -> str:
    """'Abdul Rafay / Irshad Hasan' style greeting for a joint email."""
    seen = set()
    unique_names = []
    for r in recipients:
        if r["name"] not in seen:
            seen.add(r["name"])
            unique_names.append(r["name"])
    return " / ".join(unique_names)


# ══════════════════════════════════════════════════════════════════════════════
# MAIN ENTRY POINT
# ══════════════════════════════════════════════════════════════════════════════

def send_unapproved_tech_po_alerts(test_filepath: str = None, test_today=None):
    """
    Entry point called by APScheduler every weekday (Mon-Fri) at 3:00 PM PKT.

    test_filepath / test_today (TESTING ONLY — leave None in production):
    the scheduler never passes these, so production behaviour is unchanged.
    For manual edge-case testing, pass:
      - test_filepath: path to a throwaway .xls/.xlsx you built by hand with
        fake PO numbers (e.g. "TEST-0001") and fake cost centers/amounts, so
        you can freely construct the amount bands, Fixed/Non-Fixed split,
        and "Checked By" states you want to exercise, without touching the
        real ERP export.
      - test_today: a `date` to pretend "today" is, so you can test the
        Day 1 / Day 3 / Day 4 / Day 10 stage boundaries by just setting a
        PO Date far enough in the past in your test file, instead of
        waiting 10 real calendar days. Defaults to the real today.
    Use fake PO numbers that can't collide with anything in tech_po_tracking
    for real POs — the stage/routing_mode state is persisted per PO No., so
    a reused real PO number would corrupt that PO's real escalation history.

    1. Parse tech PO log -> every currently-unapproved line item (any age)
    2. Group by PO No., compute total amount, Fixed/Non-Fixed bucket, and
       calendar days pending
    3. Compare against tech_po_tracking in Postgres:
         - POs that were tracked+open but have now disappeared -> approved
    4. Resolve routing for every PO:
         - carry forward sticky routing_mode/budget_tier/tier for POs
           already flagged "moved" or "checked" in a previous run
         - for everything still "standard", run the FIFO budget check
           (_apply_budget_overflow) and flag any new overflow
         - for POs eligible for the optional (unconditional) check
           fast-track, see if every item is now Checked By'd
    5. For "checked"-track POs (budget-forced or optional-fast-track-fired):
       no day-based ladder — just the one Director notice
       CHECKED_NOTICE_DELAY_DAYS after the check date, then done for good.
    6. For "standard"/"moved" POs: the existing day-based 4-stage ladder,
       using the tier that's actually in effect (overridden to the target
       tier for "moved" POs).
    7. Log every stage transition / checked notice for the Power BI dashboard.
    """
    today  = test_today if test_today is not None else datetime.now().date()
    as_on  = today.strftime("%d/%m/%Y")

    logger.info(f"[tech_po_alerts] Job started — {as_on}" + (" [TEST RUN]" if test_filepath or test_today else ""))

    if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
        logger.error("[tech_po_alerts] Email credentials not configured. Aborting.")
        return

    filepath = test_filepath or os.path.join(ERP_REPORTS_BASE_PATH, TECH_PO_FILE)
    if not os.path.exists(filepath):
        logger.error(f"[tech_po_alerts] File not found: {filepath}")
        return

    create_tech_po_tables()

    # ── 1. Parse ──────────────────────────────────────────────────────────
    try:
        all_rows, approved_this_month = _parse_tech_po_log(
            filepath, current_year=today.year, current_month=today.month
        )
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
                "fixed_type":   row["fixed_type"],
                "total_amount": 0.0,
                "items":        [],
            }
        po_map[key]["items"].append(row)
        po_map[key]["total_amount"] += row["amount"]
        if row["po_date"] < po_map[key]["po_date"]:
            po_map[key]["po_date"] = row["po_date"]
        if not po_map[key]["supplier"] and row["supplier"]:
            po_map[key]["supplier"] = row["supplier"]
        if not po_map[key]["fixed_type"] and row["fixed_type"]:
            po_map[key]["fixed_type"] = row["fixed_type"]

    tracking_map = _get_tracking_map()

    for g in po_map.values():
        # Stage is driven directly by the PO's real age — the backlog is
        # expected to be cleared before go-live, so a genuinely 10+ day old
        # PO correctly escalates straight to the Director on day one.
        g["days_pending"] = _days_between(g["po_date"], today)
        g["stage"] = _stage_for_days(g["days_pending"])
        g["fully_checked"] = _po_is_fully_checked(g)

        tracked = tracking_map.get(g["po_no"])
        if tracked and tracked.get("routing_mode") in ("moved", "checked"):
            # Sticky — this PO already left "standard" routing in a past
            # run and stays on that track for life, even if its budget
            # bucket later drops back under the limit.
            g["budget_tier"]   = tracked["budget_tier"]
            g["routing_mode"]  = tracked["routing_mode"]
            g["tier"]          = tracked["tier"]
        else:
            # Either brand new, or still "standard" as of the last run —
            # bucket membership is locked in the first time we see the PO
            # (not recomputed from today's amount) so a later edit can't
            # silently move it to a different bucket mid-escalation.
            if tracked and tracked.get("budget_tier"):
                g["budget_tier"] = tracked["budget_tier"]
            else:
                g["budget_tier"] = _get_tier(g["unit"], g["total_amount"], g["fixed_type"])
            g["routing_mode"] = "standard"
            g["tier"] = g["budget_tier"]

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

    # ── 4. Budget-overflow pass (FIFO by PO date, within still-standard POs) ─
    # Monthly budgets: each bucket only sums POs dated within the same
    # calendar month (see _budget_bucket_key). "moved" reassigns budget_tier
    # /tier in place and stays "standard" (so it's checked against the
    # receiving tier's own budget too); "checked" is terminal.
    pending = [g for g in po_map.values() if g["routing_mode"] == "standard"]
    overflow_flags = _apply_budget_overflow(pending)
    newly_checked: list[dict] = []   # POs that just crossed into "checked" THIS run
    for po_no, mode in overflow_flags.items():
        g = po_map[po_no]
        if mode == "checked":
            g["routing_mode"] = "checked"
            newly_checked.append(g)
        logger.info(
            f"[tech_po_alerts] PO {po_no} ({g['unit']}/{g['budget_tier']}, "
            f"Rs. {g['total_amount']:,.0f}) crossed its monthly budget -> {mode}"
        )

    # Persist bucket membership / routing_mode for every open PO before
    # working out what (if anything) needs to go out this run.
    for g in po_map.values():
        _upsert_tracking_base(g)

    # ── 5. "Checked" track — a one-off "please check" request, then (once
    #        every item is marked) no ladder, just the one post-check notice ─
    check_request_sends: list[dict] = []    # POs needing the "please check" email this run
    checked_notice_sends: list[dict] = []    # POs needing the post-check Director notice this run
    for g in po_map.values():
        tracked = tracking_map.get(g["po_no"])
        if tracked and tracked.get("escalation_final"):
            continue  # already fully resolved via the checked path — nothing more, ever

        on_checked_track = g["routing_mode"] == "checked"
        optional_fast_track = (g["unit"], g["tier"]) in OPTIONAL_CHECK_TIERS

        if not (on_checked_track or optional_fast_track):
            continue

        if (on_checked_track or optional_fast_track) and not (
            tracked and tracked.get("check_request_sent_at")
        ):
            # First time this PO is seen either forced onto the checked
            # track (budget crossed) or sitting in a no-cap/optional tier
            # (OPTIONAL_CHECK_TIERS) — either way it needs every item
            # Checked By before it can go to Director, so tell the tier's
            # usual recipient(s) to review and mark Checked By. No budget
            # crossing is required for the optional_fast_track case; being
            # in that tier is enough on its own.
            check_request_sends.append(g)

        checked_at = tracked.get("checked_at") if tracked else None
        if checked_at is None and g["fully_checked"]:
            _mark_checked(g["po_no"], today)
            checked_at = today
            logger.info(f"[tech_po_alerts] PO {g['po_no']} fully Checked By as of {today}.")

        if checked_at is None:
            # Still waiting to be checked at all (budget-forced or
            # optional-tier, same handling now) -> no further automated
            # email this run beyond the request above. The normal ladder
            # in step 6 keeps running for it in the meantime, unaffected.
            continue

        days_since_check = _days_between(checked_at, today)
        already_sent = bool(tracked and tracked.get("checked_notice_sent_at"))
        if not already_sent and days_since_check >= CHECKED_NOTICE_DELAY_DAYS:
            g["checked_at"] = checked_at
            checked_notice_sends.append(g)
        # else: checked but not yet CHECKED_NOTICE_DELAY_DAYS past it (or
        # the notice already went out) — budget-forced POs get no other
        # email in the meantime (blank Day1 in the matrix); optional-
        # fast-track POs are skipped from the normal ladder too, in step 6,
        # via the `checked_at and not checked_notice_sent_at` check there.

    # ── 6. Standard/"moved" ladder for everything else ──────────────────────
    buckets: dict[tuple, list] = {}       # (unit, tier, stage) -> [po groups]
    silent_advance: list[tuple] = []      # (po_no, stage) for empty-recipient stages
    checked_po_nos = {g["po_no"] for g in checked_notice_sends}

    for g in po_map.values():
        if g["routing_mode"] == "checked" or g["po_no"] in checked_po_nos:
            continue  # handled entirely by the checked-notice path above

        tracked = tracking_map.get(g["po_no"])
        if tracked and tracked.get("escalation_final"):
            continue
        if tracked and tracked.get("checked_at") and not tracked.get("checked_notice_sent_at"):
            # Optional-fast-track PO that's been checked and is waiting out
            # its 3-day clock (handled in step 5) — don't also run the
            # normal ladder for it this run.
            continue

        db_stage = tracked["stage"] if tracked else 0
        new_stage = g["stage"]

        if new_stage <= db_stage or new_stage < 1:
            continue  # nothing new to send for this PO on this run

        recipients = _get_stage_recipients(g["unit"], g["tier"], new_stage)
        if recipients:
            key = (g["unit"], g["tier"], new_stage)
            buckets.setdefault(key, []).append(g)
        else:
            silent_advance.append((g["po_no"], new_stage))

    for po_no, stage in silent_advance:
        _advance_stage(po_no, stage, [])

    total_sent = 0

    # ── 7a. Send the one-off "please check" requests (budget just crossed) ──
    for g in check_request_sends:
        recipients = _get_stage_recipients(g["unit"], g["tier"], 1)  # same people as the tier's normal Day-1/HOD
        if not recipients:
            continue
        unit_label = UNIT_LABELS.get(g["unit"], g["unit"])
        subject = f"Action Required (Checked By Needed): PO {g['po_no']} – {unit_label} – {as_on}"
        html = _build_check_request_email_html(
            _joint_greeting_name(recipients), g, g["unit"], as_on,
            recipients=recipients, approved_this_month=approved_this_month,
        )
        sent, _ = _send_to_recipients(recipients, subject, html)
        total_sent += len(sent)
        _log_escalation(g["po_no"], 1, recipients)
        _mark_check_requested(g["po_no"])

    # ── 7b. Send the checked-track post-check Director notices ──────────────
    checked_recipients = _get_checked_notice_recipients()
    for g in checked_notice_sends:
        subject = f"Action Required (Checked - Escalated to Director): PO {g['po_no']} – {UNIT_LABELS.get(g['unit'], g['unit'])} – {as_on}"
        html = _build_checked_notice_email_html(
            _joint_greeting_name(checked_recipients), g, g["unit"], g["checked_at"], as_on
        )
        sent, _ = _send_to_recipients(checked_recipients, subject, html)
        total_sent += len(sent)
        _log_escalation(g["po_no"], 3, checked_recipients)
        _send_checked_notice(g["po_no"], checked_recipients)

    # ── 7c. Send the standard/moved-tier ladder emails ──────────────────────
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
            # One joint email to every recipient in this bucket, so a
            # multi-person stage (e.g. a mid-tier HOD pair) sees each
            # other on the same email instead of getting separate ones.
            html = _build_email_body_html(
                _joint_greeting_name(recipients), display_po_groups, unit, tier, stage, as_on,
                recipients=recipients, approved_this_month=approved_this_month,
            )
            sent, _ = _send_to_recipients(recipients, subject, html)
            total_sent += len(sent)

        for g in po_groups:
            _log_escalation(g["po_no"], stage, recipients)
            _advance_stage(g["po_no"], stage, recipients)

    logger.info(
        f"[tech_po_alerts] Done. Total emails sent: {total_sent} "
        f"(check-requests: {len(check_request_sends)}, checked-notices: {len(checked_notice_sends)})."
    )