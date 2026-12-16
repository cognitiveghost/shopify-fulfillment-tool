"""Every control shows keyboard focus, without growing its box (spec 3.1 K1-K3)."""

import pytest
from PySide6.QtCore import Qt

from shared.navrail import NavRail
from shared.theme import (
    DARK_THEME,
    LIGHT_THEME,
    build_stylesheet,
    current_theme_name,
    set_current,
)

THEMES = [LIGHT_THEME, DARK_THEME]

SELECTORS = [
    'QPushButton:focus, QPushButton[role="secondary"]:focus',
    'QPushButton[role="ghost"]:focus',
    'QPushButton[role="danger"]:focus',
    "QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateEdit:focus",
    "QCheckBox::indicator:focus",
    "QRadioButton::indicator:focus",
]


def _rule(sheet, selector):
    return sheet.split(selector + " {", 1)[1].split("}", 1)[0]


@pytest.fixture
def live_theme(request):
    """Switch the live theme for one test: NavRail reads current_tokens()."""
    theme = request.param
    before = current_theme_name() or "light"
    set_current(theme.name)
    yield theme
    set_current(before)


@pytest.mark.parametrize("theme", THEMES, ids=["light", "dark"])
def test_every_control_has_a_focus_ring(qapp, theme):
    sheet = build_stylesheet(theme)
    for sel in SELECTORS:
        assert theme.focus_ring in _rule(sheet, sel), sel


@pytest.mark.parametrize("theme", THEMES, ids=["light", "dark"])
def test_focus_rules_keep_the_box(qapp, theme):
    sheet = build_stylesheet(theme)
    assert "padding: 5px 11px" in _rule(sheet, SELECTORS[0])
    assert "padding: 4px 10px" in _rule(sheet, SELECTORS[1])
    assert "padding: 3px 7px" in _rule(sheet, SELECTORS[3])
    assert "1px solid" in _rule(sheet, SELECTORS[5])
    toggle = 'QCheckBox[role="toggle"]::indicator:focus'
    assert "border: none" in _rule(sheet, toggle)
    assert sheet.index(toggle) > sheet.index(SELECTORS[4])


@pytest.mark.parametrize("theme", THEMES, ids=["light", "dark"])
def test_disabled_rules_come_after_focus(qapp, theme):
    sheet = build_stylesheet(theme)
    assert sheet.index('QPushButton[role="primary"]:disabled') > sheet.index(SELECTORS[2])


@pytest.mark.parametrize("live_theme", THEMES, ids=["light", "dark"], indirect=True)
@pytest.mark.parametrize(
    "expanded_width", [None, 200], ids=["rail", "sidebar"]
)
def test_nav_rail_shows_focus(qapp, live_theme, expanded_width):
    rail = NavRail(expanded_width=expanded_width)
    try:
        sheet = rail.styleSheet()
        assert "QToolButton:focus" in sheet
        assert live_theme.focus_ring in sheet
    finally:
        rail.deleteLater()


def test_settings_nav_takes_keyboard_focus(qapp, window):
    assert window._settings_nav.focusPolicy() != Qt.FocusPolicy.NoFocus
