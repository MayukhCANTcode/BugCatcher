"""Evaluation harness for crash report grouping accuracy (Phase 3C)."""

from __future__ import annotations

import json
import math
import random
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from src.grouper import IncrementalGrouper
from src.models import Report
from src.normalizer import normalize_report
from src.parser import parse_lines

ISSUE_ID_LINE_RE = re.compile(r"^issue_id:\s*(\S+)\s*$")
REPORT_HEADER_RE = re.compile(r"^===\s*report\s+(\S+)\s*===$")


@dataclass(frozen=True, slots=True)
class EvaluationMetrics:
    """Clustering evaluation metrics comparing predicted vs ground-truth labels."""

    actual_issues: int
    predicted_issues: int
    pairwise_precision: float
    pairwise_recall: float
    pairwise_f1: float
    bcubed_f1: float
    adjusted_rand_index: float
    over_merged_groups: int
    split_issues: int


def _comb2(n: int) -> int:
    return n * (n - 1) // 2 if n >= 2 else 0


def compute_metrics(y_true: list[str], y_pred: list[str]) -> EvaluationMetrics:
    """Compute pairwise P/R/F1, B-cubed F1, ARI, over-merged groups, and split issues."""
    if len(y_true) != len(y_pred):
        raise ValueError("y_true and y_pred must have the same length")
    n = len(y_true)
    if n == 0:
        return EvaluationMetrics(0, 0, 1.0, 1.0, 1.0, 1.0, 1.0, 0, 0)

    true_clusters: dict[str, set[int]] = defaultdict(set)
    pred_clusters: dict[str, set[int]] = defaultdict(set)
    contingency: dict[tuple[str, str], int] = Counter()

    for idx, (t, p) in enumerate(zip(y_true, y_pred)):
        true_clusters[t].add(idx)
        pred_clusters[p].add(idx)
        contingency[(t, p)] += 1

    # Pairwise Precision, Recall, F1
    tp = sum(_comb2(c) for c in contingency.values())
    tp_fp = sum(_comb2(len(idxs)) for idxs in pred_clusters.values())
    tp_fn = sum(_comb2(len(idxs)) for idxs in true_clusters.values())

    pw_prec = tp / tp_fp if tp_fp > 0 else (1.0 if tp_fn == 0 else 0.0)
    pw_rec = tp / tp_fn if tp_fn > 0 else (1.0 if tp_fp == 0 else 0.0)
    pw_f1 = (2 * pw_prec * pw_rec / (pw_prec + pw_rec)) if (pw_prec + pw_rec) > 0 else 0.0

    # B-cubed Precision, Recall, F1
    bc_prec_sum = 0.0
    bc_rec_sum = 0.0
    for idx, (t, p) in enumerate(zip(y_true, y_pred)):
        inter = contingency[(t, p)]
        bc_prec_sum += inter / len(pred_clusters[p])
        bc_rec_sum += inter / len(true_clusters[t])
    bc_prec = bc_prec_sum / n
    bc_rec = bc_rec_sum / n
    bc_f1 = (2 * bc_prec * bc_rec / (bc_prec + bc_rec)) if (bc_prec + bc_rec) > 0 else 0.0

    # Adjusted Rand Index (ARI)
    total_pairs = _comb2(n)
    if total_pairs == 0:
        ari = 1.0
    else:
        expected_index = (tp_fp * tp_fn) / total_pairs
        max_index = 0.5 * (tp_fp + tp_fn)
        denom = max_index - expected_index
        ari = (tp - expected_index) / denom if denom != 0 else 1.0

    # Over-merged groups: predicted clusters containing >1 distinct ground-truth issue
    over_merged = sum(
        1 for p_idxs in pred_clusters.values() if len({y_true[i] for i in p_idxs}) > 1
    )
    # Incorrectly split issues: ground-truth issues spanning >1 predicted cluster
    split_issues = sum(
        1 for t_idxs in true_clusters.values() if len({y_pred[i] for i in t_idxs}) > 1
    )

    return EvaluationMetrics(
        actual_issues=len(true_clusters),
        predicted_issues=len(pred_clusters),
        pairwise_precision=pw_prec,
        pairwise_recall=pw_rec,
        pairwise_f1=pw_f1,
        bcubed_f1=bc_f1,
        adjusted_rand_index=ari,
        over_merged_groups=over_merged,
        split_issues=split_issues,
    )


