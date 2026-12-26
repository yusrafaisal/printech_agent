"""
jobs/gate_pass_alert.py

Daily scheduled job (NOT event-triggered like daily_complaints.py, since the
condition we care about — "still no GRN after 3+ days" — can become true purely
from the passage of time, even if the source file hasn't changed that day).

Reads the "GATE PASS AND GRN COMPARISION" report, finds gate passes where:
  - Column M (REf # (GRN)) is still blank, AND
  - The gate pass date is 3 or more days before today

...and emails them, split by section header (PT-1 / PT-2 / PT-3 / TECH), to
that unit's recipient list. First alert fires once a gate pass crosses the
3-day-overdue mark; if it's STILL blank, it's re-alerted every other day
after that (day 3, day 5, day 7, ...) until column M finally gets a GRN
reference — at which point it naturally stops appearing in the blank-GRN
set and is dropped from the "last alerted" record. A persisted JSON file
tracks, per GPI No., the date it was last alerted on, so the 2-day spacing
survives restarts.

Intended to be registered with APScheduler as a daily cron job at 15:00
(see `if __name__ == "__main__"` block at the bottom for a standalone example,
or import `run_gate_pass_check` into your existing scheduler module).
"""

import json
import logging
import os
import smtplib
import threading
from datetime import date, datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import pandas as pd

from config import EMAIL_ADDRESS, EMAIL_PASSWORD, EMAIL_SMTP_HOST, EMAIL_SMTP_PORT

logger = logging.getLogger(__name__)
_run_lock = threading.Lock()

# ── Config ────────────────────────────────────────────────────────────────────

# Confirmed via `net use Z:` — the real share name has TWO spaces between
# "ERP" and "Reports" (not one), which is why an earlier UNC guess failed.
# Using the UNC path (not the Z: drive letter) because this job runs under
# an NSSM service, which runs in its own Windows session — Z: is only
# mapped in the interactive Administrator desktop session, not the
# service's session, so the drive letter isn't visible there.
GATEPASS_FILE = r"\\192.168.40.9\ERP  Reports\fin_gatepass_comp.xls"

MIN_DAYS_OVERDUE = 3       # first alert fires once a gate pass is this many days old
RESEND_INTERVAL_DAYS = 2  # after that, re-alert every N days until GRN is filled in

RECIPIENTS = {
    "PT-1": [
        # {"name": "Abdul Qayyum", "email": "abdul.qayyum@printechpackages.com"},
        # {"name": "Fazal Wahab",  "email": "store.gravure@printechpackages.com"},
        # {"name": "Ali Rehman",   "email": "ali.rehman@printechpackages.com"},
        {"name": "Basit Shakeel", "email": "erp.support@printechpackages.com"},
        {"name": "Yusra Faisal",  "email": "yusra.faisal@printechpackages.com"},  # testing
    ],
    "PT-2": [
        # {"name": "Abdul Qayyum", "email": "abdul.qayyum@printechpackages.com"},
        # {"name": "Shariq",       "email": "pt2@printechpackages.com"},
        # {"name": "Zuniar",       "email": "zunair@printechpackages.com"},
        {"name": "Basit Shakeel", "email": "erp.support@printechpackages.com"},
        {"name": "Yusra Faisal",  "email": "yusra.faisal@printechpackages.com"},  # testing
    ],
    "PT-3": [
        # {"name": "Abdul Qayyum",    "email": "abdul.qayyum@printechpackages.com"},
        # {"name": "Shahroz Ansari",  "email": "shahroz.ansari@printechpackages.com"},
        # {"name": "Muhammad Waseem", "email": "store.offset@printechpackages.com"},
        # {"name": "Hamid Ullah",     "email": "pt3store@printechpackages.com"},
        {"name": "Basit Shakeel", "email": "erp.support@printechpackages.com"},
        {"name": "Yusra Faisal",  "email": "yusra.faisal@printechpackages.com"},  # testing
    ],
    "TECH": [
        # {"name": "Abdul Qayyum",  "email": "abdul.qayyum@printechpackages.com"},
        # {"name": "Muhammad Haris","email": "mharis@printechpackages.com"},
        # {"name": "Izhar Ahmed",   "email": "izharahmed@printechpackages.com"},
        {"name": "Basit Shakeel", "email": "erp.support@printechpackages.com"},
        {"name": "Yusra Faisal",  "email": "yusra.faisal@printechpackages.com"},  # testing
    ],
}

