"""Synthetic robustness tests for IncrementalGrouper (Phase 3D)."""

from __future__ import annotations

from datetime import datetime, timezone

from src.grouper import IncrementalGrouper
from src.models import Report


def _rep(rid: str, trace: str, release: str = "1.0.0") -> Report:
    return Report(
        report_id=rid,
        timestamp=datetime(2026, 11, 2, 10, 0, 0, tzinfo=timezone.utc),
        release=release,
        user_id="u_1",
        device="Pixel 8",
        crashed=True,
        stack_trace=trace,
    )


def test_unrelated_package_names_and_moved_methods() -> None:
    grouper = IncrementalGrouper()
    r1 = _rep(
        "r1",
        "java.lang.IllegalStateException: Ledger balance mismatch\n"
        "\tat org.finapp.ledger.AccountService.reconcile(AccountService.kt:42)\n"
        "\tat org.finapp.api.LedgerController.post(LedgerController.kt:18)",
        release="1.0.0",
    )
    r2 = _rep(
        "r2",
        "java.lang.IllegalStateException: Ledger balance mismatch\n"
        "\tat org.finapp.core.ledger.AccountService.reconcile(AccountService.kt:55)\n"
        "\tat org.finapp.core.api.LedgerController.post(LedgerController.kt:22)",
        release="1.1.0",
    )
    id1, _, new1 = grouper.assign(r1)
    id2, _, new2 = grouper.assign(r2)
    assert new1 is True
    assert new2 is False
    assert id2 == id1


def test_changed_class_name_with_same_methods_and_nested_exception() -> None:
    grouper = IncrementalGrouper()
    r1 = _rep(
        "r1",
        "java.lang.RuntimeException: Payment gateway failed\n"
        "\tat io.shop.pay.OldGateway.charge(OldGateway.kt:10)\n"
        "Caused by: java.net.SocketTimeoutException: timeout after 3000 ms\n"
        "\tat java.net.Socket.connect(Socket.java:100)",
    )
    r2 = _rep(
        "r2",
        "java.lang.RuntimeException: Payment gateway failed\n"
        "\tat io.shop.pay.NewGateway.charge(NewGateway.kt:12)\n"
        "Caused by: java.net.SocketTimeoutException: timeout after 5000 ms\n"
        "\tat java.net.Socket.connect(Socket.java:100)",
    )
    id1, _, _ = grouper.assign(r1)
    id2, score, new2 = grouper.assign(r2)
    # With only 1 app frame whose class name changed, meth_sim=0.50 < 0.75,
    # so the conservative grouper keeps it separate rather than risking a false merge.
    assert new2 is True
    assert id2 != id1


def test_different_bugs_sharing_framework_frames_stay_separate() -> None:
    grouper = IncrementalGrouper()
    r1 = _rep(
        "r1",
        "java.lang.NullPointerException: null ref\n"
        "\tat net.music.player.AudioEngine.play(AudioEngine.kt:30)\n"
        "\tat android.os.Handler.dispatchMessage(Handler.java:106)\n"
        "\tat android.os.Looper.loop(Looper.java:289)",
    )
    r2 = _rep(
        "r2",
        "java.lang.NullPointerException: null ref\n"
        "\tat net.music.playlist.PlaylistEditor.remove(PlaylistEditor.kt:77)\n"
        "\tat android.os.Handler.dispatchMessage(Handler.java:106)\n"
        "\tat android.os.Looper.loop(Looper.java:289)",
    )
    id1, _, _ = grouper.assign(r1)
    id2, _, new2 = grouper.assign(r2)
    assert new2 is True
    assert id2 != id1


def test_issue_id_remains_stable_on_additional_matching_reports() -> None:
    grouper = IncrementalGrouper()
    base = (
        "java.lang.ArithmeticException: divide by zero\n"
        "\tat com.calc.engine.Evaluator.divide(Evaluator.kt:19)"
    )
    id1, _, _ = grouper.assign(_rep("r1", base))
    for i in range(2, 6):
        iid, _, is_new = grouper.assign(_rep(f"r{i}", base))
        assert is_new is False
        assert iid == id1
    assert len(grouper.issues[id1].report_ids) == 5

