from __future__ import annotations

from fastapi import Request

from factory_api.services.platform import Platform


def platform(request: Request) -> Platform:
    return request.app.state.platform
