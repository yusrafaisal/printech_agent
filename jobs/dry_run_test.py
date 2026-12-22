"""
dry_run_test.py

Runs send_unapproved_tech_po_alerts() against your fake test file, but
monkeypatches _send_to_recipients so NOTHING is actually emailed, anywhere
— not even to your own test inboxes. It just prints, for every call that
would have gone out: the (unit, tier, stage), the real recipient name(s),
which of your TESTING inboxes they'd be redirected to, and the subject
line. Use this first, before ever touching real SMTP, to sanity-check the
routing/escalation logic end to end.

Run from inside your actual project directory (next to config.py and
database.py) so the real imports resolve:

    python dry_run_test.py --file test_po_log.xls --today 2026-12-22

Note: this still writes to your real Postgres tracking tables (that part
of the logic isn't mocked) — fine, since you're using fake PO numbers and
plan to drop/clean those tables before going live anyway.
"""
import argparse
from datetime import date

import unapproved_tech_po_alerts as job


def _fake_send(recipients, subject, html_body, attachment_bytes=None, attachment_filename=None):
    for r in recipients:
        print(f"    -> WOULD SEND to {r['name']} <{r['email']}>  |  subject: {subject}")
    return [r["email"] for r in recipients], []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True)
    ap.add_argument("--today", required=True, help="YYYY-MM-DD")
    args = ap.parse_args()
    y, m, d = map(int, args.today.split("-"))
    test_today = date(y, m, d)

    # Patch the module's EMAIL_ADDRESS/PASSWORD check so it doesn't bail out
    # before we even get to parsing (we're not really emailing anyway).
    job.EMAIL_ADDRESS = job.EMAIL_ADDRESS or "dry-run@example.com"
    job.EMAIL_PASSWORD = job.EMAIL_PASSWORD or "dry-run"
    job._send_to_recipients = _fake_send

    print(f"=== DRY RUN: file={args.file}  today={test_today} ===\n")
    job.send_unapproved_tech_po_alerts(test_filepath=args.file, test_today=test_today)


if __name__ == "__main__":
    main()
