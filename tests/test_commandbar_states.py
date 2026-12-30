"""The command bar's four states (phase 3 spec section 8).

New session is there whenever a run is not going. The session part of the
path names the session, "Open a session" when there is none, and "Other
sessions" on Setup and Tools. While a run is going the bar names the step
beside a disabled "Running…".
"""

import pytest
from PySide6.QtWidgets import QApplication

from gui.components.commandbar import BarState, CommandBar


@pytest.fixture(scope="module", autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def bar(qapp):
    widget = CommandBar()
    widget.resize(1310, 48)
    # isVisible() reflects the whole ancestor chain, not just a widget's own
    # setVisible() flag -- an unshown top-level always reports False.
    widget.show()
    yield widget
    widget.deleteLater()


def _analysed(bar):
    bar.set_session_text("2026-09-30_1")
    bar.set_status("text_secondary", "Analysed 14:06")
    bar.set_stock_age("Stock file 19 h old")
    bar.set_state(BarState.SESSION)
    return bar


@pytest.mark.parametrize(
    ("state", "shown"),
    [
        (BarState.NO_SESSION, "Open a session"),
        (BarState.SESSION, "2026-09-30_1"),
        (BarState.RUNNING, "2026-09-30_1"),
    ],
)
def test_the_session_part_is_shown_once_there_is_a_client(bar, state, shown):
    bar.set_session_text("2026-09-30_1")
    bar.set_state(state)
    assert bar.session_button.isVisible()
    assert bar.session_button.text() == shown
    if state is not BarState.RUNNING:
        assert bar.new_session_button.isVisible()


def test_with_no_client_there_is_no_session_part(bar):
    bar.set_state(BarState.NO_CLIENT)

    assert not bar.session_button.isVisible()
    assert not bar.path_separator.isVisible()


def test_new_session_is_hidden_while_a_run_is_going(bar):
    bar.set_state(BarState.RUNNING)
    assert not bar.new_split.isVisible()


@pytest.mark.parametrize(
    ("state", "usable"),
    [
        (BarState.NO_CLIENT, False),
        (BarState.NO_SESSION, True),
        (BarState.SESSION, True),
        (BarState.RUNNING, False),
    ],
)
def test_they_are_usable_with_a_client_and_no_run(bar, state, usable):
    bar.set_state(state)
    assert bar.new_session_button.isEnabled() is usable
    assert bar.session_button.isEnabled() is usable


def test_new_session_is_a_secondary_button_that_asks_for_a_session(bar, qtbot):
    bar.set_state(BarState.NO_SESSION)
    assert bar.new_session_button.property("role") == "secondary"
    assert bar.new_session_button.text() == "New session"
    assert not bar.new_session_button.icon().isNull()
    with qtbot.waitSignal(bar.newSessionRequested):
        bar.new_session_button.click()


def test_the_bar_has_no_screen_action_cancel_or_folder_button(bar):
    for name in (
        "action_button",
        "cancel_button",
        "open_folder_button",
        "status_chip",
        "stock_chip",
        "progress_label",
        "session_chip",
    ):
        assert not hasattr(bar, name), name


def test_the_session_part_shows_the_session_off_setup(bar):
    _analysed(bar).set_screen(meta=False)
    assert bar.session_button.isVisible()
    assert bar.session_button.text() == "2026-09-30_1"
    assert not bar.meta_label.isVisible()


def test_setup_says_other_sessions_because_its_page_head_names_the_session(bar):
    _analysed(bar).set_screen(quiet_session=True, meta=False)
    assert bar.session_button.text() == "Other sessions"
    assert not bar.meta_label.isVisible()


def test_results_adds_the_analysis_age_as_text(bar):
    _analysed(bar).set_screen(meta=True)
    assert bar.session_button.isVisible()
    assert bar.meta_label.isVisible()
    assert bar.meta_label.text() == "analysed 14:06 · stock file 19 h old"


def test_the_meta_text_follows_what_changes_under_it(bar):
    _analysed(bar).set_screen(meta=True)
    bar.set_stock_age("")
    assert bar.meta_label.text() == "analysed 14:06"
    bar.set_status("text_secondary", "")
    assert not bar.meta_label.isVisible()


@pytest.mark.parametrize("state", [BarState.NO_CLIENT, BarState.NO_SESSION])
def test_with_no_session_there_is_no_session_id_and_no_meta(bar, state):
    bar.set_session_text("No session")
    bar.set_state(state)
    bar.set_screen(meta=True)
    assert bar.session_button.text() == "Open a session"
    assert not bar.meta_label.isVisible()


def test_the_session_id_is_never_elided(bar):
    bar.set_session_text("2026-09-04_tuesday-restock")
    bar.set_state(BarState.SESSION)
    bar.set_screen(meta=False)
    assert bar.session_button.text() == "2026-09-04_tuesday-restock"
    assert bar.session_button.maximumWidth() >= 16777215


def test_running_names_the_step_beside_a_disabled_running_button(bar):
    _analysed(bar).set_screen(meta=False)
    bar.set_state(BarState.RUNNING)
    bar.set_step(1, 4, "Checking fulfilment history")
    assert bar.step_count_label.isVisible()
    assert bar.step_count_label.text() == "Step 2 of 4"
    assert bar.step_name_label.isVisible()
    assert bar.step_name_label.text() == "Checking fulfilment history"
    assert bar.running_button.isVisible()
    assert bar.running_button.text() == "Running…"
    assert bar.running_button.property("role") == "primary"
    assert not bar.running_button.isEnabled()


@pytest.mark.parametrize(
    "state", [BarState.NO_CLIENT, BarState.NO_SESSION, BarState.SESSION]
)
def test_nothing_about_a_run_shows_when_none_is_going(bar, state):
    bar.set_step(2, 4, "Allocating stock")
    bar.set_state(state)
    assert not bar.step_count_label.isVisible()
    assert not bar.step_name_label.isVisible()
    assert not bar.running_button.isVisible()


def test_the_bar_is_the_height_every_later_screen_assumes(bar):
    assert bar.height() == 48


def test_the_client_name_is_what_gives_way_first(bar):
    bar.set_clients(["CLIENT_WAREHOUSE_NTH"])
    bar.set_current_client("CLIENT_WAREHOUSE_NTH")
    _analysed(bar).set_screen(meta=False)
    bar.resize(700, 48)
    QApplication.processEvents()
    # 140, not "<= 200": the selector is setFixedWidth to one of exactly two
    # values, so a <= assertion passes whether or not the rung fired.
    assert bar.client_selector.width() == 140
    assert bar.session_button.text() == "2026-09-30_1"


def test_a_narrow_bar_keeps_the_step_count_and_drops_its_name(bar):
    _analysed(bar)
    bar.set_state(BarState.RUNNING)
    bar.set_step(2, 4, "Allocating stock")
    bar.resize(1310, 48)
    QApplication.processEvents()
    assert bar.step_name_label.isVisible()

    bar.resize(620, 48)
    QApplication.processEvents()
    assert bar.step_count_label.text() == "Step 3 of 4"
    assert not bar.step_name_label.isVisible()


def test_new_session_goes_icon_only_last(bar):
    bar.set_state(BarState.NO_SESSION)
    bar.resize(1310, 48)
    QApplication.processEvents()
    assert bar.new_session_button.text() == "New session"

    bar.resize(420, 48)
    QApplication.processEvents()
    assert bar.new_session_button.text() == ""
    assert not bar.new_session_button.icon().isNull()


def test_the_session_list_is_usable_even_with_no_recent_sessions(qapp):
    """Its footer always has the route to the browser."""
    bar = CommandBar()
    bar.set_recent_sessions([])
    bar.set_state(BarState.NO_SESSION)
    assert bar.session_button.isEnabled()
    bar.open_sessions()
    popup = bar._session_popup
    assert popup.isVisible()
    assert popup.empty.isVisible()
    assert popup.browse_button.text().startswith("Browse all sessions")
    assert popup.browse_button.isEnabled()


def test_choosing_a_session_emits_its_path(qapp, qtbot):
    bar = CommandBar()
    bar.set_recent_sessions([("Tuesday restock", "/s/1"), ("Monday", "/s/2")])
    bar.set_state(BarState.NO_SESSION)
    bar.open_sessions()
    popup = bar._session_popup
    assert popup.list.count() == 2
    with qtbot.waitSignal(bar.sessionChosen) as caught:
        popup.list.itemClicked.emit(popup.list.item(0))
    assert caught.args == ["/s/1"]


def test_the_session_list_ends_with_a_route_to_the_browser(qapp, qtbot):
    bar = CommandBar()
    bar.set_recent_sessions([("Tuesday restock", "/s/1")])
    bar.set_state(BarState.NO_SESSION)
    bar.open_sessions()
    with qtbot.waitSignal(bar.browseAllRequested):
        bar._session_popup.browse_button.click()


def test_loading_a_client_disables_the_session_actions_and_says_so(qapp):
    bar = CommandBar()
    bar.set_clients(["Acme"])
    bar.set_state(BarState.NO_SESSION)
    bar.set_client_loading(True, "Acme")
    assert not bar.session_button.isEnabled()
    assert not bar.new_session_button.isEnabled()
    assert bar.client_selector.isEnabled()
    assert bar.loading_label.text() == "Loading Acme…"
    assert not bar.loading_label.isHidden()
    bar.set_client_loading(False)
    assert bar.session_button.isEnabled()
    assert bar.new_session_button.isEnabled()
    assert bar.loading_label.isHidden()


def test_an_empty_client_id_clears_the_box(qapp):
    bar = CommandBar()
    bar.set_clients(["Acme"])
    bar.set_current_client("Acme")
    bar.set_current_client("")
    assert bar.current_client() == ""
    assert bar.client_selector.currentIndex() == -1


def test_all_clients_path_says_all_clients_with_no_session_part(bar):
    bar.set_clients(["ACME", "BETA"])
    bar.set_current_client("ACME")
    _analysed(bar).set_screen(all_clients=True)
    assert bar.client_selector.shown_text() == "All clients"
    assert not bar.session_button.isVisible()
    assert not bar.path_separator.isVisible()


def test_new_session_on_all_clients_asks_which_client(bar, qtbot):
    bar.set_clients(["ACME", "BETA"])
    bar.set_state(BarState.NO_SESSION)
    bar.set_screen(all_clients=True, primary=True)
    assert bar.new_session_button.isEnabled()
    bar.new_session_button.click()
    menu = bar.client_pick_menu
    assert menu is not None
    picks = [a for a in menu.actions() if a.isEnabled()]
    beta = next(a for a in picks if a.text() == "BETA")
    with qtbot.waitSignal(bar.newSessionForRequested) as caught:
        beta.trigger()
    assert caught.args == ["BETA"]


def test_a_narrow_bar_shows_the_find_icon_instead_of_the_search_field(bar):
    bar.resize(1310, 48)
    QApplication.processEvents()
    assert bar.search.isVisible()
    assert not bar.find_button.isVisible()

    bar.resize(700, 48)
    QApplication.processEvents()
    assert not bar.search.isVisible()
    assert bar.find_button.isVisible()
    assert bar.find_button.toolTip()
