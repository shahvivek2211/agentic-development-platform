"""inbox-agent's HTTP API used on Azure (also runnable locally with `inbox-agent serve`).

Agentic Development Platform calls it to draft a reply when a human asks (/items/{id}/draft) and to approve or
reject drafts (/pending). inbox-agent pushes what she reads to Agentic Development Platform herself (see factory.py).

All endpoints except /health require header `X-API-Key: <API_KEY>`.
On Azure, also enable Container Apps authentication (Entra ID) – see docs/DEPLOY_AZURE.md.
"""

from __future__ import annotations

import logging
import secrets
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

from inbox_agent.agent import InboxAgent
from inbox_agent.config import get_settings
from inbox_agent.models import DraftStatus
from inbox_agent.runs import RunCoordinator
from inbox_agent.runtime_config import iris_config

log = logging.getLogger(__name__)
_state: dict = {}


def agent() -> InboxAgent:
    return _state["agent"]


def _run() -> None:
    agent().run_once()  # looked up on every run, so a settings change swaps the agent in place


# One run at a time, shared by the scheduler and POST /run; Run now during a run queues one more run
# right after it (see runs.py).
runs = RunCoordinator("iris", _run)


def _tick() -> None:
    runs.tick()


def start_run() -> dict:
    """Start a run in the background and answer at once (or queue one if a run is going). A run calls the LLM
    several times and can take minutes, far longer than Agentic Development Platform waits for an answer (10 s)."""
    return runs.request()


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    logging.basicConfig(level=s.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    _state["agent"] = InboxAgent(s)
    scheduler = None
    if s.scheduler_enabled:
        from apscheduler.schedulers.background import BackgroundScheduler

        scheduler = BackgroundScheduler()
        scheduler.add_job(_tick, "interval", id="poll", minutes=s.poll_interval_minutes, max_instances=1, coalesce=True)
        scheduler.start()
        _state["scheduler"] = scheduler
        log.info("Polling every %s min", s.poll_interval_minutes)
    yield
    if scheduler:
        scheduler.shutdown(wait=False)
        _state.pop("scheduler", None)


app = FastAPI(title="inbox-agent", lifespan=lifespan)


def require_key(x_api_key: str = Header(default="")) -> None:
    expected = get_settings().api_key
    if not expected or not secrets.compare_digest(x_api_key, expected):
        raise HTTPException(401, "Invalid or missing X-API-Key")


class ApproveBody(BaseModel):
    edited_body: str | None = None  # HubSpot only; Outlook drafts are edited in Outlook


class DraftRequestBody(BaseModel):
    instructions: str = ""  # optional guidance from the reviewer ("say we added it to the to-do list")
    requested_by: str = ""


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/run", dependencies=[Depends(require_key)])
def run_now():
    """Read, sort and push to Agentic Development Platform in the background (see start_run()). Never drafts or sends."""
    return start_run()


@app.get("/run", dependencies=[Depends(require_key)])
def run_status():
    """Is a run going, since when, and is another run queued."""
    return runs.status()


@app.get("/items", dependencies=[Depends(require_key)])
def list_items(unpushed: bool = False, limit: int = 200):
    """What inbox-agent read and sorted (requests and messages; ignored items are not kept)."""
    return [i.to_dict() for i in agent().store.list_items(unpushed_only=unpushed, limit=limit)]


@app.get("/items/{item_id}", dependencies=[Depends(require_key)])
def get_item(item_id: str):
    i = agent().store.get_item(item_id)
    if not i:
        raise HTTPException(404)
    return i.to_dict()


@app.post("/items/{item_id}/draft", dependencies=[Depends(require_key)])
def draft_reply(item_id: str, body: DraftRequestBody | None = None):
    """A human asked for a reply draft (Agentic Development Platform 'Draft reply'). Creates a draft, never sends."""
    b = body or DraftRequestBody()
    try:
        return agent().draft_reply(item_id, b.instructions, b.requested_by).to_dict()
    except KeyError:
        raise HTTPException(404)
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/push", dependencies=[Depends(require_key)])
def push_now():
    """Push items Agentic Development Platform has not received yet."""
    r = agent().push_pending()
    return {"pushed": r.pushed, "errors": r.errors}


@app.get("/pending", dependencies=[Depends(require_key)])
def list_pending(status: str = "pending"):
    st = None if status == "all" else DraftStatus(status)
    return [d.to_dict() for d in agent().store.list_drafts(st)]


@app.get("/pending/{draft_id}", dependencies=[Depends(require_key)])
def get_one(draft_id: str):
    d = agent().store.get_draft(draft_id)
    if not d:
        raise HTTPException(404)
    return d.to_dict()


@app.post("/pending/{draft_id}/approve", dependencies=[Depends(require_key)])
def approve(draft_id: str, body: ApproveBody | None = None):
    try:
        return agent().approve(draft_id, body.edited_body if body else None).to_dict()
    except KeyError:
        raise HTTPException(404)
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/pending/{draft_id}/reject", dependencies=[Depends(require_key)])
def reject(draft_id: str):
    try:
        return agent().reject(draft_id).to_dict()
    except KeyError:
        raise HTTPException(404)
    except ValueError as e:
        raise HTTPException(409, str(e))


# ---------------------------------------------------------------- settings (Agentic Development Platform Settings page)
class ConfigBody(BaseModel):
    values: dict[str, object | None]  # None = remove the saved value (back to .env / default)
    updated_by: str = ""


@app.get("/config", dependencies=[Depends(require_key)])
def get_config():
    """Editable settings with their current value and where it comes from. Secrets show only is_set."""
    return iris_config().describe()


@app.put("/config", dependencies=[Depends(require_key)])
def put_config(body: ConfigBody):
    try:
        changed = iris_config().update(body.values, body.updated_by)
    except ValueError as e:
        raise HTTPException(422, str(e))
    if changed:
        get_settings.cache_clear()
        s = get_settings()
        old = _state.get("agent")
        _state["agent"] = InboxAgent(s, store=old.store if old else None)
        sched = _state.get("scheduler")
        if sched and "poll_interval_minutes" in changed:
            sched.reschedule_job("poll", trigger="interval", minutes=s.poll_interval_minutes)
        log.info("Settings changed by %s: %s", body.updated_by or "Agentic Development Platform", ", ".join(changed))
    return {**iris_config().describe(), "changed": changed}
