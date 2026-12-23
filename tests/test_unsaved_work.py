"""Work that couldn't be saved is not discarded without asking (R2-2, R2-6)."""

import pandas as pd
import pytest
from PySide6.QtWidgets import QApplication

from gui import main_window_pyside
from gui.components.error_banner import ErrorBanner
from gui.main_window_pyside import MainWindow
from shared.components.confirm_dialog import ConfirmDialog


@pytest.fixture(scope="module", autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def asked(monkeypatch):
    """Every "leave without saving?" question; `asked.answer` is what gets pressed."""

    class Asked(list):
        answer = False

    questions = Asked()

    def ask(_parent, **kwargs):
        questions.append(kwargs)
        return questions.answer

    monkeypatch.setattr(ConfirmDialog, "ask", staticmethod(ask))
    return questions


@pytest.fixture
def share(monkeypatch):
    """The server: `share["up"] = False` makes every state save fail."""
    state = {"up": True, "saves": 0}
    real = main_window_pyside.session_state.save_state

    def save(*args):
        if not state["up"]:
            raise OSError("The specified network name is no longer available")
        state["saves"] += 1
        return real(*args)

    monkeypatch.setattr(main_window_pyside.session_state, "save_state", save)
    return state


@pytest.fixture
def window(tmp_path, monkeypatch, asked):
    monkeypatch.setenv("FULFILLMENT_SERVER_PATH", str(tmp_path))
    win = MainWindow()
    win.show()
    QApplication.processEvents()
    win.profile_manager.create_client_profile("acme", "Client Acme")
    win.profile_manager.create_client_profile("other", "Client Other")
    win.current_client_id = "acme"
    win.load_client_config("acme")
    win.session_path = win.session_manager.create_session("acme")
    win.analysis_results_df = pd.DataFrame(
        {
            "Order_Number": ["#1"],
            "SKU": ["A"],
            "Quantity": [1],
            "Order_Fulfillment_Status": ["Fulfillable"],
        }
    )
    yield win
    asked.answer = True
    win.close()


@pytest.fixture
def jobs(window, monkeypatch):
    """Session jobs the window was asked to start (open, create), not run."""
    started = []
    monkeypatch.setattr(window, "run_session_job", lambda *a: started.append(a) or True)
    return started


def _fail_a_change(window, share):
    share["up"] = False
    window.save_session_state()


def _leave_by_opening(window):
    window.load_existing_session(window.session_path)


def _leave_by_creating(window):
    window.actions_handler.create_new_session()


@pytest.mark.parametrize("leave", [_leave_by_opening, _leave_by_creating])
def test_staying_keeps_the_session_and_its_change(window, share, asked, jobs, leave):
    _fail_a_change(window, share)

    leave(window)

    assert len(asked) == 1 and not jobs
    assert window.analysis_results_df is not None


@pytest.mark.parametrize("leave", [_leave_by_opening, _leave_by_creating])
def test_leaving_without_saving_goes_on(window, share, asked, jobs, leave):
    _fail_a_change(window, share)
    asked.answer = True

    leave(window)

    assert len(jobs) == 1
    assert asked[0]["verb"] == "Leave without saving"


@pytest.mark.parametrize("leave", [_leave_by_opening, _leave_by_creating])
def test_a_share_that_came_back_saves_and_asks_nothing(window, share, asked, jobs, leave):
    _fail_a_change(window, share)
    share["up"] = True

    leave(window)

    assert not asked and len(jobs) == 1 and share["saves"] == 1


def test_nothing_unsaved_asks_nothing(window, share, asked, jobs):
    _leave_by_opening(window)
    assert not asked and share["saves"] == 0


def test_staying_vetoes_the_close(window, share, asked):
    _fail_a_change(window, share)

    assert window.close() is False
    assert window.isVisible() and len(asked) == 1

    asked.answer = True
    assert window.close() is True


def test_staying_keeps_the_client(window, share, asked):
    _fail_a_change(window, share)
    path = window.session_path

    window.on_client_changed("other")

    assert window.current_client_id == "acme" and window.session_path == path
    assert window.analysis_results_df is not None and len(asked) == 1


def test_staying_keeps_a_client_that_was_being_removed(window, share, asked, monkeypatch):
    _fail_a_change(window, share)
    removed = []
    monkeypatch.setattr(window, "_start_tracked", removed.append)

    window.remove_client("acme", "archived")

    assert not removed and window.current_client_id == "acme"


def _finish_run(window, **stats):
    df = window.analysis_results_df
    window.actions_handler.on_analysis_complete((True, window.session_path, df, dict(stats)))


NOT_EXPORTED = {"state_warning": main_window_pyside.core.STATE_WARNING, "export_unsaved": True}


def test_a_run_that_was_not_saved_says_so_and_stays_said(window, asked, monkeypatch):
    toasts = []
    monkeypatch.setattr(window.results_bridge, "raise_toast", lambda text, **_k: toasts.append(text))

    _finish_run(
        window, state_warning=main_window_pyside.core.STATE_WARNING, export_unsaved=True,
        memory_warning=main_window_pyside.core.MEMORY_WARNING,
    )

    banner = ErrorBanner.for_window(window)
    assert banner is not None and not banner.isHidden()
    assert main_window_pyside.core.STATE_WARNING in banner.what_to_do()
    assert main_window_pyside.core.MEMORY_WARNING in banner.what_to_do()
    assert not toasts  # nothing claims "Analysis complete" over it


def test_leaving_an_unsaved_run_asks(window, share, asked, jobs):
    _finish_run(window, **NOT_EXPORTED)

    _leave_by_opening(window)

    assert len(asked) == 1 and not jobs


def test_a_run_whose_state_was_not_written_is_saved_when_the_share_returns(window, share, asked):
    share["up"] = False
    stamp = window._state_stamp
    _finish_run(window, state_unsaved=True, **NOT_EXPORTED)
    assert window._unsaved_change == str(window.session_path)
    assert window._state_stamp == stamp  # what is on disk did not change

    share["up"] = True
    window.save_session_state()

    assert window._unsaved_change is None and share["saves"] == 1
    # analysis_data.json is still missing, so leaving still asks.
    assert window.confirm_leaving_unsaved() is False


def test_a_later_good_run_clears_the_warning(window, asked):
    _finish_run(window, **NOT_EXPORTED)

    _finish_run(window)

    assert ErrorBanner.for_window(window).isHidden()
    assert window.confirm_leaving_unsaved() is True and not asked


def test_leaving_without_saving_takes_the_warning_down(window, asked):
    _finish_run(window, **NOT_EXPORTED)

    window._reset_session_state(wait=False)

    assert ErrorBanner.for_window(window).isHidden()
    assert window._unsaved_run is None


def test_once_the_state_is_saved_nothing_is_left_to_warn_about(window, share, asked):
    share["up"] = False
    _finish_run(window, state_warning=main_window_pyside.core.STATE_WARNING, state_unsaved=True)

    share["up"] = True

    assert window.confirm_leaving_unsaved() is True and not asked
    assert ErrorBanner.for_window(window).isHidden()


def test_the_packer_warning_is_not_written_over(window, asked):
    window._warn_lists_being_packed(["DHL"])
    packer = ErrorBanner.for_window(window).what_to_do()

    _finish_run(window, **NOT_EXPORTED)

    banner = ErrorBanner.for_window(window)
    assert banner.headline() == "Check with the packer"
    assert packer in banner.what_to_do()
    assert main_window_pyside.core.STATE_WARNING in banner.what_to_do()


def _open(window, monkeypatch):
    monkeypatch.setattr(window, "run_session_job", lambda fn, ok, err: ok(fn()) or True)
    window.load_existing_session(window.session_path)


def _saving_mark(window):
    return window.session_manager.get_session_info(window.session_path).get("analysis_saving")


def test_a_run_killed_while_saving_says_so_and_an_edit_does_not_hide_it(window, monkeypatch):
    window.analysis_results_df = window.analysis_results_df.assign(
        Product_Name="A", System_note="", Stock=1, Final_Stock=0, Shipping_Provider="DHL",
    )
    window.save_session_state()  # the state landed, then the app was killed
    window.write_queue.flush(timeout=10)
    window.session_manager.update_session_info(window.session_path, {"analysis_saving": True})

    _open(window, monkeypatch)

    assert ErrorBanner.for_window(window).headline() == main_window_pyside._("This analysis wasn't saved")
    window.save_session_state()
    window.write_queue.flush(timeout=10)
    assert _saving_mark(window) is True


def test_a_mark_the_run_could_not_clear_goes_with_the_next_saved_edit(window):
    window.session_manager.update_session_info(window.session_path, {"analysis_saving": True})

    window.save_session_state()
    window.write_queue.flush(timeout=10)

    assert _saving_mark(window) is False
