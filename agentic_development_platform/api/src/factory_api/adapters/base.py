"""Adapter contract: turns one agent's raw API data into the platform's unified views.

To add coding-agent, testing-agent, data-agent or a shared tool later: write a client (clients/), write an Adapter subclass here,
and add one line to services/registry.py. No screen changes are needed.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from factory_api.schemas.views import (
    ApprovalDetail,
    DecisionBody,
    Kind,
    LogEntry,
    NewRequestBody,
    NextItem,
    PastRun,
    ReleaseView,
    RequestView,
    RunInfo,
    Task,
)

ROLE_NAMES = {"dev": "Developer", "qa": "QA", "ba": "BA", "de": "Data Engineer"}


@dataclass(frozen=True)
class AgentSpec:
    id: str
    name: str
    kind: str
    roles: list[str] = field(default_factory=list)
    is_agent: bool = True

    @property
    def initial(self) -> str:
        return self.name[0].upper()


def parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def seconds_between(a: str | None, b: str | None) -> int | None:
    x, y = parse_ts(a), parse_ts(b)
    if not x or not y:
        return None
    if x.tzinfo is None or y.tzinfo is None:
        x, y = x.replace(tzinfo=None), y.replace(tzinfo=None)
    return max(0, int((y - x).total_seconds()))


class Adapter(ABC):
    spec: AgentSpec
    ttl = 3.0  # seconds to reuse raw data within one page load

    def __init__(self) -> None:
        self._cache: dict[str, tuple[float, Any]] = {}

    def cached(self, key: str, fn: Callable[[], Any], ttl: float | None = None) -> Any:
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < (self.ttl if ttl is None else ttl):
            return hit[1]
        value = fn()
        self._cache[key] = (time.monotonic(), value)
        return value

    def invalidate(self) -> None:
        self._cache.clear()

    # --- required ---
    @abstractmethod
    def healthy(self) -> bool: ...

    @abstractmethod
    def approvals(self) -> list[ApprovalDetail]:
        """Items waiting for a Human, with full detail."""

    @abstractmethod
    def tasks(self, max_slots: int) -> list[Task]:
        """Work in flight (at most max_slots)."""

    @abstractmethod
    def past(self) -> list[PastRun]: ...

    @abstractmethod
    def upcoming(self) -> list[NextItem]: ...

    @abstractmethod
    def events(self) -> list[LogEntry]: ...

    @abstractmethod
    def decide(self, approval: ApprovalDetail, body: DecisionBody, reviewer: str) -> tuple[str, float | None]:
        """Carry out a Human's decision in the agent. Returns (verdict, edit_ratio)."""

    @abstractmethod
    def run_now(self) -> dict: ...

    # --- optional ---
    def run_state(self) -> RunInfo | None:
        """The agent's GET /run, or None if it does not report one (older agent version, demo without it, unreachable)."""
        client = getattr(self, "client", None)
        if client is None or not hasattr(client, "run_status"):
            return None
        try:
            return RunInfo(**self.cached("run", client.run_status, ttl=1.0))  # short: the live view polls every 2 s
        except Exception:  # noqa: BLE001 - run state is a nice-to-have; never break a page for it
            return None

    def requests(self) -> list[RequestView]:
        return []

    def create_request(self, body: NewRequestBody, reviewer: str) -> RequestView:
        raise NotImplementedError(f"{self.spec.name} does not take new requests")

    def releases(self) -> list[ReleaseView]:
        return []

    def queued_count(self) -> int:
        return len(self.upcoming())

    def config(self) -> dict:
        """The agent's editable settings (its GET /config)."""
        client = getattr(self, "client", None)
        if client is None or not hasattr(client, "get_config"):
            raise NotImplementedError(f"{self.spec.name} has no settings page")
        return client.get_config()

    def update_config(self, values: dict, reviewer: str) -> dict:
        client = getattr(self, "client", None)
        if client is None or not hasattr(client, "update_config"):
            raise NotImplementedError(f"{self.spec.name} has no settings page")
        try:
            return client.update_config(values, reviewer)
        finally:
            self.invalidate()


def chip_for(result: str) -> Kind:
    r = result.lower()
    if "fail" in r or "error" in r:
        return "error"
    if "wait" in r or "rework" in r or "sent back" in r or "queued" in r:
        return "waiting"
    if "running" in r:
        return "running"
    return "done"
