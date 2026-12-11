"""FastAPI Routes for Task Lifecycle Management."""
from typing import Any, Dict
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File, status
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import TaskModel, ValidationModel
from app.database.repositories import TaskRepository
from app.database.session import get_db_session
from app.schemas.enums import EventType, TaskState
from app.schemas.task import (
    ArtifactSummary,
    CodeVersionSummary,
    ExecutionSummary,
    TaskCreateRequest,
    TaskResponse,
    UploadSummary,
)
from app.services.task_service import TaskService
from app.uploads.service import UploadService
from app.uploads.validation import UploadValidationError

router = APIRouter(prefix="/tasks", tags=["Tasks"])


def _latest_per_filename(artifacts):
    """One entry per filename: retries re-archive the same deliverable."""
    latest = {}
    for artifact in artifacts:
        latest[artifact.filename] = artifact
    return list(latest.values())

_MEMORY_EVENTS = {
    EventType.MEMORY_LOOKUP.value,
    EventType.MEMORY_HIT.value,
    EventType.MEMORY_MISS.value,
    EventType.MEMORY_REUSE_SUCCEEDED.value,
    EventType.MEMORY_REUSE_FAILED.value,
    EventType.MEMORY_STORED.value,
    EventType.MEMORY_INVALIDATED.value,
}


def _summarize_memory_events(events) -> tuple:
    """Derives (memory_summary, reused_from_memory) from persisted task events."""
    relevant = [e for e in events if e.event_type in _MEMORY_EVENTS]
    if not relevant:
        return None, False

    summary: Dict[str, Any] = {
        "decision": None,
        "entry_id": None,
        "match_type": None,
        "reuse_succeeded": False,
        "reuse_failed": False,
        "stored_entry_id": None,
        "tokens_saved_estimate": None,
        "required_generation": True,
    }

    for event in relevant:
        details = event.details_json or {}
        if event.event_type == EventType.MEMORY_LOOKUP.value:
            summary["decision"] = "lookup"
        elif event.event_type == EventType.MEMORY_HIT.value:
            summary["decision"] = "hit"
            summary["entry_id"] = details.get("entry_id")
            summary["match_type"] = details.get("match_type")
            summary["tokens_saved_estimate"] = details.get("tokens_saved_estimate")
        elif event.event_type == EventType.MEMORY_MISS.value:
            summary["decision"] = "miss"
            summary["reasons"] = details.get("reasons", [])
        elif event.event_type == EventType.MEMORY_REUSE_SUCCEEDED.value:
            summary["reuse_succeeded"] = True
            summary["required_generation"] = False
            summary["tokens_saved_estimate"] = details.get("tokens_saved_estimate")
        elif event.event_type == EventType.MEMORY_REUSE_FAILED.value:
            summary["reuse_failed"] = True
            summary["stale_reason"] = details.get("reason")
            summary["stale_outcome"] = details.get("outcome")
        elif event.event_type == EventType.MEMORY_STORED.value:
            summary["stored_entry_id"] = details.get("entry_id")

    return summary, bool(summary["reuse_succeeded"])


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def create_task(req: TaskCreateRequest):
    """Submits a new task for asynchronous autonomous execution."""
    try:
        task_id = await TaskService.create_and_spawn_task(
            prompt=req.prompt,
            max_retries=req.max_retries,
            network_policy=req.network_policy,
            initial_files=req.initial_files,
            upload_ids=req.upload_ids,
        )
    except UploadValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "task_id": task_id,
        "status": "accepted",
        "state": TaskState.RECEIVED.value,
        "message": "Task received and queued for autonomous planning and execution."
    }


@router.get("", response_model=Dict[str, Any])
async def list_tasks(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db_session),
):
    """Lists recent tasks with high-level statistics."""
    stmt = select(TaskModel).order_by(desc(TaskModel.created_at)).offset(offset).limit(limit)
    res = await db.execute(stmt)
    tasks = res.scalars().all()

    # Aggregate platform statistics
    total_q = select(func.count(TaskModel.id))
    completed_q = select(func.count(TaskModel.id)).where(TaskModel.state == TaskState.COMPLETED.value)
    failed_q = select(func.count(TaskModel.id)).where(TaskModel.state == TaskState.FAILED.value)

    total_count = (await db.execute(total_q)).scalar() or 0
    completed_count = (await db.execute(completed_q)).scalar() or 0
    failed_count = (await db.execute(failed_q)).scalar() or 0

    return {
        "tasks": [
            {
                "id": t.id,
                "prompt": t.prompt,
                "state": t.state,
                "current_attempt": t.current_attempt,
                "max_retries": t.max_retries,
                "created_at": t.created_at.isoformat() if t.created_at else None,
                "completed_at": t.completed_at.isoformat() if t.completed_at else None,
                "duration_sec": t.total_duration_sec,
                "final_status": t.final_status,
            }
            for t in tasks
        ],
        "stats": {
            "total_tasks": total_count,
            "completed_tasks": completed_count,
            "failed_tasks": failed_count,
            "success_rate": round(completed_count / total_count, 2) if total_count > 0 else 0.0,
        }
    }


