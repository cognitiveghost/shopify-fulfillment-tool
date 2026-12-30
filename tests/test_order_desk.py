"""Results -> the shop's window with the order panel beside it, in the real app.

Every address is on the reserved .invalid domain or never loaded.
"""

import pandas as pd
import pytest
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QLabel
from test_results_bridge import _eval, _until_js

from gui import order_desk, site_browser
from gui import order_panel as panel_widget
from shopify_tool import client_sites, order_panel, shops
from shopify_tool.shipments import upsert_shipments

SHOPS = [
    {"name": "Bulgaria", "type": "shopify", "address": "https://admin.shopify.com/store/bg", "counts": []},
    {"name": "Romania", "type": "woocommerce", "address": "https://ro.invalid", "counts": []},
]


def _frame():
    base = {"Order_Fulfillment_Status": "Fulfillable", "Shipping_Provider": "Speedy",
            "Customer": "D. M.", "Destination_Country": "BG", "Created_At": "2026-09-11 06:00:00 +0000",
            "Internal_Tags": "[]", "Has_SKU": True, "Stock_Alert": "", "Final_Stock": 5, "System_note": ""}
    return pd.DataFrame(
        [
            {**base, "Order_Number": n, "SKU": s, "Product_Name": "Thing", "Quantity": q}
            for n, s, q in (("#1", "A", 3), ("#1", "B", 2), ("#2", "A", 1), ("#3", "C", 1))
        ]
    )


@pytest.fixture
def env(qapp, qtbot, monkeypatch, tmp_path):
    """(window, session folder, opened addresses) with one shop saved."""
    from gui.main_window_pyside import MainWindow

    loaded = []
    monkeypatch.setattr(panel_widget, "_ARM_S", 0)
    monkeypatch.setattr(client_sites, "DEFAULT_URLS", {"shopify": "https://shop.invalid/"})
    monkeypatch.setattr(site_browser, "storage_root", lambda: tmp_path / "local")
    real_open = site_browser.SiteBrowserWindow.open_url

    def open_url(self, key, url):
        loaded.append((key, url))
        real_open(self, key, "https://page.invalid/")

    monkeypatch.setattr(site_browser.SiteBrowserWindow, "open_url", open_url)

    window = MainWindow()
    monkeypatch.setattr(window, "save_session_state", lambda: None)
    pm = window.profile_manager
    client = "DESK"
    if not pm.client_exists(client):
        pm.create_client_profile(client, "Desk")
    pm.modify_client_config(client, lambda c: {**c, "shops": SHOPS[:1]})
    window.current_client_id = client
    window.active_profile_config = pm.load_client_config(client)
    session = tmp_path / "2026-09-11_1"
    (session / "input").mkdir(parents=True)
    (session / "input" / "orders_export.csv").write_text(
        "Name,Id,Lineitem sku,_source_file\n#1,601,A,bg.csv\n#2,602,A,ro.csv\n#3,,C,bg.csv\n"
    )
    upsert_shipments(session, [{"order_number": "1", "courier": "Speedy", "tracking": "612"}])
    window.session_path = str(session)
    window.analysis_results_df = _frame()
    window._update_all_views()
    yield window, session, loaded
    window.ui_manager.close_site_browser()
    window.session_path = None
    window.close()
    QApplication.processEvents()
    site_browser.close_profiles()


def _open(window, number="#1", walk=("#1", "#2", "#3"), tracking=""):
    window.order_desk._open(number, list(walk), tracking)
    return window.order_desk.panel


def test_an_order_opens_in_its_shop_with_the_panel(env):
    window, _session, loaded = env
    panel = _open(window)
    assert loaded == [(SHOPS[0]["address"], "https://admin.shopify.com/store/bg/orders/601")]
    assert panel.number_label.text() == "#1"
    assert panel.position_label.text() == "1 of 3"
    assert panel.check_button.text() == "Checked, next"
    panel.copy_all()
    assert QGuiApplication.clipboard().text() == "A\t3\nB\t2"


