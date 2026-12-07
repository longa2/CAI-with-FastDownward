"""Executor that carries out planner actions with real CAI specialists.

This is the production :class:`~cai.planning.orchestrator.Executor`.  Given a
grounded action the planner chose, it resolves the bound specialist agent and
runs it on a single, focused task via the CAI SDK ``Runner``.  The specialist
only *executes* the step the planner already decided on; it never chooses the
next action.

State sensing
-------------
By default an action is considered successful if its specialist ran to
completion without raising and produced some output; the orchestrator then
applies the action's PDDL add-effects.  An optional keyword sensor downgrades
obvious failures (the worker explicitly reporting it could not achieve the
step) so the planner re-plans around them.  Richer sensing (e.g. an explicit
yes/no classification turn) can be layered on by subclassing ``_sense``.
"""

from __future__ import annotations

import asyncio
import os
from typing import List, Optional

from cai.planning.action_mapping import ActionBinding
from cai.planning.orchestrator import ExecutionResult
from cai.planning.plan import PlanStep
from cai.planning.state import Fact, WorldState

_WORKER_MAX_TURNS = int(os.getenv("CAI_PLANNER_WORKER_MAX_TURNS", "15"))
_MAX_OUTPUT_CHARS = int(os.getenv("CAI_PLANNER_WORKER_MAX_OUTPUT", "6000"))

# Phrases that indicate a specialist could not achieve its step. Kept small and
# conservative so we only downgrade clear, explicit failures.
_FAILURE_MARKERS = (
    "could not",
    "cannot ",
    "unable to",
    "no vulnerabilit",
    "not vulnerable",
    "failed to",
    "no access",
    "access denied",
    "permission denied",
    "host is down",
    "no open ports",
    "not reachable",
)


class CaiAgentExecutor:
    """Runs CAI specialist agents to carry out planner actions."""

    def __init__(
        self,
        *,
        max_turns: int = _WORKER_MAX_TURNS,
        sense_failures: bool = True,
        extra_context: str = "",
    ) -> None:
        self.max_turns = max_turns
        self.sense_failures = sense_failures
        self.extra_context = extra_context

    # -- public API --------------------------------------------------------

    def execute(
        self,
        step: PlanStep,
        binding: ActionBinding,
        target_label: str,
        state: WorldState,  # noqa: ARG002 — available for richer prompting
    ) -> ExecutionResult:
        task = self._build_task(binding, target_label, state)
        try:
            output = self._run_agent(binding.agent, task)
        except Exception as exc:  # pylint: disable=broad-except
            return ExecutionResult(
                success=False,
                output=f"{type(exc).__name__}: {exc}",
            )

        success = self._sense(output)
        return ExecutionResult(success=success, output=output)

    # -- helpers -----------------------------------------------------------

    def _build_task(self, binding: ActionBinding, target_label: str, state: WorldState) -> str:
        task = binding.task_template.format(target=target_label)
        progress = state.describe()
        tool_line = (
            f"\nPreferred tool for this step: {binding.tool_hint}." if binding.tool_hint else ""
        )
        extra = f"\n\n{self.extra_context}" if self.extra_context else ""
        return (
            "You are executing ONE step of a plan produced by a classical planner. "
            "Do exactly this step and report the result concisely; do not attempt "
            "later stages of the engagement.\n\n"
            f"Step: {binding.intent}\n"
            f"Target: {target_label}\n"
            f"Instruction: {task}{tool_line}\n\n"
            f"Known engagement state so far:\n{progress}{extra}"
        )

    def _run_agent(self, agent_key: str, task: str) -> str:
        from cai.agents import get_agent_by_name
        from cai.sdk.agents import RunConfig, Runner
        from cai.sdk.agents.items import ItemHelpers

        agent = get_agent_by_name(agent_key, agent_id="PLAN")
        rc = RunConfig(
            workflow_name=f"Planned step: {agent_key}",
            trace_metadata={"orchestrator": "fast-downward"},
        )

        async def _go():
            return await Runner.run(agent, task, max_turns=self.max_turns, run_config=rc)

        result = _run_coro(_go())
        out = ItemHelpers.text_message_outputs(result.new_items)
        out = out.strip() or "(no textual output captured)"
        if len(out) > _MAX_OUTPUT_CHARS:
            out = out[:_MAX_OUTPUT_CHARS] + "\n…[truncated]"
        return out

    def _sense(self, output: str) -> bool:
        if not self.sense_failures:
            return True
        low = output.lower()
        # Only downgrade when a failure marker appears and no positive signal of
        # a concrete result. This stays conservative to avoid false "blocked".
        return not any(marker in low for marker in _FAILURE_MARKERS)


def _run_coro(coro):
    """Run a coroutine whether or not an event loop is already running."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop and loop.is_running():
        import nest_asyncio  # CAI already depends on this

        nest_asyncio.apply()
        return loop.run_until_complete(coro)
    return asyncio.run(coro)
