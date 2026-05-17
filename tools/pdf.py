"""
tools/pdf.py
Two PDF modes:
1. generate_receivables_pdf — ERP-style invoice PDF (follows ERP formatting exactly)
2. generate_generic_pdf — dynamic table PDF for any query result (summaries, totals, etc.)
3. generate_payables_pdf — ERP-style PDF for payables 
"""
import os
import uuid
from datetime import datetime

from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_RIGHT, TA_LEFT

from config import GENERATED_PDFS_DIR, BASE_URL

os.makedirs(GENERATED_PDFS_DIR, exist_ok=True)

BLACK      = colors.black
WHITE      = colors.white
MID_GRAY   = colors.HexColor("#cccccc")
LIGHT_GRAY = colors.HexColor("#f0f0f0")
GREEN      = colors.HexColor("#2e7d32")
RED        = colors.HexColor("#cc0000")


# ── Formatters ──

def _fmt_amt(val):
    if val is None:
        return ""
    try:
        f = float(val)
        return "" if f == 0 else f"{f:,.0f}"
    except Exception:
        return str(val)


def _fmt_date(val):
    if val is None:
        return ""
    if hasattr(val, "strftime"):
        return val.strftime("%d-%b-%y")
    s = str(val).strip().split(" ")[0].split("T")[0]
    try:
        return datetime.strptime(s, "%Y-%m-%d").strftime("%d-%b-%y")
    except Exception:
        return s


def _int_or_blank(val):
    if val is None:
        return ""
    try:
        f = float(val)
        return "" if f == 0 else str(int(f))
    except Exception:
        return ""


# ── Styles ──

def _styles():
    base = getSampleStyleSheet()
    return {
        "company": ParagraphStyle("company", parent=base["Normal"],
            fontSize=11, fontName="Helvetica-Bold", textColor=BLACK),
        "subtitle": ParagraphStyle("subtitle", parent=base["Normal"],
            fontSize=9, fontName="Helvetica", textColor=BLACK),
        "center": ParagraphStyle("center", parent=base["Normal"],
            fontSize=9, fontName="Helvetica", alignment=TA_CENTER, textColor=BLACK),
        "right": ParagraphStyle("right", parent=base["Normal"],
            fontSize=9, fontName="Helvetica", alignment=TA_RIGHT, textColor=BLACK),
        "footer": ParagraphStyle("footer", parent=base["Normal"],
            fontSize=7, fontName="Helvetica", alignment=TA_CENTER,
            textColor=colors.HexColor("#555555")),
        "entity": ParagraphStyle("entity", parent=base["Normal"],
            fontSize=8, fontName="Helvetica-Bold", textColor=GREEN),
        "title": ParagraphStyle("title", parent=base["Normal"],
            fontSize=10, fontName="Helvetica-Bold", alignment=TA_CENTER, textColor=BLACK),
    }


def _build_header(styles, as_on: str, subtitle: str = "AGING RECEIVABLES") -> list:
    now = datetime.now()
    elements = []
    top = Table([[
        Paragraph("PRINTECH PACKAGES (Pvt.) Ltd. - (Cons.)", styles["company"]),
        Paragraph(now.strftime("%A, %d %B %Y"), styles["right"]),
    ]], colWidths=["*", 60*mm])
    top.setStyle(TableStyle([
        ("VALIGN", (0,0), (-1,-1), "TOP"),
        ("TOPPADDING", (0,0), (-1,-1), 0),
        ("BOTTOMPADDING", (0,0), (-1,-1), 0),
    ]))
    elements.append(top)
    elements.append(Spacer(1, 1*mm))
    elements.append(Paragraph(subtitle, styles["center"]))
    elements.append(Spacer(1, 1*mm))
    meta = Table([[
        Paragraph(f"As On {as_on}", styles["subtitle"]),
        Paragraph("Detailed", styles["center"]),
        Paragraph("All", styles["right"]),
    ]], colWidths=["*", "*", 30*mm])
    meta.setStyle(TableStyle([
        ("TOPPADDING", (0,0), (-1,-1), 0),
        ("BOTTOMPADDING", (0,0), (-1,-1), 0),
    ]))
    elements.append(meta)
    elements.append(Spacer(1, 2*mm))
    return elements


