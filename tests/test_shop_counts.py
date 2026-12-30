"""Reading shop pages, the card on Today and the Shops window, on fake pages.

setHtml stands in for the network: the page keeps the address it was asked for,
so the same checks run as on a real one. Every address is on a reserved domain.
"""

import json
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import shiboken6
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication
from test_results_bridge import _eval, _until_js

from gui import shop_reader, site_browser
from gui.shop_counts import ShopCounts
from gui.shops_dialog import ShopsWindow
from gui.today_page import TodayPage
from shopify_tool import client_sites, shops
from shopify_tool.session_manager import SessionManager

FILTERS = {"fulfillment": "unfulfilled", "payment": "any", "days": 30}
SHOPIFY = {"name": "Main store", "type": "shopify", "address": "https://admin.shopify.com/store/demo",
           "counts": [{"name": "To ship", "filters": FILTERS},
                      {"name": "Part", "filters": {**FILTERS, "fulfillment": "partial"}}]}
WOO = {"name": "herbs.invalid", "type": "woocommerce", "address": "https://herbs.invalid",
       "counts": [{"name": "To ship", "filters": {"statuses": ["wc-processing"]}}]}
ORDERS = """<ul class="subsubsub">
<li class="all"><a href="#">All <span class="count">(12)</span></a></li>
<li class="wc-processing"><a href="#">Processing <span class="count">(9)</span></a></li>
<li class="wc-completed"><a href="#">Shipped <span class="count">(3)</span></a></li></ul>"""
LOGIN = '<form id="loginform"></form>'


@pytest.fixture(autouse=True)
def fake_web(qapp, monkeypatch, tmp_path):
    """What each shop answers: "orders", "login" or "other"."""
    answers = {"shopify": "orders", "woocommerce": "orders"}
    loads = []

    def load(reader, job):
        url = job.urls[0]
        loads.append(url)
        kind = job.shop["type"]
        if answers[kind] == "login":
            url = url if kind == "woocommerce" else "https://accounts.shopify.com/lookup"
            html = LOGIN
        elif answers[kind] == "other":
            html = "<p>Something else</p>"
        elif kind == "shopify":
            html = json.dumps({"count": 2 if "partial" in url else 14})
        else:
            html = ORDERS
        reader._page.setHtml(html, QUrl(url))

    monkeypatch.setattr(shop_reader.ShopReader, "_load", load)
    monkeypatch.setattr(shop_reader, "TIMEOUT_MS", 3000)
    monkeypatch.setattr(site_browser, "storage_root", lambda: tmp_path / "local")
    monkeypatch.setattr(ShopCounts, "USE_ASYNC", False)
    monkeypatch.setattr(TodayPage, "USE_ASYNC", False)
    answers["loads"] = loads
    yield answers
    QApplication.processEvents()
    site_browser.close_profiles()


@pytest.fixture
def pm(profile_manager):
    profile_manager.create_client_profile("M", "M Cosmetics")
    profile_manager.modify_client_config("M", lambda c: shops.with_shops(c, [SHOPIFY, WOO]))
    return profile_manager


def _client_dir(pm):
    return pm.clients_dir / "CLIENT_M"


def _counts(pm):
    counts = ShopCounts(pm)
    counts.reader = shop_reader.ShopReader(timeout_ms=2000, settle_ms=20)
    return counts


def _read(qtbot, counts):
    counts.read_now()
    qtbot.waitUntil(lambda: not counts.view(datetime.now().astimezone())["busy"], timeout=20000)
    return counts.view(datetime.now().astimezone())


def _cells(view):
    """Each shop's counts, without their names."""
    return {
        row["name"]: [
            {k: v for k, v in c.items() if k not in ("name", "stale", "at", "when")}
            for c in row["counts"]
        ]
        for row in view["rows"]
    }


