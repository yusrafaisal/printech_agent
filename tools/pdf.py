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
            fontSize=14, fontName="Helvetica-Bold",
            textColor=colors.HexColor("#1a3c8f")),
        "subtitle": ParagraphStyle("subtitle", parent=base["Normal"],
            fontSize=9, fontName="Helvetica-Bold", textColor=BLACK),
        "ason": ParagraphStyle("ason", parent=base["Normal"],
            fontSize=8, fontName="Helvetica", textColor=BLACK),
        "center": ParagraphStyle("center", parent=base["Normal"],
            fontSize=9, fontName="Helvetica", alignment=TA_CENTER, textColor=BLACK),
        "right": ParagraphStyle("right", parent=base["Normal"],
            fontSize=8, fontName="Helvetica", alignment=TA_RIGHT, textColor=BLACK),
        "footer": ParagraphStyle("footer", parent=base["Normal"],
            fontSize=7, fontName="Helvetica", alignment=TA_LEFT,
            textColor=colors.HexColor("#555555")),
        "entity": ParagraphStyle("entity", parent=base["Normal"],
            fontSize=8, fontName="Helvetica-Bold", textColor=GREEN),
        "title": ParagraphStyle("title", parent=base["Normal"],
            fontSize=10, fontName="Helvetica-Bold", alignment=TA_CENTER, textColor=BLACK),
        "salesman_hdr": ParagraphStyle("salesman_hdr", parent=base["Normal"],
            fontSize=9, fontName="Helvetica-Bold", textColor=GREEN),
        "customer_hdr": ParagraphStyle("customer_hdr", parent=base["Normal"],
            fontSize=8, fontName="Helvetica-Bold", textColor=BLACK),
        "section_red": ParagraphStyle("section_red", parent=base["Normal"],
            fontSize=8, fontName="Helvetica-Bold",
            textColor=colors.HexColor("#cc0000")),
    }


def _build_header(
    styles,
    as_on: str,
    subtitle: str = "AGING RECEIVABLES",
    detail_label: str = "Detailed",
) -> list:
    now = datetime.now()
    elements = []
    top = Table([[
        Paragraph("PRINTECH PACKAGES (Pvt.) Ltd.  - (Cons.)", styles["company"]),
        Table([
            [Paragraph(now.strftime("%A, %d %B %Y"), styles["right"])],
            [Paragraph(detail_label, styles["right"])],
        ], colWidths=["*"]),
    ]], colWidths=["*", 55*mm])
    top.setStyle(TableStyle([
        ("VALIGN", (0,0), (-1,-1), "TOP"),
        ("TOPPADDING", (0,0), (-1,-1), 0),
        ("BOTTOMPADDING", (0,0), (-1,-1), 0),
    ]))
    elements.append(top)
    elements.append(Paragraph(subtitle, styles["subtitle"]))
    elements.append(Spacer(1, 1*mm))

    ason_row = Table([[
        Paragraph(f"As On {as_on}", styles["ason"]),
        Paragraph("<u>All</u>", styles["right"]),
    ]], colWidths=["*", 20*mm])
    ason_row.setStyle(TableStyle([
        ("TOPPADDING", (0,0), (-1,-1), 0),
        ("BOTTOMPADDING", (0,0), (-1,-1), 0),
    ]))
    elements.append(ason_row)
    elements.append(Spacer(1, 3*mm))
    return elements


