"""analyst-agent's HTTP API (`analyst-agent serve`, port 8001 by default).

All endpoints except /health require header `X-API-Key: <ANA_API_KEY or API_KEY>`.
Requests reach analyst-agent only through POST /requests, called by Agentic Development Platform after a human triaged them.
testing-agent and coding-agent use /handoffs and /requests/{id}/repro until they get direct integrations.
"""

from __future__ import annotations

import logging
import secrets
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from pydantic import BaseModel

from analyst_agent.agent import AnalystAgent
from analyst_agent.attachments import MAX_BYTES, MAX_FILES, AttachmentError
from analyst_agent.config import get_ana_settings
from analyst_agent.runtime_config import ana_config
from analyst_agent.tools import reference_apps
from inbox_agent.runs import ActivityLog, RunCoordinator

log = logging.getLogger(__name__)
_state: dict = {}


def agent() -> AnalystAgent:
    return _state["agent"]


# What analyst-agent is doing, step by step (Thinking, Reading X, Creating ticket…). One log for the whole process, so it
# survives the agent being rebuilt after a settings change. Agentic Development Platform reads it through GET /run and GET /activity.
activity = ActivityLog()


def _run() -> None:
    a = agent()  # looked up on every run, so a settings change swaps the agent in place
    a.on_progress = runs.set_current  # Agentic Development Platform shows which request analyst-agent is planning
    a.activity = activity
    a.run_once()


# One run at a time, shared by the scheduler and POST /run. Run now during a run queues one more run
# right after it (see inbox_agent.runs), so a request sent meanwhile never waits for the next poll.
runs = RunCoordinator("ana", _run)


def _tick() -> None:
    runs.tick()


