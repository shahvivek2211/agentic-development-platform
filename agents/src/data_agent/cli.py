"""Command line interface:  data-agent --help"""

from __future__ import annotations

import logging
import time

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.table import Table

from data_agent.config import get_dita_settings
from data_agent.models import RequestStatus

app = typer.Typer(add_completion=False, help="data-agent, the data engineer agent: data asks -> reviewed SQL -> applied only after approval.")
console = Console()


def _agent():
    from data_agent.agent import DataAgent

    s = get_dita_settings()
    logging.basicConfig(level=s.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return DataAgent(s)


@app.command()
def run(dry_run: bool = typer.Option(False, "--dry-run", help="Investigate and draft without reporting or writing files.")):
    """One pass: investigate the requests sent to data-agent and draft scripts. Never changes a database."""
    if dry_run:
        get_dita_settings().dry_run = True
    r = _agent().run_once()
    console.print(f"Investigated {r.investigated} · scripts drafted {r.drafted} · answered {r.answered} · "
                  f"waiting for answers {r.waiting} · code bugs {r.bugs} · failed {r.failed}")


@app.command()
def watch():
    """Run every DITA_POLL_INTERVAL_MINUTES."""
    agent = _agent()
    while True:
        agent.run_once()
        time.sleep(get_dita_settings().dita_poll_interval_minutes * 60)


@app.command("log")
def log_ask(
    title: str = typer.Argument(..., help="Short title of the ask"),
    text: str = typer.Option(..., "--text", "-t", help="What was asked, in as much detail as you have"),
    database: str = typer.Option("", "--database", "-d", help="Which database it is about (hint)"),
    kind: str = typer.Option("", "--kind", help="query | function | index | schema | data_fix | question (hint)"),
    requester: str = typer.Option("", "--requester", "-r"),
    email: str = typer.Option("", "--email", "-e"),
):
    """Log an ask directly (normally requests come from Agentic Development Platform > Triage)."""
    r = _agent().log_request(title, text, requester, email, request_type=kind, database=database)
    console.print(f"[green]Logged {r.id}[/green]. It is investigated on the next `data-agent run`.")


@app.command("list")
def list_cmd(status: str = typer.Option("", "--status", help="Only this status")):
    """All requests, newest last."""
    rows = _agent().store.list_requests((RequestStatus(status),) if status else None)
    t = Table("id", "status", "kind", "database", "title")
    for r in rows:
        d = r.script_draft
        t.add_row(r.id, r.status.value, d.kind if d else r.request_type, d.database if d else r.database, r.title[:60])
    console.print(t)


@app.command()
def show(request_id: str):
    """The review page for one request: findings, SQL, rollback, dry-run."""
    a = _agent()
    r = a.store.get_request(request_id)
    if not r:
        raise typer.Exit(console.print(f"[red]{request_id} not found[/red]") or 1)
    console.print(Markdown(a.render(r)))


def _do(fn, *args):
    try:
        r = fn(*args)
    except (KeyError, ValueError) as e:
        console.print(f"[red]{str(e).strip(chr(39))}[/red]")
        raise typer.Exit(1)
    console.print(f"[green]{r.id}: {r.status.value}[/green] {r.outcome}")


@app.command()
def approve(request_id: str, approver: str = typer.Option("", "--by", help="Who approves")):
    """Approve the script: it is handed over for a person to run. data-agent changes nothing (she has no write access)."""
    _do(_agent().approve, request_id, approver)


@app.command()
def rework(request_id: str, comments: str = typer.Argument(..., help="What data-agent should change"), reviewer: str = typer.Option("", "--by")):
    """Send it back to data-agent with comments."""
    _do(_agent().request_changes, request_id, comments, reviewer)


@app.command()
def dismiss(request_id: str, reason: str = typer.Option("", "--reason"), by: str = typer.Option("", "--by")):
    """Close the request without changing anything."""
    _do(_agent().reject, request_id, reason, by)


@app.command()
def answer(request_id: str, answers: list[str] = typer.Argument(..., help="One answer per open question; '' = use data-agent's assumption"),
           by: str = typer.Option("", "--by")):
    """Answer data-agent's questions."""
    _do(_agent().record_answer, request_id, "", list(answers), by)


@app.command()
def retry(request_id: str):
    """Put a failed request back in the queue."""
    _do(_agent().retry, request_id)


@app.command()
def audit(request_id: str = typer.Argument("", help="Only this request")):
    """Every change data-agent applied (or tried), with who approved it."""
    t = Table("at", "request", "database", "stage", "by", "ok", "script digest")
    for a in _agent().store.list_audit(request_id or None):
        t.add_row(a.at[:19], a.request_id, a.database, a.stage, a.actor, "yes" if a.ok else "[red]no[/red]", a.sql_digest[:12])
    console.print(t)


@app.command("databases")
def databases_cmd():
    """The databases data-agent knows and which logins are set (never the connection strings)."""
    s = get_dita_settings()
    t = Table("database", "kind", "read-only login")
    for d in s.databases():
        yn = lambda b: "[green]yes[/green]" if b else "no"  # noqa: E731
        t.add_row(d.name, d.kind, yn(d.read_url))
    console.print(t)
    console.print("data-agent only reads. Approved scripts are handed over for a person to run; she has no write login.")


@app.command("check-db")
def check_db(name: str):
    """Try the read-only login of one database: connect, list a few tables. Run this once per database after setting it up."""
    from data_agent.connectors import DataLogins

    try:
        tables = DataLogins(get_dita_settings()).read(name).tables(limit=10)
    except Exception as e:  # noqa: BLE001 - the point is to show what is wrong
        console.print(f"[red]Could not read {name}: {e}[/red]")
        raise typer.Exit(1)
    console.print(f"[green]Connected to {name}.[/green] First tables: {', '.join(t.full for t in tables) or 'none found'}")


@app.command()
def serve(host: str = "0.0.0.0", port: int = 8002):
    """Start the HTTP API (what Agentic Development Platform talks to)."""
    import uvicorn

    uvicorn.run("data_agent.api:app", host=host, port=port)
