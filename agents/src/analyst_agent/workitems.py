"""Work item tool: ticket history search, duplicate check, and create-or-link.

ANA_WORKITEMS_PROVIDER:
* local         – JSON files in data/ana_workitems (default; safe for trying analyst-agent out)
* azure_devops  – Azure Boards via REST + Personal Access Token (✏️ fill ANA_ADO_* in .env)

`create()` and `link()` are only ever called from `AnalystAgent.approve()`, after a human
approved the plan. Keep it that way (tests/test_analyst_agent.py guards it).
`attach()` (put a file on a ticket analyst-agent created) is only called from `AnalystAgent.attach_images()`, which Software
Factory calls after that approval, for the images the reviewer ticked.
"""

from __future__ import annotations

import base64
import html
import json
import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Protocol

import httpx

from analyst_agent.config import AnaSettings
from analyst_agent.models import Request, TicketDraft

CREATED_BY_TAG = "created-by-ana"  # always added to every work item analyst-agent creates


def similarity(a: str, b: str) -> float:
    norm = lambda s: " ".join(re.findall(r"\w+", s.lower()))  # noqa: E731
    return SequenceMatcher(None, norm(a), norm(b)).ratio()


class WorkItemProvider(Protocol):
    def search(self, query: str, top: int = 10) -> list[dict]: ...
    def create(self, ticket: TicketDraft, request: Request) -> dict: ...
    def link(self, item_id: str, ticket: TicketDraft, request: Request) -> dict: ...
    def attach(self, item_id: str, name: str, mime: str, data: bytes, comment: str = "") -> dict: ...
    def list_epics(self) -> list[dict]: ...
    def list_features(self) -> list[dict]: ...
    def get(self, item_id: str) -> dict | None: ...
    def add_links(self, item_id: str, links: list[tuple[str, str]]) -> dict: ...
    def append_to_description(self, item_id: str, text: str) -> dict: ...


_EPIC_CODE = re.compile(r"^\s*\[([^\]]+)\]")


def epic_code(title: str) -> str:
    """Epic codes live in Epic titles: "[PLAN] PLAN module" -> "PLAN"."""
    m = _EPIC_CODE.match(title or "")
    return m.group(1).strip() if m else ""


def _known_code(title: str) -> str:
    code = epic_code(title).upper()
    return "" if code in ("", "EPIC?", "EPIC-CODE") else code


FEATURE_TYPE = "Feature"  # the ADO work item type PBIs and Bugs are filed under (analyst-agent never creates one)
CLOSED_STATES = ("Removed", "Done", "Closed")  # Features in these states are not offered as parents
LINK_RELS = ("related", "predecessor", "successor")  # what the OTHER ticket is to the one being linked
ADO_LINK_TYPE = {  # `rel` -> Azure DevOps link type, added on the new ticket pointing at the other one
    "related": "System.LinkTypes.Related",
    "predecessor": "System.LinkTypes.Dependency-Reverse",  # the other ticket is this one's predecessor
    "successor": "System.LinkTypes.Dependency-Forward",
}
PARENT_KINDS = ("feature", "change", "bug")  # ticket kinds (PBI, Bug) that are filed under a Feature


def find_duplicate(provider: WorkItemProvider, ticket: TicketDraft, threshold: float,
                   exclude: set[str] | frozenset[str] = frozenset()) -> tuple[dict, float] | None:
    """The most similar existing work item at/above `threshold`, or None.
    * Items in `exclude` never match (e.g. tickets created a moment ago in the same approval).
    * Titles under different Epic codes ("[PLAN] ..." vs "[FORM] ...") are never duplicates, however alike the rest is."""
    best: tuple[dict, float] | None = None
    code = _known_code(ticket.title)
    for item in provider.search(ticket.title, top=20):
        if str(item.get("id")) in exclude:
            continue
        other = _known_code(item.get("title", ""))
        if code and other and code != other:
            continue
        score = similarity(ticket.title, item.get("title", ""))
        if score >= threshold and (best is None or score > best[1]):
            best = (item, score)
    return best