def test_read_now_reads_and_saves_for_every_pc(qtbot, pm):
    view = _read(qtbot, _counts(pm))
    assert [[c["name"] for c in row["counts"]] for row in view["rows"]] == [["To ship", "Part"], ["To ship"]]
    assert [(row["client"], row["name"]) for row in view["rows"]] == [("M", "Main store"), ("M", "herbs.invalid")]
    cells = _cells(view)
    assert [c["value"] for c in cells["Main store"]] == [14, 2]
    assert cells["herbs.invalid"] == [{"value": 9}]
    assert [row["when"] for row in view["rows"]] == ["", ""]
    assert view["header"].startswith("read today")
    assert sorted(v["value"] for v in shops.load_counts(_client_dir(pm), datetime.now().astimezone()).values()) == [2, 9, 14]


def test_fresh_numbers_are_not_read_again(qtbot, pm, fake_web):
    _read(qtbot, _counts(pm))
    fake_web["loads"].clear()
    second = _counts(pm)
    assert _cells(_read(qtbot, second))["herbs.invalid"][0]["value"] == 9
    assert not fake_web["loads"]


def test_loading_the_card_asks_no_shop(qtbot, pm, fake_web):
    counts = _counts(pm)
    counts.reload()
    assert _cells(counts.view(datetime.now().astimezone()))["herbs.invalid"][0] == {"reading": "Not read yet"}
    assert not fake_web["loads"]


def test_read_now_asks_again_after_a_few_minutes_or_a_failure(qtbot, pm, fake_web):
    fake_web["woocommerce"] = "login"
    counts = _counts(pm)
    _read(qtbot, counts)
    fake_web.update(woocommerce="orders")
    fake_web["loads"].clear()
    assert _cells(_read(qtbot, counts))["herbs.invalid"][0]["value"] == 9  # the failed one only
    assert len(fake_web["loads"]) == 1

    told = []
    counts.nothing_due.connect(lambda: told.append(True))
    _read(qtbot, counts)
    assert told and len(fake_web["loads"]) == 1

    six = datetime.now().astimezone() - timedelta(minutes=6)
    for entry in counts._clients["M"]["saved"].values():
        entry["at"] = six.isoformat(timespec="seconds")
    (_client_dir(pm) / shops.COUNTS_FILE).unlink()
    _read(qtbot, counts)
    assert len(fake_web["loads"]) == 4


def test_a_failed_read_shows_no_number_and_writes_nothing(qtbot, pm, fake_web):
    hours_ago = datetime.now().astimezone() - timedelta(hours=2)
    key = shops.fingerprint(shops.saved_shops({"shops": [WOO]})[0], WOO["counts"][0]["filters"])
    shops.save_counts(_client_dir(pm), {key: {"value": 4, "at": hours_ago.isoformat(), "pc": "PC-2"}}, hours_ago)
    before = (_client_dir(pm) / shops.COUNTS_FILE).read_text(encoding="utf-8")
    fake_web.update(shopify="other", woocommerce="login")

    view = _read(qtbot, _counts(pm))
    herbs, main = _cells(view)["herbs.invalid"][0], _cells(view)["Main store"][0]
    assert herbs["error"] == "Sign in needed."
    assert herbs["last"].startswith("Last read: 4,")
    assert "value" not in herbs and "value" not in main
    assert main["error"] == "The page didn't show a number."
    assert [r["sign_in"] for r in view["rows"]] == [False, True]
    assert (_client_dir(pm) / shops.COUNTS_FILE).read_text(encoding="utf-8") == before


def test_a_woocommerce_shop_tries_the_older_order_screen(qtbot, pm, fake_web):
    fake_web["woocommerce"] = "other"
    _read(qtbot, _counts(pm))
    woo = [u for u in fake_web["loads"] if "herbs" in u]
    assert [u.rsplit("/", 1)[1].split(".")[0] for u in woo] == ["admin", "edit"]


def test_signing_out_destroys_the_reading_page_before_its_profile(qtbot, pm):
    reader = shop_reader.ShopReader()
    key = client_sites.profile_key("M", pm.load_client_config("M"))
    done = []
    reader.read(key, shops.saved_shops({"shops": [WOO]})[0], None, done.append)
    qtbot.waitUntil(lambda: reader._page is not None, timeout=5000)
    site_browser.forget_sign_ins(key)
    assert reader._page is None and not reader.busy()
    assert [o.error for o in done] == [shops.CANCELLED]


