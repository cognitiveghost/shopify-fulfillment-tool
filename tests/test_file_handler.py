"""FileHandler writes the file slot's record; the slot says whether Run may go.

Phase 3 spec section 6: one route for a picked and a dropped path, and every
file failure lands in the slot as a problem, never in a dialog or a banner.
"""

import copy
import os
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest
from PySide6.QtWidgets import QApplication, QFileDialog


@pytest.fixture(scope="module", autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def main_window(tmp_path, monkeypatch):
    """A real MainWindow rooted at a throwaway server path, with one client
    loaded synchronously -- load_client_config() reads profile_manager
    directly and has no thread-pool round trip, unlike the full
    on_client_changed() flow a real client switch goes through."""
    monkeypatch.setenv("FULFILLMENT_SERVER_PATH", str(tmp_path))
    from gui.main_window_pyside import MainWindow

    win = MainWindow()
    win.resize(1100, 900)
    win.show()
    QApplication.processEvents()

    win.profile_manager.create_client_profile("acme", "Client Acme")
    win.current_client_id = "acme"
    win.load_client_config("acme")
    # Files load only into an open session (the page shows no cards without one).
    win.session_path = win.session_manager.create_session("acme")
    win.update_ui_state()

    yield win
    win.close()


def test_check_files_ready_reads_the_slots_not_a_check_mark(main_window, tmp_path):
    """The bug this replaces: validity was the string "✓" in a QLabel."""
    handler = main_window.file_handler
    orders = tmp_path / "orders.csv"
    stock = tmp_path / "stock.csv"
    orders.write_text("x")
    stock.write_text("x")

    main_window.orders_slot.set_loaded(orders)
    main_window.stock_slot.set_loaded(stock)
    assert handler.check_files_ready() is True

    main_window.stock_slot.set_invalid(stock, ["Stock"], ["SKU"])
    assert handler.check_files_ready() is False


def test_a_stock_file_missing_its_quantity_column_puts_the_slot_in_error(
    main_window, tmp_path
):
    stock = tmp_path / "stock.csv"
    stock.write_text("Артикул;Име;Цена\nA1;Widget;9.99\n")
    main_window.stock_file_path = str(stock)

    main_window.file_handler.validate_file("stock")

    slot = main_window.stock_slot
    assert slot.is_valid is False
    assert slot.missing_columns
    assert slot.problem["title"] == "No stock column"
    assert slot.problem["fix_page"] == "Stock mapping"
    assert "“Наличност”" in slot.problem["text"]
    assert slot.delimiter == ";"


def test_an_orders_file_with_every_required_column_loads_the_slot(
    main_window, tmp_path
):
    orders = tmp_path / "orders.csv"
    orders.write_text(
        "Name,Lineitem sku,Lineitem quantity,Shipping Method\n#1,A1,2,Standard\n"
    )
    main_window.orders_file_path = str(orders)

    main_window.file_handler.validate_file("orders")

    slot = main_window.orders_slot
    assert slot.is_valid is True
    assert slot.path == orders


def test_a_dropped_folder_merges_its_csvs_into_the_slot(
    main_window, tmp_path, monkeypatch
):
    """Spec 4.2: the slot accepts a file *or* a folder. Before the folder
    branch, a dropped directory reached pandas and raised IsADirectoryError.
    """
    folder = tmp_path / "exports"
    folder.mkdir()
    header = "Name,Lineitem sku,Lineitem quantity,Shipping Method\n"
    (folder / "a.csv").write_text(header + "#1,A1,2,Standard\n")
    (folder / "b.csv").write_text(header + "#2,B2,1,Express\n")

    # The merge is confirmed by a modal in real use; the question here is
    # what happens to the slot, not whether the dialog appears.
    monkeypatch.setattr(
        main_window.file_handler, "show_file_preview", lambda *a, **k: True
    )

    main_window.file_handler.accept_dropped_path("orders", str(folder))

    slot = main_window.orders_slot
    assert slot.is_valid is True
    assert slot.is_folder is True
    assert [p["name"] for p in slot.parts] == ["a.csv", "b.csv"]
    assert [p["rows"] for p in slot.parts] == [1, 1]
    assert (slot.rows, slot.keys, slot.delimiter) == (2, 2, ",")
    assert slot.name == "exports\\  ·  2 CSVs merged"
    assert slot.note == ""


def test_a_dropped_missing_file_shows_the_invalid_state_instead_of_raising(
    main_window, tmp_path
):
    """read_csv_headers runs only on the branch where the file already
    failed to read, so every unreadable shape has to land in the slot."""
    main_window.file_handler.accept_dropped_path(
        "orders", str(tmp_path / "not-here.csv")
    )

    assert main_window.orders_slot.is_valid is False
    assert main_window.orders_slot.problem["title"] == "The orders file couldn't be read"
    assert main_window.orders_slot.problem["fix_page"] == ""
    assert main_window.error_banner.isHidden()


def test_a_semicolon_orders_file_loads_under_auto_without_a_toast(
    main_window, tmp_path, monkeypatch
):
    orders = tmp_path / "orders.csv"
    orders.write_text(
        "Name;Lineitem sku;Lineitem quantity;Shipping Method\n#1;A1;2;Standard\n"
    )
    main_window.active_profile_config.setdefault("settings", {})[
        "orders_csv_delimiter"
    ] = "auto"
    monkeypatch.setattr(
        QFileDialog, "getOpenFileName", lambda *a, **k: (str(orders), "")
    )

    main_window.file_handler.select_orders_file()

    assert main_window.orders_slot.is_valid is True


def test_a_folder_merge_keeps_repeat_lines_and_reports_overlaps(
    main_window, tmp_path, monkeypatch
):
    folder = tmp_path / "exports"
    folder.mkdir()
    header = "Name,Lineitem sku,Lineitem quantity,Shipping Method\n"
    old, new = folder / "a.csv", folder / "b.csv"
    old.write_text(header + "#4148,501,1,Standard\n#4148,501,1,\n#9,X,1,Standard\n")
    new.write_text(header + "#9,X,1,Standard\n")
    os.utime(old, (1000, 1000))
    os.utime(new, (2000, 2000))
    monkeypatch.setattr(
        main_window.file_handler, "show_file_preview", lambda *a, **k: True
    )

    main_window.file_handler.accept_dropped_path("orders", str(folder))

    slot = main_window.orders_slot
    assert len(slot.parts) == 2
    assert slot.rows == 3
    assert slot.note == "1 overlapping order skipped"
    merged = pd.read_csv(main_window.orders_file_path)
    assert (merged["Name"] == "#4148").sum() == 2


def test_the_merged_file_is_written_with_the_override(main_window, tmp_path):
    header = "Name;Lineitem sku;Lineitem quantity;Shipping Method\n"
    f = tmp_path / "a.csv"
    f.write_text(header + "#1;A1;1;Standard\n")
    main_window.active_profile_config.setdefault("settings", {})[
        "orders_csv_delimiter"
    ] = ";"

    path, rows, skipped = main_window.file_handler.merge_and_save_files(
        [str(f)], "orders", str(tmp_path)
    )

    header_line = Path(path).read_text(encoding="utf-8-sig").splitlines()[0]
    assert header_line.count(";") == 4
    assert (rows, skipped) == (1, 0)


def test_a_second_merge_in_a_session_keeps_the_first(main_window, tmp_path):
    header = "Name;Lineitem sku;Lineitem quantity;Shipping Method\n"
    a = tmp_path / "a.csv"
    a.write_text(header + "#1;A1;1;Standard\n")
    b = tmp_path / "b.csv"
    b.write_text(header + "#2;B1;2;Standard\n")
    handler = main_window.file_handler

    path1, _rows, _skipped = handler.merge_and_save_files([str(a)], "orders", str(tmp_path))
    before = Path(path1).read_bytes()
    path2, _rows, _skipped = handler.merge_and_save_files([str(b)], "orders", str(tmp_path))

    input_dir = Path(main_window.session_path) / "input"
    assert Path(path1).name == "merged_orders.csv"
    assert Path(path2).name == "merged_orders_2.csv"
    assert Path(path1).parent == input_dir and Path(path2).parent == input_dir
    assert Path(path1).read_bytes() == before


def _memory(skus: dict, total: int) -> dict:
    return {"enabled": True, "skus": skus, "total_units": total}


def test_a_sku_listed_once_per_location_is_not_a_hundred_percent_jump(main_window):
    """The stock file lists each SKU once per warehouse location. Memory sums a
    SKU's rows (AUDIT-02-10), so the saved snapshot and a freshly loaded file
    compare equal instead of reading as a doubling on every load."""
    handler = main_window.file_handler
    new_stock = pd.DataFrame({"SKU": ["A", "A", "B", "B"], "Stock": [10, 10, 5, 5]})
    is_anomaly, msg = handler._check_inventory_anomaly(
        new_stock, _memory({"A": 20.0, "B": 10.0}, 30)
    )
    assert is_anomaly is False, msg


def test_float_skus_from_pandas_still_match_normalised_memory(main_window):
    """pandas reads numeric SKUs as float64; memory stores normalise_sku'd
    strings. Comparing them raw made every overlap 0%."""
    handler = main_window.file_handler
    new_stock = pd.DataFrame({"SKU": [5170.0, 5171.0], "Stock": [4, 6]})
    is_anomaly, msg = handler._check_inventory_anomaly(
        new_stock, _memory({"5170": 4.0, "5171": 6.0}, 10)
    )
    assert is_anomaly is False, msg


def test_a_real_collapse_in_stock_still_asks(main_window):
    handler = main_window.file_handler
    new_stock = pd.DataFrame({"SKU": ["A", "B"], "Stock": [1, 1]})
    is_anomaly, msg = handler._check_inventory_anomaly(
        new_stock, _memory({"A": 50.0, "B": 50.0}, 100)
    )
    assert is_anomaly is True
    assert "-98%" in msg


def test_a_genuinely_different_client_file_still_asks(main_window):
    handler = main_window.file_handler
    new_stock = pd.DataFrame({"SKU": ["X", "Y"], "Stock": [10, 10]})
    is_anomaly, msg = handler._check_inventory_anomaly(
        new_stock, _memory({"A": 10.0, "B": 10.0}, 20)
    )
    assert is_anomaly is True
    assert "0% SKU overlap" in msg


def test_clearing_a_slot_forgets_the_path_and_regates_run_analysis(
    main_window, tmp_path
):
    handler = main_window.file_handler
    orders = tmp_path / "orders.csv"
    stock = tmp_path / "stock.csv"
    orders.write_text("x")
    stock.write_text("x")
    main_window.orders_file_path = str(orders)
    main_window.stock_file_path = str(stock)
    main_window.orders_slot.set_loaded(orders)
    main_window.stock_slot.set_loaded(stock)
    assert handler.check_files_ready() is True

    handler.clear_file("stock")

    assert main_window.stock_file_path is None
    assert main_window.stock_slot.is_valid is False
    assert main_window.run_analysis_button.isEnabled() is False


def test_clearing_the_stock_slot_keeps_run_analysis_alive_in_memory_mode(
    main_window, tmp_path
):
    """Memory mode can run without a stock file. check_files_ready only knows
    about the two slots, so re-gating through it alone greyed Run Analysis out
    for good -- for exactly the user who wanted the wrong file gone."""
    handler = main_window.file_handler
    orders = tmp_path / "orders.csv"
    stock = tmp_path / "stock.csv"
    orders.write_text("x")
    stock.write_text("x")
    main_window.orders_file_path = str(orders)
    main_window.stock_file_path = str(stock)
    main_window.orders_slot.set_loaded(orders)
    main_window.stock_slot.set_loaded(stock)
    main_window.active_profile_config["inventory_memory"] = {
        "enabled": True,
        "skus": {"A": 10.0},
        "total_units": 10,
    }

    handler.clear_file("stock")

    assert main_window.stock_file_path is None
    assert main_window.run_analysis_button.isEnabled() is True


def test_a_picked_and_a_dropped_path_take_the_same_route(main_window, monkeypatch):
    seen = []
    handler = main_window.file_handler
    monkeypatch.setattr(handler, "load_file", lambda kind, path: seen.append((kind, path)))
    monkeypatch.setattr(
        QFileDialog, "getOpenFileName", lambda *a, **k: ("/d/picked.csv", "")
    )

    handler.select_orders_file()
    handler.select_stock_file()
    handler.accept_dropped_path("stock", "/d/dropped.csv")

    assert seen == [
        ("orders", "/d/picked.csv"),
        ("stock", "/d/picked.csv"),
        ("stock", "/d/dropped.csv"),
    ]


def test_a_cancelled_file_dialog_loads_nothing(main_window, monkeypatch):
    seen = []
    handler = main_window.file_handler
    monkeypatch.setattr(handler, "load_file", lambda kind, path: seen.append((kind, path)))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: ("", ""))
    handler.select_orders_file()
    handler.select_stock_file()
    assert seen == []


