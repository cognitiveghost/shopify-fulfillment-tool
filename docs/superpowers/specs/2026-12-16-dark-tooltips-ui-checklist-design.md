# Dark-theme tooltips and a UI checklist pass: design

**Task:** dev-runner run 152, Todoist 6j9QQGrvg45Mrh8v, branch `dr/62-fix-white-on-white-tooltips-in-dark-them`.
**Size:** bounded. One PR on shopify-fulfillment-tool. `shared/` changes reach Packing Tool through its
`scripts/sync_shared.py` (follow-up task P2). The PR must say so.
**Mockups:** no mockup draws a tooltip or a focus ring. `docs/design/ui-refresh/mockups/app-shell.html` frames the
app at 1366×768, and that is the small-window target here. ADR 0018 floors apply as they stand: no token or floor
changes.

## 1. Why

In the dark theme, tooltips show near-white text on a white panel and can't be read. The owner also asked for a
pass over the Fulfilment UI against a checklist: spacing and copy, empty and error states, focus order and keyboard,
small windows, and both themes. Only the checklist items picked below are fixed. The rest go on the PR's "later" list.

## 2. Tooltips

### Root cause (reproduced)

- `build_stylesheet` (`shared/theme.py`) has no `QToolTip` rule. Tooltip colours come only from the palette
  (`ToolTipBase`/`ToolTipText`, `build_palette`, ~L1501).
- Qt's tooltip widget, `QTipLabel`, subclasses `QLabel`. So the global `QLabel { color: text; background-color:
  transparent; }` rule (~L1386) matches it. With a transparent stylesheet background, the panel is painted by the
  platform style's `PE_PanelTipLabel`.
- The app never calls `setStyle`, so on Windows 10/11 the native style paints that panel light whatever our palette
  says. The text still comes from our palette, which is `#E3E3E3` in dark. The result is white on white.
- Offscreen under Fusion, the bug doesn't show, because Fusion paints the panel from the palette. A `QProxyStyle`
  that fills `PE_PanelTipLabel` with `#FFFFFF` stands in for the native style. Under it, dark renders `#E3E3E3` on
  `#FFFFFF`. Adding a `QToolTip` rule makes the stylesheet paint the panel itself (`#232428` in dark, `#F7F7F7` in
  light). Run 152 confirmed this with a throwaway prototype, since deleted.

### Every tooltip surface goes through one widget

