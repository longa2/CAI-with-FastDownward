# Planner Orchestration with Fast Downward

CAI normally lets an **LLM orchestrator** decide what to do next — which
specialist to delegate to, which tool to run, when to move from recon to
exploitation. The planner-orchestration layer replaces that LLM "thinking" with
a **classical PDDL planner, [Fast Downward](https://www.fast-downward.org/)**.

With this integration the decision mechanism `D: S → A` (which action happens
in which state) is computed by search over an explicit, inspectable domain
model instead of being produced token-by-token by a language model. The LLM is
demoted to two narrow roles:

1. **executor** — carry out one grounded action the planner already chose; and
2. **sensor** — report, over a small fixed vocabulary, whether that action
   achieved its effect.

The *sequencing and strategy* are the planner's.

## Why a classical planner

| LLM orchestration | Fast Downward orchestration |
|---|---|
| Decisions are opaque and non-deterministic | Decisions come from an explicit domain + search; the plan is printable and reproducible |
| Ordering/precondition mistakes (exploit before recon) are common | Preconditions are enforced by the model — impossible orderings cannot be chosen |
| Hard to guarantee goal-directedness | Planner is provably goal-directed (or reports the goal unreachable) |
| Re-planning is ad hoc | Re-planning after each step is the core loop |

## Architecture

```
         ┌──────────────────────────────────────────────────────────┐
         │                PlannerOrchestrator (loop)                  │
         │                                                            │
 WorldState ──► build PDDL problem ──► Fast Downward ──► Plan         │
   (facts)           (problem.py)      (fast_downward)   (actions)    │
     ▲                                                     │          │
     │                                                     ▼          │
     │                                        take first action       │
     │                                                     │          │
     │                              action_mapping: action │          │
     │                              → specialist + task     ▼          │
     │                                        CaiAgentExecutor         │
     │                                     (Runner.run a specialist)   │
     │                                                     │          │
     └──────────── apply add-effects / mark blocked ◄──────┘          │
                         (sense)                                       │
         └──────────────────────────────────────────────────────────┘
```

* **Domain** — `src/cai/planning/domains/cyber_ops.pddl`. A typed STRIPS domain
  modelling an engagement against one or more `target` objects: recon →
  service/web enumeration → vulnerability analysis → exploit → foothold →
  privesc/loot → flag, plus reporting. Action costs let the planner prefer
  cheap reconnaissance before expensive exploitation.
* **State** — `WorldState` (`state.py`): the set of ground facts believed true
  (e.g. `(discovered t1)`, `(foothold t1)`).
* **Problem generation** — `problem.py` renders a fresh PDDL problem from the
  live state and the goal on every re-plan.
* **Engine** — `fast_downward.py` locates and drives Fast Downward. If no build
  is found it falls back to a small built-in forward-search planner so the loop
  still runs offline (set `CAI_PLANNER_REQUIRE_FD=1` to make a missing FD a hard
  error instead).
* **Mapping** — `action_mapping.py` binds each PDDL action to the CAI specialist
  that executes it (`redteam_agent`, `web_pentester_agent`, `bug_bounter_agent`,
  `one_tool_agent`, `reporting_agent`, …) and to the predicate that marks
  success. It also holds a Python mirror of the domain used by the fallback
  planner and for deterministic effect application; a test keeps it in sync with
  the `.pddl` file.
* **Loop** — `orchestrator.py` runs *sense → plan → act*, re-planning after each
  step so observed failures change the next decision.

## Installing Fast Downward

```bash
tools/install_fast_downward.sh
```

This clones and builds Fast Downward into `.vendor/fast-downward/` (git-ignored),
which CAI discovers automatically. Requirements: `git`, `python3`, `cmake`, and a
C++ compiler. You can also point CAI at an existing build:

```bash
export CAI_FAST_DOWNWARD=/path/to/fast-downward.py
```

Discovery order: `$CAI_FAST_DOWNWARD` / `$FAST_DOWNWARD` → `fast-downward.py`,
`fast-downward` or `downward` on `$PATH` → `.vendor/fast-downward` →
`~/.cache/cai/fast-downward`.

## Using it

### As an agent

In this fork the **Planner Orchestration Agent is the default entry agent**, so
just launching `cai` and giving it a goal already routes decisions through Fast
Downward (it hands the whole problem to the planner rather than planning in
prose). You can still select it explicitly, or switch back to the original
LLM-driven routing:

```bash
cai                                          # planner is the default
CAI_AGENT_TYPE=planner_orchestration_agent cai   # explicit
# inside the REPL:
/agent select planner_orchestration_agent

# revert to the original LLM-driven orchestration/routing:
CAI_AGENT_TYPE=orchestration_agent cai
CAI_AGENT_TYPE=selection_agent cai
```

### From the REPL directly

```
/plan status                               # show the detected FD engine
/plan 10.0.0.5 --goal flag                 # preview the plan (dry-run)
/plan 10.0.0.5 scanme.example --goal report --live
```

Objectives map to goal predicates:

| Objective | Goal predicate |
|---|---|
| `recon` / `enumerate` | `services-enumerated` |
| `web` | `web-mapped` |
| `vuln` / `assess` | `vuln-identified` |
| `exploit` | `exploit-ready` |
| `access` / `foothold` | `foothold` |
| `privesc` / `root` | `privileged` |
| `loot` / `exfil` | `loot-collected` |
| `flag` / `ctf` | `flag-captured` |
| `report` *(default)* | `reported` |

### Programmatically

```python
from cai.planning import PlannerOrchestrator, WorldState
from cai.planning.cai_executor import CaiAgentExecutor

state = WorldState()
t = state.add_target("10.0.0.5")
state.add("in-scope", t)

orch = PlannerOrchestrator(CaiAgentExecutor())   # real specialists
result = orch.run(state, objective="flag")
print(result.summary())
```

Use `DeterministicExecutor()` instead of `CaiAgentExecutor()` to preview the
planner's decisions without running any agents.

## How a step is decided and executed

1. The orchestrator renders the current state to a PDDL problem and calls Fast
   Downward, which returns an ordered plan such as:
   ```
   (discover-host t1) (scan-ports t1) (enumerate-services t1)
   (analyze-service-vulns t1) (develop-exploit t1) (gain-foothold t1)
   (escalate-privilege t1) (capture-flag t1)
   ```
2. It takes the **first** action, looks up its binding, and runs that
   specialist on a single-step task ("perform host discovery against t1 …").
3. On success it applies the action's add-effects to the state; on an explicit
   failure it marks the grounded action *blocked* and re-plans, so the planner
   routes around dead ends (e.g. picking the web path when the service path
   yields no vulnerability). If the only remaining plan repeats a blocked
   action, the operation stops and reports the partial progress achieved.

## Extending the model

* **New capabilities** — add a `(:action …)` to `cyber_ops.pddl`, mirror it in
  `ACTION_SCHEMAS`, and add an `ActionBinding` for it in `ACTION_BINDINGS`. The
  consistency test (`test_python_schema_matches_pddl_actions`) will remind you
  if the two drift.
* **New objectives** — add an entry to `GOAL_PREDICATES`.
* **Richer sensing** — subclass `CaiAgentExecutor` and override `_sense` to
  classify specialist output into achieved/failed effects (e.g. an explicit
  yes/no turn) instead of the conservative keyword heuristic.
* **Different search** — set `CAI_FD_SEARCH` (e.g. `"astar(lmcut())"` for
  optimal plans) or `CAI_FD_ALIAS` (e.g. `lama-first`).

## Relevant environment variables

| Variable | Purpose |
|---|---|
| `CAI_FAST_DOWNWARD` / `FAST_DOWNWARD` | Path to the `fast-downward.py` driver (or a build dir) |
| `CAI_PLANNER_REQUIRE_FD` | `1` to error instead of using the built-in fallback |
| `CAI_FD_SEARCH` | Fast Downward search string (default `lazy_greedy([ff()])`) |
| `CAI_FD_ALIAS` | Fast Downward driver alias (overrides the search string) |
| `CAI_PLANNER_WORKER_MAX_TURNS` | Max turns per specialist per step (default 15) |
| `CAI_PLANNER_WORKER_MAX_OUTPUT` | Truncation cap for specialist output |