# Section header labels as they appear in column A of the report (uppercased
# for comparison). Maps to the RECIPIENTS keys above.
SECTION_LABELS = {"PT-1", "PT-2", "PT-3", "TECH"}

# Stored in the repo root, same pattern as last_updated_*.txt files, but here
# it's a JSON object mapping GPI No. -> the date (YYYY-MM-DD) it was last
# alerted on, since each gate pass can be re-alerted multiple times (every
# RESEND_INTERVAL_DAYS) until its GRN is filled in — a simple "already sent"
# set isn't enough to support that.
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ALERTED_FILE = os.path.join(_BASE_DIR, "..", "alerted_gatepass_numbers.json")
ALERTED_FILE = os.path.normpath(ALERTED_FILE)

# Column positions (0-indexed), based on the report's header row:
# A=GPI No., B=Date, C=Code, D=Supplier, E/F=(blank), G=Area, H=Type,
# I=Vehicle #., J=DLV. By, K=(blank), L=Gatepass Quantity, M=REf # (GRN),
# N=GRN Qty, O=Diff. Qty
COL_MAP = {
    "gpi_no":        0,
    "date":          1,
    "code":          2,
    "supplier":      3,
    "area":          6,
    "type":          7,
    "vehicle":       8,
    "dlv_by":        9,
    "gatepass_qty":  11,
    "grn_ref":       12,
    "grn_qty":       13,
    "diff_qty":      14,
}
# ─────────────────────────────────────────────────────────────────────────────


def _read_alert_state() -> dict[int, date]:
    """Return {gpi_no: last_alerted_date}, or empty dict if no state yet."""
    try:
        if os.path.exists(ALERTED_FILE):
            with open(ALERTED_FILE) as f:
                raw = json.load(f)
            return {
                int(gpi_no): datetime.strptime(d, "%Y-%m-%d").date()
                for gpi_no, d in raw.items()
            }
    except Exception as e:
        logger.error(f"[gate_pass_alert] Failed to read alert-state file: {e}")
    return {}


def _write_alert_state(state: dict[int, date]):
    try:
        serializable = {str(gpi_no): d.strftime("%Y-%m-%d") for gpi_no, d in state.items()}
        with open(ALERTED_FILE, "w") as f:
            json.dump(serializable, f)
    except Exception as e:
        logger.error(f"[gate_pass_alert] Failed to write alert-state file: {e}")


def _parse_gate_pass(filepath: str) -> list[dict]:
    """
    Parse the "GATE PASS AND GRN COMPARISION" report.
    Tracks which section (PT-1 / PT-2 / PT-3 / TECH) each data row belongs to
    by watching for section-header rows (column A alone holding one of those
    labels), and tags every row beneath it with that section until the next
    header row is seen.
    Returns list of dicts, one per gate pass row.
    """
    df = pd.read_excel(filepath, engine="xlrd", header=None)

    rows = []
    current_section = None

    for i, row in df.iterrows():
        a_val = row.iloc[0]

        if pd.notna(a_val):
            label = str(a_val).strip().upper()
            if label in SECTION_LABELS:
                current_section = label
                continue
            if label == "GPI NO.":
                # The one real header row near the top of the sheet.
                continue

        gpi_raw = row.iloc[COL_MAP["gpi_no"]]
        if pd.isna(gpi_raw):
            continue

        gpi_str = str(gpi_raw).strip()
        if not gpi_str.isdigit():
            continue

        if current_section is None:
            # Data row encountered before any section header — shouldn't
            # happen in a well-formed report, but skip defensively rather
            # than mis-file it.
            logger.warning(f"[gate_pass_alert] GPI {gpi_str} has no section — skipping.")
            continue

        def _s(col_key):
            val = row.iloc[COL_MAP[col_key]]
            if pd.isna(val):
                return ""
            if hasattr(val, "strftime"):
                return val.strftime("%d-%m-%Y")
            return str(val).strip()

        # Parse the gate pass date (needed for the 3-day check)
        date_raw = row.iloc[COL_MAP["date"]]
        trans_date = None
        if pd.notna(date_raw):
            if hasattr(date_raw, "date"):
                trans_date = date_raw.date()
            else:
                for fmt in ("%d-%m-%Y", "%d/%m/%Y"):
                    try:
                        trans_date = datetime.strptime(str(date_raw).strip(), fmt).date()
                        break
                    except ValueError:
                        continue

        rows.append({
            "gpi_no":        int(gpi_str),
            "date":          _s("date"),
            "trans_date":    trans_date,
            "code":          _s("code"),
            "supplier":      _s("supplier"),
            "area":          _s("area"),
            "type":          _s("type"),
            "vehicle":       _s("vehicle"),
            "dlv_by":        _s("dlv_by"),
            "gatepass_qty":  _s("gatepass_qty"),
            "grn_ref":       _s("grn_ref"),
            "section":       current_section,
        })

    return rows


