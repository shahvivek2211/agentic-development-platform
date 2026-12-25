"""data-agent's HTTP API (`data-agent serve`, port 8002 by default).

All endpoints except /health require header `X-API-Key: <DITA_API_KEY or API_KEY>`.
Requests reach data-agent only through POST /requests, called by Agentic Development Platform after a human triaged them (or logged one).
The shapes deliberately match analyst-agent's API (/requests, /run, /activity, approve / changes / reject / answer) so Software
Factory's client and adapter can follow the same pattern.
"""

from __future__ import annotations

import logging
import secrets
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

from data_agent.agent import DataAgent
from data_agent.config import get_dita_settings
from data_agent.runtime_config import dita_config
from inbox_agent.runs import ActivityLog, RunCoordinator

log = logging.getLogger(__name__)
_state: dict = {}


def agent() -> DataAgent:
    return _state["agent"]


activity = ActivityLog()  # what data-agent is doing, step by step; one log for the whole process


def _run() -> None:
    a = agent()
    a.on_progress = runs.set_current
    a.activity = activity
    a.run_once()


runs = RunCoordinator("dita", _run)  # one run at a time, shared by the scheduler and POST /run


def _tick() -> None:
    runs.tick()


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_dita_settings()
    logging.basicConfig(level=s.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    _state["agent"] = DataAgent(s)
    _state["agent"].activity = activity
    scheduler = None
    if s.scheduler_enabled:
        from apscheduler.schedulers.background import BackgroundScheduler

        scheduler = BackgroundScheduler()
        scheduler.add_job(_tick, "interval", id="poll", minutes=s.dita_poll_interval_minutes, max_instances=1, coalesce=True)
        scheduler.start()
        _state["scheduler"] = scheduler
    yield
    if scheduler:
        scheduler.shutdown(wait=False)
        _state.pop("scheduler", None)


app = FastAPI(title="data-agent · data engineer agent", lifespan=lifespan)


def require_key(x_api_key: str = Header(default="")) -> None:
    s = get_dita_settings()
    expected = s.dita_api_key or s.api_key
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
    database: str = ""  # hint: which database the ask is about (a migration: the TARGET)
    source_database: str = ""  # hint, migration only: where the tables are copied from
    # Set by Agentic Development Platform when a human sends a triaged request to data-agent:
    id: str = ""
    request_type: str = ""  # hint: query | function | index | schema | data_fix | question
    source: str = ""
    received_at: str = ""
    extra: dict = {}


class ContextBody(BaseModel):
    text: str
    source: str = ""
    by: str = ""


class CommentBody(BaseModel):
    comments: str = ""
    reviewer: str = ""


class AnswerBody(BaseModel):
    answer: str = ""
    answers: list[str | None] | None = None  # one per open question, in order; blank = use data-agent's assumption
    answered_by: str = ""


class ApproveBody(BaseModel):
    approver: str = ""


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/run", dependencies=[Depends(require_key)])
def run_now():
    """Starts a run in the background, or queues one right after the current run."""
    return runs.request()


@app.get("/run", dependencies=[Depends(require_key)])
def run_status():
    return {**runs.status(), "activity": activity.recent(80)}


@app.get("/activity", dependencies=[Depends(require_key)])
def activity_feed(request_id: str | None = None, limit: int = 100):
    return activity.recent(max(1, min(limit, 300)), request_id)


@app.get("/databases", dependencies=[Depends(require_key)])
def list_databases():
    """The databases data-agent knows (she has a read-only login for each). Never the strings. apply_enabled / require_staging are always
    False: kept only so Agentic Development Platform's older shape still reads."""
    s = get_dita_settings()
    return {"databases": [d.public() for d in s.databases()], "apply_enabled": False, "require_staging": False}


@app.post("/requests", dependencies=[Depends(require_key)])
def log_ask(body: AskBody):
    try:
        return agent().log_request(body.title, body.text, body.requester, body.requester_email, request_id=body.id, request_type=body.request_type,
                                   database=body.database, source=body.source, extra=body.extra, received_at=body.received_at,
                                   source_database=body.source_database).to_dict()
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/requests/{request_id}/context", dependencies=[Depends(require_key)])
def add_context(request_id: str, body: ContextBody):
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
    """A human approved the script. It is handed over for a person to run: data-agent changes nothing, she has no write access."""
    return _call(agent().approve, request_id, body.approver if body else "")


@app.post("/requests/{request_id}/changes", dependencies=[Depends(require_key)])
def request_changes(request_id: str, body: CommentBody):
    return _call(agent().request_changes, request_id, body.comments, body.reviewer)


@app.post("/requests/{request_id}/reject", dependencies=[Depends(require_key)])
def reject(request_id: str, body: CommentBody | None = None):
    return _call(agent().reject, request_id, body.comments if body else "", body.reviewer if body else "")


@app.post("/requests/{request_id}/answer", dependencies=[Depends(require_key)])
def answer(request_id: str, body: AnswerBody):
    return _call(agent().record_answer, request_id, body.answer, body.answers, body.answered_by)


@app.get("/audit", dependencies=[Depends(require_key)])
def audit(request_id: str | None = None):
    """Every change data-agent applied (or tried to), with who approved it and a digest of the exact script."""
    return [a.to_dict() for a in agent().store.list_audit(request_id)]


# ---------------------------------------------------------------- settings (Agentic Development Platform Settings page)
class ConfigBody(BaseModel):
    values: dict[str, object | None]  # None = remove the saved value (back to .env / default)
    updated_by: str = ""


@app.get("/config", dependencies=[Depends(require_key)])
def get_config():
    """Editable settings with their current value and where it comes from. Secrets show only is_set.
    The settings that decide what data-agent may read (databases, masking) are read-only here."""
    return dita_config().describe()


@app.put("/config", dependencies=[Depends(require_key)])
def put_config(body: ConfigBody):
    try:
        changed = dita_config().update(body.values, body.updated_by)
    except ValueError as e:
        raise HTTPException(422, str(e))
    if changed:
        get_dita_settings.cache_clear()
        s = get_dita_settings()
        old = _state.get("agent")
        _state["agent"] = DataAgent(s, store=old.store if old else None)
        _state["agent"].activity = activity
        sched = _state.get("scheduler")
        if sched and "dita_poll_interval_minutes" in changed:
            sched.reschedule_job("poll", trigger="interval", minutes=s.dita_poll_interval_minutes)
        log.info("Settings changed by %s: %s", body.updated_by or "Agentic Development Platform", ", ".join(changed))
    return {**dita_config().describe(), "changed": changed}