def test_the_card_is_on_today_and_opens_the_sign_in(qtbot, pm, fake_web):
    fake_web["woocommerce"] = "login"
    page = TodayPage(pm, SessionManager(pm))
    qtbot.addWidget(page)
    page.resize(1100, 800)
    page.show()
    asked = []
    page.shopSignInRequested.connect(lambda *a: asked.append(a))
    page.refresh()
    _until_js(qtbot, page.view, "document.querySelector('#rows').textContent.includes('Not read yet')")
    assert not fake_web["loads"]  # opening Today asks no shop
    _until_js(qtbot, page.view, "document.querySelector('#shops-read').click() === undefined")
    _until_js(qtbot, page.view, "!!document.querySelector('button[data-shop]')")
    _until_js(qtbot, page.view, "document.querySelector('#rows').textContent.includes('14')")
    _until_js(qtbot, page.view, "document.querySelector('button[data-shop]').click() === undefined")
    qtbot.waitUntil(lambda: bool(asked), timeout=5000)
    assert asked[0] == ("M", "https://herbs.invalid/wp-admin/admin.php?page=wc-orders")
    page.stop()


def test_no_shops_no_card(qtbot, profile_manager):
    profile_manager.create_client_profile("Z", "Z")
    counts = _counts(profile_manager)
    counts.reload()
    assert counts.view(datetime.now().astimezone()) == {}


def _window(qtbot, pm):
    reader = shop_reader.ShopReader(timeout_ms=2000, settle_ms=20)
    window = ShopsWindow(None, pm, "M", reader)
    qtbot.addWidget(window)
    return window


def _shop(window):
    return window.state()["shop"]


def _tested(qtbot, window):
    window.test_read()
    qtbot.waitUntil(lambda: not _shop(window)["reading"], timeout=10000)
    return _shop(window)


def _count_id(window, index=0):
    return _shop(window)["counts"][index]["id"]


def _chip(window, count, key):
    return next(c for c in _shop(window)["counts"][count]["chips"] if c["key"] == key)


def test_test_read_puts_each_number_beside_its_count(qtbot, pm):
    window = _window(qtbot, pm)
    main = _tested(qtbot, window)
    assert [c["number"] for c in main["counts"]] == ["14", "2"]
    assert main["note"] == "read just now"
    window.apply("select", [1])
    assert [c["number"] for c in _tested(qtbot, window)["counts"]] == ["9"]
    options = {o["value"]: o["label"] for o in _chip(window, 0, "statuses")["options"]}
    assert options["wc-completed"] == "Shipped"  # the shop's own word
    assert _chip(window, 0, "statuses")["value"] == "Processing"


def test_test_read_offers_the_sign_in(qtbot, pm, fake_web):
    fake_web["shopify"] = "login"
    window = _window(qtbot, pm)
    main = _tested(qtbot, window)
    assert main["sign_in"] and main["error"] == "Couldn't read. Sign in needed."
    asked = []
    window.signInRequested.connect(lambda *a: asked.append(a))
    window.sign_in()
    assert asked == [("M", "https://admin.shopify.com/")]


def test_choosing_fulfilled_counts_archived_orders_from_the_last_week(qtbot, pm):
    window = _window(qtbot, pm)
    window.apply("set_filter", [_count_id(window), "days", "0"])
    window.apply("set_filter", [_count_id(window), "fulfillment", "shipped"])
    shown = [c["value"] for c in _shop(window)["counts"][0]["chips"]]
    assert shown == ["Fulfilled", "All", "Last 7 days", "With archived"]
    window.apply("set_filter", [_count_id(window), "days", "0"])  # any date again, if asked for
    assert _chip(window, 0, "days")["value"] == "Any date"
    window.apply("set_filter", [_count_id(window), "days", "14"])
    assert _chip(window, 0, "days")["value"] == "Last 14 days"
    assert _chip(window, 0, "days")["custom"] == "14"
    window.apply("set_filter", [_count_id(window), "days", "900"])  # not offered: ignored
    window.save()
    stored = shops.saved_shops(pm.load_client_config("M"))[0]["counts"][0]["filters"]
    assert stored == {"fulfillment": "shipped", "payment": "any", "days": 14, "status": "any"}


