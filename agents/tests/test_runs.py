import threading
import time

from inbox_agent.runs import RunCoordinator


def wait_until(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def blocking_coordinator():
    """A coordinator whose runs block until the test releases them, counting each run."""
    gate, started, count = threading.Event(), threading.Event(), {"n": 0}

    def run():
        count["n"] += 1
        started.set()
        gate.wait(3)

    return RunCoordinator("test", run), gate, started, count


def test_run_now_while_idle_starts_at_once():
    rc, gate, started, count = blocking_coordinator()
    r = rc.request()
    assert r["started"] is True and r["queued"] is False
    assert started.wait(2) and rc.status()["running"] is True and rc.status()["trigger"] == "manual"
    gate.set()
    assert wait_until(lambda: not rc.status()["running"])
    assert count["n"] == 1 and rc.status()["last_finished_at"]


def test_run_now_during_a_run_queues_exactly_one_follow_up():
    rc, gate, started, count = blocking_coordinator()
    rc.request()
    assert started.wait(2)
    first = rc.request()
    second = rc.request()  # several clicks still give one follow-up run
    assert first["started"] is False and first["queued"] is True and "starts as soon as" in first["note"]
    assert second["queued"] is True and "already queued" in second["note"]
    assert rc.status()["queued_next"] is True
    gate.set()  # finish the first run: the queued one starts by itself, no poll needed
    assert wait_until(lambda: count["n"] == 2 and not rc.status()["running"])
    time.sleep(0.05)
    assert count["n"] == 2 and rc.status()["queued_next"] is False


def test_scheduler_tick_during_a_run_is_skipped_not_queued():
    rc, gate, started, count = blocking_coordinator()
    rc.request()
    assert started.wait(2)
    rc.tick()  # returns at once: skipped
    assert rc.status()["queued_next"] is False
    gate.set()
    assert wait_until(lambda: not rc.status()["running"])
    assert count["n"] == 1


def test_failed_run_does_not_block_later_runs():
    calls = []

    def boom():
        calls.append(1)
        raise RuntimeError("LLM down")

    rc = RunCoordinator("test", boom)
    rc.tick()
    rc.tick()
    assert len(calls) == 2 and rc.status()["running"] is False


def test_current_item_is_reported_and_cleared():
    seen = []
    rc = RunCoordinator("test", lambda: (rc.set_current("REQ-1"), seen.append(rc.status()["current"])))
    rc.tick()
    assert seen == ["REQ-1"] and rc.status()["current"] is None


def test_ana_and_iris_api_report_and_queue_runs(monkeypatch):
    from fastapi.testclient import TestClient

    import analyst_agent.api as ana_api
    import inbox_agent.api as iris_api

    for mod in (ana_api, iris_api):
        rc, gate, started, count = blocking_coordinator()
        monkeypatch.setattr(mod, "runs", rc)
        mod.app.dependency_overrides[mod.require_key] = lambda: None
        try:
            c = TestClient(mod.app)  # no `with`: the lifespan (real settings, scheduler) is not started
            assert c.get("/run").json()["running"] is False
            assert c.post("/run").json()["started"] is True and started.wait(2)
            queued = c.post("/run").json()
            assert queued["started"] is False and queued["queued"] is True
            assert c.get("/run").json()["queued_next"] is True
            gate.set()
            assert wait_until(lambda c=count, r=rc: c["n"] == 2 and not r.status()["running"])
        finally:
            mod.app.dependency_overrides.clear()
