"""Task-memory decision service.

Single place that answers the question:

    "Has this exact task already been solved, in a compatible context, with a
     solution that passed validation?"

Decision rule (mirrors the platform requirement):

    reuse  <=>  entry.status == VALIDATED
            and entry.validation_passed is True
            and context is compatible
            and (exact normalized task match
                 or supported similarity score >= settings.MEMORY_MIN_SIMILARITY)

About semantic similarity: this repository ships **no** semantic/embedding
mechanism. Nothing here adds a paid model or a network call for similarity, so
the near-duplicate branch is inert by default and exact matching is used. A
caller may inject ``similarity_fn`` (must be local and deterministic) to enable
the >= 0.92 branch; the threshold and the context gate are enforced regardless.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import logger
from app.database.session import AsyncSessionLocal
from app.memory.context import (
    MemoryContext,
    check_context_compatibility,
    context_from_stored,
    normalize_task,
    task_key,
)
from app.memory.store import TaskMemoryStore
from app.schemas.enums import MemoryMatchType, MemoryStatus

SimilarityFn = Callable[[str, str], float]


@dataclass
class MemoryDecision:
    """Outcome of a memory lookup, safe to serialize into an event payload."""

    reused: bool = False
    match_type: str = MemoryMatchType.NONE.value
    similarity: float = 0.0
    entry_id: Optional[str] = None
    entry: Any = None
    reasons: List[str] = field(default_factory=list)
    candidates_considered: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "reused": self.reused,
            "match_type": self.match_type,
            "similarity": round(self.similarity, 4),
            "entry_id": self.entry_id,
            "candidates_considered": self.candidates_considered,
            "reasons": list(self.reasons),
        }


class TaskMemoryService:
    """Lookup / store / invalidate reusable validated solutions."""

    def __init__(
        self,
        session: Optional[AsyncSession] = None,
        store: Optional[TaskMemoryStore] = None,
        similarity_fn: Optional[SimilarityFn] = None,
    ):
        self.store = store or (TaskMemoryStore(session) if session else None)
        self.similarity_fn = similarity_fn

    @asynccontextmanager
    async def _open_store(self):
        """Uses the injected session, or opens a short-lived one for CLI/test runs."""
        if self.store is not None:
            yield self.store
            return
        async with AsyncSessionLocal() as session:
            yield TaskMemoryStore(session)

    # ------------------------------------------------------------------ lookup
    async def lookup(self, prompt: str, context: MemoryContext) -> MemoryDecision:
        """Deterministic, indexed lookup. Never raises on a miss."""
        if not settings.MEMORY_ENABLED:
            return MemoryDecision(reasons=["task memory disabled"])
        if not normalize_task(prompt):
            return MemoryDecision(reasons=["empty task"])

        async with self._open_store() as store:
            return await self._lookup_with_store(store, prompt, context)

    async def _lookup_with_store(
        self, store: TaskMemoryStore, prompt: str, context: MemoryContext
    ) -> MemoryDecision:
        key = task_key(prompt)
        decision = MemoryDecision()

        rows = await store.find_by_task_key(
            key, limit=settings.MEMORY_MAX_CANDIDATES
        )
        decision.candidates_considered = len(rows)

        rejected: List[str] = []
        if not rows:
            rejected.append("no memory entry for normalized task key")
        for row in rows:
            if not (
                row.status == MemoryStatus.VALIDATED.value and bool(row.validation_passed)
            ):
                rejected.append(f"entry {row.id} is not a validated solution ({row.status})")
                continue

            stored_ctx = context_from_stored(
                project_key=row.project_key,
                language=row.language,
                runtime_version_value=row.runtime_version,
                dependencies=row.dependencies_json or [],
                constraints=row.constraints_json or {},
                input_files=row.input_files_json or [],
            )
            compatible, reasons = check_context_compatibility(stored_ctx, context)
            if not compatible:
                rejected.append(f"entry {row.id} incompatible: {'; '.join(reasons)}")
                continue

            decision.reused = True
            decision.match_type = MemoryMatchType.EXACT.value
            decision.similarity = 1.0
            decision.entry_id = row.id
            decision.entry = row
            decision.reasons.append("exact normalized task match with compatible context")
            return decision

        # --- near-duplicate branch (only if a *supported* local mechanism exists)
        if self.similarity_fn is not None and settings.MEMORY_SEMANTIC_REUSE_ENABLED:
            near = await self._find_similar(store, prompt, context)
            if near is not None:
                return near
        elif self.similarity_fn is None:
            rejected.append(
                "no semantic-similarity mechanism configured; exact matching only"
            )

        decision.reasons.extend(rejected)
        return decision

    async def _find_similar(
        self, store: TaskMemoryStore, prompt: str, context: MemoryContext
    ) -> Optional[MemoryDecision]:
        # A near-duplicate has, by definition, a different normalized key, so
        # the candidate set is the bounded window of recently validated entries.
        rows = await store.find_validated_recent(limit=settings.MEMORY_MAX_CANDIDATES)
        if not rows:
            return None

        best_row, best_score = None, 0.0
        normalized = normalize_task(prompt)
        for row in rows:
            if not (row.status == MemoryStatus.VALIDATED.value and row.validation_passed):
                continue
            stored_ctx = context_from_stored(
                project_key=row.project_key,
                language=row.language,
                runtime_version_value=row.runtime_version,
                dependencies=row.dependencies_json or [],
                constraints=row.constraints_json or {},
                input_files=row.input_files_json or [],
            )
            compatible, _ = check_context_compatibility(stored_ctx, context)
            if not compatible:
                continue
            try:
                score = float(self.similarity_fn(normalized, row.normalized_task or ""))
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning(f"Similarity evaluation failed: {exc}")
                continue
            if score > best_score:
                best_row, best_score = row, score

        if best_row is not None and best_score >= settings.MEMORY_MIN_SIMILARITY:
            return MemoryDecision(
                reused=True,
                match_type=MemoryMatchType.SEMANTIC.value,
                similarity=best_score,
                entry_id=best_row.id,
                entry=best_row,
                reasons=[
                    f"near-duplicate match ({best_score:.3f} >= "
                    f"{settings.MEMORY_MIN_SIMILARITY}) with compatible context"
                ],
            )
        return None

    # ------------------------------------------------------------------- writes
    async def save_solution(
        self,
        *,
        prompt: str,
        context: MemoryContext,
        plan: Optional[Dict[str, Any]],
        source_code: str,
        entrypoint: str = "main.py",
        artifacts: Optional[List[Dict[str, Any]]] = None,
        validation: Optional[Dict[str, Any]] = None,
        generation_tokens: Optional[int] = None,
        source_task_id: Optional[str] = None,
    ) -> Optional[Any]:
        """Persists a solution **only** when it passed task validation."""
        if not settings.MEMORY_ENABLED:
            return None

        validation = validation or {}
        if not validation.get("passed") or validation.get("is_false_success"):
            logger.info("Task memory: not storing solution (validation did not pass).")
            return None
        if not source_code or not source_code.strip():
            return None

        try:
            async with self._open_store() as store:
                return await store.upsert_validated(
                    task_key_value=task_key(prompt),
                    normalized_task=normalize_task(prompt),
                    prompt=prompt,
                    context=context.to_dict(),
                    context_fingerprint=context.fingerprint(),
                    source_code=source_code,
                    entrypoint=entrypoint,
                    plan=plan,
                    artifacts=artifacts or [],
                    validation=validation,
                    generation_tokens=generation_tokens if (generation_tokens or 0) > 0 else None,
                    source_task_id=source_task_id,
                )
        except Exception as exc:
            # Memory is an optimisation: never fail a task because the cache write failed.
            logger.error(f"Task memory: failed to persist solution: {exc}")
            return None

    async def mark_stale(self, entry_id: str, reason: str) -> None:
        if not entry_id:
            return
        try:
            async with self._open_store() as store:
                await store.mark_status(
                    entry_id,
                    MemoryStatus.STALE,
                    reason=reason,
                    count_failure=True,
                )
        except Exception as exc:  # pragma: no cover - defensive
            logger.error(f"Task memory: failed to mark entry {entry_id} stale: {exc}")

    async def invalidate(self, entry_id: str, reason: str = "manually invalidated") -> Optional[Any]:
        async with self._open_store() as store:
            return await store.mark_status(
                entry_id, MemoryStatus.REJECTED, reason=reason, count_failure=False
            )

    async def touch_reuse(self, entry_id: str) -> None:
        if not entry_id:
            return
        try:
            async with self._open_store() as store:
                await store.touch_reuse(entry_id)
        except Exception as exc:  # pragma: no cover - defensive
            logger.error(f"Task memory: failed to update usage for {entry_id}: {exc}")

    # ------------------------------------------------------------------- tokens
    @staticmethod
    def estimate_tokens_saved(entry: Any) -> Optional[int]:
        """Tokens saved by reuse.

        Only reported when the LLM provider actually returned usage information
        for the original generation (``LLMResponse.tokens_used``). Providers that
        do not report usage, and the deterministic mock provider, yield ``None``
        rather than an invented number.
        """
        tokens = getattr(entry, "generation_tokens", None)
        if tokens and int(tokens) > 0:
            return int(tokens)
        return None