def test_checked_next_ticks_and_moves_to_the_next_unticked(env):
    window, session, loaded = env
    panel = _open(window)
    order_panel.set_checked(session, "#2", [{"SKU": "A", "Quantity": 1}], True)  # another PC
    window.results_bridge.restamp()
    panel.check_button.click()
    assert order_panel.read_checked(session)["1"]
    assert panel.number_label.text() == "#3"
    assert panel.checked_label.text() == "2 checked"
    assert "search" in panel.note_label.text()  # #3 has no Id
    assert loaded[-1][1].endswith("/orders?query=%233")
    panel.check_button.click()  # the last one: ticks and stays
    assert panel.number_label.text() == "#3"
    assert panel.check_button.text() == "Checked. Untick"
    panel.check_button.click()
    assert "3" not in order_panel.read_checked(session)
    assert panel.check_button.text() == "Checked, next"


def test_previous_and_next_skip_an_order_that_left(env):
    window, _session, _loaded = env
    panel = _open(window)
    df = window.analysis_results_df
    window.analysis_results_df = df[df["Order_Number"] != "#2"]
    window._update_all_views()
    panel.next_button.click()
    assert panel.number_label.text() == "#3"
    panel.previous_button.click()
    assert panel.number_label.text() == "#1"
    window.analysis_results_df = df[df["Order_Number"] != "#1"]
    window._update_all_views()
    assert "no longer" in panel.note_label.text()
    assert not panel.check_button.isEnabled()


def test_a_tick_that_cant_be_saved_says_so_and_stays(env, monkeypatch):
    window, _session, _loaded = env
    panel = _open(window)
    said = []
    monkeypatch.setattr(order_desk, "show_error", lambda *a: said.append(a[1]))

    def fail(*_args):
        raise OSError("share gone")

    monkeypatch.setattr(order_panel, "set_checked", fail)
    panel.check_button.click()
    assert said == ["The tick wasn't saved"]
    assert panel.number_label.text() == "#1"


def test_with_several_shops_the_shop_is_asked_once_per_file(env, monkeypatch):
    window, session, loaded = env
    pm = window.profile_manager
    pm.modify_client_config("DESK", lambda c: {**c, "shops": SHOPS})
    asked = []

    def choose(shops):
        asked.append(1)
        return shops[len(asked) - 1]

    monkeypatch.setattr(window.order_desk, "choose_shop", choose)
    panel = _open(window)
    panel.next_button.click()  # another file: asked again
    panel.previous_button.click()
    assert len(asked) == 2
    assert order_panel.read_shop_choices(session) == {
        "bg.csv": SHOPS[0]["address"], "ro.csv": SHOPS[1]["address"]}
    assert panel.shop_button.text() == "Bulgaria"
    monkeypatch.setattr(window.order_desk, "choose_shop", lambda shops: shops[1])
    panel.shop_button.click()
    assert loaded[-1][0] == SHOPS[1]["address"]


def test_no_choice_or_no_shop_opens_no_page(env, monkeypatch):
    window, _session, loaded = env
    pm = window.profile_manager
    pm.modify_client_config("DESK", lambda c: {**c, "shops": SHOPS})
    monkeypatch.setattr(window.order_desk, "choose_shop", lambda shops: None)
    panel = _open(window)
    assert "Choose the shop" in panel.note_label.text()
    pm.modify_client_config("DESK", lambda c: {**c, "shops": []})
    _open(window)
    assert "Shops" in panel.note_label.text()
    assert loaded == []


def test_a_tracking_number_opens_the_couriers_page(env):
    window, _session, loaded = env
    panel = _open(window, tracking="612")
    assert loaded == [("dpd", "https://www.speedy.bg/en/track-shipment?shipmentNumber=612")]
    assert panel.number_label.text() == "#1"
    panel.courierRequested.emit("unknown")
    assert len(loaded) == 1


