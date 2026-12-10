"""Data upload endpoints.

Uploads are untrusted: names are sanitised, extensions allowlisted and sizes
enforced while streaming. Responses never contain server filesystem paths.
"""
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.database.session import get_db_session
from app.uploads.service import UploadService, public_profile, supported_extensions
from app.uploads.validation import UploadValidationError, max_size_bytes

router = APIRouter(prefix="/uploads", tags=["Uploads"])


def _serialize(record) -> dict:
    return {
        "upload_id": record.id,
        "filename": record.original_filename,
        "size_bytes": record.size_bytes,
        "content_type": record.content_type,
        "profile": public_profile(record.profile_json),
        "task_id": record.task_id,
        "created_at": record.created_at.isoformat() if record.created_at else None,
    }


@router.get("/limits")
async def upload_limits() -> dict:
    """Limits advertised to the UI before a file is chosen."""
    return {
        "max_size_bytes": max_size_bytes(),
        "max_size_mb": round(max_size_bytes() / (1024 * 1024), 1),
        "allowed_extensions": supported_extensions(),
        "xlsx_supported": ".xlsx" in supported_extensions(),
    }


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_upload(
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    """Accepts a CSV/JSON/TXT/Markdown/XLSX file and returns its profile."""
    try:
        record = await UploadService.create(file, session)
    except UploadValidationError as exc:
        message = str(exc)
        code = (
            413
            if "exceeds" in message.lower()
            else status.HTTP_400_BAD_REQUEST
        )
        raise HTTPException(status_code=code, detail=message) from exc
    return _serialize(record)


@router.get("")
async def list_uploads(
    limit: int = Query(20, ge=1, le=100),
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    records = await UploadService.list_recent(session, limit=limit)
    return {"uploads": [_serialize(record) for record in records]}


@router.get("/{upload_id}")
async def get_upload(
    upload_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    record = await UploadService.get(upload_id, session)
    if record is None:
        raise HTTPException(status_code=404, detail="Upload not found.")
    return _serialize(record)


@router.delete("/{upload_id}", status_code=status.HTTP_200_OK)
async def delete_upload(
    upload_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    deleted = await UploadService.delete(upload_id, session)
    if not deleted:
        raise HTTPException(status_code=404, detail="Upload not found.")
    return {"upload_id": upload_id, "deleted": True}


# Exposed for tests and for the health payload.
def upload_policy() -> dict:
    return {
        "max_upload_size_bytes": settings.MAX_UPLOAD_SIZE_BYTES,
        "allowed_extensions": supported_extensions(),
    }
