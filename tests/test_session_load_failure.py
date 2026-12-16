"""A session whose analysis can't be read says so, instead of opening as empty.

_load_session_analysis returns False only for a session that never had an
analysis. A corrupt analysis raises, so load_existing_session shows its error
banner rather than landing on an empty Setup page.
"""

import pickle
import zipfile
from types import SimpleNamespace

import pandas as pd
import pytest
from PySide6.QtWidgets import QApplication
from session_queue_support import wait_session_jobs

from gui.components.error_banner import ErrorBanner
from gui.main_window_pyside import MainWindow


@pytest.fixture(scope="module", autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def main_window(tmp_path, monkeypatch):
    monkeypatch.setenv("FULFILLMENT_SERVER_PATH", str(tmp_path))
    win = MainWindow()
    win.resize(1100, 900)
    win.show()
    QApplication.processEvents()
    win.profile_manager.create_client_profile("acme", "Client Acme")
    win.current_client_id = "acme"
    win.load_client_config("acme")
    yield win
    win.close()


def _pc():
    """The attributes _load_session_analysis reads and writes on a window."""
    return SimpleNamespace(
        analysis_results_df=None,
        analysis_stats=None,
        _state_stamp=None,
    )


def _analysis(session_path):
    analysis = session_path / "analysis"
    analysis.mkdir(parents=True)
    return analysis


def test_no_analysis_is_not_an_error(tmp_path):
    _analysis(tmp_path)  # analysis/ exists but is empty
    assert MainWindow._load_session_analysis(_pc(), tmp_path) is False


def test_corrupt_pickle_without_a_report_raises(tmp_path):
    (_analysis(tmp_path) / "current_state.pkl").write_bytes(b"not a pickle")
    with pytest.raises(pickle.UnpicklingError):
        MainWindow._load_session_analysis(_pc(), tmp_path)


def test_a_failed_load_leaves_no_half_loaded_analysis(tmp_path):
    analysis = _analysis(tmp_path)
    pd.DataFrame({"SKU": ["SKU-0"]}).to_pickle(analysis / "current_state.pkl")
    (analysis / "analysis_stats.json").write_text("not json", encoding="utf-8")
    pc = _pc()
    with pytest.raises(ValueError):
        MainWindow._load_session_analysis(pc, tmp_path)
    assert pc.analysis_results_df is None


def test_corrupt_pickle_falls_back_to_the_report(tmp_path):
    analysis = _analysis(tmp_path)
    (analysis / "current_state.pkl").write_bytes(b"not a pickle")
    (analysis / "analysis_data.json").write_text("{}", encoding="utf-8")
    pd.DataFrame(
        {
            "Order_Number": ["#1001", "#1002"],
            "SKU": ["SKU-0", "SKU-1"],
            "Quantity": [1, 1],
            "Order_Fulfillment_Status": ["Fulfillable", "Fulfillable"],
            "System_note": ["", ""],
        }
    ).to_excel(analysis / "fulfillment_analysis.xlsx", index=False)
    pc = _pc()
    assert MainWindow._load_session_analysis(pc, tmp_path) is True
    assert len(pc.analysis_results_df) == 2


def test_unreadable_report_raises(tmp_path):
    analysis = _analysis(tmp_path)
    (analysis / "analysis_data.json").write_text("{}", encoding="utf-8")
    (analysis / "fulfillment_analysis.xlsx").write_bytes(b"not excel")
    with pytest.raises((ValueError, zipfile.BadZipFile)):
        MainWindow._load_session_analysis(_pc(), tmp_path)


def test_a_session_with_a_corrupt_analysis_shows_the_error_banner(main_window, qtbot, monkeypatch):
    path = main_window.session_manager.create_session("acme")

    def unreadable(_scratch, _session_path):
        raise OSError("analysis is corrupt")

    monkeypatch.setattr(type(main_window), "_load_session_analysis", unreadable)
    main_window.load_existing_session(path)
    wait_session_jobs(qtbot, main_window)

    banner = main_window.findChild(ErrorBanner)
    assert banner is not None and banner.isVisible()
    assert banner.headline() == "The session wasn't loaded"