def _build_footer(styles, record_count: int) -> list:
    now = datetime.now()
    return [
        Spacer(1, 2*mm),
        Paragraph(
            f"System : Financial &nbsp;|&nbsp; User : Administrator &nbsp;|&nbsp; "
            f"Printed Dat {now.strftime('%d-%m-%Y')} &nbsp;|&nbsp; "
            f"Printed Time {now.strftime('%I:%M:%S%p')} &nbsp;|&nbsp; "
            f"Total Records: {record_count} &nbsp;|&nbsp; "
            f"Powered By : www.intellects-solutions.com",
            styles["footer"]
        ),
    ]


def _make_url(filename: str) -> str:
    return f"{BASE_URL}/documents/{filename}" if BASE_URL else f"/documents/{filename}"


def _new_doc(filename: str) -> SimpleDocTemplate:
    filepath = os.path.join(GENERATED_PDFS_DIR, filename)
    return SimpleDocTemplate(
        filepath, pagesize=landscape(A4),
        rightMargin=10*mm, leftMargin=10*mm,
        topMargin=10*mm, bottomMargin=10*mm,
    ), filepath


# ── ERP Invoice PDF constants ──

INVOICE_COL_WIDTHS = [32*mm, 20*mm, 20*mm, 12*mm, 12*mm, 24*mm, 22*mm, 22*mm, 22*mm, 22*mm, 22*mm, 24*mm]
INVOICE_HEADERS = [
    "Invoice\nNo", "Invoice\nDate", "GST\nInv. #", "Credit\nDays", "Due\nDays",
    "Invoice\nAmount", "Due\nAmount", "0-30\nDays", "31-60\nDays",
    "61-90\nDays", "Over 90\nDays", "Balance"
]
INVOICE_NUM_COLS = list(range(5, 12))


def _invoice_col_header():
    t = Table([INVOICE_HEADERS], colWidths=INVOICE_COL_WIDTHS, repeatRows=1)
    t.setStyle(TableStyle([
        ("FONTNAME",      (0,0), (-1,-1), "Helvetica-Bold"),
        ("FONTSIZE",      (0,0), (-1,-1), 7),
        ("ALIGN",         (0,0), (-1,-1), "CENTER"),
        ("VALIGN",        (0,0), (-1,-1), "MIDDLE"),
        ("BACKGROUND",    (0,0), (-1,-1), LIGHT_GRAY),
        ("GRID",          (0,0), (-1,-1), 0.4, MID_GRAY),
        ("TOPPADDING",    (0,0), (-1,-1), 3),
        ("BOTTOMPADDING", (0,0), (-1,-1), 3),
        ("TEXTCOLOR",     (6,0), (6,0), RED),
    ]))
    return t


def _invoice_cells(row: dict) -> list:
    label = str(row.get("invoice_no") or row.get("line_label") or "")
    return [
        label,
        _fmt_date(row.get("invoice_date")),
        str(row.get("gst_inv_no") or ""),
        _int_or_blank(row.get("credit_days")),
        _int_or_blank(row.get("due_days")),
        _fmt_amt(row.get("invoice_amount")),
        _fmt_amt(row.get("due_amount")),
        _fmt_amt(row.get("days_0_30")),
        _fmt_amt(row.get("days_31_60")),
        _fmt_amt(row.get("days_61_90")),
        _fmt_amt(row.get("over_90_days")),
        _fmt_amt(row.get("balance")),
    ]


def _total_cells(row: dict, label: str) -> list:
    return [
        label, "", "", "", "",
        _fmt_amt(row.get("invoice_amount")),
        _fmt_amt(row.get("due_amount")),
        _fmt_amt(row.get("days_0_30")),
        _fmt_amt(row.get("days_31_60")),
        _fmt_amt(row.get("days_61_90")),
        _fmt_amt(row.get("over_90_days")),
        _fmt_amt(row.get("balance")),
    ]


