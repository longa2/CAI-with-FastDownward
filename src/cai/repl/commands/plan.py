"""`/plan` command — run CAI's Fast Downward planner orchestration directly.

Lets an operator drive the planner-based orchestration layer from the REPL
without going through an LLM agent at all: Fast Downward decides the sequence of
actions and (unless ``--dry-run``) each action is executed by its bound
specialist.

Usage:
    /plan <target> [more targets ...] [--goal <objective>] [--live]
    /plan status

Examples:
    /plan 10.0.0.5 --goal flag              # preview the plan (dry-run)
    /plan 10.0.0.5 scanme.example --goal report --live
    /plan status                            # show the detected FD engine
"""

from __future__ import annotations

from typing import List, Optional

from rich.console import Console
from rich.markdown import Markdown

from cai.repl.commands.base import Command, register_command

console = Console()

_OBJECTIVES = (
    "recon", "web", "vuln", "exploit", "access",
    "privesc", "loot", "flag", "report",
)


class PlanCommand(Command):
    """Drive the Fast Downward planner-orchestration layer from the REPL."""

    def __init__(self) -> None:
        super().__init__(
            name="/plan",
            description="Run the Fast Downward planner orchestration (FD decides the steps)",
            aliases=["/planner"],
        )
        self.add_subcommand("status", "Show the detected Fast Downward engine", self.handle_status)

    # -- subcommands -------------------------------------------------------

    def handle_status(self, args: Optional[List[str]] = None) -> bool:  # noqa: ARG002
        from cai.planning import fast_downward

        engine = fast_downward.discover_engine()
        if engine.available:
            console.print(f"[green]Fast Downward found:[/green] {engine.describe()}")
        else:
            console.print(
                "[yellow]No Fast Downward installation found.[/yellow]\n"
                "Install it with tools/install_fast_downward.sh or set "
                "$CAI_FAST_DOWNWARD to the fast-downward.py driver.\n"
                "The built-in fallback planner will be used in the meantime."
            )
        return True

    def handle(self, args: Optional[List[str]] = None) -> bool:
        args = args or []
        if args and args[0] == "status":
            return self.handle_status(args[1:])

        objective = "report"
        dry_run = True
        targets: List[str] = []

        i = 0
        while i < len(args):
            tok = args[i]
            if tok in ("--goal", "-g", "--objective"):
                i += 1
                if i < len(args):
                    objective = args[i].lower()
            elif tok == "--live":
                dry_run = False
            elif tok in ("--dry-run", "--preview"):
                dry_run = True
            else:
                targets.append(tok)
            i += 1

        if not targets:
            console.print(
                "[red]Usage:[/red] /plan <target> [targets...] "
                "[--goal <objective>] [--live]\n"
                f"Objectives: {', '.join(_OBJECTIVES)}"
            )
            return True

        if objective not in _OBJECTIVES:
            console.print(
                f"[yellow]Unknown objective '{objective}', using 'report'.[/yellow] "
                f"Valid: {', '.join(_OBJECTIVES)}"
            )
            objective = "report"

        mode = "dry-run (preview)" if dry_run else "LIVE (specialists will execute)"
        console.print(
            f"[cyan]Planning[/cyan] objective=[bold]{objective}[/bold] "
            f"targets=[bold]{', '.join(targets)}[/bold] mode=[bold]{mode}[/bold]"
        )

        from cai.tools.misc.planner_operation import _run_operation

        try:
            report = _run_operation(" ".join(targets), objective, dry_run)
        except Exception as exc:  # pylint: disable=broad-except
            console.print(f"[red]Planner error:[/red] {type(exc).__name__}: {exc}")
            return True

        console.print(Markdown(report))
        return True


register_command(PlanCommand())
