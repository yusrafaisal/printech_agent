"""
routes/document_routes.py
Serves generated PDFs and ERP sales tax invoice PDFs.
"""
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from tools.pdf import get_pdf_path
from tools.invoice_finder import get_invoice_pdf_path

router = APIRouter(tags=["documents"])


@router.get("/documents/{filename}")
def serve_document(filename: str):
    """Serve generated receivable/payable PDFs."""
    path = get_pdf_path(filename)
    if not path:
        raise HTTPException(status_code=404, detail="Not Found")
    return FileResponse(path, media_type="application/pdf")


@router.get("/documents/stax/{filename}")
def serve_invoice_pdf(filename: str, customer: str = ""):
    """Serve ERP sales tax invoice PDFs from customer folder."""
    if not customer:
        raise HTTPException(status_code=400, detail="Customer name required")
    path = get_invoice_pdf_path(filename, customer)
    if not path:
        raise HTTPException(status_code=404, detail="Invoice PDF not found")
    return FileResponse(path, media_type="application/pdf")