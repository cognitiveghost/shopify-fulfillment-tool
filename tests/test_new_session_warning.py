"""Confirm before creating a session while others are active (ADR 0024, spec §3)."""

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from gui.main_window_pyside import MainWindow
from shared.components.confirm_dialog import ConfirmDialog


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


def test_no_active_session_creates_without_asking(main_window, asked):
    calls, _answer = asked

    main_window.actions_handler.create_new_session()

    assert calls == []
    assert _session_count(main_window) == 1


def test_an_active_session_asks_and_cancel_creates_nothing(main_window, asked):
    calls, answer = asked
    answer["value"] = False
    first = main_window.session_manager.create_session("acme")
    main_window.load_existing_session(first)

    main_window.actions_handler.create_new_session()

    assert _session_count(main_window) == 1
    assert main_window.session_path == first
    assert len(calls) == 1
    assert calls[0]["title"] == "Start another session?"
    assert calls[0]["verb"] == "Create session"
    assert Path(first).name in calls[0]["body"]


def test_accepting_creates_the_session(main_window, asked):
    calls, answer = asked
    answer["value"] = True
    main_window.session_manager.create_session("acme")

    main_window.actions_handler.create_new_session()

    assert len(calls) == 1
    assert _session_count(main_window) == 2


def test_more_than_five_are_summarised(main_window, asked):
    calls, answer = asked
    answer["value"] = False
    for _ in range(7):
        main_window.session_manager.create_session("acme")

    main_window.actions_handler.create_new_session()

    body = calls[0]["body"]
    assert body.count("•") == 5
    assert "…and 2 more" in body


def test_a_failing_lookup_still_creates(main_window, asked, monkeypatch):
    calls, _answer = asked

    def broken(*_args, **_kwargs):
        raise OSError("share went away")

    monkeypatch.setattr(main_window.session_manager, "list_client_sessions", broken)

    main_window.actions_handler.create_new_session()

    assert calls == []
    assert main_window.session_path is not None
    assert Path(main_window.session_path).is_dir()


def test_completed_sessions_do_not_count(main_window, asked):
    calls, _answer = asked
    first = main_window.session_manager.create_session("acme")
    main_window.session_manager.update_session_status(first, "completed", manual=True)

    main_window.actions_handler.create_new_session()

    assert calls == []
    assert _session_count(main_window) == 2
