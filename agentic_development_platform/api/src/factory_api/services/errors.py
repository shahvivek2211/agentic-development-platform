"""Errors the API turns into HTTP status codes."""

from __future__ import annotations


class PlatformError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message
