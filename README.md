# CrashLens

**CrashLens** is a deterministic crash report categorisation, lifecycle tracking, and impact prioritisation tool with a Streamlit web dashboard and SQLite persistence.

## Features
- **Generic Report Parsing & Validation** (`src/parser.py`): Validates `=== report <ID> ===` headers, required fields (`time`, `release`, `device`, `crashed`), ISO-8601 timestamps, `yes`/`no` crash flags, and stack traces containing at least one `at ...(...)` frame. Rejects malformed reports independently and detects duplicates within and across files.
- **Stack Trace Normalization** (`src/normalizer.py`): Extracts outer/root exceptions, `Caused by:` chains, normalized messages (masking UUIDs, timestamps, hex addresses, memory sizes, and numbers while preserving HTTP status codes), and separates application frames from common runtime/framework frames using generic prefixes.
- **Hybrid Similarity & Incremental Grouping** (`src/similarity.py`, `src/grouper.py`): Groups reports into stable issue IDs (`iss_0001`, ...) using weighted multi-signal similarity, guardrails, candidate indexing, and multiple representative signatures per issue.
- **Lifecycle Tracking & Prioritisation** (`src/tracker.py`, `src/ranking.py`): Tracks `new`, `ongoing`, `back`, and `quiet` statuses across sequential imports and ranks active issues by `current_unique_affected_users + current_unique_crashed_users`.
- **SQLite Persistence** (`src/storage.py`): Stores imported file hashes (SHA-256), issues, reports, and representative signatures atomically in `crashlens.db`.
- **Streamlit Dashboard** (`app.py`): Upload weekly `.txt` files, view import summaries, filter/search prioritised issues, inspect stack traces, paginate through all associated reports, and reset state with explicit confirmation.

## Project Structure
```text
├── app.py                  # CrashLens Streamlit dashboard
├── evaluate.py             # Baseline & held-out clustering evaluation
├── explore_data.py         # Exploratory data analysis script
├── requirements.txt        # Python dependencies
├── README.md
├── DESIGN.md
├── src/
│   ├── models.py           # Report dataclass
│   ├── parser.py           # Parsing, validation, deduplication
│   ├── normalizer.py       # Feature extraction & normalization
│   ├── similarity.py       # Hybrid similarity & guardrails
│   ├── grouper.py          # IncrementalGrouper & candidate index
│   ├── tracker.py          # IssueTracker & lifecycle statuses
│   ├── storage.py          # SQLiteStorage persistence
│   └── ranking.py          # Impact scoring & sorting
└── tests/                  # Automated pytest suite (34 tests)
```

## Environment & Installation
- **Operating System**: Windows (tested on Windows 11)
- **Python**: Python 3.13.3
- **Dependencies**: `streamlit>=1.35.0`, `pytest>=8.0.0`

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

## Usage

### Launch the Streamlit Dashboard
```powershell
python -m streamlit run app.py
```
1. In the sidebar under **Weekly File Import**, upload `reports-week1.txt` through `reports-week4.txt` in order, clicking **Process File** after each upload.
2. To reset all persisted issues, reports, and import history, check **Confirm reset of all data** and click **Reset All Data**.

### Run Tests & Evaluation
Place the supplied dataset files (`reports-week1.txt`–`reports-week4.txt`, `labelled-sample.txt`) in `crash-report-categoriser/data/` (or `data/`), then run:
```powershell
python -m pytest -v
python evaluate.py
python evaluate.py --held-out
```

## Persistence & Validity Assumptions
- **Persistence**: `IssueTracker(db_path="crashlens.db")` restores all issues, reports, representative signatures, and SHA-256 file hashes on startup. Reimporting a file with an already-seen SHA-256 hash is blocked to prevent accidental lifecycle advancement.
- **Validity**: Follows the assignment specification: `time`, `release`, `device`, `crashed` (`yes`/`no`), and at least one stack frame are required; `user` is optional.

## AI Usage Disclosure
- **ChatGPT**: Assisted with planning, technical explanations, and prompt design.
- **Antigravity**: Assisted with implementation, debugging, and automated testing.
- **Manual Verification**: Dashboard verification and final review were performed by the user.

## Known Limitations
- **Order sensitivity**: Incremental grouping can vary slightly with report arrival order (e.g., 1 extra split on shuffled seed 202).
- **Single-frame class renames**: If an issue has only one application frame and its class name changes between releases, conservative matching keeps it separate (`meth_sim = 0.50 < 0.75`).
- **Anonymous reports**: Reports missing `user` are excluded from unique-user counts in impact scoring.
- **Scale**: In-memory report lists and `SequenceMatcher` comparisons become CPU/memory bottlenecks at 1,000× volume.

