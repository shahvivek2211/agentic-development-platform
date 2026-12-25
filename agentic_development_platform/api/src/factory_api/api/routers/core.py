"""All HTTP routes. Every route except /health requires X-API-Key; the web app also sends X-Reviewer."""

from __future__ import annotations

from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from starlette.concurrency import run_in_threadpool

from factory_api.api.deps import platform
from factory_api.core.security import require_intake_key, require_key, reviewer
from factory_api.schemas.views import (
    AgentConfigView,
    AgentDetail,
    AgentSummary,
    ApprovalDetail,
    ApprovalSummary,
    AttachmentView,
    ConfigUpdateBody,
    DataDatabasesView,
    DecisionBody,
    InstructionBody,
    InstructionOut,
    IntakeBody,
    IntakeResult,
    KpisOut,
    LogEntry,
    NewRequestBody,
    Overview,
    PauseBody,
    ReferenceAppsView,
    ReleaseView,
    RequestView,
    TriageBody,
    TriageCounts,
    TriageItem,
)
from factory_api.services import kpis as kpi_service
from factory_api.services.platform import Platform, PlatformError

router = APIRouter(prefix="/api", dependencies=[Depends(require_key)])
intake_router = APIRouter(prefix="/api/intake", dependencies=[Depends(require_intake_key)])


def _wrap(fn, *a):
    try:
        return fn(*a)
    except PlatformError as e:
        raise HTTPException(e.status, e.message) from e


@router.get("/overview", response_model=Overview)
def overview(p: Platform = Depends(platform)):
    return p.overview()


@router.get("/agents", response_model=list[AgentSummary])
def agents(p: Platform = Depends(platform)):
    return p.agents()


@router.get("/agents/{agent_id}", response_model=AgentDetail)
def agent(agent_id: str, p: Platform = Depends(platform)):
    return _wrap(p.agent_detail, agent_id)


@router.post("/agents/{agent_id}/pause", response_model=AgentSummary)
def pause(agent_id: str, body: PauseBody, p: Platform = Depends(platform), who: str = Depends(reviewer)):
    return _wrap(p.set_paused, agent_id, body.paused, who)


@router.post("/agents/{agent_id}/run")
def run(agent_id: str, p: Platform = Depends(platform), who: str = Depends(reviewer)):
    return _wrap(p.run_agent, agent_id, who)


@router.post("/agents/{agent_id}/instructions", response_model=InstructionOut, status_code=201)
def instruct(agent_id: str, body: InstructionBody, p: Platform = Depends(platform), who: str = Depends(reviewer)):
    return _wrap(p.add_instruction, agent_id, body.text, who)


@router.get("/agents/{agent_id}/config", response_model=AgentConfigView)
def agent_config(agent_id: str, p: Platform = Depends(platform)):
    """The agent's settings page. Secrets show only whether they are set."""
    return _wrap(p.agent_config, agent_id)


@router.post("/agents/{agent_id}/config", response_model=AgentConfigView)
def update_agent_config(agent_id: str, body: ConfigUpdateBody, p: Platform = Depends(platform), who: str = Depends(reviewer)):
    """Save settings in the agent (its PUT /config). null resets a setting to the agent's .env value."""
    return _wrap(p.update_agent_config, agent_id, body.values, who)


@router.get("/approvals", response_model=list[ApprovalSummary])
def approvals(status: Literal["waiting", "decided"] = "waiting", p: Platform = Depends(platform)):
    return p.approvals(status)


@router.get("/approvals/{approval_id}", response_model=ApprovalDetail)
def approval(approval_id: str, p: Platform = Depends(platform)):
    return _wrap(p.approval_detail, approval_id)


@router.post("/approvals/{approval_id}/decision", response_model=ApprovalDetail)
def decide(approval_id: str, body: DecisionBody, p: Platform = Depends(platform), who: str = Depends(reviewer)):
    return _wrap(p.decide, approval_id, body, who)


@router.get("/requests", response_model=list[RequestView])
def requests(type: str = "all", p: Platform = Depends(platform)):
    return p.requests(type)


