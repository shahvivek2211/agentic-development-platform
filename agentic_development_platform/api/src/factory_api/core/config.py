"""Settings. Read from env / .env only (prefix FACTORY_). Never hard-code credentials."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FACTORY_", env_file=".env", extra="ignore")

    mode: Literal["live", "demo"] = "live"
    database_url: str = "sqlite:///./data/factory.db"  # use postgresql+psycopg://... on Azure
    api_key: str = ""  # the web app sends this as X-API-Key; required unless mode=demo
    intake_api_key: str = ""  # inbox-agent sends this as X-API-Key to /api/intake (FACTORY_INTAKE_API_KEY); only that route accepts it
    agents: str = "analyst,iris,data"  # comma-separated ids from the registry (analyst = analyst-agent, iris = inbox-agent, data = data-agent)
    max_slots: int = 3  # parallel tasks per agent shown on the overview

    # Files attached to a request (images, documents). local = a folder (this PC); azure_blob = a Blob container (Azure).
    files_backend: Literal["local", "azure_blob"] = "local"
    files_dir: str = "./data/attachments"  # local backend only
    azure_blob_endpoint: str = ""  # azure_blob: https://<storage account>.blob.core.windows.net (managed identity; AZURE_CLIENT_ID picks it)
    azure_blob_container: str = "attachments"
    attachment_max_bytes: int = 2 * 1024 * 1024  # per file; analyst-agent refuses larger ones too
    attachment_max_files: int = 6  # per request

    ana_url: str = "http://localhost:8001"
    ana_api_key: str = ""
    iris_url: str = "http://localhost:8000"
    iris_api_key: str = ""
    dita_url: str = "http://localhost:8002"
    dita_api_key: str = ""
    http_timeout: float = 10.0

    @property
    def enabled_agents(self) -> list[str]:
        return [a.strip() for a in self.agents.split(",") if a.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