def _is_overdue(record: dict, today: date) -> bool:
    """GRN ref blank AND gate pass date is 3+ days old (regardless of past alerts)."""
    if record["grn_ref"] != "":
        return False
    if record["trans_date"] is None:
        # Can't evaluate age without a date — skip rather than guess.
        return False
    return (today - record["trans_date"]).days >= MIN_DAYS_OVERDUE


def _should_alert(record: dict, today: date, state: dict[int, date]) -> bool:
    """
    True if this gate pass is overdue AND either:
      - it's never been alerted on before, or
      - it was last alerted RESEND_INTERVAL_DAYS or more days ago.
    This is what gives the "every other day until resolved" behavior.
    """
    if not _is_overdue(record, today):
        return False
    last_alerted = state.get(record["gpi_no"])
    if last_alerted is None:
        return True
    return (today - last_alerted).days >= RESEND_INTERVAL_DAYS


def _build_email_html(recipient_name: str, records: list[dict], section: str, as_on: str) -> str:
    table_rows = ""
    today = date.today()
    for r in records:
        days_overdue = (today - r["trans_date"]).days if r["trans_date"] else "—"
        table_rows += f"""
        <tr>
          <td style="padding:6px 8px;border:1px solid #ddd;">{r["gpi_no"]}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;">{r["date"]}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;">{r["code"]}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;">{r["supplier"]}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;">{r["area"]}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;">{r["type"]}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;">{r["vehicle"]}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;">{r["dlv_by"]}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;">{r["gatepass_qty"]}</td>
          <td style="padding:6px 8px;border:1px solid #ddd;color:#c0392b;font-weight:bold;">{days_overdue}</td>
        </tr>"""

    count = len(records)

    return f"""
<html>
<body style="font-family:Arial,sans-serif;font-size:13px;color:#333;line-height:1.7;padding:28px;">

  <p>Dear <strong>{recipient_name}</strong>,</p>

  <p>The following <strong>{count} gate pass{"es" if count != 1 else ""}</strong>
  for <strong>{section}</strong> still have no GRN reference recorded, and
  {"are" if count != 1 else "is"} now <strong>{MIN_DAYS_OVERDUE}+ days overdue</strong>
  as on <strong>{as_on}</strong>.</p>

  <table style="border-collapse:collapse;width:100%;font-size:12px;">
    <thead>
      <tr style="background-color:#1F3166;color:#fff;">
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">GPI No.</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">Date</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">Code</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">Supplier</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">Area</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">Type</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">Vehicle #</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">DLV. By</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">Gatepass Qty</th>
        <th style="padding:7px 8px;border:1px solid #ccc;text-align:left;">Days Overdue</th>
      </tr>
    </thead>
    <tbody>{table_rows}
    </tbody>
  </table>

  <br>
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
            logger.info(f"[gate_pass_alert] Sent to {r['name']} <{r['email']}>")
        except Exception as e:
            failed.append(r["email"])
            logger.error(f"[gate_pass_alert] Failed for {r['name']}: {e}")
    return sent, failed


def run_gate_pass_check(filepath: str = None):
    """
    Entry point — call this once a day (e.g. 15:00 via APScheduler cron).
    Finds gate passes with blank GRN ref that are 3+ days overdue and due for
    an alert (first time, or RESEND_INTERVAL_DAYS since their last alert),
    emails them split by section, then updates each one's last-alerted date.
    A gate pass stops appearing entirely once its GRN is filled in, and its
    entry is pruned from the state file at that point.
    """
    if not _run_lock.acquire(blocking=False):
        logger.info("[gate_pass_alert] Already running; skipping overlapping trigger.")
        return

    try:
        _run_gate_pass_check(filepath or GATEPASS_FILE)
    finally:
        _run_lock.release()


def _run_gate_pass_check(filepath: str):
    as_on = datetime.now().strftime("%d/%m/%Y")
    today = date.today()
    logger.info(f"[gate_pass_alert] Triggered — {as_on}")

    if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
        logger.error("[gate_pass_alert] Email credentials not configured. Aborting.")
        return

    try:
        all_rows = _parse_gate_pass(filepath)
    except Exception as e:
        logger.error(f"[gate_pass_alert] Failed to parse gate pass file: {e}")
        return

    if not all_rows:
        logger.warning("[gate_pass_alert] No gate pass rows found in file.")
        return

    state = _read_alert_state()
    logger.info(f"[gate_pass_alert] {len(state)} gate pass(es) tracked from previous runs.")

    # Drop state entries for gate passes that are no longer blank (GRN filled
    # in since we last saw them), so the file doesn't grow forever and so a
    # GPI No. that's later re-raised (edge case) starts fresh.
    still_blank_gpis = {r["gpi_no"] for r in all_rows if r["grn_ref"] == ""}
    resolved = set(state) - still_blank_gpis
    if resolved:
        logger.info(f"[gate_pass_alert] {len(resolved)} previously-tracked gate pass(es) now resolved — clearing.")
        state = {gpi_no: d for gpi_no, d in state.items() if gpi_no in still_blank_gpis}

    due = [r for r in all_rows if _should_alert(r, today, state)]

    if not due:
        logger.info("[gate_pass_alert] No overdue gate passes due for an alert today.")
        _write_alert_state(state)  # still persist any pruning from above
        return

    logger.info(f"[gate_pass_alert] {len(due)} overdue gate pass(es) due for an alert.")

    total_sent = 0

    for section in SECTION_LABELS:
        section_rows = [r for r in due if r["section"] == section]
        if not section_rows:
            continue

        recipients = RECIPIENTS.get(section, [])
        if not recipients:
            logger.warning(f"[gate_pass_alert] No recipients configured for {section} — skipping.")
            continue

        logger.info(f"[gate_pass_alert] Sending {len(section_rows)} {section} overdue gate passes...")
        subject = f"Overdue Gate Pass (No GRN) – {section} – {as_on}"
        for r in recipients:
            personalized = _build_email_html(r["name"], section_rows, section, as_on)
            sent, failed = _send_to_recipients([r], subject, personalized)
            total_sent += len(sent)

        for row in section_rows:
            state[row["gpi_no"]] = today

    _write_alert_state(state)
    logger.info(
        f"[gate_pass_alert] Updated last-alerted date for {len(due)} gate pass(es). "
        f"Total emails sent: {total_sent}."
    )


if __name__ == "__main__":
    # Standalone example — in production, register run_gate_pass_check with
    # your existing APScheduler instance instead (cron trigger, hour=15).
    #
    # from apscheduler.schedulers.blocking import BlockingScheduler
    # scheduler = BlockingScheduler()
    # scheduler.add_job(run_gate_pass_check, "cron", hour=15, minute=0)
    # scheduler.start()
    logging.basicConfig(level=logging.INFO)
    run_gate_pass_check()