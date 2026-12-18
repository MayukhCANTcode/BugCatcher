"""Persistent SQLite storage for crash reports, issues, and grouping state (Phase 4B)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from src.models import Report
from src.normalizer import CauseBlock, NormalizedTrace

if TYPE_CHECKING:
    from src.tracker import ImportSummary, IssueTracker, TrackedIssue


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS imported_files (
    import_index INTEGER PRIMARY KEY,
    file_name TEXT NOT NULL,
    content_hash TEXT NOT NULL UNIQUE,
    total_blocks INTEGER NOT NULL,
    added_count INTEGER NOT NULL,
    duplicate_count INTEGER NOT NULL,
    invalid_count INTEGER NOT NULL,
    total_issues INTEGER NOT NULL,
    status_counts_json TEXT NOT NULL,
    elapsed_ms REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS issues (
    issue_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    example_stack_trace TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    first_seen_import INTEGER NOT NULL,
    last_seen_import INTEGER NOT NULL,
    prev_seen_import INTEGER,
    status TEXT NOT NULL,
    current_file_reports INTEGER NOT NULL,
    current_file_users_json TEXT NOT NULL,
    current_file_crashed_users_json TEXT NOT NULL DEFAULT '[]',
    current_file_crashes INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS reports (
    report_id TEXT PRIMARY KEY,
    issue_id TEXT NOT NULL REFERENCES issues(issue_id) ON DELETE CASCADE,
    timestamp TEXT NOT NULL,
    release TEXT NOT NULL,
    user_id TEXT,
    device TEXT NOT NULL,
    crashed INTEGER NOT NULL,
    stack_trace TEXT NOT NULL,
    import_index INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_reports_issue_id ON reports(issue_id);

CREATE TABLE IF NOT EXISTS representatives (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    issue_id TEXT NOT NULL REFERENCES issues(issue_id) ON DELETE CASCADE,
    trace_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_representatives_issue_id ON representatives(issue_id);
"""


def compute_file_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of a file's contents."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _serialize_trace(trace: NormalizedTrace) -> str:
    data = {
        "report_id": trace.report_id,
        "outer_exception": trace.outer_exception,
        "root_exception": trace.root_exception,
        "cause_chain": list(trace.cause_chain),
        "original_message": trace.original_message,
        "normalized_message": trace.normalized_message,
        "frames": list(trace.frames),
        "app_frames": list(trace.app_frames),
        "causes": [
            {
                "exception_type": c.exception_type,
                "original_message": c.original_message,
                "normalized_message": c.normalized_message,
                "frames": list(c.frames),
                "app_frames": list(c.app_frames),
            }
            for c in trace.causes
        ],
    }
    return json.dumps(data)


def _deserialize_trace(raw: str) -> NormalizedTrace:
    d = json.loads(raw)
    causes = tuple(
        CauseBlock(
            exception_type=c["exception_type"],
            original_message=c["original_message"],
            normalized_message=c["normalized_message"],
            frames=tuple(c["frames"]),
            app_frames=tuple(c["app_frames"]),
        )
        for c in d.get("causes", [])
    )
    return NormalizedTrace(
        report_id=d["report_id"],
        outer_exception=d["outer_exception"],
        root_exception=d["root_exception"],
        cause_chain=tuple(d["cause_chain"]),
        original_message=d["original_message"],
        normalized_message=d["normalized_message"],
        frames=tuple(d["frames"]),
        app_frames=tuple(d["app_frames"]),
        causes=causes,
    )


