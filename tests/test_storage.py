"""Tests for persistent SQLite storage and restart recovery (Phase 4B)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from src.tracker import IssueTracker


def _block(
    rid: str,
    ts: str = "2026-11-02T10:00:00Z",
    user: str = "u_1",
    exc: str = "java.lang.IllegalArgumentException: bad arg",
    frame: str = "com.example.ui.Chart.draw(Chart.kt:10)",
) -> str:
    return "\n".join([
        f"=== report {rid} ===",
        f"time: {ts}",
        "release: 1.0.0",
        f"user: {user}",
        "device: Pixel 8",
        "crashed: yes",
        "",
        exc,
        f"\tat {frame}",
    ])


def test_restart_recovery_and_equivalence_with_uninterrupted_session(tmp_path: Path) -> None:
    w1 = tmp_path / "w1.txt"
    w2 = tmp_path / "w2.txt"
    w1.write_text(
        "\n\n".join([
            _block("r1", user="u_1"),
            _block("r2", user="u_2", exc="java.lang.NullPointerException: null", frame="com.example.a.B.c(B.kt:5)"),
        ]),
        encoding="utf-8",
    )
    w2.write_text(
        "\n\n".join([
            _block("r3", ts="2026-11-09T10:00:00Z", user="u_3"),
            _block("r1", ts="2026-11-09T11:00:00Z", user="u_9"),  # cross-session duplicate
        ]),
        encoding="utf-8",
    )

    # Session A: uninterrupted
    t_uninterrupted = IssueTracker()
    s1_a = t_uninterrupted.import_file(w1)
    s2_a = t_uninterrupted.import_file(w2)

    # Session B: persistent with restart between w1 and w2
    db_path = tmp_path / "tracker.db"
    t1 = IssueTracker(db_path=db_path)
    s1_b = t1.import_file(w1)
    t1.close()

    t2 = IssueTracker(db_path=db_path)
    s2_b = t2.import_file(w2)

    assert (s1_b.added_count, s1_b.total_issues, s1_b.status_counts) == (
        s1_a.added_count,
        s1_a.total_issues,
        s1_a.status_counts,
    )
    assert (s2_b.added_count, s2_b.duplicate_count, s2_b.total_issues, s2_b.status_counts) == (
        s2_a.added_count,
        s2_a.duplicate_count,
        s2_a.total_issues,
        s2_a.status_counts,
    )
    assert set(t2.issues.keys()) == set(t_uninterrupted.issues.keys())
    for iid in t_uninterrupted.issues:
        assert t2.issues[iid].report_count == t_uninterrupted.issues[iid].report_count
        assert t2.issues[iid].user_count == t_uninterrupted.issues[iid].user_count
        assert t2.issues[iid].status == t_uninterrupted.issues[iid].status
    t2.close()


def test_sha256_reimport_prevention_across_copies_and_reset(tmp_path: Path) -> None:
    w1 = tmp_path / "w1.txt"
    w1_copy = tmp_path / "w1_copy.txt"
    content = _block("r1")
    w1.write_text(content, encoding="utf-8")
    w1_copy.write_text(content, encoding="utf-8")

    db_path = tmp_path / "tracker.db"
    tracker = IssueTracker(db_path=db_path)
    tracker.import_file(w1)

    with pytest.raises(ValueError, match="already imported"):
        tracker.import_file(w1_copy)

    tracker.reset()
    assert tracker.issues == {}
    assert tracker.current_import_index == 0

    # Verify DB is also cleared
    conn = sqlite3.connect(str(db_path))
    assert conn.execute("SELECT COUNT(*) FROM issues").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM reports").fetchone()[0] == 0
    conn.close()

    # Can import again after reset
    s = tracker.import_file(w1_copy)
    assert s.added_count == 1
    tracker.close()


def test_transaction_rollback_on_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    w1 = tmp_path / "w1.txt"
    w1.write_text(_block("r1"), encoding="utf-8")
    db_path = tmp_path / "tracker.db"

    tracker = IssueTracker(db_path=db_path)
    assert tracker._storage is not None

    def _boom(*args, **kwargs):
        raise RuntimeError("simulated db failure")

    monkeypatch.setattr(tracker._storage, "save_import", _boom)
    with pytest.raises(RuntimeError, match="simulated db failure"):
        tracker.import_file(w1)
    tracker.close()

    # DB must remain empty
    conn = sqlite3.connect(str(db_path))
    assert conn.execute("SELECT COUNT(*) FROM imported_files").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM issues").fetchone()[0] == 0
    conn.close()

