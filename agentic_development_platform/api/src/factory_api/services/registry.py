"""Agent registry: which agents exist and how to build their adapters.

Adding coding-agent/testing-agent/tools later = one RegistryEntry here (plus its client + adapter).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from factory_api.adapters.analyst import SPEC as ANA
from factory_api.adapters.analyst import AnalystAdapter
from factory_api.adapters.base import Adapter, AgentSpec
from factory_api.adapters.data import SPEC as DITA
from factory_api.adapters.data import DataAgentAdapter
from factory_api.adapters.inbox import SPEC as IRIS
from factory_api.adapters.inbox import InboxAdapter
from factory_api.clients.demo import DemoAna, DemoIris
from factory_api.clients.demo_data import DemoDataAgent
from factory_api.clients.http import HttpAnaClient, HttpDitaClient, HttpIrisClient
from factory_api.core.config import Settings


@dataclass(frozen=True)
class RegistryEntry:
    spec: AgentSpec
    live: Callable[[Settings], Adapter]
    demo: Callable[[Settings], Adapter]


REGISTRY: dict[str, RegistryEntry] = {
    ANA.id: RegistryEntry(
        ANA,
        live=lambda s: AnalystAdapter(HttpAnaClient(s.ana_url, s.ana_api_key, s.http_timeout)),
        demo=lambda s: AnalystAdapter(DemoAna()),
    ),
    IRIS.id: RegistryEntry(
        IRIS,
        live=lambda s: InboxAdapter(HttpIrisClient(s.iris_url, s.iris_api_key, s.http_timeout)),
        demo=lambda s: InboxAdapter(DemoIris()),
    ),
    DITA.id: RegistryEntry(
        DITA,
        live=lambda s: DataAgentAdapter(HttpDitaClient(s.dita_url, s.dita_api_key, s.http_timeout)),
        demo=lambda s: DataAgentAdapter(DemoDataAgent()),
    ),
    # "cora": RegistryEntry(CORA, live=..., demo=...),  # added when coding-agent is built
}


def build_adapters(settings: Settings) -> dict[str, Adapter]:
    out: dict[str, Adapter] = {}
    for agent_id in settings.enabled_agents:
        entry = REGISTRY.get(agent_id)
        if not entry:
            raise ValueError(f"Unknown agent '{agent_id}' in FACTORY_AGENTS. Known: {', '.join(REGISTRY)}")
        out[agent_id] = (entry.demo if settings.mode == "demo" else entry.live)(settings)
    return out
