"""Opening a past session restores what it ran on, not just its results.

The bug: load_existing_session set analysis_results_df and left
stock_file_path at None, so update_ui_state disabled Add Product to Order
in a session that plainly had a stock file.
"""

from pathlib import Path

import pandas as pd
import pytest
from PySide6.QtWidgets import QApplication
from session_queue_support import wait_session_jobs


@pytest.fixture(scope="module", autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def main_window(tmp_path, monkeypatch):
    monkeypatch.setenv("FULFILLMENT_SERVER_PATH", str(tmp_path))
    from gui.main_window_pyside import MainWindow

    win = MainWindow()
    win.resize(1100, 900)
    win.show()
    QApplication.processEvents()
    win.profile_manager.create_client_profile("acme", "Client Acme")
    win.current_client_id = "acme"
    win.load_client_config("acme")
    yield win
    win.close()


def test_opening_runs_off_the_ui_thread_and_applies_the_session(main_window, qtbot):
    path = main_window.session_manager.create_session("acme")

    main_window.load_existing_session(path)

    assert main_window._session_job is not None
    assert QApplication.overrideCursor() is not None
    wait_session_jobs(qtbot, main_window)
    assert main_window.session_path == path
    assert QApplication.overrideCursor() is None


def test_a_session_that_cannot_be_read_keeps_the_previous_one(main_window, qtbot, monkeypatch):
    first = main_window.session_manager.create_session("acme")
    main_window.load_existing_session(first)
    wait_session_jobs(qtbot, main_window)

    second = main_window.session_manager.create_session("acme")
    analysis = Path(second) / "analysis"
    analysis.mkdir(parents=True, exist_ok=True)
    (analysis / "current_state.pkl").write_bytes(b"not a pickle")
    shown = []
    monkeypatch.setattr("gui.main_window_pyside.show_error", lambda *args: shown.append(args))

    main_window.load_existing_session(second)
    wait_session_jobs(qtbot, main_window)

    assert main_window.session_path == first
    assert len(shown) == 1
    assert shown[0][1] == "The session wasn't loaded"


def test_a_client_switch_during_open_drops_the_result(main_window, qtbot, monkeypatch):
    path = main_window.session_manager.create_session("acme")
    real_get_session_info = main_window.session_manager.get_session_info

    def switch_client_then_read(session_path):
        main_window.current_client_id = "other"
        return real_get_session_info(session_path)

    monkeypatch.setattr(main_window.session_manager, "get_session_info", switch_client_then_read)
    main_window.load_existing_session(path)
    wait_session_jobs(qtbot, main_window)

    assert main_window.session_path != path


def _session_with_inputs(win):
    """A session directory holding the two files an analysis copies into it.

    Their columns are the ones the client profile requires, because that is
    what a session's inputs are: files that already passed validation once.
    Anything else drives the restored slots into the invalid face.
    """
    path = win.session_manager.create_session("acme")
    input_dir = win.session_manager.get_input_dir(path)
    pd.DataFrame(
        {
            "Name": ["#1001"],
            "Lineitem sku": ["A"],
            "Lineitem quantity": [1],
            "Shipping Method": ["DHL"],
        }
    ).to_csv(input_dir / "orders_export.csv", index=False)
    # Semicolons: the profile's stock_csv_delimiter default, and validation
    # reads the file with it.
    pd.DataFrame({"Артикул": ["A"], "Наличност": [5]}).to_csv(
        input_dir / "inventory.csv", index=False, sep=";"
    )
    win.session_manager.update_session_info(
        path, {"orders_file": "orders_export.csv", "stock_file": "inventory.csv"}
    )
    return path


def test_restoring_a_session_points_at_the_files_it_ran_on(main_window):
    path = _session_with_inputs(main_window)
    main_window._restore_session_inputs(path)

    assert main_window.stock_file_path is not None
    assert main_window.stock_file_path.endswith("inventory.csv")
    # The slot, not just the path -- a restored path the Setup screen still
    # shows as an empty slot is the half of this defect the user actually sees.
    assert main_window.stock_slot.is_valid is True


def test_restore_uses_the_recorded_stock_copy(main_window):
    """A re-stored stock file is recorded under its own name; restore follows it."""
    path = _session_with_inputs(main_window)
    input_dir = main_window.session_manager.get_input_dir(path)
    (input_dir / "inventory_2.csv").write_bytes((input_dir / "inventory.csv").read_bytes())
    main_window.session_manager.update_session_info(path, {"stock_file": "inventory_2.csv"})

    main_window._restore_session_inputs(path)

    assert main_window.stock_file_path.endswith("inventory_2.csv")


def test_a_null_stock_record_restores_no_stock(main_window):
    """A memory-mode re-run nulls stock_file; the stale inventory.csv stays unread."""
    path = _session_with_inputs(main_window)
    main_window.session_manager.update_session_info(path, {"stock_file": None})

    main_window._restore_session_inputs(path)

    assert main_window.stock_file_path is None


def test_the_orders_file_is_deliberately_not_restored(main_window):
    """Restoring it would re-enable Run Analysis in a resumed session, and
    run_analysis reuses the open session_path -- one click would overwrite the
    session's results with no confirm. Owner's call, 2026-09-20."""
    path = _session_with_inputs(main_window)
    main_window.session_path = path
    main_window._restore_session_inputs(path)
    main_window.update_ui_state()

    assert main_window.orders_file_path is None
    assert main_window.run_analysis_button.isEnabled() is False


def test_add_product_catalog_is_sent_for_a_restored_session(main_window):
    """The Add product box opens on the restored session's stock file."""
    path = _session_with_inputs(main_window)
    main_window.session_path = path
    main_window.analysis_results_df = pd.DataFrame(
        {"Order_Number": [1], "SKU": ["A"], "Final_Stock": [4]}
    )
    main_window._restore_session_inputs(path)
    main_window.update_ui_state()

    main_window.actions_handler.send_add_catalog()

    assert [p["sku"] for p in main_window.results_bridge.catalog] == ["A"]


def test_a_session_whose_input_files_are_gone_restores_nothing(main_window):
    path = main_window.session_manager.create_session("acme")
    # Seed the path first, or this passes against an empty method body.
    main_window.stock_file_path = "/gone/inventory.csv"

    main_window._restore_session_inputs(path)

    assert main_window.stock_file_path == "/gone/inventory.csv"
    assert main_window.stock_slot.is_valid is False


def test_opening_a_session_restores_its_inputs(main_window, qtbot):
    """The seam the user actually reaches: load_existing_session, not the
    private helper. Nothing covered the call site itself."""
    path = _session_with_inputs(main_window)
    main_window.load_existing_session(path)
    wait_session_jobs(qtbot, main_window)

    assert main_window.stock_file_path.endswith("inventory.csv")
    assert main_window.stock_slot.is_valid is True


def test_opening_a_session_re_derives_stock_left(main_window, qtbot, monkeypatch):
    """A session saved by an older build can hold a Final_Stock that edits let
    drift; opening it makes the ledger true again (spec 2026-09-25 D4)."""
    path = _session_with_inputs(main_window)

    def load_stale_analysis(scratch, _path):
        scratch.analysis_results_df = pd.DataFrame(
            {
                "Order_Number": ["#1001"],
                "SKU": ["A"],
                "Quantity": [2],
                "Order_Fulfillment_Status": ["Fulfillable"],
                "Stock": [5],
                "Final_Stock": [5.0],
            }
        )
        return True

    monkeypatch.setattr(type(main_window), "_load_session_analysis", load_stale_analysis)
    main_window.load_existing_session(path)
    wait_session_jobs(qtbot, main_window)

    assert main_window.analysis_results_df["Final_Stock"].tolist() == [3.0]


def test_opening_a_session_ends_on_results_with_its_orders_painted(main_window, qtbot, monkeypatch):
    """The switch waits for the page, so the first frame shown is the new session's."""
    from test_results_bridge import _eval

    path = _session_with_inputs(main_window)

    def load_analysis(scratch, _path):
        scratch.analysis_results_df = pd.DataFrame(
            {
                "Order_Number": ["#NEWSESSION-1001"],
                "SKU": ["A"],
                "Quantity": [2],
                "Order_Fulfillment_Status": ["Fulfillable"],
                "Stock": [5],
                "Final_Stock": [3.0],
            }
        )
        return True

    monkeypatch.setattr(type(main_window), "_load_session_analysis", load_analysis)
    main_window.main_tabs.setCurrentIndex(0)
    on_results, on_setup = [], []
    main_window.results_bridge.toastRaised.connect(lambda text, undo: on_results.append(text))
    main_window.setup_bridge.toastRaised.connect(lambda text, undo: on_setup.append(text))
    main_window.load_existing_session(path)
    wait_session_jobs(qtbot, main_window)
    # The switch is still pending; the toast must not be drawn on the page being left.
    assert len(on_results) == 1 and "opened" in on_results[0]
    assert on_setup == []

    qtbot.waitUntil(lambda: main_window.main_tabs.currentIndex() == 1, timeout=3000)
    bridge = main_window.results_bridge
    qtbot.waitUntil(lambda: bridge.painted_revision == bridge.revision, timeout=5000)
    body = _eval(qtbot, main_window.results_view, "document.body.innerText")
    assert "NEWSESSION-1001" in body


def test_add_product_opens_in_a_session_that_ran_on_inventory_memory(main_window, monkeypatch):
    """No stock file was ever loaded: the session's opening stock is its
    memory baseline. The button was greyed out, and the dialog refused."""
    from shopify_tool import core

    path = main_window.session_manager.create_session("acme")
    main_window.session_path = path
    core.write_memory_baseline(path, {"A": 4.0, "B": 9.0}, {"A": "Apple"})
    main_window.analysis_results_df = pd.DataFrame(
        {"Order_Number": [1], "SKU": ["A"], "Final_Stock": [4]}
    )
    main_window.update_ui_state()
    assert main_window.stock_file_path is None

    # The box's catalog comes from the baseline: A with 4 left, B with 9.
    main_window.actions_handler.send_add_catalog()
    assert {p["sku"]: p["left"] for p in main_window.results_bridge.catalog} == {"A": 4, "B": 9}

    seen = {}
    monkeypatch.setattr(
        main_window.actions_handler,
        "_add_product_to_order",
        lambda product, stock_df, live_stock: seen.update(
            product=product, stock_df=stock_df, live_stock=live_stock
        ),
    )
    main_window.actions_handler.add_product("1", "A", 2)

    assert seen["product"]["quantity"] == 2
    assert seen["stock_df"]["SKU"].tolist() == ["A", "B"]
    assert seen["live_stock"] == {"A": 4, "B": 9}


def test_add_product_without_any_stock_source_says_so(main_window, monkeypatch):
    errors = []
    monkeypatch.setattr("gui.actions_handler.show_error", lambda _w, title, *_a: errors.append(title))
    main_window.session_path = main_window.session_manager.create_session("acme")
    main_window.analysis_results_df = pd.DataFrame(
        {"Order_Number": [1], "SKU": ["A"], "Final_Stock": [4]}
    )
    main_window.actions_handler.send_add_catalog()
    assert errors == ["This session's stock file couldn't be found"]


def test_the_recent_picker_is_emptied_then_filled_off_the_main_thread(main_window, qtbot, monkeypatch):
    """A listing that waits on the share must not freeze the window, and the
    last client's sessions must not stay on offer under this client's name."""
    import threading

    shown = []
    monkeypatch.setattr(main_window.command_bar, "set_recent_sessions", shown.append)
    main_thread = threading.get_ident()
    threads = []

    def listing(client_id):
        threads.append(threading.get_ident())
        return [{"session_name": "S1", "session_path": "/s/1"}]

    monkeypatch.setattr(main_window.session_manager, "list_client_sessions", listing)
    main_window.ui_manager.refresh_recent_sessions("acme")

    assert shown == [[]]
    qtbot.waitUntil(lambda: len(shown) == 2, timeout=5000)
    assert [(s.name, s.path) for s in shown[1]] == [("S1", "/s/1")]
    assert threads and threads[0] != main_thread


def test_a_listing_for_a_client_no_longer_open_is_dropped(main_window, qtbot, monkeypatch):
    shown = []
    monkeypatch.setattr(main_window.command_bar, "set_recent_sessions", shown.append)
    monkeypatch.setattr(
        main_window.session_manager, "list_client_sessions",
        lambda cid: [{"session_name": "S1", "session_path": "/s/1"}],
    )
    main_window.ui_manager.refresh_recent_sessions("other")
    qtbot.waitUntil(lambda: not main_window._client_load_workers, timeout=5000)
    QApplication.processEvents()
    assert shown == [[]]
