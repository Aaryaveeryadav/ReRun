"""Persistent Task Memory inspection API.

Read-only visibility into the reuse cache, plus an operator escape hatch to
reject an entry that is known to be bad.
"""
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_db_session
from app.memory.service import TaskMemoryService
from app.memory.store import TaskMemoryStore
from app.schemas.enums import MemoryStatus

router = APIRouter(prefix="/memory", tags=["Task Memory"])


def _entry_summary(entry) -> Dict[str, Any]:
    return {
        "id": entry.id,
        "task_key": entry.task_key,
        "prompt": entry.prompt,
        "normalized_task": entry.normalized_task,
        "project_key": entry.project_key,
        "language": entry.language,
        "runtime_version": entry.runtime_version,
        "dependencies": entry.dependencies_json or [],
        "constraints": entry.constraints_json or {},
        "input_files": entry.input_files_json or [],
        "entrypoint": entry.entrypoint,
        "validation_passed": entry.validation_passed,
        "validation_score": entry.validation_score,
        "status": entry.status,
        "match_type": entry.match_type,
        "similarity_score": entry.similarity_score,
        "reuse_count": entry.reuse_count,
        "failure_count": entry.failure_count,
        "last_failure_reason": entry.last_failure_reason,
        "generation_tokens": entry.generation_tokens,
        "artifacts": [
            {
                "filename": a.get("filename"),
                "file_type": a.get("file_type"),
                "file_size_bytes": a.get("file_size_bytes"),
            }
            for a in (entry.artifacts_json or [])
        ],
        "source_task_id": entry.source_task_id,
        "created_at": entry.created_at.isoformat() if entry.created_at else None,
        "last_validated_at": entry.last_validated_at.isoformat() if entry.last_validated_at else None,
        "last_used_at": entry.last_used_at.isoformat() if entry.last_used_at else None,
    }


@router.get("", response_model=Dict[str, Any])
async def list_memory_entries(
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
    status: Optional[str] = Query(None, description="Filter by VALIDATED / STALE / REJECTED / UNVALIDATED"),
    db: AsyncSession = Depends(get_db_session),
):
    """Lists stored solutions with aggregate reuse statistics."""
    store = TaskMemoryStore(db)
    entries: List[Any] = await store.list_entries(limit=limit, offset=offset, status=status)
    stats = await store.stats()
    return {
        "entries": [_entry_summary(e) for e in entries],
        "stats": stats,
    }


@router.get("/{entry_id}", response_model=Dict[str, Any])
async def get_memory_entry(entry_id: str, db: AsyncSession = Depends(get_db_session)):
    """Returns one memory entry, including the stored source code."""
    store = TaskMemoryStore(db)
    entry = await store.get(entry_id)
    if not entry:
        raise HTTPException(status_code=404, detail=f"Memory entry '{entry_id}' not found.")
    payload = _entry_summary(entry)
    payload["source_code"] = entry.source_code
    payload["validation"] = entry.validation_json
    return payload


@router.post("/{entry_id}/invalidate", response_model=Dict[str, Any])
async def invalidate_memory_entry(entry_id: str, db: AsyncSession = Depends(get_db_session)):
    """Operator override: marks an entry REJECTED so it can never be reused."""
    service = TaskMemoryService(session=db)
    entry = await service.invalidate(entry_id, reason="manually invalidated via API")
    if not entry:
        raise HTTPException(status_code=404, detail=f"Memory entry '{entry_id}' not found.")
    return {
        "entry_id": entry.id,
        "status": entry.status,
        "message": "Memory entry rejected; it will not be reused.",
        "allowed_statuses": [s.value for s in MemoryStatus],
    }
