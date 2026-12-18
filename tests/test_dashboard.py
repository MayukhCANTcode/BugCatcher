"""Integration tests for CrashLens dashboard helpers (Phase 6)."""

from __future__ import annotations

from pathlib import Path

import pytest

from app import process_uploaded_bytes
from src.ranking import rank_issues
from src.tracker import IssueTracker


def test_dashboard_upload_ranking_reimport_and_reset(tmp_path: Path) -> None:
    db_path = tmp_path / "dash.db"
    tracker = IssueTracker(db_path=db_path)

    payload = (
        "=== report r_dash_1 ===\n"
        "time: 2026-11-02T10:00:00Z\n"
        "release: 1.0.0\n"
        "user: u_1\n"
        "device: Pixel 8\n"
        "crashed: yes\n\n"
        "java.lang.NullPointerException: boom\n"
        "\tat com.example.ui.Home.render(Home.kt:12)\n"
    ).encode("utf-8")

    summary = process_uploaded_bytes(tracker, "week1.txt", payload)
    assert summary.file_name == "week1.txt"
    assert summary.added_count == 1
    assert summary.duplicate_count == 0
    assert summary.invalid_count == 0

    ranked = rank_issues(tracker.issues.values())
    assert len(ranked) == 1
    assert ranked[0].impact_score == 2

    # Accidental reimport raises ValueError
    with pytest.raises(ValueError, match="already imported"):
        process_uploaded_bytes(tracker, "week1.txt", payload)

    # Reset clears state
    tracker.reset()
    assert tracker.issues == {}
    tracker.close()

