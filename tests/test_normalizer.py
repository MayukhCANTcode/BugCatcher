"""Tests for stack trace feature extraction and normalization (Phase 3A)."""

from __future__ import annotations

from datetime import datetime, timezone

from src.models import Report
from src.normalizer import NormalizedTrace, normalize_report


def _make_report(report_id: str, stack_trace: str) -> Report:
    return Report(
        report_id=report_id,
        timestamp=datetime(2026, 11, 2, 10, 0, 0, tzinfo=timezone.utc),
        release="1.0.0",
        user_id="u_1",
        device="Pixel 8",
        crashed=True,
        stack_trace=stack_trace,
    )


def test_equivalent_traces_with_changing_values_normalize_identically() -> None:
    trace_a = (
        "java.io.FileNotFoundException: /data/user/0/app/files/11111111-2222-3333-4444-555555555555.jpg "
        "at 2026-11-02T09:23:00Z ptr=0x7f8a1c00\n"
        "\tat java.io.FileInputStream.<init>(FileInputStream.java:146)\n"
        "\tat com.acme.app.AttachmentStore.open(AttachmentStore.kt:39)"
    )
    trace_b = (
        "java.io.FileNotFoundException: /data/user/0/app/files/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee.jpg "
        "at 2026-11-05T14:11:22Z ptr=0xdeadbeef\n"
        "\tat java.io.FileInputStream.<init>(FileInputStream.java:152)\n"
        "\tat com.acme.app.AttachmentStore.open(AttachmentStore.kt:44)"
    )

    rep_a = _make_report("r_a", trace_a)
    rep_b = _make_report("r_b", trace_b)
    norm_a = normalize_report(rep_a)
    norm_b = normalize_report(rep_b)

    assert isinstance(norm_a, NormalizedTrace)
    assert norm_a.normalized_message == norm_b.normalized_message
    assert "<UUID>" in norm_a.normalized_message
    assert "<TIMESTAMP>" in norm_a.normalized_message
    assert "<HEX>" in norm_a.normalized_message
    assert norm_a.frames == norm_b.frames
    assert norm_a.app_frames == ("com.acme.app.AttachmentStore.open(AttachmentStore.kt)",)
    # Original report data is preserved
    assert rep_a.stack_trace == trace_a


def test_meaningfully_different_errors_remain_distinguishable() -> None:
    trace_404 = (
        "com.acme.net.ApiException: HTTP 404 on fetchProfile\n"
        "\tat com.acme.net.Client.get(Client.kt:50)"
    )
    trace_500 = (
        "com.acme.net.ApiException: HTTP 500 on fetchProfile\n"
        "\tat com.acme.net.Client.get(Client.kt:50)"
    )

    norm_404 = normalize_report(_make_report("r_404", trace_404))
    norm_500 = normalize_report(_make_report("r_500", trace_500))

    assert "HTTP 404" in norm_404.normalized_message
    assert "HTTP 500" in norm_500.normalized_message
    assert norm_404.normalized_message != norm_500.normalized_message


def test_nested_and_suppressed_exceptions_and_multiline_message() -> None:
    trace = (
        "java.lang.RuntimeException: Sync failed for user\n"
        "on retry 3\n"
        "\tat com.acme.sync.SyncWorker.doWork(SyncWorker.kt:42)\n"
        "\tSuppressed: java.io.IOException: close failed\n"
        "\t\tat com.acme.sync.Stream.close(Stream.kt:10)\n"
        "Caused by: java.net.SocketTimeoutException: timeout after 5000 ms\n"
        "\tat java.net.Socket.connect(Socket.java:100)\n"
        "\t... 4 more"
    )
    norm = normalize_report(_make_report("r_nest", trace))

    assert norm.outer_exception == "java.lang.RuntimeException"
    assert norm.root_exception == "java.net.SocketTimeoutException"
    assert norm.cause_chain == ("java.lang.RuntimeException", "java.net.SocketTimeoutException")
    assert norm.original_message == "Sync failed for user\non retry 3"
    assert norm.normalized_message == "Sync failed for user on retry <NUM>"
    # Suppressed frames are excluded from primary frames
    assert all("Stream.close" not in f for f in norm.frames)
    assert "com.acme.sync.SyncWorker.doWork(SyncWorker.kt)" in norm.app_frames


def test_missing_app_frames_native_method_and_unknown_source() -> None:
    trace = (
        "java.lang.OutOfMemoryError: Failed to allocate 1024 bytes\n"
        "\tat android.graphics.BitmapFactory.nativeDecodeStream(Native Method)\n"
        "\tat java.lang.Thread.run(Unknown Source)"
    )
    norm = normalize_report(_make_report("r_noapp", trace))

    assert norm.app_frames == ()
    assert norm.frames == (
        "android.graphics.BitmapFactory.nativeDecodeStream(Native Method)",
        "java.lang.Thread.run(Unknown Source)",
    )