def _build_invoice_data_table(
    table_data, bold_rows, red_due_rows,
    customer_name_rows=None, salesman_total_rows=None
):
    customer_name_rows  = customer_name_rows  or []
    salesman_total_rows = salesman_total_rows or []

    t = Table(table_data, colWidths=INVOICE_COL_WIDTHS)
    cmds = [
        ("FONTNAME",      (0,0), (-1,-1), "Helvetica"),
        ("FONTSIZE",      (0,0), (-1,-1), 7),
        ("VALIGN",        (0,0), (-1,-1), "MIDDLE"),
        ("TOPPADDING",    (0,0), (-1,-1), 2),
        ("BOTTOMPADDING", (0,0), (-1,-1), 2),
        ("LEFTPADDING",   (0,0), (-1,-1), 3),
        ("RIGHTPADDING",  (0,0), (-1,-1), 3),
        ("LINEBELOW",     (0,0), (-1,-1), 0.3, MID_GRAY),
    ]
    for col in INVOICE_NUM_COLS:
        cmds.append(("ALIGN", (col, 0), (col, -1), "RIGHT"))
    for col in range(0, 5):
        cmds.append(("ALIGN", (col, 0), (col, -1), "LEFT"))
    for r in bold_rows:
        cmds.append(("FONTNAME",      (0, r), (-1, r), "Helvetica-Bold"))
        cmds.append(("BACKGROUND",    (0, r), (-1, r), LIGHT_GRAY))
    for r in red_due_rows:
        cmds.append(("TEXTCOLOR",     (6, r), (6, r), RED))
    for r in customer_name_rows:
        cmds.append(("TEXTCOLOR",     (0, r), (-1, r), GREEN))
        cmds.append(("SPAN",          (0, r), (-1, r)))
        cmds.append(("TOPPADDING",    (0, r), (-1, r), 4))
        cmds.append(("BOTTOMPADDING", (0, r), (-1, r), 4))
    for r in salesman_total_rows:                        # ← NEW
        cmds.append(("TEXTCOLOR",     (0, r), (-1, r), GREEN))
        cmds.append(("BACKGROUND",    (0, r), (-1, r), colors.HexColor("#e8f5e9")))

    t.setStyle(TableStyle(cmds))
    return t

# ── RECEIVABLES ──

def generate_receivables_pdf(
    rows: list,
    entity_name: str,
    filters: dict = None
) -> tuple[str, str, str]:
    filename = f"receivables_{str(uuid.uuid4())[:8]}.pdf"
    doc, filepath = _new_doc(filename)
    styles = _styles()
    now = datetime.now()
    elements = _build_header(styles, as_on=now.strftime("%d/%m/%Y"))

    if entity_name:
        elements.append(Paragraph(entity_name.upper(), styles["entity"]))
        elements.append(Spacer(1, 1*mm))

    elements.append(_invoice_col_header())

    table_data         = []
    bold_rows          = []
    red_due_rows       = []
    customer_name_rows = []
    salesman_total_rows = []        # ← NEW
    invoice_count      = 0
    current_section    = None
    current_customer   = None

    for row in rows:
        rt    = str(row.get("row_type", ""))
        ll    = str(row.get("line_label") or "")
        sl    = row.get("section_label")
        cname = row.get("customer_name") or ""

        # Customer name heading
        if rt == "customer_header" and cname and cname != current_customer:
            current_customer = cname
            current_section = None
            idx = len(table_data)
            table_data.append([cname.upper()] + [""] * 11)
            bold_rows.append(idx)
            customer_name_rows.append(idx)
            continue

        if rt == "invoice" and cname and cname != current_customer:
            current_customer = cname
            current_section  = None
            idx = len(table_data)
            table_data.append([cname.upper()] + [""] * 11)
            bold_rows.append(idx)
            customer_name_rows.append(idx)

        if rt == "invoice":
            if sl and sl != current_section:
                current_section = sl
                table_data.append([sl] + [""] * 11)
                bold_rows.append(len(table_data) - 1)
            cells = _invoice_cells(row)
            due = row.get("due_amount")
            if due and float(due) > 0:
                red_due_rows.append(len(table_data))
            table_data.append(cells)
            invoice_count += 1

        elif rt == "special_entry":
            label = ll or "Entry"
            if "total" in label.lower():
                cells = _total_cells(row, label)
                bold_rows.append(len(table_data))
            else:
                cells = _invoice_cells(row)
                cells[0] = label
            table_data.append(cells)

        elif rt == "subtotal":
            cells = _total_cells(row, "Total")
            bold_rows.append(len(table_data))
            table_data.append(cells)

        elif rt == "customer_total":
            cells = _total_cells(row, "Customer Total")
            bold_rows.append(len(table_data))
            table_data.append(cells)
            current_customer = None

        elif rt == "salesman_total":              # ← NEW BLOCK
            cells = _total_cells(row, "Salesman Total")
            bold_rows.append(len(table_data))
            salesman_total_rows.append(len(table_data))
            table_data.append(cells)

    if table_data:
        elements.append(_build_invoice_data_table(
            table_data, bold_rows, red_due_rows,
            customer_name_rows, salesman_total_rows    # ← pass both
        ))

    elements += _build_footer(styles, invoice_count)
    doc.build(elements)
    return filepath, filename, _make_url(filename)


