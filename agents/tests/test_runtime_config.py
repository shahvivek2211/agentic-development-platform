"""Settings saved from Agentic Development Platform: load order, validation, secrets, and the /config endpoints."""

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PROMPTS = Path(__file__).resolve().parents[1] / "prompts"


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A clean working folder (no .env) with only what the agents need to start."""
    monkeypatch.chdir(tmp_path)
    shutil.copytree(PROMPTS, tmp_path / "prompts")
    for k, v in {
        "SQLITE_PATH": str(tmp_path / "data" / "iris.db"),
        "ANA_SQLITE_PATH": str(tmp_path / "data" / "ana.db"),
        "API_KEY": "k",
        "OUTLOOK_ENABLED": "false",
        "HUBSPOT_ENABLED": "false",
        "SCHEDULER_ENABLED": "false",
        "OUTLOOK_MAILBOXES": "env@platform.example",
        "ANTHROPIC_API_KEY": "sk-secret",
    }.items():
        monkeypatch.setenv(k, v)
    from analyst_agent.config import get_ana_settings
    from inbox_agent.config import get_settings

    get_settings.cache_clear()
    get_ana_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()
    get_ana_settings.cache_clear()


def _field(desc, key):
    return next(f for f in desc["fields"] if f["key"] == key)


def test_describe_shows_sources_and_masks_secrets(env):
    from inbox_agent.runtime_config import iris_config

    d = iris_config().describe()
    assert not (env / "data" / "iris.db").exists()  # reading never creates the database
    mb = _field(d, "outlook_mailboxes")
    assert (mb["value"], mb["source"], mb["type"]) == ("env@platform.example", "env", "text")
    assert _field(d, "max_emails_per_run")["source"] == "default"
    assert _field(d, "llm_provider")["options"] == ["anthropic", "azure_openai"]
    secret = _field(d, "anthropic_api_key")
    assert secret["kind"] == "secret" and secret["is_set"] is True and secret["value"] is None
    assert "sk-secret" not in str(d)
    assert _field(d, "store_backend")["kind"] == "readonly"


def test_saved_value_wins_over_env_and_reset_goes_back(env):
    from inbox_agent.config import Settings, get_settings
    from inbox_agent.runtime_config import iris_config

    cfg = iris_config()
    changed = cfg.update({"outlook_mailboxes": "ui@platform.example", "max_emails_per_run": "7", "dry_run": True}, "Alex")
    assert sorted(changed) == ["dry_run", "max_emails_per_run", "outlook_mailboxes"]
    s = cfg.load()
    assert (s.outlook_mailboxes, s.max_emails_per_run, s.dry_run) == ("ui@platform.example", 7, True)
    assert get_settings().mailboxes == ["ui@platform.example"]
    assert Settings().outlook_mailboxes == "env@platform.example"  # .env itself is untouched
    f = _field(cfg.describe(), "outlook_mailboxes")
    assert (f["source"], f["env_value"], f["updated_by"]) == ("ui", "env@platform.example", "Alex")
    assert cfg.update({"max_emails_per_run": 7}, "Alex") == []  # same value = no change

    cfg.update({"outlook_mailboxes": None}, "Alex")
    assert cfg.load().outlook_mailboxes == "env@platform.example"


def test_rejects_secrets_startup_settings_and_bad_values(env):
    from inbox_agent.runtime_config import iris_config

    cfg = iris_config()
    for key in ("anthropic_api_key", "store_backend", "api_key", "nope"):
        with pytest.raises(ValueError, match="cannot be changed"):
            cfg.update({key: "x"}, "Alex")
    with pytest.raises(ValueError, match="max_emails_per_run"):
        cfg.update({"max_emails_per_run": "lots"}, "Alex")
    with pytest.raises(ValueError, match="llm_provider"):
        cfg.update({"llm_provider": "other"}, "Alex")
    assert cfg.load().max_emails_per_run == 25


def test_overrides_can_be_turned_off(env, monkeypatch):
    from inbox_agent.runtime_config import iris_config

    iris_config().update({"max_emails_per_run": 3}, "Alex")
    monkeypatch.setenv("CONFIG_OVERRIDES_ENABLED", "false")
    assert iris_config().load().max_emails_per_run == 25
    with pytest.raises(ValueError, match="turned off"):
        iris_config().update({"max_emails_per_run": 4}, "Alex")


def test_iris_config_endpoints_swap_the_agent(env):
    from inbox_agent import api

    with TestClient(api.app) as c:
        assert c.get("/config").status_code == 401
        h = {"X-API-Key": "k"}
        before = api.agent()
        r = c.put("/config", headers=h, json={"values": {"dry_run": True, "outlook_lookback_minutes": 60}, "updated_by": "Alex"})
        assert r.status_code == 200, r.text
        assert sorted(r.json()["changed"]) == ["dry_run", "outlook_lookback_minutes"]
        assert api.agent() is not before and api.agent().s.dry_run is True
        assert api.agent().store is before.store
        assert c.put("/config", headers=h, json={"values": {"api_key": "x"}}).status_code == 422
        d = c.get("/config", headers=h).json()
        assert _field(d, "outlook_lookback_minutes")["value"] == 60


def test_ana_config_is_separate_from_iris(env):
    from analyst_agent import api
    from inbox_agent.runtime_config import iris_config

    with TestClient(api.app) as c:
        h = {"X-API-Key": "k"}
        d = c.get("/config", headers=h).json()
        assert d["agent"] == "analyst" and "Work items (Azure DevOps)" in d["groups"]
        assert _field(d, "ana_ado_pat")["kind"] == "secret"
        r = c.put("/config", headers=h, json={"values": {"dry_run": True, "ana_ado_type_story_bug": "Story Bug 2",
                                                         "ana_product_repo_path": "C:\\Product"}, "updated_by": "Alex"})
        assert r.status_code == 200, r.text
        assert api.agent().s.ana_ado_type_story_bug == "Story Bug 2" and api.agent().s.dry_run is True
        r = c.put("/config", headers=h, json={"values": {"ana_product_repo_path": ""}})
        assert r.status_code == 200 and api.agent().s.ana_product_repo_path is None
        assert c.put("/config", headers=h, json={"values": {"outlook_mailboxes": "x"}}).status_code == 422  # inbox-agent-only
    assert iris_config().load().dry_run is False  # analyst-agent's change does not touch inbox-agent


def test_every_setting_has_a_tooltip(env):
    from analyst_agent.runtime_config import ana_config
    from inbox_agent.runtime_config import iris_config

    for cfg in (iris_config(), ana_config()):
        for f in cfg.describe()["fields"]:
            info = f["info"]
            assert info.get("what") and info.get("why") and info.get("how"), f"{cfg.agent}.{f['key']} needs what / why / how"
