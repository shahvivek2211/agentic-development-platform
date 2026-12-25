"""One run at a time per agent, shared by the scheduler and "Run now" (POST /run), used by inbox-agent and analyst-agent.

* Run now while idle  -> a run starts in the background at once.
* Run now while a run is going -> it is QUEUED, and one more run starts as soon as the current one finishes
  (several clicks still give one follow-up run). Nothing sent to the agent meanwhile has to wait for the next poll.
* Scheduler tick while a run is going -> skipped (the next tick comes anyway).

`status()` says whether a run is going, since when, why, which item it is on, and whether another run is queued,
so Agentic Development Platform can show "analyst-agent is planning…" instead of guessing.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime

log = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(UTC).isoformat()


class RunCoordinator:
    def __init__(self, name: str, run_fn: Callable[[], object]):
        self.name = name
        self.run_fn = run_fn  # looked up by the caller on every run, so a settings change swaps the agent in place
        self._guard = threading.Lock()
        self._running = False
        self._queued = False
        self._started_at: str | None = None
        self._trigger = ""
        self._current: str | None = None
        self._last_finished_at: str | None = None

    # ------------------------------------------------------------------ entry points
    def request(self) -> dict:
        """Run now (a person clicked it). Starts a run, or queues one if a run is already going."""
        with self._guard:
            if self._running:
                already = self._queued
                self._queued = True
                note = ("Another run is already queued; it starts as soon as the current run finishes."
                        if already else "A run is already in progress. Yours starts as soon as it finishes.")
                return {"started": False, "queued": True, **self._status_unlocked(), "note": note}
            self._begin("manual")
        threading.Thread(target=self._loop, name=f"{self.name}-run", daemon=True).start()
        return {"started": True, "queued": False, **self.status(), "note": "Run started. Results appear when it finishes."}

    def tick(self) -> None:
        """Scheduler interval. Runs in the scheduler's thread; skipped if a run is already going."""
        with self._guard:
            if self._running:
                log.info("%s: scheduled run skipped, a run is already in progress", self.name)
                return
            self._begin("schedule")
        self._loop()

    def set_current(self, ref: str | None) -> None:
        """The agent reports which item it is working on (shown in Agentic Development Platform)."""
        with self._guard:
            self._current = ref

    def status(self) -> dict:
        with self._guard:
            return self._status_unlocked()

    # ------------------------------------------------------------------ internals
    def _begin(self, trigger: str) -> None:  # call with _guard held
        self._running, self._trigger, self._started_at, self._current = True, trigger, _now(), None

    def _status_unlocked(self) -> dict:
        return {"running": self._running, "queued_next": self._queued, "started_at": self._started_at, "trigger": self._trigger,
                "current": self._current, "last_finished_at": self._last_finished_at}

    def _loop(self) -> None:
        while True:
            try:
                self.run_fn()
            except Exception:  # noqa: BLE001 - a failed run must not kill the scheduler or the thread silently
                log.exception("%s: run failed", self.name)
            with self._guard:
                self._last_finished_at, self._current = _now(), None
                if self._queued:  # someone clicked Run now during this run: go again straight away
                    self._queued = False
                    self._begin("manual (queued)")
                    log.info("%s: starting the queued run", self.name)
                    continue
                self._running, self._started_at, self._trigger = False, None, ""
                return


class ActivityLog:
    """What the agent is doing right now, step by step, for Agentic Development Platform's live view (like a chat UI showing
    "Thinking…", "Reading file X", "Searching Y"). In memory only, last `size` steps; thread-safe.

    A step starts as `active` and is finished with `done(...)` (or `fail(...)`), which sets `ended_at` and an optional
    short `detail` (e.g. "Found matches in 3 files", or the one-sentence thought the model gave). Texts are short,
    plain language, and never contain secrets: they are shown to reviewers in Agentic Development Platform."""

    def __init__(self, size: int = 300):
        self.size = size
        self._guard = threading.Lock()
        self._events: list[dict] = []
        self._seq = 0

    def start(self, request_id: str | None, kind: str, text: str, detail: str = "") -> int:
        """A step that takes time (an LLM call, a tool, a call to Azure DevOps). Returns its id for done()/fail()."""
        return self._add(request_id, kind, text, detail, "active")

    def note(self, request_id: str | None, kind: str, text: str, detail: str = "", status: str = "done") -> int:
        """A step that is over as soon as it is said ("Asked a question", "Plan ready for review")."""
        eid = self._add(request_id, kind, text, detail, status)
        if status != "active":
            self._finish(eid, status, None, None)
        return eid

    def done(self, eid: int, detail: str | None = None, text: str | None = None) -> None:
        self._finish(eid, "done", detail, text)

    def fail(self, eid: int, detail: str | None = None) -> None:
        self._finish(eid, "error", detail, None)

    def close_open(self, request_id: str | None = None, detail: str = "Stopped") -> None:
        """Finish anything still marked active (e.g. after an exception), so nothing spins forever."""
        with self._guard:
            for e in self._events:
                if e["status"] == "active" and (request_id is None or e["request_id"] == request_id):
                    e.update(status="error", ended_at=_now(), detail=e["detail"] or detail)

    def recent(self, limit: int = 60, request_id: str | None = None) -> list[dict]:
        with self._guard:
            ev = [e for e in self._events if request_id is None or e["request_id"] == request_id]
            return [dict(e) for e in ev[-limit:]]

    def _add(self, request_id, kind, text, detail, status) -> int:
        with self._guard:
            self._seq += 1
            self._events.append({"id": self._seq, "at": _now(), "ended_at": None, "request_id": request_id, "kind": kind,
                                 "text": " ".join(str(text).split())[:200], "detail": " ".join(str(detail).split())[:400],
                                 "status": status})
            del self._events[: -self.size]
            return self._seq

    def _finish(self, eid, status, detail, text) -> None:
        with self._guard:
            for e in reversed(self._events):
                if e["id"] == eid:
                    e["status"], e["ended_at"] = status, _now()
                    if detail is not None:
                        e["detail"] = " ".join(str(detail).split())[:400]
                    if text is not None:
                        e["text"] = " ".join(str(text).split())[:200]
                    return