# ── PUBLIC: Generic dynamic PDF ──

SKIP_COLS = {
    "id", "row_type", "customer_code", "salesman_code", "supplier_code",
    "days_1_7", "days_8_14", "days_15_21", "days_21_28",
    "line_label", "section_label", "remarks"
}

NUMERIC_COLS = {
    "invoice_amount", "due_amount", "days_0_30", "days_31_60",
    "days_61_90", "over_90_days", "balance", "credit_days",
    "due_days", "score", "total_invoice_amount", "remaining_amount"
}

DATE_COLS = {"invoice_date", "bill_date", "pv_date"}


def _clean_header(col: str) -> str:
    label = col.replace("_", " ").title()
    replacements = {
        "Days 0 30": "0-30 Days", "Days 31 60": "31-60 Days",
        "Days 61 90": "61-90 Days", "Over 90 Days": "Over 90\nDays",
        "Invoice Amount": "Invoice\nAmount", "Due Amount": "Due\nAmount",
        "Invoice No": "Invoice No", "Invoice Date": "Invoice\nDate",
        "Gst Inv No": "GST Inv #", "Credit Days": "Credit\nDays",
        "Due Days": "Due\nDays", "Customer Name": "Customer",
        "Salesman Name": "Salesman",
    }
    return replacements.get(label, label)


def generate_generic_pdf(
    rows: list,
    title: str,
    entity_name: str = "",
) -> tuple[str, str, str]:
    """
    Dynamic table PDF — renders any SQL result.
    Columns are auto-detected from row keys.
    Use for summaries, totals, salesman reports, any non-invoice data.
    """
    if not rows:
        raise ValueError("No data to generate PDF.")

    filename = f"receivables_{str(uuid.uuid4())[:8]}.pdf"
    doc, filepath = _new_doc(filename)
    styles = _styles()
    now = datetime.now()
    elements = _build_header(styles, as_on=now.strftime("%d/%m/%Y"), subtitle=title.upper())

    if entity_name:
        elements.append(Paragraph(entity_name.upper(), styles["entity"]))
        elements.append(Spacer(1, 1*mm))

    # Detect columns
    columns = [k for k in rows[0].keys() if k not in SKIP_COLS]
    if not columns:
        raise ValueError("No displayable columns in result.")

    # Auto column widths — total usable width landscape A4 = 277mm - 20mm margins = 257mm
    total_w = 257 * mm
    col_w = total_w / len(columns)
    col_widths = [col_w] * len(columns)

    header_labels = [_clean_header(c) for c in columns]

    # Build table data
    table_data = [header_labels]
    for row in rows:
        cells = []
        for col in columns:
            val = row.get(col)
            if col in DATE_COLS:
                cells.append(_fmt_date(val))
            elif col in NUMERIC_COLS:
                cells.append(_fmt_amt(val))
            else:
                cells.append(str(val) if val is not None else "")
        table_data.append(cells)

    # Style
    cmds = [
        ("FONTNAME",      (0,0), (-1,0),  "Helvetica-Bold"),
        ("FONTNAME",      (0,1), (-1,-1), "Helvetica"),
        ("FONTSIZE",      (0,0), (-1,-1), 7),
        ("BACKGROUND",    (0,0), (-1,0),  LIGHT_GRAY),
        ("GRID",          (0,0), (-1,-1), 0.3, MID_GRAY),
        ("VALIGN",        (0,0), (-1,-1), "MIDDLE"),
        ("TOPPADDING",    (0,0), (-1,-1), 3),
        ("BOTTOMPADDING", (0,0), (-1,-1), 3),
        ("LEFTPADDING",   (0,0), (-1,-1), 3),
        ("RIGHTPADDING",  (0,0), (-1,-1), 3),
        ("ALIGN",         (0,0), (-1,0),  "CENTER"),
    ]
    for i, col in enumerate(columns):
        if col in NUMERIC_COLS:
            cmds.append(("ALIGN", (i,1), (i,-1), "RIGHT"))
            # Red for due_amount column
            if col == "due_amount":
                cmds.append(("TEXTCOLOR", (i,0), (i,0), RED))
        else:
            cmds.append(("ALIGN", (i,1), (i,-1), "LEFT"))

    t = Table(table_data, colWidths=col_widths, repeatRows=1)
    t.setStyle(TableStyle(cmds))
    elements.append(t)
    elements += _build_footer(styles, len(rows))

    doc.build(elements)
    return filepath, filename, _make_url(filename)


