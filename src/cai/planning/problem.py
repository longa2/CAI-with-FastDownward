"""Generate a PDDL *problem* file from a :class:`WorldState` and a goal.

The planner needs two inputs: the static domain (``domains/cyber_ops.pddl``)
and a per-invocation problem describing the current objects, the ``:init``
facts, and the ``:goal``.  This module renders that problem from the live
symbolic state so that, each time the orchestrator re-plans, Fast Downward sees
exactly what CAI currently believes about the engagement.
"""

from __future__ import annotations

from typing import Iterable, List

from cai.planning.state import Fact, WorldState


def _fact_to_pddl(fact: Fact) -> str:
    return "(" + " ".join(fact) + ")"


def build_problem(
    state: WorldState,
    goal_facts: Iterable[Fact],
    *,
    problem_name: str = "cai-engagement",
    domain_name: str = "cai-cyber-ops",
    minimize_cost: bool = True,
) -> str:
    """Render a PDDL problem string.

    Args:
        state: current world state (objects + known-true facts).
        goal_facts: the facts that must hold in the goal (conjunctive).
        problem_name / domain_name: names written into the PDDL.
        minimize_cost: add a ``(:metric minimize (total-cost))`` block.
    """
    goal_list: List[Fact] = list(goal_facts)

    objects = state.target_names()
    objects_line = (
        "    " + " ".join(objects) + " - target" if objects else "    ;; (no targets)"
    )

    init_facts = sorted(state.facts)
    init_lines = ["    " + _fact_to_pddl(f) for f in init_facts]
    # action-costs requires total-cost initialised in :init
    init_lines.append("    (= (total-cost) 0)")
    init_block = "\n".join(init_lines) if init_lines else "    ;; (empty)"

    if not goal_list:
        goal_block = "    ;; goal already satisfied\n    (and)"
    elif len(goal_list) == 1:
        goal_block = "    " + _fact_to_pddl(goal_list[0])
    else:
        goal_block = (
            "    (and\n"
            + "\n".join("      " + _fact_to_pddl(f) for f in goal_list)
            + "\n    )"
        )

    metric = "  (:metric minimize (total-cost))\n" if minimize_cost else ""

    return (
        f"(define (problem {problem_name})\n"
        f"  (:domain {domain_name})\n"
        f"  (:objects\n{objects_line}\n  )\n"
        f"  (:init\n{init_block}\n  )\n"
        f"  (:goal\n{goal_block}\n  )\n"
        f"{metric}"
        f")\n"
    )