def test_a_dropped_stock_file_gets_the_anomaly_check(main_window, tmp_path, monkeypatch):
    """A dropped stock file used to skip the check a picked one gets."""
    stock = tmp_path / "stock.csv"
    stock.write_text("Артикул;Наличност\nX;1\nY;1\n", encoding="utf-8")
    memory = {"enabled": True, "skus": {"A": 50.0, "B": 50.0}, "total_units": 100}
    main_window.active_profile_config["client_id"] = "acme"
    monkeypatch.setattr(
        main_window.profile_manager, "get_inventory_memory", lambda _client: memory
    )
    asked = []

    def decline(*_args, **kwargs):
        asked.append(kwargs.get("title"))
        return False

    monkeypatch.setattr("gui.file_handler.ConfirmDialog.ask", decline)

    main_window.file_handler.accept_dropped_path("stock", str(stock))

    assert asked == ["Use this stock file?"]
    assert main_window.stock_file_path is None
    assert main_window.stock_slot.path is None


def test_an_unreadable_stock_file_is_a_problem_in_its_card(
    main_window, tmp_path, monkeypatch
):
    stock = tmp_path / "stock.csv"
    stock.write_text("x")
    monkeypatch.setattr(
        "gui.file_handler.pd.read_csv", Mock(side_effect=ValueError("not a csv"))
    )

    main_window.file_handler.load_file("stock", str(stock))

    slot = main_window.stock_slot
    assert slot.is_valid is False
    assert slot.problem["title"] == "The stock file couldn't be read"
    assert "Client settings › General" in slot.problem["text"]
    assert slot.problem["fix_page"] == "General"
    assert main_window.stock_file_path is None
    assert main_window.error_banner.isHidden()


