"""Persistence and workspace materialisation for uploaded files."""
from __future__ import annotations

from pathlib import Path
from typing import Iterable, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import logger
from app.database.models import UploadModel
from app.uploads.profiles import build_profile
from app.uploads.storage import (
    copy_into_workspace,
    delete_tree,
    directory_for,
    new_upload_id,
    relative_storage_path,
    write_stream,
)
from app.uploads.validation import (
    UploadValidationError,
    allowed_extensions,
    max_size_bytes,
    sanitize_filename,
    validate_upload_id,
)


class UploadService:
    """Stores, validates and hands out uploaded data files."""

    @staticmethod
    async def create(upload_file, session: AsyncSession) -> UploadModel:
        """Validates and persists an upload. Raises ``UploadValidationError``."""
        safe_name = sanitize_filename(getattr(upload_file, "filename", "") or "")
        upload_id = new_upload_id()
        destination = directory_for(upload_id) / safe_name

        try:
            size, digest = await write_stream(upload_file, destination, max_size_bytes())
        except UploadValidationError:
            raise
        finally:
            close = getattr(upload_file, "close", None)
            if callable(close):
                try:
                    await close()
                except Exception:  # pragma: no cover - closed twice
                    pass

        if size <= 0:
            destination.unlink(missing_ok=True)
            raise UploadValidationError("The uploaded file is empty.")

        profile = build_profile(destination, safe_name)
        record = UploadModel(
            id=upload_id,
            original_filename=safe_name,
            stored_filename=safe_name,
            storage_path=relative_storage_path(upload_id, safe_name),
            content_type=_content_type_for(safe_name),
            size_bytes=size,
            sha256=digest,
            profile_json=profile,
        )
        session.add(record)
        await session.commit()
        await session.refresh(record)
        logger.info(f"Stored upload {upload_id} ({safe_name}, {size} bytes)")
        return record

    @staticmethod
    async def get(upload_id: str, session: AsyncSession) -> Optional[UploadModel]:
        try:
            validate_upload_id(upload_id)
        except UploadValidationError:
            return None
        result = await session.execute(select(UploadModel).where(UploadModel.id == upload_id))
        return result.scalar_one_or_none()

    @staticmethod
    async def list_recent(session: AsyncSession, limit: int = 20) -> List[UploadModel]:
        result = await session.execute(
            select(UploadModel).order_by(UploadModel.created_at.desc()).limit(limit)
        )
        return list(result.scalars().all())

    @staticmethod
    async def validate_ids(upload_ids: Iterable[str], session: AsyncSession) -> List[UploadModel]:
        """Ensures every referenced upload exists, without linking anything."""
        records: List[UploadModel] = []
        missing: List[str] = []
        for upload_id in upload_ids or []:
            record = await UploadService.get(str(upload_id), session)
            if record is None:
                missing.append(str(upload_id))
            else:
                records.append(record)
        if missing:
            raise UploadValidationError(
                "Unknown upload reference(s): " + ", ".join(missing[:5])
            )
        return records

    @staticmethod
    async def resolve_for_task(
        upload_ids: Iterable[str], task_id: str, session: AsyncSession
    ) -> List[UploadModel]:
        """Loads uploads for a task and records the association.

        The whole set is validated before anything is linked, so a task either
        gets all of its inputs or is rejected outright.
        """
        unique_ids: List[str] = []
        for raw in upload_ids or []:
            if raw and raw not in unique_ids:
                unique_ids.append(str(raw))
        if not unique_ids:
            return []

        records: List[UploadModel] = []
        missing: List[str] = []
        for upload_id in unique_ids:
            record = await UploadService.get(upload_id, session)
            if record is None:
                missing.append(upload_id)
            else:
                records.append(record)
        if missing:
            raise UploadValidationError(
                "Unknown upload reference(s): " + ", ".join(missing[:5])
            )

        for record in records:
            if record.task_id is None:
                record.task_id = task_id
        await session.commit()
        return records

    @staticmethod
    async def delete(upload_id: str, session: AsyncSession) -> bool:
        record = await UploadService.get(upload_id, session)
        if record is None:
            return False
        delete_tree(record.storage_path)
        await session.delete(record)
        await session.commit()
        return True

    @staticmethod
    def materialize(record: UploadModel, workspace: Path) -> str:
        """Copies an upload into ``<workspace>/inputs`` as a read-only file.

        Returns the workspace-relative path that generated code should use.
        """
        from app.uploads.storage import absolute_storage_path

        source = absolute_storage_path(record.storage_path)
        return copy_into_workspace(source, workspace, record.stored_filename)


def _content_type_for(safe_name: str) -> str:
    from app.uploads.validation import CONTENT_TYPES

    suffix = "." + safe_name.rpartition(".")[2].lower()
    if suffix in CONTENT_TYPES:
        return CONTENT_TYPES[suffix]
    return "application/octet-stream"  # pragma: no cover - extension already validated


def public_profile(profile: Optional[dict]) -> dict:
    """Profile as exposed over HTTP (internal prompt text removed)."""
    if not profile:
        return {}
    return {key: value for key, value in profile.items() if key != "prompt_hint"}


def supported_extensions() -> List[str]:
    return list(allowed_extensions())
