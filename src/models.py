"""Data models for parsed crash reports."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class Report:
    """Represents a single validated crash or caught-error report."""

    report_id: str
    timestamp: datetime
    release: str
    user_id: str | None
    device: str
    crashed: bool
    stack_trace: str

