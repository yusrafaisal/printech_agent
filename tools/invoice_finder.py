"""
tools/invoice_finder.py
Sales Tax / Commercial Invoice finder.

Flow:
1. Find customer folder on ERP network drive (fuzzy folder name match)
2. Scan all PDFs in folder
3. Month-level filter from invoice number filename (fast)
4. Exact date filter via pdfplumber text search (when specific date given)
5. Item keyword filter via pdfplumber text search
No DB dependency — works for cleared invoices too.
"""
import os
import re
from datetime import datetime
from difflib import get_close_matches

import pdfplumber

from config import ERP_REPORTS_BASE_PATH


# ── Folder resolution ──

def _find_customer_folder(customer_name: str) -> str | None:
    base = ERP_REPORTS_BASE_PATH
    if not os.path.exists(base):
        raise FileNotFoundError(f"ERP network drive not accessible: {base}")

    folders = [f for f in os.listdir(base) if os.path.isdir(os.path.join(base, f))]
    if not folders:
        return None

    def norm(s): return re.sub(r'\s+', ' ', s.lower().strip())

    target = norm(customer_name)
    folder_map = {norm(f): f for f in folders}

    if target in folder_map:
        return os.path.join(base, folder_map[target])

    matches = get_close_matches(target, folder_map.keys(), n=1, cutoff=0.5)
    if matches:
        return os.path.join(base, folder_map[matches[0]])

    return None


# ── Invoice number date parsing ──

def _parse_inv_year_month(inv_no: str):
    """
    Extract year/month from invoice number filename.
    '26040214' → (2026, 4)
    '26040214.pdf' also handled.
    """
    digits = re.sub(r'\D', '', inv_no)
    if len(digits) >= 4:
        try:
            year = 2000 + int(digits[:2])
            month = int(digits[2:4])
            if 1 <= month <= 12:
                return year, month
        except Exception:
            pass
    return None, None


# ── pdfplumber text search ──

def _extract_pdf_text(pdf_path: str) -> str:
    """Extract all text from PDF."""
    try:
        with pdfplumber.open(pdf_path) as pdf:
            return " ".join(
                page.extract_text() or "" for page in pdf.pages
            )
    except Exception:
        return ""


def _date_in_text(text: str, date_str: str) -> bool:
    """
    Check if a date appears in PDF text.
    date_str: 'YYYY-MM-DD'
    Checks multiple formats: 15-Apr-2026, 15/04/2026, 15-04-2026
    """
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        formats = [
            dt.strftime("%d-%b-%Y"),            # 15-Apr-2026
            dt.strftime("%d/%m/%Y"),            # 15/04/2026
            dt.strftime("%d-%m-%Y"),            # 15-04-2026
            f"{dt.day}-{dt.strftime('%b-%Y')}",  # 5-Apr-2026 (no zero pad, Windows safe)
        ]
    except Exception:
        formats = [date_str]
    return any(f in text for f in formats)


def _item_in_text(text: str, item_keyword: str) -> bool:
    return item_keyword.lower().strip() in text.lower()


# ── Main public function ──

def find_sales_tax_invoices(
    customer_name: str,
    date_from: str = None,      # 'YYYY-MM-DD'
    date_to: str = None,        # 'YYYY-MM-DD'
    invoice_no_filter: str = None,
    item_keyword: str = None,
) -> dict:
    """
    Find sales tax invoice PDFs for a customer.
    Pure folder scan — no DB dependency.
    """
    # Step 1: Find folder
    try:
        folder_path = _find_customer_folder(customer_name)
    except FileNotFoundError as e:
        return {"error": str(e), "found": []}

    if not folder_path:
        return {"error": f"No folder found for customer '{customer_name}' on ERP drive.", "found": []}

    # Step 2: Scan all PDFs
    try:
        all_files = [f for f in os.listdir(folder_path) if f.lower().endswith(".pdf")]
    except Exception as e:
        return {"error": f"Cannot read folder: {str(e)}", "found": []}

    if not all_files:
        return {"error": f"No invoice PDFs found for '{customer_name}'.", "found": []}

    # Parse date filters
    df = datetime.strptime(date_from, "%Y-%m-%d") if date_from else None
    dt = datetime.strptime(date_to, "%Y-%m-%d") if date_to else None
    exact_date = (date_from == date_to and date_from is not None)

    # Step 3: Month-level filter from filename (fast, no PDF opening)
    month_filtered = []
    for f in all_files:
        inv_no = os.path.splitext(f)[0]

        if invoice_no_filter and invoice_no_filter.lower() not in inv_no.lower():
            continue

        if df or dt:
            year, month = _parse_inv_year_month(inv_no)
            if year is None:
                continue
            # Month-level comparison
            inv_month_start = datetime(year, month, 1)
            if df:
                df_month = datetime(df.year, df.month, 1)
                if inv_month_start < df_month:
                    continue
            if dt:
                dt_month = datetime(dt.year, dt.month, 1)
                if inv_month_start > dt_month:
                    continue

        month_filtered.append({
            "invoice_no": inv_no,
            "filename": f,
            "path": os.path.join(folder_path, f),
        })

    if not month_filtered:
        return {
            "error": f"No invoices found for '{customer_name}' in the given date range.",
            "found": [], "total_in_folder": len(all_files)
        }

    # Step 4: pdfplumber for exact date and/or item keyword
    # Only open PDFs when needed
    needs_pdf_search = exact_date or bool(item_keyword)
    found = []

    for item in month_filtered:
        if needs_pdf_search:
            text = _extract_pdf_text(item["path"])
            # Exact date check
            if exact_date and not _date_in_text(text, date_from):
                continue
            # Item keyword check
            if item_keyword and not _item_in_text(text, item_keyword):
                continue

        found.append(item)

    if not found:
        msg = f"No invoices found for '{customer_name}'"
        if date_from:
            msg += f" on {date_from}" if exact_date else f" from {date_from} to {date_to}"
        if item_keyword:
            msg += f" containing item '{item_keyword}'"
        return {"error": msg, "found": [], "total_in_folder": len(all_files)}

    return {
        "found": found,
        "total_in_folder": len(all_files),
        "total_pdfs_found": len(found),
        "folder_path": folder_path,
    }


def get_invoice_pdf_path(filename: str, customer_name: str) -> str | None:
    """Resolve a PDF path for serving via document route."""
    try:
        folder = _find_customer_folder(customer_name)
    except Exception:
        return None
    if not folder:
        return None
    path = os.path.join(folder, filename)
    return path if os.path.exists(path) else None