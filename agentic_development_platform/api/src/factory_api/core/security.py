"""Service-to-service auth. The web app sends X-API-Key (+ X-Reviewer); the browser never calls this API."""

from __future__ import annotations

import secrets

from fastapi import Header, HTTPException, Request


def require_key(request: Request, x_api_key: str = Header(default="")) -> None:
    s = request.app.state.settings
    if not s.api_key:
        if s.mode == "demo":
            return  # local demo only
        raise HTTPException(503, "FACTORY_API_KEY is not configured")
    if not secrets.compare_digest(x_api_key, s.api_key):
        raise HTTPException(401, "Invalid or missing X-API-Key")


def reviewer(x_reviewer: str = Header(default="")) -> str:
    return x_reviewer.strip()[:120] or "Human"


def require_intake_key(request: Request, x_api_key: str = Header(default="")) -> None:
    """inbox-agent's own key, accepted only on /api/intake. It cannot approve, triage or change settings."""
    s = request.app.state.settings
    if not s.intake_api_key:
        if s.mode == "demo":
            return
        raise HTTPException(503, "FACTORY_INTAKE_API_KEY is not configured")
    if not secrets.compare_digest(x_api_key, s.intake_api_key):
        raise HTTPException(401, "Invalid or missing X-API-Key")
