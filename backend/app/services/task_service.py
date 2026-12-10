"""Task Execution Service managing async workers and active orchestrators."""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.master.orchestrator import MasterAgentOrchestrator
from app.core.config import settings
from app.core.logging import logger
from app.database.models import TaskModel
from app.database.repositories import TaskRepository
from app.database.session import AsyncSessionLocal
from app.schemas.enums import NetworkPolicy, TaskState
from app.uploads.service import UploadService
from app.uploads.validation import UploadValidationError

# Concurrency limiter
task_semaphore = asyncio.Semaphore(settings.MAX_CONCURRENT_TASKS)

# In-memory registry for active orchestrators (enabling human cancellation)
active_tasks: Dict[str, MasterAgentOrchestrator] = {}


class TaskService:
    """Orchestrates asynchronous background worker execution for tasks."""

    @staticmethod
    async def create_and_spawn_task(
        prompt: str,
        max_retries: int = 3,
        network_policy: NetworkPolicy = NetworkPolicy.DISABLED,
        initial_files: Optional[list] = None,
        upload_ids: Optional[list] = None,
    ) -> str:
        task_id = str(uuid.uuid4())

        # Reject unknown upload references before a task row exists.
        if upload_ids:
            async with AsyncSessionLocal() as session:
                await UploadService.validate_ids(upload_ids, session)

        async with AsyncSessionLocal() as session:
            repo = TaskRepository(session)
            await repo.create_task(
                task_id=task_id,
                prompt=prompt,
                max_retries=max_retries,
                network_policy=network_policy.value,
            )

        # Spawn asynchronous worker without blocking HTTP request
        asyncio.create_task(
            TaskService._run_worker(
                task_id=task_id,
                prompt=prompt,
                max_retries=max_retries,
                network_policy=network_policy,
                initial_files=initial_files or [],
                upload_ids=upload_ids or [],
            )
        )
        return task_id

    @staticmethod
    async def _run_worker(
        task_id: str,
        prompt: str,
        max_retries: int,
        network_policy: NetworkPolicy,
        initial_files: list,
        upload_ids: Optional[list] = None,
    ):
        async with task_semaphore:
            async with AsyncSessionLocal() as session:
                uploads = []
                if upload_ids:
                    try:
                        uploads = await UploadService.resolve_for_task(
                            upload_ids, task_id, session
                        )
                    except UploadValidationError as exc:
                        logger.error(f"Task {task_id}: upload resolution failed: {exc}")
                        await TaskService._mark_interrupted(session, task_id, str(exc))
                        return

                orchestrator = MasterAgentOrchestrator(
                    task_id=task_id,
                    prompt=prompt,
                    db_session=session,
                    max_retries=max_retries,
                    network_policy=network_policy,
                    initial_files=initial_files,
                    uploads=uploads,
                )
                active_tasks[task_id] = orchestrator

                try:
                    logger.info(f"Worker started for task {task_id}")
                    # Hard wall-clock ceiling. Without it a wedged agent, a stuck
                    # sandbox child or a lost pipe leaves the row in EXECUTING
                    # forever, which the dashboard shows as an endless spinner.
                    await asyncio.wait_for(
                        orchestrator.run(),
                        timeout=settings.MAX_TOTAL_TASK_TIME,
                    )
                    logger.info(f"Worker finished for task {task_id} with state: {orchestrator.context.current_state.value}")
                except asyncio.TimeoutError:
                    logger.error(
                        f"Task {task_id} exceeded MAX_TOTAL_TASK_TIME="
                        f"{settings.MAX_TOTAL_TASK_TIME}s; terminating."
                    )
                    await TaskService._mark_interrupted(
                        session,
                        task_id,
                        f"Task exceeded the {settings.MAX_TOTAL_TASK_TIME}s total "
                        "wall-clock limit (MAX_TOTAL_TASK_TIME) and was terminated.",
                    )
                except Exception as e:
                    logger.error(f"Worker failed for task {task_id}: {e}", exc_info=True)
                    await TaskService._mark_interrupted(session, task_id, f"Worker crashed: {e}")
                finally:
                    if task_id in active_tasks:
                        del active_tasks[task_id]

    TERMINAL_STATES = (
        TaskState.COMPLETED.value,
        TaskState.FAILED.value,
        TaskState.CANCELLED.value,
    )

    @staticmethod
    async def _mark_interrupted(
        session: AsyncSession, task_id: str, message: str
    ) -> None:
        """Fails a task that stopped making progress, never touching a finished one."""
        repo = TaskRepository(session)
        task = await repo.get_task(task_id)
        if task is None or task.state in TaskService.TERMINAL_STATES:
            return
        await repo.update_task_state(
            task_id, TaskState.FAILED, final_status="failed", error_message=message
        )

    @staticmethod
    async def fail_orphaned_tasks(max_age_seconds: Optional[int] = None) -> int:
        """Marks tasks abandoned by a crash or a server restart as failed.

        Orchestrators live in this process's memory, so a restart (hot reload,
        deploy, crash) strands their rows in a non-terminal state. Only rows older
        than the total-time budget are touched, so a second worker process cannot
        fail tasks that another worker is legitimately running.

        Returns the number of rows recovered.
        """
        budget = settings.MAX_TOTAL_TASK_TIME if max_age_seconds is None else max_age_seconds
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=budget)
        async with AsyncSessionLocal() as session:
            result = await session.execute(
                update(TaskModel)
                .where(
                    TaskModel.state.notin_(TaskService.TERMINAL_STATES),
                    TaskModel.created_at < cutoff,
                )
                .values(
                    state=TaskState.FAILED.value,
                    final_status="failed",
                    completed_at=datetime.now(timezone.utc),
                    error_message=(
                        "Task was interrupted by a server restart before it finished "
                        "and cannot be resumed; submit it again."
                    ),
                )
            )
            await session.commit()
            recovered = result.rowcount or 0
        if recovered:
            logger.warning(f"Marked {recovered} orphaned task(s) as failed on startup.")
        return recovered

    @staticmethod
    async def cancel_task(task_id: str) -> bool:
        """Cancels an ongoing task."""
        if task_id in active_tasks:
            orchestrator = active_tasks[task_id]
            await orchestrator.cancel(reason="User cancelled execution via API")
            return True

        # If not active in memory, update in DB
        async with AsyncSessionLocal() as session:
            repo = TaskRepository(session)
            task = await repo.get_task(task_id)
            if task and task.state not in [TaskState.COMPLETED.value, TaskState.FAILED.value, TaskState.CANCELLED.value]:
                await repo.update_task_state(task_id, TaskState.CANCELLED, final_status="cancelled")
                return True
        return False
