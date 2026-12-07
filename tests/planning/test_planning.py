"""Tests for the Fast Downward planner-orchestration layer (cai.planning).

These tests are LLM-free: they exercise the symbolic state, PDDL problem
generation, plan parsing, the action/agent mapping, and the full sense-plan-act
loop using the offline ``DeterministicExecutor``. Fast Downward itself is
exercised only when a build is discoverable (otherwise the built-in fallback
planner is used and the FD-specific test is skipped).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from cai.planning import fast_downward
from cai.planning.action_mapping import (
    ACTION_BINDINGS,
    ACTION_SCHEMAS,
    binding_for,
    effects_of,
    ground_actions,
)
from cai.planning.orchestrator import (
    DOMAIN_PATH,
    DeterministicExecutor,
    PlannerOrchestrator,
    goal_facts_for,
    load_domain,
)
from cai.planning.plan import parse_plan
from cai.planning.problem import build_problem
from cai.planning.state import WorldState, sanitize_object_name


# ---------------------------------------------------------------------------
#  State
# ---------------------------------------------------------------------------

def test_sanitize_object_name():
    assert sanitize_object_name("10.0.0.5") == "t_10-0-0-5"
    assert sanitize_object_name("example.com") == "example-com"
    assert sanitize_object_name("  Weird Name!! ") == "weird-name"
    # must start with a letter
    assert sanitize_object_name("123")[0].isalpha()


def test_world_state_add_and_query():
    st = WorldState()
    obj = st.add_target("10.0.0.5", "web")
    st.add("in-scope", obj)
    assert st.has("in-scope", obj)
    assert not st.has("discovered", obj)
    snap = st.snapshot()
    st.add("discovered", obj)
    assert st.difference(snap) == [("discovered", obj)]


def test_apply_add_effects_returns_only_new():
    st = WorldState()
    o = st.add_target("h")
    st.add("in-scope", o)
    new = st.apply_add_effects([("in-scope", o), ("discovered", o)])
    assert new == [("discovered", o)]


# ---------------------------------------------------------------------------
#  Problem generation
# ---------------------------------------------------------------------------

def test_build_problem_contains_sections():
    st = WorldState()
    o = st.add_target("h1")
    st.add("in-scope", o)
    st.add("discovered", o)
    text = build_problem(st, [("reported", o)])
    assert "(:domain cai-cyber-ops)" in text
    assert f"{o} - target" in text
    assert "(in-scope h1)" in text
    assert "(discovered h1)" in text
    assert "(reported h1)" in text
    assert "(= (total-cost) 0)" in text
    assert "(:metric minimize (total-cost))" in text


def test_build_problem_multi_goal_uses_and():
    st = WorldState()
    a = st.add_target("a")
    b = st.add_target("b")
    text = build_problem(st, [("reported", a), ("reported", b)])
    assert "(and" in text


# ---------------------------------------------------------------------------
#  Plan parsing
# ---------------------------------------------------------------------------

def test_parse_plan():
    raw = "(discover-host h1)\n(scan-ports h1)\n; cost = 3 (unit cost)\n"
    plan = parse_plan(raw, engine="test")
    assert len(plan) == 2
    assert plan.steps[0].action == "discover-host"
    assert plan.steps[0].args == ("h1",)
    assert plan.cost == 3.0
    assert plan.engine == "test"


def test_parse_plan_empty():
    assert len(parse_plan("")) == 0


# ---------------------------------------------------------------------------
#  Domain / schema consistency
# ---------------------------------------------------------------------------

def test_python_schema_matches_pddl_actions():
    """ACTION_SCHEMAS must mirror the action names in the PDDL domain file."""
    pddl = Path(DOMAIN_PATH).read_text()
    pddl_actions = set(re.findall(r"\(:action\s+([a-zA-Z0-9\-]+)", pddl))
    assert pddl_actions == set(ACTION_SCHEMAS.keys())


def test_every_action_has_binding_and_effects():
    for name, schema in ACTION_SCHEMAS.items():
        binding = binding_for(name)
        assert binding is not None, f"no binding for {name}"
        # The binding's success predicate must be one the action actually adds.
        assert binding.success_predicate in schema.add
        eff = effects_of(name, ("h",))
        assert eff == [(p, "h") for p in schema.add]


def test_all_bindings_reference_real_actions():
    assert set(ACTION_BINDINGS.keys()) <= set(ACTION_SCHEMAS.keys())


def test_ground_actions_applicability():
    gas = ground_actions(["h"])
    discover = next(g for g in gas if g.action == "discover-host")
    assert discover.applicable(frozenset({("in-scope", "h")}))
    # not applicable once already discovered (negative precondition)
    assert not discover.applicable(frozenset({("in-scope", "h"), ("discovered", "h")}))


# ---------------------------------------------------------------------------
#  Goal translation
# ---------------------------------------------------------------------------

def test_goal_facts_for_known_and_unknown():
    st = WorldState()
    o = st.add_target("h")
    assert goal_facts_for(st, "flag") == [("flag-captured", o)]
    # unknown objective falls back to the default (report)
    assert goal_facts_for(st, "banana") == [("reported", o)]


# ---------------------------------------------------------------------------
#  Orchestration loop (offline, deterministic executor)
# ---------------------------------------------------------------------------

def _fresh_state():
    st = WorldState()
    o = st.add_target("10.0.0.5", "target")
    st.add("in-scope", o)
    return st, o


def test_loop_reaches_flag_goal():
    st, o = _fresh_state()
    orch = PlannerOrchestrator(DeterministicExecutor())
    res = orch.run(st, objective="flag")
    assert res.goal_reached
    assert st.has("flag-captured", o)
    # The planner (not the executor) chose a sensible ordering: discovery first.
    assert res.steps[0].step.action == "discover-host"
    actions = [r.step.action for r in res.steps]
    assert actions.index("scan-ports") < actions.index("gain-foothold")


def test_loop_reports_goal():
    st, o = _fresh_state()
    orch = PlannerOrchestrator(DeterministicExecutor())
    res = orch.run(st, objective="report")
    assert res.goal_reached
    assert st.has("reported", o)


def test_loop_blocks_on_persistent_failure():
    st, o = _fresh_state()
    # develop-exploit always fails => foothold/flag unreachable.
    orch = PlannerOrchestrator(DeterministicExecutor(fail_actions=("develop-exploit",)))
    res = orch.run(st, objective="flag")
    assert not res.goal_reached
    assert "stuck" in res.stopped_reason
    # It still made all the progress it could before the blocker.
    assert st.has("vuln-identified", o)
    assert not st.has("foothold", o)


def test_loop_noop_when_goal_already_met():
    st, o = _fresh_state()
    st.add("discovered", o)
    st.add("ports-scanned", o)
    st.add("services-enumerated", o)
    orch = PlannerOrchestrator(DeterministicExecutor())
    res = orch.run(st, objective="recon")
    assert res.goal_reached
    assert res.steps == []


# ---------------------------------------------------------------------------
#  Fast Downward (only if available)
# ---------------------------------------------------------------------------

def test_fast_downward_when_available():
    engine = fast_downward.discover_engine()
    if not engine.available:
        pytest.skip("Fast Downward not installed; covered by built-in fallback")
    st, o = _fresh_state()
    domain = load_domain()
    problem = build_problem(st, [("flag-captured", o)])
    plan = fast_downward.plan(domain, problem, engine=engine, require_fast_downward=True)
    assert plan.engine == "fast-downward"
    assert [s.action for s in plan.steps][0] == "discover-host"
    assert ("capture-flag") in [s.action for s in plan.steps]