# ── PAYABLE PDF ──

PAYABLE_COL_WIDTHS = [26*mm, 20*mm, 28*mm, 20*mm, 12*mm, 12*mm, 26*mm, 24*mm, 22*mm, 20*mm, 22*mm, 24*mm]
PAYABLE_HEADERS = [
    "PV. No.", "Bill\nDate", "Bill No.", "PV\nDate",
    "Credit\nDays", "Due\nDays",
    "Total Invoice\nAmount", "Remaining\nAmount",
    "Due\nAmount", "0-30\nDays", "Over 30\nDays", "Balance"
]
PAYABLE_NUM_COLS = list(range(6, 12))


def _payable_col_header():
    t = Table([PAYABLE_HEADERS], colWidths=PAYABLE_COL_WIDTHS, repeatRows=1)
    t.setStyle(TableStyle([
        ("FONTNAME",      (0,0), (-1,-1), "Helvetica-Bold"),
        ("FONTSIZE",      (0,0), (-1,-1), 7),
        ("ALIGN",         (0,0), (-1,-1), "CENTER"),
        ("VALIGN",        (0,0), (-1,-1), "MIDDLE"),
        ("BACKGROUND",    (0,0), (-1,-1), LIGHT_GRAY),
        ("GRID",          (0,0), (-1,-1), 0.4, MID_GRAY),
        ("TOPPADDING",    (0,0), (-1,-1), 3),
        ("BOTTOMPADDING", (0,0), (-1,-1), 3),
        ("TEXTCOLOR",     (8,0), (8,0), RED),  # Due Amount header red
    ]))
    return t


def _payable_invoice_cells(row: dict) -> list:
    return [
        str(row.get("pv_no") or row.get("line_label") or ""),
        _fmt_date(row.get("bill_date")),
        str(row.get("bill_no") or ""),
        _fmt_date(row.get("pv_date")),
        _int_or_blank(row.get("credit_days")),
        _int_or_blank(row.get("due_days")),
        _fmt_amt(row.get("total_invoice_amount")),
        _fmt_amt(row.get("remaining_amount")),
        _fmt_amt(row.get("due_amount")),
        _fmt_amt(row.get("days_0_30")),
        _fmt_amt(row.get("over_30_days")),
        _fmt_amt(row.get("balance")),
    ]


def _payable_total_cells(row: dict, label: str) -> list:
    return [
        label, "", "", "", "", "",
        _fmt_amt(row.get("total_invoice_amount")),
        _fmt_amt(row.get("remaining_amount")),
        _fmt_amt(row.get("due_amount")),
        _fmt_amt(row.get("days_0_30")),
        _fmt_amt(row.get("over_30_days")),
        _fmt_amt(row.get("balance")),
    ]


