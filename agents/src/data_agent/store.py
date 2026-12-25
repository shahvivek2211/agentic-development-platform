"""data-agent's store: request records and the audit log of applied changes.

* sqlite       – local default (data/data_agent.db), separate from inbox-agent's and analyst-agent's databases
* azure_table  – Azure Table Storage (tables <DITA_TABLE_PREFIX>requests / audit)

STORE_BACKEND is shared with inbox-agent and analyst-agent, so all agents use the same kind of storage.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from typing import Protocol

from data_agent.config import DitaSettings
from data_agent.models import AuditEntry, Request, RequestStatus, now_iso


class DitaStore(Protocol):
    def add_request(self, r: Request) -> None: ...
    def get_request(self, request_id: str) -> Request | None: ...
    def list_requests(self, statuses: tuple[RequestStatus, ...] | None = None) -> list[Request]: ...
    def update_request(self, r: Request) -> None: ...
    def add_audit(self, a: AuditEntry) -> None: ...
    def list_audit(self, request_id: str | None = None) -> list[AuditEntry]: ...


class SqliteDitaStore:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, status TEXT, created_at TEXT, data TEXT);
            CREATE TABLE IF NOT EXISTS audit (id TEXT PRIMARY KEY, request_id TEXT, at TEXT, data TEXT);
            """
        )

    def add_request(self, r):
        with self._lock:
            self.db.execute("INSERT INTO requests VALUES (?,?,?,?)", (r.id, r.status.value, r.created_at, json.dumps(r.to_dict())))
            self.db.commit()

    def get_request(self, request_id):
        row = self.db.execute("SELECT data FROM requests WHERE id=?", (request_id,)).fetchone()
        return Request.from_dict(json.loads(row[0])) if row else None

    def list_requests(self, statuses=None):
        if statuses:
            marks = ",".join("?" * len(statuses))
            rows = self.db.execute(f"SELECT data FROM requests WHERE status IN ({marks}) ORDER BY created_at",
                                   tuple(s.value for s in statuses)).fetchall()
        else:
            rows = self.db.execute("SELECT data FROM requests ORDER BY created_at").fetchall()
        return [Request.from_dict(json.loads(r[0])) for r in rows]

    def update_request(self, r):
        r.updated_at = now_iso()
        with self._lock:
            self.db.execute("UPDATE requests SET status=?, data=? WHERE id=?", (r.status.value, json.dumps(r.to_dict()), r.id))
            self.db.commit()

    def add_audit(self, a):
        with self._lock:
            self.db.execute("INSERT INTO audit VALUES (?,?,?,?)", (a.id, a.request_id, a.at, json.dumps(a.to_dict())))
            self.db.commit()

    def list_audit(self, request_id=None):
        q, args = "SELECT data FROM audit", ()
        if request_id:
            q, args = q + " WHERE request_id=?", (request_id,)
        return [AuditEntry.from_dict(json.loads(r[0])) for r in self.db.execute(q + " ORDER BY at", args).fetchall()]


class AzureTableDitaStore:
    """Uses managed identity unless AZURE_STORAGE_CONNECTION_STRING is set (same as inbox-agent and analyst-agent)."""

    def __init__(self, s: DitaSettings):
        from azure.data.tables import TableServiceClient

        if s.azure_storage_connection_string:
            svc = TableServiceClient.from_connection_string(s.azure_storage_connection_string)
        else:
            from azure.identity import DefaultAzureCredential

            svc = TableServiceClient(endpoint=s.azure_storage_table_endpoint, credential=DefaultAzureCredential())
        p = s.dita_table_prefix
        self.requests = svc.create_table_if_not_exists(f"{p}requests")
        self.audit = svc.create_table_if_not_exists(f"{p}audit")

    def _get(self, table, pk, rk):
        from azure.core.exceptions import ResourceNotFoundError

        try:
            return table.get_entity(pk, rk)
        except ResourceNotFoundError:
            return None

    @staticmethod
    def _entity(r: Request) -> dict:
        return {"PartitionKey": "r", "RowKey": r.id, "status": r.status.value, "created_at": r.created_at, "data": json.dumps(r.to_dict())}

    def add_request(self, r):
        self.requests.create_entity(self._entity(r))

    def get_request(self, request_id):
        e = self._get(self.requests, "r", request_id)
        return Request.from_dict(json.loads(e["data"])) if e else None

    def list_requests(self, statuses=None):
        q = "PartitionKey eq 'r'"
        if statuses:
            q += " and (" + " or ".join(f"status eq '{s.value}'" for s in statuses) + ")"
        return sorted((Request.from_dict(json.loads(e["data"])) for e in self.requests.query_entities(q)), key=lambda r: r.created_at)

    def update_request(self, r):
        r.updated_at = now_iso()
        self.requests.upsert_entity(self._entity(r))

    def add_audit(self, a):
        self.audit.create_entity({"PartitionKey": a.request_id, "RowKey": a.id, "at": a.at, "data": json.dumps(a.to_dict())})

    def list_audit(self, request_id=None):
        q = f"PartitionKey eq '{request_id}'" if request_id else None
        items = [AuditEntry.from_dict(json.loads(e["data"])) for e in (self.audit.query_entities(q) if q else self.audit.list_entities())]
        return sorted(items, key=lambda a: a.at)


def get_dita_store(s: DitaSettings) -> DitaStore:
    if s.store_backend == "azure_table":
        return AzureTableDitaStore(s)
    return SqliteDitaStore(s.dita_sqlite_path)