@router.get("/{task_id}", response_model=TaskResponse)
async def get_task(task_id: str, db: AsyncSession = Depends(get_db_session)):
    """Retrieves comprehensive task state, code versions, artifacts, and plan."""
    repo = TaskRepository(db)
    task = await repo.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail=f"Task '{task_id}' not found.")

    # Fetch related items
    code_vers = await repo.get_code_versions(task_id)
    artifacts = await repo.get_artifacts(task_id)
    latest_plan = await repo.get_latest_plan(task_id)

    # Fetch latest validation
    val_stmt = select(ValidationModel).where(ValidationModel.task_id == task_id).order_by(desc(ValidationModel.attempt))
    latest_val = (await db.execute(val_stmt)).scalars().first()

    # Execution + input records are part of the answer: "it exited 0" is not
    # enough, so the client can inspect every attempt and the files it consumed.
    executions = await repo.get_executions(task_id)
    task_uploads = await repo.get_uploads(task_id)

    # Reconstruct the task-memory decision from the persisted event stream
    events = await repo.get_task_events(task_id)
    memory_info, reused_from_memory = _summarize_memory_events(events)

    return TaskResponse(
        task_id=task.id,
        prompt=task.prompt,
        state=TaskState(task.state),
        current_attempt=task.current_attempt,
        max_retries=task.max_retries,
        created_at=task.created_at.isoformat() if task.created_at else "",
        completed_at=task.completed_at.isoformat() if task.completed_at else None,
        total_duration_sec=task.total_duration_sec or 0.0,
        final_status=task.final_status,
        error_message=task.error_message,
        plan=latest_plan.raw_plan_json if latest_plan else None,
        artifacts=[
            ArtifactSummary(
                filename=a.filename,
                file_type=a.file_type,
                file_size_bytes=a.file_size_bytes,
                storage_path=a.storage_path,
                sha256_hash=a.sha256_hash,
            )
            for a in _latest_per_filename(artifacts)
        ],
        code_versions=[
            CodeVersionSummary(
                version=cv.version,
                version_tag=cv.version_tag,
                entrypoint=cv.entrypoint,
                agent=cv.agent_name,
                modification_reason=cv.modification_reason,
                diff_from_parent=cv.diff_from_parent,
                created_at=cv.created_at.isoformat() if cv.created_at else "",
            )
            for cv in code_vers
        ],
        latest_code=code_vers[-1].source_code if code_vers else None,
        validation_passed=latest_val.passed if latest_val else False,
        validation_score=latest_val.score if latest_val else None,
        validation_failures=(latest_val.failures_json or []) if latest_val else [],
        executions=[
            ExecutionSummary(
                attempt=e.attempt,
                exit_code=e.exit_code,
                duration_ms=e.duration_ms or 0.0,
                cpu_usage_pct=e.cpu_usage_pct or 0.0,
                memory_usage_mb=e.memory_usage_mb or 0.0,
                oom_killed=bool(e.oom_killed),
                timeout=bool(e.timeout),
                stderr_excerpt=(e.stderr or "")[:600] or None,
                stdout_excerpt=(e.stdout or "")[:600] or None,
            )
            for e in executions
        ],
        uploads=[
            UploadSummary(
                upload_id=u.id,
                filename=u.original_filename,
                size_bytes=u.size_bytes or 0,
            )
            for u in task_uploads
        ],
        reused_from_memory=reused_from_memory,
        memory=memory_info,
    )


@router.post("/{task_id}/cancel")
async def cancel_task(task_id: str):
    """Human override: cancels an active task execution."""
    success = await TaskService.cancel_task(task_id)
    if not success:
        raise HTTPException(status_code=400, detail="Task is already terminal or does not exist.")
    return {"task_id": task_id, "status": "cancelled", "message": "Task cancellation signal sent."}


@router.get("/{task_id}/events")
async def get_task_events(task_id: str, db: AsyncSession = Depends(get_db_session)):
    """Retrieves full chronological audit trail of events for a task."""
    repo = TaskRepository(db)
    events = await repo.get_task_events(task_id)
    return [
        {
            "id": e.id,
            "event_type": e.event_type,
            "attempt": e.attempt,
            "agent_name": e.agent_name,
            "details": e.details_json,
            "timestamp": e.timestamp.isoformat() if e.timestamp else "",
        }
        for e in events
    ]


@router.post("/upload", status_code=status.HTTP_201_CREATED)
async def upload_dataset(
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_db_session),
):
    """Legacy alias for ``POST /api/uploads``.

    Kept for compatibility. It no longer writes to a caller-named path: the
    filename is sanitised, the type and size are enforced, and no server path is
    returned.
    """
    try:
        record = await UploadService.create(file, session)
    except UploadValidationError as exc:
        message = str(exc)
        raise HTTPException(
            status_code=(
                413
                if "exceeds" in message.lower()
                else status.HTTP_400_BAD_REQUEST
            ),
            detail=message,
        ) from exc
    return {
        "upload_id": record.id,
        "filename": record.original_filename,
        "size_bytes": record.size_bytes,
        "message": "File uploaded. Pass this upload_id when creating the task.",
    }