def test_a_folder_with_no_csv_is_a_problem_in_its_card(main_window, tmp_path):
    folder = tmp_path / "empty"
    folder.mkdir()

    main_window.file_handler.accept_dropped_path("orders", str(folder))

    slot = main_window.orders_slot
    assert slot.problem["title"] == "No CSV files in this folder"
    assert slot.problem["text"] == "Choose a folder that holds the exported CSV files."
    assert slot.problem["fix_page"] == ""
    assert slot.name == "empty"
    assert main_window.error_banner.isHidden()


def test_a_folder_with_no_valid_csv_names_the_files_and_the_fix(main_window, tmp_path):
    folder = tmp_path / "exports"
    folder.mkdir()
    (folder / "wrong.csv").write_text("A,B\n1,2\n")

    main_window.file_handler.accept_dropped_path("orders", str(folder))

    slot = main_window.orders_slot
    assert slot.problem["title"] == "None of the 1 files can be used"
    assert slot.problem["text"] == "wrong.csv. Each is missing a mapped column."
    assert slot.problem["fix_page"] == "Orders mapping"


def test_a_folder_that_skips_a_file_says_so(main_window, tmp_path, monkeypatch):
    folder = tmp_path / "exports"
    folder.mkdir()
    header = "Name,Lineitem sku,Lineitem quantity,Shipping Method\n"
    (folder / "a.csv").write_text(header + "#1,A1,2,Standard\n")
    (folder / "wrong.csv").write_text("A,B\n1,2\n")
    monkeypatch.setattr(
        main_window.file_handler, "show_file_preview", lambda *a, **k: True
    )

    main_window.file_handler.accept_dropped_path("orders", str(folder))

    slot = main_window.orders_slot
    assert slot.is_valid is True
    assert slot.name == "exports\\  ·  1 CSV merged"
    assert slot.note == "1 file skipped"


