"""Tests for incremental crash report grouping (Phase 3B)."""

from __future__ import annotations

from datetime import datetime, timezone

from src.grouper import IncrementalGrouper
from src.models import Report


def _rep(rid: str, trace: str) -> Report:
    return Report(
        report_id=rid,
        timestamp=datetime(2026, 11, 2, 10, 0, 0, tzinfo=timezone.utc),
        release="1.0.0",
        user_id="u_1",
        device="Pixel 8",
        crashed=True,
        stack_trace=trace,
    )


def test_incremental_grouping_separates_distinct_issues_and_groups_variants() -> None:
    grouper = IncrementalGrouper()

    r1 = _rep(
        "r1",
        "java.lang.IllegalArgumentException: Invalid mood value\n"
        "\tat com.example.charts.MoodChart.draw(MoodChart.kt:102)\n"
        "\tat android.view.View.draw(View.java:200)",
    )
    r2 = _rep(
        "r2",
        "java.lang.IllegalArgumentException: Invalid mood value\n"
        "\tat com.example.charts.MoodChart.draw(MoodChart.kt:108)\n"
        "\tat android.view.View.draw(View.java:200)",
    )
    r3 = _rep(
        "r3",
        "java.lang.IllegalArgumentException: Invalid date range\n"
        "\tat com.example.calendar.DatePicker.select(DatePicker.kt:55)\n"
        "\tat android.view.View.draw(View.java:200)",
    )

    id1, _, new1 = grouper.assign(r1)
    id2, _, new2 = grouper.assign(r2)
    id3, _, new3 = grouper.assign(r3)

    assert new1 is True
    assert new2 is False
    assert id2 == id1
    assert new3 is True
    assert id3 != id1
    assert len(grouper.issues) == 2


def test_multiple_stack_variants_retained_per_issue() -> None:
    grouper = IncrementalGrouper(max_representatives=3)

    base = (
        "java.lang.RuntimeException: Sync failed\n"
        "\tat com.example.sync.SyncWorker.doWork(SyncWorker.kt:40)\n"
        "\tat com.example.sync.SyncManager.run(SyncManager.kt:20)\n"
        "\tat kotlinx.coroutines.DispatchedTask.run(DispatchedTask.kt:102)"
    )
    variant = (
        "java.lang.RuntimeException: Sync failed\n"
        "\tat com.example.sync.SyncWorker.doWork(SyncWorker.kt:40)\n"
        "\tat com.example.sync.SyncManager.run(SyncManager.kt:20)\n"
        "\tat kotlinx.coroutines.internal.ScopeCoroutine.afterResume(Scopes.kt:32)"
    )

    id1, _, _ = grouper.assign(_rep("r1", base))
    id2, _, new2 = grouper.assign(_rep("r2", variant))

    assert new2 is False
    assert id2 == id1
    assert len(grouper.issues[id1].representatives) == 2


def test_renamed_function_or_moved_class_conservative_match() -> None:
    grouper = IncrementalGrouper()

    old_rel = (
        "java.lang.NullPointerException: Missing header\n"
        "\tat com.example.net.AuthInterceptor.intercept(AuthInterceptor.kt:30)\n"
        "\tat com.example.net.HttpClient.execute(HttpClient.kt:80)"
    )
    # Same class & method in a moved subpackage
    new_rel = (
        "java.lang.NullPointerException: Missing header\n"
        "\tat com.example.core.net.AuthInterceptor.intercept(AuthInterceptor.kt:35)\n"
        "\tat com.example.core.net.HttpClient.execute(HttpClient.kt:85)"
    )

    id1, _, _ = grouper.assign(_rep("r1", old_rel))
    id2, score, new2 = grouper.assign(_rep("r2", new_rel))

    assert new2 is False
    assert id2 == id1
    assert score >= grouper.config.match_threshold

