"""Tests for in-memory issue lifecycle and cumulative statistics (Phase 4A)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.tracker import IssueTracker


def _write_week(path: Path, blocks: list[str]) -> Path:
    path.write_text("\n\n".join(blocks), encoding="utf-8")
    return path


def _block(
    rid: str,
    ts: str = "2026-11-02T10:00:00Z",
    release: str = "1.0.0",
    user: str | None = "u_1",
    crashed: str = "yes",
    exc: str = "java.lang.IllegalArgumentException: bad arg",
    frame: str = "com.example.ui.Chart.draw(Chart.kt:10)",
) -> str:
    lines = [
        f"=== report {rid} ===",
        f"time: {ts}",
        f"release: {release}",
    ]
    if user is not None:
        lines.append(f"user: {user}")
    lines.extend([
        "device: Pixel 8",
        f"crashed: {crashed}",
        "",
        exc,
        f"\tat {frame}",
    ])
    return "\n".join(lines)


def test_lifecycle_transitions_and_cumulative_stats(tmp_path: Path) -> None:
    w1 = _write_week(
        tmp_path / "w1.txt",
        [
            _block("r1", ts="2026-11-02T12:00:00Z", user="u_1", release="1.0.0"),
            _block("r2", ts="2026-11-02T09:00:00Z", user="u_1", release="1.0.0"),  # repeated user, earlier ts
            _block("r3", ts="2026-11-02T15:00:00Z", user=None, release="1.0.1"),   # missing user
        ],
    )
    w2 = _write_week(
        tmp_path / "w2.txt",
        [
            _block("r4", ts="2026-11-09T10:00:00Z", user="u_2", release="1.1.0"),
            _block(
                "r5",
                ts="2026-11-09T11:00:00Z",
                user="u_3",
                exc="java.net.SocketTimeoutException: timeout",
                frame="com.example.net.Sync.push(Sync.kt:50)",
            ),
        ],
    )
    w3 = _write_week(
        tmp_path / "w3.txt",
        [
            _block(
                "r6",
                ts="2026-11-16T10:00:00Z",
                user="u_4",
                exc="java.net.SocketTimeoutException: timeout",
                frame="com.example.net.Sync.push(Sync.kt:50)",
            ),
        ],
    )
    w4 = _write_week(
        tmp_path / "w4.txt",
        [
            _block("r7", ts="2026-11-23T10:00:00Z", user="u_5", release="1.2.0"),
        ],
    )

    tracker = IssueTracker()

    s1 = tracker.import_file(w1)
    assert s1.status_counts == {"new": 1, "ongoing": 0, "back": 0, "quiet": 0}
    iss_chart = next(iter(tracker.issues.values()))
    chart_id = iss_chart.issue_id
    assert iss_chart.report_count == 3
    assert iss_chart.user_count == 1  # u_1 only; missing user excluded
    assert iss_chart.first_seen == datetime(2026, 11, 2, 9, 0, 0, tzinfo=timezone.utc)
    assert iss_chart.last_seen == datetime(2026, 11, 2, 15, 0, 0, tzinfo=timezone.utc)
    assert iss_chart.releases == {"1.0.0", "1.0.1"}

    s2 = tracker.import_file(w2)
    assert s2.status_counts == {"new": 1, "ongoing": 1, "back": 0, "quiet": 0}
    assert tracker.issues[chart_id].status == "ongoing"

    s3 = tracker.import_file(w3)
    assert s3.status_counts == {"new": 0, "ongoing": 1, "back": 0, "quiet": 1}
    assert tracker.issues[chart_id].status == "quiet"
    assert tracker.issues[chart_id].current_file_reports == 0

    s4 = tracker.import_file(w4)
    assert s4.status_counts == {"new": 0, "ongoing": 0, "back": 1, "quiet": 1}
    assert tracker.issues[chart_id].status == "back"
    assert tracker.issues[chart_id].report_count == 5
    assert tracker.issues[chart_id].user_count == 3  # u_1, u_2, u_5


def test_duplicates_and_invalid_reports_do_not_affect_stats(tmp_path: Path) -> None:
    w1 = _write_week(tmp_path / "w1.txt", [_block("r1", user="u_1")])
    w2 = _write_week(
        tmp_path / "w2.txt",
        [
            _block("r1", user="u_99"),  # cross-file duplicate
            "=== broken ===\ntime: bad\n",  # invalid
        ],
    )

    tracker = IssueTracker()
    tracker.import_file(w1)
    s2 = tracker.import_file(w2)

    assert s2.added_count == 0
    assert s2.duplicate_count == 1
    assert s2.invalid_count == 1
    iss = next(iter(tracker.issues.values()))
    assert iss.report_count == 1
    assert iss.user_count == 1
    assert iss.status == "quiet"


def test_reimport_prevented_and_reset_clears_state(tmp_path: Path) -> None:
    w1 = _write_week(tmp_path / "w1.txt", [_block("r1")])
    tracker = IssueTracker()
    tracker.import_file(w1)

    with pytest.raises(ValueError, match="already imported"):
        tracker.import_file(w1)

    tracker.reset()
    assert tracker.current_import_index == 0
    assert tracker.issues == {}

    # After reset, reimporting the same file succeeds as import 1
    s1 = tracker.import_file(w1)
    assert s1.import_index == 1
    assert s1.added_count == 1

