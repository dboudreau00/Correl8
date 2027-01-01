"""One exception for everything a person can be told about."""
from __future__ import annotations


class Refused(Exception):
    """A request that cannot be met. `reasons` are shown to the person, so they name the way out."""

    def __init__(self, status: int, message: str, reasons: list[str] | None = None, code: str = "refused"):
        super().__init__(message)
        self.status = status
        self.message = message
        self.reasons = reasons or []
        self.code = code


def not_found(what: str = "That record") -> Refused:
    return Refused(404, f"{what} does not exist, or you cannot open it.", code="not_found")


def invalid(message: str, reasons: list[str] | None = None) -> Refused:
    return Refused(400, message, reasons, code="invalid")


def conflict(message: str, reasons: list[str] | None = None) -> Refused:
    return Refused(409, message, reasons, code="conflict")
