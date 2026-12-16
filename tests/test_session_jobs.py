"""MainWindow.run_session_job: one session job at a time, a wait cursor, input held (spec §2.1)."""

import threading

import pytest
import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton
from session_queue_support import wait_session_jobs

from gui.components.commandbar import BarState
from gui.main_window_pyside import MainWindow


@pytest.fixture
def win(tmp_path, monkeypatch, qapp):
    monkeypatch.setenv("FULFILLMENT_SERVER_PATH", str(tmp_path))
    window = MainWindow()
    window.show()
    QApplication.processEvents()
    yield window
    if shiboken6.isValid(window):
        window.close()


@pytest.fixture
def gate():
    """A threading.Event that a test holds a job on; set on teardown so no job hangs."""
    event = threading.Event()
    yield event
    event.set()


@pytest.fixture
def errors():
    return []


def _blocked(gate, value):
    def fn():
        gate.wait(10)
        return value

    return fn


def _boom():
    raise OSError("x")


def test_a_job_runs_and_delivers_its_result(win, qtbot, errors):
    results = []

    assert win.run_session_job(lambda: 42, results.append, errors.append) is True
    wait_session_jobs(qtbot, win)

    assert results == [42]
    assert errors == []
    assert win._session_job is None
    assert QApplication.overrideCursor() is None


def test_a_failing_job_delivers_the_error_and_restores_the_cursor(win, qtbot, errors):
    results = []

    assert win.run_session_job(_boom, results.append, errors.append) is True
    wait_session_jobs(qtbot, win)

    assert results == []
    assert len(errors) == 1
    assert errors[0][0] is OSError
    assert QApplication.overrideCursor() is None
    assert win._session_job is None


def test_a_second_job_is_refused_while_one_runs(win, qtbot, gate, errors):
    first, second = [], []

    assert win.run_session_job(_blocked(gate, "one"), first.append, errors.append)
    assert win.run_session_job(lambda: "two", second.append, errors.append) is False
    gate.set()
    wait_session_jobs(qtbot, win)

    assert first == ["one"]
    assert second == []
    assert errors == []
    assert QApplication.overrideCursor() is None


def test_a_job_started_from_a_result_callback_is_accepted(win, qtbot, errors):
    results, accepted = [], []

    def chain(value):
        results.append(value)
        accepted.append(win.run_session_job(lambda: "two", results.append, errors.append))

    assert win.run_session_job(lambda: "one", chain, errors.append)
    wait_session_jobs(qtbot, win)

    assert accepted == [True]
    assert results == ["one", "two"]
    assert errors == []


def test_a_job_covers_the_window_with_an_overlay_that_takes_the_input(win, qtbot, gate, errors):
    # QTest sends events straight to the widget it is given, so hit-testing is what shows
    # where a real click would land: the button under the pointer is the overlay mid-job.
    win.command_bar.set_state(BarState.NO_SESSION)
    button = next(
        b
        for b in win.command_bar.findChildren(QPushButton)
        if b.isEnabled() and b.isVisible()
    )
    spot = button.mapToGlobal(button.rect().center())
    overlay = win._job_overlay
    assert QApplication.widgetAt(spot) is button

    assert win.run_session_job(_blocked(gate, None), lambda _: None, errors.append)
    assert overlay.isVisible()
    assert overlay.geometry() == win.rect()
    assert QApplication.widgetAt(spot) is overlay

    win.resize(win.width() + 60, win.height() + 40)
    QApplication.processEvents()
    assert overlay.geometry() == win.rect()

    gate.set()
    wait_session_jobs(qtbot, win)
    assert not overlay.isVisible()
    assert QApplication.widgetAt(spot) is button


def test_closing_the_window_mid_job_does_not_crash(win, qtbot, gate, errors):
    assert win.run_session_job(_blocked(gate, None), lambda _: None, errors.append)

    win.close()
    win.deleteLater()
    assert win._session_job is None
    assert not win._job_overlay.isVisible()
    assert QApplication.overrideCursor() is None

    gate.set()
    qtbot.wait(200)
    assert QApplication.overrideCursor() is None


def test_shortcuts_do_nothing_while_a_job_runs(win, qtbot, gate, errors):
    # Grabbing the keyboard does not stop QShortcut, so Ctrl+Z or Ctrl+R would reach the
    # outgoing session mid-job. A shortcut disabled before the job stays disabled after.
    fired = []
    shortcut = QShortcut(QKeySequence("Ctrl+Y"), win, lambda: fired.append(1))
    off = QShortcut(QKeySequence("Ctrl+U"), win)
    off.setEnabled(False)

    assert win.run_session_job(_blocked(gate, None), lambda _: None, errors.append)
    assert not any(s.isEnabled() for s in win.findChildren(QShortcut))
    QTest.keyClick(win, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    assert fired == []

    gate.set()
    wait_session_jobs(qtbot, win)
    assert shortcut.isEnabled()
    assert not off.isEnabled()
    QTest.keyClick(win, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    assert fired == [1]


def test_a_refused_open_does_not_redirect_the_running_one(win, qtbot, gate, monkeypatch):
    applied = []
    monkeypatch.setattr(win, "_read_session_for_open", lambda path, config: gate.wait(10) and path)
    monkeypatch.setattr(win, "_on_session_read", lambda client, path, payload: applied.append((path, payload)))

    win.load_existing_session("A")
    win.load_existing_session("B")  # refused: A is still reading
    gate.set()
    wait_session_jobs(qtbot, win)

    assert applied == [("A", "A")]
