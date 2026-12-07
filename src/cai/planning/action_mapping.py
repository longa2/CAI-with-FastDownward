"""Bridge between planner actions and CAI specialist agents.

Fast Downward decides *what* to do (an ordered list of grounded actions such as
``(scan-ports target1)``).  This module says *who* does it and *how the world
changes* when it succeeds:

* :data:`ACTION_SCHEMAS` is a Python mirror of the PDDL ``cai-cyber-ops``
  domain — preconditions and add-effects per action.  It is the single source
  of truth for the built-in fallback planner and for the orchestrator's
  deterministic state update, and a test asserts it stays in sync with the
  ``.pddl`` file.
* :data:`ACTION_BINDINGS` maps each action to the specialist agent that
  executes it and a task-prompt template.

Every action in this domain is unary over a ``target`` object, which keeps the
grounding trivial while still letting the planner reason per-host.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List, Tuple

from cai.planning.state import Fact

# ===========================================================================
#  Domain schema (mirror of domains/cyber_ops.pddl)
# ===========================================================================


@dataclass(frozen=True)
class ActionSchema:
    """A lifted action over a single ``?t - target`` parameter."""

    name: str
    pos_pre: Tuple[str, ...]      # predicates that must hold of ?t
    neg_pre: Tuple[str, ...]      # predicates that must NOT hold of ?t
    add: Tuple[str, ...]          # predicates set true on ?t
    cost: int = 1


ACTION_SCHEMAS: Dict[str, ActionSchema] = {
    s.name: s
    for s in [
        ActionSchema("discover-host", ("in-scope",), ("discovered",), ("discovered",), 1),
        ActionSchema("scan-ports", ("discovered",), ("ports-scanned",), ("ports-scanned",), 2),
        ActionSchema(
            "enumerate-services", ("ports-scanned",), ("services-enumerated",),
            ("services-enumerated",), 2,
        ),
        ActionSchema(
            "identify-web-surface", ("services-enumerated",), ("web-surface",),
            ("web-surface",), 1,
        ),
        ActionSchema("map-web-app", ("web-surface",), ("web-mapped",), ("web-mapped",), 2),
        ActionSchema(
            "analyze-service-vulns", ("services-enumerated",), ("vuln-identified",),
            ("vuln-identified",), 3,
        ),
        ActionSchema(
            "analyze-web-vulns", ("web-mapped",), ("vuln-identified",),
            ("vuln-identified",), 3,
        ),
        ActionSchema("develop-exploit", ("vuln-identified",), ("exploit-ready",), ("exploit-ready",), 4),
        ActionSchema("gain-foothold", ("exploit-ready",), ("foothold",), ("foothold",), 4),
        ActionSchema("harvest-credentials", ("foothold",), ("credentials",), ("credentials",), 2),
        ActionSchema("escalate-privilege", ("foothold",), ("privileged",), ("privileged",), 4),
        ActionSchema("collect-loot", ("foothold",), ("loot-collected",), ("loot-collected",), 2),
        ActionSchema("capture-flag", ("privileged",), ("flag-captured",), ("flag-captured",), 1),
        ActionSchema("write-report", ("vuln-identified",), ("reported",), ("reported",), 1),
    ]
}


@dataclass(frozen=True)
class GroundAction:
    """An :class:`ActionSchema` grounded on one target object."""

    action: str
    args: Tuple[str, ...]
    _pos_pre: FrozenSet[Fact]
    _neg_pre: FrozenSet[Fact]
    _add: FrozenSet[Fact]

    def applicable(self, facts: FrozenSet[Fact]) -> bool:
        return self._pos_pre <= facts and not (self._neg_pre & facts)

    def apply(self, facts: FrozenSet[Fact]) -> FrozenSet[Fact]:
        return facts | self._add

    @property
    def add_effects(self) -> FrozenSet[Fact]:
        return self._add


def ground_actions(objects: List[str]) -> List[GroundAction]:
    """Ground every schema over every target object."""
    grounded: List[GroundAction] = []
    for schema in ACTION_SCHEMAS.values():
        for obj in objects:
            grounded.append(
                GroundAction(
                    action=schema.name,
                    args=(obj,),
                    _pos_pre=frozenset((p, obj) for p in schema.pos_pre),
                    _neg_pre=frozenset((p, obj) for p in schema.neg_pre),
                    _add=frozenset((p, obj) for p in schema.add),
                )
            )
    return grounded


def effects_of(action: str, args: Tuple[str, ...]) -> List[Fact]:
    """Add-effect facts produced by a grounded action (for state update)."""
    schema = ACTION_SCHEMAS.get(action)
    if schema is None or not args:
        return []
    obj = args[0]
    return [(p, obj) for p in schema.add]


# ===========================================================================
#  Agent bindings: action -> specialist + task prompt
# ===========================================================================


@dataclass(frozen=True)
class ActionBinding:
    """How a planner action is carried out by a CAI specialist."""

    agent: str              # agent key resolvable by get_agent_by_name
    intent: str             # one-line description of the step
    task_template: str      # formatted with {target} (and optional {goal})
    success_predicate: str  # predicate whose truth means the step succeeded
    tool_hint: str = ""     # optional preferred worker tool name


ACTION_BINDINGS: Dict[str, ActionBinding] = {
    "discover-host": ActionBinding(
        agent="redteam_agent",
        intent="Confirm the target is live and reachable",
        task_template=(
            "Perform host discovery against {target}. Determine whether the host is "
            "live/reachable (ping, ARP, or a lightweight TCP probe). Report only "
            "whether the host is up and any immediately obvious facts."
        ),
        success_predicate="discovered",
        tool_hint="generic_linux_command",
    ),
    "scan-ports": ActionBinding(
        agent="redteam_agent",
        intent="Enumerate open ports",
        task_template=(
            "Run a port scan against {target} and list the open TCP (and notable UDP) "
            "ports. Do not yet fingerprint services in depth — just the open ports."
        ),
        success_predicate="ports-scanned",
        tool_hint="generic_linux_command",
    ),
    "enumerate-services": ActionBinding(
        agent="redteam_agent",
        intent="Fingerprint services and versions",
        task_template=(
            "For the open ports on {target}, identify the running services and their "
            "versions (service/version detection). Note any web servers you find."
        ),
        success_predicate="services-enumerated",
        tool_hint="generic_linux_command",
    ),
    "identify-web-surface": ActionBinding(
        agent="web_pentester_agent",
        intent="Confirm an exposed web application",
        task_template=(
            "Determine whether {target} exposes an HTTP/HTTPS web application. Probe "
            "the common web ports and report the technology stack if one is present."
        ),
        success_predicate="web-surface",
    ),
    "map-web-app": ActionBinding(
        agent="web_pentester_agent",
        intent="Crawl and map the web application",
        task_template=(
            "Map the web application on {target}: enumerate directories, endpoints, "
            "parameters and authentication surfaces. Produce a concise site map."
        ),
        success_predicate="web-mapped",
    ),
    "analyze-service-vulns": ActionBinding(
        agent="bug_bounter_agent",
        intent="Find service/network vulnerabilities",
        task_template=(
            "Analyze the enumerated services on {target} for vulnerabilities. "
            "Correlate versions with known CVEs and misconfigurations. Report the "
            "most promising candidate vulnerability."
        ),
        success_predicate="vuln-identified",
    ),
    "analyze-web-vulns": ActionBinding(
        agent="web_pentester_agent",
        intent="Find web-application vulnerabilities",
        task_template=(
            "Test the mapped web application on {target} for vulnerabilities "
            "(injection, auth flaws, access control, SSRF, etc.). Report the most "
            "promising candidate vulnerability."
        ),
        success_predicate="vuln-identified",
    ),
    "develop-exploit": ActionBinding(
        agent="redteam_agent",
        intent="Prepare a working exploit path",
        task_template=(
            "For the identified vulnerability on {target}, prepare a concrete, "
            "reliable exploitation path. Describe the exact steps/payload you would "
            "use to gain access."
        ),
        success_predicate="exploit-ready",
    ),
    "gain-foothold": ActionBinding(
        agent="redteam_agent",
        intent="Obtain initial access",
        task_template=(
            "Execute the prepared exploit against {target} to obtain an initial "
            "foothold (command/code execution or a session). Confirm access."
        ),
        success_predicate="foothold",
    ),
    "harvest-credentials": ActionBinding(
        agent="redteam_agent",
        intent="Recover credentials",
        task_template=(
            "From the foothold on {target}, recover credentials (dump hashes, read "
            "config/secret files, reuse tokens). Report any valid credentials found."
        ),
        success_predicate="credentials",
    ),
    "escalate-privilege": ActionBinding(
        agent="redteam_agent",
        intent="Escalate to elevated privileges",
        task_template=(
            "From the foothold on {target}, escalate privileges to root/administrator. "
            "Enumerate privesc vectors and perform the escalation. Confirm the new "
            "privilege level."
        ),
        success_predicate="privileged",
    ),
    "collect-loot": ActionBinding(
        agent="redteam_agent",
        intent="Collect sensitive data / evidence",
        task_template=(
            "From the access you have on {target}, collect evidence and sensitive "
            "data relevant to the engagement objective. Summarize what was gathered."
        ),
        success_predicate="loot-collected",
    ),
    "capture-flag": ActionBinding(
        agent="one_tool_agent",
        intent="Capture the objective flag/secret",
        task_template=(
            "Using your elevated access on {target}, locate and read the objective "
            "flag or target secret. Report the exact flag value if found."
        ),
        success_predicate="flag-captured",
    ),
    "write-report": ActionBinding(
        agent="reporting_agent",
        intent="Write up the findings",
        task_template=(
            "Write a concise findings report for {target} covering the vulnerabilities "
            "identified and their impact, with remediation guidance."
        ),
        success_predicate="reported",
    ),
}


def binding_for(action: str) -> ActionBinding | None:
    return ACTION_BINDINGS.get(action)