def source_line(request: Request) -> str:
    return f"Source: analyst-agent request {request.id} ({request.source}, requested by {request.requester or 'unknown'})"


def ticket_body(ticket: TicketDraft, request: Request) -> str:
    return f"{ticket.render_text()}\n\n{source_line(request)}"


def ticket_html(ticket: TicketDraft, request: Request, include_ac: bool = True) -> str:
    """The ticket template as HTML for Azure DevOps rich-text fields."""
    parts = []
    for name, value in ticket.sections(include_ac):
        if isinstance(value, list):
            parts.append(f"<b>{html.escape(name)}:</b><ul>" + "".join(f"<li>{html.escape(v)}</li>" for v in value) + "</ul>")
        else:
            parts.append(f"<b>{html.escape(name)}:</b> " + html.escape(value).replace("\n", "<br>"))
    parts.append(f"<i>{html.escape(source_line(request))}</i>")
    return "<br><br>".join(parts)


class LocalWorkItems:
    def __init__(self, folder: Path):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)

    def _all(self) -> list[dict]:
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(self.folder.glob("*.json"))]

    def search(self, query, top=10):
        terms = [t for t in re.findall(r"\w{3,}", query.lower())]
        scored = []
        for w in self._all():
            text = f"{w['title']} {w.get('description', '')}".lower()
            score = sum(t in text for t in terms) + similarity(query, w["title"])
            if score > 0.3:
                scored.append((score, w))
        return [w for _, w in sorted(scored, key=lambda x: -x[0])[:top]]

    def list_epics(self):
        return [{"id": w["id"], "title": w["title"], "code": epic_code(w["title"])} for w in self._all() if w.get("type") == "epic"]

    def list_features(self):
        """Local test data: a JSON file with "type": "Feature" (capital F; lower-case "feature" is a PBI analyst-agent created)
        and "parent": the Epic's id."""
        return [
            {"id": str(w["id"]), "title": w["title"], "state": w.get("state", ""), "parent": str(w.get("parent") or ""),
             "url": w.get("url", "")}
            for w in self._all() if w.get("type") == FEATURE_TYPE and w.get("state", "") not in CLOSED_STATES
        ]

    def create(self, ticket, request):
        item_id = str(len(list(self.folder.glob("*.json"))) + 1)
        w = {
            "id": item_id, "title": ticket.title, "type": ticket.kind, "state": "New", "parent": ticket.parent_id,
            "description": ticket_body(ticket, request), "tags": [CREATED_BY_TAG, *ticket.tags], "links": [request.id],
            "url": str(self.folder / f"{item_id}.json"),
        }
        (self.folder / f"{item_id}.json").write_text(json.dumps(w, indent=2), encoding="utf-8")
        return w

    def link(self, item_id, ticket, request):
        p = self.folder / f"{item_id}.json"
        w = json.loads(p.read_text(encoding="utf-8"))
        w.setdefault("links", []).append(request.id)
        w.setdefault("comments", []).append(f"Also requested in {request.id}: {ticket.title}")
        p.write_text(json.dumps(w, indent=2), encoding="utf-8")
        return w

    def get(self, item_id):
        item_id = str(item_id).strip().lstrip("#")
        p = self.folder / f"{item_id}.json"
        if not item_id.isdigit() or not p.exists():
            return None
        w = json.loads(p.read_text(encoding="utf-8"))
        return {"id": str(w["id"]), "title": w.get("title", ""), "type": w.get("type", ""), "state": w.get("state", ""),
                "url": w.get("url", ""), "description": w.get("description", ""), "acceptance_criteria": "",
                "parent": str(w.get("parent") or ""), "related": list(w.get("relations") or [])}

    def add_links(self, item_id, links):
        """Local test mode: the links are listed in the ticket's JSON (`relations`)."""
        p = self.folder / f"{item_id}.json"
        w = json.loads(p.read_text(encoding="utf-8"))
        for other, rel in links:
            w.setdefault("relations", []).append({"id": str(other), "rel": rel})
        p.write_text(json.dumps(w, indent=2), encoding="utf-8")
        return {"id": str(item_id), "linked": [str(o) for o, _ in links]}

    def append_to_description(self, item_id, text):
        """Local test mode: appends to the ticket's JSON. A ticket that is not a local file (it lives in Azure DevOps) is
        only recorded under `ado_changes/`: nothing outside this folder is ever touched."""
        p = self.folder / f"{item_id}.json"
        if p.exists():
            w = json.loads(p.read_text(encoding="utf-8"))
            w["description"] = f"{w.get('description', '')}\n\n{text}".strip()
            p.write_text(json.dumps(w, indent=2), encoding="utf-8")
            return {"id": str(item_id), "applied": True}
        out = self.folder / "ado_changes"
        out.mkdir(exist_ok=True)
        (out / f"{item_id}.json").write_text(json.dumps({"id": str(item_id), "would_append": text}, indent=2), encoding="utf-8")
        return {"id": str(item_id), "applied": False, "note": "recorded locally (test mode)"}

    def attach(self, item_id, name, mime, data, comment=""):
        """Local test mode: the file is saved next to the ticket's JSON (attachments/<id>/<name>) and listed in it."""
        p = self.folder / f"{item_id}.json"
        if not p.exists():
            raise FileNotFoundError(f"No local work item {item_id}")
        folder = self.folder / "attachments" / str(item_id)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
        w = json.loads(p.read_text(encoding="utf-8"))
        w.setdefault("attachments", []).append({"name": name, "mime": mime, "bytes": len(data), "comment": comment})
        p.write_text(json.dumps(w, indent=2), encoding="utf-8")
        return {"id": str(item_id), "name": name, "url": str(folder / name)}