def _build_footer(styles, record_count: int) -> list:
    now = datetime.now()
    footer_table = Table([[
        Paragraph(
            f"System : Financial &nbsp;|&nbsp; User : Administrator &nbsp;|&nbsp; "
            f"Printed Dat {now.strftime('%d-%m-%Y')} &nbsp; Printed Time {now.strftime('%I:%M:%S%p')} "
            f"&nbsp;|&nbsp; Powered By : www.intellects-solutions.com",
            styles["footer"],
        ),
        Paragraph(
            str(record_count),
            ParagraphStyle(
                "pgnum", parent=getSampleStyleSheet()["Normal"],
                fontSize=7, fontName="Helvetica", alignment=TA_RIGHT,
                textColor=colors.HexColor("#555555"),
            ),
        ),
    ]], colWidths=["*", 15*mm])
    footer_table.setStyle(TableStyle([
        ("TOPPADDING",    (0,0), (-1,-1), 0),
        ("BOTTOMPADDING", (0,0), (-1,-1), 0),
        ("VALIGN",        (0,0), (-1,-1), "BOTTOM"),
    ]))
    return [Spacer(1, 2*mm), footer_table]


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
        ("BACKGROUND",    (0,0), (-1,-1), WHITE),
        ("BOX",           (0,0), (-1,-1), 0.5, BLACK),
        ("TOPPADDING",    (0,0), (-1,-1), 4),
        ("BOTTOMPADDING", (0,0), (-1,-1), 4),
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
    def fmt_total(val):
        if val is None:
            return "-"
        try:
            f = float(val)
            return "-" if f == 0 else f"{f:,.0f}"
        except Exception:
            return str(val)

    return [
        label, "", "", "", "",
        fmt_total(row.get("invoice_amount")),
        fmt_total(row.get("due_amount")),
        fmt_total(row.get("days_0_30")),
        fmt_total(row.get("days_31_60")),
        fmt_total(row.get("days_61_90")),
        fmt_total(row.get("over_90_days")),
        fmt_total(row.get("balance")),
    ]


