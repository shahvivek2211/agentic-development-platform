"""State: which items were read, the items inbox-agent read (and pushed to Agentic Development Platform), and the queue of
reply drafts awaiting approval (drafts exist only after a human asked for one).

* sqlite       – local default (data/inbox_agent.db)
* azure_table  – Azure Table Storage, used when running on Azure
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Protocol

from inbox_agent.config import Settings
from inbox_agent.models import DraftStatus, InboundItem, PendingDraft


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store(Protocol):
    def is_processed(self, key: str) -> bool: ...
    def mark_processed(self, key: str, outcome: str) -> None: ...
    def add_draft(self, d: PendingDraft) -> None: ...
    def get_draft(self, draft_id: str) -> PendingDraft | None: ...
    def list_drafts(self, status: DraftStatus | None = DraftStatus.PENDING) -> list[PendingDraft]: ...
    def update_draft(self, d: PendingDraft) -> None: ...
    def add_item(self, i: InboundItem) -> None: ...
    def get_item(self, item_id: str) -> InboundItem | None: ...
    def list_items(self, unpushed_only: bool = False, limit: int = 500) -> list[InboundItem]: ...
    def update_item(self, i: InboundItem) -> None: ...


class SqliteStore:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS processed (key TEXT PRIMARY KEY, outcome TEXT, at TEXT);
            CREATE TABLE IF NOT EXISTS drafts (id TEXT PRIMARY KEY, status TEXT, created_at TEXT, data TEXT);
            CREATE TABLE IF NOT EXISTS items (id TEXT PRIMARY KEY, pushed INTEGER, created_at TEXT, data TEXT);
            """
        )

    def is_processed(self, key):
        return self.db.execute("SELECT 1 FROM processed WHERE key=?", (key,)).fetchone() is not None

    def mark_processed(self, key, outcome):
        self.db.execute("INSERT OR REPLACE INTO processed VALUES (?,?,?)", (key, outcome, _now()))
        self.db.commit()

    def add_draft(self, d):
        self.db.execute(
            "INSERT INTO drafts VALUES (?,?,?,?)", (d.id, d.status.value, d.created_at, json.dumps(d.to_dict()))
        )
        self.db.commit()

    def get_draft(self, draft_id):
        row = self.db.execute("SELECT data FROM drafts WHERE id=?", (draft_id,)).fetchone()
        return PendingDraft.from_dict(json.loads(row[0])) if row else None

    def list_drafts(self, status=DraftStatus.PENDING):
        if status is None:
            rows = self.db.execute("SELECT data FROM drafts ORDER BY created_at DESC").fetchall()
        else:
            rows = self.db.execute(
                "SELECT data FROM drafts WHERE status=? ORDER BY created_at DESC", (status.value,)
            ).fetchall()
        return [PendingDraft.from_dict(json.loads(r[0])) for r in rows]

    def update_draft(self, d):
        d.updated_at = _now()
        self.db.execute(
            "UPDATE drafts SET status=?, data=? WHERE id=?", (d.status.value, json.dumps(d.to_dict()), d.id)
        )
        self.db.commit()


    def add_item(self, i):
        self.db.execute("INSERT INTO items VALUES (?,?,?,?)", (i.id, int(bool(i.pushed_at)), i.created_at, json.dumps(i.to_dict())))
        self.db.commit()

    def get_item(self, item_id):
        row = self.db.execute("SELECT data FROM items WHERE id=?", (item_id,)).fetchone()
        return InboundItem.from_dict(json.loads(row[0])) if row else None

    def list_items(self, unpushed_only=False, limit=500):
        where = " WHERE pushed=0" if unpushed_only else ""
        rows = self.db.execute(f"SELECT data FROM items{where} ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [InboundItem.from_dict(json.loads(r[0])) for r in rows]

    def update_item(self, i):
        self.db.execute("UPDATE items SET pushed=?, data=? WHERE id=?", (int(bool(i.pushed_at)), json.dumps(i.to_dict()), i.id))
        self.db.commit()


class AzureTableStore:
    """Three tables: <prefix>processed, <prefix>drafts and <prefix>items. Uses managed identity unless a
    connection string is provided."""

    def __init__(self, s: Settings):
        from azure.data.tables import TableServiceClient

        if s.azure_storage_connection_string:
            svc = TableServiceClient.from_connection_string(s.azure_storage_connection_string)
        else:
            from azure.identity import DefaultAzureCredential

            svc = TableServiceClient(endpoint=s.azure_storage_table_endpoint, credential=DefaultAzureCredential())
        self.processed = svc.create_table_if_not_exists(f"{s.azure_table_prefix}processed")
        self.drafts = svc.create_table_if_not_exists(f"{s.azure_table_prefix}drafts")
        self.items = svc.create_table_if_not_exists(f"{s.azure_table_prefix}items")

    @staticmethod
    def _rk(key: str) -> str:
        # RowKey cannot contain / \ # ?
        return key.translate(str.maketrans({"/": "_", "\\": "_", "#": "_", "?": "_"}))[:1000]

    def is_processed(self, key):
        from azure.core.exceptions import ResourceNotFoundError

        try:
            self.processed.get_entity("p", self._rk(key))
            return True
        except ResourceNotFoundError:
            return False

    def mark_processed(self, key, outcome):
        self.processed.upsert_entity({"PartitionKey": "p", "RowKey": self._rk(key), "outcome": outcome})

    def _entity(self, d: PendingDraft) -> dict:
        return {
            "PartitionKey": "d",
            "RowKey": d.id,
            "status": d.status.value,
            "created_at": d.created_at,
            "data": json.dumps(d.to_dict()),
        }

    def add_draft(self, d):
        self.drafts.create_entity(self._entity(d))

    def get_draft(self, draft_id):
        from azure.core.exceptions import ResourceNotFoundError

        try:
            e = self.drafts.get_entity("d", draft_id)
        except ResourceNotFoundError:
            return None
        return PendingDraft.from_dict(json.loads(e["data"]))

    def list_drafts(self, status=DraftStatus.PENDING):
        q = "PartitionKey eq 'd'" + (f" and status eq '{status.value}'" if status else "")
        items = [PendingDraft.from_dict(json.loads(e["data"])) for e in self.drafts.query_entities(q)]
        return sorted(items, key=lambda d: d.created_at, reverse=True)

    def update_draft(self, d):
        d.updated_at = _now()
        self.drafts.upsert_entity(self._entity(d))


    def _item_entity(self, i: InboundItem) -> dict:
        return {"PartitionKey": "i", "RowKey": i.id, "pushed": bool(i.pushed_at), "created_at": i.created_at, "data": json.dumps(i.to_dict())}

    def add_item(self, i):
        self.items.create_entity(self._item_entity(i))

    def get_item(self, item_id):
        from azure.core.exceptions import ResourceNotFoundError

        try:
            e = self.items.get_entity("i", item_id)
        except ResourceNotFoundError:
            return None
        return InboundItem.from_dict(json.loads(e["data"]))

    def list_items(self, unpushed_only=False, limit=500):
        q = "PartitionKey eq 'i'" + (" and pushed eq false" if unpushed_only else "")
        items = [InboundItem.from_dict(json.loads(e["data"])) for e in self.items.query_entities(q)]
        return sorted(items, key=lambda i: i.created_at, reverse=True)[:limit]

    def update_item(self, i):
        self.items.upsert_entity(self._item_entity(i))


def get_store(s: Settings) -> Store:
    if s.store_backend == "azure_table":
        return AzureTableStore(s)
    return SqliteStore(s.sqlite_path)