def load_labelled_sample(path: Path) -> tuple[list[Report], list[str]]:
    """Load labelled-sample.txt, stripping issue_id into a separate ground-truth list."""
    raw_lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    clean_lines: list[str] = []
    gt_by_id: dict[str, str] = {}
    current_id: str | None = None

    for line in raw_lines:
        hdr = REPORT_HEADER_RE.match(line.strip())
        if hdr:
            current_id = hdr.group(1)
            clean_lines.append(line)
            continue
        iid_match = ISSUE_ID_LINE_RE.match(line.strip())
        if iid_match and current_id is not None:
            gt_by_id[current_id] = iid_match.group(1)
            continue
        clean_lines.append(line)

    parsed = parse_lines(clean_lines)
    y_true = [gt_by_id[r.report_id] for r in parsed.reports]
    return parsed.reports, y_true


def split_by_issue_groups(
    reports: list[Report],
    y_true: list[str],
    calibration_ratio: float = 0.5,
    seed: int = 42,
) -> tuple[list[Report], list[str], list[Report], list[str], dict[str, list[str]]]:
    """Split reports into calibration and held-out sets by ground-truth issue_id."""
    unique_issues = sorted(set(y_true))
    rng = random.Random(seed)
    rng.shuffle(unique_issues)
    cut = max(1, int(math.floor(len(unique_issues) * calibration_ratio)))
    cal_issues = set(unique_issues[:cut])
    held_issues = set(unique_issues[cut:])

    cal_reports, cal_y = [], []
    held_reports, held_y = [], []
    for rep, lbl in zip(reports, y_true):
        if lbl in cal_issues:
            cal_reports.append(rep)
            cal_y.append(lbl)
        else:
            held_reports.append(rep)
            held_y.append(lbl)

    split_record = {
        "seed": seed,
        "calibration_issues": sorted(cal_issues),
        "held_out_issues": sorted(held_issues),
    }
    return cal_reports, cal_y, held_reports, held_y, split_record


def run_baseline_root_exception(reports: list[Report]) -> list[str]:
    return [normalize_report(r).root_exception for r in reports]


def run_baseline_root_plus_app0(reports: list[Report]) -> list[str]:
    preds = []
    for r in reports:
        n = normalize_report(r)
        app0 = n.app_frames[0] if n.app_frames else "<no_app_frame>"
        preds.append(f"{n.root_exception}||{app0}")
    return preds


def run_baseline_exact_fingerprint(reports: list[Report]) -> list[str]:
    preds = []
    for r in reports:
        n = normalize_report(r)
        preds.append(f"{n.root_exception}||{n.normalized_message}||{'|'.join(n.frames)}")
    return preds


def run_hybrid_grouper(reports: list[Report]) -> list[str]:
    grouper = IncrementalGrouper()
    return [grouper.assign(r)[0] for r in reports]


def _print_error_examples(
    reports: list[Report], y_true: list[str], y_pred: list[str], limit: int = 3
) -> None:
    pred_to_true: dict[str, set[str]] = defaultdict(set)
    true_to_pred: dict[str, set[str]] = defaultdict(set)
    for t, p in zip(y_true, y_pred):
        pred_to_true[p].add(t)
        true_to_pred[t].add(p)

    print("  Sample over-merged groups:")
    shown = 0
    for p, ts in pred_to_true.items():
        if len(ts) > 1:
            print(f"    Predicted {p} merged {sorted(ts)}")
            shown += 1
            if shown >= limit:
                break
    if shown == 0:
        print("    (none)")

    print("  Sample split issues:")
    shown = 0
    for t, ps in true_to_pred.items():
        if len(ps) > 1:
            print(f"    Ground-truth {t} split across {len(ps)} clusters: {sorted(ps)[:5]}")
            shown += 1
            if shown >= limit:
                break
    if shown == 0:
        print("    (none)")


