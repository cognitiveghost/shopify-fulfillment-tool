import pytest

from shared.icons import icon
from shared.navrail import RAIL_WIDTH, NavRail


def test_rail_is_the_spec_width(qapp):
    rail = NavRail()
    assert rail.width() == RAIL_WIDTH == 56


def test_the_width_is_a_constructor_argument(qapp):
    """packing-tool passes 76: every one of its labels elides at 56."""
    wide = NavRail(width=76)
    try:
        assert wide.width() == 76
        index = wide.add_item(icon("package"), "Statistics")
        assert wide.button(index).width() == 76
    finally:
        wide.deleteLater()


def test_add_item_returns_sequential_indices(qapp):
    rail = NavRail()
    assert rail.add_item(icon("package"), "Orders") == 0
    assert rail.add_item(icon("settings"), "Settings") == 1


def test_first_item_added_becomes_current(qapp):
    rail = NavRail()
    rail.add_item(icon("package"), "Orders")
    assert rail.current_index() == 0


def test_set_current_emits_currentChanged_once(qapp):
    rail = NavRail()
    rail.add_item(icon("package"), "Orders")
    rail.add_item(icon("settings"), "Settings")
    seen = []
    rail.currentChanged.connect(seen.append)
    rail.set_current(1)
    assert seen == [1]


def test_set_current_to_the_active_index_emits_nothing(qapp):
    rail = NavRail()
    rail.add_item(icon("package"), "Orders")
    rail.add_item(icon("settings"), "Settings")
    rail.set_current(1)
    seen = []
    rail.currentChanged.connect(seen.append)
    rail.set_current(1)
    assert seen == []


def test_clicking_an_item_emits_its_index(qapp):
    rail = NavRail()
    rail.add_item(icon("package"), "Orders")
    rail.add_item(icon("settings"), "Settings")
    seen = []
    rail.currentChanged.connect(seen.append)
    rail.button(1).click()
    assert seen == [1]


def test_set_current_rejects_an_out_of_range_index(qapp):
    rail = NavRail()
    rail.add_item(icon("package"), "Orders")
    with pytest.raises(IndexError):
        rail.set_current(3)


def test_an_unknown_icon_name_fails_at_add_time(qapp):
    with pytest.raises(KeyError):
        icon("no-such-glyph")


def test_clicking_the_current_item_again_emits_nothing(qapp):
    """The path self._current exists for: Qt has already flipped the group's
    checked state by the time clicked() runs, so checkedId() cannot see this."""
    rail = NavRail()
    rail.add_item(icon("package"), "Orders")
    rail.add_item(icon("settings"), "Settings")
    seen = []
    rail.currentChanged.connect(seen.append)
    rail.button(1).click()
    rail.button(1).click()
    assert seen == [1]


def test_a_theme_toggle_restyles_the_rail(qapp):
    """A widget sheet outranks the app's, so a rail that bakes its colours in
    once stays light over dark pages."""
    from gui.theme_manager import get_theme_manager

    manager = get_theme_manager()
    rail = NavRail()
    before = rail.styleSheet()
    manager.toggle_theme()
    try:
        assert rail.styleSheet() != before
    finally:
        manager.toggle_theme()


def test_the_manager_seeds_shared_theme_at_construction(qapp):
    """Shared widgets read shared.theme.current_tokens(), so the manager must
    record the live theme when it is built, not at the first apply_theme():
    anything constructed in between would paint the unseeded fallback while
    the manager reports the saved theme."""
    import shared.theme as shared_theme
    from gui import theme_manager as tm

    saved_instance, saved_current = tm.ThemeManager._instance, shared_theme._current
    tm.ThemeManager._instance = None
    shared_theme._current = None
    try:
        manager = tm.ThemeManager()
        assert shared_theme.current_theme_name() == manager.get_current_theme_name()
    finally:
        tm.ThemeManager._instance = saved_instance
        shared_theme._current = saved_current


def test_the_default_rail_is_untouched_by_sidebar_mode(qapp):
    """Packing Tool builds NavRail(width=76) and must see no change."""
    from PySide6.QtCore import Qt

    rail = NavRail()
    index = rail.add_item(icon("package"), "Orders")
    assert rail.button(index).toolButtonStyle() == Qt.ToolButtonTextUnderIcon
    assert rail.width() == 56
    with pytest.raises(RuntimeError):
        rail.set_expanded(False)


def test_sidebar_mode_starts_expanded_with_labels_beside_icons(qapp):
    from PySide6.QtCore import Qt

    rail = NavRail(expanded_width=200)
    index = rail.add_item(icon("package"), "Setup")
    assert rail.is_expanded()
    assert rail.width() == 200
    assert rail.button(index).toolButtonStyle() == Qt.ToolButtonTextBesideIcon
    assert rail.button(index).width() == 184
    assert rail.button(index).height() == 32


def test_collapsing_the_sidebar_leaves_a_56px_icon_rail(qapp):
    from PySide6.QtCore import Qt

    rail = NavRail(expanded_width=200)
    index = rail.add_item(icon("package"), "Setup")
    rail.set_expanded(False)
    assert not rail.is_expanded()
    assert rail.width() == 56
    assert rail.button(index).toolButtonStyle() == Qt.ToolButtonIconOnly
    assert rail.button(index).width() == 40
    # The label survives the collapse: expanding again must not lose it.
    assert rail.button(index).text() == "Setup"
    rail.set_expanded(True)
    assert rail.button(index).width() == 184


def test_an_item_added_while_collapsed_takes_the_collapsed_shape(qapp):
    from PySide6.QtCore import Qt

    rail = NavRail(expanded_width=200)
    rail.set_expanded(False)
    index = rail.add_item(icon("package"), "Setup")
    assert rail.button(index).toolButtonStyle() == Qt.ToolButtonIconOnly


def test_the_checked_sidebar_item_is_bold_on_the_surface_plane(qapp):
    from shared.theme import current_tokens

    rail = NavRail(expanded_width=200)
    sheet = rail.styleSheet()
    checked = sheet.split("NavRail QToolButton:checked {", 1)[1].split("}", 1)[0]
    tokens = current_tokens()
    assert f"background-color: {tokens.surface};" in checked
    assert f"border: 1px solid {tokens.border_subtle};" in checked
    assert "font-weight: bold;" in checked


def test_after_draws_the_item_below_another_and_keeps_indexes(qapp):
    rail = NavRail()
    first = rail.add_item(icon("package"), "Orders")
    last = rail.add_item(icon("settings"), "Settings")
    added = rail.add_item(icon("package"), "Reports", after=first)

    assert added == 2
    drawn = [rail.layout().indexOf(rail.button(i)) for i in (first, added, last)]
    assert drawn == sorted(drawn)
