"""Planner-driven orchestration loop.

This is the heart of the integration: instead of an LLM deciding which
specialist to run next, **Fast Downward** searches the ``cai-cyber-ops`` domain
for a plan, and the orchestrator executes that plan one grounded action at a
time, re-planning from the updated symbolic state after every step.

The loop is the classic *sense → plan → act* cycle:

    1. **plan**  — render a PDDL problem from the current :class:`WorldState`
       and goal, then call Fast Downward.  FD returns the ordered actions.
    2. **act**   — take the first action of the plan, resolve it to a CAI
       specialist via :mod:`cai.planning.action_mapping`, and run that
       specialist on a focused, single-step task.  The LLM here is an
       *executor and sensor*, never the decision-maker.
    3. **sense** — update the symbolic state from the step's outcome (apply the
       action's add-effects on success; mark it blocked on failure), then go
       back to step 1.

The executor is pluggable (:class:`Executor`) so the loop can be driven by real
CAI agents in production and by a deterministic stub in tests.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Protocol, Tuple

from cai.planning import fast_downward
from cai.planning.action_mapping import ActionBinding, binding_for, effects_of
from cai.planning.plan import Plan, PlanStep
from cai.planning.problem import build_problem
from cai.planning.state import Fact, WorldState

DOMAIN_PATH = Path(__file__).resolve().parent / "domains" / "cyber_ops.pddl"


def load_domain() -> str:
    return DOMAIN_PATH.read_text()


# ---------------------------------------------------------------------------
#  Goal specification
# ---------------------------------------------------------------------------

#: High-level objective keyword -> the per-target predicate that satisfies it.
GOAL_PREDICATES: Dict[str, str] = {
    "recon": "services-enumerated",
    "enumerate": "services-enumerated",
    "web": "web-mapped",
    "vuln": "vuln-identified",
    "assess": "vuln-identified",
    "vulnerabilities": "vuln-identified",
    "exploit": "exploit-ready",
    "access": "foothold",
    "foothold": "foothold",
    "credentials": "credentials",
    "privesc": "privileged",
    "root": "privileged",
    "privilege": "privileged",
    "loot": "loot-collected",
    "exfil": "loot-collected",
    "flag": "flag-captured",
    "ctf": "flag-captured",
    "report": "reported",
}

DEFAULT_GOAL = "report"


def goal_facts_for(state: WorldState, objective: str) -> List[Fact]:
    """Translate an objective keyword into conjunctive goal facts (per target)."""
    predicate = GOAL_PREDICATES.get(objective.strip().lower())
    if predicate is None:
        predicate = GOAL_PREDICATES[DEFAULT_GOAL]
    return [(predicate, obj) for obj in state.target_names()]


# ---------------------------------------------------------------------------
#  Executor interface
# ---------------------------------------------------------------------------


@dataclass
class ExecutionResult:
    """Outcome of running one grounded action."""

    success: bool
    output: str = ""
    #: Facts the sensor observed as newly true (defaults to the action's
    #: add-effects when the executor does not sense explicitly).
    asserted_facts: Optional[List[Fact]] = None


class Executor(Protocol):
    """Runs a single grounded action and reports what happened."""

    def execute(
        self,
        step: PlanStep,
        binding: ActionBinding,
        target_label: str,
        state: WorldState,
    ) -> ExecutionResult:
        ...


@dataclass
class DeterministicExecutor:
    """Test/dry-run executor: every step 'succeeds' without calling any LLM.

    Useful for validating planning, mapping and the loop offline.  Optionally a
    ``fail`` predicate set can simulate steps that never achieve their effect.
    """

    fail_actions: Tuple[str, ...] = ()
    log: List[str] = field(default_factory=list)

    def execute(self, step, binding, target_label, state) -> ExecutionResult:  # noqa: ANN001
        self.log.append(str(step))
        if step.action in self.fail_actions:
            return ExecutionResult(success=False, output=f"[stub] {step.action} failed")
        return ExecutionResult(success=True, output=f"[stub] {binding.intent} on {target_label}")


# ---------------------------------------------------------------------------
#  Trace / result records
# ---------------------------------------------------------------------------


@dataclass
class StepRecord:
    index: int
    step: PlanStep
    agent: str
    intent: str
    success: bool
    output: str
    engine: str
    asserted: List[Fact]


@dataclass
class OperationResult:
    objective: str
    goal_facts: List[Fact]
    goal_reached: bool
    steps: List[StepRecord]
    final_state: WorldState
    stopped_reason: str

    def summary(self) -> str:
        head = (
            f"Objective: {self.objective}\n"
            f"Goal reached: {self.goal_reached} ({self.stopped_reason})\n"
            f"Actions executed: {len(self.steps)}\n"
        )
        body = "\n".join(
            f"  {r.index}. ({r.step.action} {' '.join(r.step.args)}) "
            f"-> {r.agent} [{'ok' if r.success else 'FAILED'}]"
            for r in self.steps
        )
        return head + "Plan trace:\n" + (body if body else "  (none)") + \
            "\n\nFinal state:\n" + self.final_state.describe()


# ---------------------------------------------------------------------------
#  Orchestrator
# ---------------------------------------------------------------------------


class PlannerOrchestrator:
    """Runs the sense-plan-act loop with Fast Downward as the decision layer."""

    def __init__(
        self,
        executor: Executor,
        *,
        max_steps: int = 40,
        require_fast_downward: Optional[bool] = None,
        on_event: Optional[Callable[[str], None]] = None,
        fd_timeout: int = 60,
    ) -> None:
        self.executor = executor
        self.max_steps = max_steps
        self.require_fast_downward = require_fast_downward
        self.on_event = on_event or (lambda _msg: None)
        self.fd_timeout = fd_timeout
        self._domain = load_domain()
        self.engine = fast_downward.discover_engine()

    # -- planning ----------------------------------------------------------

    def plan(self, state: WorldState, goal_facts: List[Fact]) -> Plan:
        problem_text = build_problem(state, goal_facts)
        return fast_downward.plan(
            self._domain,
            problem_text,
            initial_facts=list(state.facts),
            goal_facts=goal_facts,
            engine=self.engine,
            require_fast_downward=self.require_fast_downward,
            timeout=self.fd_timeout,
        )

    # -- main loop ---------------------------------------------------------

    def run(self, state: WorldState, objective: str = DEFAULT_GOAL) -> OperationResult:
        goal_facts = goal_facts_for(state, objective)
        steps: List[StepRecord] = []
        blocked: set[Tuple[str, Tuple[str, ...]]] = set()
        stopped_reason = "goal reached"

        self.on_event(
            f"Planner engine: {self.engine.describe()}\n"
            f"Objective '{objective}' -> goal {sorted(goal_facts)}"
        )

        for i in range(1, self.max_steps + 1):
            # --- goal check ---
            if frozenset(goal_facts) <= state.facts:
                stopped_reason = "goal reached"
                break

            # --- plan ---
            try:
                current_plan = self.plan(state, goal_facts)
            except fast_downward.PlannerError as exc:
                stopped_reason = f"planning failed: {exc}"
                self.on_event(f"[plan] {stopped_reason}")
                break

            if len(current_plan) == 0:
                stopped_reason = "goal reached"
                break

            self.on_event(
                f"[plan #{i}] {current_plan.engine} produced {len(current_plan)} action(s):\n"
                + current_plan.pretty()
            )

            step = current_plan.steps[0]
            key = (step.action, step.args)

            if key in blocked:
                stopped_reason = (
                    f"stuck: planner re-selected blocked action {step} and no "
                    "progress is possible"
                )
                self.on_event(f"[act] {stopped_reason}")
                break

            binding = binding_for(step.action)
            if binding is None:
                stopped_reason = f"no agent binding for action '{step.action}'"
                self.on_event(f"[act] {stopped_reason}")
                break

            target_label = state.targets.get(step.args[0], step.args[0]) if step.args else "?"
            self.on_event(
                f"[act #{i}] FD chose '{step.action}' on {target_label} "
                f"-> specialist '{binding.agent}' ({binding.intent})"
            )

            # --- act ---
            result = self.executor.execute(step, binding, target_label, state)

            # --- sense / update ---
            if result.success:
                asserted = (
                    result.asserted_facts
                    if result.asserted_facts is not None
                    else effects_of(step.action, step.args)
                )
                new = state.apply_add_effects(asserted)
                steps.append(
                    StepRecord(i, step, binding.agent, binding.intent, True,
                               result.output, current_plan.engine, new)
                )
                self.on_event(
                    f"[sense #{i}] success; asserted {sorted(new)}"
                )
            else:
                blocked.add(key)
                steps.append(
                    StepRecord(i, step, binding.agent, binding.intent, False,
                               result.output, current_plan.engine, [])
                )
                self.on_event(
                    f"[sense #{i}] '{step.action}' did not achieve "
                    f"'{binding.success_predicate}'; marking blocked and re-planning"
                )
        else:
            stopped_reason = f"step budget exhausted ({self.max_steps})"

        goal_reached = frozenset(goal_facts) <= state.facts
        return OperationResult(
            objective=objective,
            goal_facts=goal_facts,
            goal_reached=goal_reached,
            steps=steps,
            final_state=state,
            stopped_reason=stopped_reason if not goal_reached else "goal reached",
        )
