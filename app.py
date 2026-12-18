"""CrashLens — Streamlit web dashboard for crash report categorisation and prioritisation."""

from __future__ import annotations

import tempfile
from pathlib import Path

import streamlit as st

from src.ranking import rank_issues
from src.tracker import ImportSummary, IssueTracker

DEFAULT_DB_PATH = Path("crashlens.db")


def get_tracker(db_path: Path = DEFAULT_DB_PATH) -> IssueTracker:
    """Return a session-scoped IssueTracker backed by SQLite."""
    if "tracker" not in st.session_state:
        st.session_state.tracker = IssueTracker(db_path=db_path)
    return st.session_state.tracker


def process_uploaded_bytes(
    tracker: IssueTracker, file_name: str, payload: bytes
) -> ImportSummary:
    """Write uploaded bytes to a temporary file preserving filename and import it."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir) / Path(file_name).name
        tmp_path.write_bytes(payload)
        return tracker.import_file(tmp_path)


def main() -> None:
    st.set_page_config(
        page_title="CrashLens — Crash Report Categoriser",
        page_icon="🔍",
        layout="wide",
    )

    st.title("CrashLens")
    st.caption("Deterministic crash report categorisation, lifecycle tracking, and impact prioritisation")

    tracker = get_tracker()

    # Sidebar: File Import & Reset
    with st.sidebar:
        st.header("Weekly File Import")
        uploaded = st.file_uploader("Upload weekly report (.txt)", type=["txt"])
        process_clicked = st.button(
            "Process File",
            type="primary",
            disabled=uploaded is None,
            use_container_width=True,
        )

        if process_clicked and uploaded is not None:
            try:
                summary = process_uploaded_bytes(tracker, uploaded.name, uploaded.getvalue())
                st.session_state.last_summary = summary
                st.success(
                    f"Processed **{summary.file_name}** in {summary.elapsed_ms:.1f} ms "
                    f"({summary.added_count} added, {summary.duplicate_count} duplicates, "
                    f"{summary.invalid_count} invalid)."
                )
            except ValueError as exc:
                st.warning(str(exc))
            except Exception as exc:
                st.error(f"Failed to process file: {exc}")

        st.divider()
        st.header("Session Controls")
        confirm_reset = st.checkbox("Confirm reset of all data")
        if st.button("Reset All Data", disabled=not confirm_reset, use_container_width=True):
            tracker.reset()
            st.session_state.pop("last_summary", None)
            st.info("All issues, reports, and import history have been cleared.")
            st.rerun()

    # Latest Import Summary
    summary: ImportSummary | None = st.session_state.get("last_summary")
    if summary is not None:
        st.subheader(f"Latest Import: `{summary.file_name}` (Import #{summary.import_index})")
        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("Reports Added", summary.added_count)
        c2.metric("Duplicates", summary.duplicate_count)
        c3.metric("Invalid", summary.invalid_count)
        c4.metric("Total Issues", summary.total_issues)
        c5.metric("Elapsed", f"{summary.elapsed_ms:.1f} ms")

        sc = summary.status_counts
        st.caption(
            f"Status breakdown — **new**: {sc.get('new', 0)} | "
            f"**ongoing**: {sc.get('ongoing', 0)} | "
            f"**back**: {sc.get('back', 0)} | "
            f"**quiet**: {sc.get('quiet', 0)}"
        )
        st.divider()

    # Prioritised Issues
    if not tracker.issues:
        st.info("No issues loaded yet. Upload a weekly `.txt` report file in the sidebar and click **Process File**.")
        return

    ranked = rank_issues(tracker.issues.values())

    st.subheader("Prioritised Issues")
    f1, f2 = st.columns([1, 2])
    status_filter = f1.selectbox("Filter by status", ["All", "new", "ongoing", "back", "quiet"])
    search_query = f2.text_input("Search by issue ID or title", "").strip().lower()

    filtered = [
        r
        for r in ranked
        if (status_filter == "All" or r.issue.status == status_filter)
        and (
            not search_query
            or search_query in r.issue.issue_id.lower()
            or search_query in r.issue.title.lower()
        )
    ]

    rows = [
        {
            "ID": r.issue.issue_id,
            "Status": r.issue.status,
            "Title": r.issue.title,
            "Impact Score": r.impact_score,
            "Cur Users": r.unique_affected_users,
            "Cur Crashed Users": r.unique_crashed_users,
            "Cur Reports": r.issue.current_file_reports,
            "Total Reports": r.issue.report_count,
            "Total Users": r.issue.user_count,
            "Releases": ", ".join(sorted(r.issue.releases)),
            "First Seen": r.issue.first_seen.strftime("%Y-%m-%d %H:%M"),
            "Last Seen": r.issue.last_seen.strftime("%Y-%m-%d %H:%M"),
        }
        for r in filtered
    ]
    st.dataframe(rows, use_container_width=True, hide_index=True)

    # Issue Detail View
    if not filtered:
        st.warning("No issues match the current filter.")
        return

    st.divider()
    st.subheader("Issue Details")
    options = {f"{r.issue.issue_id} — {r.issue.title} [{r.issue.status}]": r for r in filtered}
    selected_label = st.selectbox("Select an issue to inspect", list(options.keys()))
    sel = options[selected_label]
    iss = sel.issue

    d1, d2, d3, d4 = st.columns(4)
    d1.metric("Impact Score", sel.impact_score)
    d2.metric("Total Reports", iss.report_count)
    d3.metric("Total Users", iss.user_count)
    d4.metric("Status", iss.status)

    st.markdown(
        f"**Releases:** {', '.join(sorted(iss.releases))}  \n"
        f"**First Seen:** `{iss.first_seen.isoformat()}` | **Last Seen:** `{iss.last_seen.isoformat()}`"
    )

    st.markdown("**Example Stack Trace**")
    st.code(iss.example_stack_trace, language="text")

    with st.expander(f"All Associated Reports ({len(iss.reports)})"):
        page_size = 25
        total_pages = max(1, (len(iss.reports) + page_size - 1) // page_size)
        page = st.number_input("Report page", min_value=1, max_value=total_pages, value=1, step=1)
        start = (page - 1) * page_size
        end = min(start + page_size, len(iss.reports))
        st.caption(f"Showing reports {start + 1}–{end} of {len(iss.reports)} (Page {page}/{total_pages}).")
        for rep in iss.reports[start:end]:
            st.markdown(
                f"- `{rep.report_id}` | `{rep.timestamp.isoformat()}` | "
                f"release `{rep.release}` | user `{rep.user_id or 'anonymous'}` | "
                f"device `{rep.device}` | crashed=`{'yes' if rep.crashed else 'no'}`"
            )


if __name__ == "__main__":
    main()

