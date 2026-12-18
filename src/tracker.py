"""In-memory issue lifecycle and cumulative statistics tracker (Phase 4A)."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from src.grouper import IncrementalGrouper
from src.models import Report
from src.normalizer import normalize_report
from src.parser import parse_file
from src.storage import SQLiteStorage, compute_file_sha256


def _short_exception_name(exc: str) -> str:
    return exc.rsplit(".", 1)[-1]


def _short_frame_name(frame: str) -> str:
    qual = frame.split("(", 1)[0]
    parts = qual.split(".")
    if len(parts) >= 2:
        return f"{parts[-2]}.{parts[-1]}"
    return qual


def _build_title(report: Report) -> str:
    norm = normalize_report(report)
    exc = _short_exception_name(norm.root_exception)
    loc_frame = norm.app_frames[0] if norm.app_frames else (norm.frames[0] if norm.frames else "")
    if loc_frame:
        return f"{exc} in {_short_frame_name(loc_frame)}"
    return exc


@dataclass
class TrackedIssue:
    """Cumulative and current-file state for a single tracked issue."""

    issue_id: str
    title: str
    example_stack_trace: str
    first_seen: datetime
    last_seen: datetime
    first_seen_import: int
    last_seen_import: int
    prev_seen_import: int | None = None
    status: str = "new"
    reports: list[Report] = field(default_factory=list)
    users: set[str] = field(default_factory=set)
    releases: set[str] = field(default_factory=set)
    current_file_reports: int = 0
    current_file_users: set[str] = field(default_factory=set)
    current_file_crashed_users: set[str] = field(default_factory=set)
    current_file_crashes: int = 0

    @property
    def report_count(self) -> int:
        return len(self.reports)

    @property
    def user_count(self) -> int:
        return len(self.users)


@dataclass(frozen=True, slots=True)
class ImportSummary:
    """Summary of a single weekly file import."""

    file_name: str
    import_index: int
    total_blocks: int
    added_count: int
    duplicate_count: int
    invalid_count: int
    total_issues: int
    status_counts: dict[str, int]
    elapsed_ms: float


class IssueTracker:
    """Tracks issues, cumulative statistics, and lifecycle statuses across imports."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self._grouper = IncrementalGrouper()
        self._seen_report_ids: set[str] = set()
        self._processed_hashes: set[str] = set()
        self._issues: dict[str, TrackedIssue] = {}
        self._import_index = 0
        self._storage: SQLiteStorage | None = SQLiteStorage(db_path) if db_path else None
        if self._storage is not None:
            self._storage.load_into_tracker(self)

    @property
    def issues(self) -> dict[str, TrackedIssue]:
        return self._issues

    @property
    def current_import_index(self) -> int:
        return self._import_index

    def close(self) -> None:
        """Close underlying storage connection if open."""
        if self._storage is not None:
            self._storage.close()

    def reset(self) -> None:
        """Clear all issues, report IDs, grouping state, and import history."""
        if self._storage is not None:
            self._storage.reset()
        self._grouper = IncrementalGrouper()
        self._seen_report_ids.clear()
        self._processed_hashes.clear()
        self._issues.clear()
        self._import_index = 0

    def import_file(self, path: str | Path) -> ImportSummary:
        """Import a weekly report file, group reports, and update lifecycle statuses.

        Uses SHA-256 content hashing to prevent accidental reimports of the same
        file content, even if copied or renamed. Raises ValueError if already imported.
        """
        resolved = Path(path).resolve()
        content_hash = compute_file_sha256(resolved)
        if content_hash in self._processed_hashes:
            raise ValueError(f"File already imported in this session: {path}")

        t0 = time.perf_counter()
        parse_res = parse_file(resolved, seen_ids=self._seen_report_ids)
        self._processed_hashes.add(content_hash)
        self._import_index += 1
        cur_idx = self._import_index

        # Reset per-file counters on all existing issues
        for issue in self._issues.values():
            issue.current_file_reports = 0
            issue.current_file_users.clear()
            issue.current_file_crashed_users.clear()
            issue.current_file_crashes = 0

        new_reports_with_issue: list[tuple[Report, str]] = []
        for report in parse_res.reports:
            issue_id, _, _ = self._grouper.assign(report)
            new_reports_with_issue.append((report, issue_id))
            if issue_id not in self._issues:
                self._issues[issue_id] = TrackedIssue(
                    issue_id=issue_id,
                    title=_build_title(report),
                    example_stack_trace=report.stack_trace,
                    first_seen=report.timestamp,
                    last_seen=report.timestamp,
                    first_seen_import=cur_idx,
                    last_seen_import=cur_idx,
                    prev_seen_import=None,
                )

            issue = self._issues[issue_id]
            issue.reports.append(report)
            if report.user_id:
                issue.users.add(report.user_id)
                issue.current_file_users.add(report.user_id)
            issue.releases.add(report.release)
            if report.timestamp < issue.first_seen:
                issue.first_seen = report.timestamp
            if report.timestamp > issue.last_seen:
                issue.last_seen = report.timestamp
            issue.current_file_reports += 1
            if report.crashed:
                issue.current_file_crashes += 1
                if report.user_id:
                    issue.current_file_crashed_users.add(report.user_id)

            if issue.last_seen_import != cur_idx:
                issue.prev_seen_import = issue.last_seen_import
                issue.last_seen_import = cur_idx

        # Update lifecycle status for every issue
        status_counts = {"new": 0, "ongoing": 0, "back": 0, "quiet": 0}
        for issue in self._issues.values():
            if issue.first_seen_import == cur_idx:
                issue.status = "new"
            elif issue.last_seen_import == cur_idx:
                if issue.prev_seen_import == cur_idx - 1:
                    issue.status = "ongoing"
                else:
                    issue.status = "back"
            else:
                issue.status = "quiet"
            status_counts[issue.status] += 1

        elapsed_ms = (time.perf_counter() - t0) * 1000
        summary = ImportSummary(
            file_name=resolved.name,
            import_index=cur_idx,
            total_blocks=parse_res.total_blocks,
            added_count=parse_res.valid_count,
            duplicate_count=parse_res.duplicate_count,
            invalid_count=parse_res.invalid_count,
            total_issues=len(self._issues),
            status_counts=status_counts,
            elapsed_ms=elapsed_ms,
        )

        if self._storage is not None:
            self._storage.save_import(
                summary=summary,
                content_hash=content_hash,
                issues=self._issues,
                new_reports=new_reports_with_issue,
                next_issue_id=self._grouper._next_id,
                grouper_issues={
                    iid: cl.representatives for iid, cl in self._grouper.issues.items()
                },
            )

        return summary

