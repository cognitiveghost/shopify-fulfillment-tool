"""Confirm before creating a session while others are active (ADR 0024, spec §3)."""

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QProgressDialog
from session_queue_support import wait_session_jobs

from gui.main_window_pyside import MainWindow
from shared.components.confirm_dialog import ConfirmDialog
from shopify_tool.session_manager import SessionManagerError


@pytest.fixture
def main_window(tmp_path, monkeypatch, qapp):
    monkeypatch.setenv("FULFILLMENT_SERVER_PATH", str(tmp_path))
    win = MainWindow()
    win.show()
    QApplication.processEvents()
    win.profile_manager.create_client_profile("acme", "Client Acme")
    win.current_client_id = "acme"
    win.load_client_config("acme")
    yield win
    win.close()


@pytest.fixture
def asked(monkeypatch):
    """Records every ConfirmDialog.ask call; the answer is set by the test."""
    calls = []
    answer = {"value": True}

    def fake_ask(parent, *, title, body, verb, require_text=None):
        calls.append({"title": title, "body": body, "verb": verb})
        return answer["value"]

    monkeypatch.setattr(ConfirmDialog, "ask", fake_ask)
    return calls, answer


def _session_count(win):
    return len(win.session_manager.list_client_sessions("acme"))


def test_creating_shows_no_extra_window_and_a_wait_cursor(main_window, asked, qtbot):
    main_window.actions_handler.create_new_session()

    extra = [w for w in QApplication.topLevelWidgets() if w.isVisible() and w is not main_window]
    assert extra == []
    assert QApplication.overrideCursor() is not None

    wait_session_jobs(qtbot, main_window)

    assert QApplication.overrideCursor() is None
    assert main_window.findChildren(QProgressDialog) == []
    assert _session_count(main_window) == 1


def test_a_failed_create_shows_the_error_and_keeps_the_session(main_window, asked, qtbot, monkeypatch):
    _calls, _answer = asked
    first = main_window.session_manager.create_session("acme")
    main_window.load_existing_session(first)
    wait_session_jobs(qtbot, main_window)

    def refuse(_client):
        raise SessionManagerError("boom")

    titles = []
    monkeypatch.setattr(main_window.session_manager, "create_session", refuse)
    monkeypatch.setattr("gui.actions_handler.show_error", lambda _parent, title, *_rest: titles.append(title))

    main_window.actions_handler.create_new_session()
    wait_session_jobs(qtbot, main_window)

    assert main_window.session_path == first
    assert titles == ["The session wasn't created"]


def test_two_quick_creates_make_one_session(main_window, asked, qtbot):
    main_window.actions_handler.create_new_session()
    main_window.actions_handler.create_new_session()
    wait_session_jobs(qtbot, main_window)

    assert _session_count(main_window) == 1


def test_a_client_switch_during_create_keeps_the_window_on_the_new_client(main_window, qtbot, monkeypatch):
    real_create = main_window.session_manager.create_session

    def switch_then_create(client):
        main_window.current_client_id = "other"
        return real_create(client)

    monkeypatch.setattr(main_window.session_manager, "create_session", switch_then_create)

    main_window.actions_handler.create_new_session()
    wait_session_jobs(qtbot, main_window)

    assert _session_count(main_window) == 1
    assert main_window.session_path is None


def test_no_active_session_creates_without_asking(main_window, asked, qtbot):
    calls, _answer = asked

    main_window.actions_handler.create_new_session()
    wait_session_jobs(qtbot, main_window)

    assert calls == []
    assert _session_count(main_window) == 1


def test_an_active_session_asks_and_cancel_creates_nothing(main_window, asked, qtbot):
    calls, answer = asked
    answer["value"] = False
    first = main_window.session_manager.create_session("acme")
    main_window.load_existing_session(first)
    wait_session_jobs(qtbot, main_window)

    main_window.actions_handler.create_new_session()
    wait_session_jobs(qtbot, main_window)

    assert _session_count(main_window) == 1
    assert main_window.session_path == first
    assert len(calls) == 1
    assert calls[0]["title"] == "Start another session?"
    assert calls[0]["verb"] == "Create session"
    assert Path(first).name in calls[0]["body"]


def test_accepting_creates_the_session(main_window, asked, qtbot):
    calls, answer = asked
    answer["value"] = True
    main_window.session_manager.create_session("acme")

    main_window.actions_handler.create_new_session()
    wait_session_jobs(qtbot, main_window)

    assert len(calls) == 1
    assert _session_count(main_window) == 2


def test_more_than_five_are_summarised(main_window, asked, qtbot):
    calls, answer = asked
    answer["value"] = False
    for _ in range(7):
        main_window.session_manager.create_session("acme")

    main_window.actions_handler.create_new_session()
    wait_session_jobs(qtbot, main_window)

    body = calls[0]["body"]
    assert body.count("•") == 5
    assert "…and 2 more" in body


def test_a_failing_lookup_still_creates(main_window, asked, qtbot, monkeypatch):
    calls, _answer = asked

    def broken(*_args, **_kwargs):
        raise OSError("share went away")

    monkeypatch.setattr(main_window.session_manager, "list_client_sessions", broken)

    main_window.actions_handler.create_new_session()
    wait_session_jobs(qtbot, main_window)

    assert calls == []
    assert main_window.session_path is not None
    assert Path(main_window.session_path).is_dir()


def test_completed_sessions_do_not_count(main_window, asked, qtbot):
    calls, _answer = asked
    first = main_window.session_manager.create_session("acme")
    main_window.session_manager.update_session_status(first, "completed", manual=True)

    main_window.actions_handler.create_new_session()
    wait_session_jobs(qtbot, main_window)

    assert calls == []
    assert _session_count(main_window) == 2


def test_a_packed_session_waiting_to_be_closed_is_not_warned_about(main_window, asked, qtbot):
    calls, _answer = asked
    packed = main_window.session_manager.create_session("acme")
    main_window.session_manager.update_session_info(
        packed,
        {
            "statistics": {"packing_lists": ["a"]},
            "packing_progress": {"a": {"status": "completed"}},
        },
    )

    main_window.actions_handler.create_new_session()
    wait_session_jobs(qtbot, main_window)

    assert calls == []
    assert _session_count(main_window) == 2
