"""Fast Downward integration — the deliberation engine of the planner layer.

This module locates a Fast Downward installation and drives it to turn a
``(domain, problem)`` pair into a :class:`~cai.planning.plan.Plan`.  Fast
Downward is the *primary* engine: when it is available it does all of the
search, i.e. it decides the ordered sequence of actions CAI will carry out.

Discovery order (first hit wins):
    1. ``$CAI_FAST_DOWNWARD`` / ``$FAST_DOWNWARD`` — path to the
       ``fast-downward.py`` driver, the ``downward`` binary, or a build dir.
    2. ``fast-downward.py`` / ``fast-downward`` / ``downward`` on ``$PATH``.
    3. A vendored build under ``<repo>/.vendor/fast-downward`` or
       ``~/.cache/cai/fast-downward`` (populated by
       ``tools/install_fast_downward.sh``).

If no Fast Downward is found, a small built-in forward-search STRIPS planner is
used as a fallback so the orchestration loop (and the test-suite) still work
offline.  The fallback is intentionally limited; production use is expected to
run Fast Downward.  ``require_fast_downward=True`` (or
``$CAI_PLANNER_REQUIRE_FD=1``) turns a missing FD into a hard error instead.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from cai.planning.plan import Plan, PlanStep, parse_plan

# Default Fast Downward search: satisficing greedy best-first with the FF
# heuristic. Fast on the small cyber-ops domain and available in every FD build.
_DEFAULT_SEARCH = os.getenv("CAI_FD_SEARCH", "lazy_greedy([ff()])")
_DEFAULT_ALIAS = os.getenv("CAI_FD_ALIAS", "")  # e.g. "lama-first"; overrides search


class PlannerError(RuntimeError):
    """Raised when planning cannot be completed (no engine, or no solution)."""


@dataclass
class FastDownwardEngine:
    """A resolved Fast Downward installation."""

    #: Path to the ``fast-downward.py`` driver, if present (preferred).
    driver: Optional[Path] = None
    #: Path to the raw ``downward`` search binary (used only if no driver).
    binary: Optional[Path] = None

    @property
    def available(self) -> bool:
        return self.driver is not None or self.binary is not None

    def describe(self) -> str:
        if self.driver:
            return f"fast-downward driver at {self.driver}"
        if self.binary:
            return f"downward binary at {self.binary}"
        return "no Fast Downward installation"


# --------------------------------------------------------------------------
#  Discovery
# --------------------------------------------------------------------------

def _repo_root() -> Path:
    # .../src/cai/planning/fast_downward.py -> repo root is 4 parents up
    return Path(__file__).resolve().parents[3]


def _candidate_dirs() -> List[Path]:
    dirs: List[Path] = []
    for env in ("CAI_FAST_DOWNWARD", "FAST_DOWNWARD"):
        val = os.getenv(env)
        if val:
            dirs.append(Path(val))
    dirs.append(_repo_root() / ".vendor" / "fast-downward")
    dirs.append(Path.home() / ".cache" / "cai" / "fast-downward")
    return dirs


def _resolve_from(path: Path) -> Optional[FastDownwardEngine]:
    """Given a file or directory, try to turn it into an engine."""
    if path.is_file():
        name = path.name
        if name.endswith(".py") or name == "fast-downward" or "fast-downward" in name:
            return FastDownwardEngine(driver=path)
        if name == "downward":
            return FastDownwardEngine(binary=path)
        # Unknown file; try treating it as a driver.
        return FastDownwardEngine(driver=path)
    if path.is_dir():
        driver = path / "fast-downward.py"
        if driver.is_file():
            return FastDownwardEngine(driver=driver)
        binary = path / "builds" / "release" / "bin" / "downward"
        if binary.is_file():
            return FastDownwardEngine(binary=binary)
        # Some builds drop the binary directly in the dir.
        binary = path / "downward"
        if binary.is_file():
            return FastDownwardEngine(binary=binary)
    return None


def discover_engine() -> FastDownwardEngine:
    """Locate Fast Downward, returning an engine (possibly unavailable)."""
    for cand in _candidate_dirs():
        engine = _resolve_from(cand)
        if engine and engine.available:
            return engine
    for exe in ("fast-downward.py", "fast-downward", "downward"):
        found = shutil.which(exe)
        if found:
            engine = _resolve_from(Path(found))
            if engine and engine.available:
                return engine
    return FastDownwardEngine()


# --------------------------------------------------------------------------
#  Running Fast Downward
# --------------------------------------------------------------------------

def _run_fast_downward(
    engine: FastDownwardEngine,
    domain_text: str,
    problem_text: str,
    *,
    timeout: int,
) -> Plan:
    if engine.driver is None:
        # We only support the python driver path for now; the raw binary needs
        # a pre-translated SAS+ file which the driver produces for us.
        raise PlannerError(
            "Fast Downward raw binary found but the fast-downward.py driver is "
            "required. Point $CAI_FAST_DOWNWARD at the driver script."
        )

    with tempfile.TemporaryDirectory(prefix="cai-fd-") as tmp:
        tmpd = Path(tmp)
        domain_file = tmpd / "domain.pddl"
        problem_file = tmpd / "problem.pddl"
        plan_file = tmpd / "sas_plan"
        sas_file = tmpd / "output.sas"
        domain_file.write_text(domain_text)
        problem_file.write_text(problem_text)

        cmd: List[str] = [
            "python3",
            str(engine.driver),
            "--plan-file",
            str(plan_file),
            "--sas-file",
            str(sas_file),
        ]
        if _DEFAULT_ALIAS:
            cmd += ["--alias", _DEFAULT_ALIAS]
        cmd += [str(domain_file), str(problem_file)]
        if not _DEFAULT_ALIAS:
            cmd += ["--search", _DEFAULT_SEARCH]

        try:
            proc = subprocess.run(
                cmd,
                cwd=tmpd,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise PlannerError(f"Fast Downward timed out after {timeout}s") from exc

        # FD exit codes: 0/12 == plan found (12 == "solved, anytime");
        # 11/12 search-found codes vary by version, so trust the plan file.
        if plan_file.exists():
            return parse_plan(plan_file.read_text(), engine="fast-downward")

        # No plan file: distinguish "unsolvable" from a real error.
        combined = (proc.stdout or "") + (proc.stderr or "")
        if "unsolvable" in combined.lower() or "no solution" in combined.lower():
            raise PlannerError("Fast Downward proved the goal unsolvable from this state")
        raise PlannerError(
            "Fast Downward produced no plan (exit "
            f"{proc.returncode}).\n{combined[-1500:]}"
        )


# --------------------------------------------------------------------------
#  Built-in fallback planner (used only when Fast Downward is absent)
# --------------------------------------------------------------------------

def _builtin_plan(
    domain_text: str,  # noqa: ARG001 — kept for signature symmetry
    initial_facts,
    goal_facts,
    *,
    max_depth: int = 64,
) -> Plan:
    """A minimal forward breadth-first STRIPS planner over the Python schema.

    This is *not* Fast Downward; it is a safety net so the orchestration loop
    remains usable (and unit-testable) when no FD build is present.  It uses the
    action schemas declared in :mod:`cai.planning.action_mapping`, which mirror
    the PDDL domain.
    """
    from collections import deque

    from cai.planning.action_mapping import ground_actions

    goal = frozenset(goal_facts)
    start = frozenset(initial_facts)
    if goal <= start:
        return Plan(steps=[], cost=0, engine="builtin")

    # BFS over states; each ground action maps state -> state.
    grounded = ground_actions(_objects_from_facts(start | goal))
    seen = {start}
    queue: deque = deque([(start, [])])
    while queue:
        state, path = queue.popleft()
        if len(path) >= max_depth:
            continue
        for ga in grounded:
            if ga.applicable(state):
                nxt = ga.apply(state)
                if nxt in seen:
                    continue
                new_path = path + [PlanStep(action=ga.action, args=ga.args)]
                if goal <= nxt:
                    return Plan(steps=new_path, cost=len(new_path), engine="builtin")
                seen.add(nxt)
                queue.append((nxt, new_path))
    raise PlannerError("Built-in planner found no plan to the goal")


def _objects_from_facts(facts) -> List[str]:
    objs = set()
    for f in facts:
        for a in f[1:]:
            objs.add(a)
    return sorted(objs)


# --------------------------------------------------------------------------
#  Public entry point
# --------------------------------------------------------------------------

def plan(
    domain_text: str,
    problem_text: str,
    *,
    initial_facts=None,
    goal_facts=None,
    engine: Optional[FastDownwardEngine] = None,
    require_fast_downward: Optional[bool] = None,
    timeout: int = 60,
) -> Plan:
    """Produce a plan for ``(domain_text, problem_text)``.

    Prefers Fast Downward.  ``initial_facts``/``goal_facts`` are only needed for
    the built-in fallback (Fast Downward reads the PDDL text directly).
    """
    if require_fast_downward is None:
        require_fast_downward = os.getenv("CAI_PLANNER_REQUIRE_FD", "").lower() in (
            "1",
            "true",
            "yes",
        )

    engine = engine or discover_engine()
    if engine.available:
        return _run_fast_downward(engine, domain_text, problem_text, timeout=timeout)

    if require_fast_downward:
        raise PlannerError(
            "Fast Downward is required but was not found. Install it with "
            "tools/install_fast_downward.sh or set $CAI_FAST_DOWNWARD to the "
            "fast-downward.py driver."
        )

    if initial_facts is None or goal_facts is None:
        raise PlannerError(
            "No Fast Downward installation found and no facts supplied for the "
            "built-in fallback planner."
        )
    return _builtin_plan(domain_text, initial_facts, goal_facts)
