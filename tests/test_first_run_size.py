"""First run fits the screen; saved geometry wins; web pages follow the colour scheme.

Spec 2026-12-16-dark-tooltips-ui-checklist-design.md section 3.2 (S1, S2).
"""

from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _build(tmp_path, monkeypatch):
    monkeypatch.setenv("FULFILLMENT_SERVER_PATH", str(tmp_path))
    from gui.main_window_pyside import MainWindow

    return MainWindow()


def test_first_run_fits_the_screen(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr("shared.theme.restore_window_geometry", lambda *a, **k: False)
    win = _build(tmp_path, monkeypatch)
    avail = win.screen().availableGeometry()
    assert win.width() <= avail.width() and win.height() <= avail.height()
    win.close()


def test_saved_geometry_wins(qapp, tmp_path, monkeypatch):
    def restored(window, *a, **k):
        window.resize(1234, 567)
        return True

    monkeypatch.setattr("shared.theme.restore_window_geometry", restored)
    win = _build(tmp_path, monkeypatch)
    assert win.size().toTuple() == (1234, 567)
    win.close()


def test_every_web_page_opts_into_the_colour_scheme():
    root = (REPO / "shared/web/kit.css").read_text().split(":root {", 1)[1].split("}", 1)[0]
    assert "color-scheme: var(--color-scheme)" in root
    assert "color-scheme" not in (REPO / "gui/web/settings.css").read_text()
