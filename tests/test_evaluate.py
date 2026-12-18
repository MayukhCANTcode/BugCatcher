"""Automated tests for clustering evaluation metrics and group splitting."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from evaluate import compute_metrics, split_by_issue_groups
from src.models import Report


def test_perfect_clustering_metrics() -> None:
    y_true = ["a", "a", "b", "b", "c"]
    y_pred = ["1", "1", "2", "2", "3"]
    m = compute_metrics(y_true, y_pred)

    assert m.actual_issues == 3
    assert m.predicted_issues == 3
    assert m.pairwise_precision == pytest.approx(1.0)
    assert m.pairwise_recall == pytest.approx(1.0)
    assert m.pairwise_f1 == pytest.approx(1.0)
    assert m.bcubed_f1 == pytest.approx(1.0)
    assert m.adjusted_rand_index == pytest.approx(1.0)
    assert m.over_merged_groups == 0
    assert m.split_issues == 0


def test_over_merged_and_split_counts() -> None:
    # Issue 'a' is split across p1 and p2; p2 merges 'a' and 'b'
    y_true = ["a", "a", "b", "b"]
    y_pred = ["p1", "p2", "p2", "p2"]
    m = compute_metrics(y_true, y_pred)

    assert m.actual_issues == 2
    assert m.predicted_issues == 2
    assert m.over_merged_groups == 1
    assert m.split_issues == 1
    assert 0.0 < m.pairwise_f1 < 1.0
    assert 0.0 < m.bcubed_f1 < 1.0


def test_split_by_issue_groups_is_disjoint_and_reproducible() -> None:
    reports = [
        Report(
            report_id=f"r_{i}",
            timestamp=datetime(2026, 11, 2, 10, 0, 0, tzinfo=timezone.utc),
            release="1.0.0",
            user_id=None,
            device="Pixel",
            crashed=True,
            stack_trace="java.lang.RuntimeException: x\n\tat a.B.c(B.kt:1)",
        )
        for i in range(6)
    ]
    y_true = ["i1", "i1", "i2", "i2", "i3", "i4"]

    cal_r1, cal_y1, held_r1, held_y1, _ = split_by_issue_groups(reports, y_true, seed=42)
    cal_r2, cal_y2, held_r2, held_y2, _ = split_by_issue_groups(reports, y_true, seed=42)

    assert [r.report_id for r in cal_r1] == [r.report_id for r in cal_r2]
    assert set(cal_y1).isdisjoint(set(held_y1))
    assert len(cal_r1) + len(held_r1) == len(reports)

