"""Shared theme system for Packing Tool and Shopify Fulfillment Tool.

Canonical source — see
docs/superpowers/specs/2026-07-26-unified-ui-design-system-design.md.
Edit it here in shopify-fulfillment-tool/shared/; packing-tool/shared/theme.py
is a synced copy (packing-tool/scripts/sync_shared.py) and is never hand-edited.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, fields, replace
from functools import lru_cache
from types import MappingProxyType
from typing import NamedTuple

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QLabel, QWidget

THEME_DARK = "dark"
THEME_LIGHT = "light"


@dataclass(frozen=True)
class ThemeTokens:
    """Color/spacing/font tokens for one theme (light or dark).

    Color field names are kept identical to shopify-fulfillment-tool's
    pre-unification `ThemeColors` dataclass on purpose — ~180 call sites
    across gui/*.py read these by exact attribute name (e.g.
    `theme.text_secondary`, `theme.accent_blue`) and renaming them would
    mean touching every one of those call sites for no functional gain.

    Phase 8.2 therefore adds the design-system vocabulary alongside the old
    names rather than replacing them: `background`, `background_elevated`,
    `accent_*`, `active_*` are now aliases carrying the same literal as
    their canonical token (see `_ALIAS_PAIRS`). `validate_theme` asserts
    the pairs stay equal, so the duplication cannot drift.

    No color field carries a default. The light-mode WCAG failure this
    phase repairs was caused by `accent_*` being defaults that neither
    theme overrode, so both themes rendered identical status colors on
    opposite backgrounds. Every color is spelled out per theme; only the
    theme-independent `spacing_*` / `radius_*` / `font_*` scales default.
    """

    name: str

    # --- Surfaces: a four-step elevation scale (spec 2/C1) ---
    # surface_sunken is the app frame, nav rail and gutters: regions separate
    # by elevation, so a border is reserved for inputs and the focused control.
    surface_sunken: str
    surface: str
    surface_raised: str
    surface_overlay: str

    # --- Text (spec 3.2) ---
    text: str
    text_secondary: str
    text_disabled: str
    text_placeholder: str

    # --- Borders: the missing middle (spec 3.3) ---
    border: str
    border_subtle: str
    border_strong: str

    # --- Status roles, foreground + tint (spec 3.4) ---
    status_info: str
    status_info_bg: str
    status_success: str
    status_success_bg: str
    status_warning: str
    status_warning_bg: str
    status_danger: str
    status_danger_bg: str
    # Phase 1 (spec 2026-09-30 section 3.2): the sidebar's connection dot and
    # unreachable edge, and the disabled-button fill.
    status_success_dot: str
    status_danger_dot: str
    status_danger_border: str
    control_disabled_bg: str
    # Phase 2 (spec 2026-10-01 section 3.1): the toast's inverse plane, the
    # destructive confirm fill, and the web tier's card edge and shadows. The
    # last three are CSS values, not colours -- see _CSS_VALUE_FIELDS.
    surface_inverse: str
    on_inverse: str
    critical_fill: str
    on_critical: str
    card_border: str
    card_shadow: str
    overlay_shadow: str
    # Phase 8 (spec 2026-10-02 section 8): the backdrop behind a panel that
    # takes a web page over. A CSS value too.
    scrim: str

    # --- Solid accent fill; on_accent is the text that sits on it (spec 3.4a) ---
    # hover and active are per theme: dark fills lighten toward white.
    accent_fill: str
    accent_fill_hover: str
    accent_fill_active: str
    on_accent: str

    # --- Selection and focus (spec 3.5) ---
    selection_border: str
    selection_bg: str
    focus_ring: str

    # --- Unchanged interaction colors ---
    hover: str
    button_hover_light: str
    button_hover_dark: str

    # --- Aliases: same literal as the canonical token, see _ALIAS_PAIRS ---
    background: str
    background_elevated: str
    accent_blue: str
    accent_green: str
    accent_orange: str
    accent_red: str
    active_background: str
    active_border: str

    # --- Theme-independent scales ---
    radius: int = 4
    radius_sm: int = 3
    radius_md: int = 6
    radius_lg: int = 10
    spacing_xs: int = 4
    spacing_sm: int = 8
    spacing_md: int = 12
    spacing_lg: int = 16
    spacing_xl: int = 24
    spacing_2xl: int = 32
    font_family: str = "Segoe UI, sans-serif"
    font_family_mono: str = "Consolas, monospace"


LIGHT_THEME = ThemeTokens(
    name="light",
    surface_sunken="#F1F1F1",
    surface="#FFFFFF",
    surface_raised="#F7F7F7",
    surface_overlay="#FFFFFF",
    text="#303030",
    text_secondary="#616161",
    text_disabled="#888888",
    text_placeholder="#6C6C6C",
    border="#888888",
    border_subtle="#E3E3E3",
    border_strong="#888888",
    status_info="#00527C",
    status_info_bg="#E0F0FF",
    status_success="#0C5132",
    status_success_bg="#CDFEE1",
    status_warning="#5E4200",
    status_warning_bg="#FFEF9D",
    status_danger="#8E0B21",
    status_danger_bg="#FEE9E8",
    status_success_dot="#29845A",
    status_danger_dot="#E51C00",
    status_danger_border="#FDB5B4",
    control_disabled_bg="#F1F1F1",
    surface_inverse="#303030",
    on_inverse="#FFFFFF",
    critical_fill="#C70A24",
    on_critical="#FFFFFF",
    card_border="transparent",
    card_shadow="0 1px 0 rgba(26,26,26,0.07), 0 1px 3px rgba(26,26,26,0.12)",
    overlay_shadow="0 4px 12px rgba(26,26,26,0.2)",
    scrim="rgba(0,0,0,0.35)",
    accent_fill="#303030",
    accent_fill_hover="#1A1A1A",
    accent_fill_active="#000000",
    on_accent="#FFFFFF",
    selection_border="#005BD3",
    selection_bg="#EAF4FF",
    focus_ring="#005BD3",
    hover="#F7F7F7",
    button_hover_light="#000000",
    button_hover_dark="#000000",
    # aliases
    background="#FFFFFF",
    background_elevated="#F7F7F7",
    accent_blue="#303030",
    accent_green="#0C5132",
    accent_orange="#5E4200",
    accent_red="#8E0B21",
    active_background="#EAF4FF",
    active_border="#005BD3",
)

DARK_THEME = ThemeTokens(
    name="dark",
    surface_sunken="#0F1012",
    surface="#1A1B1E",
    surface_raised="#232428",
    surface_overlay="#2A2B30",
    text="#E3E3E3",
    text_secondary="#A3A3A8",
    text_disabled="#767676",
    text_placeholder="#949494",
    border="#767676",
    border_subtle="#34353A",
    border_strong="#767676",
    status_info="#7CC4F8",
    status_info_bg="#0B2A40",
    status_success="#6ED3A0",
    status_success_bg="#0E3222",
    status_warning="#F5C451",
    status_warning_bg="#3A2C05",
    status_danger="#FF9A9A",
    status_danger_bg="#43141A",
    status_success_dot="#6ED3A0",
    status_danger_dot="#FF9A9A",
    status_danger_border="#6B2029",
    control_disabled_bg="#141518",
    surface_inverse="#E3E3E3",
    on_inverse="#1A1B1E",
    critical_fill="#C4343F",
    on_critical="#FFFFFF",
    card_border="#2E2F34",
    card_shadow="none",
    overlay_shadow="none",
    scrim="rgba(0,0,0,0.35)",
    accent_fill="#E3E3E3",
    accent_fill_hover="#FFFFFF",
    accent_fill_active="#C4C4C8",
    on_accent="#1A1B1E",
    selection_border="#4A9CFF",
    selection_bg="#12243B",
    focus_ring="#4A9CFF",
    hover="#232428",
    button_hover_light="#C4C4C8",
    button_hover_dark="#C4C4C8",
    # aliases
    background="#1A1B1E",
    background_elevated="#232428",
    accent_blue="#E3E3E3",
    accent_green="#6ED3A0",
    accent_orange="#F5C451",
    accent_red="#FF9A9A",
    active_background="#12243B",
    active_border="#4A9CFF",
)

THEMES: dict = {"light": LIGHT_THEME, "dark": DARK_THEME}


def get_theme(name: str | None) -> ThemeTokens:
    """Look up a theme by name, falling back to light for an unknown name."""
    return THEMES.get(name, LIGHT_THEME)


# --- The live theme, and the one place a change is announced ---------------


class _ThemeNotifier(QObject):
    """Signal source for theme changes.

    An instance, not a class each app subclasses: two subclasses would be two
    independent signals, and a shared widget connected to one would never hear
    the other app's toggle.
    """

    changed = Signal(str)


theme_notifier = _ThemeNotifier()

# None until an app applies a theme. Each app's apply_theme() is the only
# writer; nothing here reads QSettings, because the organisation name differs
# per app ("PackingTool" vs the shopify one) and shared/ must not know it.
_current: str | None = None


def current_theme_name() -> str | None:
    """The applied theme's name, or None if no app has applied one yet."""
    return _current


def set_current(name: str) -> None:
    """Record the applied theme and announce the change.

    Call this *last* in an app's apply path, after the stylesheet and palette
    are on the QApplication: a listener that restyles itself must not run
    while the app sheet is still the old one.
    """
    global _current
    if name == _current:
        return  # re-applying the same theme is not a change
    _current = name
    theme_notifier.changed.emit(name)


def current_tokens() -> ThemeTokens:
    """Tokens for the live theme, without any app's bundled font family.

    Shared widgets read colours from here and never font_family: the family
    arrives through the QApplication stylesheet each app builds from its own
    font-layered tokens. A widget sheet restating it would pin the fallback
    family on the one widget that did.

    Before any app has applied a theme this falls back exactly as get_theme()
    does. It is deliberately not a second, different default: an app that
    forgets to seed _current should render one app's wrong theme, not two.
    """
    return get_theme(_current)


def on_theme_changed(widget, apply) -> None:
    """Run `apply(tokens)` now, and again whenever the rendering inputs change.

    A widget that styles itself with an interpolated string --
    `setStyleSheet(f"color: {tokens.text}")` -- bakes that hex in at build time
    and keeps it forever. Qt re-polishes the tree on an application stylesheet
    change, but re-polishing re-applies the same stale literal, so the fix is
    to re-run the recipe rather than to re-polish. See ADR 0003, which records
    the measurement.

    The connection is dropped when `widget` is destroyed. Without that, a
    closure holding a freed QWidget is called on the next toggle and Qt raises
    "Internal C++ object already deleted".
    """
    apply(current_tokens())

    def _reapply(_name: str) -> None:
        apply(current_tokens())

    def _drop(*_) -> None:
        try:
            theme_notifier.changed.disconnect(_reapply)
        except RuntimeError:
            pass  # notifier already freed, or the connection already dropped

    theme_notifier.changed.connect(_reapply)
    widget.destroyed.connect(_drop)


@lru_cache(maxsize=2)
def _tokens_with_font(theme_name: str, family: str) -> ThemeTokens:
    theme = get_theme(theme_name)
    return replace(theme, font_family=f"'{family}', {theme.font_family}")


def themed_tokens(theme_name: str, family: str | None) -> ThemeTokens:
    """Tokens with an app's bundled family layered on, when there is one.

    Memoised because its callers -- gui/theme.py's current_tokens() here and
    ThemeManager.get_current_theme() in shopify -- run twice per table row on
    the scan path, and replace() re-runs __init__ over all 50 fields.

    Only the success path is memoised: an app's font loader returns None
    before a QApplication exists, and caching that would leave the app on the
    fallback font for the rest of the process over one early call.
    """
    if family is None:
        return get_theme(theme_name)
    return _tokens_with_font(theme_name, family)


themed_tokens.cache_clear = _tokens_with_font.cache_clear


@dataclass(frozen=True)
class TypeStyle:
    """One rung of the type scale: a point size and a default weight."""

    size_pt: int
    bold: bool


# 1.20 modular ratio anchored on a 10pt body: 10 -> 12 -> 14.4 -> 17.28,
# rounded to integers because Qt's QSS parser is unreliable on fractional pt.
# `caption` is 9pt rather than the geometric 8.33pt -- a deliberate legibility
# floor for warehouse-floor use. See the 2026-08-12 design spec.
# `display_xl` (28pt) sits off the ratio on purpose: it is a single-glance
# numeral read across an aisle, not the next rung up. Spec 2026-08-26 §2/C2.
# This dict is the *desk* baseline -- see DENSITY_PROFILES for floor's overrides.
TYPE_SCALE: dict[str, TypeStyle] = {
    "caption": TypeStyle(9, False),  # hints, tips, feedback, dense card labels
    "body": TypeStyle(10, False),  # default text and button labels
    "label": TypeStyle(12, True),  # emphasis, sub-headers, count badges
    "heading": TypeStyle(14, True),  # dialog and section headers
    "display": TypeStyle(17, True),  # stat-card numbers
    "display_xl": TypeStyle(28, True),  # KPI numerals, Packer Mode scan verdict
}


@dataclass(frozen=True)
class DensityProfile:
    """One density profile: how tall a control is, how much air it gets, and
    the two type rungs that move with it.

    Spec 2026-08-26 §2/C3. Colour and radius are deliberately absent -- density
    never touches them.
    """

    control_height: int  # px, the finished height of an interactive control
    row_height: int  # px, table and list row height
    padding_v: int  # px, must equal a shared.theme spacing token
    padding_h: int  # px, must equal a shared.theme spacing token
    type_overrides: Mapping[str, int]  # role -> pt, overriding the TYPE_SCALE baseline

    @property
    def control_content_height(self) -> int:
        """What to put in QSS `min-height:` to land on `control_height`.

        Qt's box model treats min-height as the *content* box -- padding and the
        1px border add on top of it. Emitting `control_height` directly would
        ship a 40px 'desk' control against a spec that says 32.

        This lands QPushButton, QComboBox and QLineEdit on `control_height`
        exactly. The QAbstractSpinBox family (QSpinBox, QDoubleSpinBox,
        QDateEdit) comes out 3px taller -- 35px at desk, 47px at floor: its
        sizeHint() adds room for the up/down buttons *after* the rule is
        applied, and min-height is a floor, so it never binds. max-height
        does not clamp it either (measured, Qt 6.11.1/Fusion). It is not a
        font problem -- the offset is a flat 3px in both profiles, against a
        content box with 6px of slack over the text.
        # ponytail: spin boxes run control_height + 3. Upgrade path is an
        # explicit setFixedHeight() when 8.3 routes widgets through the scale --
        # not a hardcoded -3 here, which is measured on Linux/Fusion and would
        # make Windows *shorter* than the rest if its offset differs.
        """
        return self.control_height - 2 * self.padding_v - 2


# Spec 2026-08-26 §2/C3. Padding values are the spacing tokens (spacing_xs 4 /
# spacing_sm 8 / spacing_md 12) written as literals rather than read off a
# ThemeTokens instance: these profiles are frozen module constants and the
# tokens are per-theme. tests/test_type_scale.py asserts they still match.
DENSITY_PROFILES: dict[str, DensityProfile] = {
    "desk": DensityProfile(
        control_height=32,
        row_height=28,
        padding_v=4,
        padding_h=8,
        type_overrides=MappingProxyType({}),
    ),
    "floor": DensityProfile(
        control_height=44,
        row_height=40,
        padding_v=8,
        padding_h=12,
        type_overrides=MappingProxyType({"body": 12, "caption": 10}),
    ),
}

# Per-app default, not a global one: a supervisor at a desk with a mouse. Packing
# Tool defaults to "floor" when it gains a theme manager of its own (8.5/8.9) --
# "a station that has not been told otherwise is a scan station".
DEFAULT_DENSITY = "desk"

_active_density: str = DEFAULT_DENSITY


def get_density() -> str:
    """Name of the active density profile."""
    return _active_density


def get_density_profile() -> DensityProfile:
    """The active density profile."""
    return DENSITY_PROFILES[_active_density]


def set_density(name: str) -> None:
    """Switch the active profile. Pure -- no QSettings, no restyle, no Qt.

    ThemeManager.set_density() is the call site that also persists and repaints.
    This one exists so tests (and any non-Qt caller) can move the flag without
    standing up an application.

    Raises KeyError on an unknown name, matching font_css()'s behaviour on an
    unknown role: a typo must fail during development, not render at some
    default density in a warehouse.
    """
    global _active_density
    if name not in DENSITY_PROFILES:
        raise KeyError(
            f"Unknown density {name!r}; expected one of {tuple(DENSITY_PROFILES)}"
        )
    _active_density = name


def type_style(role: str) -> TypeStyle:
    """The scale rung as the active density renders it.

    TYPE_SCALE is the desk baseline; `floor` overrides `body` and `caption`
    only. That is spec §2/C3's one deliberate exception to Parcker's "density
    changes control height and padding only, never type size" -- at arm's
    length a 10pt body is the failure.

    Raises KeyError on an unknown role.
    """
    style = TYPE_SCALE[role]
    override = get_density_profile().type_overrides.get(role)
    return style if override is None else replace(style, size_pt=override)


def font_css(role: str, bold: bool | None = None) -> str:
    """QSS fragment for f-string stylesheets, e.g. 'font-size: 12pt; font-weight: bold;'.

    Raises KeyError on an unknown role -- a typo must fail during development
    rather than silently render at some default size in production.
    """
    style = type_style(role)
    weight = "bold" if (style.bold if bold is None else bold) else "normal"
    return f"font-size: {style.size_pt}pt; font-weight: {weight};"


_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

_COLOR_FIELDS = (
    # canonical
    "surface_sunken",
    "surface",
    "surface_raised",
    "surface_overlay",
    "text",
    "text_secondary",
    "text_disabled",
    "text_placeholder",
    "border",
    "border_subtle",
    "border_strong",
    "status_info",
    "status_info_bg",
    "status_success",
    "status_success_bg",
    "status_warning",
    "status_warning_bg",
    "status_danger",
    "status_danger_bg",
    "status_success_dot",
    "status_danger_dot",
    "status_danger_border",
    "control_disabled_bg",
    "surface_inverse",
    "on_inverse",
    "critical_fill",
    "on_critical",
    "accent_fill",
    "accent_fill_hover",
    "accent_fill_active",
    "on_accent",
    "selection_border",
    "selection_bg",
    "focus_ring",
    "hover",
    "button_hover_light",
    "button_hover_dark",
    # aliases
    "background",
    "background_elevated",
    "accent_blue",
    "accent_green",
    "accent_orange",
    "accent_red",
    "active_background",
    "active_border",
)

# Derived from _COLOR_FIELDS rather than listed again, so registering a token
# is the only step: a new plane or fill joins the validate_theme matrices
# automatically. Proving on_accent against accent_fill alone is how #2D9FE8
# shipped at 2.90:1 (spec 2/C4), and a second registration site to forget is
# how that happens again.
# surface_inverse is the toast's plane, not an elevation step: text is never
# measured against it except on_inverse (see _INVERSE_PAIRS), and
# packing-tool's tests/test_theme.py pins this tuple to the four planes.
_SURFACE_PLANES = tuple(
    f for f in _COLOR_FIELDS if f.startswith("surface") and f != "surface_inverse"
)
_ACCENT_FILLS = tuple(f for f in _COLOR_FIELDS if f.startswith("accent_fill"))
# text -> the one fill it is drawn on. Each pair must clear AA (4.5:1).
_INVERSE_PAIRS = (
    ("on_inverse", "surface_inverse"),
    ("on_critical", "critical_fill"),
)

# Tokens the web tier reads that are CSS values rather than colours: an edge
# that is `transparent` in one theme, shadows, and the translucent backdrop.
# Not hex-checked; checked instead for the characters that would close the
# :root block they land in.
_CSS_VALUE_FIELDS = ("card_border", "card_shadow", "overlay_shadow", "scrim")

# Legacy name -> canonical token. Each pair carries the same literal in both
# theme constructors; validate_theme asserts they stay equal so the
# duplication cannot drift. Aliases are real dataclass fields, not
# properties: a property would sit outside _COLOR_FIELDS and escape
# validation entirely.
_ALIAS_PAIRS = (
    ("background", "surface"),
    ("background_elevated", "surface_raised"),
    ("accent_blue", "accent_fill"),
    ("accent_green", "status_success"),
    ("accent_orange", "status_warning"),
    ("accent_red", "status_danger"),
    ("active_background", "selection_bg"),
    ("active_border", "selection_border"),
    ("button_hover_light", "accent_fill_active"),
    ("button_hover_dark", "accent_fill_active"),
)


# token -> minimum contrast ratio against every plane in _SURFACE_PLANES.
# Text floors are AAA for body and AA for secondary; 3.0 is WCAG's non-text
# minimum, applied to disabled text as well because a warehouse operator who
# cannot read a disabled control files a support ticket.
# Deliberately mirrored by a parametrized test in packing-tool's
# tests/test_theme.py: the copy there is what catches someone *weakening* a
# floor here. Keep both in step when adding a token.
_MIN_CONTRAST_ON_PLANES = {
    "text": 7.0,
    "text_secondary": 4.5,
    "text_disabled": 3.0,
    "text_placeholder": 4.5,
    "border": 3.0,
    "focus_ring": 3.0,
    "selection_border": 3.0,
    "status_info": 4.5,
    "status_success": 4.5,
    "status_warning": 4.5,
    "status_danger": 4.5,
}

_STATUS_ROLES = ("info", "success", "warning", "danger")

# Foregrounds that can land on a selected row. Selection is selection_bg with
# a selection_border ring, so the selected row is a fifth plane -- it is just
# not a `surface_*` one, which is exactly why it escaped _SURFACE_PLANES.
_SELECTION_FOREGROUNDS = (
    "text",
    "text_secondary",
    "status_info",
    "status_success",
    "status_warning",
    "status_danger",
)

# Non-text marks drawn on a selected row: the ring itself, and `border`, which
# PackingProgressDelegate uses for the progress track. 3:1 is the WCAG floor
# for non-text; `border` measures ~3.2:1 on selection_bg and cannot join the
# 4.5 tuple above.
_SELECTION_NON_TEXT = ("selection_border", "border")


def validate_theme(theme: ThemeTokens) -> None:
    """Raise ValueError if a theme violates the design-system contract.

    Checks three things: every color field is a valid #RRGGBB string, every
    alias still equals its canonical token, and every foreground clears its
    WCAG minimum on all four surface planes -- not just on the window
    background -- while on_accent clears AA against all three accent fills.
    Text on the inverse and critical fills is checked the same way, and the three
    CSS-value tokens are checked to be single values.
    The two matrices are the point: light mode shipped three status colors
    below AA for months, and dark's hover fill shipped at 2.90:1, because
    each was measured against exactly one partner.

    See docs/superpowers/specs/2026-08-26-phase8-unified-design-system.md
    sections 2/C1, 2/C4 and 7 in shopify-fulfillment-tool for the
    acceptance criteria.
    """
    for field_name in _COLOR_FIELDS:
        value = getattr(theme, field_name)
        if not _HEX_RE.match(value):
            raise ValueError(
                f"{theme.name}.{field_name} = {value!r} is not a valid #RRGGBB color"
            )

    for alias, canonical in _ALIAS_PAIRS:
        if getattr(theme, alias) != getattr(theme, canonical):
            raise ValueError(
                f"{theme.name}.{alias} = {getattr(theme, alias)!r} has drifted "
                f"from its canonical token {canonical} = "
                f"{getattr(theme, canonical)!r}"
            )

    for token in _SELECTION_FOREGROUNDS:
        ratio = contrast_ratio(getattr(theme, token), theme.selection_bg)
        if ratio < 4.5:
            raise ValueError(
                f"{theme.name}.{token} has {ratio:.2f}:1 contrast against "
                f"selection_bg, below the 4.5:1 minimum"
            )

    for token in _SELECTION_NON_TEXT:
        ratio = contrast_ratio(getattr(theme, token), theme.selection_bg)
        if ratio < 3.0:
            raise ValueError(
                f"{theme.name}.{token} has {ratio:.2f}:1 contrast against "
                f"selection_bg, below the 3.0:1 minimum"
            )

    for token, floor in _MIN_CONTRAST_ON_PLANES.items():
        value = getattr(theme, token)
        for plane in _SURFACE_PLANES:
            ratio = contrast_ratio(value, getattr(theme, plane))
            if ratio < floor:
                raise ValueError(
                    f"{theme.name}.{token} has {ratio:.2f}:1 contrast against "
                    f"{plane}, below the {floor}:1 minimum"
                )

    for role in _STATUS_ROLES:
        fg, tint = f"status_{role}", f"status_{role}_bg"
        ratio = contrast_ratio(getattr(theme, fg), getattr(theme, tint))
        if ratio < 4.5:
            raise ValueError(
                f"{theme.name}.{fg} has {ratio:.2f}:1 contrast against its own "
                f"tint {tint}, below the 4.5:1 minimum"
            )

    for fill in _ACCENT_FILLS:
        ratio = contrast_ratio(theme.on_accent, getattr(theme, fill))
        if ratio < 4.5:
            raise ValueError(
                f"{theme.name}.on_accent has {ratio:.2f}:1 contrast against "
                f"{fill}, below the 4.5:1 minimum"
            )

    for text, fill in _INVERSE_PAIRS:
        ratio = contrast_ratio(getattr(theme, text), getattr(theme, fill))
        if ratio < 4.5:
            raise ValueError(
                f"{theme.name}.{text} has {ratio:.2f}:1 contrast against "
                f"{fill}, below the 4.5:1 minimum"
            )

    for field_name in _CSS_VALUE_FIELDS:
        value = getattr(theme, field_name)
        if not isinstance(value, str) or not value.strip() or set(value) & set(";{}"):
            raise ValueError(
                f"{theme.name}.{field_name} = {value!r} is not a single CSS value"
            )


def _relative_luminance(hex_color: str) -> float:
    """WCAG 2.1 relative luminance of an #RRGGBB color."""
    raw = hex_color.lstrip("#")
    channels = [int(raw[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [
        c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(fg: str, bg: str) -> float:
    """WCAG 2.1 contrast ratio between two #RRGGBB colors, 1.0 to 21.0.

    Symmetric in its arguments -- the names are for the caller's benefit.
    """
    lighter, darker = sorted(
        (_relative_luminance(fg), _relative_luminance(bg)), reverse=True
    )
    return (lighter + 0.05) / (darker + 0.05)


class StatusStyle(NamedTuple):
    """How one status renders, resolved once for both renderers.

    Three independent channels. `fg` is the role's colour -- the outline, the
    mark and the label all take it. `fill` is the tint when the status is
    live (someone has to act) and None when it is resting or terminal. Mark
    is authorship: solid when a person set the status, hollow when the system
    derived it.

    Supersedes the older "tint carries authorship" rule, which left nothing to
    carry urgency. One silhouette, three channels.
    """

    fg: str
    fill: str | None
    mark_filled: bool


def status_style(
    role: str, theme: ThemeTokens, *, live: bool = True, manual: bool = False
) -> StatusStyle:
    """Resolve a role plus the two flags into the three channels.

    The one place the rule is written. StatusChip renders it as QSS and
    SessionStatusDelegate paints it, and they must not drift -- a copied
    two-line rule was tolerable, a three-channel rule with geometry is not.

    `role` is any ThemeTokens colour field, not only the four status roles:
    packing-tool's STATUS_CONFIG maps "not_started" to text_secondary. It is
    resolved with getattr, so a typo raises here rather than rendering the
    wrong colour in production.

    A role with no `<role>_bg` partner falls back to surface_sunken -- the one
    place a missing token is tolerated, and unchanged from StatusChip's
    original rule.
    """
    fg = getattr(theme, role)
    fill = getattr(theme, f"{role}_bg", theme.surface_sunken) if live else None
    return StatusStyle(fg, fill, manual)


# The chip's mark: an 8px disc or ring in the role colour. Painted, never a
# character -- nothing may depend on a font shipping a filled and a hollow
# circle that read as the same silhouette.
MARK_PX = 8
MARK_RING_WIDTH = 1.5


def paint_status_mark(painter: QPainter, rect: QRectF, style: StatusStyle) -> None:
    """Paint one mark into `rect`, an MARK_PX-square QRectF."""
    color = QColor(style.fg)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    if style.mark_filled:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(rect)
    else:
        pen = QPen(color)
        pen.setWidthF(MARK_RING_WIDTH)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        inset = MARK_RING_WIDTH / 2
        painter.drawEllipse(rect.adjusted(inset, inset, -inset, -inset))
    painter.restore()


# The state shape: a 12px painted figure that names which of eight states a
# session row is in. Larger than MARK_PX because eight silhouettes have to
# separate at a glance, where two only had to differ.
#
# Painted, never a character and never an SVG -- nothing may depend on a font
# shipping a half-filled disc, and a Lucide glyph is a QIcon snapshot that
# would need re-tinting on every theme toggle.
SHAPE_PX = 12
SHAPE_STROKE = 1.5

SHAPES = ("ring", "half", "pause", "clock", "check", "bang", "slash", "tray")


def paint_status_shape(
    painter: QPainter, rect: QRectF, style: StatusStyle, shape: str
) -> None:
    """Paint one state shape into `rect`, a SHAPE_PX-square QRectF.

    `ring -> half -> check` is one progression, so not-started, working and
    done read as movement along a single form. An unknown name paints the
    ring: a session in a state this build has never heard of is exactly a
    session nothing has started on.
    """
    color = QColor(style.fg)
    pen = QPen(color)
    pen.setWidthF(SHAPE_STROKE)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    inset = SHAPE_STROKE / 2
    circle = rect.adjusted(inset, inset, -inset, -inset)
    w, h = rect.width(), rect.height()
    left, top = rect.left(), rect.top()

    if shape == "half":
        painter.drawEllipse(circle)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        # 16ths of a degree, counter-clockwise from 3 o'clock: the left half.
        painter.drawPie(circle, 90 * 16, 180 * 16)
    elif shape == "pause":
        painter.drawLine(
            QPointF(left + w * 0.32, top + h * 0.18),
            QPointF(left + w * 0.32, top + h * 0.82),
        )
        painter.drawLine(
            QPointF(left + w * 0.68, top + h * 0.18),
            QPointF(left + w * 0.68, top + h * 0.82),
        )
    elif shape == "clock":
        painter.drawEllipse(circle)
        centre = rect.center()
        painter.drawLine(centre, QPointF(centre.x(), top + h * 0.25))
        painter.drawLine(centre, QPointF(left + w * 0.75, centre.y()))
    elif shape == "check":
        painter.drawPolyline(
            [
                QPointF(left + w * 0.18, top + h * 0.52),
                QPointF(left + w * 0.42, top + h * 0.76),
                QPointF(left + w * 0.84, top + h * 0.24),
            ]
        )
    elif shape == "bang":
        painter.drawLine(
            QPointF(left + w * 0.5, top + h * 0.14),
            QPointF(left + w * 0.5, top + h * 0.60),
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(left + w * 0.5, top + h * 0.84), 1.1, 1.1)
    elif shape == "slash":
        painter.drawEllipse(circle)
        painter.drawLine(
            QPointF(left + w * 0.26, top + h * 0.74),
            QPointF(left + w * 0.74, top + h * 0.26),
        )
    elif shape == "tray":
        painter.drawLine(
            QPointF(left + w * 0.12, top + h * 0.26),
            QPointF(left + w * 0.88, top + h * 0.26),
        )
        painter.drawPolyline(
            [
                QPointF(left + w * 0.20, top + h * 0.46),
                QPointF(left + w * 0.20, top + h * 0.84),
                QPointF(left + w * 0.80, top + h * 0.84),
                QPointF(left + w * 0.80, top + h * 0.46),
            ]
        )
    else:  # "ring", and anything unknown
        painter.drawEllipse(circle)

    painter.restore()


class StatusDot(QWidget):
    """Small colored circle for status indicators in tables/lists.

    Takes a *token field name* plus the tokens to resolve it against -- never a
    hex string. Constructing it with a colour is what let the palette escape
    the theme; a name is checked by getattr, so a typo raises here rather than
    rendering the wrong colour in production.

    `role` is any ThemeTokens colour field, not only the four status roles:
    packing-tool's STATUS_CONFIG maps "not_started" to text_secondary.

    `theme` is explicit because shared/ cannot know which theme is live -- that
    answer lives in each app (packing-tool's gui.theme.current_tokens(),
    shopify's get_theme_manager()), and shared/ must not import either.

    `filled` is the **mark** channel -- this widget is the chip's mark, not a
    status form of its own.
    """

    def __init__(
        self,
        role: str,
        theme: ThemeTokens,
        diameter: int = 10,
        parent=None,
        *,
        filled: bool = True,
    ):
        super().__init__(parent)
        self._color = QColor(getattr(theme, role))
        self._diameter = diameter
        self._filled = filled
        self.setFixedSize(diameter, diameter)

    def color(self) -> QColor:
        return self._color

    def set_role(self, role: str, theme: ThemeTokens) -> None:
        self._color = QColor(getattr(theme, role))
        self.update()

    def set_filled(self, filled: bool) -> None:
        """Solid when a person set the status, hollow when the system did."""
        self._filled = filled
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        style = StatusStyle(self._color.name(), None, self._filled)
        paint_status_mark(painter, QRectF(0, 0, self._diameter, self._diameter), style)


CHIP_VARIANTS = ("chip", "edge")
MARK_LEFT_PX = 8


class StatusChip(QLabel):
    """A read-only status badge: a role name, a label, and the live tokens.

    Two variants. `chip` is a pill filled with the role's own tint and
    outlined in the role's own foreground. The fill alone cannot be trusted
    to carry the pill's shape: status_info_bg is identical to selection_bg in
    dark, and a role with no `<role>_bg` partner (text_secondary, for the
    "Not Started" row) falls back to surface_sunken at 1.05:1 on surface.
    The outline is validated everywhere the fill is not -- validate_theme
    proves every status_* on all four planes and on selection_bg. `edge` is a
    row/lane marker: a coloured left border on a transparent ground.

    That fallback is the one place a missing token is tolerated rather than
    raised -- the role itself is still resolved with getattr, so a typo in the
    role name still fails loudly.

    This is deliberately not the filter chip: a filter chip is interactive and
    dismissible. Merging them would mean one widget with a `clickable` flag.
    """

    def __init__(
        self,
        role: str,
        text: str,
        theme: ThemeTokens,
        variant: str = "chip",
        parent=None,
        *,
        live: bool = True,
        manual: bool = False,
    ) -> None:
        super().__init__(parent)
        if variant not in CHIP_VARIANTS:
            raise ValueError(
                f"Unknown chip variant {variant!r}; expected one of {CHIP_VARIANTS}"
            )
        self._variant = variant
        self._style = None
        self.set_status(role, text, theme, live=live, manual=manual)

    def set_status(
        self,
        role: str,
        text: str,
        theme: ThemeTokens,
        *,
        live: bool = True,
        manual: bool = False,
    ) -> None:
        """Three channels: colour is the role, fill is live, mark is authorship.

        Keyword-only and defaulted to the shipped behaviour, so every existing
        call site keeps its tinted pill.
        """
        self._style = status_style(role, theme, live=live, manual=manual)
        self.setText(text)
        if self._variant == "edge":
            # A lane marker, not a status badge: it carries no authorship of
            # its own and takes no mark.
            self.setStyleSheet(
                f"background-color: transparent; color: {theme.text}; "
                f"border-left: 3px solid {self._style.fg}; padding: 2px 8px;"
            )
            return
        fill = self._style.fill or "transparent"
        self.setStyleSheet(
            f"background-color: {fill}; color: {self._style.fg}; "
            f"border: 1px solid {self._style.fg}; "
            f"border-radius: {theme.radius}px; "
            f"padding: 2px 8px 2px {MARK_LEFT_PX + MARK_PX + 4}px;"
        )
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._variant != "chip" or self._style is None:
            return
        painter = QPainter(self)
        top = (self.height() - MARK_PX) / 2
        paint_status_mark(
            painter, QRectF(MARK_LEFT_PX, top, MARK_PX, MARK_PX), self._style
        )


def save_window_geometry(window, settings, key: str = "window_geometry") -> None:
    """Save a QMainWindow/QWidget's geometry to QSettings."""
    settings.setValue(key, window.saveGeometry())


def restore_window_geometry(window, settings, key: str = "window_geometry") -> bool:
    """Restore previously-saved geometry.

    Returns True if geometry was restored, False if there was nothing saved
    (caller should fall back to its own default size in that case).

    Qt's restoreGeometry already moves an off-screen rect back inside the
    available screen, frame included, and keeps maximized state intact. Do
    not clamp again or call setGeometry after it: that re-clamps the client
    rect without its title bar and breaks a maximized window (QTBUG-4397).
    """
    raw = settings.value(key)
    if raw is None:
        return False
    return bool(window.restoreGeometry(raw))


# A QPushButton with no `role` property is secondary. Primary is opt-in via
# set_button_role -- see build_stylesheet's bare QPushButton rule.
BUTTON_ROLES = ("primary", "secondary", "ghost", "danger", "critical")


# The ten ready colours for a client or a group (New client, Manage clients).
CLIENT_SWATCHES = (
    "#c62828", "#e67e22", "#c9a400", "#4caf50", "#009688",
    "#2196f3", "#5c6bc0", "#a64dff", "#d81b60", "#8d6e63",
)


def set_button_role(button, role: str) -> None:
    """Mark a button primary / secondary / ghost / danger.

    Qt does not restyle a widget when a dynamic property changes after the
    stylesheet was applied -- the classic trap. Call sites set the role at
    construction, where it would not matter, but unpolish/polish runs
    unconditionally so a later live-flipping caller cannot step in it.
    """
    if role not in BUTTON_ROLES:
        raise ValueError(
            f"Unknown button role {role!r}; expected one of {BUTTON_ROLES}"
        )
    button.setProperty("role", role)
    button.style().unpolish(button)
    button.style().polish(button)


def apply_dialog_button_roles(box) -> None:
    """Mark a dialog's accept button primary. Everything else keeps the default.

    Since the default role became secondary, only the one button that commits the
    dialog needs marking. AcceptRole is Qt's own answer to "which button is that",
    so a Close-only box correctly comes out with no primary at all.
    """
    from PySide6.QtWidgets import QDialogButtonBox

    for button in box.buttons():
        if box.buttonRole(button) == QDialogButtonBox.ButtonRole.AcceptRole:
            set_button_role(button, "primary")


def _css_name(field_name: str) -> str:
    return "--" + field_name.replace("_", "-")


def _css_value(value) -> str:
    return f"{value}px" if isinstance(value, int) else str(value)


def theme_css_vars(theme: ThemeTokens) -> str:
    """The theme as CSS custom properties, for the web tier (ADR 0001).

    Every ThemeTokens field under its own name with underscores turned into
    hyphens -- mechanically, so a token added to the dataclass reaches the web
    tier with no second registration site, the same reasoning that derives
    _SURFACE_PLANES. The aliases stay behind: a web asset has no legacy call
    sites to protect, so `--accent-green` would be new debt.

    Ints are px and type sizes stay pt. The type scale and the density
    fields are the *active* profile's, so a caller re-runs this on every
    theme_notifier change, which a density switch also announces.
    """
    aliases = {alias for alias, _ in _ALIAS_PAIRS}
    decls = {
        _css_name(f.name): _css_value(getattr(theme, f.name))
        for f in fields(theme)
        if f.name != "name" and f.name not in aliases
    }
    # Raised, not asserted: `python -O` strips assert statements.
    expected = [c for c in _COLOR_FIELDS if c not in aliases] + list(_CSS_VALUE_FIELDS)
    missing = {_css_name(c) for c in expected} - decls.keys()
    if missing:
        raise AssertionError(f"theme_css_vars did not emit {sorted(missing)}")

    derived = {}
    for role in TYPE_SCALE:
        style = type_style(role)
        derived[_css_name(f"type_{role}_size")] = f"{style.size_pt}pt"
        derived[_css_name(f"type_{role}_weight")] = "700" if style.bold else "400"

    # control_content_height is a property compensating for Qt's box model;
    # fields() skips it, and the web tier's border-box does not need it.
    profile = get_density_profile()
    for f in fields(profile):
        if f.name != "type_overrides":
            derived[_css_name(f.name)] = _css_value(getattr(profile, f.name))

    # For a page that opts in with `color-scheme: var(--color-scheme)`:
    # Chromium then draws its own popups (a date picker, a suggestion list)
    # in the theme.
    derived["--color-scheme"] = "dark" if theme.name == "dark" else "light"

    # A token named like a derived value would be overwritten without a sound.
    clash = derived.keys() & decls.keys()
    if clash:
        raise AssertionError(f"theme_css_vars: {sorted(clash)} is a token and derived")
    decls.update(derived)

    body = "\n".join(f"  {name}: {value};" for name, value in decls.items())
    return f":root {{\n{body}\n}}\n"


def _tint(color: str, alpha: float) -> str:
    """`color` at `alpha`, so a hover shows on any surface in both themes."""
    c = QColor(color)
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, {round(alpha * 255)})"


def build_stylesheet(theme: ThemeTokens) -> str:
    """Build the global Qt stylesheet (QSS) for one theme.

    Needs a live QGuiApplication: the checkbox tick and the toggle track reach
    QSS as rasterised PNGs (ADR 0002), and QPixmap aborts the process without
    one. Every call site is on the GUI thread after app construction; the test
    suites get it from the session-scoped `qapp` fixture.
    """
    r = theme.radius
    # Local import: shared.icons imports current_tokens from this module, so a
    # top-level import here would be circular.
    from shared.icons import glyph_url

    return f"""
        QWidget {{
            background-color: {theme.surface};
            color: {theme.text};
            font-family: {theme.font_family};
        }}

        /* The default is secondary. A button is primary only where a screen or
           dialog says so -- see set_button_role. Before 2026-08-29 this rule was
           the [role="primary"] rule minus font-weight, which made every one of
           the ~103 unmarked buttons across both apps render as the screen's
           primary action. */
        QPushButton {{
            background-color: {theme.surface_raised};
            color: {theme.text};
            border: 1px solid {theme.border};
            border-radius: {r}px;
            padding: 6px 12px;
            {font_css("body")}
        }}
        QPushButton:hover {{ background-color: {theme.hover}; }}
        QPushButton:pressed {{ background-color: {theme.selection_bg}; }}
        QPushButton:disabled {{
            background-color: {theme.control_disabled_bg};
            color: {theme.text_disabled};
            border: 1px dashed {theme.border_strong};
        }}

        QPushButton[role="primary"] {{
            background-color: {theme.accent_fill};
            color: {theme.on_accent};
            border: 1px solid {theme.accent_fill};
            font-weight: bold;
        }}
        QPushButton[role="primary"]:hover {{ background-color: {theme.accent_fill_hover}; }}
        QPushButton[role="primary"]:pressed {{ background-color: {theme.accent_fill_active}; }}
        /* A focus_ring border on an accent fill is invisible: the ring and the
           fill are the same blue since 9.1 folded them together. Primary alone
           focuses against border_strong. Every other variant keeps focus_ring. */
        QPushButton[role="primary"]:focus {{
            border: 2px solid {theme.border_strong};
        }}

        QPushButton[role="secondary"] {{
            background-color: {theme.surface_raised};
            color: {theme.text};
            border: 1px solid {theme.border};
        }}
        QPushButton[role="secondary"]:hover {{ background-color: {theme.hover}; }}
        QPushButton[role="secondary"]:pressed {{ background-color: {theme.selection_bg}; }}

        QPushButton[role="ghost"] {{
            background-color: transparent;
            color: {theme.text};
            border: none;
        }}
        QPushButton[role="ghost"]:hover {{ background-color: {theme.hover}; }}
        QPushButton[role="ghost"]:pressed {{ background-color: {theme.selection_bg}; }}

        /* danger is an outline, not a fill: a destructive action must be findable
           without competing with the screen's one primary. */
        QPushButton[role="danger"] {{
            background-color: transparent;
            color: {theme.status_danger};
            border: 1px solid {theme.status_danger};
        }}
        QPushButton[role="danger"]:hover {{ background-color: {theme.status_danger_bg}; }}
        QPushButton[role="danger"]:pressed {{ background-color: {theme.status_danger_bg}; }}

        /* critical is the one red fill: the button that deletes, in a confirm. */
        QPushButton[role="critical"] {{
            background-color: {theme.critical_fill};
            color: {theme.on_critical};
            border: 1px solid {theme.critical_fill};
            font-weight: bold;
        }}
        QPushButton[role="critical"]:focus {{ border: 2px solid {theme.border_strong}; }}

        /* Focus keeps the box: each ring takes 1px from the padding that the
           2px border adds, so a focused button is the same size as an unfocused one. */
        QPushButton:focus, QPushButton[role="secondary"]:focus {{
            border: 2px solid {theme.focus_ring};
            padding: 5px 11px;
        }}
        QPushButton[role="ghost"]:focus {{
            border: 2px solid {theme.focus_ring};
            padding: 4px 10px;
        }}
        QPushButton[role="danger"]:focus {{
            border: 2px solid {theme.focus_ring};
            padding: 5px 11px;
        }}

        QPushButton[role="primary"]:disabled,
        QPushButton[role="secondary"]:disabled,
        QPushButton[role="ghost"]:disabled,
        QPushButton[role="danger"]:disabled {{
            background-color: {theme.control_disabled_bg};
            color: {theme.text_disabled};
            border: 1px dashed {theme.border_strong};
        }}

        QLineEdit, QTextEdit, QPlainTextEdit {{
            background-color: {theme.surface_raised};
            color: {theme.text};
            border: 1px solid {theme.border};
            border-radius: {r}px;
            padding: 4px 8px;
        }}
        QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus {{
            border: 2px solid {theme.accent_fill};
        }}
        QLineEdit:disabled, QTextEdit:disabled, QPlainTextEdit:disabled {{
            background-color: {theme.surface};
            color: {theme.text_disabled};
            border-color: {theme.border_subtle};
        }}

        QComboBox {{
            background-color: {theme.surface_raised};
            color: {theme.text};
            border: 1px solid {theme.border};
            border-radius: {r}px;
            padding: 4px 8px;
        }}
        QComboBox:hover {{ border: 1px solid {theme.accent_fill}; }}
        /* Styling the drop-down takes Qt's own arrow away: draw ours. */
        QComboBox::drop-down {{
            subcontrol-origin: padding;
            subcontrol-position: center right;
            width: 22px;
            border: none;
        }}
        QComboBox::down-arrow {{
            image: {glyph_url("chevron-down", theme.text_secondary, size=14)};
            width: 14px; height: 14px;
        }}
        QComboBox::down-arrow:disabled {{
            image: {glyph_url("chevron-down", theme.text_disabled, size=14)};
        }}
        QComboBox QAbstractItemView {{
            background-color: {theme.surface_raised};
            color: {theme.text};
            selection-background-color: {theme.accent_fill};
            selection-color: {theme.on_accent};
        }}

        QSpinBox, QDoubleSpinBox, QDateEdit {{
            background-color: {theme.surface_raised};
            color: {theme.text};
            border: 1px solid {theme.border};
            border-radius: {r}px;
            padding: 4px 8px;
        }}
        /* 2px ring: the 1px border grows by 1px, so the padding gives 1px back. */
        QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateEdit:focus {{
            border: 2px solid {theme.focus_ring};
            padding: 3px 7px;
        }}

        QCheckBox, QRadioButton {{
            color: {theme.text};
            spacing: {theme.spacing_sm}px;
            background-color: transparent;
        }}
        QCheckBox::indicator {{
            width: 18px; height: 18px;
            border: 2px solid {theme.border};
            border-radius: {r}px;
            background-color: {theme.surface};
        }}
        QCheckBox::indicator:hover {{
            border: 2px solid {theme.accent_fill};
        }}
        QCheckBox::indicator:checked {{
            background-color: {theme.accent_fill};
            border: 2px solid {theme.accent_fill};
            image: {glyph_url("check", theme.on_accent, size=14)};
        }}
        QCheckBox::indicator:focus {{
            border: 2px solid {theme.focus_ring};
        }}

        QRadioButton::indicator {{
            width: 16px; height: 16px; border-radius: 8px;
            border: 1px solid {theme.border};
            background-color: {theme.surface};
        }}
        /* A filled dot, not a ring: Lucide draws in stroke="currentColor", so
           its circle glyph would give an outline. border-radius draws the dot
           in one rule and needs no asset. The border stays 1px so the checked
           dot is the same 18px box as the unchecked ring -- width/height are
           the *content* box in QSS, so a thicker border grows the control and
           shifts the row it sits in. */
        QRadioButton::indicator:checked {{
            background-color: {theme.accent_fill};
            border: 1px solid {theme.accent_fill};
        }}

        /* Focus keeps the 1px border and only recolours it: the box does not move. */
        QRadioButton::indicator:focus {{
            border: 1px solid {theme.focus_ring};
        }}

        /* The toggle is one drawn glyph, not a box with a mark in it, so it
           has to switch off everything QCheckBox::indicator above sets. Qt
           resolves equal specificity by source order, and these rules come
           later -- but only for the properties they name, which is why the
           frame, the fill and the radius are all spelled out. */
        QCheckBox[role="toggle"]::indicator {{
            width: 36px; height: 20px;
            border: none;
            border-radius: 0;
            background-color: transparent;
        }}
        QCheckBox[role="toggle"]::indicator:unchecked {{
            image: {glyph_url("toggle-off", theme.border, size=36, height=20)};
        }}
        QCheckBox[role="toggle"]::indicator:checked {{
            image: {glyph_url("toggle-on", theme.accent_fill, size=36, height=20)};
        }}
        /* The toggle glyph is borderless: the 2px ring above would grow it. */
        QCheckBox[role="toggle"]::indicator:focus {{
            border: none;
        }}

        QGroupBox {{
            color: {theme.text};
            border-radius: {theme.radius_md}px;
            padding-top: 24px; padding-bottom: 8px;
            padding-left: 8px; padding-right: 8px;
            font-weight: bold;
        }}
        QGroupBox::title {{
            subcontrol-origin: padding;
            subcontrol-position: top left;
            padding: 4px 8px; left: 8px; top: 4px;
        }}

        QLabel {{ color: {theme.text}; background-color: transparent; }}
        /* QTipLabel is a QLabel: without its own panel the native style paints it white. */
        QToolTip {{
            color: {theme.text};
            background-color: {theme.surface_raised};
            border: 1px solid {theme.border};
            padding: {theme.spacing_xs}px {theme.spacing_sm}px;
        }}

        QTableView, QTreeView {{
            background-color: {theme.surface};
            color: {theme.text};
            gridline-color: {theme.border_subtle};
            border-radius: {r + 4}px;
        }}
        QTableView::item, QTreeView::item {{
            border-top: 2px solid transparent;
            border-bottom: 2px solid transparent;
        }}
        QTableView::item:selected, QTreeView::item:selected {{
            background-color: {theme.selection_bg};
            color: {theme.text};
            border-top: 2px solid {theme.selection_border};
            border-bottom: 2px solid {theme.selection_border};
        }}
        QTableView::item:selected:hover,
        QTreeView::item:selected:hover {{ background-color: {theme.selection_bg}; }}
        QTableView::item:hover, QTreeView::item:hover {{ background-color: {theme.hover}; }}
        QHeaderView::section {{
            background-color: {theme.surface_raised};
            color: {theme.text};
            padding: 4px; font-weight: bold;
        }}
        QTableCornerButton::section {{
            background-color: {theme.surface_raised};
            border: 1px solid {theme.border};
        }}

        QListWidget {{
            background-color: {theme.surface};
            color: {theme.text};
            border-radius: {r + 4}px;
        }}
        QListWidget::item {{ border: 2px solid transparent; }}
        QListWidget::item:selected {{
            background-color: {theme.selection_bg};
            color: {theme.text};
            border: 2px solid {theme.selection_border};
            border-radius: {r}px;
        }}
        QListWidget::item:selected:hover {{ background-color: {theme.selection_bg}; }}
        QListWidget::item:hover {{ background-color: {theme.hover}; }}

        QScrollBar:vertical {{ background-color: {theme.surface}; width: 12px; border: none; }}
        QScrollBar::handle:vertical {{
            background-color: {theme.border}; min-height: 20px; border-radius: {r}px;
        }}
        QScrollBar::handle:vertical:hover {{ background-color: {theme.text_secondary}; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
        QScrollBar:horizontal {{ background-color: {theme.surface}; height: 12px; border: none; }}
        QScrollBar::handle:horizontal {{
            background-color: {theme.border}; min-width: 20px; border-radius: {r}px;
        }}
        QScrollBar::handle:horizontal:hover {{ background-color: {theme.text_secondary}; }}
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0px; }}

        QTabWidget::pane {{ border: 1px solid {theme.border}; background-color: {theme.surface}; }}
        QTabBar::tab {{
            background-color: {theme.surface_raised};
            color: {theme.text};
            border: 1px solid {theme.border};
            padding: 8px 16px; margin-right: 2px;
        }}
        QTabBar::tab:selected {{
            background-color: {theme.surface};
            border-bottom-color: {theme.surface};
            font-weight: bold;
        }}
        QTabBar::tab:hover {{ background-color: {theme.hover}; }}

        QStatusBar {{
            background-color: {theme.surface_raised};
            color: {theme.text};
            border-top: 1px solid {theme.border};
        }}

        QMenuBar {{ background-color: {theme.surface}; color: {theme.text}; }}
        QMenuBar::item:selected {{ background-color: {theme.hover}; }}
        /* One look for every menu. Only a menu passed to round_menu() can
           have round corners: without a translucent window they show square. */
        QMenu {{
            background-color: {theme.surface_overlay};
            color: {theme.text};
            border: 1px solid {theme.border_subtle};
            padding: 6px;
            {font_css("body")}
        }}
        QMenu[rounded="true"] {{ border-radius: 12px; }}
        QMenu::item {{
            background-color: transparent;
            border-radius: 6px;
            padding: 0 24px 0 10px;
            height: 32px;
        }}
        QMenu::item:selected {{ background-color: {_tint(theme.text, 0.09)}; color: {theme.text}; }}
        QMenu::item:disabled {{ background-color: transparent; color: {theme.text_disabled}; }}
        /* A disabled row of the overflow menu is a section heading. */
        OverflowMenu::item:disabled {{ {font_css("caption")} font-weight: bold; color: {theme.text_secondary}; }}
        QMenu::indicator {{ width: 16px; height: 16px; left: 6px; }}
        QMenu::separator {{ height: 1px; background-color: {theme.border_subtle}; margin: 6px 0; }}

        /* The small windows (shared/components/dialog.py). */
        DialogFrame QPushButton {{ border-radius: 8px; padding: 7px 14px; }}
        DialogFrame QPushButton:focus {{ padding: 6px 13px; }}
        DialogFrame QPushButton[role="ghost"]:focus {{ padding: 5px 12px; }}
        DialogFrame QLineEdit, DialogFrame QComboBox {{ border-radius: 8px; min-height: 22px; }}

        QToolBar {{
            background-color: {theme.surface_raised};
            spacing: {theme.spacing_xs}px;
        }}

        QDialog {{ background-color: {theme.surface}; color: {theme.text}; }}

        /* Card is shared/components/card.py. QSS type selectors match
           className() exactly, so a future subclass needs its own selector. */
        Card {{
            background-color: {theme.surface_raised};
            border: none;
            border-radius: {theme.radius_md}px;
        }}
    """


def build_palette(theme: ThemeTokens):
    """Build a QPalette for one theme. Import is local so this module stays
    importable in a pure-Python (no Qt) context, e.g. under plain pytest."""
    from PySide6.QtGui import QColor, QPalette

    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(theme.surface))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(theme.text))
    palette.setColor(QPalette.ColorRole.Base, QColor(theme.surface_raised))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(theme.hover))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(theme.surface_raised))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(theme.text))
    palette.setColor(QPalette.ColorRole.Text, QColor(theme.text))
    palette.setColor(QPalette.ColorRole.Button, QColor(theme.surface_raised))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(theme.text))
    palette.setColor(QPalette.ColorRole.BrightText, QColor(theme.status_danger))
    palette.setColor(QPalette.ColorRole.Link, QColor(theme.accent_fill))
    palette.setColor(QPalette.ColorRole.LinkVisited, QColor("#9C27B0"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(theme.accent_fill))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(theme.on_accent))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(theme.text_placeholder))
    palette.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.WindowText,
        QColor(theme.text_disabled),
    )
    palette.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.Text,
        QColor(theme.text_disabled),
    )
    palette.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.ButtonText,
        QColor(theme.text_disabled),
    )
    palette.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.Base,
        QColor(theme.surface_raised),
    )
    palette.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.Button,
        QColor(theme.surface_raised),
    )
    return palette


def apply_theme(app, theme_name: str) -> None:
    """Apply a theme's stylesheet and palette to a running QApplication."""
    theme = get_theme(theme_name)
    app.setStyleSheet(build_stylesheet(theme))
    app.setPalette(build_palette(theme))