def test_saving_writes_the_setup(qtbot, pm):
    window = _window(qtbot, pm)
    window.apply("add_shop", [])
    window.apply("set_name", [_shop(window)["id"], "Second"])
    window.apply("set_address", [_shop(window)["id"], "second.myshopify.com"])
    window.save()  # its one count has no name yet
    assert window.state()["error"] == "Give every count a name."
    window.apply("set_count_name", [_count_id(window), "Waiting"])
    saved = []
    window.saved.connect(lambda: saved.append(1))
    window.save()
    stored = shops.saved_shops(pm.load_client_config("M"))
    assert saved and [s["name"] for s in stored] == ["Main store", "herbs.invalid", "Second"]
    assert stored[2]["address"] == "https://admin.shopify.com/store/second"
    assert not window.state()["error"]


def test_a_removed_shop_is_gone_after_save(qtbot, pm):
    window = _window(qtbot, pm)
    window.apply("remove_shop", [])
    window.apply("remove_shop", [])
    assert window.state()["shop"] is None
    window.save()
    assert shops.saved_shops(pm.load_client_config("M")) == []


def test_what_stops_a_save(qtbot, pm):
    window = _window(qtbot, pm)
    window.apply("select", [1])
    window.apply("set_name", [_shop(window)["id"], "main store"])
    window.save()
    assert window.state()["error"] == "Two shops have the same name."
    window.apply("select", [0])
    window.apply("set_address", [_shop(window)["id"], "nonsense.example"])
    window.apply("select", [1])
    window.save()
    assert "admin.shopify.com" in window.state()["error"]
    assert window.state()["current"] == 0  # the shop with the problem is shown
    window.apply("set_type", ["woocommerce"])  # the counts keep their names, not their filters
    assert [c["name"] for c in _shop(window)["counts"]] == ["To ship", "Part"]
    assert window.draft().problem() == "Tick at least one status in every count."
    window.apply("toggle_status", [_count_id(window, 0), "wc-processing"])
    window.apply("toggle_status", [_count_id(window, 1), "wc-on-hold"])
    assert window.draft().problem() == ""


def test_a_cancelled_read_leaves_nothing_waiting(qtbot, pm):
    counts = _counts(pm)
    counts.read_now()
    assert counts.view(datetime.now().astimezone())["busy"]
    counts.reader.cancel(client_sites.profile_key("M", pm.load_client_config("M")))
    assert not counts.view(datetime.now().astimezone())["busy"]


def test_a_refused_order_screen_still_tries_the_older_one(qtbot, pm, fake_web, monkeypatch):
    original = shop_reader.ShopReader._load

    def load(reader, job):
        if job.shop["type"] == "woocommerce" and "wc-orders" in job.urls[0]:
            reader._on_loaded(job, False)
        else:
            original(reader, job)

    monkeypatch.setattr(shop_reader.ShopReader, "_load", load)
    assert _cells(_read(qtbot, _counts(pm)))["herbs.invalid"][0]["value"] == 9


def test_a_client_that_cannot_be_read_stays_on_the_card(qtbot, pm):
    counts = _counts(pm)
    _read(qtbot, counts)
    (_client_dir(pm) / "client_config.json").write_text("{", encoding="utf-8")
    assert _cells(_read(qtbot, counts))["herbs.invalid"][0]["value"] == 9


def test_another_pcs_save_is_not_written_over(qtbot, pm):
    window = _window(qtbot, pm)
    pm.modify_client_config("M", lambda c: shops.with_shops(c, [SHOPIFY]))
    window.save()
    assert window.state()["error"].startswith("Another PC changed these shops.")
    assert len(shops.saved_shops(pm.load_client_config("M"))) == 1