@router.post("/requests", response_model=RequestView, status_code=201)
def create_request(body: NewRequestBody, p: Platform = Depends(platform), who: str = Depends(reviewer)):
    return _wrap(p.create_request, body, who)


@router.get("/requests/{request_id}/attachments", response_model=list[AttachmentView])
def list_attachments(request_id: str, p: Platform = Depends(platform)):
    """The files attached to a request (images and documents, 2 MB each)."""
    return p.attachments(request_id)


@router.post("/requests/{request_id}/attachments", response_model=AttachmentView, status_code=201)
async def upload_attachment(request_id: str, file: UploadFile = File(...), p: Platform = Depends(platform), who: str = Depends(reviewer)):
    """Attach one file while the request is in Triage. The file is checked by its content (type, size, macros) and refused with a
    plain reason. One file per call; the web form calls it once per file."""
    data = await file.read(p.settings.attachment_max_bytes + 1)  # never hold more than the cap (+1 byte to see it was exceeded)
    return await run_in_threadpool(_wrap, p.add_attachment, request_id, file.filename or "file", data, who)


@router.delete("/attachments/{attachment_id}", status_code=204)
def delete_attachment(attachment_id: str, p: Platform = Depends(platform), who: str = Depends(reviewer)):
    _wrap(p.delete_attachment, attachment_id, who)
    return Response(status_code=204)


@router.get("/attachments/{attachment_id}/file")
def attachment_file(attachment_id: str, p: Platform = Depends(platform)):
    """The file itself. Images show in the page; everything else downloads. Never run or rendered by the browser as a page."""
    a, data = _wrap(p.attachment_file, attachment_id)
    inline = a.kind == "image"
    return Response(content=data, media_type=a.mime, headers={
        "Content-Disposition": f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(a.name)}",
        "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox", "Cache-Control": "private, max-age=300"})


@router.get("/reference-apps", response_model=ReferenceAppsView)
def reference_apps(p: Platform = Depends(platform)):
    """Internal apps for a reference ask (analyst-agent's allowed reference apps with a clone). External apps are given by link."""
    return p.reference_apps()


@router.get("/data/databases", response_model=DataDatabasesView)
def data_databases(p: Platform = Depends(platform)):
    """The databases data-agent knows, for 'Send to data-agent'. Only which logins exist, never connection strings."""
    return p.data_databases()


@router.get("/requests/{request_id}", response_model=RequestView)
def request(request_id: str, p: Platform = Depends(platform)):
    return _wrap(p.request, request_id)


@router.get("/triage", response_model=list[TriageItem])
def triage_list(category: Literal["request", "message", "all"] = "all", state: Literal["open", "done"] = "open", p: Platform = Depends(platform)):
    """The Triage page: requests waiting for their first review and emails that are not product work."""
    return p.triage_items(None if category == "all" else category, state)


@router.get("/triage/counts", response_model=TriageCounts)
def triage_counts(p: Platform = Depends(platform)):
    return p.triage_counts()


@router.post("/triage/{item_id}", response_model=TriageItem)
def triage_action(item_id: str, body: TriageBody, p: Platform = Depends(platform), who: str = Depends(reviewer)):
    """One click: send (to analyst-agent with a type, or to data-agent with target "data") | merge | dismiss | draft_reply | make_request."""
    return _wrap(p.triage, item_id, body, who)


@router.get("/releases", response_model=list[ReleaseView])
def releases(p: Platform = Depends(platform)):
    return p.releases()


@router.get("/kpis", response_model=KpisOut)
def kpis(p: Platform = Depends(platform)):
    return kpi_service.compute(p)


@router.get("/log", response_model=list[LogEntry])
def log(agent: str = "all", comments_only: bool = False, p: Platform = Depends(platform)):
    return p.log(agent, comments_only)


@intake_router.post("/items", response_model=IntakeResult)
def intake(body: IntakeBody, p: Platform = Depends(platform)):
    """inbox-agent pushes each request / email she read. Idempotent on iris_item_id."""
    return p.intake(body)