class SQLiteStorage:
    """Manages SQLite persistence for IssueTracker."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA_SQL)

    def close(self) -> None:
        self._conn.close()

    def reset(self) -> None:
        """Clear all persisted tables atomically."""
        with self._conn:
            self._conn.execute("DELETE FROM representatives")
            self._conn.execute("DELETE FROM reports")
            self._conn.execute("DELETE FROM issues")
            self._conn.execute("DELETE FROM imported_files")
            self._conn.execute("DELETE FROM metadata")

    def save_import(
        self,
        summary: ImportSummary,
        content_hash: str,
        issues: dict[str, TrackedIssue],
        new_reports: list[tuple[Report, str]],
        next_issue_id: int,
        grouper_issues: dict[str, list[NormalizedTrace]],
    ) -> None:
        """Persist an entire import atomically."""
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO imported_files (
                    import_index, file_name, content_hash, total_blocks,
                    added_count, duplicate_count, invalid_count, total_issues,
                    status_counts_json, elapsed_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    summary.import_index,
                    summary.file_name,
                    content_hash,
                    summary.total_blocks,
                    summary.added_count,
                    summary.duplicate_count,
                    summary.invalid_count,
                    summary.total_issues,
                    json.dumps(summary.status_counts),
                    summary.elapsed_ms,
                ),
            )

            for iss in issues.values():
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO issues (
                        issue_id, title, example_stack_trace, first_seen, last_seen,
                        first_seen_import, last_seen_import, prev_seen_import, status,
                        current_file_reports, current_file_users_json,
                        current_file_crashed_users_json, current_file_crashes
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        iss.issue_id,
                        iss.title,
                        iss.example_stack_trace,
                        iss.first_seen.isoformat(),
                        iss.last_seen.isoformat(),
                        iss.first_seen_import,
                        iss.last_seen_import,
                        iss.prev_seen_import,
                        iss.status,
                        iss.current_file_reports,
                        json.dumps(sorted(iss.current_file_users)),
                        json.dumps(sorted(iss.current_file_crashed_users)),
                        iss.current_file_crashes,
                    ),
                )

            self._conn.executemany(
                """
                INSERT INTO reports (
                    report_id, issue_id, timestamp, release, user_id,
                    device, crashed, stack_trace, import_index
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        r.report_id,
                        iid,
                        r.timestamp.isoformat(),
                        r.release,
                        r.user_id,
                        r.device,
                        1 if r.crashed else 0,
                        r.stack_trace,
                        summary.import_index,
                    )
                    for r, iid in new_reports
                ],
            )

            self._conn.execute("DELETE FROM representatives")
            rep_rows = [
                (iid, _serialize_trace(trace))
                for iid, traces in grouper_issues.items()
                for trace in traces
            ]
            self._conn.executemany(
                "INSERT INTO representatives (issue_id, trace_json) VALUES (?, ?)",
                rep_rows,
            )

            self._conn.execute(
                "INSERT OR REPLACE INTO metadata (key, value) VALUES ('next_issue_id', ?)",
                (str(next_issue_id),),
            )
            self._conn.execute(
                "INSERT OR REPLACE INTO metadata (key, value) VALUES ('current_import_index', ?)",
                (str(summary.import_index),),
            )

    def load_into_tracker(self, tracker: IssueTracker) -> None:
        """Restore complete tracker and grouper state from SQLite."""
        from src.grouper import IssueCluster
        from src.tracker import TrackedIssue

        cur = self._conn.cursor()

        # Metadata
        meta = {row["key"]: row["value"] for row in cur.execute("SELECT key, value FROM metadata")}
        tracker._import_index = int(meta.get("current_import_index", 0))
        tracker._grouper._next_id = int(meta.get("next_issue_id", 1))

        # Processed file hashes
        for row in cur.execute("SELECT content_hash FROM imported_files"):
            tracker._processed_hashes.add(row["content_hash"])

        # Issues
        for row in cur.execute("SELECT * FROM issues"):
            iss = TrackedIssue(
                issue_id=row["issue_id"],
                title=row["title"],
                example_stack_trace=row["example_stack_trace"],
                first_seen=datetime.fromisoformat(row["first_seen"]),
                last_seen=datetime.fromisoformat(row["last_seen"]),
                first_seen_import=row["first_seen_import"],
                last_seen_import=row["last_seen_import"],
                prev_seen_import=row["prev_seen_import"],
                status=row["status"],
                current_file_reports=row["current_file_reports"],
                current_file_users=set(json.loads(row["current_file_users_json"])),
                current_file_crashed_users=set(json.loads(row["current_file_crashed_users_json"])),
                current_file_crashes=row["current_file_crashes"],
            )
            tracker._issues[iss.issue_id] = iss
            tracker._grouper.issues[iss.issue_id] = IssueCluster(issue_id=iss.issue_id)

        # Reports
        for row in cur.execute("SELECT * FROM reports ORDER BY rowid ASC"):
            rep = Report(
                report_id=row["report_id"],
                timestamp=datetime.fromisoformat(row["timestamp"]),
                release=row["release"],
                user_id=row["user_id"],
                device=row["device"],
                crashed=bool(row["crashed"]),
                stack_trace=row["stack_trace"],
            )
            iid = row["issue_id"]
            tracker._seen_report_ids.add(rep.report_id)
            iss = tracker._issues[iid]
            iss.reports.append(rep)
            if rep.user_id:
                iss.users.add(rep.user_id)
            iss.releases.add(rep.release)
            tracker._grouper.issues[iid].report_ids.append(rep.report_id)

        # Representatives & candidate index
        for row in cur.execute("SELECT issue_id, trace_json FROM representatives ORDER BY id ASC"):
            iid = row["issue_id"]
            trace = _deserialize_trace(row["trace_json"])
            tracker._grouper.issues[iid].representatives.append(trace)
            tracker._grouper._register_keys(iid, trace)

