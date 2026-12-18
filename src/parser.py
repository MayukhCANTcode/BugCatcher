"""Crash report parser, validator, and duplicate detector."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from src.models import Report

REPORT_HEADER_RE = re.compile(r"^===\s*report\s+(\S+)\s*===$")
KEY_VALUE_RE = re.compile(r"^([a-zA-Z_][a-zA-Z0-9_]*):\s*(.*)$")
FRAME_LINE_RE = re.compile(r"^\s*at\s+[^\s(]+\([^)]*\)\s*$")
REQUIRED_FIELDS = ("time", "release", "device", "crashed")


@dataclass(frozen=True, slots=True)
class ParseResult:
    """Result of parsing a single report file."""

    reports: list[Report]
    total_blocks: int
    valid_count: int
    duplicate_count: int
    invalid_count: int


def _split_blocks(lines: list[str]) -> list[list[str]]:
    """Split file lines into raw report blocks delimited by '=== ... ===' headers."""
    blocks: list[list[str]] = []
    current: list[str] | None = None

    for raw_line in lines:
        line = raw_line.rstrip("\r\n")
        if line.startswith("=== ") and line.endswith(" ==="):
            if current is not None:
                blocks.append(current)
            current = [line]
        elif current is not None:
            current.append(line)

    if current is not None:
        blocks.append(current)

    return blocks


def _parse_timestamp(value: str) -> datetime | None:
    """Parse an ISO-8601 timestamp string, returning None if invalid."""
    if not value:
        return None
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        return datetime.fromisoformat(normalized)
    except ValueError:
        return None


def _parse_crashed(value: str) -> bool | None:
    """Parse 'yes' or 'no' into a boolean, returning None otherwise."""
    lowered = value.strip().lower()
    if lowered == "yes":
        return True
    if lowered == "no":
        return False
    return None


def _parse_block(block: list[str]) -> Report | None:
    """Parse and validate a single report block. Returns None if invalid."""
    if not block:
        return None

    header_match = REPORT_HEADER_RE.match(block[0])
    if not header_match:
        return None
    report_id = header_match.group(1)

    fields: dict[str, str] = {}
    trace_lines: list[str] = []
    in_trace = False

    for line in block[1:]:
        if not in_trace:
            if not line.strip():
                in_trace = True
                continue
            kv_match = KEY_VALUE_RE.match(line)
            if kv_match:
                fields[kv_match.group(1)] = kv_match.group(2).strip()
            else:
                in_trace = True
                trace_lines.append(line)
        else:
            trace_lines.append(line)

    if any(not fields.get(req) for req in REQUIRED_FIELDS):
        return None

    timestamp = _parse_timestamp(fields["time"])
    if timestamp is None:
        return None

    crashed = _parse_crashed(fields["crashed"])
    if crashed is None:
        return None

    # Trim leading/trailing blank lines from stack trace while preserving internal structure
    while trace_lines and not trace_lines[0].strip():
        trace_lines.pop(0)
    while trace_lines and not trace_lines[-1].strip():
        trace_lines.pop()

    if not trace_lines or not any(FRAME_LINE_RE.match(l) for l in trace_lines):
        return None

    user_raw = fields.get("user", "").strip()
    user_id = user_raw if user_raw else None

    return Report(
        report_id=report_id,
        timestamp=timestamp,
        release=fields["release"],
        user_id=user_id,
        device=fields["device"],
        crashed=crashed,
        stack_trace="\n".join(trace_lines),
    )


def parse_lines(lines: list[str], seen_ids: set[str] | None = None) -> ParseResult:
    """Parse report lines, validate each block, and filter duplicates.

    Reports are validated before checking for duplicates. Valid report IDs are
    added to `seen_ids` (if provided) so consecutive calls detect cross-file
    duplicates.
    """
    if seen_ids is None:
        seen_ids = set()

    blocks = _split_blocks(lines)
    reports: list[Report] = []
    duplicate_count = 0
    invalid_count = 0

    for block in blocks:
        report = _parse_block(block)
        if report is None:
            invalid_count += 1
            continue

        if report.report_id in seen_ids:
            duplicate_count += 1
            continue

        seen_ids.add(report.report_id)
        reports.append(report)

    return ParseResult(
        reports=reports,
        total_blocks=len(blocks),
        valid_count=len(reports),
        duplicate_count=duplicate_count,
        invalid_count=invalid_count,
    )


def parse_file(path: str | Path, seen_ids: set[str] | None = None) -> ParseResult:
    """Read and parse a crash report file."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    return parse_lines(text.splitlines(), seen_ids=seen_ids)

