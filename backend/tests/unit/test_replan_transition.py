"""Regression guard for the repeated-failure replan path.

`_handle_failure` moves ANALYZING_FAILURE (or TIMEOUT) -> REPLANNING when the
same failure repeats. The loop used to transition to REPLANNING a second time,
which the state machine rejects, so the task died with "Illegal state transition
... REPLANNING -> REPLANNING" and a platform error instead of replanning.
"""
from types import SimpleNamespace

import pytest

from app.agents.master.orchestrator import MasterAgentOrchestrator as MasterAgent
from app.agents.master.state_machine import TaskStateMachine as StateMachine
from app.schemas.enums import TaskState


def _stub_agent(current_state: TaskState) -> tuple[MasterAgent, list, list]:
    """A MasterAgent without __init__: just the pieces the replan path touches."""
    agent = object.__new__(MasterAgent)
    agent.task_id = "test-task"
    agent.fsm = StateMachine(initial_state=current_state)
    agent.context = SimpleNamespace(current_attempt=1, current_state=current_state)
    transitions: list = []
    calls: list = []

    async def record_and_publish(event_type, details=None, agent_name="master_agent"):
        transitions.append((event_type, details))

    async def plan(state, reason):
        calls.append(("plan", state))
        # The real _plan() finishes in PLAN_READY, which is what unlocks
        # GENERATING in the state machine.
        agent.fsm.transition(TaskState.PLAN_READY, reason="Plan ready")

    async def generate_single_attempt(reason):
        calls.append(("generate", reason))

    agent._record_and_publish = record_and_publish
    agent._plan = plan
    agent._generate_single_attempt = generate_single_attempt
    return agent, transitions, calls


@pytest.mark.asyncio
async def test_replan_does_not_transition_to_replanning_twice():
    agent, transitions, calls = _stub_agent(TaskState.ANALYZING_FAILURE)
    # _handle_failure has already moved the machine to REPLANNING.
    agent.fsm.transition(TaskState.REPLANNING, reason="Identical failure repeated; replanning")

    await agent._replan_after_repeated_failure()

    assert agent.fsm.current_state == TaskState.GENERATING
    history = [(log.from_state, log.to_state) for log in agent.fsm.history]
    assert history == [
        (TaskState.ANALYZING_FAILURE, TaskState.REPLANNING),
        (TaskState.REPLANNING, TaskState.PLANNING),
        (TaskState.PLANNING, TaskState.PLAN_READY),
        (TaskState.PLAN_READY, TaskState.GENERATING),
    ]
    # REPLANNING must appear exactly once as a target: a second attempt is what
    # used to crash the task.
    assert [to for _from, to in history].count(TaskState.REPLANNING) == 1
    assert calls == [("plan", TaskState.PLANNING), ("generate", "Regenerated after replanning")]


@pytest.mark.asyncio
async def test_timeout_replan_still_enters_replanning_once():
    agent, _transitions, calls = _stub_agent(TaskState.TIMEOUT)
    await agent._replan_after_repeated_failure()

    history = [(log.from_state, log.to_state) for log in agent.fsm.history]
    assert history[0] == (TaskState.TIMEOUT, TaskState.REPLANNING)
    assert [entry[1] for entry in calls] == [TaskState.PLANNING, "Regenerated after replanning"]
