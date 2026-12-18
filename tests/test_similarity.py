"""Tests for hybrid crash similarity (Phase 3B)."""

from __future__ import annotations

from datetime import datetime, timezone

from src.models import Report
from src.normalizer import normalize_report
from src.similarity import SimilarityConfig, compute_similarity


def _rep(rid: str, trace: str) -> Report:
    return Report(
        report_id=rid,
        timestamp=datetime(2026, 11, 2, 10, 0, 0, tzinfo=timezone.utc),
        release="1.0.0",
        user_id="u_1",
        device="Pixel 8",
        crashed=True,
        stack_trace=trace,
    )


def test_same_bug_with_changing_lines_and_memory_sizes() -> None:
    t1 = (
        "java.lang.OutOfMemoryError: Failed to allocate 41551771 bytes, 30MB until OOM\n"
        "\tat java.util.Arrays.copyOf(Arrays.java:3584)\n"
        "\tat com.example.img.ImageLoader.decode(ImageLoader.kt:96)\n"
        "\tat com.example.ui.FeedView.bind(FeedView.kt:40)"
    )
    t2 = (
        "java.lang.OutOfMemoryError: Failed to allocate 36725862 bytes, 28MB until OOM\n"
        "\tat java.util.Arrays.copyOf(Arrays.java:3590)\n"
        "\tat com.example.img.ImageLoader.decode(ImageLoader.kt:104)\n"
        "\tat com.example.ui.FeedView.bind(FeedView.kt:45)"
    )
    score = compute_similarity(normalize_report(_rep("r1", t1)), normalize_report(_rep("r2", t2)))
    assert score >= 0.90


def test_different_bugs_sharing_exception_and_framework_frames_do_not_merge() -> None:
    t1 = (
        "java.lang.NullPointerException: Attempt to invoke virtual method on null\n"
        "\tat com.example.profile.ProfileEditor.save(ProfileEditor.kt:42)\n"
        "\tat android.view.View.performClick(View.java:7673)\n"
        "\tat android.os.Looper.loop(Looper.java:289)"
    )
    t2 = (
        "java.lang.NullPointerException: Attempt to invoke virtual method on null\n"
        "\tat com.example.billing.CheckoutFlow.confirm(CheckoutFlow.kt:88)\n"
        "\tat android.view.View.performClick(View.java:7673)\n"
        "\tat android.os.Looper.loop(Looper.java:289)"
    )
    cfg = SimilarityConfig()
    score = compute_similarity(normalize_report(_rep("r1", t1)), normalize_report(_rep("r2", t2)), cfg)
    assert score < cfg.match_threshold


def test_http_status_code_difference_blocks_merge() -> None:
    t1 = (
        "com.example.net.ApiException: HTTP 404 Not Found\n"
        "\tat com.example.net.ApiClient.fetch(ApiClient.kt:50)"
    )
    t2 = (
        "com.example.net.ApiException: HTTP 500 Internal Server Error\n"
        "\tat com.example.net.ApiClient.fetch(ApiClient.kt:50)"
    )
    score = compute_similarity(normalize_report(_rep("r1", t1)), normalize_report(_rep("r2", t2)))
    assert score == 0.0


def test_nested_exceptions_preserve_cause_messages_and_match() -> None:
    t1 = (
        "java.lang.RuntimeException: Sync failed for 6 entries\n"
        "\tat com.example.sync.SyncWorker.doWork(SyncWorker.kt:40)\n"
        "Caused by: java.net.SocketTimeoutException: timeout after 5000 ms\n"
        "\tat java.net.Socket.connect(Socket.java:100)"
    )
    t2 = (
        "java.lang.RuntimeException: Sync failed for 12 entries\n"
        "\tat com.example.sync.SyncWorker.doWork(SyncWorker.kt:45)\n"
        "Caused by: java.net.SocketTimeoutException: timeout after 10000 ms\n"
        "\tat java.net.Socket.connect(Socket.java:105)"
    )
    n1 = normalize_report(_rep("r1", t1))
    n2 = normalize_report(_rep("r2", t2))
    assert len(n1.causes) == 2
    assert n1.causes[1].normalized_message == "timeout after <NUM> ms"
    assert compute_similarity(n1, n2) >= 0.90


def test_missing_app_frames_still_matches_identical_framework_trace() -> None:
    t1 = (
        "java.lang.OutOfMemoryError: Failed to allocate 1024 bytes\n"
        "\tat android.graphics.BitmapFactory.nativeDecodeStream(Native Method)\n"
        "\tat android.graphics.BitmapFactory.decodeStream(BitmapFactory.java:500)"
    )
    t2 = (
        "java.lang.OutOfMemoryError: Failed to allocate 2048 bytes\n"
        "\tat android.graphics.BitmapFactory.nativeDecodeStream(Native Method)\n"
        "\tat android.graphics.BitmapFactory.decodeStream(BitmapFactory.java:505)"
    )
    cfg = SimilarityConfig()
    score = compute_similarity(normalize_report(_rep("r1", t1)), normalize_report(_rep("r2", t2)), cfg)
    assert score >= cfg.match_threshold

