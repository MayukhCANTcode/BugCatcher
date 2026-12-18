"""Exploratory Data Analysis for the Crash Report Categoriser dataset.

Examines weekly report files (reports-week1.txt .. reports-week4.txt) and
labelled-sample.txt using generic parsing and comparison logic without
hardcoding app-specific rules or issue labels.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path

REPORT_HEADER_RE = re.compile(r"^===\s*report\s+(\S+)\s*===$")
KEY_VALUE_RE = re.compile(r"^([a-zA-Z_][a-zA-Z0-9_]*):\s*(.*)$")
FRAME_RE = re.compile(r"^\s*at\s+([^\s(]+)\(([^)]*)\)\s*$")
CAUSED_BY_RE = re.compile(r"^\s*Caused by:\s*(.+)$")
SUPPRESSED_RE = re.compile(r"^\s*Suppressed:\s*(.+)$")

REQUIRED_FIELDS = ("time", "release", "device", "crashed")
WEEKLY_FILES = [
    "reports-week1.txt",
    "reports-week2.txt",
    "reports-week3.txt",
    "reports-week4.txt",
]


def find_data_dir() -> Path:
    """Locate the data directory relative to the script."""
    base = Path(__file__).resolve().parent
    candidates = [
        base / "data",
        base / "crash-report-categoriser" / "data",
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    raise FileNotFoundError(f"Could not find data directory in {candidates}")


def split_report_blocks(lines: list[str]) -> tuple[list[list[str]], list[str]]:
    """Split file lines into raw report blocks starting at '=== report ... ==='.

    Returns (blocks, leading_orphan_lines).
    """
    blocks: list[list[str]] = []
    current: list[str] | None = None
    orphans: list[str] = []

    for line in lines:
        stripped = line.rstrip("\r\n")
        if stripped.startswith("=== ") and stripped.endswith(" ==="):
            if current is not None:
                blocks.append(current)
            current = [stripped]
        else:
            if current is None:
                if stripped.strip():
                    orphans.append(stripped)
            else:
                current.append(stripped)

    if current is not None:
        blocks.append(current)

    return blocks, orphans


def parse_block(block: list[str]) -> dict:
    """Parse a single report block into structured fields and validation info."""
    header = block[0]
    header_match = REPORT_HEADER_RE.match(header)
    report_id = header_match.group(1) if header_match else None

    fields: dict[str, str] = {}
    duplicate_fields: list[str] = []
    trace_lines: list[str] = []
    in_trace = False

    for line in block[1:]:
        if not in_trace:
            if not line.strip():
                in_trace = True
                continue
            kv_match = KEY_VALUE_RE.match(line)
            if kv_match:
                key, val = kv_match.group(1), kv_match.group(2).strip()
                if key in fields:
                    duplicate_fields.append(key)
                fields[key] = val
            else:
                # Non-key-value line before blank line: treat as start of trace
                in_trace = True
                trace_lines.append(line)
        else:
            if line.strip():
                trace_lines.append(line)

    missing_required = [f for f in REQUIRED_FIELDS if not fields.get(f)]
    has_trace = len(trace_lines) > 0

    invalid_reasons: list[str] = []
    if report_id is None:
        invalid_reasons.append("malformed_header")
    if missing_required:
        invalid_reasons.append(f"missing_fields({','.join(missing_required)})")
    if not has_trace:
        invalid_reasons.append("missing_stack_trace")

    is_valid = len(invalid_reasons) == 0

    return {
        "report_id": report_id,
        "header": header,
        "fields": fields,
        "duplicate_fields": duplicate_fields,
        "trace_lines": trace_lines,
        "is_valid": is_valid,
        "invalid_reasons": invalid_reasons,
    }


def extract_exception_info(trace_lines: list[str]) -> dict:
    """Extract top-level exception, nested exceptions, and stack frames."""
    top_exception = None
    nested_exceptions: list[str] = []
    suppressed_count = 0
    frames: list[tuple[str, str]] = []  # (qualified_method, location)

    for i, line in enumerate(trace_lines):
        if i == 0 and not FRAME_RE.match(line):
            top_exception = line.split(":", 1)[0].strip()
            continue

        caused_match = CAUSED_BY_RE.match(line)
        if caused_match:
            exc_part = caused_match.group(1).split(":", 1)[0].strip()
            nested_exceptions.append(exc_part)
            continue

        sup_match = SUPPRESSED_RE.match(line)
        if sup_match:
            suppressed_count += 1
            continue

        frame_match = FRAME_RE.match(line)
        if frame_match:
            frames.append((frame_match.group(1), frame_match.group(2)))

    return {
        "top_exception": top_exception,
        "nested_exceptions": nested_exceptions,
        "suppressed_count": suppressed_count,
        "frames": frames,
    }


def normalize_frame_no_line(method: str, location: str) -> str:
    """Normalize a stack frame by stripping line numbers."""
    if ":" in location:
        file_part = location.split(":", 1)[0]
        return f"{method}({file_part})"
    return f"{method}({location})"


def analyze_files(data_dir: Path) -> None:
    """Run full exploratory analysis on weekly files and labelled-sample.txt."""
    seen_ids_global: set[str] = set()
    all_valid_reports: list[dict] = []

    print("=" * 72)
    print("1. WEEKLY FILES OVERVIEW, VALIDITY & DUPLICATES")
    print("=" * 72)

    for fname in WEEKLY_FILES:
        fpath = data_dir / fname
        lines = fpath.read_text(encoding="utf-8", errors="replace").splitlines()
        blocks, orphans = split_report_blocks(lines)
        parsed = [parse_block(b) for b in blocks]

        seen_in_file: set[str] = set()
        valid_count = 0
        invalid_count = 0
        dup_in_file = 0
        dup_cross_file = 0
        missing_user = 0
        invalid_reason_counts: Counter[str] = Counter()
        field_keys: Counter[str] = Counter()
        crashed_counts: Counter[str] = Counter()
        release_counts: Counter[str] = Counter()

        for rep in parsed:
            for k in rep["fields"]:
                field_keys[k] += 1

            if not rep["is_valid"]:
                invalid_count += 1
                for r in rep["invalid_reasons"]:
                    invalid_reason_counts[r] += 1
                continue

            rid = rep["report_id"]
            if rid in seen_in_file:
                dup_in_file += 1
                continue
            if rid in seen_ids_global:
                dup_cross_file += 1
                continue

            seen_in_file.add(rid)
            seen_ids_global.add(rid)
            valid_count += 1

            if not rep["fields"].get("user"):
                missing_user += 1
            crashed_counts[rep["fields"].get("crashed", "")] += 1
            release_counts[rep["fields"].get("release", "")] += 1

            rep["source_file"] = fname
            rep["exc_info"] = extract_exception_info(rep["trace_lines"])
            all_valid_reports.append(rep)

        print(f"\n--- {fname} ---")
        print(f"  Total blocks       : {len(blocks)}")
        print(f"  Orphan lines       : {len(orphans)}")
        print(f"  Valid unique       : {valid_count}")
        print(f"  Invalid/malformed  : {invalid_count}")
        if invalid_reason_counts:
            print(f"    Invalid reasons  : {dict(invalid_reason_counts)}")
        print(f"  Duplicate (in-file): {dup_in_file}")
        print(f"  Duplicate (prior)  : {dup_cross_file}")
        print(f"  Missing 'user'     : {missing_user}")
        print(f"  Crashed values     : {dict(crashed_counts)}")
        print(f"  Releases           : {dict(release_counts)}")
        print(f"  Header keys seen   : {dict(field_keys)}")

    print("\n" + "=" * 72)
    print("2. EXCEPTION TYPES & NESTED EXCEPTIONS (ALL VALID WEEKLY REPORTS)")
    print("=" * 72)
    top_exc_counts: Counter[str] = Counter()
    nested_count = 0
    nesting_depths: Counter[int] = Counter()
    nested_pairs: Counter[tuple[str, str]] = Counter()
    suppressed_reports = 0

    for rep in all_valid_reports:
        info = rep["exc_info"]
        top_exc_counts[info["top_exception"] or "<none>"] += 1
        depth = len(info["nested_exceptions"])
        nesting_depths[depth] += 1
        if depth > 0:
            nested_count += 1
            nested_pairs[(info["top_exception"] or "<none>", info["nested_exceptions"][-1])] += 1
        if info["suppressed_count"] > 0:
            suppressed_reports += 1

    print(f"Total valid unique reports across weeks 1-4: {len(all_valid_reports)}")
    print(f"Unique top-level exception types: {len(top_exc_counts)}")
    print("Top 15 top-level exceptions:")
    for exc, cnt in top_exc_counts.most_common(15):
        print(f"  {cnt:5d}  {exc}")

    print(f"\nReports with nested 'Caused by:' : {nested_count} ({nested_count / len(all_valid_reports):.1%})")
    print(f"Reports with 'Suppressed:'       : {suppressed_reports}")
    print(f"Nesting depth distribution       : {dict(sorted(nesting_depths.items()))}")
    print("Top 10 (outer -> innermost) exception pairs:")
    for (outer, inner), cnt in nested_pairs.most_common(10):
        print(f"  {cnt:5d}  {outer}  ->  {inner}")

    print("\n" + "=" * 72)
    print("3. STACK TRACE PATTERNS ACROSS RELEASES")
    print("=" * 72)
    by_release: dict[str, list[dict]] = defaultdict(list)
    for rep in all_valid_reports:
        by_release[rep["fields"]["release"]].append(rep)

    for rel in sorted(by_release):
        reps = by_release[rel]
        frame_lens = [len(r["exc_info"]["frames"]) for r in reps]
        native_frames = sum(
            1 for r in reps for _, loc in r["exc_info"]["frames"] if loc == "Native Method"
        )
        unknown_frames = sum(
            1 for r in reps for _, loc in r["exc_info"]["frames"] if loc == "Unknown Source"
        )
        print(
            f"  Release {rel:8s}: {len(reps):5d} reports | "
            f"frames min/med/max = {min(frame_lens)}/{statistics.median(frame_lens):.1f}/{max(frame_lens)} | "
            f"Native={native_frames}, Unknown={unknown_frames}"
        )

    # Check how often identical normalized frame sequences appear across multiple releases
    norm_seq_releases: dict[tuple[str, ...], set[str]] = defaultdict(set)
    norm_seq_raw_variants: dict[tuple[str, ...], set[tuple[str, ...]]] = defaultdict(set)
    for rep in all_valid_reports:
        frames = rep["exc_info"]["frames"]
        if not frames:
            continue
        norm_seq = tuple(normalize_frame_no_line(m, l) for m, l in frames)
        raw_seq = tuple(f"{m}({l})" for m, l in frames)
        norm_seq_releases[norm_seq].add(rep["fields"]["release"])
        norm_seq_raw_variants[norm_seq].add(raw_seq)

    multi_rel_seqs = sum(1 for rels in norm_seq_releases.values() if len(rels) > 1)
    line_shifted_seqs = sum(1 for vars_ in norm_seq_raw_variants.values() if len(vars_) > 1)
    print(f"\nUnique normalized frame sequences (line numbers stripped): {len(norm_seq_releases)}")
    print(f"Sequences appearing in >1 release                        : {multi_rel_seqs}")
    print(f"Sequences with >1 line-number variant                    : {line_shifted_seqs}")

    print("\n" + "=" * 72)
    print("4. GROUND-TRUTH ISSUES IN labelled-sample.txt")
    print("=" * 72)
    sample_path = data_dir / "labelled-sample.txt"
    s_lines = sample_path.read_text(encoding="utf-8", errors="replace").splitlines()
    s_blocks, _ = split_report_blocks(s_lines)
    s_parsed = [parse_block(b) for b in s_blocks]

    issue_reports: dict[str, list[dict]] = defaultdict(list)
    for rep in s_parsed:
        rep["exc_info"] = extract_exception_info(rep["trace_lines"])
        iid = rep["fields"].get("issue_id", "<missing>")
        issue_reports[iid].append(rep)

    counts = sorted([len(v) for v in issue_reports.values()], reverse=True)
    print(f"Total blocks in labelled-sample.txt: {len(s_parsed)}")
    print(f"Unique issue_ids                   : {len(issue_reports)}")
    print(
        f"Reports per issue (min/med/mean/max): "
        f"{min(counts)} / {statistics.median(counts):.1f} / {statistics.mean(counts):.1f} / {max(counts)}"
    )
    print("Issue distribution (sorted by count):")
    for iid, reps in sorted(issue_reports.items(), key=lambda x: len(x[1]), reverse=True):
        excs = Counter(r["exc_info"]["top_exception"] for r in reps)
        top_e, top_c = excs.most_common(1)[0]
        print(f"  {iid:10s}: {len(reps):3d} reports (top exc: {top_e} [{top_c}])")

    print("\n" + "=" * 72)
    print("5. SAME ISSUE WITH DIFFERENT STACK TRACES (from labelled-sample.txt)")
    print("=" * 72)
    shown_same = 0
    for iid, reps in sorted(issue_reports.items(), key=lambda x: len(x[1]), reverse=True):
        distinct_traces = {}
        for r in reps:
            norm_sig = (
                r["exc_info"]["top_exception"],
                tuple(normalize_frame_no_line(m, l) for m, l in r["exc_info"]["frames"][:4]),
            )
            if norm_sig not in distinct_traces:
                distinct_traces[norm_sig] = r
        if len(distinct_traces) >= 2:
            shown_same += 1
            print(f"\nExample {shown_same}: {iid} has {len(distinct_traces)} distinct normalized top-4-frame signatures:")
            for idx, (sig, r) in enumerate(list(distinct_traces.items())[:2], 1):
                print(f"  Variant {idx} (report {r['report_id']}, exc={sig[0]}):")
                for frame in sig[1]:
                    print(f"    at {frame}")
            if shown_same >= 3:
                break

    print("\n" + "=" * 72)
    print("6. DIFFERENT ISSUES WITH SIMILAR STACK TRACES (from labelled-sample.txt)")
    print("=" * 72)
    # Compare normalized frame sets between different issues using Jaccard similarity
    issue_sigs: list[tuple[str, str, str | None, set[str]]] = []
    for iid, reps in issue_reports.items():
        # Pick representative report per (issue_id, top_exception, frame_set)
        seen_rep_sigs: set[tuple[str | None, frozenset[str]]] = set()
        for r in reps:
            fset = frozenset(normalize_frame_no_line(m, l) for m, l in r["exc_info"]["frames"])
            key = (r["exc_info"]["top_exception"], fset)
            if fset and key not in seen_rep_sigs:
                seen_rep_sigs.add(key)
                issue_sigs.append((iid, r["report_id"], r["exc_info"]["top_exception"], set(fset)))

    similar_pairs: list[tuple[float, tuple, tuple]] = []
    for i in range(len(issue_sigs)):
        for j in range(i + 1, len(issue_sigs)):
            a, b = issue_sigs[i], issue_sigs[j]
            if a[0] == b[0]:
                continue
            inter = len(a[3] & b[3])
            union = len(a[3] | b[3])
            if union == 0:
                continue
            jaccard = inter / union
            if jaccard >= 0.5:
                similar_pairs.append((jaccard, a, b))

    similar_pairs.sort(key=lambda x: x[0], reverse=True)
    seen_issue_pairs: set[tuple[str, str]] = set()
    shown_diff = 0
    for jaccard, a, b in similar_pairs:
        pair_key = tuple(sorted((a[0], b[0])))
        if pair_key in seen_issue_pairs:
            continue
        seen_issue_pairs.add(pair_key)
        shown_diff += 1
        shared = sorted(a[3] & b[3])
        print(f"\nExample {shown_diff}: {a[0]} ({a[1]}, exc={a[2]}) vs {b[0]} ({b[1]}, exc={b[2]}) | Jaccard={jaccard:.2f}")
        print(f"  Shared frames ({len(shared)}):")
        for f in shared[:5]:
            print(f"    at {f}")
        if shown_diff >= 3:
            break


if __name__ == "__main__":
    analyze_files(find_data_dir())

