"""An edit's packing list warnings survive the edit's own notice."""

from pathlib import Path

import pytest
from test_inventory_memory_edits import shop  # noqa: F401

from gui.components import ErrorBanner
from shopify_tool import report_jobs


@pytest.fixture
def listed(shop, monkeypatch):  # noqa: F811
    """listed(*started) is a window with packing lists, and what its page was told."""

    def go(*names, started=()):
        window = shop()
        said = []
        monkeypatch.setattr(
            window.results_bridge.__class__.__mro__[1], "raise_toast",
            lambda _b, text, undoable=False: said.append((text, undoable)),
        )
        session = Path(window.session_path)
        (session / "packing_lists").mkdir()
        for name in names:
            (session / "packing_lists" / f"{name}.json").write_text("{}")
        for name in started:
            (session / "packing" / name).mkdir(parents=True)
        fingerprint = report_jobs.packing_fingerprint(window.analysis_results_df)
        window._list_fingerprints = dict.fromkeys(names, fingerprint)
        return window, said

    return go


def test_the_withdrawn_list_shares_the_notice_that_offers_undo(listed, qtbot):
    window, said = listed("Morning")

    window.actions_handler.remove_entire_order("#2")

    text, undoable = said[-1]
    assert text.startswith("Removed order #2. ")
    assert "Morning" in text and "Generate it again" in text
    assert undoable
    qtbot.wait(20)
    assert len(said) == 1  # nothing followed to replace it


def test_the_warning_is_shown_when_the_edit_says_nothing_itself(listed, qtbot):
    window, said = listed("Morning")
    window.results_bridge.attach_note("Generate it again.", lambda text: said.append((text, False)))
    qtbot.waitUntil(lambda: said == [("Generate it again.", False)])


def test_a_started_list_stays_on_screen_until_dismissed(listed, qtbot):
    window, said = listed("Morning", "DHL", started=("Morning",))

    window.actions_handler.remove_entire_order("#2")
    window.undo_last_operation()

    banner = ErrorBanner.for_window(window)
    assert not banner.isHidden()
    assert banner.headline() == "Check with the packer"
    assert "Morning" in banner.what_to_do()
    assert "DHL" not in banner.what_to_do()  # unstarted: in the notice
    assert "Morning" not in said[0][0]


def test_a_second_started_list_joins_the_warning_still_up(listed):
    window, _said = listed("Morning", "Noon", started=("Morning", "Noon"))
    noon = window._list_fingerprints.pop("Noon")

    window.actions_handler.remove_entire_order("#2")
    window._list_fingerprints["Noon"] = noon
    window.actions_handler.remove_entire_order("#1")

    what = ErrorBanner.for_window(window).what_to_do()
    assert "Morning" in what and "Noon" in what
