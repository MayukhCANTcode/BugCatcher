# CrashLens Design Document

## 1. Same Issue: Grouping & Similarity
- **Chosen**: A deterministic hybrid similarity (`src/similarity.py`) over normalized traces (`src/normalizer.py`) combined with `IncrementalGrouper` (`src/grouper.py`). Each trace extracts `outer_exception`, `root_exception`, `cause_chain`, normalized messages (masking UUIDs, timestamps, hex addresses, memory sizes, and numbers while preserving HTTP status codes), and separates application frames from framework frames using generic prefixes. Similarity is:
  $$\text{score} = 0.15 S_{\text{exc}} + 0.25 S_{\text{msg}} + 0.40 S_{\text{app}} + 0.10 S_{\text{all}} + 0.10 S_{\text{meth}}$$
  with `match_threshold = 0.65`, guardrails blocking incompatible root/outer exceptions, conflicting HTTP status codes, and framework-only merges when application frames are disjoint (`meth_sim < 0.25`). Each issue retains up to 5 representative signatures.
- **Rejected**:
  1. *Root exception only*: Over-merged distinct bugs sharing common exceptions (held-out Pairwise F1 = `0.732`, 2 over-merged).
  2. *Root exception + 1st app frame*: Faster (`66.5 ms` vs `506.3 ms` on held-out) and matched the rounded held-out Pairwise F1 (`0.962`), but split issues on the calibration split (`0.908` Pairwise F1, 2 split issues) where top app frames varied.
  3. *Exact normalized fingerprint*: Brittle to minor stack variations (held-out Pairwise F1 = `0.811`, 9 split issues).
- **Evidence**: On the 305-report calibration split, the hybrid grouper achieved `1.000` Pairwise F1 (`1.000` B-cubed F1, `1.000` ARI). On the 195-report held-out split, it achieved `0.962` Pairwise F1 (`0.967` B-cubed F1, `0.958` ARI, 1 over-merged, 1 split). On the full 500-report sample, it achieved `0.991` Pairwise F1 (`0.987` B-cubed F1, `0.990` ARI).

## 2. Importance: Prioritisation Formula
- **Chosen**: Rank active issues (`status != "quiet"`) before `quiet` issues, then sort by descending `impact_score = current_unique_affected_users + current_unique_crashed_users`, breaking ties by unique affected users, crash report count, total current-file report count, and `issue_id` (`src/ranking.py`).
- **Rejected**:
  - *Cumulative report count*: Surfaces old, already-fixed issues instead of what is hurting users right now.
  - *Raw current-file report count*: A single user hitting a retry loop can inflate priority above widespread crashes.
- **Evidence**: Using unique users per category ensures each user is counted once as affected and once if they crashed (giving crashes 2× weight over caught errors). Missing `user` IDs are excluded from user counts so anonymous bursts cannot skew user impact, though they remain in report/crash tie-breakers.

## 3. Identity: Releases, Renames & Lifecycle
- **Chosen**: Stable internal IDs (`iss_0001`, ...) persisted in SQLite (`src/storage.py`), sequential import-index lifecycle (`new`, `ongoing`, `back`, `quiet` in `src/tracker.py`), and a conservative class/method fallback (`meth_sim >= 0.75` with `exc_sim >= 0.8` and `msg_sim >= 0.8`) when package paths change across releases.
- **Rejected**: Calendar-date lifecycle windows (sensitive to delayed uploads) and aggressive fuzzy-only matching (risks false merges across unrelated features).
- **Evidence**: Cross-session restart tests confirm identical IDs and statuses across restarts. Limitation: if a class is renamed *and* only 1 app frame is present, `meth_sim = 0.50 < 0.75`, so it stays separate rather than risking a false merge. Also, 1 of 5 shuffled orderings (seed 202) produced 1 extra split (`0.982` vs `0.991` Pairwise F1).

## 4. Scale: 1,000× Volume Bottlenecks
- **Current**: Weeks 1–4 (~5,600–6,400 blocks each) import in ~19.5–26.7 s.
- **What breaks first at 1,000× (~6M reports/week)**:
  1. *Memory*: `TrackedIssue.reports` and `SQLiteStorage.load_into_tracker` load all `Report` objects into RAM.
  2. *CPU*: `SequenceMatcher` similarity inside `IncrementalGrouper.assign` even with candidate indexing.
  3. *Database*: Rewriting all `representatives` per import (`DELETE FROM representatives`).
- **Practical improvements**: Stream reports without retaining full `Report` objects in RAM (fetch per-issue pages from SQLite on demand), replace `SequenceMatcher` with token-hash/MinHash prefiltering, and append only new representatives to SQLite.

