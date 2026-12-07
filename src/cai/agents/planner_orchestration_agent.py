"""Planner Orchestration Agent — Fast Downward as the decision layer.

This is the planner-driven counterpart to :mod:`cai.agents.orchestration_agent`
(which lets an LLM orchestrator reason about delegation).  Here the orchestrator
is a **classical PDDL planner** (Fast Downward): the agent's only job is to call
``plan_and_execute_operation``, which builds a symbolic state, asks the planner
for a plan toward the objective, and executes that plan through CAI
specialists.  The LLM does not decide the sequence of actions — the planner
does.

Select it with ``/agent select planner_orchestration_agent`` or by setting
``CAI_AGENT_TYPE=planner_orchestration_agent``.
"""

from __future__ import annotations

from dotenv import load_dotenv
from openai import AsyncOpenAI

from cai.agents.guardrails import get_security_guardrails
from cai.config import get_config
from cai.sdk.agents import Agent, OpenAIChatCompletionsModel
from cai.tools.misc.planner_operation import plan_and_execute_operation
from cai.util import create_system_prompt_renderer, load_prompt_template

load_dotenv()
_cfg = get_config()

_system_prompt = load_prompt_template("prompts/system_planner_orchestration_agent.md")

_input_guardrails, _output_guardrails = get_security_guardrails()

planner_orchestration_agent = Agent(
    name="Planner Orchestration Agent",
    description=(
        "Fast Downward (PDDL classical planner) as CAI's orchestration layer: the "
        "planner decides the ordered sequence of actions toward the objective and "
        "each action is executed by the bound specialist agent."
    ),
    instructions=create_system_prompt_renderer(
        _system_prompt,
        cyber_micro_profile_key="selection",
    ),
    tools=[plan_and_execute_operation],
    handoffs=[],
    input_guardrails=_input_guardrails,
    output_guardrails=_output_guardrails,
    # The output of the planner tool IS the final output: this keeps Fast
    # Downward as the sole decision-maker and stops the LLM from re-reasoning
    # about the sequence after the plan has executed.
    tool_use_behavior="stop_on_first_tool",
    reset_tool_choice=True,
    model=OpenAIChatCompletionsModel(
        model=_cfg.model,
        openai_client=AsyncOpenAI(),
        agent_name="Planner Orchestration Agent",
        agent_type="planner_orchestration_agent",
    ),
)


def transfer_to_planner_orchestration_agent(**kwargs):  # pylint: disable=W0613
    """Hand control to the planner orchestration agent."""
    return planner_orchestration_agent