def main() -> None:
    data_path = Path(__file__).resolve().parent / "crash-report-categoriser" / "data" / "labelled-sample.txt"
    reports, y_true = load_labelled_sample(data_path)
    cal_r, cal_y, held_r, held_y, split_record = split_by_issue_groups(reports, y_true)

    split_file = Path(__file__).resolve().parent / "split_assignments.json"
    split_file.write_text(json.dumps(split_record, indent=2), encoding="utf-8")

    print(f"Loaded {len(reports)} reports ({len(set(y_true))} issues).")
    print(f"Calibration split: {len(cal_r)} reports, {len(set(cal_y))} issues.")
    print(f"Held-out split   : {len(held_r)} reports, {len(set(held_y))} issues (reserved).")
    print(f"Split assignments saved to: {split_file.name}\n")

    approaches = [
        ("1. Root exception only", run_baseline_root_exception),
        ("2. Root exc + 1st app frame", run_baseline_root_plus_app0),
        ("3. Exact normalized fingerprint", run_baseline_exact_fingerprint),
        ("4. Hybrid IncrementalGrouper (default)", run_hybrid_grouper),
    ]

    for name, fn in approaches:
        t0 = time.perf_counter()
        y_pred = fn(cal_r)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        m = compute_metrics(cal_y, y_pred)
        print(f"=== {name} ({elapsed_ms:.1f} ms) ===")
        print(
            f"  Actual={m.actual_issues} | Predicted={m.predicted_issues} | "
            f"Over-merged={m.over_merged_groups} | Split={m.split_issues}"
        )
        print(
            f"  Pairwise P={m.pairwise_precision:.3f} R={m.pairwise_recall:.3f} F1={m.pairwise_f1:.3f} | "
            f"B-cubed F1={m.bcubed_f1:.3f} | ARI={m.adjusted_rand_index:.3f}"
        )
        if name.startswith("4."):
            _print_error_examples(cal_r, cal_y, y_pred)
        print()


