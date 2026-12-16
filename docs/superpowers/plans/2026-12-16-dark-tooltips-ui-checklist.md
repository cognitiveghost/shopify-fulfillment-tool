# Dark-theme tooltips and UI checklist: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make tooltips readable in the dark theme. Fix the checklist items the owner picked: focus rings, keyboard reach of
the settings nav, first-run window size, dark `color-scheme` on the web pages, a copy tidy, and an error for a
session whose analysis fails to load.

**Architecture:** Most of this is stylesheet: one `QToolTip` rule and `:focus` rules in `shared/theme.py`
`build_stylesheet`, plus the NavRail's own sheets. The rest is three small Python edits in `gui/`, one CSS line in
`shared/web/kit.css`, and five string renames with their `locales/bg.json` keys.

**Tech Stack:** Python 3, PySide6 (Qt 6), pytest + pytest-qt, ruff.

**Spec:** `docs/superpowers/specs/2026-12-16-dark-tooltips-ui-checklist-design.md`. Read it first. Section numbers
below (§2, §3.1 K1 …) refer to it.

## Global Constraints

- No hardcoded colours: every colour is a `theme.<token>` from `shared/theme.py`. No new tokens, and no floor changes
  (ADR 0018).
- `shared/` is canonical in this repo (ADR 0017). Never edit `../packing-tool`.
- Every user-facing string is wrapped in `_()` (`N_()` at module level). Its key in `locales/bg.json` is the exact
  English, sorted, in `json.dumps(indent=2, sort_keys=True, ensure_ascii=False)` form (ADR 0021,
  `tests/test_i18n_catalogue.py`).
- Run Python only through `.venv/bin/python`. If `.venv` is missing in the worktree, create it with
  `ln -s /home/gloopy/Desktop/Projects/shopify-fulfillment-tool/.venv .venv`.
