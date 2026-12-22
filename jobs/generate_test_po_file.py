"""
generate_test_po_file.py

Builds a throwaway .xls (old-style, xlrd-readable — matches what
_parse_tech_po_log expects via engine="xlrd") with a handful of fake,
clearly-out-of-range PO numbers covering the escalation edge cases.

IMPORTANT: before using this, change FAKE_PO_START below to a number you
know is well outside your real PO number range (check the highest real
PO No. in fin_tlog_po_sf_tech.xls and pick something clearly past it,
e.g. if real POs top out around 48000, use 900001+). That's what keeps
these test rows from ever colliding with a real PO's tracking history.

Usage:
    python generate_test_po_file.py --today 2026-12-22 --out test_po_log.xls
"""
import argparse
from datetime import date, timedelta

import xlwt

FAKE_PO_START = 9000001  # <-- CONFIRM this is above your real PO No. range

# Column layout the parser expects (0-indexed), per the comment block in
# unapproved_tech_po_alerts.py:
#   0 Date  1 PO No.  2 Item Code  3 Item Description  4 (blank)
#   5 P.O. Qty  6 Unit  7 MRN Qty  8 Bal. Qty  9 Rate  10 Amount
#   11 Sales Tax  12 ApprovedBy  13 Cost Center  14 Code(supplier)
#   15 Supplier  16 Nature  17 Item_Type  18 Code  19 Machine
#   20 Fixed Type  21 Checked By
HEADERS = [
    "Date", "PO No.", "Item Code", "Item Description", "",
    "P.O. Qty", "Unit", "MRN Qty", "Bal. Qty", "Rate", "Amount",
    "Sales Tax", "ApprovedBy", "Cost Center", "Code", "Supplier",
    "Nature", "Item_Type", "Code", "Machine", "Fixed Type", "Checked By",
]


def build(out_path: str, today: date):
    wb = xlwt.Workbook()
    ws = wb.add_sheet("Sheet1")
    date_fmt = xlwt.XFStyle()
    date_fmt.num_format_str = "DD-MMM-YYYY"

    r = 0
    for c, h in enumerate(HEADERS):
        ws.write(r, c, h)
    r += 1

    def po_row(row_idx, po_no, po_date, item_code, amount, cost_center,
               fixed_type="", checked_by="", supplier="TEST SUPPLIER"):
        ws.write(row_idx, 0, po_date, date_fmt)
        ws.write(row_idx, 1, str(po_no))
        ws.write(row_idx, 2, item_code)
        ws.write(row_idx, 3, f"Test item {item_code}")
        ws.write(row_idx, 5, 1)
        ws.write(row_idx, 6, "PCS")
        ws.write(row_idx, 7, 0)
        ws.write(row_idx, 8, 1)
        ws.write(row_idx, 9, amount)
        ws.write(row_idx, 10, amount)
        ws.write(row_idx, 11, 0)
        ws.write(row_idx, 12, "")  # ApprovedBy blank => unapproved
        ws.write(row_idx, 13, cost_center)
        ws.write(row_idx, 15, supplier)
        ws.write(row_idx, 20, fixed_type)
        ws.write(row_idx, 21, checked_by)
        return row_idx + 1

    po = FAKE_PO_START

    # -- PT1 "low" boundary exactly at 50,000, 1 day old -> stage 1 -------
    r = po_row(r, po, today - timedelta(days=1), "I-001", 50_000, "01-PT-1")
    po += 1

    # -- PT1 "mid" (50,001), 3 days old -> stage 2 (HOD) ------------------
    r = po_row(r, po, today - timedelta(days=3), "I-002", 50_001, "01-PT-1")
    po += 1

    # -- PT1 "high" (>200,000, optional-check tier), 10 days old,
    #    never checked -> should hit stage 4 (Director) straight away ----
    r = po_row(r, po, today - timedelta(days=10), "I-003", 250_000, "01-PT-1")
    po += 1

    # -- IT boundary exactly at 100,000, 4 days old -> stage 3 (Finance) --
    r = po_row(r, po, today - timedelta(days=4), "I-004", 100_000, "07-I.T.")
    po += 1

    # -- ADMIN Fixed PO, 1 day old -> Naveed, stage 1 ---------------------
    r = po_row(r, po, today - timedelta(days=1), "I-005", 75_000, "08-SHARED SERVICES-ADMIN",
               fixed_type="Fixed")
    po += 1

    # -- Zero-rate line item: should be hidden from the email table but
    #    still advance tracking. Paired with a normal line on the SAME PO
    #    so the bucket isn't entirely empty.
    r = po_row(r, po, today - timedelta(days=1), "I-006A", 0, "01-PT-1")
    r = po_row(r, po, today - timedelta(days=1), "I-006B", 30_000, "01-PT-1")
    po += 1

    # -- PT2 "high" optional-check tier, Checked By filled on its only
    #    item, checked "3 days ago" worth of ageing is simulated by giving
    #    it an old PO date; run this one twice (see dry_run_test.py note)
    #    if you want to see the post-check Director notice path fire.
    r = po_row(r, po, today - timedelta(days=2), "I-007", 300_000, "02-PT-2",
               checked_by="")  # first run: NOT yet checked
    po += 1

    wb.save(out_path)
    print(f"Wrote {out_path} with fake PO numbers {FAKE_PO_START}..{po - 1}, 'today' = {today}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--today", required=True, help="YYYY-MM-DD")
    ap.add_argument("--out", default="test_po_log.xls")
    args = ap.parse_args()
    y, m, d = map(int, args.today.split("-"))
    build(args.out, date(y, m, d))