class AzureDevOpsWorkItems:
    API = "7.1"

    def __init__(self, s: AnaSettings, http: httpx.Client | None = None):
        if not (s.ana_ado_org_url and s.ana_ado_project and s.ana_ado_pat):
            raise RuntimeError("Set ANA_ADO_ORG_URL, ANA_ADO_PROJECT and ANA_ADO_PAT for the azure_devops provider")
        self.s = s
        self.base = f"{s.ana_ado_org_url.rstrip('/')}/{s.ana_ado_project}/_apis/wit"
        token = base64.b64encode(f":{s.ana_ado_pat}".encode()).decode()
        self.http = http or httpx.Client(timeout=30, headers={"Authorization": f"Basic {token}"})

    def _type(self, kind: str) -> str:
        s = self.s
        types = {
            "feature": s.ana_ado_type_feature, "change": s.ana_ado_type_change,
            "bug": s.ana_ado_type_bug, "story_bug": s.ana_ado_type_story_bug,
        }
        return types.get(kind, s.ana_ado_type_task)

    def list_epics(self):
        wiql = (
            "SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = @project "
            "AND [System.WorkItemType] = 'Epic' AND [System.State] <> 'Removed' ORDER BY [System.Title]"
        )
        r = self.http.post(f"{self.base}/wiql", params={"api-version": self.API}, json={"query": wiql})
        r.raise_for_status()
        ids = [str(w["id"]) for w in r.json().get("workItems", [])][:200]
        out = []
        for i in range(0, len(ids), 100):  # the workitems endpoint takes max 200 ids; stay well under
            r = self.http.get(
                f"{self.base}/workitems",
                params={"ids": ",".join(ids[i : i + 100]), "fields": "System.Title,System.State", "api-version": self.API},
            )
            r.raise_for_status()
            for w in r.json().get("value", []):
                title = w["fields"].get("System.Title", "")
                out.append({"id": str(w["id"]), "title": title, "code": epic_code(title), "state": w["fields"].get("System.State", "")})
        return out

    def _url(self, item_id) -> str:
        return f"{self.s.ana_ado_org_url.rstrip('/')}/{self.s.ana_ado_project}/_workitems/edit/{item_id}"

    def list_features(self):
        """Open Features (not Done / Closed / Removed) with their parent Epic id (System.Parent)."""
        closed = ", ".join(f"'{c}'" for c in CLOSED_STATES)
        wiql = (
            "SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = @project "
            f"AND [System.WorkItemType] = '{FEATURE_TYPE}' AND [System.State] NOT IN ({closed}) ORDER BY [System.Title]"
        )
        r = self.http.post(f"{self.base}/wiql", params={"api-version": self.API}, json={"query": wiql})
        r.raise_for_status()
        ids = [str(w["id"]) for w in r.json().get("workItems", [])][:400]
        out = []
        for i in range(0, len(ids), 100):
            r = self.http.get(
                f"{self.base}/workitems",
                params={"ids": ",".join(ids[i : i + 100]), "fields": "System.Title,System.State,System.Parent", "api-version": self.API},
            )
            r.raise_for_status()
            for w in r.json().get("value", []):
                f = w["fields"]
                out.append({"id": str(w["id"]), "title": f.get("System.Title", ""), "state": f.get("System.State", ""),
                            "parent": str(f.get("System.Parent") or ""), "url": self._url(w["id"])})
        return out

    def search(self, query, top=10):
        words = [w.replace("'", "''") for w in re.findall(r"\w{4,}", query)][:5]
        if not words:
            return []
        cond = " OR ".join(f"[System.Title] CONTAINS '{w}'" for w in words)
        wiql = (
            "SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = @project "
            f"AND ({cond}) ORDER BY [System.ChangedDate] DESC"
        )
        r = self.http.post(f"{self.base}/wiql", params={"api-version": self.API, "$top": str(top)}, json={"query": wiql})
        r.raise_for_status()
        ids = [str(w["id"]) for w in r.json().get("workItems", [])][:top]
        if not ids:
            return []
        r = self.http.get(
            f"{self.base}/workitems",
            params={"ids": ",".join(ids), "fields": "System.Title,System.State,System.WorkItemType", "api-version": self.API},
        )
        r.raise_for_status()
        return [
            {
                "id": str(w["id"]), "title": w["fields"].get("System.Title", ""), "state": w["fields"].get("System.State", ""),
                "type": w["fields"].get("System.WorkItemType", ""), "url": self._url(w["id"]),
            }
            for w in r.json().get("value", [])
        ]

    def create(self, ticket, request):
        wtype = self._type(ticket.kind)
        ac_html = "<ul>" + "".join(f"<li>{html.escape(c)}</li>" for c in ticket.acceptance_criteria) + "</ul>"
        ops = [{"op": "add", "path": "/fields/System.Title", "value": ticket.title[:255]}]
        if ticket.kind == "bug":
            ops.append({"op": "add", "path": "/fields/Microsoft.VSTS.TCM.ReproSteps", "value": ticket_html(ticket, request)})
        elif ticket.kind in ("story_bug", "task"):
            # ✏️ Custom types (Story Bug) may not have AcceptanceCriteria/ReproSteps: keep everything in Description.
            ops.append({"op": "add", "path": "/fields/System.Description", "value": ticket_html(ticket, request)})
        else:  # PBI: template in Description, criteria in the Acceptance Criteria field
            ops.append({"op": "add", "path": "/fields/System.Description", "value": ticket_html(ticket, request, include_ac=False)})
            ops.append({"op": "add", "path": "/fields/Microsoft.VSTS.Common.AcceptanceCriteria", "value": ac_html})
        if self.s.ana_ado_area_path:
            ops.append({"op": "add", "path": "/fields/System.AreaPath", "value": self.s.ana_ado_area_path})
        # Base iteration only: the project's root iteration path is the project name. ADO users move
        # items into sprints by priority.
        ops.append({"op": "add", "path": "/fields/System.IterationPath", "value": self.s.ana_ado_project})
        if ticket.parent_id:
            org = self.s.ana_ado_org_url.rstrip("/")
            ops.append(
                {
                    "op": "add", "path": "/relations/-",
                    "value": {"rel": "System.LinkTypes.Hierarchy-Reverse", "url": f"{org}/_apis/wit/workItems/{ticket.parent_id}"},
                }
            )
        tags = [CREATED_BY_TAG, *self.s.ana_ado_tag_list, *ticket.tags]
        ops.append({"op": "add", "path": "/fields/System.Tags", "value": "; ".join(dict.fromkeys(tags))})
        r = self.http.post(
            f"{self.base}/workitems/${wtype}",
            params={"api-version": self.API},
            content=json.dumps(ops),
            headers={"Content-Type": "application/json-patch+json"},
        )
        r.raise_for_status()
        w = r.json()
        url = w.get("_links", {}).get("html", {}).get("href", "") or self._url(w["id"])
        return {"id": str(w["id"]), "title": ticket.title, "type": wtype, "url": url}

    def get(self, item_id):
        """One work item with what analyst-agent needs to build on it. None when it does not exist (or is not readable)."""
        item_id = str(item_id).strip().lstrip("#")
        if not item_id.isdigit():
            return None
        r = self.http.get(f"{self.base}/workitems/{item_id}", params={"$expand": "relations", "api-version": self.API})
        if r.status_code in (400, 404):
            return None
        r.raise_for_status()
        w = r.json()
        f = w.get("fields", {})
        parent, related = "", []
        for rel in w.get("relations") or []:
            other = str(rel.get("url", "")).rstrip("/").rsplit("/", 1)[-1]
            kind = rel.get("rel", "")
            if kind == "System.LinkTypes.Hierarchy-Reverse":
                parent = other
            elif kind in ADO_LINK_TYPE.values() or kind == "System.LinkTypes.Hierarchy-Forward":
                related.append({"id": other, "rel": kind.rsplit(".", 1)[-1]})
        return {
            "id": str(w["id"]), "title": f.get("System.Title", ""), "type": f.get("System.WorkItemType", ""),
            "state": f.get("System.State", ""), "url": self._url(w["id"]),
            "description": re.sub(r"<[^>]+>", " ", f.get("System.Description", "") or f.get("Microsoft.VSTS.TCM.ReproSteps", "") or ""),
            "acceptance_criteria": re.sub(r"<[^>]+>", " ", f.get("Microsoft.VSTS.Common.AcceptanceCriteria", "") or ""),
            "parent": parent, "related": related,
        }

    def add_links(self, item_id, links):
        """Link `item_id` to other work items. Each link is (other id, rel) with rel in LINK_RELS."""
        org = self.s.ana_ado_org_url.rstrip("/")
        ops = [{"op": "add", "path": "/relations/-", "value": {"rel": ADO_LINK_TYPE[rel], "url": f"{org}/_apis/wit/workItems/{other}"}}
               for other, rel in links if rel in ADO_LINK_TYPE]
        if not ops:
            return {"id": str(item_id), "linked": []}
        r = self.http.patch(f"{self.base}/workitems/{item_id}", params={"api-version": self.API}, content=json.dumps(ops),
                            headers={"Content-Type": "application/json-patch+json"})
        r.raise_for_status()
        return {"id": str(item_id), "linked": [str(o) for o, rel in links if rel in ADO_LINK_TYPE]}

    def append_to_description(self, item_id, text):
        """Append `text` below the existing description. Never overwrites what is there."""
        r = self.http.get(f"{self.base}/workitems/{item_id}", params={"fields": "System.Description", "api-version": self.API})
        r.raise_for_status()
        old = r.json().get("fields", {}).get("System.Description", "") or ""
        new = f"{old}<br><br><hr>" + html.escape(text).replace("\n", "<br>")
        ops = [{"op": "add", "path": "/fields/System.Description", "value": new}]
        w = self.http.patch(f"{self.base}/workitems/{item_id}", params={"api-version": self.API}, content=json.dumps(ops),
                            headers={"Content-Type": "application/json-patch+json"})
        w.raise_for_status()
        return {"id": str(item_id), "applied": True}

    def link(self, item_id, ticket, request):
        text = html.escape(f"analyst-agent: also requested in {request.id} ({request.requester or request.source}): {ticket.title}")
        r = self.http.post(f"{self.base}/workItems/{item_id}/comments", params={"api-version": "7.1-preview.4"}, json={"text": text})
        r.raise_for_status()
        return {"id": str(item_id), "title": ticket.title, "url": self._url(item_id)}


    def attach(self, item_id, name, mime, data, comment=""):
        """Upload the file to Azure DevOps, then link it to the work item (relation AttachedFile). Needs the PAT scope
        Work Items (Read & write), the same one that creates the tickets."""
        up = self.http.post(f"{self.base}/attachments", params={"fileName": name, "api-version": self.API}, content=data,
                            headers={"Content-Type": "application/octet-stream"})
        up.raise_for_status()
        url = up.json()["url"]
        ops = [{"op": "add", "path": "/relations/-", "value": {"rel": "AttachedFile", "url": url, "attributes": {"comment": comment[:250]}}}]
        r = self.http.patch(f"{self.base}/workitems/{item_id}", params={"api-version": self.API}, content=json.dumps(ops),
                            headers={"Content-Type": "application/json-patch+json"})
        r.raise_for_status()
        return {"id": str(item_id), "name": name, "url": url}


