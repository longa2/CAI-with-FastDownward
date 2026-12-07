"""Planner-driven orchestration for CAI.

This package makes a classical PDDL planner — **Fast Downward** — the
orchestration/decision layer of CAI.  Rather than letting an LLM freely decide
which specialist or tool to invoke next, the planner searches a cybersecurity
operations domain (``domains/cyber_ops.pddl``) for an ordered sequence of
actions that reaches the operator's goal, and the orchestrator executes those
actions through CAI's specialist agents, re-planning after each step.

Public surface:

* :class:`~cai.planning.state.WorldState` — the symbolic engagement state.
* :class:`~cai.planning.orchestrator.PlannerOrchestrator` — the sense-plan-act
  loop with Fast Downward as the decision maker.
* :class:`~cai.planning.orchestrator.DeterministicExecutor` — offline/test
  executor.
* :class:`~cai.planning.cai_executor.CaiAgentExecutor` — production executor
  that drives real CAI specialists.
* :func:`~cai.planning.fast_downward.discover_engine` — locate Fast Downward.
"""

from cai.planning.orchestrator import (
    DEFAULT_GOAL,
    GOAL_PREDICATES,
    DeterministicExecutor,
    OperationResult,
    PlannerOrchestrator,
    goal_facts_for,
    load_domain,
)
from cai.planning.state import WorldState

__all__ = [
    "WorldState",
    "PlannerOrchestrator",
    "DeterministicExecutor",
    "OperationResult",
    "GOAL_PREDICATES",
    "DEFAULT_GOAL",
    "goal_facts_for",
    "load_domain",
]