def test_with_no_session_nothing_loads(main_window, tmp_path):
    orders = tmp_path / "orders.csv"
    orders.write_text(
        "Name,Lineitem sku,Lineitem quantity,Shipping Method\n#1,A1,2,Standard\n"
    )
    main_window.session_path = None

    main_window.file_handler.load_file("orders", str(orders))
    main_window.file_handler.load_folder("orders", str(tmp_path))

    assert main_window.orders_slot.path is None
    assert main_window.orders_file_path is None


def test_a_loaded_file_counts_its_rows_and_orders(main_window, tmp_path):
    orders = tmp_path / "orders.csv"
    orders.write_text(
        "Name,Lineitem sku,Lineitem quantity,Shipping Method\n"
        "#1,A1,2,Standard\n#1,B2,1,Standard\n#2,A1,1,Express\n"
    )

    main_window.file_handler.load_file("orders", str(orders))

    slot = main_window.orders_slot
    assert (slot.rows, slot.keys, slot.delimiter) == (3, 2, ",")


def test_a_mapping_fixed_in_settings_clears_the_problem_on_revalidation(
    main_window, tmp_path
):
    """The card's "Open Orders mapping" link ends in a settings save, which
    replaces active_profile_config and re-validates. That has to be enough."""
    orders = tmp_path / "orders.csv"
    orders.write_text(
        "Name,Variant SKU,Lineitem quantity,Shipping Method\n#1,A1,2,Standard\n"
    )
    main_window.file_handler.load_file("orders", str(orders))
    assert main_window.orders_slot.problem["title"] == "No SKU column"

    fixed = copy.deepcopy(main_window.active_profile_config)
    fixed["column_mappings"]["orders"] = {
        "Name": "Order_Number",
        "Variant SKU": "SKU",
        "Lineitem quantity": "Quantity",
        "Shipping Method": "Shipping_Method",
    }
    main_window.active_profile_config = fixed
    main_window.file_handler.validate_file("orders")

    assert main_window.orders_slot.is_valid is True
    assert main_window.orders_slot.problem is None


