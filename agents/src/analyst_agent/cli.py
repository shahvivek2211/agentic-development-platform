"""Command line interface:  analyst-agent --help"""

from __future__ import annotations

import logging
import time

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.table import Table

from analyst_agent.config import get_ana_settings
from analyst_agent.models import RequestStatus

app = typer.Typer(add_completion=False, help="analyst-agent, the analyst agent: requests -> reviewed plans -> tickets -> coding-agent.")
terms_app = typer.Typer(add_completion=False, help="Glossary terms analyst-agent proposed: list, approve, reject.")
app.add_typer(terms_app, name="terms")
lessons_app = typer.Typer(add_completion=False, help="Rules analyst-agent proposes from reviewer feedback: run, list, approve, reject, retire.")
app.add_typer(lessons_app, name="lessons")
console = Console()


def _agent():
    from analyst_agent.agent import AnalystAgent

    s = get_ana_settings()
    logging.basicConfig(level=s.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return AnalystAgent(s)


@app.command()
def run(dry_run: bool = typer.Option(False, "--dry-run", help="Plan and draft locally; deliver no hand-offs.")):
    """One pass: build plans and draft plans + tickets for the requests sent to analyst-agent. Creates no tickets."""
    if dry_run:
        get_ana_settings().dry_run = True
    r = _agent().run_once()
    console.print(
        f"Planned {r.planned} · drafted {r.drafted} · waiting {r.waiting} · "
        f"answered {r.answered} · errors {len(r.errors)}"
    )
    for e in r.errors:
        console.print(f"[red]  {e}[/red]")


@app.command()
def watch():
    """Run every ANA_POLL_INTERVAL_MINUTES."""
    agent = _agent()
    while True:
        agent.run_once()
        time.sleep(get_ana_settings().ana_poll_interval_minutes * 60)


@app.command("log")
def log_ask(
    title: str = typer.Argument(..., help="Short title of the ask"),
    text: str = typer.Option(..., "--text", "-t", help="What was asked, in as much detail as you have"),
    requester: str = typer.Option("", "--requester", "-r"),
    email: str = typer.Option("", "--email", "-e", help="Requester email (shown on the request)"),
    rtype: str = typer.Option("", "--type", help="feature | change | bug (blank = analyst-agent classifies it)"),
):
    """Log an ask directly (normally requests come from Agentic Development Platform > Triage)."""
    r = _agent().log_request(title, text, requester, email, request_type=rtype)
    console.print(f"[green]Logged {r.id}[/green]. It is planned on the next `analyst-agent run`.")


@app.command()
def reference(
    app_name: str = typer.Argument(..., metavar="APP", help="Internal app name (on ANA_ALLOWED_APPS) or an external app's https:// link"),
    text: str = typer.Option(..., "--text", "-t", help="What should be built like it"),
    requester: str = typer.Option("", "--requester", "-r"),
    email: str = typer.Option("", "--email", "-e"),
):
    """Log a reference ask: "build like app X"."""
    r = _agent().log_request(f"Build like {app_name}", text, requester, email, reference_app=app_name)
    console.print(f"[green]Logged {r.id}[/green] (reference: {app_name}).")


@app.command("reference-apps")
def reference_apps_cmd():
    """Internal apps a reference ask can point at (ANA_ALLOWED_APPS) and whether each one's clone is in place."""
    from analyst_agent.tools import reference_apps

    s = get_ana_settings()
    apps = reference_apps(s)
    if not apps:
        console.print("No internal apps yet: set ANA_REFERENCE_CLONES_DIR and ANA_ALLOWED_APPS "
                      "(or Agentic Development Platform > Settings > analyst-agent).")
    root = s.ana_reference_clones_dir
    for a in apps:
        if a["cloned"]:
            console.print(f"{a['name']}: [green]clone found[/green] at {root / a['folder']}")
        else:
            where = f"in {root}" if root else "(ANA_REFERENCE_CLONES_DIR not set)"
            console.print(f"{a['name']}: [yellow]no clone[/yellow] {where} (folder name may differ in case, spaces, '-' or '_')")


@app.command("list")
def list_requests(all: bool = typer.Option(False, "--all", help="Include finished requests")):
    """List requests (default: the ones that need you or are in progress)."""
    done = {RequestStatus.TICKETS_CREATED, RequestStatus.ANSWERED, RequestStatus.REJECTED}
    t = Table("ID", "Status", "Type", "Source", "Requester", "Title", "Rev")
    for r in _agent().store.list_requests():
        if all or r.status not in done:
            t.add_row(r.id, r.status.value, r.request_type, r.source, r.requester, r.title[:60], str(r.revision))
    console.print(t)


@app.command()
def show(request_id: str):
    """Show a request with its plan and proposed tickets (this is what you review)."""
    agent = _agent()
    r = agent.store.get_request(request_id)
    if not r:
        raise typer.Exit(f"No request {request_id}")
    console.print(Markdown(agent.render(r)))


@app.command()
def approve(request_id: str, yes: bool = typer.Option(False, "--yes", "-y"),
            only: str = typer.Option("", "--only", help="Create only these tickets, by number in `analyst-agent show`, e.g. 2 or 1,3"),
            links: str = typer.Option("", "--links", help="Make these suggested links: ticket.link numbers, e.g. 1.1,2.1 (none by default)"),
            edits: str = typer.Option("", "--edits", help="Add the proposed text to these tickets, by number, e.g. 1 or 1,2 (none by default)")):
    """Approve the plan: CREATE the tickets (duplicate check, create or link) and hand off to coding-agent."""
    agent = _agent()
    show(request_id)
    if not yes and not typer.confirm("Create these tickets?"):
        raise typer.Abort()
    picks = [int(x) - 1 for x in only.replace(" ", "").split(",") if x] if only else None
    link_keys = [x for x in links.replace(" ", "").split(",") if x] or None
    edit_picks = [int(x) - 1 for x in edits.replace(" ", "").split(",") if x] or None
    link_keys = [f"{int(a) - 1}.{int(b) - 1}" for a, b in (k.split(".") for k in link_keys)] if link_keys else None
    r = agent.approve(request_id, tickets=picks, links=link_keys, edits=edit_picks)
    for t in r.tickets:
        console.print(f"[green]{t['action']}[/green] #{t['id']} {t['title']} {t.get('url', '')}")


@app.command()
def changes(request_id: str, comments: str = typer.Argument(..., help="What to change")):
    """Request changes: analyst-agent rebuilds the plan with your comments on the next run."""
    _agent().request_changes(request_id, comments)
    console.print(f"[yellow]Changes requested on {request_id}.[/yellow]")


@app.command()
def reject(request_id: str, reason: str = typer.Argument("")):
    """Reject a request (nothing is created)."""
    _agent().reject(request_id, reason)
    console.print(f"[yellow]{request_id} rejected.[/yellow]")


@app.command()
def answer(request_id: str, texts: list[str] = typer.Argument(..., help="One answer per question, in order; '' = use the agent's assumption")):
    """Answer analyst-agent's questions (same as answering them in Agentic Development Platform); planning resumes on the next run."""
    _agent().record_answer(request_id, answers=texts)
    console.print(f"[green]Answer recorded for {request_id}.[/green]")


@app.command()
def repro(
    request_id: str,
    reproduced: bool = typer.Option(..., "--reproduced/--not-reproduced"),
    notes: str = typer.Option("", "--notes", "-n"),
    evidence: str = typer.Option("", "--evidence", help="Link to logs, video, test run"),
):
    """Record the bug reproduction result (stand-in for testing-agent until she exists)."""
    r = _agent().record_repro(request_id, reproduced, notes, evidence)
    console.print(f"{request_id}: {r.status.value}")


@app.command()
def retry(request_id: str):
    """Send a failed / not-reproduced request back to planning."""
    _agent().retry(request_id)
    console.print(f"{request_id} queued for planning.")


@app.command()
def handoffs(target: str = typer.Option("", "--target", help="tess | cora")):
    """List hand-offs (testing-agent / coding-agent)."""
    t = Table("ID", "Request", "Target", "Kind", "Status", "Detail")
    for h in _agent().store.list_handoffs(target or None):
        t.add_row(h.id, h.request_id, h.target, h.kind, h.status, h.detail[:70])
    console.print(t)


@terms_app.command("list")
def terms_list(status: str = typer.Option("pending", "--status", help="pending | approved | rejected | all")):
    """List glossary proposals."""
    t = Table("ID", "Term", "Meaning", "Where", "Evidence", "Request", "Status")
    for g in _agent().store.list_terms(None if status == "all" else status):
        t.add_row(g.id, g.term, g.meaning or "[yellow](unknown)[/yellow]", g.where, g.evidence[:60], g.request_id, g.status)
    console.print(t)


@terms_app.command("approve")
def terms_approve(
    term_id: str,
    meaning: str = typer.Option(None, "--meaning", "-m", help="Set or correct the meaning"),
    where: str = typer.Option(None, "--where", "-w", help="Set or correct where it lives in Product"),
):
    """Approve a proposed term: it is added to prompts/analyst-agent/knowledge/glossary.md."""
    g = _agent().approve_term(term_id, meaning, where)
    console.print(f"[green]Approved[/green] {g.term}: {g.meaning} ({g.note})")


@terms_app.command("reject")
def terms_reject(term_id: str, reason: str = typer.Argument("")):
    """Reject a proposed term."""
    g = _agent().reject_term(term_id, reason)
    console.print(f"[yellow]Rejected[/yellow] {g.term}")


@lessons_app.command("run")
def lessons_run():
    """Run the weekly review now: read the reviewer feedback since the last review and record proposals."""
    out = _agent().learn_from_reviews()
    console.print(out["note"])
    for x in out["proposals"]:
        console.print(f"  {x['id']}: {x['text']}")


@lessons_app.command("list")
def lessons_list(status: str = typer.Option("pending", "--status", help="pending | approved | rejected | retired | all")):
    """List proposed rules."""
    t = Table("ID", "Rule", "Requests", "Replaces", "Status")
    for x in _agent().store.list_lessons(None if status == "all" else status):
        if x.target == "rule":
            t.add_row(x.id, x.text, ", ".join(x.request_ids), x.replaces, x.status)
    console.print(t)


@lessons_app.command("approve")
def lessons_approve(lesson_id: str, text: str = typer.Option(None, "--text", "-t", help="Edit the wording")):
    """Approve a rule: it is added to prompts/analyst-agent/knowledge/learned_rules.md."""
    x = _agent().approve_lesson(lesson_id, text)
    console.print(f"[green]Approved[/green] {x.text} ({x.note})")


@lessons_app.command("reject")
def lessons_reject(lesson_id: str, reason: str = typer.Argument("")):
    """Reject a proposed rule."""
    _agent().reject_lesson(lesson_id, reason)
    console.print(f"[yellow]Rejected[/yellow] {lesson_id}")


@lessons_app.command("retire")
def lessons_retire(lesson_id: str, reason: str = typer.Argument("")):
    """Take an approved rule out of use."""
    _agent().retire_lesson(lesson_id, reason)
    console.print(f"[yellow]Retired[/yellow] {lesson_id}")


@app.command()
def serve(host: str = "0.0.0.0", port: int = 8001):
    """Run analyst-agent's HTTP API (+ background runs)."""
    import uvicorn

    uvicorn.run("analyst_agent.api:app", host=host, port=port)


if __name__ == "__main__":
    app()
