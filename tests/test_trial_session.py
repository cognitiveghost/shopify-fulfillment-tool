"""A test session (PR F): stock set by hand, nothing written to the server."""

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

ORDERS = """Name,Lineitem sku,Lineitem quantity,Lineitem name,Shipping Method,Shipping Country
#1001,A-1,2,Sun cream,DHL,BG
#1001,B-2,1,Clay mask,,
#1002,A-1,3,Sun cream,DHL,BG
#1003,Z-9,1,Not in stock file,DHL,BG
"""
STOCK = "Артикул,Име,Наличност\nA-1,Sun cream,3\nB-2,Clay mask,5\nQ-7,Never ordered,9\n"


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("FULFILLMENT_SERVER_PATH", str(tmp_path / "server"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    (tmp_path / "server").mkdir()
    return tmp_path / "server"


@pytest.fixture
def files(tmp_path):
    orders, stock = tmp_path / "orders.csv", tmp_path / "stock.csv"
    orders.write_text(ORDERS, encoding="utf-8")
    stock.write_text(STOCK, encoding="utf-8")
    return orders, stock


@pytest.fixture
def win(server, qtbot):
    from gui.main_window_pyside import MainWindow

    window = MainWindow()
    window.resize(1366, 768)
    window.show()
    window.profile_manager.create_client_profile("A", "Client A")
    window.profile_manager.create_client_profile("B", "Client B")
    window.client_directory.refresh()
    window.command_bar.set_current_client("A")
    window.on_client_changed("A")
    qtbot.waitUntil(lambda: window._loaded_client_id == "A", timeout=10000)
    # An earlier, real session, so there is history, an index and packed orders to read.
    window.session_manager.create_session("A")
    window.threadpool.waitForDone(5000)
    QApplication.processEvents()
    yield window
    if window.in_test:
        window.trial.typed = {}
    window.close()


def snapshot(root: Path) -> dict:
    """Every file and folder of the server but the app's own log."""
    out = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if relative.parts[0] == "Logs":
            continue
        stat = path.stat()
        digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""
        out[str(relative)] = (stat.st_size, stat.st_mtime_ns, digest)
    return out


def load(win, qtbot, orders, stock=None):
    win.trial.start()
    win.file_handler.load_file("orders", str(orders))
    if win.orders_slot.findings:
        win.orders_slot.acknowledge()
    if stock:
        win.file_handler.load_file("stock", str(stock))
    qtbot.waitUntil(lambda: win.trial.inputs is not None and not win.trial.busy, timeout=15000)


def run(win, qtbot):
    win.trial.ran = False
    win.trial.run()
    qtbot.waitUntil(lambda: win.trial.ran, timeout=15000)


def ready(win):
    from shopify_tool.stock_ledger import fulfillable_orders

    return fulfillable_orders(win.analysis_results_df)


def test_a_whole_test_session_leaves_the_server_as_it_was(win, qtbot, server, files, monkeypatch):
    before = snapshot(server)
    load(win, qtbot, *files)
    run(win, qtbot)
    win.trial.set_stock("A-1", "5")
    run(win, qtbot)
    win.trial.enough()
    run(win, qtbot)

    # Every off action, asked for directly and by shortcut.
    actions = win.actions_handler
    actions.open_export_panel()
    actions.toggle_fulfillment_status_for_order("#1001")
    actions.bulk_change_status(["#1001"], False)
    actions.bulk_delete_orders(["#1001"])
    actions.add_internal_tag("#1001", "x")
    actions.add_product("#1001", "A-1", 1)
    actions.bulk_export_selection(["#1001"], "csv")
    win.undo_last_operation()
    win.save_session_state()
    win.run_analysis_button.click()
    win.schedule_results_columns_save({"order": ["status"]})
    win.change_results_view("mine", {"status": ""})
    assert not win.run_analysis_button.isEnabled()
    assert not win.generate_reports_button_tab2.isEnabled()
    assert win.session_path is None

    qtbot.wait(800)  # past the column layout's 500 ms debounce
    win.threadpool.waitForDone(5000)
    assert snapshot(server) == before

    # The other pages of the app, after Packer touched a session.
    import os

    touched = next((server / "Sessions" / "CLIENT_A").glob("20*"))
    os.utime(touched, (1, 1))
    before = snapshot(server)
    browser = win.session_browser
    browser.refresh_sessions()
    win.today_page.refresh()
    win.open_find_order()
    qtbot.wait(1500)
    win._find_dialog.reject()
    win.session_manager.list_client_sessions("A")
    browser._set_status([touched.name], "archived")
    browser._set_comment([touched.name], "x")
    actions.handle_multi_session_stock_export([str(touched), str(touched)])
    win.threadpool.waitForDone(5000)
    qtbot.wait(500)

    monkeypatch.setattr("gui.components.ConfirmDialog.ask", lambda *a, **k: True)
    win.trial.close()
    win.threadpool.waitForDone(5000)
    QApplication.processEvents()
    assert not win.in_test
    assert win.analysis_results_df is None
    assert snapshot(server) == before
    assert not win.session_manager.read_only and not win.profile_manager.read_only


def test_unchanged_stock_gives_what_a_real_run_gives(win, qtbot, files):
    from shopify_tool import core

    load(win, qtbot, *files)
    run(win, qtbot)
    test_df = win.analysis_results_df.copy()
    ok, _path, real_df, _stats = core.run_full_analysis(
        str(files[1]), str(files[0]), None, "auto", "auto", win.active_profile_config,
        client_id="A", session_manager=win.session_manager, profile_manager=win.profile_manager,
    )
    assert ok
    columns = ["Order_Number", "SKU", "Quantity", "Stock", "Final_Stock", "Order_Fulfillment_Status"]
    assert test_df[columns].astype(str).values.tolist() == real_df[columns].astype(str).values.tolist()


def test_rows_changed_orders_and_unlisted_sku(win, qtbot, files):
    load(win, qtbot, *files)
    rows = {r["sku"]: r for r in win.trial.rows}
    assert rows["A-1"]["ordered"] == 5 and rows["A-1"]["stock"] == 3
    assert rows["Z-9"]["stock"] is None
    assert "Q-7" not in rows

    run(win, qtbot)
    assert ready(win) == {"#1001"}
    assert win.trial.changes == {}

    # Room for the other order too; the unlisted SKU left empty still blocks.
    win.trial.set_stock("A-1", "5")
    run(win, qtbot)
    assert ready(win) == {"#1001", "#1002"}
    assert win.trial.changes == {"#1002": True}

    # Less stock: the bigger order goes, the one that was Ready now waits.
    win.trial.set_stock("B-2", "0")
    win.trial.set_stock("A-1", "3")
    win.trial.set_stock("Z-9", "1")
    run(win, qtbot)
    assert win.trial.changes == {"#1001": False, "#1002": True, "#1003": True}
    assert win.results_bridge.trial["was"]["#1001"] == "ready"


def test_an_empty_or_bad_field_blocks_run_and_names_the_sku(win, qtbot, files):
    load(win, qtbot, *files)
    for text in ("", "-1", "1.5", "x"):
        win.trial.set_stock("A-1", text)
        assert not win.trial.can_run()
        assert "A-1" in win.setup_bridge.state["reason"]
    win.trial.back()
    assert win.trial.can_run()


def test_no_stock_file_needs_every_number(win, qtbot, files):
    load(win, qtbot, files[0])
    assert all(r["stock"] is None for r in win.trial.rows)
    assert not win.trial.can_run()
    win.trial.enough()
    run(win, qtbot)
    assert ready(win) == {"#1001", "#1002", "#1003"}
    assert win.results_bridge.trial["compare"] is False


def test_stock_memory_fills_the_table_and_stays_as_it_was(win, qtbot, files, server):
    def remember(config):
        config["inventory_memory"] = {"enabled": True, "skus": {"A-1": 9, "B-2": 9}, "names": {}}

    win.profile_manager.update_shopify_config("A", remember)
    before = snapshot(server)
    load(win, qtbot, files[0])
    assert win.trial.inputs.source == "memory"
    assert win.setup_bridge.state["column"] == "Stock memory"
    run(win, qtbot)
    assert ready(win) == {"#1001", "#1002"}
    assert snapshot(server) == before


def test_sets_and_lots(win, qtbot, tmp_path):
    def sets(config):
        config["set_decoders"] = {"SET-1": [{"sku": "A-1", "quantity": 2}]}

    win.profile_manager.update_shopify_config("A", sets)
    orders, stock = tmp_path / "o.csv", tmp_path / "s.csv"
    orders.write_text(
        "Name,Lineitem sku,Lineitem quantity,Lineitem name,Shipping Method\n#1,SET-1,3,Set,DHL\n",
        encoding="utf-8",
    )
    stock.write_text(
        "Артикул,Име,Наличност,Годност\nA-1,Cream,1,270101\nA-1,Cream,2,280101\n", encoding="utf-8"
    )
    load(win, qtbot, orders, stock)
    assert [(r["sku"], r["ordered"], r["stock"]) for r in win.trial.rows] == [("A-1", 6, 3)]
    win.trial.set_stock("A-1", "6")
    run(win, qtbot)
    assert ready(win) == {"#1"}


def test_closing_asks_only_after_a_number_was_typed(win, qtbot, files, monkeypatch):
    asked = []
    monkeypatch.setattr("gui.components.ConfirmDialog.ask", lambda *a, **k: asked.append(1) or False)
    load(win, qtbot, *files)
    run(win, qtbot)
    win.trial.close()
    assert not win.in_test and not asked

    load(win, qtbot, *files)
    win.trial.set_stock("A-1", "8")
    win.trial.close()
    assert win.in_test and len(asked) == 1
    win.command_bar.set_current_client("B")
    assert win.current_client_id == "A" and len(asked) == 2


def test_a_client_change_drops_a_run_under_way(win, qtbot, files):
    load(win, qtbot, *files)
    win.trial.run()
    win.on_client_changed("B")
    qtbot.waitUntil(lambda: win._loaded_client_id == "B", timeout=10000)
    win.threadpool.waitForDone(5000)
    QApplication.processEvents()
    assert not win.in_test
    assert win.analysis_results_df is None
    assert win.trial_banner.isHidden()


def _js(qtbot, view, script):
    out = []
    view.page().runJavaScript(script, 0, out.append)
    qtbot.waitUntil(lambda: bool(out), timeout=5000)
    return out[0]


def test_the_pages_draw_the_test(win, qtbot, files):
    load(win, qtbot, *files)
    qtbot.waitUntil(
        lambda: _js(qtbot, win.setup_view, "document.querySelectorAll('[data-sku]').length") == 3,
        timeout=10000,
    )
    # A number typed on the page reaches the test.
    _js(
        qtbot, win.setup_view,
        "(function () { var f = document.querySelector('[data-sku=\"A-1\"]');"
        " f.focus(); f.value = '5'; f.dispatchEvent(new Event('input', {bubbles: true})); return 1; })()",
    )
    qtbot.waitUntil(lambda: win.trial.typed == {"A-1": "5"}, timeout=5000)
    run(win, qtbot)
    qtbot.waitUntil(
        lambda: _js(qtbot, win.results_view, "document.querySelectorAll('#test-panel .test-row').length") == 3,
        timeout=10000,
    )
    for script, expected in (
        ("document.getElementById('export').disabled", True),
        ("document.getElementById('export').textContent", "Export is off in a test"),
        ("document.querySelector('[data-status=\\\"changed\\\"]').textContent", "Changed 1"),
        ("(document.querySelector('.cell.col-compared.was-blocked') || {}).textContent || ''", "was Blocked"),
    ):
        qtbot.waitUntil(lambda s=script, e=expected: _js(qtbot, win.results_view, s) == e, timeout=10000)
    assert win.trial_banner.counts.text() == "2 Ready, was 1"


def test_new_content_under_the_same_path_is_read_again(win, qtbot, files):
    load(win, qtbot, *files)
    files[1].write_text("Артикул,Име,Наличност\nA-1,Sun cream,9\n", encoding="utf-8")
    win.file_handler.load_file("stock", str(files[1]))
    qtbot.waitUntil(lambda: win.trial.inputs is not None and not win.trial.busy, timeout=15000)
    assert {r["sku"]: r["stock"] for r in win.trial.rows}["A-1"] == 9


def test_a_sku_a_rule_adds_once_orders_are_ready_has_a_field(win, qtbot, files):
    def rule(config):
        config["rules"] = [{
            "name": "gift", "match": "ALL",
            "conditions": [{"field": "Order_Fulfillment_Status", "operator": "equals", "value": "Fulfillable"}],
            "actions": [{"type": "ADD_PRODUCT", "sku": "GIFT", "quantity": 1}],
        }]

    win.profile_manager.update_shopify_config("A", rule)
    win.load_client_config("A")
    load(win, qtbot, files[0])
    assert "GIFT" in {r["sku"] for r in win.trial.rows}
    win.trial.enough()
    run(win, qtbot)
    assert ready(win) == {"#1001", "#1002", "#1003"}


def test_client_settings_says_why_it_is_off(win, qtbot, files, monkeypatch):
    load(win, qtbot, *files)
    said = []
    monkeypatch.setattr(win, "web_toast", lambda text: said.append(text) or True)
    win.sidebar.settings_button.click()
    assert said == ["That is off in a test. Close the test first."]


def test_saved_views_and_column_layout_are_not_written(win, qtbot, files, monkeypatch):
    load(win, qtbot, *files)
    writes = []
    for name in ("update_results_view", "modify_client_config", "save_client_config"):
        monkeypatch.setattr(win.profile_manager, name, lambda *a, _n=name, **k: writes.append(_n))
    win.results_bridge.saveView({"name": "mine", "search": "x"})
    win.results_bridge.deleteView("mine")
    win.results_bridge.setColumnOrder(["Order_Number"])
    win.results_bridge.setAutoHideEmpty(False)
    qtbot.wait(800)
    win.threadpool.waitForDone(5000)
    assert writes == []


def test_opening_a_found_order_asks_and_ends_the_test(win, qtbot, server, files, monkeypatch):
    path = str(next((server / "Sessions" / "CLIENT_A").glob("20*")))
    hit = SimpleNamespace(order="#1001", session=SimpleNamespace(client_id="A", path=path))
    load(win, qtbot, *files)
    win.trial.set_stock("A-1", "5")

    win.command_bar.find_button.click()
    assert win._find_dialog is not None
    win._find_dialog.reject()

    answers = [False, True]
    asked = []
    monkeypatch.setattr(
        "gui.components.ConfirmDialog.ask", lambda *a, **k: asked.append(k["title"]) or answers.pop(0)
    )
    win.open_found_order(hit)
    assert win.in_test and win.session_path is None

    win.open_found_order(hit)
    qtbot.waitUntil(lambda: win._session_job is None and str(win.session_path) == path, timeout=10000)
    assert not win.in_test
    assert asked == ["Close this test?"] * 2


def test_a_test_counts_shipped_lines_until_switched_off_and_keeps_typed_numbers(
    win, qtbot, tmp_path, files
):
    orders = tmp_path / "shipped.csv"
    orders.write_text(
        "Name,Lineitem sku,Lineitem quantity,Lineitem name,Shipping Method,Shipping Country,"
        "Lineitem fulfillment status\n"
        "#1001,A-1,1,Sun cream,DHL,BG,fulfilled\n#1002,B-2,1,Clay mask,DHL,BG,pending\n",
        encoding="utf-8",
    )
    load(win, qtbot, orders, files[1])
    assert win.include_shipped is True
    run(win, qtbot)
    assert set(win.analysis_results_df["Order_Number"]) == {"#1001", "#1002"}
    win.trial.set_stock("B-2", "7")

    win.setup_bridge.setIncludeShipped(False)
    qtbot.waitUntil(lambda: win.trial.inputs is not None and not win.trial.busy, timeout=15000)

    assert win.trial.typed == {"B-2": "7"}
    run(win, qtbot)
    assert set(win.analysis_results_df["Order_Number"]) == {"#1002"}
