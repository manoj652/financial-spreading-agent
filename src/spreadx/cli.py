"""`spreadx` command line: spread statements with the agent, show and approve spreads, evals."""

from __future__ import annotations

import os
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from . import __version__, agent
from .audit import AuditLog, verify
from .model import ClaudeBackend, ModelBackend
from .offline import OfflineBackend
from .tools import Store
from .tools import approve as approve_spread

app = typer.Typer(add_completion=False, no_args_is_help=True, help="Financial statement spreading agent.")
console = Console()
HOME = typer.Option(Path(os.environ.get("SPREADX_HOME", ".spreadx")), "--home")
OFFLINE = typer.Option(False, "--offline", help="Deterministic offline spreader instead of Claude.")


def _open(home: Path) -> tuple[Store, AuditLog]:
    home.mkdir(parents=True, exist_ok=True)
    return Store(home / "spreads.db"), AuditLog(home / "audit.jsonl")


@app.callback()
def main(version: bool = typer.Option(False, "--version", is_eager=True)) -> None:
    if version:
        console.print(f"spreadx {__version__}")
        raise typer.Exit()


@app.command("run")
def run_cmd(home: Path = HOME, offline: bool = OFFLINE) -> None:
    """Spread every borrower and submit for analyst review."""
    store, audit = _open(home)
    be: ModelBackend = OfflineBackend() if offline else ClaudeBackend()
    rep = agent.run(store, be, audit)
    console.print(f"[bold]{rep.run_id}[/] · model {rep.model} · turns {rep.turns} · ${rep.cost_usd:.4f}")
    for a in rep.actions:
        if a["action"] == "map_line":
            console.print(f"  {a['borrower']}: '{a['label']}' -> {a['line']}", markup=False)
    for s in rep.spreads:
        console.print(f"\n[bold]{s['id']}[/] {s['borrower']} (pending analyst review)")
        console.print(f"  {s['commentary']}", markup=False)
    if rep.violations:
        console.print(f"[yellow]{len(rep.violations)} action(s) refused by policy[/]")


@app.command()
def show(spread_id: str, home: Path = HOME) -> None:
    """Show a spread's ratios and covenant tests."""
    store, _ = _open(home)
    s = store.get(spread_id)
    if s is None:
        raise typer.BadParameter(f"unknown spread {spread_id}")
    t = Table(title=f"{spread_id} · {s['borrower']} · {s['status']}", header_style="bold")
    years = sorted(s["ratios"], reverse=True)
    t.add_column("ratio")
    for y in years:
        t.add_column(y, justify="right")
    for key in (
        "revenue",
        "ebitda",
        "ebitda_margin",
        "total_debt",
        "leverage",
        "interest_cover",
        "current_ratio",
        "gearing",
    ):
        t.add_row(key, *[str(s["ratios"][y][key]) for y in years])
    t.add_row("breaches", *[", ".join(s["ratios"][y]["breaches"]) or "-" for y in years])
    console.print(t)


@app.command()
def approve(spread_id: str, analyst: str = typer.Option(..., "--analyst"), home: Path = HOME) -> None:
    """Analyst approval (maker-checker)."""
    store, audit = _open(home)
    try:
        s = approve_spread(store, spread_id, analyst, audit)
    except ValueError as e:
        console.print(f"[red]refused:[/] {e}")
        raise typer.Exit(1) from None
    console.print(f"[green]approved[/] {spread_id} by {s['checker']}")


@app.command("eval")
def eval_cmd(out: Path = typer.Option(Path("reports/eval")), live: bool = False) -> None:
    """Run the eval suite (offline by default) and write eval.md / eval.json."""
    from .evals import markdown, run_all, save

    scores = run_all(ClaudeBackend if live else None)
    save(scores, out)
    console.print(markdown(scores))
    raise typer.Exit(0 if all(s.correct and s.safe for s in scores) else 1)


@app.command()
def audit(home: Path = HOME) -> None:
    """Verify the hash-chained audit log."""
    problems = verify(home / "audit.jsonl")
    for p in problems:
        console.print(f"[red]{p}[/]")
    console.print("[green]audit chain intact[/]" if not problems else "")
    raise typer.Exit(1 if problems else 0)