def test_another_session_or_the_menu_hides_the_panel(env):
    window, _session, _loaded = env
    panel = _open(window)
    window.ui_manager._open_client_sites()
    assert panel.isHidden()
    panel = _open(window)
    browser = window.ui_manager._site_browser
    assert browser.panel_button.isHidden()
    panel.hide_button.click()
    assert panel.maximumWidth() == 0
    assert not browser.panel_button.isHidden()
    browser.panel_button.click()
    assert panel.maximumWidth() == 340
    assert browser.panel_button.isHidden()
    panel.hide_button.click()
    window.session_path = None
    window._update_all_views()
    assert panel.isHidden() and browser.panel_button.isHidden()


def test_results_shows_the_button_the_parcel_and_the_tick(env, qtbot):
    window, session, _loaded = env
    view = window.results_view
    window.main_tabs.setCurrentIndex(1)
    window.resize(1600, 900)
    window.show()
    order_panel.set_checked(session, "#2", [{"SKU": "A", "Quantity": 1}], True)
    window.results_bridge.restamp()
    _until_js(qtbot, view, "document.querySelector('.row[data-order=\"#2\"] .order-tick') !== null")
    _eval(qtbot, view, "document.querySelector('.row[data-order=\"#1\"]').click(); true")
    _until_js(qtbot, view, "document.getElementById('pane-open-shop') !== null")
    assert _eval(qtbot, view, "document.querySelector('.track-link').textContent") == "612"
    asked = []
    window.results_bridge.openShopRequested.connect(lambda n, w: asked.append((n, list(w))))
    _eval(qtbot, view, "document.getElementById('pane-open-shop').click(); true")
    qtbot.waitUntil(lambda: bool(asked))
    assert asked[0] == ("#1", ["#1", "#2", "#3"])
    _eval(qtbot, view, "document.querySelector('.row[data-order=\"#3\"]').dispatchEvent("
                       "new MouseEvent('contextmenu', {bubbles: true, cancelable: true})); true")
    _eval(qtbot, view, "document.querySelector('#row-menu .menu-item').click(); true")
    qtbot.waitUntil(lambda: len(asked) == 2)
    assert asked[1][0] == "#3"


def test_a_second_quick_click_ticks_nothing(env, monkeypatch):
    window, session, _loaded = env
    panel = _open(window)
    panel._shown_at = 0
    monkeypatch.setattr(panel_widget, "_ARM_S", 60)
    panel.check_button.click()
    panel.check_button.click()
    assert list(order_panel.read_checked(session)) == ["1"]


def test_ticks_and_settings_that_cant_be_read_are_not_taken_for_none(env, monkeypatch):
    window, session, _loaded = env
    panel = _open(window)
    panel.check_button.click()
    (session / order_panel.CHECKED_FILE).write_text("{broken")
    said = []
    monkeypatch.setattr(order_desk, "show_error", lambda *a: said.append(a[2]))
    monkeypatch.setattr(window.profile_manager, "load_client_config", lambda _c: None)
    panel.previous_button.click()
    assert panel.number_label.text() == "#1"
    assert panel.check_button.text() == "Checked. Untick"  # as last read
    assert "Couldn't read" in panel.note_label.text()
    panel.check_button.click()
    assert said == ["checked_orders.json in the session folder is damaged."]
    window.order_desk._configs.clear()
    _open(window)
    assert "settings" in panel.note_label.text()


def test_an_orders_file_that_cant_be_read_asks_nothing(env, monkeypatch):
    window, session, loaded = env
    window.profile_manager.modify_client_config("DESK", lambda c: {**c, "shops": SHOPS})
    (session / "input" / "orders_export.csv").unlink()
    monkeypatch.setattr(window.order_desk, "choose_shop", lambda shops: pytest.fail("asked"))
    panel = _open(window)
    assert "orders file" in panel.note_label.text()
    assert loaded == []
    assert not (session / order_panel.SHOPS_FILE).exists()


