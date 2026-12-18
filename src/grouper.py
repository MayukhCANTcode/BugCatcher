"""Incremental crash report grouping with candidate indexing (Phase 3B)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from src.models import Report
from src.normalizer import NormalizedTrace, normalize_report
from src.similarity import SimilarityConfig, compute_similarity


@dataclass
class IssueCluster:
    """Represents a grouped issue with multiple representative signatures."""

    issue_id: str
    representatives: list[NormalizedTrace] = field(default_factory=list)
    report_ids: list[str] = field(default_factory=list)


class IncrementalGrouper:
    """Incrementally groups reports into issues using representative signatures."""

    def __init__(
        self,
        config: SimilarityConfig | None = None,
        max_representatives: int = 5,
        rep_diversity_threshold: float = 0.98,
    ) -> None:
        self.config = config or SimilarityConfig()
        self.max_representatives = max_representatives
        self.rep_diversity_threshold = rep_diversity_threshold
        self.issues: dict[str, IssueCluster] = {}
        self._next_id = 1
        # Candidate index: key -> set of issue_ids
        self._index: dict[str, set[str]] = defaultdict(set)

    def _index_keys(self, trace: NormalizedTrace) -> list[str]:
        """Generate candidate index keys for a normalized trace."""
        keys = [
            f"root:{trace.root_exception}",
            f"outer:{trace.outer_exception}",
        ]
        if trace.app_frames:
            keys.append(f"app0:{trace.app_frames[0]}")
        elif trace.frames:
            keys.append(f"frame0:{trace.frames[0]}")
        return keys

    def _register_keys(self, issue_id: str, trace: NormalizedTrace) -> None:
        for key in self._index_keys(trace):
            self._index[key].add(issue_id)

    def assign(self, report: Report) -> tuple[str, float, bool]:
        """Assign a parsed Report to an existing issue or create a new one.

        Returns (issue_id, best_similarity_score, is_new_issue).
        """
        trace = normalize_report(report)

        candidate_ids: set[str] = set()
        for key in self._index_keys(trace):
            candidate_ids.update(self._index.get(key, ()))

        best_issue_id: str | None = None
        best_score = 0.0

        for iid in sorted(candidate_ids):
            cluster = self.issues[iid]
            rep_best = max(
                compute_similarity(trace, rep, self.config)
                for rep in cluster.representatives
            )
            if rep_best > best_score:
                best_score = rep_best
                best_issue_id = iid

        if best_issue_id is not None and best_score >= self.config.match_threshold:
            cluster = self.issues[best_issue_id]
            cluster.report_ids.append(report.report_id)
            if (
                len(cluster.representatives) < self.max_representatives
                and best_score < self.rep_diversity_threshold
            ):
                cluster.representatives.append(trace)
                self._register_keys(best_issue_id, trace)
            return best_issue_id, best_score, False

        # Create a new issue
        new_id = f"iss_{self._next_id:04d}"
        self._next_id += 1
        self.issues[new_id] = IssueCluster(
            issue_id=new_id,
            representatives=[trace],
            report_ids=[report.report_id],
        )
        self._register_keys(new_id, trace)
        return new_id, 1.0, True