def test_revalidating_a_merged_folder_keeps_it_a_folder(
    main_window, tmp_path, monkeypatch
):
    folder = tmp_path / "exports"
    folder.mkdir()
    header = "Name,Lineitem sku,Lineitem quantity,Shipping Method\n"
    (folder / "a.csv").write_text(header + "#1,A1,2,Standard\n")
    (folder / "b.csv").write_text(header + "#2,B2,1,Express\n")
    monkeypatch.setattr(
        main_window.file_handler, "show_file_preview", lambda *a, **k: True
    )
    main_window.file_handler.load_file("orders", str(folder))

    main_window.file_handler.validate_file("orders")  # as a settings save does

    slot = main_window.orders_slot
    assert slot.is_folder is True
    assert slot.name == "exports\\  ·  2 CSVs merged"
    assert [p["name"] for p in slot.parts] == ["a.csv", "b.csv"]


ORDERS_HEADER = "Name,Lineitem sku,Lineitem quantity,Shipping Method\n"


def _load_orders(main_window, tmp_path, text, name="orders.csv"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    main_window.orders_file_path = str(path)
    main_window.file_handler.validate_file("orders")
    return main_window.orders_slot


def test_an_export_with_no_order_lines_is_a_problem(main_window, tmp_path):
    slot = _load_orders(main_window, tmp_path, ORDERS_HEADER)
    assert slot.is_valid is False
    assert slot.problem["title"] == "The orders file has no orders"


def test_the_stock_file_picked_as_orders_says_so(main_window, tmp_path):
    slot = _load_orders(main_window, tmp_path, "Артикул,Наличност\nA,3\n")
    assert slot.problem["title"] == "This looks like the stock file"


def test_a_doubtful_line_loads_the_file_and_holds_the_run(main_window, tmp_path):
    slot = _load_orders(main_window, tmp_path, ORDERS_HEADER + "#1,A,0,DHL\n#2,B,1,DHL\n")
    assert slot.is_valid is True
    assert [f.code for f in slot.findings] == ["non_positive_quantity"]
    slot.acknowledge()
    assert slot.warnings_cleared


def test_a_file_an_earlier_session_used_is_noticed(main_window, tmp_path):
    from shopify_tool.preflight import file_sha256

    text = ORDERS_HEADER + "#1,A,1,DHL\n"
    earlier = tmp_path / "earlier.csv"
    earlier.write_text(text, encoding="utf-8")
    first = main_window.session_path
    main_window.session_manager.append_to_session_list(first, "orders_hashes", file_sha256(earlier))

    # The session that recorded it does not warn about its own file.
    assert _load_orders(main_window, tmp_path, text).findings == []
    main_window.session_path = main_window.session_manager.create_session("acme")
    slot = _load_orders(main_window, tmp_path, text)
    assert [f.code for f in slot.findings] == ["already_loaded"]


def test_a_fixed_mapping_revalidates_the_same_file(main_window, tmp_path):
    text = ORDERS_HEADER + ",A,1,DHL\n"
    assert _load_orders(main_window, tmp_path, text).is_valid is False
    assert main_window.orders_file_path  # a settings save re-checks this path


def test_checking_again_keeps_continue_anyway(main_window, tmp_path):
    slot = _load_orders(main_window, tmp_path, ORDERS_HEADER + "#1,A,0,DHL\n")
    slot.acknowledge()
    main_window.file_handler.validate_file("orders")
    assert slot.acknowledged is True