if __name__ == "__main__":
    validate_theme(LIGHT_THEME)
    validate_theme(DARK_THEME)
    assert get_theme("dark") is DARK_THEME
    assert get_theme("light") is LIGHT_THEME
    assert get_theme("missing") is LIGHT_THEME

    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    for theme in (LIGHT_THEME, DARK_THEME):
        sheet = build_stylesheet(theme)
        assert "QPushButton" in sheet and theme.accent_fill in sheet
        assert (
            theme.accent_fill not in sheet.split("QPushButton {", 1)[1].split("}", 1)[0]
        )
        for _role in BUTTON_ROLES:
            assert f'QPushButton[role="{_role}"]' in sheet
        palette = build_palette(theme)
        assert (
            palette.color(palette.ColorRole.Window).name().upper()
            == theme.surface.upper()
        )
    apply_theme(app, "dark")
    assert (theme_app_stylesheet := app.styleSheet())

    dot = StatusDot("status_success", DARK_THEME)
    assert dot.width() == 10 and dot.height() == 10
    assert dot.color().name().upper() == DARK_THEME.status_success.upper()
    dot.set_role("status_danger", DARK_THEME)
    assert dot.color().name().upper() == DARK_THEME.status_danger.upper()

    chip = StatusChip("status_success", "Completed", DARK_THEME)
    assert DARK_THEME.status_success_bg in chip.styleSheet()
    edge = StatusChip("status_danger", "Incomplete", DARK_THEME, variant="edge")
    assert "border-left: 3px solid" in edge.styleSheet()

    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMainWindow

    test_settings = QSettings("SharedThemeSelfCheck", "GeometryTest")
    test_settings.remove("window_geometry")
    win = QMainWindow()
    win.setGeometry(50, 50, 400, 300)
    save_window_geometry(win, test_settings)
    win2 = QMainWindow()
    assert restore_window_geometry(win2, test_settings) is True
    assert win2.geometry().width() == 400
    test_settings.remove("window_geometry")

    print("shared/theme.py full self-check OK")