def test_editing_during_a_test_read_drops_its_answer(qtbot, pm):
    window = _window(qtbot, pm)
    window.apply("select", [1])
    window.test_read()
    window.apply("set_type", ["shopify"])
    assert not _shop(window)["reading"] and not _shop(window)["note"]
    qtbot.waitUntil(lambda: not window.reader.busy(), timeout=10000)
    assert not _shop(window)["note"] and not _shop(window)["error"]


def test_statuses_with_no_orders_stay_choices(qtbot, pm):
    window = _window(qtbot, pm)
    window.apply("select", [1])
    _tested(qtbot, window)
    assert "wc-on-hold" in [o["value"] for o in _chip(window, 0, "statuses")["options"]]


def test_the_page_draws_the_shops_and_its_menus_change_them(qtbot, pm):
    window = _window(qtbot, pm)
    window.show()
    view = window.view
    first = _count_id(window)
    _until_js(qtbot, view, "document.documentElement.dataset.bridge === 'ready'")
    _until_js(qtbot, view, "document.querySelectorAll('.shop-item').length === 2")
    _until_js(qtbot, view, "document.getElementById('name').value === 'Main store'")
    view.page().runJavaScript(f"document.getElementById('chip-{first}-fulfillment').click()")
    _until_js(qtbot, view, "document.querySelectorAll('.menu .menu-item').length === 5")
    view.page().runJavaScript(f"document.getElementById('opt-{first}-fulfillment-shipped').click()")
    _until_js(qtbot, view, f"document.getElementById('chip-{first}-status').textContent.includes('With archived')")
    _until_js(qtbot, view, f"!document.querySelector('.menu') && document.activeElement.id === 'chip-{first}-fulfillment'")
    assert window.draft().counts[0]["filters"]["fulfillment"] == "shipped"
    view.page().runJavaScript("document.getElementById('test').click()")
    _until_js(qtbot, view, "document.querySelector('.number').textContent === '14'")


@pytest.mark.parametrize(
    ("ends_on", "reason"),
    [("https://accounts.shopify.com/lookup?rid=1", shops.SIGN_IN), (None, shops.NO_PAGE)],
)
def test_a_page_that_never_finishes_loading(qtbot, pm, monkeypatch, ends_on, reason):
    def load(reader, job):
        if ends_on:
            reader._page.setUrl(QUrl(ends_on))
        reader._on_loaded(job, False)

    monkeypatch.setattr(shop_reader.ShopReader, "_load", load)
    reader = shop_reader.ShopReader(timeout_ms=200)
    shop = shops.saved_shops({"shops": [SHOPIFY]})[0]
    done = []
    reader.read(client_sites.profile_key("M", pm.load_client_config("M")), shop, FILTERS, done.append)
    qtbot.waitUntil(lambda: bool(done), timeout=5000)
    assert done[0].error == reason


def test_a_passkey_request_is_refused_in_words(qtbot, pm, monkeypatch):
    """A real request from a real page: it must end, once, and say why."""
    monkeypatch.setattr(site_browser.sys, "platform", "linux")
    said = []
    page = site_browser.SitePage(site_browser.profile_for("passkey-test"), None, said.append)
    page.setHtml(
        "<script>window.out='';navigator.credentials.get({publicKey:{challenge:new Uint8Array(32),"
        "timeout:60000}}).then(()=>out='ok',e=>out=e.name)</script>",
        QUrl("https://accounts.shop.invalid/"),
    )

    def ended():
        box = []
        page.runJavaScript("window.out", 0, box.append)
        qtbot.waitUntil(lambda: bool(box), timeout=5000)
        return box[0] == "NotAllowedError"

    qtbot.waitUntil(ended, timeout=20000)
    assert said == ["Passkeys don't work in this window. Sign in with your password."]
    shiboken6.delete(page)


def _passkey_request(state):
    class Signal:
        def connect(self, slot):
            self.slot = slot

    class Request:
        stateChanged = Signal()
        cancelled = 0

        def state(self):
            return state

        def cancel(self):
            self.cancelled += 1

    return Request()