- Test command: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q <path>`. Lint: `ruff check .`.
- A hook blocks Bash text containing "pytest" in any other form, so create test files with Write/Edit.
- Git: `/usr/bin/git`, one plain command per Bash call. Commit with `git commit -F <absolute path to message file>`.
  Every commit message ends with
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Theme switch while running.** After dark → light, the tooltip must take the light tokens: the rule lives in
   `build_stylesheet`, and `apply_theme` replaces the whole sheet. Pinned in Task 1
   (`test_tooltip_follows_a_theme_switch`).
2. **Focus ring makes controls grow and rows jump.** Focus rules must shrink padding by the extra border. Pinned in
   Task 2 (`test_focus_rules_keep_the_box`).
3. **Corrupt `current_state.pkl` but a good report exists.** This must still load from the report, with no error.
   Pinned in Task 5 (`test_corrupt_pickle_falls_back_to_the_report`).
4. **Session with no analysis at all.** It must still return False, so the operator lands on Setup with the info
   toast. Pinned in Task 5 (`test_no_analysis_is_not_an_error`).
5. **Saved geometry exists.** It must win over the new first-run size. Pinned in Task 3
   (`test_saved_geometry_wins`).

---

### Task 1: Tooltip rule and its contrast test (spec §2)

**Files:**
- Modify: `shared/theme.py`, `build_stylesheet`: insert the rule directly after the line
  `QLabel {{ color: {theme.text}; background-color: transparent; }}` (~L1386).
- Create: `tests/test_tooltip_contrast.py`

**Interfaces:**
- Consumes: `apply_theme(app, name)`, `get_theme(name)`, `contrast_ratio(fg, bg)` from `shared.theme`.
- Produces: nothing other tasks use.

- [ ] **Step 1: Write the failing test** `tests/test_tooltip_contrast.py`. Use pytest-qt's `qapp` fixture.

  - A module-level `_NativeTipPanel(QProxyStyle)` overrides
    `drawPrimitive(self, element, option, painter, widget=None)`. For `QStyle.PrimitiveElement.PE_PanelTipLabel` it
    does `painter.fillRect(option.rect, QColor("#FFFFFF"))`; for anything else it calls `super()`. It stands in for
    the Windows native style. Put a module docstring on it explaining that.
  - An autouse fixture saves `qapp.style().objectName()`, `qapp.styleSheet()` and `qapp.palette()`. It sets
    `qapp.setStyle(_NativeTipPanel(QStyleFactory.create("fusion")))`, yields, then restores all three. Restore the
    style with `QStyleFactory.create(saved_name)`.
  - Helper `_tip_background(qapp, theme_name) -> str`:
    1. Call `apply_theme(qapp, theme_name)`.
    2. Create a `QPushButton`, show it, then call `QToolTip.showText(QPoint(10, 10), "Tooltip text sample", button)`
       and `qapp.processEvents()`.
    3. Pick the last of `qapp.topLevelWidgets()` whose `metaObject().className() == "QTipLabel"`. Do **not** filter
       on `isVisible()`: the offscreen platform hides it at once.
    4. Render it into a `QImage(tip.size(), QImage.Format.Format_ARGB32)`.
    5. Return `image.pixelColor(4, tip.height() // 2).name().upper()`.
    6. Call `QToolTip.hideText()`.

```python
@pytest.mark.parametrize("name", ["light", "dark"])
def test_tooltip_panel_is_the_raised_surface(qapp, name):
    theme = get_theme(name)
    bg = _tip_background(qapp, name)
    assert bg == theme.surface_raised.upper()
    assert contrast_ratio(theme.text, bg) >= 7.0

def test_tooltip_follows_a_theme_switch(qapp):
    _tip_background(qapp, "dark")
    assert _tip_background(qapp, "light") == get_theme("light").surface_raised.upper()

@pytest.mark.parametrize("name", ["light", "dark"])
def test_sheet_has_a_tooltip_rule_after_the_label_rule(name):
    sheet = build_stylesheet(get_theme(name))
    assert sheet.index("QToolTip {") > sheet.index("QLabel {")
```

  `build_stylesheet` needs a live app, so the last test also takes `qapp`.

- [ ] **Step 2: Run it.** `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests/test_tooltip_contrast.py`.
  Expected: FAIL. Dark gives `#FFFFFF` instead of `#232428`, and there is no `QToolTip {`.
- [ ] **Step 3: Add the rule** exactly as in spec §2, using `theme.text`, `theme.surface_raised` and `theme.border`,
  with padding `{theme.spacing_xs}px {theme.spacing_sm}px`. Add a one-line QSS comment above it: Qt's QTipLabel is a
  QLabel, so the transparent QLabel rule above would hand the panel to the native style. Leave the palette's
  `ToolTipBase`/`ToolTipText` unchanged.
- [ ] **Step 4: Run it.** Same command. Expected: PASS. Then run
  `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests/test_theme_contrast.py tests/test_theme_palette.py tests/test_shared_theme_widgets.py`.
  Expected: PASS.
- [ ] **Step 5: Commit** `shared/theme.py` and `tests/test_tooltip_contrast.py` with the message
  "Tooltips draw their own raised panel, so dark text never lands on a native white one".

### Task 2: Focus rings, NavRail focus, keyboard-reachable settings nav (spec §3.1 K1–K3)

**Files:**
- Modify: `shared/theme.py`, `build_stylesheet` (button rules ~L1208-1275, combo ~L1295-1310, spin ~L1311-1317,
  checkbox/radio ~L1319-1355).
- Modify: `shared/navrail.py`, the two `setStyleSheet` calls (~L83-106).
- Modify: `gui/settings/window.py:262`: delete `self._settings_nav.setFocusPolicy(Qt.FocusPolicy.NoFocus)`. If `Qt`
  is then unused, ruff will say so; remove only what ruff flags.
- Create: `tests/test_focus_rings.py`

**Interfaces:**
- Consumes: `build_stylesheet`, `LIGHT_THEME`, `DARK_THEME` from `shared.theme`. `NavRail` from `shared.navrail`.
- Produces: nothing other tasks use.

Exact rules. `F` is `{theme.focus_ring}`. Leave the existing `QPushButton[role="primary"]:focus` rule as it is.

| Selector | Declarations | Placement |
|---|---|---|
| `QPushButton:focus, QPushButton[role="secondary"]:focus` | `border: 2px solid F; padding: 5px 11px;` | after the `danger` hover/pressed rules, before the `:disabled` group |
| `QPushButton[role="ghost"]:focus` | `border: 2px solid F; padding: 4px 10px;` | same place |
| `QPushButton[role="danger"]:focus` | `border: 2px solid F; padding: 5px 11px;` | same place |
| `QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateEdit:focus` | `border: 2px solid F; padding: 3px 7px;` | after the `QSpinBox, QDoubleSpinBox, QDateEdit` rule, which follows `QComboBox:hover` |
| `QCheckBox::indicator:focus` | `border: 2px solid F;` | after `QCheckBox::indicator:checked` |
| `QRadioButton::indicator:focus` | `border: 1px solid F;` | after `QRadioButton::indicator:checked` |
| `QCheckBox[role="toggle"]::indicator:focus` | `border: none;` | after the toggle `:checked` rule. The rule above would otherwise grow the borderless 36×20 toggle glyph. Toggle focus is on the later list (spec §4). |
| NavRail, rail mode | `NavRail QToolButton:focus {{ border: 2px solid F; border-radius: 8px; }}` | after `:checked` in the first sheet |
| NavRail, sidebar mode | `NavRail QToolButton:focus {{ border: 1px solid F; }}` | after `:checked`, before `:disabled`, in the second sheet |

The disabled group must still come after the focus rules, so a disabled control never shows the ring.

- [ ] **Step 1: Write the failing tests** in `tests/test_focus_rings.py`, using pytest-qt `qapp`, parametrized over
  `LIGHT_THEME`/`DARK_THEME`. Helper `_rule(sheet, selector) -> str` returns the text between `selector + " {"` and
  the next `}`.

```python
SELECTORS = [
    'QPushButton:focus, QPushButton[role="secondary"]:focus',
    'QPushButton[role="ghost"]:focus',
    'QPushButton[role="danger"]:focus',
    "QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateEdit:focus",
    "QCheckBox::indicator:focus",
    "QRadioButton::indicator:focus",
]

def test_every_control_has_a_focus_ring(qapp, theme):
    sheet = build_stylesheet(theme)
    for sel in SELECTORS:
        assert theme.focus_ring in _rule(sheet, sel), sel

def test_focus_rules_keep_the_box(qapp, theme):
    sheet = build_stylesheet(theme)
    assert "padding: 5px 11px" in _rule(sheet, SELECTORS[0])
    assert "padding: 4px 10px" in _rule(sheet, SELECTORS[1])
    assert "padding: 3px 7px" in _rule(sheet, SELECTORS[3])
    assert "1px solid" in _rule(sheet, SELECTORS[5])
    toggle = 'QCheckBox[role="toggle"]::indicator:focus'
    assert "border: none" in _rule(sheet, toggle)
    assert sheet.index(toggle) > sheet.index(SELECTORS[4])

def test_disabled_rules_come_after_focus(qapp, theme):
    sheet = build_stylesheet(theme)
    assert sheet.index('QPushButton[role="primary"]:disabled') > sheet.index(SELECTORS[2])

def test_nav_rail_shows_focus(qapp, theme):
    # Build a NavRail the way tests/test_navrail*.py (or tests/test_shell.py) does; check both
    # modes the tests there exercise. Assert "QToolButton:focus" and the current theme's
    # focus_ring are in rail.styleSheet().

def test_settings_nav_takes_keyboard_focus(qapp, ...):
    # Build the settings window with the fixture tests/test_settings_footer.py uses.
    assert window._settings_nav.focusPolicy() != Qt.FocusPolicy.NoFocus
```

  The last two tests need real fixtures. Copy the construction from the files named, and don't invent a new one.
  NavRail reads `current_tokens()`, so switch theme with `shared.theme.set_current(theme.name)` before building.
- [ ] **Step 2: Run it.** `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests/test_focus_rings.py`.
  Expected: FAIL.
- [ ] **Step 3: Add the rules** from the table, and delete the `NoFocus` line.
- [ ] **Step 4: Run it.** Same command, then the whole suite
  (`QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q`). Expected: PASS.
- [ ] **Step 5: Look at it.** Render a focused secondary button, a combo and a checkbox, in both themes, to PNG
  under `$CLAUDE_JOB_DIR/tmp`, the way `tests/test_shared_theme_buttons.py:115` `_render` does (call `setFocus()`
  after `show()`). Open the PNGs. The ring must be visible and the button must be the same size as unfocused. Don't
  commit the script.
- [ ] **Step 6: Commit** the three source files and the test with the message
  "Every control shows keyboard focus; the settings nav takes Tab".

### Task 3: First-run window fits 1366×768; web pages follow the dark colour scheme (spec §3.2 S1, S2)

**Files:**
- Modify: `gui/main_window_pyside.py` ~L152-153. Replace `self.setGeometry(100, 100, 1100, 900)` inside
  `if not restore_window_geometry(...)` with:
  `_geo = self.screen().availableGeometry()` and
  `self.resize(min(1100, _geo.width() - 40), min(900, _geo.height() - 100))`.
  Add a one-line comment citing the 1366×768 app-shell frame.
- Modify: `shared/web/kit.css` `:root` (L26): add `color-scheme: var(--color-scheme);` with a one-line comment
  (Chromium's own scrollbars and pickers follow the theme).
- Modify: `gui/web/settings.css` ~L118-122: delete the `#settings { color-scheme: … }` rule and its two-line
  comment, which kit.css now covers.
- Create: `tests/test_first_run_size.py`

**Interfaces:**
- Consumes: `MainWindow` (`gui.main_window_pyside`). `restore_window_geometry` is imported locally inside
  `MainWindow.__init__` from `shared.theme`, so monkeypatch `shared.theme.restore_window_geometry`.
- Produces: nothing other tasks use.

- [ ] **Step 1: Write the failing tests.** Build the window as `tests/test_file_handler.py:22-35` does
  (`FULFILLMENT_SERVER_PATH` set to `tmp_path`), but don't call `resize`.

```python
def test_first_run_fits_the_screen(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr("shared.theme.restore_window_geometry", lambda *a, **k: False)
    win = _build(tmp_path, monkeypatch)
    avail = win.screen().availableGeometry()
    assert win.width() <= avail.width() and win.height() <= avail.height()

def test_saved_geometry_wins(qapp, tmp_path, monkeypatch):
    def restored(window, *a, **k):
        window.resize(1234, 567)
        return True
    monkeypatch.setattr("shared.theme.restore_window_geometry", restored)
    assert _build(tmp_path, monkeypatch).size().toTuple() == (1234, 567)

def test_every_web_page_opts_into_the_colour_scheme():
    root = Path("shared/web/kit.css").read_text().split(":root {", 1)[1].split("}", 1)[0]
    assert "color-scheme: var(--color-scheme)" in root
    assert "color-scheme" not in Path("gui/web/settings.css").read_text()
```

  Resolve paths from the repo root (`Path(__file__).resolve().parents[1]`), not the CWD. The offscreen screen is
  800×600, so today's 1100×900 fails the first test. If the window's own minimum size hint is larger than the screen,
  the first test can't pass. In that case report it as BLOCKED with the minimum size you saw.
- [ ] **Step 2: Run it.** `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests/test_first_run_size.py`.
  Expected: FAIL on the first and third tests.
- [ ] **Step 3: Make the three edits** above.
- [ ] **Step 4: Run it**, then the whole suite. Expected: PASS.
- [ ] **Step 5: Commit** with the message "First run fits a 1366x768 screen; every web page follows the dark colour scheme".

### Task 4: Copy tidy (spec §3.3)

**Files:**
- Modify: `gui/client_directory.py:114`, `gui/actions_handler.py:129`, `:131`, `:412`,
  `gui/client_settings_dialog.py:286`
- Modify: `locales/bg.json`: rename the five keys and their values as in spec §3.3, then re-sort.
- Modify: `tests/test_client_directory.py:92` (`"Edit Settings..."`) and `tests/test_client_removal.py:71`
  (`"No archived clients."`) to the new strings.

**Interfaces:** none.

| From | To | bg value |
|---|---|---|
| `Edit Settings...` | `Edit settings…` | `Редактирай настройките…` |
| `Creating new session...` | `Creating new session…` | `Създаване на нова сесия…` |
| `New Session` | `New session` | `Нова сесия` |
| `Analysis complete.` | `Analysis complete` | `Анализът е завършен` |
| `No archived clients.` | `No archived clients` | `Няма архивирани клиенти` |

`…` is U+2026, a single character. Before you start, run `rg -n --fixed-strings '<old>'` for each old string over
`gui shared tests locales` and change every UI-text hit. Leave log-only strings (`self.log.*`, `logger.*`) alone. If
the old key is also used somewhere you are not changing, keep both keys and say so in your report.

- [ ] **Step 1: Update the two tests** to the new strings. Run
  `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests/test_client_directory.py tests/test_client_removal.py`.
  Expected: FAIL.
- [ ] **Step 2: Change the five source strings and the catalogue.** Re-sort with
  `.venv/bin/python -c "import json,pathlib;p=pathlib.Path('locales/bg.json');d=json.loads(p.read_text(encoding='utf-8'));p.write_text(json.dumps(d,indent=2,sort_keys=True,ensure_ascii=False)+'\n',encoding='utf-8')"`.
  Then `/usr/bin/git diff locales/bg.json` must show only the five changes. If the file's trailing newline differs,
  match the original.
- [ ] **Step 3: Run** the two tests plus `tests/test_i18n_catalogue.py` and `tests/test_i18n_wiring.py`. Expected:
  PASS. Then run the whole suite.
- [ ] **Step 4: Commit** with the message "Copy: sentence case, a real ellipsis, no stray periods".

### Task 5: A session whose analysis can't be read shows an error (spec §3.4 E1)

**Files:**
- Modify: `gui/main_window_pyside.py`, `_load_session_analysis` (L1098 to the `except Exception` around L1186-1189).
- Create: `tests/test_session_load_failure.py`

**Interfaces:**
- Consumes: the caller at ~L1280 already sits inside `try … except Exception: show_error(self, _("The session
  wasn't loaded"), _("Details are in Logs."))`. Don't change the caller.
- Produces: `_load_session_analysis(session_path) -> bool`. It returns True when loaded and False only when the
  session never had an analysis: no `current_state.pkl` and no `analysis/analysis_data.json`. It raises when an
  analysis exists but can't be read.

Change:

(a) Remove the outer `try:` / `except Exception: logger.exception(...); return False`, dedenting the body.
`session_state.state_stamp(...)` stays the first statement.

(b) In the inner `except Exception as e` of the pickle branch, keep the warning and set `pickle_error = e`. Initialise
`pickle_error = None` before the `if pkl_path.exists()`. At both fallback `return False` points (no
`analysis_data.json`; no report file), `if pickle_error is not None: raise pickle_error` comes first.

(c) A failing `pd.read_excel` now propagates. Update the docstring's Returns/Raises.

- [ ] **Step 1: Write the failing tests.** Use the namespace stand-in from `tests/audit/test_05_sessions_sweep.py:61-77`
  (`_pc`), copied locally, and call `MainWindow._load_session_analysis(pc, session_path)`. Make session folders under
  `tmp_path` with an `analysis/` subfolder.

```python
def test_no_analysis_is_not_an_error(tmp_path):
    # session/analysis/ exists but is empty
    assert MainWindow._load_session_analysis(_pc(tmp_path, None), tmp_path) is False

def test_corrupt_pickle_without_a_report_raises(tmp_path):
    # analysis/current_state.pkl contains b"not a pickle"; nothing else
    with pytest.raises(Exception):
        MainWindow._load_session_analysis(_pc(tmp_path, None), tmp_path)

def test_corrupt_pickle_falls_back_to_the_report(tmp_path):
    # corrupt pickle + analysis_data.json ("{}") + fulfillment_analysis.xlsx written from a small
    # DataFrame with the columns recalculate_statistics needs (copy the frame builder used in
    # tests/audit/test_05_sessions_sweep.py)
    pc = _pc(tmp_path, None)
    assert MainWindow._load_session_analysis(pc, tmp_path) is True
    assert len(pc.analysis_results_df) == <rows written>

def test_unreadable_report_raises(tmp_path):
    # no pickle; analysis_data.json present; fulfillment_analysis.xlsx contains b"not excel"
    with pytest.raises(Exception):
        MainWindow._load_session_analysis(_pc(tmp_path, None), tmp_path)
```

  Also add one window-level test. It builds the window as in Task 3 (or reuses the fixture in
  `tests/test_session_restore.py`), monkeypatches `_load_session_analysis` to raise, opens a session the way that
  file does, and asserts the window's `ErrorBanner` headline is "The session wasn't loaded". Find the banner with
  `win.findChild(ErrorBanner)` from `gui.components.error_banner`.
- [ ] **Step 2: Run it.** `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests/test_session_load_failure.py`.
  Expected: the raise tests FAIL. The other two may already pass.
- [ ] **Step 3: Make change (a)–(c).**
- [ ] **Step 4: Run it**, then `tests/test_session_restore.py tests/test_results_screen.py tests/audit/test_05_sessions_sweep.py`,
  then the whole suite. Expected: PASS. A test elsewhere that expected False for a corrupt analysis is now wrong: fix
  it to expect the raise, and name it in your report.
- [ ] **Step 5: Commit** with the message "A session whose analysis can't be read says so, instead of opening as empty".

### Task 6: Render check at 1366×768 and the gate (spec §3.2 S3, §5)

**Files:** none committed except the spec's §4 list.

- [ ] **Step 1: Render.** Write a throwaway script under `$CLAUDE_JOB_DIR/tmp`. It builds the main window as in
  Task 3, calls `win.resize(1366, 768)`, and for `light` and `dark` calls `apply_theme(QApplication.instance(), name)`
  and saves `win.grab()` to `shell_<name>.png`. Do the same for the settings window at its own minimum size. Open
  every PNG and look for clipped text, overlapping controls, a scrollbar where none belongs, and unreadable tooltip or
  focus colours. The web pages may render blank offscreen; that is expected and not a finding.
- [ ] **Step 2: Record.** Fix only what is a one-line, token-only change, and add a test if one fits. Everything else
  goes into the spec's §4 "Later" list, one line each with file:line. Commit the spec with the message
  "Spec: render findings at 1366x768".
- [ ] **Step 3: Gate.** `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q` and `ruff check .`. Both must be
  clean.
- [ ] **Step 4: PR notes for Stage C.** The draft PR body must include:
  - "Packing Tool needs `python scripts/sync_shared.py` (P2): `shared/theme.py`, `shared/navrail.py`,
    `shared/web/kit.css` changed; no token renamed or removed."
  - Spec §4 as the "Later" list.
  - Manual check on Windows, dark theme: hover a nav rail item, a Results overflow-menu item and a Browse
    `title=` tooltip; Tab through Setup and Client settings.