def generate_payables_pdf(
    rows: list,
    entity_name: str,
    filters: dict = None
) -> tuple[str, str, str]:
    """ERP-style PDF for payables invoice data."""
    filename = f"payables_{str(uuid.uuid4())[:8]}.pdf"
    doc, filepath = _new_doc(filename)
    styles = _styles()
    now = datetime.now()
    elements = _build_header(styles, as_on=now.strftime("%d/%m/%Y"), subtitle="AGING PAYABLES")

    if entity_name:
        elements.append(Paragraph(entity_name.upper(), styles["entity"]))
        elements.append(Spacer(1, 1*mm))

    elements.append(_payable_col_header())

    table_data   = []
    bold_rows    = []
    red_due_rows = []
    invoice_count = 0
    current_supplier = None

    for row in rows:
        rt = str(row.get("row_type", ""))
        ll = str(row.get("line_label") or "")
        supplier = row.get("supplier_name", "")

        # Insert supplier heading when supplier changes
        if supplier and supplier != current_supplier and rt in ("invoice", "advance", "special_entry"):
            current_supplier = supplier
            sup_code = row.get("supplier_code", "")
            heading = f"{sup_code} - {supplier}" if sup_code else supplier
            table_data.append([heading] + [""] * 11)
            bold_rows.append(len(table_data) - 1)

        if rt in ("invoice", "advance", "special_entry"):
            cells = _payable_invoice_cells(row)
            due = row.get("due_amount")
            if due and float(due) > 0:
                red_due_rows.append(len(table_data))
            table_data.append(cells)
            if rt == "invoice":
                invoice_count += 1

        elif rt == "supplier_total":
            # Show supplier heading if not already shown
            if supplier and supplier != current_supplier:
                current_supplier = supplier
                sup_code = row.get("supplier_code", "")
                heading = f"{sup_code} - {supplier}" if sup_code else supplier
                table_data.append([heading] + [""] * 11)
                bold_rows.append(len(table_data) - 1)
            cells = _payable_total_cells(row, "Total")
            bold_rows.append(len(table_data))
            table_data.append(cells)
            current_supplier = None

        elif rt == "grand_total":
            cells = _payable_total_cells(row, "Grand Total")
            bold_rows.append(len(table_data))
            table_data.append(cells)

    if table_data:
        t = Table(table_data, colWidths=PAYABLE_COL_WIDTHS)
        cmds = [
            ("FONTNAME",      (0,0), (-1,-1), "Helvetica"),
            ("FONTSIZE",      (0,0), (-1,-1), 7),
            ("VALIGN",        (0,0), (-1,-1), "MIDDLE"),
            ("TOPPADDING",    (0,0), (-1,-1), 2),
            ("BOTTOMPADDING", (0,0), (-1,-1), 2),
            ("LEFTPADDING",   (0,0), (-1,-1), 3),
            ("RIGHTPADDING",  (0,0), (-1,-1), 3),
            ("LINEBELOW",     (0,0), (-1,-1), 0.3, MID_GRAY),
        ]
        for col in PAYABLE_NUM_COLS:
            cmds.append(("ALIGN", (col, 0), (col, -1), "RIGHT"))
        for col in range(0, 6):
            cmds.append(("ALIGN", (col, 0), (col, -1), "LEFT"))
        for r in bold_rows:
            cmds.append(("FONTNAME",   (0, r), (-1, r), "Helvetica-Bold"))
            cmds.append(("BACKGROUND", (0, r), (-1, r), LIGHT_GRAY))
        for r in red_due_rows:
            cmds.append(("TEXTCOLOR",  (8, r), (8, r), RED))
        t.setStyle(TableStyle(cmds))
        elements.append(t)

    elements += _build_footer(styles, invoice_count)
    doc.build(elements)
    return filepath, filename, _make_url(filename)


# ── Utilities ──

def cleanup_pdf_folder(max_keep: int = 20):
    try:
        files = [os.path.join(GENERATED_PDFS_DIR, f)
                 for f in os.listdir(GENERATED_PDFS_DIR) if f.endswith(".pdf")]
        files.sort(key=os.path.getmtime, reverse=True)
        for old in files[max_keep:]:
            try:
                os.remove(old)
            except Exception:
                pass
    except Exception:
        pass


def get_pdf_path(filename: str) -> str | None:
    path = os.path.join(GENERATED_PDFS_DIR, filename)
    return path if os.path.exists(path) else None