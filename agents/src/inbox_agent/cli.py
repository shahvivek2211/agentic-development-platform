"""Command line interface:  inbox-agent --help"""

from __future__ import annotations

import logging
import time

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from inbox_agent.config import get_settings
from inbox_agent.models import DraftStatus

app = typer.Typer(
    add_completion=False,
    help=("inbox-agent: reads email and Teams, sorts it for Agentic Development Platform, "
          "drafts replies only when asked, sends only with your approval."),
)
console = Console()


def _agent():
    from inbox_agent.agent import InboxAgent

    s = get_settings()
    logging.basicConfig(level=s.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return InboxAgent(s)


@app.command()
def login():
    """Sign in to Microsoft (device code): ONE sign-in for mail, Teams, meetings and Excel. Run it again after
    turning on a new source."""
    from inbox_agent.sources.outlook import OutlookClient

    user = OutlookClient(get_settings()).login_interactive()
    console.print(f"[green]Signed in as {user}[/green]")


@app.command()
def run(dry_run: bool = typer.Option(False, "--dry-run", help="Sort and print only: store and push nothing.")):
    """Read every source once, sort each item and push it to Agentic Development Platform. Drafts nothing."""
    if dry_run:
        get_settings().dry_run = True
    r = _agent().run_once()
    console.print(
        f"Read {r.fetched} · requests {r.requests} · messages {r.messages} · ignored {r.ignored} · blocked {r.blocked} · "
        f"pushed {r.pushed} · errors {len(r.errors)}"
    )
    for e in r.errors:
        console.print(f"[red]  {e}[/red]")


@app.command()
def watch():
    """Poll continuously every POLL_INTERVAL_MINUTES."""
    agent = _agent()
    interval = get_settings().poll_interval_minutes * 60
    while True:
        agent.run_once()
        time.sleep(interval)


@app.command()
def items(unpushed: bool = typer.Option(False, "--unpushed", help="Only items Agentic Development Platform has not received")):
    """List what inbox-agent read and sorted."""
    t = Table("ID", "Source", "Category", "Type", "From", "Title", "Factory ID")
    for i in _agent().store.list_items(unpushed_only=unpushed):
        pushed = i.factory_id or "[yellow]not pushed[/yellow]"
        t.add_row(i.id, i.source, i.category, i.suggested_type, i.sender_name or i.sender_email, i.title[:60], pushed)
    console.print(t)


@app.command()
def push():
    """Push items Agentic Development Platform has not received yet."""
    r = _agent().push_pending()
    console.print(f"Pushed {r.pushed} · errors {len(r.errors)}")
    for e in r.errors:
        console.print(f"[red]  {e}[/red]")


@app.command()
def draft(
    item_id: str,
    instructions: str = typer.Option("", "--instructions", "-i", help="What the reply should say"),
):
    """Draft a reply to an email item (same as 'Draft reply' in Agentic Development Platform). Never sends."""
    d = _agent().draft_reply(item_id, instructions, "CLI")
    console.print(f"[green]Draft {d.id} created[/green]. Review it, then: inbox-agent approve {d.id}")


@app.command()
def pending(all: bool = typer.Option(False, "--all", help="Show every status, not just pending.")):
    """List drafts awaiting approval."""
    drafts = _agent().store.list_drafts(None if all else DraftStatus.PENDING)
    t = Table("ID", "Source", "Account", "From", "Subject", "Priority", "Status")
    for d in drafts:
        t.add_row(d.id, d.source, d.account, d.original_from, d.original_subject, d.priority, d.status.value)
    console.print(t)


@app.command()
def show(draft_id: str):
    """Show a draft in full."""
    d = _agent().store.get_draft(draft_id)
    if not d:
        raise typer.Exit(f"No draft {draft_id}")
    console.print(
        Panel(
            f"[b]To:[/b] {d.to}\n[b]Subject:[/b] {d.subject}\n[b]Why:[/b] {d.reason}\n\n{d.body}",
            title=f"{d.id} · {d.source} · {d.status.value}",
        )
    )


@app.command()
def approve(draft_id: str, yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation.")):
    """Approve and SEND a draft."""
    agent = _agent()
    d = agent.store.get_draft(draft_id)
    if not d:
        raise typer.Exit(f"No draft {draft_id}")
    show(draft_id)
    if d.source == "outlook":
        console.print("[yellow]Note: the version currently in your Outlook Drafts folder is what gets sent.[/yellow]")
    if not yes and not typer.confirm(f"Send this email to {d.to}?"):
        raise typer.Abort()
    d = agent.approve(draft_id)
    console.print(f"[green]{d.status.value}[/green] {d.error}")


@app.command()
def reject(draft_id: str):
    """Reject a draft (deletes the Outlook draft)."""
    d = _agent().reject(draft_id)
    console.print(f"[yellow]{d.status.value}[/yellow]")


@app.command()
def serve(host: str = "0.0.0.0", port: int = 8000):
    """Run the HTTP API (+ background reading). This is what runs on Azure."""
    import uvicorn

    uvicorn.run("inbox_agent.api:app", host=host, port=port)


if __name__ == "__main__":
    app()