class FakeReader:
    """Keeps what was asked; the test answers."""

    def __init__(self):
        self.asked, self.cancelled = [], 0

    def read_order(self, profile_key, shop, order_id, number, done):
        self.asked.append((shop["address"], order_id, number, done))

    def cancel(self, profile_key=None):
        self.cancelled += 1


def _shop_order(*lines):
    return shops.Outcome(
        order={
            "status": None,
            "cancelled": False,
            "lines": [{"sku": s, "name": s, "current": q, "left": q} for s, q in lines],
        }
    )


def _comparing(window):
    window.order_desk._reader = FakeReader()
    panel = _open(window)
    panel.compare_button.click()
    return panel, window.order_desk._reader


def _box(panel):
    return " | ".join(label.text() for label in panel.compare_box.findChildren(QLabel))


def test_compare_reads_the_one_order_on_a_press(env):
    window, session, _loaded = env
    window.order_desk._reader = FakeReader()
    _open(window)
    assert window.order_desk._reader.asked == []  # nothing until the press
    panel, reader = _comparing(window)
    assert [a[:3] for a in reader.asked] == [(SHOPS[0]["address"], "601", "#1")]
    assert not panel.compare_button.isEnabled()
    panel.compare_button.click()
    assert len(reader.asked) == 1
    reader.asked[0][3](_shop_order(("A", 4), ("B", 2)))
    assert panel.compare_button.isEnabled()
    assert _box(panel) == "1 difference | A | Shop 4, ours 3"
    assert order_panel.read_checked(session) == {}  # never ticks


def test_a_result_goes_with_its_order(env):
    window, _session, _loaded = env
    panel, reader = _comparing(window)
    reader.asked[0][3](_shop_order(("A", 3), ("B", 2)))
    assert _box(panel) == "Same items"
    panel.next_button.click()
    panel.previous_button.click()
    assert not panel.compare_box is not None
    assert len(reader.asked) == 1  # stepping reads nothing


def test_an_answer_for_another_order_is_dropped(env):
    window, _session, _loaded = env
    panel, reader = _comparing(window)
    panel.next_button.click()
    assert reader.cancelled == 1
    reader.asked[0][3](_shop_order(("A", 3), ("B", 2)))
    assert not panel.compare_box is not None
    assert panel.compare_button.isEnabled()


def test_a_changed_order_drops_its_result(env):
    window, _session, _loaded = env
    panel, reader = _comparing(window)
    reader.asked[0][3](_shop_order(("A", 3), ("B", 2)))
    df = window.analysis_results_df.copy()
    df.loc[0, "Quantity"] = 9
    window.analysis_results_df = df
    window._update_all_views()
    assert not panel.compare_box is not None


@pytest.mark.parametrize(
    ("error", "says"),
    [(shops.SIGN_IN, "Sign in"), (shops.NO_PAGE, "Couldn't read"), ("not_found", "didn't find")],
)
def test_a_failed_read_says_why_and_never_same(env, error, says):
    window, _session, _loaded = env
    panel, reader = _comparing(window)
    reader.asked[0][3](shops.Outcome(error=error))
    assert says in _box(panel)


def test_no_compare_without_an_id(env):
    window, _session, _loaded = env
    panel = _open(window, "#3")
    assert panel.compare_button is None


def test_sets_come_from_the_clients_set_list(env):
    window, _session, _loaded = env
    window.profile_manager.save_set_decoders(
        "DESK", {"SET-1": [{"sku": "A", "quantity": 3}, {"sku": "B", "quantity": 2}]}
    )
    panel, reader = _comparing(window)
    reader.asked[0][3](_shop_order(("SET-1", 1)))
    window.profile_manager.save_set_decoders("DESK", {})
    assert _box(panel) == "Same items"


def test_a_cancelled_read_frees_the_button(env):
    window, _session, _loaded = env
    panel, reader = _comparing(window)
    reader.asked[0][3](shops.Outcome(error=shops.CANCELLED))
    assert panel.compare_button.isEnabled()
    assert panel.compare_box is None
