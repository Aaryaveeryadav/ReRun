"""Master Agent Orchestrator: Supervisory Intelligence and Lifecycle Controller."""
import asyncio
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.coding.agent import CodingAgent
from app.agents.master.context import (
    ErrorRecord,
    ExecutionRecord,
    RepairRecord,
    TaskContext,
    ValidationRecord,
)
from app.agents.master.state_machine import TaskStateMachine
from app.agents.planner.agent import PlannerAgent
from app.agents.recovery.agent import RecoveryAgent
from app.agents.validator.agent import TaskValidationAgent
from app.core.config import settings
from app.core.events import event_bus
from app.core.logging import logger
from app.database.models import TaskModel
from app.database.repositories import TaskRepository
from app.execution.engine import ExecutionEngine
from app.uploads.profiles import prompt_notes
from app.memory.context import MemoryContext, build_memory_context, task_key, normalize_task
from app.memory.service import TaskMemoryService
from app.observation.observer import ObservationReport, RuntimeObserver
from app.schemas.enums import AgentType, ErrorType, EventType, FinalStatus, NetworkPolicy, TaskState
from app.security.policy import SecurityPolicyEngine


class UploadStagingError(RuntimeError):
    """An upload referenced by the task could not be staged read-only."""


class MasterAgentOrchestrator:
    """
    Central Supervising Intelligence of the ReRun Platform.
    Enforces the bounded autonomous loop and coordinates specialized agents.

    Lifecycle (coding tasks):

        RECEIVED
          -> PLANNING          [task-memory lookup happens FIRST]
          -> PLAN_READY
          -> GENERATING        [reused code, or planner+coder output]
          -> SECURITY_CHECK    [AST policy gate]
          -> EXECUTING         [sandbox]
          -> OBSERVING         [observer + error classifier]
          -> VALIDATING        [task-level semantic verification]
          -> COMPLETED | ANALYZING_FAILURE -> REPAIRING -> RETRYING -> ...
    """

    def __init__(
        self,
        task_id: str,
        prompt: str,
        db_session: Optional[AsyncSession] = None,
        max_retries: Optional[int] = None,
        network_policy: NetworkPolicy = NetworkPolicy.DISABLED,
        initial_files: Optional[List[str]] = None,
        uploads: Optional[List[Any]] = None,
        memory_service: Optional[TaskMemoryService] = None,
        memory_enabled: bool = True,
    ):
        self.task_id = task_id
        self.prompt = prompt
        self.db_session = db_session
        self.repo = TaskRepository(db_session) if db_session else None
        self.max_retries = max_retries or settings.MAX_RETRIES
        self.network_policy = network_policy
        self.initial_files = initial_files or []
        # User-supplied data files (UploadModel instances), materialised read-only
        # into <workspace>/inputs before planning so the coder can reference them.
        self.uploads = uploads or []
        self.dataset_notes: str = ""
        self.input_paths: List[str] = []

        # Master-managed Context & State Machine
        self.context = TaskContext(
            task_id=task_id,
            prompt=prompt,
            max_retries=self.max_retries,
            files_available=self.initial_files,
        )
        self.fsm = TaskStateMachine(initial_state=TaskState.RECEIVED)

        # Specialized Agent Subsystems
        self.planner = PlannerAgent()
        self.coder = CodingAgent()
        self.security = SecurityPolicyEngine(network_policy=self.network_policy)
        self.executor = ExecutionEngine()
        self.recovery = RecoveryAgent()
        self.validator = TaskValidationAgent()

        # Persistent task memory (reuse of previously validated solutions)
        self.memory = memory_service or TaskMemoryService(session=db_session)
        self.memory_enabled = memory_enabled and settings.MEMORY_ENABLED
        self.memory_context: Optional[MemoryContext] = None
        self.workspace = settings.WORKSPACE_DIR / self.task_id
        self._memory_attempted = False
        self._db_code_version_ids: Dict[int, str] = {}

        self._cancelled = False

    async def cancel(self, reason: str = "User cancellation requested"):
        """Human override to cancel execution from any active state."""
        self._cancelled = True
        if not self.fsm.is_terminal:
            await self._transition(TaskState.CANCELLED, reason=reason)
            await self._record_and_publish(
                EventType.TASK_CANCELLED,
                {"reason": reason, "status": FinalStatus.CANCELLED.value},
            )
            if self.repo:
                await self.repo.update_task_state(
                    task_id=self.task_id,
                    state=TaskState.CANCELLED,
                    final_status=FinalStatus.CANCELLED.value,
                )

    async def _transition(self, target_state: TaskState, reason: str = ""):
        """Transitions state machine and syncs context."""
        log = self.fsm.transition(
            target_state=target_state,
            attempt=self.context.current_attempt,
            agent_responsible="master_agent",
            reason=reason,
        )
        self.context.current_state = target_state
        logger.info(f"Task {self.task_id} FSM: {log.from_state.value} -> {log.to_state.value} ({reason})")

        await self._record_and_publish(
            EventType.STATE_TRANSITION,
            {"from_state": log.from_state.value, "to_state": log.to_state.value, "reason": reason}
        )

    async def _record_and_publish(
        self,
        event_type: EventType,
        details: Optional[Dict[str, Any]] = None,
        agent_name: str = "master_agent",
    ):
        """Emits event to EventBus for real-time WebSocket distribution and persists to DB."""
        payload = {
            "task_id": self.task_id,
            "type": event_type.value,
            "state": self.context.current_state.value,
            "attempt": self.context.current_attempt,
            "agent": agent_name,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "details": details or {},
        }
        await event_bus.publish(self.task_id, payload)

        if self.repo:
            try:
                await self.repo.record_task_event(
                    task_id=self.task_id,
                    event_type=event_type.value,
                    attempt=self.context.current_attempt,
                    agent_name=agent_name,
                    details=details or {},
                )
                await self.repo.update_task_state(
                    task_id=self.task_id,
                    state=self.context.current_state,
                    attempt=self.context.current_attempt,
                )
            except Exception as e:
                logger.error(f"Error persisting event to DB: {e}")

    # ------------------------------------------------------------------ driver
    async def run(self) -> Dict[str, Any]:
        """
        Executes the autonomous loop:
        [MEMORY] -> PLAN -> GENERATE -> SECURE -> EXECUTE -> OBSERVE -> DIAGNOSE/REPAIR -> VALIDATE
        """
        start_time = time.time()
        await self._record_and_publish(EventType.TASK_CREATED, {"prompt": self.prompt})
        self._prepare_workspace()

        try:
            await self._materialize_uploads()
            llm = self._llm()
            self.context.is_coding_task = await self._classify_task(llm)
            logger.info(f"Task {self.task_id} classified as coding task: {self.context.is_coding_task}")

            if self._cancelled:
                return self.context.to_summary_dict()

            if self.context.is_coding_task:
                await self._run_coding_task(llm)
            else:
                await self._run_non_coding_task(llm)

        except UploadStagingError as e:
            logger.error(f"Task {self.task_id}: {e}")
            if not self.fsm.is_terminal:
                await self._transition(TaskState.FAILED, reason=str(e))
                if self.repo:
                    await self.repo.update_task_state(
                        task_id=self.task_id,
                        state=TaskState.FAILED,
                        final_status=FinalStatus.FAILED_AFTER_RETRIES.value,
                        error_message=str(e),
                    )
        except Exception as e:
            logger.error(f"Unexpected Master Agent orchestration exception: {e}", exc_info=True)
            if not self.fsm.is_terminal:
                await self._transition(TaskState.FAILED, reason=f"Platform Error: {str(e)}")
                if self.repo:
                    await self.repo.update_task_state(
                        task_id=self.task_id,
                        state=TaskState.FAILED,
                        final_status=FinalStatus.FAILED_AFTER_RETRIES.value,
                        error_message=str(e),
                    )

        self.context.total_duration_sec = time.time() - start_time
        self.context.completed_at = datetime.now(timezone.utc).isoformat()
        await self._persist_duration()

        return self.context.to_summary_dict()

    # ------------------------------------------------------------------ uploads
    async def _materialize_uploads(self) -> None:
        """Copies uploaded inputs into the workspace as read-only files.

        Runs after the workspace is recreated (which wipes previous contents) and
        before memory lookup, so the context fingerprint and the prompts both see
        the same file list.
        """
        if not self.uploads:
            return

        from app.uploads.service import UploadService

        profiles: List[Dict[str, Any]] = []
        failures: List[str] = []
        for record in self.uploads:
            try:
                relative = UploadService.materialize(record, self.workspace)
            except Exception as exc:
                # Never continue silently: the prompt would promise an input that
                # does not exist, and the run would either crash or fake its way
                # to a plausible-looking answer.
                logger.error(
                    f"Task {self.task_id}: could not stage upload "
                    f"{getattr(record, 'filename', getattr(record, 'id', '?'))}: {exc}"
                )
                failures.append(f"{getattr(record, 'filename', 'upload')}: {exc}")
                continue
            self.input_paths.append(relative)
            if relative not in self.context.files_available:
                self.context.files_available.append(relative)
            profiles.append(record.profile_json or {})

        if failures:
            await self._record_and_publish(
                EventType.TASK_FAILED,
                {"stage": "upload_staging", "failures": failures},
                agent_name=AgentType.MASTER.value,
            )
            raise UploadStagingError(
                "Could not make the uploaded file(s) available to the sandbox: "
                + "; ".join(failures)
            )

        self.dataset_notes = prompt_notes(profiles)
        if self.input_paths:
            logger.info(
                f"Task {self.task_id}: staged read-only inputs {self.input_paths}"
            )
            await self._record_and_publish(
                EventType.INPUTS_STAGED,
                {
                    "inputs": self.input_paths,
                    "files": [p.get("filename") for p in profiles],
                },
                agent_name=AgentType.MASTER.value,
            )

    # ---------------------------------------------------------------- task kinds
    async def _run_non_coding_task(self, llm):
        """Reasoning/text tasks: plan, then complete without code execution."""
        await self._plan(TaskState.PLANNING, "Generating candidate plans")
        self.recovery.save_recovery_task(self.context.plan)

        final_check_sys = (
            "You are a master agent. Check if any changes are needed for this plan. "
            "Reply 'NO CHANGES' or suggest changes."
        )
        try:
            check_res = await llm.complete(prompt=str(self.context.plan), system_prompt=final_check_sys)
            logger.info(f"Master final check: {check_res.content}")
        except Exception as exc:  # non-fatal advisory step
            logger.warning(f"Master final check failed: {exc}")

        await self._transition(TaskState.COMPLETED, reason="Normal task completed and validated")

    async def _run_coding_task(self, llm):
        """Full autonomous coding lifecycle with memory-guided reuse."""
        self.memory_context = build_memory_context(
            workspace=self.workspace,
            input_files=self.initial_files,
        )

        # --- 1. Memory lookup happens BEFORE the planner and coder are called.
        await self._transition(
            TaskState.PLANNING,
            reason="Consulting persistent task memory before planning",
        )
        if await self._attempt_memory_reuse():
            return

        # Reuse failed and the FSM was unwound to PLANNING; otherwise we are
        # already in PLANNING after a memory miss.
        await self._plan(TaskState.PLANNING, "Task memory produced no reusable solution")
        await self._generate_and_execute_loop()

    async def _generate_and_execute_loop(self):
        """GENERATE -> SECURE -> EXECUTE -> OBSERVE -> VALIDATE, with bounded repair."""
        await self._transition(TaskState.GENERATING, reason="Delegating to Coding Agent")

        code_payload = await self.coder.generate_code(
            task_prompt=self.prompt,
            plan=self.context.plan,
            available_files=self.context.files_available,
            context_notes=self.dataset_notes or None,
        )
        self.context.generation_tokens_used += int(getattr(self.coder, "last_usage_tokens", 0) or 0)

        cv = self.context.add_code_version(
            source_code=code_payload.code,
            entrypoint=code_payload.entrypoint,
            dependencies=code_payload.dependencies,
            agent=AgentType.CODING.value,
            modification_reason="Initial generation from plan",
        )
        await self._persist_code_version(cv)
        await self._record_and_publish(
            EventType.CODE_GENERATED,
            {
                "source": "generated",
                "version": cv.version,
                "agent": cv.agent,
                "entrypoint": cv.entrypoint,
                "dependencies": cv.dependencies,
            },
            agent_name=AgentType.CODING.value,
        )

        await self._run_verification_pipeline()

    # ------------------------------------------------------------- memory reuse
    async def _attempt_memory_reuse(self) -> bool:
        """Tries to complete the task from memory.

        Returns ``True`` when the task reached a terminal state (completed from a
        re-validated memory entry). Returns ``False`` when normal generation must
        proceed, leaving the FSM positioned for it.
        """
        if self._memory_attempted or not self.memory_enabled or self.memory_context is None:
            self.context.memory_decision = {"reused": False, "reasons": ["memory lookup skipped"]}
            return False
        self._memory_attempted = True

        await self._record_and_publish(
            EventType.MEMORY_LOOKUP,
            {
                "task_key": task_key(self.prompt),
                "normalized_task": normalize_task(self.prompt),
                "context": self.memory_context.to_dict(),
            },
            agent_name=AgentType.MASTER.value,
        )

        try:
            decision = await self.memory.lookup(self.prompt, self.memory_context)
        except Exception as exc:
            logger.warning(f"Task memory lookup failed, continuing without reuse: {exc}")
            self.context.memory_decision = {"reused": False, "reasons": [f"lookup error: {exc}"]}
            return False

        self.context.memory_decision = decision.to_dict()

        if not decision.reused or decision.entry is None:
            await self._record_and_publish(
                EventType.MEMORY_MISS,
                decision.to_dict(),
                agent_name=AgentType.MASTER.value,
            )
            logger.info(
                f"Task {self.task_id} memory miss: {'; '.join(decision.reasons) or 'no compatible entry'}"
            )
            return False

        entry = decision.entry
        self.context.memory_reused = True
        self.context.memory_entry_id = entry.id
        self.context.memory_match_type = decision.match_type

        await self._record_and_publish(
            EventType.MEMORY_HIT,
            {
                **decision.to_dict(),
                "entry_id": entry.id,
                "source_task_id": entry.source_task_id,
                "reuse_count": entry.reuse_count,
                "tokens_saved_estimate": self.memory.estimate_tokens_saved(entry),
            },
            agent_name=AgentType.MASTER.value,
        )

        # The stored plan is restored so the validator can check expected outputs
        # even though the planner was skipped.
        self.context.plan = entry.plan_json or {
            "goal": self.prompt,
            "expected_outputs": [{"name": a.get("filename"), "type": "file", "required": True}
                                 for a in (entry.artifacts_json or [])],
        }
        await self._transition(
            TaskState.PLAN_READY, reason="Plan restored from persistent task memory"
        )
        await self._transition(
            TaskState.GENERATING,
            reason=f"Reusing validated solution {entry.id} (planner and coder skipped)",
        )

        cv = self.context.add_code_version(
            source_code=entry.source_code,
            entrypoint=entry.entrypoint or "main.py",
            dependencies=entry.dependencies_json or [],
            agent="task_memory",
            modification_reason=f"Reused validated solution from task memory ({entry.id})",
        )
        await self._persist_code_version(cv)
        await self._record_and_publish(
            EventType.CODE_GENERATED,
            {
                "source": "task_memory",
                "version": cv.version,
                "agent": cv.agent,
                "entrypoint": cv.entrypoint,
                "entry_id": entry.id,
                "match_type": decision.match_type,
            },
            agent_name="task_memory",
        )

        outcome = await self._run_verification_pipeline(reused=True)

        if outcome == "passed":
            # The verification pipeline already moved the task to COMPLETED.
            await self.memory.touch_reuse(entry.id)
            self.context.generation_tokens_saved = self.memory.estimate_tokens_saved(entry)
            await self._record_and_publish(
                EventType.MEMORY_REUSE_SUCCEEDED,
                {
                    "entry_id": entry.id,
                    "match_type": decision.match_type,
                    "tokens_saved_estimate": self.context.generation_tokens_saved,
                    "duration_sec": self.context.total_duration_sec,
                },
                agent_name=AgentType.MASTER.value,
            )
            return True

        # Reuse failed verification: quarantine the entry, then generate normally.
        if outcome == "blocked":
            reason = "stored solution is rejected by the current security policy"
        elif outcome == "timeout":
            reason = "stored solution exceeded the current execution time limit"
        else:
            latest_validation = self.context.get_latest_validation()
            latest_error = self.context.get_latest_error()
            if latest_validation and latest_validation.attempt == self.context.current_attempt:
                reason = latest_validation.explanation
            elif latest_error is not None:
                reason = f"stored solution failed execution: {latest_error.error_message}"
            else:
                reason = "stored solution failed re-verification"

        reason = reason[:500]

        await self.memory.mark_stale(entry.id, reason)
        await self._record_and_publish(
            EventType.MEMORY_REUSE_FAILED,
            {
                "entry_id": entry.id,
                "outcome": outcome,
                "reason": reason,
                "action": "marked_stale_and_falling_back_to_generation",
            },
            agent_name=AgentType.MASTER.value,
        )
        await self._record_and_publish(
            EventType.MEMORY_INVALIDATED,
            {"entry_id": entry.id, "reason": reason},
            agent_name=AgentType.MASTER.value,
        )
        logger.warning(
            f"Task {self.task_id}: reused solution {entry.id} failed re-verification "
            f"({outcome}); marked STALE and falling back to normal generation."
        )
        # Memory reuse must never present stale code as a verified solution.
        self.context.memory_reused = False
        await self._enter_planning_after_reuse_failure()
        return False

    async def _enter_planning_after_reuse_failure(self):
        """Routes the FSM back to a fresh planning cycle after a failed reuse."""
        state = self.fsm.current_state
        if state == TaskState.SECURITY_CHECK:
            await self._transition(
                TaskState.REPLANNING,
                reason="Reused solution rejected by security policy; replanning",
            )
        elif state in (TaskState.OBSERVING, TaskState.VALIDATING, TaskState.ANALYZING_FAILURE):
            if state != TaskState.ANALYZING_FAILURE:
                await self._transition(
                    TaskState.ANALYZING_FAILURE,
                    reason="Reused solution failed verification; abandoning cached solution",
                )
            await self._transition(
                TaskState.REPLANNING,
                reason="Reused solution discarded; replanning from scratch",
            )
        elif state == TaskState.TIMEOUT:
            await self._transition(
                TaskState.REPLANNING,
                reason="Reused solution timed out; replanning from scratch",
            )
        elif state == TaskState.PLANNING:
            return  # nothing to unwind

        if self.fsm.current_state == TaskState.REPLANNING:
            await self._transition(
                TaskState.PLANNING, reason="Fresh planning cycle without task memory"
            )

    # ------------------------------------------------------------------ planning
    async def _plan(self, enter_state: TaskState, reason: str) -> Dict[str, Any]:
        """Generates candidate plans and publishes PLAN_READY."""
        if self.fsm.current_state != enter_state:
            await self._transition(enter_state, reason=reason)

        candidate_plans = []
        for attempt_idx in range(3):
            plan_out = await self.planner.plan(
                task_prompt=self.prompt,
                available_files=self.context.files_available,
                context_notes=self.dataset_notes or None,
            )
            self.context.generation_tokens_used += int(getattr(self.planner, "last_usage_tokens", 0) or 0)
            candidate_plans.append(plan_out)

            # Throttle only real providers; the deterministic mock needs no backoff.
            if attempt_idx < 2 and settings.LLM_PROVIDER != "mock":
                await asyncio.sleep(4)

        best_plan = candidate_plans[0]
        self.context.plan = best_plan.model_dump()
        await self._persist_plan(best_plan)
        await self._transition(TaskState.PLAN_READY, reason="Plan ready")
        return self.context.plan

    # ------------------------------------------------------------ verification
    async def _run_verification_pipeline(self, reused: bool = False) -> str:
        """SECURE -> EXECUTE -> OBSERVE -> VALIDATE with bounded repair.

        Returns one of ``"passed"``, ``"failed"``, ``"blocked"``, ``"timeout"``.
        """
        while True:
            if self._cancelled:
                return "failed"

            cv = self.context.get_latest_code()

            # ---- SECURITY_CHECK ------------------------------------------------
            await self._transition(
                TaskState.SECURITY_CHECK, reason="Static AST policy inspection"
            )
            await self._record_and_publish(
                EventType.SECURITY_CHECK_STARTED,
                {"version": cv.version if cv else None},
                agent_name=AgentType.SECURITY.value,
            )
            report = self.security.inspect_code(cv.source_code if cv else "")
            await self._persist_security_event(report)

            if not report.allowed:
                await self._record_and_publish(
                    EventType.SECURITY_VIOLATION,
                    {"violations": report.violations, "risk_level": report.risk_level},
                    agent_name=AgentType.SECURITY.value,
                )
                if reused:
                    # Stored artefact no longer passes policy: never execute it.
                    # The caller marks the entry STALE and replans from scratch.
                    logger.warning(
                        f"Reused solution for {self.task_id} rejected by policy: "
                        f"{report.violations}"
                    )
                    return "blocked"

                # Freshly generated hostile code is a hard stop.
                await self._transition(
                    TaskState.BLOCKED, reason="Security policy violation"
                )
                await self._transition(
                    TaskState.FAILED,
                    reason=f"Blocked by security policy: {'; '.join(report.violations)}",
                )
                if self.repo:
                    await self.repo.update_task_state(
                        task_id=self.task_id,
                        state=TaskState.FAILED,
                        final_status=FinalStatus.BLOCKED_BY_SECURITY.value,
                        error_message="; ".join(report.violations),
                    )
                return "blocked"

            await self._record_and_publish(
                EventType.SECURITY_CHECK_PASSED,
                {"risk_level": report.risk_level},
                agent_name=AgentType.SECURITY.value,
            )

            # ---- EXECUTING -----------------------------------------------------
            await self._transition(
                TaskState.EXECUTING,
                reason="Policy passed; launching confined sandbox",
            )
            await self._record_and_publish(
                EventType.SANDBOX_STARTED,
                {"entrypoint": cv.entrypoint if cv else "main.py"},
                agent_name=AgentType.SANDBOX.value,
            )

            raw = await self.executor.execute_code(
                task_id=self.task_id,
                code=cv.source_code if cv else "",
                entrypoint=cv.entrypoint if cv else "main.py",
                workspace_dir=self.workspace,
                network_policy=self.network_policy,
                input_files=self.input_paths or None,
            )

            # ---- OBSERVING -----------------------------------------------------
            await self._transition(
                TaskState.TIMEOUT if raw.get("timeout") else TaskState.OBSERVING,
                reason="Execution timed out" if raw.get("timeout") else "Collecting runtime observation",
            )
            observation = RuntimeObserver.observe(raw)
            await self._record_observation(observation)

            if raw.get("timeout"):
                await self._record_and_publish(
                    EventType.TIMEOUT_DETECTED,
                    {"exit_code": observation.exit_code, "timeout_sec": settings.MAX_EXECUTION_TIME},
                    agent_name=AgentType.OBSERVER.value,
                )

            if not observation.success:
                if reused:
                    # Cached code that no longer runs is discarded, not repaired.
                    return "timeout" if raw.get("timeout") else "failed"

                failure = await self._handle_failure(observation)
                if failure == "replan":
                    await self._replan_after_repeated_failure()
                    continue
                if failure == "repair":
                    await self._repair(observation)
                    continue
                return "timeout" if raw.get("timeout") else "failed"

            # ---- VALIDATING (exit code 0 is NOT task success) -------------------
            await self._transition(
                TaskState.VALIDATING,
                reason="Execution finished; verifying task-level deliverables",
            )
            await self._record_and_publish(
                EventType.VALIDATION_STARTED, {}, agent_name=AgentType.VALIDATOR.value
            )
            result = await self.validator.validate_task(self.context)
            await self._record_validation(result)

            if result.passed:
                if not reused:
                    await self._store_memory_solution()
                await self._transition(
                    TaskState.COMPLETED, reason="Semantic validation passed"
                )
                await self._record_and_publish(
                    EventType.TASK_COMPLETED,
                    {
                        "validation_score": result.score,
                        "artifacts_count": len(self.context.artifacts),
                        "reused_from_memory": reused,
                    },
                )
                if self.repo:
                    await self.repo.update_task_state(
                        task_id=self.task_id,
                        state=TaskState.COMPLETED,
                        final_status=FinalStatus.COMPLETED.value,
                    )
                return "passed"

            # False success: exit 0 but the task was not actually accomplished.
            if reused:
                return "failed"

            failure = await self._handle_failure(observation, validation_failed=True)
            if failure == "repair":
                await self._repair(observation)
                continue
            return "failed"

    async def _replan_after_repeated_failure(self) -> None:
        """Replans after an identical failure repeated.

        ``_handle_failure`` has already moved ANALYZING_FAILURE/TIMEOUT ->
        REPLANNING when it decides to replan; transitioning again from
        REPLANNING to REPLANNING is illegal and used to abort the task with a
        platform error instead of a real failure reason.
        """
        if self.fsm.current_state != TaskState.REPLANNING:
            reason = (
                "Repeated timeout"
                if self.fsm.current_state == TaskState.TIMEOUT
                else "Repeated identical failure"
            )
            await self._transition(TaskState.REPLANNING, reason=reason)
        await self._transition(TaskState.PLANNING, reason="Replanning after repeated failure")
        await self._plan(TaskState.PLANNING, "Replanning")
        await self._transition(TaskState.GENERATING, reason="Regenerating after replan")
        await self._generate_single_attempt(reason="Regenerated after replanning")

    async def _generate_single_attempt(self, reason: str) -> None:
        """Generates one fresh code version while already in GENERATING."""
        code_payload = await self.coder.generate_code(
            task_prompt=self.prompt,
            plan=self.context.plan,
            available_files=self.context.files_available,
            context_notes=self.dataset_notes or None,
        )
        self.context.generation_tokens_used += int(getattr(self.coder, "last_usage_tokens", 0) or 0)
        cv = self.context.add_code_version(
            source_code=code_payload.code,
            entrypoint=code_payload.entrypoint,
            dependencies=code_payload.dependencies,
            agent=AgentType.CODING.value,
            modification_reason=reason,
        )
        await self._persist_code_version(cv)
        await self._record_and_publish(
            EventType.CODE_GENERATED,
            {"source": "generated", "version": cv.version, "agent": cv.agent},
            agent_name=AgentType.CODING.value,
        )

    # -------------------------------------------------------------------- repair
    async def _handle_failure(
        self, observation: ObservationReport, validation_failed: bool = False
    ) -> str:
        """Decides between repair, replan and hard failure (bounded budget)."""
        attempt = len(self.context.code_versions)

        error_msg = ""
        if validation_failed:
            validation = self.context.get_latest_validation()
            error_msg = validation.explanation if validation else "Task validation failed"
        else:
            error_msg = observation.error_message or "Execution failed"

        if self.fsm.current_state != TaskState.TIMEOUT:
            await self._transition(
                TaskState.ANALYZING_FAILURE, reason=error_msg[:200]
            )
        await self._record_and_publish(
            EventType.FAILURE_ANALYZED,
            {
                "attempt": attempt,
                "error_type": self.context.get_latest_error().error_type.value
                if self.context.get_latest_error() else None,
                "error_message": error_msg,
                "validation_failed": validation_failed,
            },
            agent_name=AgentType.MASTER.value,
        )

        # Bounded budget: ``max_retries`` is the total number of attempts.
        if attempt >= self.max_retries:
            await self._fail_task(
                error_msg,
                FinalStatus.VALIDATION_FAILED.value if validation_failed
                else FinalStatus.FAILED_AFTER_RETRIES.value,
            )
            return "fail"

        if self.context.is_repeated_failure(settings.REPEATED_FAILURE_THRESHOLD):
            await self._transition(
                TaskState.REPLANNING, reason="Identical failure repeated; replanning"
            )
            return "replan"

        return "repair"

    async def _repair(self, observation: ObservationReport) -> None:
        latest_error = self.context.get_latest_error()
        is_timeout = observation.timeout

        if is_timeout:
            if self.fsm.current_state != TaskState.TIMEOUT:
                await self._transition(TaskState.TIMEOUT, reason="Timeout requires optimisation")
            await self._transition(TaskState.REPAIRING, reason="Master requested algorithmic repair")
        else:
            await self._transition(TaskState.REPAIRING, reason="Delegating to Recovery Agent")

        await self._record_and_publish(
            EventType.RECOVERY_STARTED,
            {"error_type": latest_error.error_type.value if latest_error else None},
            agent_name=AgentType.RECOVERY.value,
        )
        decision = await self.recovery.diagnose_and_repair(self.context)
        self.context.record_repair(
            RepairRecord(
                attempt=self.context.current_attempt,
                diagnosis=decision.diagnosis,
                error_type=decision.error_type,
                repair_strategy=decision.repair_strategy,
                confidence=decision.confidence,
                needs_replan=decision.needs_replan,
            )
        )
        await self._persist_repair(decision)

        await self._stage_repair(decision)

    async def _stage_repair(self, repair_decision):
        """Increments attempt and registers repaired code version."""
        self.context.current_attempt += 1
        current_code = self.context.get_latest_code()
        current_entrypoint = current_code.entrypoint if current_code else "main.py"
        new_cv = self.context.add_code_version(
            source_code=repair_decision.modified_code,
            entrypoint=current_entrypoint,
            dependencies=repair_decision.dependencies,
            agent="recovery_agent",
            modification_reason=f"Repair {repair_decision.error_type.value}: {repair_decision.repair_strategy}",
        )
        await self._persist_code_version(new_cv)
        await self._record_and_publish(
            EventType.REPAIR_PRODUCED,
            {
                "diagnosis": repair_decision.diagnosis,
                "repair_strategy": repair_decision.repair_strategy,
                "error_type": repair_decision.error_type.value,
                "confidence": repair_decision.confidence,
            },
            agent_name=AgentType.RECOVERY.value,
        )
        await self._transition(
            TaskState.RETRYING,
            reason=f"Staging attempt_{new_cv.version} with repaired code",
        )

    async def _fail_task(self, error_msg: str, final_status: str) -> None:
        if not self.fsm.is_terminal:
            await self._transition(TaskState.FAILED, reason=error_msg[:300])
        await self._record_and_publish(
            EventType.TASK_FAILED,
            {"error": error_msg[:1000], "final_status": final_status},
        )
        if self.repo:
            await self.repo.update_task_state(
                task_id=self.task_id,
                state=TaskState.FAILED,
                final_status=final_status,
                error_message=error_msg[:1000],
            )

    # ------------------------------------------------------------------- memory
    async def _store_memory_solution(self) -> None:
        """Persists the validated solution for future identical tasks."""
        if not self.memory_enabled or self.memory_context is None:
            return
        validation = self.context.get_latest_validation()
        cv = self.context.get_latest_code()
        if validation is None or cv is None or not validation.passed:
            return

        # The stored context must describe what the *solution* needs, so that a
        # later reuse can verify those dependencies are still importable.
        from dataclasses import replace

        save_context = replace(
            self.memory_context,
            dependencies=tuple(sorted({d for d in (cv.dependencies or []) if d})),
        )

        entry = await self.memory.save_solution(
            prompt=self.prompt,
            context=save_context,
            plan=self.context.plan,
            source_code=cv.source_code,
            entrypoint=cv.entrypoint,
            artifacts=self.context.artifacts,
            validation={
                "passed": validation.passed,
                "score": validation.score,
                "checks": validation.checks,
                "failures": validation.failures,
                "explanation": validation.explanation,
                "is_false_success": validation.is_false_success,
                "attempt": validation.attempt,
            },
            generation_tokens=self.context.generation_tokens_used,
            source_task_id=self.task_id,
        )
        if entry is not None:
            self.context.memory_saved_entry_id = entry.id
            await self._record_and_publish(
                EventType.MEMORY_STORED,
                {
                    "entry_id": entry.id,
                    "task_key": entry.task_key,
                    "dependencies": entry.dependencies_json,
                    "generation_tokens": entry.generation_tokens,
                },
                agent_name=AgentType.MASTER.value,
            )

    # --------------------------------------------------------------- persistence
    async def _persist_plan(self, plan_output) -> None:
        if not self.repo:
            return
        try:
            await self.repo.record_plan(
                task_id=self.task_id,
                goal=plan_output.goal,
                subtasks=[s.model_dump() for s in plan_output.subtasks],
                dependencies=plan_output.dependencies,
                expected_outputs=[o.model_dump() for o in plan_output.expected_outputs],
                validation_requirements=plan_output.validation_requirements,
                constraints=plan_output.constraints,
                raw_plan=self.context.plan,
            )
        except Exception as e:
            logger.warning(f"Could not persist plan: {e}")

    async def _persist_code_version(self, cv) -> None:
        if not self.repo:
            return
        try:
            record = await self.repo.record_code_version(
                task_id=self.task_id,
                version=cv.version,
                version_tag=cv.version_tag,
                source_code=cv.source_code,
                entrypoint=cv.entrypoint,
                dependencies=cv.dependencies,
                agent_name=cv.agent,
                parent_version=cv.parent_version,
                modification_reason=cv.modification_reason,
                diff_from_parent=cv.diff_from_parent,
            )
            self._db_code_version_ids[cv.version] = record.id
        except Exception as e:
            logger.warning(f"Could not persist code version: {e}")

    async def _persist_security_event(self, report) -> None:
        if not self.repo:
            return
        try:
            from app.database.models import SecurityEventModel

            session = self.repo.session
            session.add(
                SecurityEventModel(
                    task_id=self.task_id,
                    attempt=self.context.current_attempt,
                    allowed=report.allowed,
                    risk_level=report.risk_level,
                    violations_json=report.violations,
                    warnings_json=report.warnings,
                )
            )
            await session.commit()
        except Exception as e:
            logger.warning(f"Could not persist security event: {e}")

    async def _record_observation(self, observation: ObservationReport) -> None:
        """Writes the observation into context (and DB) and archives artifacts."""
        cv = self.context.get_latest_code()
        self.context.record_execution(
            ExecutionRecord(
                attempt=self.context.current_attempt,
                exit_code=observation.exit_code,
                stdout=observation.stdout,
                stderr=observation.stderr,
                duration_ms=observation.duration_ms,
                cpu_usage_pct=observation.cpu_usage_pct,
                memory_usage_mb=observation.memory_usage_mb,
                artifacts=observation.artifacts,
                oom_killed=observation.oom_killed,
                timeout=observation.timeout,
            )
        )

        for artifact in observation.artifacts:
            if not any(a.get("filename") == artifact.get("filename") for a in self.context.artifacts):
                self.context.artifacts.append(artifact)

        if self.repo:
            try:
                await self.repo.record_execution(
                    task_id=self.task_id,
                    code_version_id=self._db_code_version_ids.get(cv.version) if cv else None,
                    attempt=self.context.current_attempt,
                    exit_code=observation.exit_code,
                    stdout=observation.stdout,
                    stderr=observation.stderr,
                    duration_ms=observation.duration_ms,
                    cpu_usage_pct=observation.cpu_usage_pct,
                    memory_usage_mb=observation.memory_usage_mb,
                    oom_killed=observation.oom_killed,
                    timeout=observation.timeout,
                )
                for artifact in observation.artifacts:
                    await self.repo.record_artifact(
                        task_id=self.task_id,
                        filename=artifact["filename"],
                        file_type=artifact.get("file_type", "binary"),
                        file_size_bytes=artifact.get("file_size_bytes", 0),
                        storage_path=artifact.get("storage_path", ""),
                        sha256_hash=artifact.get("sha256_hash"),
                    )
            except Exception as e:
                logger.warning(f"Could not persist execution: {e}")

        await self._record_and_publish(
            EventType.EXECUTION_FINISHED,
            {
                "exit_code": observation.exit_code,
                "duration_ms": observation.duration_ms,
                "artifacts_count": len(observation.artifacts),
                "error_type": observation.error_type.value if observation.error_type else None,
                "reused": self.context.memory_reused,
            },
            agent_name=AgentType.OBSERVER.value,
        )

        if not observation.success:
            error_record = ErrorRecord(
                attempt=self.context.current_attempt,
                error_type=observation.error_type or ErrorType.UNKNOWN_ERROR,
                error_message=observation.error_message or "Execution failed",
                traceback_clean=observation.traceback_clean or observation.stderr,
                failing_line=observation.failing_line,
            )
            self.context.record_error(error_record)
            if self.repo:
                try:
                    await self.repo.record_error(
                        task_id=self.task_id,
                        execution_id=None,
                        attempt=self.context.current_attempt,
                        error_type=error_record.error_type.value,
                        error_message=error_record.error_message,
                        traceback_clean=error_record.traceback_clean,
                        failing_line=error_record.failing_line,
                    )
                except Exception as e:
                    logger.warning(f"Could not persist error: {e}")

    async def _record_validation(self, result) -> None:
        self.context.record_validation(
            ValidationRecord(
                attempt=self.context.current_attempt,
                passed=result.passed,
                score=result.score,
                checks=[c.model_dump() for c in result.checks],
                failures=result.failures,
                explanation=result.explanation,
                is_false_success=result.is_false_success,
            )
        )
        if result.is_false_success:
            self.context.record_error(
                ErrorRecord(
                    attempt=self.context.current_attempt,
                    error_type=ErrorType.OUTPUT_ERROR,
                    error_message=result.explanation,
                    traceback_clean="",
                )
            )

        if self.repo:
            try:
                await self.repo.record_validation(
                    task_id=self.task_id,
                    attempt=self.context.current_attempt,
                    passed=result.passed,
                    score=result.score,
                    checks=[c.model_dump() for c in result.checks],
                    failures=result.failures,
                    explanation=result.explanation,
                    is_false_success=result.is_false_success,
                )
            except Exception as e:
                logger.warning(f"Could not persist validation: {e}")

        await self._record_and_publish(
            EventType.VALIDATION_RESULT,
            {
                "passed": result.passed,
                "score": result.score,
                "is_false_success": result.is_false_success,
                "failures": result.failures,
                "explanation": result.explanation,
                "reused": self.context.memory_reused,
            },
            agent_name=AgentType.VALIDATOR.value,
        )

    async def _persist_repair(self, decision) -> None:
        if not self.repo:
            return
        try:
            await self.repo.record_repair(
                task_id=self.task_id,
                error_id=None,
                attempt=self.context.current_attempt,
                diagnosis=decision.diagnosis,
                repair_strategy=decision.repair_strategy,
                patch_summary=None,
                confidence=decision.confidence,
                needs_replan=decision.needs_replan,
            )
        except Exception as e:
            logger.warning(f"Could not persist repair: {e}")

    async def _persist_duration(self) -> None:
        if not self.repo:
            return
        try:
            stmt = (
                update(TaskModel)
                .where(TaskModel.id == self.task_id)
                .values(total_duration_sec=self.context.total_duration_sec)
            )
            await self.repo.session.execute(stmt)
            await self.repo.session.commit()
        except Exception as e:
            logger.warning(f"Could not persist total_duration_sec: {e}")

    # -------------------------------------------------------------------- setup
    def _prepare_workspace(self) -> None:
        """Ensures a clean, isolated workspace for this task."""
        import shutil

        if self.workspace.exists():
            shutil.rmtree(self.workspace)
        self.workspace.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _llm():
        from app.llm.factory import get_llm_provider

        return get_llm_provider()

    async def _classify_task(self, llm) -> bool:
        classify_sys = (
            "You are a task orchestrator. Reply ONLY with 'CODING' if the task requires "
            "writing or executing code. Reply ONLY with 'NORMAL' if it is a general "
            "reasoning or text task."
        )
        try:
            res = await llm.complete(prompt=self.prompt, system_prompt=classify_sys)
            upper = (res.content or "").upper()
            if "NORMAL" in upper:
                return False
            # CODING, or an inconclusive reply: default to the coding lifecycle.
            return True
        except Exception as e:
            logger.warning(f"Task classification failed, assuming coding task: {e}")
            return True