def start_run() -> dict:
    """Start a run in the background and answer at once (or queue one if a run is going). A run calls the LLM
    several times and can take minutes, far longer than Agentic Development Platform waits for an answer (10 s)."""
    return runs.request()


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_ana_settings()
    logging.basicConfig(level=s.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    _state["agent"] = AnalystAgent(s)
    _state["agent"].activity = activity
    scheduler = None
    if s.scheduler_enabled:
        from apscheduler.schedulers.background import BackgroundScheduler

        scheduler = BackgroundScheduler()
        scheduler.add_job(_tick, "interval", id="poll", minutes=s.ana_poll_interval_minutes, max_instances=1, coalesce=True)
        scheduler.start()
        _state["scheduler"] = scheduler
    yield
    if scheduler:
        scheduler.shutdown(wait=False)
        _state.pop("scheduler", None)


app = FastAPI(title="analyst-agent · analyst agent", lifespan=lifespan)


def require_key(x_api_key: str = Header(default="")) -> None:
    s = get_ana_settings()
    expected = s.ana_api_key or s.api_key
    if not expected or not secrets.compare_digest(x_api_key, expected):
        raise HTTPException(401, "Invalid or missing X-API-Key")


def _call(fn, *args):
    try:
        return fn(*args).to_dict()
    except KeyError:
        raise HTTPException(404)
    except ValueError as e:
        raise HTTPException(409, str(e))


class AskBody(BaseModel):
    title: str
    text: str
    requester: str = ""
    requester_email: str = ""
    reference_app: str = ""  # "build like app X": an internal app name (ANA_ALLOWED_APPS) or an external app's link
    # Set by Agentic Development Platform when a human sends a triaged request to analyst-agent:
    id: str = ""  # Agentic Development Platform's request id (both systems use the same id)
    request_type: str = ""  # feature | change | bug, confirmed by the human
    source: str = ""  # outlook | hubspot | teams_channel | teams_chat | meeting | excel | form | reference
    received_at: str = ""
    extra: dict = {}  # source_label, source_url, iris_item_id, triaged_by, iris_reason ...


class ContextBody(BaseModel):
    text: str
    source: str = ""
    by: str = ""


class CommentBody(BaseModel):
    comments: str
    reviewer: str = ""


class AnswerBody(BaseModel):
    answer: str = ""  # one answer (older callers): the first open question
    answers: list[str | None] | None = None  # one per open question, in order; blank = use analyst-agent's assumption
    answered_by: str = ""  # the person who answered (recorded with any Epic hint learned from the answers)


class ReproBody(BaseModel):
    reproduced: bool
    notes: str = ""
    evidence: str = ""


class ApproveBody(BaseModel):
    approver: str = ""
    tickets: list[int] | None = None  # 0-based positions of the drafted tickets to create; None = all
    links: list[str] | None = None  # suggested links the human ticked, "<ticket position>.<link position>"; None = none are made
    edits: list[int] | None = None  # positions in the plan's proposed_edits the human ticked; None = none
    duplicates: dict[int, str] | None = None  # ticket position -> "create" | "comment" for tickets flagged as duplicates


class TermApproveBody(BaseModel):
    meaning: str | None = None
    where: str | None = None
    approver: str = ""


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/run", dependencies=[Depends(require_key)])
def run_now():
    """Starts a run in the background, or queues one right after the current run; see start_run()."""
    return start_run()


@app.get("/run", dependencies=[Depends(require_key)])
def run_status():
    """Is a run going, since when, which request analyst-agent is planning, is another run queued, and her latest steps
    (`activity`: Thinking, Reading X, Creating ticket… with active/done/error), for the live view."""
    return {**runs.status(), "activity": activity.recent(80)}


@app.get("/activity", dependencies=[Depends(require_key)])
def activity_feed(request_id: str | None = None, limit: int = 100):
    """analyst-agent's latest steps, optionally for one request (kept in memory; the last 300 steps)."""
    return activity.recent(max(1, min(limit, 300)), request_id)


@app.post("/requests", dependencies=[Depends(require_key)])
def log_ask(body: AskBody):
    """A human sent a triaged request from Agentic Development Platform (or logged an ask). The only way work reaches analyst-agent."""
    try:
        return agent().log_request(
            body.title, body.text, body.requester, body.requester_email, body.reference_app,
            request_id=body.id, request_type=body.request_type, source=body.source, extra=body.extra, received_at=body.received_at,
        ).to_dict()
    except ValueError as e:
        raise HTTPException(409, str(e))


async def _read_uploads(upload: list[UploadFile]) -> list[tuple[str, bytes]]:
    """The uploaded files as (name, bytes). A file over the cap is refused here, before it is held in memory in full."""
    if not upload:
        raise HTTPException(422, "No files were sent")
    if len(upload) > MAX_FILES:
        raise HTTPException(422, f"At most {MAX_FILES} files at once")
    out = []
    for f in upload:
        data = await f.read(MAX_BYTES + 1)
        out.append((f.filename or "file", data))
    return out


@app.post("/attachments/digest", dependencies=[Depends(require_key)])
async def digest_attachments(files: list[UploadFile] = File(default=[])):
    """Read the files a person attached to a request (images and documents, 2 MB each) and answer with one short text note
    per file, in the same order. Nothing is stored: Agentic Development Platform keeps the notes and sends them with the request.
    A file analyst-agent cannot read gets a note that says why (status not_read); that is not an error."""
    upload = await _read_uploads(files)
    try:
        return {"notes": agent().digest_attachments(upload)}
    except AttachmentError as e:
        raise HTTPException(422, str(e))


@app.post("/requests/{request_id}/ticket-images", dependencies=[Depends(require_key)])
async def attach_ticket_images(request_id: str, files: list[UploadFile] = File(default=[]), by: str = ""):
    """After approval: put the images the reviewer ticked on the tickets analyst-agent created for this request."""
    upload = await _read_uploads(files)
    try:
        return agent().attach_images(request_id, upload, by)
    except KeyError:
        raise HTTPException(404)
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/requests/{request_id}/context", dependencies=[Depends(require_key)])
def add_context(request_id: str, body: ContextBody):
    """Agentic Development Platform merged another request into this one."""
    return _call(agent().add_context, request_id, body.text, body.source, body.by)


@app.get("/requests", dependencies=[Depends(require_key)])
def list_requests():
    return [r.to_dict() for r in agent().store.list_requests()]


@app.get("/requests/{request_id}", dependencies=[Depends(require_key)])
def get_request(request_id: str, format: str = "json"):
    r = agent().store.get_request(request_id)
    if not r:
        raise HTTPException(404)
    return {"markdown": agent().render(r)} if format == "markdown" else r.to_dict()


@app.post("/requests/{request_id}/approve", dependencies=[Depends(require_key)])
def approve(request_id: str, body: ApproveBody | None = None):
    b = body or ApproveBody()
    if any(v not in ("create", "comment") for v in (b.duplicates or {}).values()):
        raise HTTPException(422, "duplicates: use 'create' or 'comment' for each ticket.")
    return _call(agent().approve, request_id, b.approver, b.tickets, b.links, b.edits, b.duplicates)


@app.post("/requests/{request_id}/changes", dependencies=[Depends(require_key)])
def request_changes(request_id: str, body: CommentBody):
    return _call(agent().request_changes, request_id, body.comments, body.reviewer)


@app.post("/requests/{request_id}/reject", dependencies=[Depends(require_key)])
def reject(request_id: str, body: CommentBody | None = None):
    """A human dismissed the request in Agentic Development Platform (no longer relevant): closed, no tickets created."""
    return _call(agent().reject, request_id, body.comments if body else "", body.reviewer if body else "")


@app.post("/requests/{request_id}/answer", dependencies=[Depends(require_key)])
def answer(request_id: str, body: AnswerBody):
    return _call(agent().record_answer, request_id, body.answer, body.answers, body.answered_by)


@app.post("/requests/{request_id}/repro", dependencies=[Depends(require_key)])
def repro(request_id: str, body: ReproBody):
    """testing-agent reports back here."""
    return _call(agent().record_repro, request_id, body.reproduced, body.notes, body.evidence)


@app.get("/reference-apps", dependencies=[Depends(require_key)])
def list_reference_apps():
    """Internal apps a reference ask can point at (ANA_ALLOWED_APPS) and whether each has a read-only clone under
    ANA_REFERENCE_CLONES_DIR. Agentic Development Platform's 'Log a request' form lists the cloned ones in a dropdown."""
    s = get_ana_settings()
    return {"apps": reference_apps(s), "clones_dir_set": bool(s.ana_reference_clones_dir)}


@app.get("/glossary", dependencies=[Depends(require_key)])
def list_terms(status: str = "pending"):
    """Glossary terms analyst-agent proposed (status=pending|approved|rejected|all)."""
    return [g.to_dict() for g in agent().store.list_terms(None if status == "all" else status)]


@app.post("/glossary/{term_id}/approve", dependencies=[Depends(require_key)])
def approve_term(term_id: str, body: TermApproveBody | None = None):
    b = body or TermApproveBody()
    return _call(agent().approve_term, term_id, b.meaning, b.where, b.approver)


@app.post("/glossary/{term_id}/reject", dependencies=[Depends(require_key)])
def reject_term(term_id: str, body: CommentBody | None = None):
    return _call(agent().reject_term, term_id, body.comments if body else "", body.reviewer if body else "")


class LessonApproveBody(BaseModel):
    text: str | None = None  # the person may edit the wording
    approver: str = ""


@app.get("/lessons", dependencies=[Depends(require_key)])
def list_lessons(status: str = "pending"):
    """Rules analyst-agent proposed from reviewer feedback (status=pending|approved|rejected|retired|all)."""
    return [x.to_dict() for x in agent().store.list_lessons(None if status == "all" else status) if x.target == "rule"]


@app.post("/lessons/run", dependencies=[Depends(require_key)])
def run_lessons():
    """The weekly review on demand: read the reviewer feedback since the last review and record proposals."""
    try:
        return agent().learn_from_reviews()
    except Exception as e:  # noqa: BLE001 - the model or the store failed; Agentic Development Platform shows the message
        raise HTTPException(502, str(e)[:300]) from e


@app.post("/lessons/{lesson_id}/approve", dependencies=[Depends(require_key)])
def approve_lesson(lesson_id: str, body: LessonApproveBody | None = None):
    b = body or LessonApproveBody()
    return _call(agent().approve_lesson, lesson_id, b.text, b.approver)


@app.post("/lessons/{lesson_id}/reject", dependencies=[Depends(require_key)])
def reject_lesson(lesson_id: str, body: CommentBody | None = None):
    return _call(agent().reject_lesson, lesson_id, body.comments if body else "", body.reviewer if body else "")


@app.post("/lessons/{lesson_id}/retire", dependencies=[Depends(require_key)])
def retire_lesson(lesson_id: str, body: CommentBody | None = None):
    """Take an approved rule out of use (it leaves learned_rules.md)."""
    return _call(agent().retire_lesson, lesson_id, body.comments if body else "", body.reviewer if body else "")


@app.get("/handoffs", dependencies=[Depends(require_key)])
def list_handoffs(target: str | None = None, status: str | None = None):
    """testing-agent / coding-agent poll this for queued work (target=tess|cora, status=queued)."""
    return [h.to_dict() for h in agent().store.list_handoffs(target, status)]


@app.post("/handoffs/{handoff_id}/ack", dependencies=[Depends(require_key)])
def ack_handoff(handoff_id: str):
    h = agent().store.get_handoff(handoff_id)
    if not h:
        raise HTTPException(404)
    h.status, h.detail = "delivered", "acknowledged by receiving agent"
    agent().store.update_handoff(h)
    return h.to_dict()


# ---------------------------------------------------------------- settings (Agentic Development Platform Settings page)
class ConfigBody(BaseModel):
    values: dict[str, object | None]  # None = remove the saved value (back to .env / default)
    updated_by: str = ""


@app.get("/config", dependencies=[Depends(require_key)])
def get_config():
    """Editable settings with their current value and where it comes from. Secrets show only is_set."""
    return ana_config().describe()


@app.put("/config", dependencies=[Depends(require_key)])
def put_config(body: ConfigBody):
    try:
        changed = ana_config().update(body.values, body.updated_by)
    except ValueError as e:
        raise HTTPException(422, str(e))
    if changed:
        get_ana_settings.cache_clear()
        s = get_ana_settings()
        old = _state.get("agent")
        _state["agent"] = AnalystAgent(s, store=old.store if old else None)
        _state["agent"].activity = activity
        sched = _state.get("scheduler")
        if sched and "ana_poll_interval_minutes" in changed:
            sched.reschedule_job("poll", trigger="interval", minutes=s.ana_poll_interval_minutes)
        log.info("Settings changed by %s: %s", body.updated_by or "Agentic Development Platform", ", ".join(changed))
    return {**ana_config().describe(), "changed": changed}
