"""Automated tests for crash report parsing, validation, and duplicate detection."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.models import Report
from src.parser import ParseResult, parse_file, parse_lines


def _make_report_text(
    report_id: str = "r_001",
    time: str = "2026-11-02T09:23:00Z",
    release: str = "1.0.0",
    user: str | None = "u_123",
    device: str = "Device X",
    crashed: str = "yes",
    trace: str = "java.lang.NullPointerException: boom\n\tat com.example.App.run(App.java:10)",
    header: str | None = None,
) -> str:
    lines = [header if header is not None else f"=== report {report_id} ==="]
    if time is not None:
        lines.append(f"time: {time}")
    if release is not None:
        lines.append(f"release: {release}")
    if user is not None:
        lines.append(f"user: {user}")
    if device is not None:
        lines.append(f"device: {device}")
    if crashed is not None:
        lines.append(f"crashed: {crashed}")
    lines.append("")
    if trace:
        lines.append(trace)
    return "\n".join(lines)


def test_valid_report_and_missing_user() -> None:
    text = _make_report_text(report_id="r_100", user=None, crashed="no")
    result = parse_lines(text.splitlines())

    assert isinstance(result, ParseResult)
    assert result.total_blocks == 1
    assert result.valid_count == 1
    assert result.duplicate_count == 0
    assert result.invalid_count == 0

    rep = result.reports[0]
    assert isinstance(rep, Report)
    assert rep.report_id == "r_100"
    assert rep.timestamp == datetime(2026, 11, 2, 9, 23, 0, tzinfo=timezone.utc)
    assert rep.release == "1.0.0"
    assert rep.user_id is None
    assert rep.device == "Device X"
    assert rep.crashed is False
    assert "NullPointerException" in rep.stack_trace


def test_malformed_headers_and_missing_fields() -> None:
    bad_header = _make_report_text(header="=== broken_header ===")
    missing_device = _make_report_text(report_id="r_002", device=None)  # type: ignore[arg-type]
    missing_trace = _make_report_text(report_id="r_003", trace="")
    non_trace_text = _make_report_text(report_id="r_003b", trace="just some random prose")
    bad_crashed = _make_report_text(report_id="r_004", crashed="maybe")
    valid = _make_report_text(report_id="r_005")

    combined = "\n\n".join([bad_header, missing_device, missing_trace, non_trace_text, bad_crashed, valid])
    result = parse_lines(combined.splitlines())

    assert result.total_blocks == 6
    assert result.valid_count == 1
    assert result.invalid_count == 5
    assert result.duplicate_count == 0
    assert result.reports[0].report_id == "r_005"


def test_invalid_timestamps() -> None:
    bad_ts = _make_report_text(report_id="r_bad_ts", time="not-a-timestamp")
    empty_ts = _make_report_text(report_id="r_empty_ts", time="")
    result = parse_lines((bad_ts + "\n\n" + empty_ts).splitlines())

    assert result.total_blocks == 2
    assert result.valid_count == 0
    assert result.invalid_count == 2


def test_nested_exceptions_and_multiline_messages_preserved() -> None:
    trace = (
        "java.lang.RuntimeException: outer failure\n"
        "with a second line in message\n"
        "\tat com.example.Outer.call(Outer.kt:12)\n"
        "Caused by: java.io.IOException: inner failure\n"
        "\tat com.example.Inner.read(Inner.kt:45)"
    )
    text = _make_report_text(report_id="r_nested", trace=trace)
    result = parse_lines(text.splitlines())

    assert result.valid_count == 1
    assert result.reports[0].stack_trace == trace


def test_duplicates_within_and_across_files_and_validation_before_dedup(tmp_path: Path) -> None:
    # r_dup1 is valid and repeated in file 1; r_dup_invalid has same ID as r_dup1 but is invalid
    # so it must be counted as invalid, NOT duplicate.
    file1 = tmp_path / "week1.txt"
    file1.write_text(
        "\n\n".join(
            [
                _make_report_text(report_id="r_dup1"),
                _make_report_text(report_id="r_dup1"),
                _make_report_text(report_id="r_dup1", time="invalid-time"),
            ]
        ),
        encoding="utf-8",
    )

    file2 = tmp_path / "week2.txt"
    file2.write_text(
        "\n\n".join(
            [
                _make_report_text(report_id="r_dup1"),
                _make_report_text(report_id="r_new2"),
            ]
        ),
        encoding="utf-8",
    )

    seen: set[str] = set()
    res1 = parse_file(file1, seen_ids=seen)
    res2 = parse_file(file2, seen_ids=seen)

    assert (res1.valid_count, res1.duplicate_count, res1.invalid_count) == (1, 1, 1)
    assert (res2.valid_count, res2.duplicate_count, res2.invalid_count) == (1, 1, 0)
    assert seen == {"r_dup1", "r_new2"}


def test_empty_file(tmp_path: Path) -> None:
    empty = tmp_path / "empty.txt"
    empty.write_text("", encoding="utf-8")

    result = parse_file(empty)
    assert result.total_blocks == 0
    assert result.valid_count == 0
    assert result.duplicate_count == 0
    assert result.invalid_count == 0
    assert result.reports == []

