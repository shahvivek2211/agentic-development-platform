"""analyst-agent's request store: intake dedupe keys, request records and the hand-off queue.

* sqlite       – local default (data/analyst_agent.db), separate from inbox-agent's database
* azure_table  – Azure Table Storage (tables <ANA_TABLE_PREFIX>seen / requests / handoffs)

STORE_BACKEND is shared with inbox-agent, so both agents use the same kind of storage.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Protocol

from analyst_agent.config import AnaSettings
from analyst_agent.models import GlossaryTerm, Handoff, LessonProposal, Request, RequestStatus, now_iso


class AnaStore(Protocol):
    def is_seen(self, key: str) -> bool: ...
    def mark_seen(self, key: str, request_id: str) -> None: ...
    def add_request(self, r: Request) -> None: ...
    def get_request(self, request_id: str) -> Request | None: ...
    def list_requests(self, statuses: tuple[RequestStatus, ...] | None = None) -> list[Request]: ...
    def update_request(self, r: Request) -> None: ...
    def add_handoff(self, h: Handoff) -> None: ...
    def get_handoff(self, handoff_id: str) -> Handoff | None: ...
    def list_handoffs(self, target: str | None = None, status: str | None = None) -> list[Handoff]: ...
    def update_handoff(self, h: Handoff) -> None: ...
    def add_term(self, g: GlossaryTerm) -> None: ...
    def get_term(self, term_id: str) -> GlossaryTerm | None: ...
    def list_terms(self, status: str | None = None) -> list[GlossaryTerm]: ...
    def update_term(self, g: GlossaryTerm) -> None: ...
    def add_lesson(self, x: LessonProposal) -> None: ...
    def get_lesson(self, lesson_id: str) -> LessonProposal | None: ...
    def list_lessons(self, status: str | None = None) -> list[LessonProposal]: ...
    def update_lesson(self, x: LessonProposal) -> None: ...


class SqliteAnaStore:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS seen (key TEXT PRIMARY KEY, request_id TEXT, at TEXT);
            CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, status TEXT, created_at TEXT, data TEXT);
            CREATE TABLE IF NOT EXISTS handoffs (id TEXT PRIMARY KEY, target TEXT, status TEXT, created_at TEXT, data TEXT);
            CREATE TABLE IF NOT EXISTS glossary (id TEXT PRIMARY KEY, status TEXT, created_at TEXT, data TEXT);
            CREATE TABLE IF NOT EXISTS lessons (id TEXT PRIMARY KEY, status TEXT, created_at TEXT, data TEXT);
            """
        )

    # intake dedupe
    def is_seen(self, key):
        return self.db.execute("SELECT 1 FROM seen WHERE key=?", (key,)).fetchone() is not None

    def mark_seen(self, key, request_id):
        self.db.execute("INSERT OR REPLACE INTO seen VALUES (?,?,?)", (key, request_id, now_iso()))
        self.db.commit()

    # requests
    def add_request(self, r):
        self.db.execute("INSERT INTO requests VALUES (?,?,?,?)", (r.id, r.status.value, r.created_at, json.dumps(r.to_dict())))
        self.db.commit()

    def get_request(self, request_id):
        row = self.db.execute("SELECT data FROM requests WHERE id=?", (request_id,)).fetchone()
        return Request.from_dict(json.loads(row[0])) if row else None

    def list_requests(self, statuses=None):
        if statuses:
            marks = ",".join("?" * len(statuses))
            rows = self.db.execute(
                f"SELECT data FROM requests WHERE status IN ({marks}) ORDER BY created_at", tuple(s.value for s in statuses)
            ).fetchall()
        else:
            rows = self.db.execute("SELECT data FROM requests ORDER BY created_at").fetchall()
        return [Request.from_dict(json.loads(r[0])) for r in rows]

    def update_request(self, r):
        r.updated_at = now_iso()
        self.db.execute("UPDATE requests SET status=?, data=? WHERE id=?", (r.status.value, json.dumps(r.to_dict()), r.id))
        self.db.commit()

    # hand-offs
    def add_handoff(self, h):
        self.db.execute(
            "INSERT INTO handoffs VALUES (?,?,?,?,?)", (h.id, h.target, h.status, h.created_at, json.dumps(h.to_dict()))
        )
        self.db.commit()

    def get_handoff(self, handoff_id):
        row = self.db.execute("SELECT data FROM handoffs WHERE id=?", (handoff_id,)).fetchone()
        return Handoff.from_dict(json.loads(row[0])) if row else None

    def list_handoffs(self, target=None, status=None):
        q, args = "SELECT data FROM handoffs WHERE 1=1", []
        if target:
            q, args = q + " AND target=?", [*args, target]
        if status:
            q, args = q + " AND status=?", [*args, status]
        rows = self.db.execute(q + " ORDER BY created_at", tuple(args)).fetchall()
        return [Handoff.from_dict(json.loads(r[0])) for r in rows]

    def update_handoff(self, h):
        h.updated_at = now_iso()
        self.db.execute("UPDATE handoffs SET status=?, data=? WHERE id=?", (h.status, json.dumps(h.to_dict()), h.id))
        self.db.commit()


    # glossary proposals
    def add_term(self, g):
        self.db.execute("INSERT INTO glossary VALUES (?,?,?,?)", (g.id, g.status, g.created_at, json.dumps(g.to_dict())))
        self.db.commit()

    def get_term(self, term_id):
        row = self.db.execute("SELECT data FROM glossary WHERE id=?", (term_id,)).fetchone()
        return GlossaryTerm.from_dict(json.loads(row[0])) if row else None

    def list_terms(self, status=None):
        q, args = "SELECT data FROM glossary", ()
        if status:
            q, args = q + " WHERE status=?", (status,)
        return [GlossaryTerm.from_dict(json.loads(r[0])) for r in self.db.execute(q + " ORDER BY created_at", args).fetchall()]

    def update_term(self, g):
        self.db.execute("UPDATE glossary SET status=?, data=? WHERE id=?", (g.status, json.dumps(g.to_dict()), g.id))
        self.db.commit()

    # lesson proposals (weekly review) and the notes that the review ran
    def add_lesson(self, x):
        self.db.execute("INSERT INTO lessons VALUES (?,?,?,?)", (x.id, x.status, x.created_at, json.dumps(x.to_dict())))
        self.db.commit()

    def get_lesson(self, lesson_id):
        row = self.db.execute("SELECT data FROM lessons WHERE id=?", (lesson_id,)).fetchone()
        return LessonProposal.from_dict(json.loads(row[0])) if row else None

    def list_lessons(self, status=None):
        q, args = "SELECT data FROM lessons", ()
        if status:
            q, args = q + " WHERE status=?", (status,)
        return [LessonProposal.from_dict(json.loads(r[0])) for r in self.db.execute(q + " ORDER BY created_at", args).fetchall()]

    def update_lesson(self, x):
        self.db.execute("UPDATE lessons SET status=?, data=? WHERE id=?", (x.status, json.dumps(x.to_dict()), x.id))
        self.db.commit()


