"""
routes/document_routes.py
Serves generated PDF files.
"""
from fastapi import APIRouter
from fastapi.responses import FileResponse
from tools.pdf import get_pdf_path

router = APIRouter(tags=["documents"])

@router.get("/documents/{filename}")
def serve_document(filename: str):
    path = get_pdf_path(filename)
    if not path:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Not Found")
    return FileResponse(path, media_type="application/pdf")