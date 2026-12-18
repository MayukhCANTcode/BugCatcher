"""Issue prioritisation and impact scoring (Phase 5)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from src.tracker import TrackedIssue


@dataclass(frozen=True, slots=True)
class RankedIssue:
    """A TrackedIssue paired with its current-file impact score components."""

    issue: TrackedIssue
    impact_score: int
    unique_affected_users: int
    unique_crashed_users: int


def compute_impact_score(issue: TrackedIssue) -> tuple[int, int, int]:
    """Return (impact_score, unique_affected_users, unique_crashed_users)."""
    affected = len(issue.current_file_users)
    crashed = len(issue.current_file_crashed_users)
    return affected + crashed, affected, crashed


def rank_issues(issues: Iterable[TrackedIssue]) -> list[RankedIssue]:
    """Sort issues by current-file impact, placing active issues before quiet ones."""
    ranked = [
        RankedIssue(
            issue=iss,
            impact_score=score,
            unique_affected_users=affected,
            unique_crashed_users=crashed,
        )
        for iss in issues
        for score, affected, crashed in [compute_impact_score(iss)]
    ]

    ranked.sort(
        key=lambda r: (
            0 if r.issue.status != "quiet" else 1,
            -r.impact_score,
            -r.unique_affected_users,
            -r.issue.current_file_crashes,
            -r.issue.current_file_reports,
            r.issue.issue_id,
        )
    )
    return ranked

