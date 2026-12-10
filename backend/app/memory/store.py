"""Persistence layer for reusable, previously validated solutions."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import TaskMemoryModel
from app.schemas.enums import MemoryStatus


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class StoredMemoryEntry:
    """Row + context needed by the reuse decision (avoids detached-ORM access)."""

    model: TaskMemoryModel

    @property
    def id(self) -> str:
        return self.model.id

    @property
    def status(self) -> str:
        return self.model.status

    @property
    def is_reusable(self) -> bool:
        return (
            self.model.status == MemoryStatus.VALIDATED.value
            and bool(self.model.validation_passed)
        )


class TaskMemoryStore:
    """Deterministic, indexed access to the task-memory table."""

    def __init__(self, session: AsyncSession):
        self.session = session

    # ------------------------------------------------------------------- reads
    async def find_by_task_key(
        self,
        key: str,
        limit: Optional[int] = None,
        statuses: Optional[Sequence[str]] = None,
    ) -> List[TaskMemoryModel]:
        """Candidate rows for a normalized task key, newest-validated first."""
        stmt = select(TaskMemoryModel).where(TaskMemoryModel.task_key == key)
        if statuses:
            stmt = stmt.where(TaskMemoryModel.status.in_(list(statuses)))
        stmt = stmt.order_by(
            TaskMemoryModel.last_validated_at.desc(),
            TaskMemoryModel.created_at.desc(),
        ).limit(limit or 25)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def find_validated_recent(self, limit: Optional[int] = None) -> List[TaskMemoryModel]:
        """Recent validated entries, used only for bounded near-duplicate search."""
        stmt = (
            select(TaskMemoryModel)
            .where(
                TaskMemoryModel.status == MemoryStatus.VALIDATED.value,
                TaskMemoryModel.validation_passed.is_(True),
            )
            .order_by(TaskMemoryModel.last_validated_at.desc())
            .limit(limit or 25)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get(self, entry_id: str) -> Optional[TaskMemoryModel]:
        stmt = select(TaskMemoryModel).where(TaskMemoryModel.id == entry_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def find_by_key_and_context(
        self, key: str, context_fingerprint: str
    ) -> Optional[TaskMemoryModel]:
        stmt = select(TaskMemoryModel).where(
            TaskMemoryModel.task_key == key,
            TaskMemoryModel.context_fingerprint == context_fingerprint,
        )
        result = await self.session.execute(stmt)
        return result.scalars().first()

    async def list_entries(
        self, limit: int = 50, offset: int = 0, status: Optional[str] = None
    ) -> List[TaskMemoryModel]:
        stmt = select(TaskMemoryModel)
        if status:
            stmt = stmt.where(TaskMemoryModel.status == status)
        stmt = stmt.order_by(TaskMemoryModel.created_at.desc()).offset(offset).limit(limit)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def stats(self) -> Dict[str, Any]:
        total = (await self.session.execute(select(func.count(TaskMemoryModel.id)))).scalar() or 0
        validated = (
            await self.session.execute(
                select(func.count(TaskMemoryModel.id)).where(
                    TaskMemoryModel.status == MemoryStatus.VALIDATED.value
                )
            )
        ).scalar() or 0
        stale = (
            await self.session.execute(
                select(func.count(TaskMemoryModel.id)).where(
                    TaskMemoryModel.status == MemoryStatus.STALE.value
                )
            )
        ).scalar() or 0
        reuse_count = (
            await self.session.execute(select(func.coalesce(func.sum(TaskMemoryModel.reuse_count), 0)))
        ).scalar() or 0
        tokens = (
            await self.session.execute(
                select(func.coalesce(func.sum(TaskMemoryModel.generation_tokens), 0)).where(
                    TaskMemoryModel.generation_tokens.is_not(None)
                )
            )
        ).scalar() or 0
        return {
            "total_entries": int(total),
            "validated_entries": int(validated),
            "stale_entries": int(stale),
            "total_reuses": int(reuse_count),
            "tokens_saved_estimate": int(tokens) if int(tokens) > 0 else None,
        }

    # ------------------------------------------------------------------ writes
    async def upsert_validated(
        self,
        *,
        task_key_value: str,
        normalized_task: str,
        prompt: str,
        context: Dict[str, Any],
        context_fingerprint: str,
        source_code: str,
        entrypoint: str,
        plan: Optional[Dict[str, Any]],
        artifacts: List[Dict[str, Any]],
        validation: Dict[str, Any],
        generation_tokens: Optional[int],
        source_task_id: Optional[str],
    ) -> TaskMemoryModel:
        """Inserts a validated solution or refreshes the existing equivalent one."""
        existing = await self.find_by_key_and_context(task_key_value, context_fingerprint)

        if existing is None:
            entry = TaskMemoryModel(
                task_key=task_key_value,
                normalized_task=normalized_task,
                prompt=prompt,
                project_key=context.get("project_key", ""),
                language=context.get("language", "python"),
                runtime_version=context.get("runtime_version", ""),
                dependencies_json=context.get("dependencies", []),
                constraints_json=context.get("constraints", {}),
                input_files_json=context.get("input_files", []),
                context_fingerprint=context_fingerprint,
                source_code=source_code,
                entrypoint=entrypoint,
                plan_json=plan,
                artifacts_json=artifacts,
                validation_passed=True,
                validation_score=float(validation.get("score", 0.0)),
                validation_json=validation,
                status=MemoryStatus.VALIDATED.value,
                generation_tokens=generation_tokens,
                reuse_count=0,
                source_task_id=source_task_id,
                last_validated_at=_utc_now(),
            )
            self.session.add(entry)
            await self.session.commit()
            await self.session.refresh(entry)
            return entry

        # Same task + same context: refresh in place, never duplicate.
        existing.normalized_task = normalized_task
        existing.prompt = prompt
        existing.source_code = source_code
        existing.entrypoint = entrypoint
        existing.plan_json = plan
        existing.artifacts_json = artifacts
        existing.validation_passed = True
        existing.validation_score = float(validation.get("score", 0.0))
        existing.validation_json = validation
        existing.status = MemoryStatus.VALIDATED.value
        existing.source_task_id = source_task_id or existing.source_task_id
        existing.last_validated_at = _utc_now()
        existing.updated_at = _utc_now()
        if generation_tokens:
            existing.generation_tokens = generation_tokens
        await self.session.commit()
        await self.session.refresh(existing)
        return existing

    async def touch_reuse(self, entry_id: str) -> None:
        entry = await self.get(entry_id)
        if not entry:
            return
        entry.reuse_count = (entry.reuse_count or 0) + 1
        entry.last_used_at = _utc_now()
        entry.updated_at = _utc_now()
        await self.session.commit()

    async def mark_status(
        self,
        entry_id: str,
        status: MemoryStatus,
        reason: Optional[str] = None,
        count_failure: bool = False,
    ) -> Optional[TaskMemoryModel]:
        entry = await self.get(entry_id)
        if not entry:
            return None
        entry.status = status.value
        entry.updated_at = _utc_now()
        if count_failure:
            entry.failure_count = (entry.failure_count or 0) + 1
        if reason:
            entry.last_failure_reason = reason
        await self.session.commit()
        await self.session.refresh(entry)
        return entry