Nav rail and sidebar (`setToolTip` in `gui/ui_manager.py`, `gui/components/sidebar.py`), menu actions
(`gui/ui_manager.py` `setToolTipsVisible`), table cells (`gui/pandas_model.py`), and the web tier's `title=`
attributes (QWebEngineView hands them to Qt's tooltip) all end up in `QTipLabel`. There is no custom hover popup and
no CSS tooltip in `gui/web` or `shared/web`. So one rule fixes every surface.

### Fix (owner chose "raised card")

Add this rule to `build_stylesheet`, **after** the `QLabel` rule. Both are type selectors with the same specificity,
so the later one wins.

```
QToolTip {
    color: {theme.text};
    background-color: {theme.surface_raised};
    border: 1px solid {theme.border};
    padding: {theme.spacing_xs}px {theme.spacing_sm}px;
}
```

`text` on `surface_raised` already clears the 7.0 text floor, and `border` is the 3:1 control edge (ADR 0018). Keep
the palette roles as they are. They already name the same tokens.

### Test (pinned)

`tests/test_tooltip_contrast.py`, parametrized light and dark, works as follows:

1. Install the white-panel `QProxyStyle` stand-in.
2. Apply the theme, show a tooltip, find the `QTipLabel` and render it to a `QImage`.
3. Assert that the background pixel equals `surface_raised`, and that `contrast_ratio(text, sampled bg) >= 7.0`.
4. Restore the app's style, stylesheet and palette in teardown.

This test fails on today's code.

## 3. UI checklist

The owner picked all four groups below. Components reused: `ErrorBanner`/`show_error`
(`gui/components/error_banner.py`). No new widgets and no new tokens.

### 3.1 Keyboard focus

| # | Item | Fix |
|---|---|---|
| K1 | Only primary buttons and text inputs show focus (`shared/theme.py` ~L1240, ~L1286). | `:focus` rules use `focus_ring`. Unmarked and secondary, ghost and danger buttons: `border: 2px solid focus_ring`, with padding reduced so the box doesn't grow (bare/secondary `5px 11px`; ghost has no border, so `4px 10px`). `QComboBox`, `QSpinBox`, `QDoubleSpinBox`, `QDateEdit`: `2px` ring, padding `3px 7px`, placed after `QComboBox:hover`. `QCheckBox::indicator:focus`: `2px` ring (already 2px). `QCheckBox[role="toggle"]::indicator:focus`: `border: none`, so the borderless toggle glyph doesn't grow. `QRadioButton::indicator:focus`: border colour only, kept at 1px, so the box doesn't move (see the comment above `QRadioButton::indicator:checked`). |
| K2 | Nav rail buttons have no focus state (`shared/navrail.py` ~L83-106). | Both sheets get `NavRail QToolButton:focus`, after `:checked`. Rail mode: `border: 2px solid focus_ring; border-radius: 8px`. Sidebar mode already has a 1px transparent border: `border: 1px solid focus_ring`. `QToolButton` defaults to `TabFocus`, so a mouse click draws no ring. |
| K3 | Settings nav can't be reached by keyboard (`gui/settings/window.py:262` `NoFocus`). | Delete the `setFocusPolicy(NoFocus)` line. `currentItemChanged` already switches the page (L605), so arrow keys work. |

Known behaviour, accepted: a clicked `QPushButton` takes focus and shows the ring. Qt has no `:focus-visible`.
Windows shows its own focus rectangle the same way.

### 3.2 Small screen and dark web pages

| # | Item | Fix |
|---|---|---|
| S1 | With no saved geometry, the main window opens at 1100×900 (`gui/main_window_pyside.py` ~L153). That is taller than 768. | Size it to the screen, the way `gui/settings/window.py` ~L463-465 does: `_geo = self.screen().availableGeometry()`, `self.resize(min(1100, _geo.width() - 40), min(900, _geo.height() - 100))`. Keep `restore_window_geometry` first and untouched (its docstring explains why). |
| S2 | 5 of 6 web pages don't opt into `color-scheme`, so Chromium's own controls (scrollbars, date picker, suggestion list) stay light in dark mode. Only `gui/web/settings.css:122` opts in. | Add `color-scheme: var(--color-scheme);` to `:root` in `shared/web/kit.css` (L26), which all six pages load. Delete the now-redundant `settings.css` rule and its comment. |
| S3 | Verify by rendering, not by a test. | Render the main window at 1366×768 in both themes to PNG and look. Anything clipped that isn't a one-line fix goes on the later list. |

### 3.3 Copy tidy

House rules applied: sentence case for titles and menu items, `…` not `...`, and no trailing period on a one-line
toast or empty-state label. Each string's key moves in `locales/bg.json` (ADR 0021: keyed by the English), and so
does its Bulgarian.

| Where | From | To | bg value |
|---|---|---|---|
| `gui/client_directory.py:114` | `Edit Settings...` | `Edit settings…` | `Редактирай настройките…` |
| `gui/actions_handler.py:129` | `Creating new session...` | `Creating new session…` | `Създаване на нова сесия…` |
| `gui/actions_handler.py:131` | `New Session` | `New session` | `Нова сесия` |
| `gui/actions_handler.py:412` | `Analysis complete.` | `Analysis complete` | `Анализът е завършен` |
| `gui/client_settings_dialog.py:286` | `No archived clients.` | `No archived clients` | `Няма архивирани клиенти` |

`tests/test_client_directory.py` and `tests/test_client_removal.py` quote some of these strings and must follow. Out
of scope: "fulfilment"/"Fulfillable" (both are glossary terms, `CONTEXT.md`) and log-only strings.

### 3.4 Failed-load error

| # | Item | Fix |
|---|---|---|
| E1 | `_load_session_analysis` (`gui/main_window_pyside.py:1098`) swallows every exception and returns False. The caller (~L1280) reads False as "no analysis yet": it sends the operator to Setup with an info toast, "Run an analysis to see results". A corrupt analysis looks like an empty session. | `_load_session_analysis` raises when an analysis exists but can't be read. The caller's existing `except` (~L1319-1321) then shows `show_error(_("The session wasn't loaded"), _("Details are in Logs."))`. No new strings. (a) Delete the outer `try/except Exception: return False`. (b) Keep the corrupt-pickle → report fallback. If it then finds no `analysis_data.json` or no report file, re-raise the pickle error instead of returning False. Return False only when there was never an analysis: no pickle, no `analysis_data.json`. Update the docstring. |

## 4. Later (listed in the PR, not fixed)

- Client settings frame is still Qt (roadmap phase 10).
- About 66 literal `setSpacing`/`setContentsMargins` values, including off-scale 2/5/6px (`gui/components/sidebar.py`,
  `gui/ui_manager.py:172`, `gui/report_selection_dialog.py`), should route through the spacing tokens.
- `StatePanel` (`shared/components/state_panel.py`) has no production caller. Wire it or delete it.
- No `&` mnemonics anywhere. These need Bulgarian-aware access keys.
- No explicit tab order anywhere (`setTabOrder`). Audit the dialogs with many inputs.
- The toggle switch (`QCheckBox[role="toggle"]`) has no focus state. Its glyph is an image, so a ring needs a third
  glyph.
- `OverflowMenu`, the client directory menu and the command-bar menu don't call `setToolTipsVisible`. Only matters
  once their actions carry tooltips.
- Settings window minimum width is 1100 (`gui/settings/window.py:246`). It fits 1366, not 1024.
- Anything S3's render turns up.

## 5. Constraints

- `shared/` is canonical here (ADR 0017). Edit `shared/theme.py`, `shared/navrail.py` and `shared/web/kit.css` in
  this repo. The PR states that Packing Tool needs `scripts/sync_shared.py`.
- No hardcoded colours. Every value is a token from `shared/theme.py`.
- Gate: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q` and `ruff check .`. Pinned: the tooltip contrast
  test (both themes), the existing UI tests, and `tests/test_i18n_catalogue.py`.
- Draft PR from `origin/main`.
