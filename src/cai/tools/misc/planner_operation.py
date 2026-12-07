"""``plan_and_execute_operation`` — the planner-orchestration entrypoint tool.

This ``@function_tool`` is what the :mod:`planner orchestration agent
<cai.agents.planner_orchestration_agent>` calls.  It hands the whole decision
problem to **Fast Downward**: it builds the symbolic state from the targets in
scope, asks the planner for a plan toward the chosen objective, and executes
that plan through CAI's specialists — re-planning after every step.  The LLM
calling this tool does not decide the sequence of actions; the planner does.
"""

from __future__ import annotations

import io
import re
from typing import List

from cai.sdk.agents.tool import function_tool

_OBJECTIVE_HELP = (
    "recon | web | vuln | exploit | access | privesc | loot | flag | report"
)


def _split_targets(raw: str) -> List[str]:
    parts = re.split(r"[\s,;]+", (raw or "").strip())
    return [p for p in parts if p]


def _run_operation(targets_raw: str, objective: str, dry_run: bool) -> str:
    from cai.planning.cai_executor import CaiAgentExecutor
    from cai.planning.orchestrator import (
        DEFAULT_GOAL,
        GOAL_PREDICATES,
        DeterministicExecutor,
        PlannerOrchestrator,
    )
    from cai.planning.state import WorldState

    targets = _split_targets(targets_raw)
    if not targets:
        return (
            "No targets provided. Pass one or more hosts/URLs in `targets` "
            "(space/comma separated)."
        )

    objective = (objective or DEFAULT_GOAL).strip().lower()
    if objective not in GOAL_PREDICATES:
        objective = DEFAULT_GOAL

    state = WorldState()
    for tgt in targets:
        obj = state.add_target(tgt, tgt)
        state.add("in-scope", obj)

    events: List[str] = []
    executor = DeterministicExecutor() if dry_run else CaiAgentExecutor()
    orch = PlannerOrchestrator(executor, on_event=events.append)

    result = orch.run(state, objective=objective)

    report = io.StringIO()
    report.write("## Planner-orchestrated operation (Fast Downward)\n\n")
    report.write(f"- Engine: `{orch.engine.describe()}`\n")
    report.write(f"- Objective: `{objective}` → goal `{sorted(result.goal_facts)}`\n")
    report.write(f"- Mode: `{'dry-run (no agents executed)' if dry_run else 'live'}`\n")
    report.write(f"- Goal reached: `{result.goal_reached}` ({result.stopped_reason})\n\n")

    report.write("### Decisions made by the planner\n\n")
    if result.steps:
        for r in result.steps:
            status = "✓" if r.success else "✗ FAILED"
            report.write(
                f"{r.index}. `({r.step.action} {' '.join(r.step.args)})` "
                f"→ **{r.agent}** — {r.intent} [{status}]\n"
            )
    else:
        report.write("_No actions were required (goal already satisfied)._\n")

    report.write("\n### Final symbolic state\n\n```\n")
    report.write(result.final_state.describe())
    report.write("\n```\n")

    if not dry_run and result.steps:
        report.write("\n### Specialist outputs\n\n")
        for r in result.steps:
            report.write(f"<details><summary>Step {r.index}: {r.step.action} "
                         f"({r.agent})</summary>\n\n{r.output}\n\n</details>\n\n")

    report.write("\n<details><summary>Planner event log</summary>\n\n```\n")
    report.write("\n".join(events))
    report.write("\n```\n</details>\n")

    return report.getvalue()


@function_tool
def plan_and_execute_operation(
    targets: str,
    objective: str = "report",
    dry_run: bool = False,
) -> str:
    """Let Fast Downward plan and orchestrate a cyber operation end-to-end.

    The classical planner chooses the ordered sequence of actions; each action
    is executed by the bound CAI specialist. Re-planning happens after every
    step, so the planner — not the LLM — is the decision layer.

    Args:
        targets: One or more hosts/IPs/URLs in scope, space- or comma-separated.
        objective: Engagement goal — one of: recon | web | vuln | exploit |
            access | privesc | loot | flag | report. Defaults to ``report``.
        dry_run: If true, plan and show the decisions without running any
            specialist agents (useful to preview the plan).

    Returns:
        A markdown report of the plan the planner produced, which specialist
        executed each action, the outcomes, and the final symbolic state.
    """
    return _run_operation(targets, objective, dry_run)