def test_on_windows_a_passkey_request_is_left_to_windows(qtbot, pm, monkeypatch):
    states = site_browser.QWebEngineWebAuthUxRequest.WebAuthUxState
    said = []
    page = site_browser.SitePage(site_browser.profile_for("passkey-test"), None, said.append)
    monkeypatch.setattr(site_browser.sys, "platform", "win32")
    request = _passkey_request(states.Discovery)
    page._decline_passkey(request)
    assert not request.cancelled and said[0].startswith("Proton Pass passkeys")
    request.stateChanged.slot(states.CollectPin)  # a screen this app hasn't got
    assert request.cancelled == 1
    shiboken6.delete(page)


def test_a_hidden_read_never_asks_for_a_passkey(qtbot, pm, monkeypatch):
    ask = (
        "<script>navigator.credentials.get({publicKey:{challenge:new Uint8Array(32)}})"
        ".then(()=>document.title='ok',e=>document.title=e.message)</script>"
    )
    seen = []

    def load(reader, job):
        reader._page.titleChanged.connect(seen.append)
        reader._page.setHtml(ask, QUrl("https://accounts.shop.invalid/"))

    monkeypatch.setattr(shop_reader.ShopReader, "_load", load)
    reader = shop_reader.ShopReader(timeout_ms=5000)
    shop = shops.saved_shops({"shops": [SHOPIFY]})[0]
    reader.read(client_sites.profile_key("M", pm.load_client_config("M")), shop, FILTERS, lambda _o: None)
    qtbot.waitUntil(lambda: "No passkeys here" in seen, timeout=10000)
    reader.cancel()


def test_shopifys_missing_page_goes_to_the_front_page_once(qtbot, pm, monkeypatch):
    info_type = site_browser.QWebEngineLoadingInfo

    class Info:
        def status(self):
            return info_type.LoadStatus.LoadFailedStatus

        def url(self):
            return QUrl("https://accounts.shopify.com/lookup?rid=1")

        def errorDomain(self):
            return info_type.ErrorDomain.HttpStatusCodeDomain

        def errorCode(self):
            return 404

    loaded = []
    monkeypatch.setattr(site_browser.QWebEngineView, "load", lambda _v, url: loaded.append(url.toString()))
    window = site_browser.SiteBrowserWindow(None, pm, "M")
    loaded.clear()
    view = window.current_view()
    window._on_loading(view, Info())
    window._on_loading(view, Info())
    qtbot.wait(50)
    assert loaded == ["https://admin.shopify.com/"]
    window.release()
    window.close()


@pytest.mark.parametrize(
    ("filters", "answers", "error"),
    [
        ({"payment": "pending", "days": 0}, [0], None),  # filtered: taken as read
        ({"days": 7}, [0], None),
        ({"payment": "paid"}, [0], None),
        ({"days": 0}, [0, 40, 40], None),  # every open order is shipped
        ({"days": 0}, [0, 340, 40], shops.UNSURE),
        ({"days": 0}, [300], None),  # not a 0: nothing to check
    ],
)
def test_a_zero_is_shown_only_when_it_is_borne_out(qtbot, pm, monkeypatch, filters, answers, error):
    asked, left = [], list(answers)

    def load(reader, job):
        asked.append(job.urls[0])
        reader._page.setHtml(json.dumps({"count": left.pop(0)}), QUrl(job.urls[0]))

    monkeypatch.setattr(shop_reader.ShopReader, "_load", load)
    reader = shop_reader.ShopReader(timeout_ms=5000)
    shop = shops.saved_shops({"shops": [SHOPIFY]})[0]
    done = []
    key = client_sites.profile_key("M", pm.load_client_config("M"))
    reader.read(key, shop, {**FILTERS, **filters}, done.append)
    qtbot.waitUntil(lambda: bool(done), timeout=15000)
    assert len(asked) == len(answers) and len(done) == 1
    assert done[0].error == error
    assert done[0].count == (None if error else answers[0])


