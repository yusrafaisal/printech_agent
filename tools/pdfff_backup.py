"""
tools/pdf.py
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
GREEN_LIGHT= colors.HexColor("#e8f5e9")
BLUE_LIGHT = colors.HexColor("#e3f2fd")
RED        = colors.HexColor("#cc0000")
SALESMAN_BG= colors.HexColor("#c8e6c9")   # slightly darker green for salesman header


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


def _new_doc(filename: str):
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
    customer_name_rows=None,
    salesman_header_rows=None,
    salesman_total_rows=None,
    grand_total_rows=None,
):
    customer_name_rows  = customer_name_rows  or []
    salesman_header_rows = salesman_header_rows or []
    salesman_total_rows = salesman_total_rows  or []
    grand_total_rows    = grand_total_rows     or []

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

    # Bold rows (totals etc)
    for r in bold_rows:
        cmds.append(("FONTNAME",   (0, r), (-1, r), "Helvetica-Bold"))
        cmds.append(("BACKGROUND", (0, r), (-1, r), LIGHT_GRAY))

    # Red due amount
    for r in red_due_rows:
        cmds.append(("TEXTCOLOR",  (6, r), (6, r), RED))

    # Customer name header rows — green text, spanned, indented
    for r in customer_name_rows:
        cmds += [
            ("TEXTCOLOR",     (0, r), (-1, r), GREEN),
            ("FONTNAME",      (0, r), (-1, r), "Helvetica-Bold"),
            ("SPAN",          (0, r), (-1, r)),
            ("TOPPADDING",    (0, r), (-1, r), 4),
            ("BOTTOMPADDING", (0, r), (-1, r), 4),
            ("BACKGROUND",    (0, r), (-1, r), WHITE),
        ]

    # Salesman header rows — darker green bg, bold, spanned
    for r in salesman_header_rows:
        cmds += [
            ("TEXTCOLOR",     (0, r), (-1, r), GREEN),
            ("FONTNAME",      (0, r), (-1, r), "Helvetica-Bold"),
            ("BACKGROUND",    (0, r), (-1, r), SALESMAN_BG),
            ("SPAN",          (0, r), (-1, r)),
            ("TOPPADDING",    (0, r), (-1, r), 5),
            ("BOTTOMPADDING", (0, r), (-1, r), 5),
            ("FONTSIZE",      (0, r), (-1, r), 8),
        ]

    # Salesman total rows — light green bg, bold, green text
    for r in salesman_total_rows:
        cmds += [
            ("TEXTCOLOR",     (0, r), (-1, r), GREEN),
            ("FONTNAME",      (0, r), (-1, r), "Helvetica-Bold"),
            ("BACKGROUND",    (0, r), (-1, r), GREEN_LIGHT),
        ]

    # Grand total rows — blue-ish bg, bold
    for r in grand_total_rows:
        cmds += [
            ("FONTNAME",      (0, r), (-1, r), "Helvetica-Bold"),
            ("BACKGROUND",    (0, r), (-1, r), BLUE_LIGHT),
            ("FONTSIZE",      (0, r), (-1, r), 8),
        ]

    t.setStyle(TableStyle(cmds))
    return t


# ── RECEIVABLES DETAILED PDF ──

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

    table_data           = []
    bold_rows            = []
    red_due_rows         = []
    customer_name_rows   = []
    salesman_header_rows = []
    salesman_total_rows  = []
    grand_total_rows     = []
    invoice_count        = 0

    current_salesman  = None
    current_customer  = None
    current_section   = None

    for row in rows:
        rt    = str(row.get("row_type", ""))
        ll    = str(row.get("line_label") or "")
        sl    = row.get("section_label")
        cname = row.get("customer_name") or ""
        sname = row.get("salesman_name") or ""
        scode = row.get("salesman_code") or ""

        # ── Salesman header: inject when salesman changes ──
        if sname and sname != current_salesman and rt in (
            "invoice", "special_entry", "subtotal",
            "customer_header", "customer_total", "salesman_total"
        ):
            current_salesman = sname
            current_customer = None
            current_section  = None
            heading = f"{scode}    {sname}" if scode else sname
            idx = len(table_data)
            table_data.append([heading] + [""] * 11)
            salesman_header_rows.append(idx)

        # ── Customer name heading ──
        if rt == "customer_header":
            if cname and cname != current_customer:
                current_customer = cname
                current_section  = None
                idx = len(table_data)
                table_data.append([cname.upper()] + [""] * 11)
                customer_name_rows.append(idx)
            continue  # customer_header has no amounts — skip rest

        if rt == "invoice":
            # inject customer heading if changed
            if cname and cname != current_customer:
                current_customer = cname
                current_section  = None
                idx = len(table_data)
                table_data.append([cname.upper()] + [""] * 11)
                customer_name_rows.append(idx)
            # section sub-heading
            if sl and sl != current_section:
                current_section = sl
                table_data.append([sl] + [""] * 11)
                bold_rows.append(len(table_data) - 1)
            cells = _invoice_cells(row)
            due = row.get("due_amount")
            if due:
                try:
                    if float(due) > 0:
                        red_due_rows.append(len(table_data))
                except Exception:
                    pass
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

        elif rt == "salesman_total":
            cells = _total_cells(row, "Salesman Total")
            idx = len(table_data)
            bold_rows.append(idx)
            salesman_total_rows.append(idx)
            table_data.append(cells)
            current_salesman = None

        elif rt == "grand_total":
            cells = _total_cells(row, "Grand Total")
            idx = len(table_data)
            bold_rows.append(idx)
            grand_total_rows.append(idx)
            table_data.append(cells)

    if table_data:
        elements.append(_build_invoice_data_table(
            table_data, bold_rows, red_due_rows,
            customer_name_rows,
            salesman_header_rows,
            salesman_total_rows,
            grand_total_rows,
        ))

    elements += _build_footer(styles, invoice_count)
    doc.build(elements)
    return filepath, filename, _make_url(filename)


# ── RECEIVABLES SUMMARY PDF ──

SUMMARY_REC_COL_WIDTHS = [50*mm, 50*mm, 25*mm, 25*mm, 25*mm, 25*mm, 25*mm, 27*mm]
SUMMARY_REC_HEADERS = [
    "Salesman", "Customer", "Invoice\nAmount", "Due\nAmount",
    "0-30\nDays", "31-60\nDays", "61-90\nDays", "Over 90\nDays", "Balance"
]
SUMMARY_REC_COL_WIDTHS = [45*mm, 55*mm, 24*mm, 24*mm, 20*mm, 20*mm, 20*mm, 22*mm, 24*mm]
SUMMARY_REC_NUM_COLS = list(range(2, 9))


def generate_receivables_summary_pdf(rows: list) -> tuple[str, str, str]:
    """
    Summary PDF: salesman grouping with customer total rows and salesman total rows.
    Expects rows from get_receivables_summary() which returns
    row_type IN ('customer_total', 'salesman_total', 'customer_header').
    """
    filename = f"receivables_summary_{str(uuid.uuid4())[:8]}.pdf"
    doc, filepath = _new_doc(filename)
    styles = _styles()
    now = datetime.now()
    elements = _build_header(styles, as_on=now.strftime("%d/%m/%Y"))
    elements.append(Paragraph("RECEIVABLES SUMMARY REPORT", styles["entity"]))
    elements.append(Spacer(1, 2*mm))

    # Column header
    hdr = Table([SUMMARY_REC_HEADERS], colWidths=SUMMARY_REC_COL_WIDTHS, repeatRows=1)
    hdr.setStyle(TableStyle([
        ("FONTNAME",      (0,0), (-1,-1), "Helvetica-Bold"),
        ("FONTSIZE",      (0,0), (-1,-1), 7),
        ("ALIGN",         (0,0), (-1,-1), "CENTER"),
        ("VALIGN",        (0,0), (-1,-1), "MIDDLE"),
        ("BACKGROUND",    (0,0), (-1,-1), LIGHT_GRAY),
        ("GRID",          (0,0), (-1,-1), 0.4, MID_GRAY),
        ("TOPPADDING",    (0,0), (-1,-1), 3),
        ("BOTTOMPADDING", (0,0), (-1,-1), 3),
        ("TEXTCOLOR",     (3,0), (3,0), RED),   # Due Amount header red
    ]))
    elements.append(hdr)

    table_data          = []
    bold_rows           = []
    salesman_total_rows = []
    grand_total_rows    = []
    current_salesman    = None
    record_count        = 0

    for row in rows:
        rt    = str(row.get("row_type", ""))
        sname = row.get("salesman_name") or ""
        scode = row.get("salesman_code") or ""
        cname = row.get("customer_name") or ""

        if rt == "customer_total":
            record_count += 1
            # Salesman changed — inject salesman header spanning all cols
            if sname and sname != current_salesman:
                current_salesman = sname
                heading = f"{scode}    {sname}" if scode else sname
                idx = len(table_data)
                table_data.append([heading] + [""] * 8)
                bold_rows.append(idx)

            cells = [
                "",          # salesman col blank (already shown in header)
                cname,
                _fmt_amt(row.get("invoice_amount")),
                _fmt_amt(row.get("due_amount")),
                _fmt_amt(row.get("days_0_30")),
                _fmt_amt(row.get("days_31_60")),
                _fmt_amt(row.get("days_61_90")),
                _fmt_amt(row.get("over_90_days")),
                _fmt_amt(row.get("balance")),
            ]
            table_data.append(cells)

        elif rt == "salesman_total":
            cells = [
                "Salesman Total", "",
                _fmt_amt(row.get("invoice_amount")),
                _fmt_amt(row.get("due_amount")),
                _fmt_amt(row.get("days_0_30")),
                _fmt_amt(row.get("days_31_60")),
                _fmt_amt(row.get("days_61_90")),
                _fmt_amt(row.get("over_90_days")),
                _fmt_amt(row.get("balance")),
            ]
            idx = len(table_data)
            bold_rows.append(idx)
            salesman_total_rows.append(idx)
            table_data.append(cells)
            current_salesman = None

        elif rt == "grand_total":
            cells = [
                "Grand Total", "",
                _fmt_amt(row.get("invoice_amount")),
                _fmt_amt(row.get("due_amount")),
                _fmt_amt(row.get("days_0_30")),
                _fmt_amt(row.get("days_31_60")),
                _fmt_amt(row.get("days_61_90")),
                _fmt_amt(row.get("over_90_days")),
                _fmt_amt(row.get("balance")),
            ]
            idx = len(table_data)
            bold_rows.append(idx)
            grand_total_rows.append(idx)
            table_data.append(cells)

    if not table_data:
        raise ValueError("No summary data to render.")

    t = Table(table_data, colWidths=SUMMARY_REC_COL_WIDTHS)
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
    for col in SUMMARY_REC_NUM_COLS:
        cmds.append(("ALIGN", (col, 0), (col, -1), "RIGHT"))
    for r in bold_rows:
        cmds.append(("FONTNAME",   (0, r), (-1, r), "Helvetica-Bold"))
        cmds.append(("BACKGROUND", (0, r), (-1, r), LIGHT_GRAY))
    for r in salesman_total_rows:
        cmds.append(("TEXTCOLOR",  (0, r), (-1, r), GREEN))
        cmds.append(("BACKGROUND", (0, r), (-1, r), GREEN_LIGHT))
    for r in grand_total_rows:
        cmds += [
            ("BACKGROUND", (0, r), (-1, r), BLUE_LIGHT),
            ("FONTSIZE",   (0, r), (-1, r), 8),
        ]

    # Salesman header rows styling: identify them as non-total bold rows
    # They are bold_rows that are NOT in salesman_total_rows
    salesman_hdr_rows = [r for r in bold_rows if r not in salesman_total_rows]
    for r in salesman_hdr_rows:
        cmds += [
            ("TEXTCOLOR",  (0, r), (-1, r), GREEN),
            ("BACKGROUND", (0, r), (-1, r), SALESMAN_BG),
            ("SPAN",       (0, r), (-1, r)),
            ("FONTSIZE",   (0, r), (-1, r), 8),
        ]

    t.setStyle(TableStyle(cmds))
    elements.append(t)
    elements += _build_footer(styles, record_count)
    doc.build(elements)
    return filepath, filename, _make_url(filename)


# ── Generic dynamic PDF ──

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

    columns = [k for k in rows[0].keys() if k not in SKIP_COLS]
    if not columns:
        raise ValueError("No displayable columns in result.")

    total_w = 257 * mm
    col_w = total_w / len(columns)
    col_widths = [col_w] * len(columns)
    header_labels = [_clean_header(c) for c in columns]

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
        ("TEXTCOLOR",     (8,0), (8,0), RED),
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

    table_data        = []
    bold_rows         = []
    red_due_rows      = []
    grand_total_rows  = []
    invoice_count     = 0
    current_supplier  = None

    for row in rows:
        rt       = str(row.get("row_type", ""))
        ll       = str(row.get("line_label") or "")
        supplier = row.get("supplier_name", "")
        sup_code = row.get("supplier_code", "")

        if rt in ("invoice", "advance", "special_entry"):
            if supplier and supplier != current_supplier:
                current_supplier = supplier
                heading = f"{sup_code} - {supplier}" if sup_code else supplier
                table_data.append([heading] + [""] * 11)
                bold_rows.append(len(table_data) - 1)
            cells = _payable_invoice_cells(row)
            due = row.get("due_amount")
            if due:
                try:
                    if float(due) > 0:
                        red_due_rows.append(len(table_data))
                except Exception:
                    pass
            table_data.append(cells)
            if rt == "invoice":
                invoice_count += 1

        elif rt == "supplier_total":
            if supplier and supplier != current_supplier:
                current_supplier = supplier
                heading = f"{sup_code} - {supplier}" if sup_code else supplier
                table_data.append([heading] + [""] * 11)
                bold_rows.append(len(table_data) - 1)
            cells = _payable_total_cells(row, "Total")
            bold_rows.append(len(table_data))
            table_data.append(cells)
            current_supplier = None

        elif rt == "grand_total":
            cells = _payable_total_cells(row, "Grand Total")
            idx = len(table_data)
            bold_rows.append(idx)
            grand_total_rows.append(idx)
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
        for r in grand_total_rows:
            cmds += [
                ("BACKGROUND", (0, r), (-1, r), BLUE_LIGHT),
                ("FONTSIZE",   (0, r), (-1, r), 8),
            ]
        t.setStyle(TableStyle(cmds))
        elements.append(t)

    elements += _build_footer(styles, invoice_count)
    doc.build(elements)
    return filepath, filename, _make_url(filename)


# ── PAYABLES SUMMARY PDF ──

PAYABLE_SUMMARY_COL_WIDTHS = [70*mm, 30*mm, 32*mm, 28*mm, 28*mm, 25*mm, 25*mm, 27*mm]
PAYABLE_SUMMARY_HEADERS = [
    "Supplier", "Supplier\nCode",
    "Total Invoice\nAmount", "Remaining\nAmount",
    "Due\nAmount", "0-30\nDays", "Over 30\nDays", "Balance"
]
PAYABLE_SUMMARY_NUM_COLS = list(range(2, 8))


def generate_payables_summary_pdf(rows: list) -> tuple[str, str, str]:
    """
    Summary PDF for payables: one row per supplier (supplier_total rows)
    plus a grand total at the end.
    Expects rows from get_payables_summary().
    """
    filename = f"payables_summary_{str(uuid.uuid4())[:8]}.pdf"
    doc, filepath = _new_doc(filename)
    styles = _styles()
    now = datetime.now()
    elements = _build_header(styles, as_on=now.strftime("%d/%m/%Y"), subtitle="AGING PAYABLES")
    elements.append(Paragraph("PAYABLES SUMMARY REPORT", styles["entity"]))
    elements.append(Spacer(1, 2*mm))

    hdr = Table([PAYABLE_SUMMARY_HEADERS], colWidths=PAYABLE_SUMMARY_COL_WIDTHS, repeatRows=1)
    hdr.setStyle(TableStyle([
        ("FONTNAME",      (0,0), (-1,-1), "Helvetica-Bold"),
        ("FONTSIZE",      (0,0), (-1,-1), 7),
        ("ALIGN",         (0,0), (-1,-1), "CENTER"),
        ("VALIGN",        (0,0), (-1,-1), "MIDDLE"),
        ("BACKGROUND",    (0,0), (-1,-1), LIGHT_GRAY),
        ("GRID",          (0,0), (-1,-1), 0.4, MID_GRAY),
        ("TOPPADDING",    (0,0), (-1,-1), 3),
        ("BOTTOMPADDING", (0,0), (-1,-1), 3),
        ("TEXTCOLOR",     (4,0), (4,0), RED),   # Due Amount red
    ]))
    elements.append(hdr)

    table_data       = []
    bold_rows        = []
    grand_total_rows = []
    record_count     = 0

    for row in rows:
        rt = str(row.get("row_type", ""))

        if rt == "supplier_total":
            record_count += 1
            cells = [
                row.get("supplier_name") or "",
                row.get("supplier_code") or "",
                _fmt_amt(row.get("total_invoice_amount")),
                _fmt_amt(row.get("remaining_amount")),
                _fmt_amt(row.get("due_amount")),
                _fmt_amt(row.get("days_0_30")),
                _fmt_amt(row.get("over_30_days")),
                _fmt_amt(row.get("balance")),
            ]
            table_data.append(cells)

        elif rt == "grand_total":
            cells = [
                "Grand Total", "",
                _fmt_amt(row.get("total_invoice_amount")),
                _fmt_amt(row.get("remaining_amount")),
                _fmt_amt(row.get("due_amount")),
                _fmt_amt(row.get("days_0_30")),
                _fmt_amt(row.get("over_30_days")),
                _fmt_amt(row.get("balance")),
            ]
            idx = len(table_data)
            bold_rows.append(idx)
            grand_total_rows.append(idx)
            table_data.append(cells)

    if not table_data:
        raise ValueError("No payables summary data to render.")

    t = Table(table_data, colWidths=PAYABLE_SUMMARY_COL_WIDTHS)
    cmds = [
        ("FONTNAME",      (0,0), (-1,-1), "Helvetica"),
        ("FONTSIZE",      (0,0), (-1,-1), 7),
        ("VALIGN",        (0,0), (-1,-1), "MIDDLE"),
        ("TOPPADDING",    (0,0), (-1,-1), 2),
        ("BOTTOMPADDING", (0,0), (-1,-1), 2),
        ("LEFTPADDING",   (0,0), (-1,-1), 3),
        ("RIGHTPADDING",  (0,0), (-1,-1), 3),
        ("LINEBELOW",     (0,0), (-1,-1), 0.3, MID_GRAY),
        ("GRID",          (0,0), (-1,-1), 0.3, MID_GRAY),
    ]
    for col in PAYABLE_SUMMARY_NUM_COLS:
        cmds.append(("ALIGN", (col, 0), (col, -1), "RIGHT"))
    for col in range(0, 2):
        cmds.append(("ALIGN", (col, 0), (col, -1), "LEFT"))
    for r in bold_rows:
        cmds.append(("FONTNAME",   (0, r), (-1, r), "Helvetica-Bold"))
        cmds.append(("BACKGROUND", (0, r), (-1, r), LIGHT_GRAY))
    for r in grand_total_rows:
        cmds += [
            ("BACKGROUND", (0, r), (-1, r), BLUE_LIGHT),
            ("FONTSIZE",   (0, r), (-1, r), 8),
        ]
    t.setStyle(TableStyle(cmds))
    elements.append(t)
    elements += _build_footer(styles, record_count)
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