def _build_invoice_data_table(
    table_data, bold_rows, red_due_rows,
    subtotal_rows=None,
    customer_name_rows=None,
    salesman_header_rows=None,
    salesman_total_rows=None,
    customer_total_rows=None,
    grand_total_rows=None,
):
    subtotal_rows       = subtotal_rows        or []
    salesman_total_rows = salesman_total_rows  or []
    customer_total_rows = customer_total_rows  or []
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

    # Red due amount
    for r in red_due_rows:
        cmds.append(("TEXTCOLOR",  (6, r), (6, r), RED))

    # Subtotal rows (section Total)
    for r in subtotal_rows:
        cmds += [
            ("FONTNAME",      (0, r), (-1, r), "Helvetica-Bold"),
            ("TEXTCOLOR",     (0, r), (0, r),  RED),
            ("BOX",           (0, r), (-1, r), 0.5, colors.HexColor("#999999")),
            ("BACKGROUND",    (0, r), (-1, r), WHITE),
        ]

    # Customer total rows — boxed, black bold
    for r in customer_total_rows:
        cmds += [
            ("FONTNAME",      (0, r), (-1, r), "Helvetica-Bold"),
            ("TEXTCOLOR",     (0, r), (-1, r), BLACK),
            ("BOX",           (0, r), (-1, r), 0.5, colors.HexColor("#999999")),
            ("BACKGROUND",    (0, r), (-1, r), WHITE),
        ]

    # Salesman total rows — boxed, green text
    for r in salesman_total_rows:
        cmds += [
            ("FONTNAME",      (0, r), (-1, r), "Helvetica-Bold"),
            ("TEXTCOLOR",     (0, r), (-1, r), GREEN),
            ("BOX",           (0, r), (-1, r), 0.5, colors.HexColor("#999999")),
            ("BACKGROUND",    (0, r), (-1, r), WHITE),
        ]

    # Grand total rows — boxed, black bold
    for r in grand_total_rows:
        cmds += [
            ("FONTNAME",      (0, r), (-1, r), "Helvetica-Bold"),
            ("TEXTCOLOR",     (0, r), (-1, r), BLACK),
            ("BOX",           (0, r), (-1, r), 0.8, BLACK),
            ("BACKGROUND",    (0, r), (-1, r), WHITE),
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

    table_data           = [INVOICE_HEADERS]
    bold_rows            = []
    red_due_rows         = []
    subtotal_rows        = []
    customer_total_rows  = []
    salesman_total_rows  = []
    grand_total_rows     = []
    salesman_label_rows  = []
    customer_label_rows  = []
    section_label_rows   = []
    invoice_count        = 0

    current_salesman = None
    current_customer = None
    current_section  = None

    def _add_label_row(text, style_name, underline=False):
        label = f"<u>{text}</u>" if underline else text
        row_idx = len(table_data)
        table_data.append([Paragraph(label, styles[style_name])] + [""] * 11)
        return row_idx

    for row in rows:
        rt    = str(row.get("row_type", ""))
        ll    = str(row.get("line_label") or "")
        sl    = row.get("section_label")
        cname = row.get("customer_name") or ""
        sname = row.get("salesman_name") or ""
        scode = row.get("salesman_code") or ""

        # Salesman header
        if sname and sname != current_salesman and rt in (
            "invoice", "special_entry", "subtotal",
            "customer_header", "customer_total", "salesman_total"
        ):
            current_salesman = sname
            current_customer = None
            current_section  = None
            heading = f"{scode}      {sname}" if scode else sname
            row_idx = _add_label_row(heading, "salesman_hdr", underline=True)
            salesman_label_rows.append(row_idx)

        # Customer header
        if rt == "customer_header":
            if cname and cname != current_customer:
                current_customer = cname
                current_section  = None
                row_idx = _add_label_row(cname.upper(), "customer_hdr")
                customer_label_rows.append(row_idx)
            continue

        if rt == "invoice":
            if cname and cname != current_customer:
                current_customer = cname
                current_section  = None
                row_idx = _add_label_row(cname.upper(), "customer_hdr")
                customer_label_rows.append(row_idx)
            if sl and sl != current_section:
                current_section = sl
                row_idx = _add_label_row(sl, "section_red", underline=True)
                section_label_rows.append(row_idx)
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
                subtotal_rows.append(len(table_data))
            else:
                cells = _invoice_cells(row)
                cells[0] = label
            table_data.append(cells)

        elif rt == "subtotal":
            cells = _total_cells(row, "Total")
            idx = len(table_data)
            bold_rows.append(idx)
            subtotal_rows.append(idx)
            table_data.append(cells)

        elif rt == "customer_total":
            cells = _total_cells(row, "Customer Total")
            idx = len(table_data)
            bold_rows.append(idx)
            customer_total_rows.append(idx)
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
        t = Table(table_data, colWidths=INVOICE_COL_WIDTHS, repeatRows=1)
        cmds = [
            ("FONTNAME",      (0,0), (-1,0), "Helvetica-Bold"),
            ("FONTSIZE",      (0,0), (-1,0), 7),
            ("ALIGN",         (0,0), (-1,0), "CENTER"),
            ("VALIGN",        (0,0), (-1,0), "MIDDLE"),
            ("BACKGROUND",    (0,0), (-1,0), WHITE),
            ("BOX",           (0,0), (-1,0), 0.5, BLACK),
            ("TOPPADDING",    (0,0), (-1,0), 4),
            ("BOTTOMPADDING", (0,0), (-1,0), 4),
            ("TEXTCOLOR",     (6,0), (6,0), RED),
            ("FONTNAME",      (0,1), (-1,-1), "Helvetica"),
            ("FONTSIZE",      (0,1), (-1,-1), 7),
            ("VALIGN",        (0,1), (-1,-1), "MIDDLE"),
            ("TOPPADDING",    (0,1), (-1,-1), 2),
            ("BOTTOMPADDING", (0,1), (-1,-1), 2),
            ("LEFTPADDING",   (0,0), (-1,-1), 3),
            ("RIGHTPADDING",  (0,0), (-1,-1), 3),
            ("LINEBELOW",     (0,1), (-1,-1), 0.3, MID_GRAY),
        ]
        for col in INVOICE_NUM_COLS:
            cmds.append(("ALIGN", (col, 1), (col, -1), "RIGHT"))
        for col in range(0, 5):
            cmds.append(("ALIGN", (col, 1), (col, -1), "LEFT"))

        for r in red_due_rows:
            cmds.append(("TEXTCOLOR", (6, r), (6, r), RED))

        for r in subtotal_rows:
            cmds += [
                ("FONTNAME",   (0, r), (-1, r), "Helvetica-Bold"),
                ("TEXTCOLOR",  (0, r), (0, r),  RED),
                ("BOX",        (0, r), (-1, r), 0.5, colors.HexColor("#999999")),
                ("BACKGROUND", (0, r), (-1, r), WHITE),
                ("LINEBELOW",  (0, r), (-1, r), 0, WHITE),
            ]

        for r in customer_total_rows:
            cmds += [
                ("FONTNAME",   (0, r), (-1, r), "Helvetica-Bold"),
                ("TEXTCOLOR",  (0, r), (-1, r), BLACK),
                ("BOX",        (0, r), (-1, r), 0.5, colors.HexColor("#999999")),
                ("BACKGROUND", (0, r), (-1, r), WHITE),
                ("LINEBELOW",  (0, r), (-1, r), 0, WHITE),
            ]

        for r in salesman_total_rows:
            cmds += [
                ("FONTNAME",   (0, r), (-1, r), "Helvetica-Bold"),
                ("TEXTCOLOR",  (0, r), (-1, r), GREEN),
                ("BOX",        (0, r), (-1, r), 0.5, colors.HexColor("#999999")),
                ("BACKGROUND", (0, r), (-1, r), WHITE),
                ("LINEBELOW",  (0, r), (-1, r), 0, WHITE),
            ]

        for r in grand_total_rows:
            cmds += [
                ("FONTNAME",   (0, r), (-1, r), "Helvetica-Bold"),
                ("TEXTCOLOR",  (0, r), (-1, r), BLACK),
                ("BOX",        (0, r), (-1, r), 0.8, BLACK),
                ("BACKGROUND", (0, r), (-1, r), WHITE),
                ("FONTSIZE",   (0, r), (-1, r), 8),
                ("LINEBELOW",  (0, r), (-1, r), 0, WHITE),
            ]

        for r in salesman_label_rows:
            cmds += [
                ("SPAN",       (0, r), (-1, r)),
                ("TOPPADDING", (0, r), (-1, r), 5),
                ("BOTTOMPADDING", (0, r), (-1, r), 3),
                ("LINEBELOW",  (0, r), (-1, r), 0, WHITE),
            ]

        for r in customer_label_rows:
            cmds += [
                ("SPAN",       (0, r), (-1, r)),
                ("TOPPADDING", (0, r), (-1, r), 3),
                ("BOTTOMPADDING", (0, r), (-1, r), 2),
                ("LINEBELOW",  (0, r), (-1, r), 0, WHITE),
            ]

        for r in section_label_rows:
            cmds += [
                ("SPAN",       (0, r), (-1, r)),
                ("TOPPADDING", (0, r), (-1, r), 2),
                ("BOTTOMPADDING", (0, r), (-1, r), 2),
                ("LINEBELOW",  (0, r), (-1, r), 0, WHITE),
            ]

        t.setStyle(TableStyle(cmds))
        elements.append(t)

    elements += _build_footer(styles, invoice_count)
    doc.build(elements)
    return filepath, filename, _make_url(filename)


# ── RECEIVABLES SUMMARY PDF ──

SUMMARY_REC_COL_WIDTHS = [30*mm, 60*mm, 12*mm, 26*mm, 26*mm, 22*mm, 22*mm, 22*mm, 22*mm, 26*mm]
SUMMARY_REC_HEADERS = [
    "Customer Description", "",
    "Cr.\nDays", "Inv. Amount", "Due Amount",
    "0-30 Days", "31-60 Days", "61-90 Days", "ver 90 Days", "Balance"
]
SUMMARY_REC_NUM_COLS = list(range(2, 10))


def generate_receivables_summary_pdf(rows: list) -> tuple[str, str, str]:
    filename = f"receivables_summary_{str(uuid.uuid4())[:8]}.pdf"
    doc, filepath = _new_doc(filename)
    styles = _styles()
    now = datetime.now()
    elements = _build_header(
        styles,
        as_on=now.strftime("%d/%m/%Y"),
        detail_label="Summary",
    )
    table_data          = []
    salesman_band_rows  = []
    salesman_total_rows = []
    grand_total_rows    = []
    current_salesman    = None
    record_count        = 0

    def _summary_amt(val):
        if val is None:
            return ""
        try:
            f = float(val)
            return "" if f == 0 else f"{f:,.0f}"
        except Exception:
            return str(val)

    def _summary_total_amt(val):
        if val is None:
            return "-"
        try:
            f = float(val)
            return "-" if f == 0 else f"{f:,.0f}"
        except Exception:
            return str(val)

    for row in rows:
        rt    = str(row.get("row_type", ""))
        sname = row.get("salesman_name") or ""
        scode = row.get("salesman_code") or ""
        cname = row.get("customer_name") or ""

        if rt == "customer_total":
            record_count += 1
            if sname and sname != current_salesman:
                current_salesman = sname
                heading = Paragraph(
                    f"<u>{scode}    {sname}</u>" if scode else f"<u>{sname}</u>",
                    styles["customer_hdr"],
                )
                idx = len(table_data)
                table_data.append([heading, "", "", "", "", "", "", "", "", ""])
                salesman_band_rows.append(idx)

            cells = [
                "",
                cname,
                _int_or_blank(row.get("credit_days")),
                _summary_amt(row.get("invoice_amount")),
                _summary_amt(row.get("due_amount")),
                _summary_amt(row.get("days_0_30")),
                _summary_amt(row.get("days_31_60")),
                _summary_amt(row.get("days_61_90")),
                _summary_amt(row.get("over_90_days")),
                _summary_amt(row.get("balance")),
            ]
            table_data.append(cells)

        elif rt == "salesman_total":
            cells = [
                "Salesman Total", "", "",
                _summary_total_amt(row.get("invoice_amount")),
                _summary_total_amt(row.get("due_amount")),
                _summary_total_amt(row.get("days_0_30")),
                _summary_total_amt(row.get("days_31_60")),
                _summary_total_amt(row.get("days_61_90")),
                _summary_total_amt(row.get("over_90_days")),
                _summary_total_amt(row.get("balance")),
            ]
            idx = len(table_data)
            salesman_total_rows.append(idx)
            table_data.append(cells)
            current_salesman = None

        elif rt == "grand_total":
            cells = [
                "Grand Total", "", "",
                _summary_total_amt(row.get("invoice_amount")),
                _summary_total_amt(row.get("due_amount")),
                _summary_total_amt(row.get("days_0_30")),
                _summary_total_amt(row.get("days_31_60")),
                _summary_total_amt(row.get("days_61_90")),
                _summary_total_amt(row.get("over_90_days")),
                _summary_total_amt(row.get("balance")),
            ]
            idx = len(table_data)
            grand_total_rows.append(idx)
            table_data.append(cells)

    if not table_data:
        raise ValueError("No summary data to render.")

    full_data = [SUMMARY_REC_HEADERS] + table_data
    s_bands   = [r + 1 for r in salesman_band_rows]
    s_totals  = [r + 1 for r in salesman_total_rows]
    g_totals  = [r + 1 for r in grand_total_rows]

    t = Table(full_data, colWidths=SUMMARY_REC_COL_WIDTHS, repeatRows=1)

    cmds = [
        ("FONTNAME",      (0,0), (-1,0), "Helvetica-Bold"),
        ("FONTSIZE",      (0,0), (-1,0), 7),
        ("ALIGN",         (0,0), (-1,0), "CENTER"),
        ("VALIGN",        (0,0), (-1,0), "MIDDLE"),
        ("BACKGROUND",    (0,0), (-1,0), WHITE),
        ("BOX",           (0,0), (-1,0), 0.5, BLACK),
        ("TOPPADDING",    (0,0), (-1,0), 4),
        ("BOTTOMPADDING", (0,0), (-1,0), 4),
        ("TEXTCOLOR",     (4,0), (4,0), RED),
        ("FONTNAME",      (4,0), (4,0), "Helvetica-Bold"),

        ("FONTNAME",      (0,1), (-1,-1), "Helvetica"),
        ("FONTSIZE",      (0,1), (-1,-1), 7),
        ("VALIGN",        (0,1), (-1,-1), "MIDDLE"),
        ("TOPPADDING",    (0,1), (-1,-1), 2),
        ("BOTTOMPADDING", (0,1), (-1,-1), 2),
        ("LEFTPADDING",   (0,0), (-1,-1), 4),
        ("RIGHTPADDING",  (0,0), (-1,-1), 4),
        ("LINEBELOW",     (0,1), (-1,-1), 0.3, MID_GRAY),
        ("TEXTCOLOR",     (4,1), (4,-1), RED),
    ]

    for col in SUMMARY_REC_NUM_COLS:
        cmds.append(("ALIGN", (col, 1), (col, -1), "RIGHT"))
    for col in range(0, 2):
        cmds.append(("ALIGN", (col, 1), (col, -1), "LEFT"))

    for r in s_bands:
        cmds += [
            ("FONTNAME",      (0, r), (-1, r), "Helvetica-Bold"),
            ("FONTSIZE",      (0, r), (-1, r), 9),
            ("TEXTCOLOR",     (0, r), (-1, r), BLACK),
            ("SPAN",          (0, r), (-1, r)),
            ("TOPPADDING",    (0, r), (-1, r), 6),
            ("BOTTOMPADDING", (0, r), (-1, r), 3),
            ("ALIGN",         (0, r), (-1, r), "LEFT"),
            ("LINEBELOW",     (0, r), (-1, r), 0, WHITE),
        ]

    for r in s_totals:
        cmds += [
            ("FONTNAME",      (0, r), (-1, r), "Helvetica-Bold"),
            ("TEXTCOLOR",     (0, r), (-1, r), BLACK),
            ("BACKGROUND",    (0, r), (-1, r), WHITE),
            ("BOX",           (0, r), (-1, r), 0.5, MID_GRAY),
            ("TOPPADDING",    (0, r), (-1, r), 3),
            ("BOTTOMPADDING", (0, r), (-1, r), 3),
            ("LINEBELOW",     (0, r), (-1, r), 0, WHITE),
        ]

    for r in g_totals:
        cmds += [
            ("FONTNAME",      (0, r), (-1, r), "Helvetica-Bold"),
            ("TEXTCOLOR",     (0, r), (0, r), GREEN),
            ("TEXTCOLOR",     (1, r), (-1, r), BLACK),
            ("FONTSIZE",      (0, r), (-1, r), 8),
            ("BOX",           (0, r), (-1, r), 0.8, BLACK),
            ("TOPPADDING",    (0, r), (-1, r), 4),
            ("BOTTOMPADDING", (0, r), (-1, r), 4),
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
    cell_style = ParagraphStyle(
        "generic_cell",
        parent=getSampleStyleSheet()["Normal"],
        fontSize=7,
        leading=9,
        wordWrap="CJK",
    )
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
                text = str(val) if val is not None else ""
                cells.append(Paragraph(text, cell_style))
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
        ("BACKGROUND",    (0,0), (-1,-1), WHITE),
        ("BOX",           (0,0), (-1,-1), 0.5, BLACK),
        ("LINEBELOW",     (0,0), (-1,-1), 1.0, BLACK),
        ("TOPPADDING",    (0,0), (-1,-1), 4),
        ("BOTTOMPADDING", (0,0), (-1,-1), 4),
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

    table_data           = []
    supplier_header_rows = []
    red_due_rows         = []
    total_rows           = []
    advance_rows         = []
    grand_total_rows     = []
    invoice_count        = 0
    current_supplier     = None

    def _pay_total_amt(val):
        if val is None:
            return "-"
        try:
            f = float(val)
            return "-" if f == 0 else f"{f:,.0f}"
        except Exception:
            return str(val)

    for row in rows:
        rt       = str(row.get("row_type", ""))
        supplier = row.get("supplier_name", "") or ""
        sup_code = row.get("supplier_code", "") or ""

        if rt in ("invoice", "advance", "special_entry"):
            if supplier and supplier != current_supplier:
                current_supplier = supplier
                heading = f"{sup_code} - {supplier}" if sup_code else supplier
                table_data.append([heading] + [""] * 11)
                supplier_header_rows.append(len(table_data) - 1)

            cells = _payable_invoice_cells(row)
            due = row.get("due_amount")
            if due:
                try:
                    if float(due) > 0:
                        red_due_rows.append(len(table_data))
                except Exception:
                    pass
            if rt == "advance":
                advance_rows.append(len(table_data))
            table_data.append(cells)
            if rt == "invoice":
                invoice_count += 1

        elif rt == "supplier_total":
            if supplier and supplier != current_supplier:
                current_supplier = supplier
                heading = f"{sup_code} - {supplier}" if sup_code else supplier
                table_data.append([heading] + [""] * 11)
                supplier_header_rows.append(len(table_data) - 1)

            cells = [
                "", "", "Total", "", "", "",
                _pay_total_amt(row.get("total_invoice_amount")),
                _pay_total_amt(row.get("remaining_amount")),
                _pay_total_amt(row.get("due_amount")),
                _pay_total_amt(row.get("days_0_30")),
                _pay_total_amt(row.get("over_30_days")),
                _pay_total_amt(row.get("balance")),
            ]
            idx = len(table_data)
            total_rows.append(idx)
            table_data.append(cells)
            current_supplier = None

        elif rt == "grand_total":
            cells = [
                "Grand Total", "", "", "", "", "",
                _pay_total_amt(row.get("total_invoice_amount")),
                _pay_total_amt(row.get("remaining_amount")),
                _pay_total_amt(row.get("due_amount")),
                _pay_total_amt(row.get("days_0_30")),
                _pay_total_amt(row.get("over_30_days")),
                _pay_total_amt(row.get("balance")),
            ]
            idx = len(table_data)
            grand_total_rows.append(idx)
            table_data.append(cells)

    if table_data:
        full_data = [PAYABLE_HEADERS] + table_data
        s_headers = [r + 1 for r in supplier_header_rows]
        s_red     = [r + 1 for r in red_due_rows]
        s_totals  = [r + 1 for r in total_rows]
        s_adv     = [r + 1 for r in advance_rows]
        s_grand   = [r + 1 for r in grand_total_rows]

        t = Table(full_data, colWidths=PAYABLE_COL_WIDTHS, repeatRows=1)
        cmds = [
            ("FONTNAME",      (0,0), (-1,0), "Helvetica-Bold"),
            ("FONTSIZE",      (0,0), (-1,0), 7),
            ("ALIGN",         (0,0), (-1,0), "CENTER"),
            ("VALIGN",        (0,0), (-1,0), "MIDDLE"),
            ("BACKGROUND",    (0,0), (-1,0), WHITE),
            ("BOX",           (0,0), (-1,0), 0.5, BLACK),
            ("LINEBELOW",     (0,0), (-1,0), 1.0, BLACK),
            ("TOPPADDING",    (0,0), (-1,0), 4),
            ("BOTTOMPADDING", (0,0), (-1,0), 4),
            ("TEXTCOLOR",     (8,0), (8,0), RED),

            ("FONTNAME",      (0,1), (-1,-1), "Helvetica"),
            ("FONTSIZE",      (0,1), (-1,-1), 7),
            ("VALIGN",        (0,1), (-1,-1), "MIDDLE"),
            ("TOPPADDING",    (0,1), (-1,-1), 2),
            ("BOTTOMPADDING", (0,1), (-1,-1), 2),
            ("LEFTPADDING",   (0,0), (-1,-1), 3),
            ("RIGHTPADDING",  (0,0), (-1,-1), 3),
            ("LINEBELOW",     (0,1), (-1,-1), 0.3, MID_GRAY),
        ]
        for col in PAYABLE_NUM_COLS:
            cmds.append(("ALIGN", (col, 1), (col, -1), "RIGHT"))
        for col in range(0, 6):
            cmds.append(("ALIGN", (col, 1), (col, -1), "LEFT"))

        for r in s_headers:
            cmds += [
                ("SPAN",       (0, r), (-1, r)),
                ("FONTNAME",   (0, r), (-1, r), "Helvetica-Bold"),
                ("TEXTCOLOR",  (0, r), (-1, r), BLACK),
                ("LINEBELOW",  (0, r), (-1, r), 0, WHITE),
                ("TOPPADDING", (0, r), (-1, r), 4),
                ("BOTTOMPADDING", (0, r), (-1, r), 2),
            ]

        for r in s_red:
            cmds.append(("TEXTCOLOR", (8, r), (8, r), RED))

        for r in s_adv:
            cmds += [
                ("FONTNAME",  (0, r), (-1, r), "Helvetica-Oblique"),
                ("TEXTCOLOR", (0, r), (-1, r), BLACK),
            ]

        for r in s_totals:
            cmds += [
                ("FONTNAME",      (0, r), (-1, r), "Helvetica-Bold"),
                ("TEXTCOLOR",     (0, r), (-1, r), BLACK),
                ("BACKGROUND",    (0, r), (-1, r), WHITE),
                ("LINEABOVE",     (0, r), (-1, r), 0.8, BLACK),
                ("LINEBELOW",     (0, r), (-1, r), 0.8, BLACK),
                ("TOPPADDING",    (0, r), (-1, r), 3),
                ("BOTTOMPADDING", (0, r), (-1, r), 3),
            ]

        for r in s_grand:
            cmds += [
                ("FONTNAME",      (0, r), (-1, r), "Helvetica-Bold"),
                ("TEXTCOLOR",     (0, r), (-1, r), BLACK),
                ("BACKGROUND",    (0, r), (-1, r), WHITE),
                ("LINEABOVE",     (0, r), (-1, r), 1.0, BLACK),
                ("LINEBELOW",     (0, r), (-1, r), 1.0, BLACK),
                ("FONTSIZE",      (0, r), (-1, r), 8),
                ("TOPPADDING",    (0, r), (-1, r), 4),
                ("BOTTOMPADDING", (0, r), (-1, r), 4),
            ]

        t.setStyle(TableStyle(cmds))
        elements.append(t)

    elements += _build_footer(styles, invoice_count)
    doc.build(elements)
    return filepath, filename, _make_url(filename)


# ── PAYABLES SUMMARY PDF ──

PAYABLE_SUMMARY_COL_WIDTHS = [22*mm, 60*mm, 12*mm, 28*mm, 28*mm, 24*mm, 24*mm, 26*mm]
PAYABLE_SUMMARY_HEADERS = [
    "Supplier\nCode", "Supplier Description",
    "Cr.\nDays", "Remaining\nInv. Amount", "Due\nAmount",
    "0-30\nDays", "Over 30\nDays", "Balance"
]
PAYABLE_SUMMARY_NUM_COLS = list(range(3, 8))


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
    elements = _build_header(
        styles,
        as_on=now.strftime("%d/%m/%Y"),
        subtitle="AGING PAYABLES",
        detail_label="Summary",
    )
    hdr = Table([PAYABLE_SUMMARY_HEADERS], colWidths=PAYABLE_SUMMARY_COL_WIDTHS, repeatRows=1)
    hdr.setStyle(TableStyle([
        ("FONTNAME",      (0,0), (-1,-1), "Helvetica-Bold"),
        ("FONTSIZE",      (0,0), (-1,-1), 7),
        ("ALIGN",         (0,0), (-1,-1), "CENTER"),
        ("VALIGN",        (0,0), (-1,-1), "MIDDLE"),
        ("BACKGROUND",    (0,0), (-1,-1), WHITE),
        ("LINEABOVE",     (0,0), (-1,-1), 0.8, BLACK),
        ("LINEBELOW",     (0,0), (-1,-1), 0.8, BLACK),
        ("TOPPADDING",    (0,0), (-1,-1), 3),
        ("BOTTOMPADDING", (0,0), (-1,-1), 3),
        ("TEXTCOLOR",     (4,0), (4,0), RED),
    ]))
    elements.append(hdr)

    table_data       = []
    red_due_rows      = []
    grand_total_rows = []
    record_count     = 0

    for row in rows:
        rt = str(row.get("row_type", ""))

        if rt == "supplier_total":
            record_count += 1
            cells = [
                row.get("supplier_code") or "",
                row.get("supplier_name") or "",
                _int_or_blank(row.get("credit_days")),
                _fmt_amt(row.get("remaining_amount")),
                _fmt_amt(row.get("due_amount")),
                _fmt_amt(row.get("days_0_30")),
                _fmt_amt(row.get("over_30_days")),
                _fmt_amt(row.get("balance")),
            ]
            table_data.append(cells)
            due = row.get("due_amount")
            try:
                if due and float(due) > 0:
                    red_due_rows.append(len(table_data) - 1)
            except Exception:
                pass

        elif rt == "grand_total":
            cells = [
                "Grand Total", "", "", "",
                _fmt_amt(row.get("due_amount")),
                _fmt_amt(row.get("days_0_30")),
                _fmt_amt(row.get("over_30_days")),
                _fmt_amt(row.get("balance")),
            ]
            idx = len(table_data)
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
    ]
    for col in PAYABLE_SUMMARY_NUM_COLS:
        cmds.append(("ALIGN", (col, 0), (col, -1), "RIGHT"))
    for col in range(0, 2):
        cmds.append(("ALIGN", (col, 0), (col, -1), "LEFT"))
    for r in red_due_rows:
        cmds.append(("TEXTCOLOR", (4, r), (4, r), RED))
    for r in grand_total_rows:
        cmds += [
            ("FONTNAME",      (0, r), (-1, r), "Helvetica-Bold"),
            ("TEXTCOLOR",     (0, r), (0, r), GREEN),
            ("TEXTCOLOR",     (1, r), (-1, r), BLACK),
            ("BACKGROUND",    (0, r), (-1, r), WHITE),
            ("LINEABOVE",     (0, r), (-1, r), 0.8, BLACK),
            ("FONTSIZE",      (0, r), (-1, r), 8),
            ("TOPPADDING",    (0, r), (-1, r), 4),
            ("BOTTOMPADDING", (0, r), (-1, r), 4),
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