class AzureTableAnaStore:
    """Uses managed identity unless AZURE_STORAGE_CONNECTION_STRING is set (same as inbox-agent)."""

    def __init__(self, s: AnaSettings):
        from azure.data.tables import TableServiceClient

        if s.azure_storage_connection_string:
            svc = TableServiceClient.from_connection_string(s.azure_storage_connection_string)
        else:
            from azure.identity import DefaultAzureCredential

            svc = TableServiceClient(endpoint=s.azure_storage_table_endpoint, credential=DefaultAzureCredential())
        p = s.ana_table_prefix
        self.seen = svc.create_table_if_not_exists(f"{p}seen")
        self.requests = svc.create_table_if_not_exists(f"{p}requests")
        self.handoffs = svc.create_table_if_not_exists(f"{p}handoffs")
        self.glossary = svc.create_table_if_not_exists(f"{p}glossary")
        self.lessons = svc.create_table_if_not_exists(f"{p}lessons")

    @staticmethod
    def _rk(key: str) -> str:
        return key.translate(str.maketrans({"/": "_", "\\": "_", "#": "_", "?": "_"}))[:1000]

    def _get(self, table, pk, rk):
        from azure.core.exceptions import ResourceNotFoundError

        try:
            return table.get_entity(pk, rk)
        except ResourceNotFoundError:
            return None

    def is_seen(self, key):
        return self._get(self.seen, "s", self._rk(key)) is not None

    def mark_seen(self, key, request_id):
        self.seen.upsert_entity({"PartitionKey": "s", "RowKey": self._rk(key), "request_id": request_id})

    def _req_entity(self, r: Request) -> dict:
        return {"PartitionKey": "r", "RowKey": r.id, "status": r.status.value, "created_at": r.created_at, "data": json.dumps(r.to_dict())}

    def add_request(self, r):
        self.requests.create_entity(self._req_entity(r))

    def get_request(self, request_id):
        e = self._get(self.requests, "r", request_id)
        return Request.from_dict(json.loads(e["data"])) if e else None

    def list_requests(self, statuses=None):
        q = "PartitionKey eq 'r'"
        if statuses:
            q += " and (" + " or ".join(f"status eq '{s.value}'" for s in statuses) + ")"
        items = [Request.from_dict(json.loads(e["data"])) for e in self.requests.query_entities(q)]
        return sorted(items, key=lambda r: r.created_at)

    def update_request(self, r):
        r.updated_at = now_iso()
        self.requests.upsert_entity(self._req_entity(r))

    def _ho_entity(self, h: Handoff) -> dict:
        return {
            "PartitionKey": "h", "RowKey": h.id, "target": h.target, "status": h.status,
            "created_at": h.created_at, "data": json.dumps(h.to_dict()),
        }

    def add_handoff(self, h):
        self.handoffs.create_entity(self._ho_entity(h))

    def get_handoff(self, handoff_id):
        e = self._get(self.handoffs, "h", handoff_id)
        return Handoff.from_dict(json.loads(e["data"])) if e else None

    def list_handoffs(self, target=None, status=None):
        q = "PartitionKey eq 'h'"
        if target:
            q += f" and target eq '{target}'"
        if status:
            q += f" and status eq '{status}'"
        items = [Handoff.from_dict(json.loads(e["data"])) for e in self.handoffs.query_entities(q)]
        return sorted(items, key=lambda h: h.created_at)

    def update_handoff(self, h):
        h.updated_at = now_iso()
        self.handoffs.upsert_entity(self._ho_entity(h))


    def _term_entity(self, g: GlossaryTerm) -> dict:
        return {"PartitionKey": "g", "RowKey": g.id, "status": g.status, "created_at": g.created_at, "data": json.dumps(g.to_dict())}

    def add_term(self, g):
        self.glossary.create_entity(self._term_entity(g))

    def get_term(self, term_id):
        e = self._get(self.glossary, "g", term_id)
        return GlossaryTerm.from_dict(json.loads(e["data"])) if e else None

    def list_terms(self, status=None):
        q = "PartitionKey eq 'g'" + (f" and status eq '{status}'" if status else "")
        return sorted((GlossaryTerm.from_dict(json.loads(e["data"])) for e in self.glossary.query_entities(q)), key=lambda g: g.created_at)

    def update_term(self, g):
        self.glossary.upsert_entity(self._term_entity(g))

    def _lesson_entity(self, x: LessonProposal) -> dict:
        return {"PartitionKey": "l", "RowKey": x.id, "status": x.status, "created_at": x.created_at, "data": json.dumps(x.to_dict())}

    def add_lesson(self, x):
        self.lessons.create_entity(self._lesson_entity(x))

    def get_lesson(self, lesson_id):
        e = self._get(self.lessons, "l", lesson_id)
        return LessonProposal.from_dict(json.loads(e["data"])) if e else None

    def list_lessons(self, status=None):
        q = "PartitionKey eq 'l'" + (f" and status eq '{status}'" if status else "")
        return sorted((LessonProposal.from_dict(json.loads(e["data"])) for e in self.lessons.query_entities(q)), key=lambda x: x.created_at)

    def update_lesson(self, x):
        self.lessons.upsert_entity(self._lesson_entity(x))


def get_ana_store(s: AnaSettings) -> AnaStore:
    if s.store_backend == "azure_table":
        return AzureTableAnaStore(s)
    return SqliteAnaStore(s.ana_sqlite_path)