def evaluate_held_out() -> None:
    """Run frozen approaches on the reserved held-out split, full sample, and shuffled runs."""
    base_dir = Path(__file__).resolve().parent
    data_path = base_dir / "crash-report-categoriser" / "data" / "labelled-sample.txt"
    split_file = base_dir / "split_assignments.json"
    split_record = json.loads(split_file.read_text(encoding="utf-8"))
    held_issues = set(split_record["held_out_issues"])

    reports, y_true = load_labelled_sample(data_path)
    held_r, held_y = zip(*[(r, y) for r, y in zip(reports, y_true) if y in held_issues])
    held_r_list, held_y_list = list(held_r), list(held_y)

    approaches = [
        ("1. Root exception only", run_baseline_root_exception),
        ("2. Root exc + 1st app frame", run_baseline_root_plus_app0),
        ("3. Exact normalized fingerprint", run_baseline_exact_fingerprint),
        ("4. Hybrid IncrementalGrouper (frozen)", run_hybrid_grouper),
    ]

    results_out: dict = {
        "held_out": {},
        "full_sample_hybrid": {},
        "shuffle_sensitivity": [],
    }

    print(f"=== HELD-OUT SPLIT ({len(held_r_list)} reports, {len(held_issues)} issues) ===")
    for name, fn in approaches:
        t0 = time.perf_counter()
        y_pred = fn(held_r_list)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        m = compute_metrics(held_y_list, y_pred)
        print(f"--- {name} ({elapsed_ms:.1f} ms) ---")
        print(
            f"  Actual={m.actual_issues} | Predicted={m.predicted_issues} | "
            f"Over-merged={m.over_merged_groups} | Split={m.split_issues}"
        )
        print(
            f"  Pairwise P={m.pairwise_precision:.3f} R={m.pairwise_recall:.3f} F1={m.pairwise_f1:.3f} | "
            f"B-cubed F1={m.bcubed_f1:.3f} | ARI={m.adjusted_rand_index:.3f}"
        )
        results_out["held_out"][name] = {
            "time_ms": round(elapsed_ms, 2),
            "actual_issues": m.actual_issues,
            "predicted_issues": m.predicted_issues,
            "over_merged_groups": m.over_merged_groups,
            "split_issues": m.split_issues,
            "pairwise_precision": round(m.pairwise_precision, 4),
            "pairwise_recall": round(m.pairwise_recall, 4),
            "pairwise_f1": round(m.pairwise_f1, 4),
            "bcubed_f1": round(m.bcubed_f1, 4),
            "adjusted_rand_index": round(m.adjusted_rand_index, 4),
        }

    # Supplementary benchmark: full 500-report sample
    t0 = time.perf_counter()
    y_full_pred = run_hybrid_grouper(reports)
    full_ms = (time.perf_counter() - t0) * 1000
    m_full = compute_metrics(y_true, y_full_pred)
    print(f"\n=== FULL 500-REPORT BENCHMARK (Hybrid Frozen, {full_ms:.1f} ms) ===")
    print(
        f"  Actual={m_full.actual_issues} | Predicted={m_full.predicted_issues} | "
        f"Over-merged={m_full.over_merged_groups} | Split={m_full.split_issues}"
    )
    print(
        f"  Pairwise P={m_full.pairwise_precision:.3f} R={m_full.pairwise_recall:.3f} F1={m_full.pairwise_f1:.3f} | "
        f"B-cubed F1={m_full.bcubed_f1:.3f} | ARI={m_full.adjusted_rand_index:.3f}"
    )
    results_out["full_sample_hybrid"] = {
        "time_ms": round(full_ms, 2),
        "actual_issues": m_full.actual_issues,
        "predicted_issues": m_full.predicted_issues,
        "over_merged_groups": m_full.over_merged_groups,
        "split_issues": m_full.split_issues,
        "pairwise_precision": round(m_full.pairwise_precision, 4),
        "pairwise_recall": round(m_full.pairwise_recall, 4),
        "pairwise_f1": round(m_full.pairwise_f1, 4),
        "bcubed_f1": round(m_full.bcubed_f1, 4),
        "adjusted_rand_index": round(m_full.adjusted_rand_index, 4),
    }

    # Order sensitivity: 5 reproducible shuffled runs
    print("\n=== ORDER SENSITIVITY (5 SHUFFLED RUNS ON 500 REPORTS) ===")
    for seed in (101, 202, 303, 404, 505):
        idxs = list(range(len(reports)))
        random.Random(seed).shuffle(idxs)
        shuf_r = [reports[i] for i in idxs]
        shuf_y = [y_true[i] for i in idxs]
        y_shuf_pred = run_hybrid_grouper(shuf_r)
        ms = compute_metrics(shuf_y, y_shuf_pred)
        print(
            f"  Seed {seed}: Pred={ms.predicted_issues} | Over-merged={ms.over_merged_groups} | "
            f"Split={ms.split_issues} | PW-F1={ms.pairwise_f1:.3f} | B3-F1={ms.bcubed_f1:.3f} | ARI={ms.adjusted_rand_index:.3f}"
        )
        results_out["shuffle_sensitivity"].append(
            {
                "seed": seed,
                "predicted_issues": ms.predicted_issues,
                "over_merged_groups": ms.over_merged_groups,
                "split_issues": ms.split_issues,
                "pairwise_f1": round(ms.pairwise_f1, 4),
                "bcubed_f1": round(ms.bcubed_f1, 4),
                "adjusted_rand_index": round(ms.adjusted_rand_index, 4),
            }
        )

    out_path = base_dir / "evaluation_results.json"
    out_path.write_text(json.dumps(results_out, indent=2), encoding="utf-8")
    print(f"\nSaved evaluation results to: {out_path.name}")


if __name__ == "__main__":
    import sys

    if "--held-out" in sys.argv:
        evaluate_held_out()
    else:
        main()