def test_yesterdays_today_only_number_is_not_todays(qtbot, pm, fake_web):
    filters = {**FILTERS, "days": "today"}
    shop = {**SHOPIFY, "counts": [{"name": "New", "filters": filters}]}
    pm.modify_client_config("M", lambda c: shops.with_shops(c, [shop]))
    then = (datetime.now().astimezone() - timedelta(days=1)).isoformat(timespec="seconds")
    saved = shops.load_counts(_client_dir(pm), datetime.now().astimezone())
    assert not saved
    shops.save_counts(
        _client_dir(pm),
        {shops.fingerprint(shop, filters): {"value": 41, "at": then, "pc": "PC-2"}},
        datetime.now().astimezone(),
    )
    counts = _counts(pm)
    counts.reload()
    view = counts.view(datetime.now().astimezone())
    assert view["rows"][0]["counts"][0]["reading"] == "Not read yet"
    assert view["header"] == ""
    assert _read(qtbot, counts)["rows"][0]["counts"][0]["value"] == 14


def _page(qtbot, window):
    window.show()
    _until_js(qtbot, window.view, "document.documentElement.dataset.bridge === 'ready'")
    _until_js(qtbot, window.view, "!!document.querySelector('.count input')")
    return window.view


def test_a_redraw_keeps_the_caret_in_the_field_being_typed(qtbot, pm):
    window = _window(qtbot, pm)
    view = _page(qtbot, window)
    first = _count_id(window)
    view.page().runJavaScript(
        f"const i = document.getElementById('count-{first}'); i.focus(); i.setSelectionRange(2, 2);")
    _until_js(qtbot, view, f"document.activeElement.id === 'count-{first}'")
    before = int(_eval(qtbot, view, "page.renders"))
    window._push()
    _until_js(qtbot, view, f"page.renders > {before}")
    _until_js(qtbot, view, "document.activeElement.selectionStart === 2")


def test_count_ids_are_never_shared_between_shops(qtbot, pm):
    window = _window(qtbot, pm)
    ids = [c["id"] for d in window.drafts for c in d.counts]
    assert len(ids) == len(set(ids))


def test_a_name_typed_for_one_shop_never_lands_in_another(qtbot, pm):
    window = _window(qtbot, pm)
    first = window.state()["shop"]
    window.apply("select", [1])  # the page hasn't redrawn yet
    window.apply("set_name", [first["id"], "Typed late"])
    window.apply("set_count_name", [first["counts"][0]["id"], "Also late"])
    assert [d.name for d in window.drafts] == ["Typed late", "herbs.invalid"]
    assert window.drafts[0].counts[0]["name"] == "Also late"


def test_a_click_outside_an_open_menu_is_not_lost(qtbot, pm):
    window = _window(qtbot, pm)
    view = _page(qtbot, window)
    first = _count_id(window)
    view.page().runJavaScript(f"document.getElementById('chip-{first}-payment').click()")
    _until_js(qtbot, view, "!!document.querySelector('.menu')")
    view.page().runJavaScript(
        "window.kept = document.getElementById('shop-1');"
        "kept.dispatchEvent(new MouseEvent('mousedown', {bubbles: true}));")
    _until_js(qtbot, view, "!document.querySelector('.menu') && window.kept.isConnected")


def test_a_read_that_ends_after_midnight_is_still_yesterdays(qtbot, pm):
    shop = {**SHOPIFY, "counts": [{"name": "New", "filters": {**FILTERS, "days": "today"}}]}
    pm.modify_client_config("M", lambda c: shops.with_shops(c, [shop]))
    counts = _counts(pm)
    counts.reload()
    key = shops.fingerprint(shop, shop["counts"][0]["filters"])
    asked = datetime.now().astimezone() - timedelta(days=1)
    counts._on_read(counts._base, "M", [(shop["counts"][0]["filters"], key)],
                    shops.Outcome(count=41, asked=asked))
    assert counts.view(datetime.now().astimezone())["rows"][0]["counts"][0]["reading"] == "Not read yet"


def test_renaming_a_shop_keeps_a_count_this_version_cannot_read():
    newer = {"name": "Later", "filters": {**FILTERS, "tag": "x"}}
    config = {"shops": [{**SHOPIFY, "counts": [*SHOPIFY["counts"], newer]}]}
    saved = shops.with_shops(config, [{**SHOPIFY, "name": "Renamed"}])
    assert saved["shops"][0]["counts"][-1] == newer and len(saved["shops"]) == 1


