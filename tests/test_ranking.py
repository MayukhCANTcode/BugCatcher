"""Tests for issue prioritisation and impact scoring (Phase 5)."""

from __future__ import annotations

from pathlib import Path

from src.ranking import rank_issues
from src.tracker import IssueTracker


def _block(
    rid: str,
    user: str | None = "u_1",
    crashed: str = "yes",
    exc: str = "java.lang.IllegalArgumentException: bad",
    frame: str = "com.example.a.Foo.bar(Foo.kt:10)",
    ts: str = "2026-11-02T10:00:00Z",
) -> str:
    lines = [
        f"=== report {rid} ===",
        f"time: {ts}",
        "release: 1.0.0",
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


def test_repeat_user_crash_severity_and_missing_user_ids(tmp_path: Path) -> None:
    w1 = tmp_path / "w1.txt"
    w1.write_text(
        "\n\n".join([
            # Issue A: u_1 has both caught error and crash -> 1 affected + 1 crashed = 2
            _block("r1", user="u_1", crashed="no", exc="java.lang.IllegalStateException: a", frame="com.example.A.f(A.kt:1)"),
            _block("r2", user="u_1", crashed="yes", exc="java.lang.IllegalStateException: a", frame="com.example.A.f(A.kt:1)"),
            # Issue B: u_2 and u_3 caught errors only -> 2 affected + 0 crashed = 2 (tie on score, but A has 1 crash > B's 0 crashes)
            _block("r3", user="u_2", crashed="no", exc="java.lang.NullPointerException: b", frame="com.example.B.g(B.kt:1)"),
            _block("r4", user="u_3", crashed="no", exc="java.lang.NullPointerException: b", frame="com.example.B.g(B.kt:1)"),
            # Missing user IDs on Issue B: retained in report/crash counts, excluded from unique user counts
            _block("r5", user=None, crashed="no", exc="java.lang.NullPointerException: b", frame="com.example.B.g(B.kt:1)"),
        ]),
        encoding="utf-8",
    )

    tracker = IssueTracker()
    tracker.import_file(w1)
    ranked = rank_issues(tracker.issues.values())

    assert len(ranked) == 2
    # Both have impact_score == 2, but Issue B has unique_affected_users=2 > Issue A's 1
    assert ranked[0].unique_affected_users == 2
    assert ranked[0].unique_crashed_users == 0
    assert ranked[0].impact_score == 2
    assert ranked[0].issue.current_file_reports == 3

    assert ranked[1].unique_affected_users == 1
    assert ranked[1].unique_crashed_users == 1
    assert ranked[1].impact_score == 2


def test_quiet_issues_sorted_after_active_and_restart_consistency(tmp_path: Path) -> None:
    w1 = tmp_path / "w1.txt"
    w2 = tmp_path / "w2.txt"
    w1.write_text(
        "\n\n".join([
            _block("r1", user="u_1", crashed="yes", exc="java.lang.RuntimeException: a", frame="com.example.A.f(A.kt:1)"),
            _block("r2", user="u_2", crashed="yes", exc="java.lang.RuntimeException: a", frame="com.example.A.f(A.kt:1)"),
        ]),
        encoding="utf-8",
    )
    w2.write_text(
        _block("r3", ts="2026-11-09T10:00:00Z", user="u_3", crashed="no", exc="java.lang.ArithmeticException: b", frame="com.example.B.g(B.kt:1)"),
        encoding="utf-8",
    )

    db_path = tmp_path / "rank.db"
    t1 = IssueTracker(db_path=db_path)
    t1.import_file(w1)
    t1.import_file(w2)
    ranked_before = [(r.issue.issue_id, r.impact_score, r.issue.status) for r in rank_issues(t1.issues.values())]
    t1.close()

    # Restart and verify identical ranking
    t2 = IssueTracker(db_path=db_path)
    ranked_after = [(r.issue.issue_id, r.impact_score, r.issue.status) for r in rank_issues(t2.issues.values())]
    t2.close()

    assert ranked_before == ranked_after
    # Active issue (ArithmeticException, score=1) comes before quiet issue (RuntimeException, score=0)
    assert ranked_after[0][2] == "new"
    assert ranked_after[0][1] == 1
    assert ranked_after[1][2] == "quiet"
    assert ranked_after[1][1] == 0