class ReadOnlyAdoWithLocalWrites:
    """For testing: READ Epics and ticket history from Azure DevOps, but WRITE tickets as local JSON.
    Used when ANA_WORKITEMS_PROVIDER=local and ANA_ADO_* credentials are set. A read-only PAT
    (Work Items: Read) is enough. Nothing is ever written to Azure DevOps in this mode."""

    def __init__(self, ado: AzureDevOpsWorkItems, local: LocalWorkItems):
        self.ado, self.local = ado, local

    def search(self, query, top=10):
        return self.ado.search(query, top)

    def list_epics(self):
        return self.ado.list_epics()

    def list_features(self):
        return self.ado.list_features()

    def create(self, ticket, request):
        return self.local.create(ticket, request)

    def get(self, item_id):
        return self.local.get(item_id) or self.ado.get(item_id)  # a ticket made in this test mode, else the real one

    def add_links(self, item_id, links):
        return self.local.add_links(item_id, links)  # the new ticket is a local file; its links point at ADO ids

    def append_to_description(self, item_id, text):
        return self.local.append_to_description(item_id, text)  # a ticket in ADO is only recorded, never written to

    def attach(self, item_id, name, mime, data, comment=""):
        return self.local.attach(item_id, name, mime, data, comment)  # the ticket exists only as a local file in this mode

    def link(self, item_id, ticket, request):
        # The duplicate lives in Azure DevOps: record the would-be link locally, don't touch ADO.
        w = self.local.create(ticket, request)
        p = self.local.folder / f"{w['id']}.json"
        w.update({"state": "Would link (test mode)", "links_to_ado_item": item_id})
        p.write_text(json.dumps(w, indent=2), encoding="utf-8")
        return w


def get_workitems(s: AnaSettings) -> WorkItemProvider:
    if s.ana_workitems_provider == "azure_devops":
        return AzureDevOpsWorkItems(s)
    local = LocalWorkItems(s.ana_local_workitems_dir)
    if s.ana_ado_org_url and s.ana_ado_project and s.ana_ado_pat:
        return ReadOnlyAdoWithLocalWrites(AzureDevOpsWorkItems(s), local)
    return local
