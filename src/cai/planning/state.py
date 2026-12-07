"""Symbolic world-state for the planner-driven orchestration layer.

The :class:`WorldState` is the ground truth the planner reasons over.  It is a
set of *ground facts* (predicate name + target arguments) plus the set of
targets in play.  It is deliberately LLM-free and dependency-free so it can be
constructed, mutated and tested in isolation from the rest of CAI.

A fact is stored as a tuple ``(predicate, arg1, arg2, ...)``.  For the
``cai-cyber-ops`` domain every predicate is unary over a target, e.g.
``("discovered", "target1")``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, FrozenSet, Iterable, List, Set, Tuple

Fact = Tuple[str, ...]


@dataclass
class WorldState:
    """Mutable symbolic state: the targets in scope and the true ground facts.

    Attributes:
        targets: ordered mapping of target object name -> human label/host.
        facts: the set of ground facts currently believed true.
    """

    targets: Dict[str, str] = field(default_factory=dict)
    facts: Set[Fact] = field(default_factory=set)

    # --- target management -------------------------------------------------

    def add_target(self, name: str, label: str | None = None) -> str:
        """Register a target object. Returns the (sanitized) PDDL object name."""
        obj = sanitize_object_name(name)
        self.targets[obj] = label or name
        return obj

    def target_names(self) -> List[str]:
        return list(self.targets.keys())

    # --- fact management ----------------------------------------------------

    def add(self, predicate: str, *args: str) -> None:
        self.facts.add((predicate, *args))

    def remove(self, predicate: str, *args: str) -> None:
        self.facts.discard((predicate, *args))

    def has(self, predicate: str, *args: str) -> bool:
        return (predicate, *args) in self.facts

    def facts_for(self, target: str) -> List[Fact]:
        return sorted(f for f in self.facts if target in f[1:])

    def snapshot(self) -> FrozenSet[Fact]:
        """Immutable copy of the current facts, handy for diffing/tests."""
        return frozenset(self.facts)

    # --- bulk updates -------------------------------------------------------

    def apply_add_effects(self, effects: Iterable[Fact]) -> List[Fact]:
        """Add a batch of facts, returning the ones that were genuinely new."""
        new: List[Fact] = []
        for eff in effects:
            if eff not in self.facts:
                self.facts.add(eff)
                new.append(eff)
        return new

    def difference(self, previous: FrozenSet[Fact]) -> List[Fact]:
        """Facts true now that were not true in ``previous`` snapshot."""
        return sorted(self.facts - previous)

    def describe(self) -> str:
        """Human-readable multi-line summary, grouped per target."""
        lines: List[str] = []
        for obj, label in self.targets.items():
            held = [f[0] for f in self.facts_for(obj)]
            lines.append(f"  {label} ({obj}): {', '.join(held) if held else 'no facts yet'}")
        if not self.targets:
            lines.append("  (no targets registered)")
        return "\n".join(lines)


def sanitize_object_name(raw: str) -> str:
    """Turn an arbitrary host/label into a valid PDDL object identifier.

    PDDL identifiers must not contain whitespace or parentheses and are
    conventionally lower-case with hyphens/underscores.  We keep it readable so
    plan output stays legible (``10.0.0.5`` -> ``t_10-0-0-5``).
    """
    safe = []
    for ch in raw.strip().lower():
        if ch.isalnum():
            safe.append(ch)
        elif ch in "-_":
            safe.append(ch)
        else:
            safe.append("-")
    ident = "".join(safe).strip("-") or "target"
    # PDDL identifiers should start with a letter.
    if not ident[0].isalpha():
        ident = "t_" + ident
    return ident
