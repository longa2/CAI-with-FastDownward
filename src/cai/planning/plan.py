"""Parsed representation of a planner's output.

Fast Downward (and most PDDL planners) emit a plan file whose body is one
grounded action per line, written as ``(action-name arg1 arg2 ...)`` with an
optional trailing ``; cost = N`` comment.  :func:`parse_plan` turns that text
into a list of :class:`PlanStep`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List

_ACTION_RE = re.compile(r"^\s*\(([^)]*)\)\s*$")


@dataclass(frozen=True)
class PlanStep:
    """One grounded action from a plan."""

    action: str          # e.g. "scan-ports"
    args: tuple[str, ...]  # e.g. ("target1",)

    def __str__(self) -> str:
        return f"({self.action} {' '.join(self.args)})".replace("  ", " ").strip()


@dataclass(frozen=True)
class Plan:
    """An ordered sequence of grounded actions plus metadata."""

    steps: List[PlanStep]
    cost: float | None = None
    engine: str = "unknown"

    def __bool__(self) -> bool:  # an empty plan means "goal already satisfied"
        return True

    def __len__(self) -> int:
        return len(self.steps)

    def __iter__(self):
        return iter(self.steps)

    def pretty(self) -> str:
        if not self.steps:
            return "<empty plan — goal already satisfied>"
        body = "\n".join(f"  {i + 1}. {s}" for i, s in enumerate(self.steps))
        tail = f"\n  (cost={self.cost}, engine={self.engine})" if self.cost is not None else ""
        return body + tail


def parse_plan(text: str, *, engine: str = "unknown") -> Plan:
    """Parse planner plan-file text into a :class:`Plan`."""
    steps: List[PlanStep] = []
    cost: float | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(";"):
            m = re.search(r"cost\s*=\s*([0-9.]+)", stripped)
            if m:
                cost = float(m.group(1))
            continue
        m = _ACTION_RE.match(stripped)
        if not m:
            continue
        tokens = m.group(1).split()
        if not tokens:
            continue
        steps.append(PlanStep(action=tokens[0].lower(), args=tuple(tokens[1:])))
    return Plan(steps=steps, cost=cost, engine=engine)