@pytest.mark.parametrize(("hours", "said"), [((3, 3), [False, False]), ((3, 0), [True, False])])
def test_an_old_number_says_its_time_on_the_shop_unless_all_are_old(qtbot, pm, hours, said):
    now = datetime.now().astimezone()
    for setup, age in zip(shops.saved_shops(pm.load_client_config("M")), hours, strict=True):
        at = now - timedelta(hours=age)
        entries = {
            shops.fingerprint(setup, c["filters"]): {"value": 1, "at": at.isoformat(), "pc": "PC-2"}
            for c in setup["counts"]
        }
        shops.save_counts(_client_dir(pm), entries, at)
    counts = _counts(pm)
    counts.reload()
    assert [bool(row["when"]) for row in counts.view(now)["rows"]] == said


ORDER_ANSWER = {"order": {
    "id": 601, "name": "#1001", "fulfillment_status": None, "cancelled_at": None,
    "customer": {"first_name": "Made"},
    "line_items": [{"sku": "A", "title": "Thing", "quantity": 2, "current_quantity": 2,
                    "fulfillable_quantity": 2}],
}}


@pytest.mark.parametrize(
    ("body", "lands_on", "error"),
    [
        (json.dumps(ORDER_ANSWER), None, None),
        ("<p>x</p>", "https://accounts.shopify.com/lookup", shops.SIGN_IN),
        (json.dumps({"order": {"id": 999}}), None, "unreadable"),
    ],
)
def test_one_order_is_read_from_its_json(qtbot, monkeypatch, body, lands_on, error):
    asked = []

    def load(reader, job):
        asked.append(job.urls[0])
        reader._page.setHtml(body, QUrl(lands_on or job.urls[0]))

    monkeypatch.setattr(shop_reader.ShopReader, "_load", load)
    reader, got = shop_reader.ShopReader(), []
    reader.read_order("order-read", SHOPIFY, "601", "#1001", got.append)
    qtbot.waitUntil(lambda: bool(got), timeout=10_000)
    assert asked == ["https://admin.shopify.com/store/demo/orders/601.json"]
    assert got[0].error == error
    if not error:
        assert got[0].order["lines"] == [{"sku": "A", "name": "Thing", "current": 2, "left": 2}]
    reader.cancel()


def test_a_missing_order_is_said_at_once(qtbot, monkeypatch):
    """A real 404, from a server on this PC."""

    class NotFound(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"errors": "Not Found"}')

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), NotFound)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(
        shop_reader.ShopReader, "_load", lambda r, job: r._page.load(QUrl(job.urls[0]))
    )
    reader, got = shop_reader.ShopReader(timeout_ms=60_000), []
    shop = {**SHOPIFY, "address": f"http://127.0.0.1:{server.server_port}"}
    try:
        reader.read_order("order-404", shop, "601", "#1001", got.append)
        qtbot.waitUntil(lambda: bool(got), timeout=10_000)
    finally:
        reader.cancel()
        server.shutdown()
        server.server_close()
    assert got[0].error == "not_found"


def test_escape_closes_the_shops_window_after_closing_its_menu(qtbot, pm):
    window = _window(qtbot, pm)
    view = _page(qtbot, window)
    escape = "document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true})); 1"
    _eval(qtbot, view, "document.querySelector('[data-chip]').click(); 1")
    _until_js(qtbot, view, "!!document.querySelector('.menu')")

    _eval(qtbot, view, escape)
    _until_js(qtbot, view, "!document.querySelector('.menu')")
    assert window.isVisible()

    _eval(qtbot, view, escape)
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=5000)


def test_save_stands_before_close_as_in_the_other_small_windows(qtbot, pm):
    window = _window(qtbot, pm)  # held: the view goes with it
    view = _page(qtbot, window)
    order = "[...document.querySelectorAll('.foot .btn')].map((b) => b.id).join()"
    assert _eval(qtbot, view, order) == "remove-shop,save,close"
