"""Shop setup, what a loaded page means, and the saved numbers. No Qt."""

import os
from datetime import UTC, datetime, timedelta

import pytest

from shopify_tool import shops

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
SHOPIFY = "https://admin.shopify.com/store/demo"
FILTERS = {"fulfillment": "unfulfilled", "payment": "any", "days": 30}
WOO = {"type": "woocommerce", "address": "https://herbs.example/shop"}
ORDERS = "https://herbs.example/shop/wp-admin/admin.php?page=wc-orders"


@pytest.mark.parametrize(
    ("kind", "typed", "saved"),
    [
        ("shopify", "admin.shopify.com/store/Demo/orders?x=1", SHOPIFY),
        ("shopify", "demo.myshopify.com", SHOPIFY),
        ("shopify", "https://demo.example", ""),
        ("shopify", "http://admin.shopify.com/store/demo", ""),
        ("shopify", "https://admin.shopify.com/store/a%2Fb", ""),
        ("woocommerce", "herbs.example/shop/wp-admin/edit.php", "https://herbs.example/shop"),
        ("woocommerce", "https://herbs.example/", "https://herbs.example"),
        ("woocommerce", "file:///etc", ""),
        ("other", "https://herbs.example", ""),
    ],
)
def test_addresses(kind, typed, saved):
    assert shops.shop_address(kind, typed) == saved


def _config(**count):
    return {"shops": [{"name": "Main", "type": "shopify", "address": SHOPIFY,
                       "counts": [{"name": "To ship", "filters": {**FILTERS, **count}}]}]}


def test_a_count_with_a_filter_this_version_does_not_know_is_not_read():
    assert shops.saved_shops(_config())[0]["counts"][0]["filters"] == FILTERS
    for bad in ({"tag": "hold"}, {"days": 4500}, {"days": True}, {"payment": "half"}):
        assert shops.saved_shops(_config(**bad))[0]["counts"] == []


def test_broken_setup_gives_no_shops():
    for config in (None, {}, {"shops": "x"}, {"shops": [1, {"type": "shopify"}]}):
        assert shops.saved_shops(config) == []


def test_saving_keeps_a_newer_versions_shop_types():
    config = {"shops": [{"type": "magento", "name": "M"}]}
    assert shops.with_shops(config, [{"type": "shopify", "name": "S"}])["shops"] == [
        {"type": "shopify", "name": "S"},
        {"type": "magento", "name": "M"},
    ]


def test_the_count_address_carries_every_filter():
    url = shops.count_url({"address": SHOPIFY}, FILTERS, NOW)
    assert url == (
        f"{SHOPIFY}/orders/count.json?status=open&fulfillment_status=unfulfilled"
        "&created_at_min=2026-11-29T12%3A00%3A00Z"
    )
    plain = shops.count_url({"address": SHOPIFY}, {**FILTERS, "days": 0}, NOW)
    assert plain.endswith("?status=open&fulfillment_status=unfulfilled")
    paid = shops.count_url({"address": SHOPIFY}, {**FILTERS, "payment": "paid", "days": 0}, NOW)
    assert paid.endswith("&financial_status=paid")


def test_only_the_count_asked_for_is_a_number():
    asked = shops.count_url({"address": SHOPIFY}, FILTERS, NOW)
    assert shops.read_shopify(asked, asked, '{"count":14}').count == 14
    assert shops.read_shopify(asked, asked, '{"count":0}').count == 0
    for text in ("", "<html>", '{"count":-1}', '{"count":true}', '{"count":"3"}',
                 '{"count":3,"more":1}', "[3]", '{"errors":"x"}'):
        assert shops.read_shopify(asked, asked, text) is None
    other_store = asked.replace("/demo/", "/other/")
    assert shops.read_shopify(asked, other_store, '{"count":14}') is None


def test_shopifys_sign_in_pages_say_sign_in():
    asked = shops.count_url({"address": SHOPIFY}, FILTERS, NOW)
    for url in ("https://accounts.shopify.com/lookup?rid=1",
                "https://admin.shopify.com/login?errorHint=no_cookie_session"):
        assert shops.read_shopify(asked, url, "Log in").error == shops.SIGN_IN


def _view(cls, count, label="x"):
    return {"cls": cls, "count": count, "label": label}


def test_woocommerce_status_links():
    page = {"views": [_view("all", "(1,245)"), _view("wc-processing", "(1 204)", "Processing"),
                      _view("wc-completed", "(41)", "Shipped")]}
    whole = shops.read_woocommerce(WOO, ORDERS, page)
    found = whole.statuses
    assert found == {"wc-processing": ("Processing", 1204), "wc-completed": ("Shipped", 41)}
    # A status with no orders is left out of the links by WooCommerce.
    assert shops.woo_total(whole, {"statuses": ["wc-processing", "wc-on-hold"]}) == 1204


def test_woocommerce_pages_that_give_no_number():
    views = {"views": [_view("all", "(5)"), _view("wc-processing", "(5)")]}
    assert shops.read_woocommerce(WOO, ORDERS, {"login": True}).error == shops.SIGN_IN
    login = "https://herbs.example/shop/wp-login.php?redirect_to=x"
    assert shops.read_woocommerce(WOO, login, {}).error == shops.SIGN_IN
    # Another list, another site, only part of the links, or a count missing.
    assert shops.read_woocommerce(WOO, ORDERS.replace("wc-orders", "users"), views) is None
    assert shops.read_woocommerce(WOO, ORDERS.replace("herbs", "other"), views) is None
    assert shops.read_woocommerce(WOO, ORDERS, {"views": [_view("wc-processing", "(5)")]}) is None
    broken = {"views": [_view("all", "(5)"), _view("wc-processing", "")]}
    assert shops.read_woocommerce(WOO, ORDERS, broken) is None
    older = "https://herbs.example/shop/wp-admin/edit.php?post_type=shop_order"
    assert shops.read_woocommerce(WOO, older, views).statuses["wc-processing"][1] == 5


def test_changed_filters_have_another_name():
    shop = {"type": "shopify", "address": SHOPIFY}
    assert shops.fingerprint(shop, FILTERS) != shops.fingerprint(shop, {**FILTERS, "days": 7})


def _entry(value, at=NOW, pc="PC-1"):
    return {"value": value, "at": at.isoformat(), "pc": pc}


def test_saving_keeps_another_pcs_newer_number(tmp_path):
    shops.save_counts(tmp_path, {"a": _entry(5), "b": _entry(1)}, NOW)
    shops.save_counts(tmp_path, {"a": _entry(9, NOW - timedelta(hours=1), "PC-2")}, NOW)
    shops.save_counts(tmp_path, {"c": _entry(2)}, NOW)
    saved = shops.load_counts(tmp_path, NOW)
    assert (saved["a"]["value"], saved["b"]["value"], saved["c"]["value"]) == (5, 1, 2)


def test_old_and_broken_saved_numbers_are_dropped(tmp_path):
    file = tmp_path / shops.COUNTS_FILE
    for text in ("", "{", "[]", '{"counts": 1}', '{"counts": {"a": {"value": -1, "at": "x"}}}'):
        file.write_text(text, encoding="utf-8")
        assert shops.load_counts(tmp_path, NOW) == {}
    shops.save_counts(tmp_path, {"old": _entry(1, NOW - timedelta(days=31))}, NOW)
    assert shops.load_counts(tmp_path, NOW) == {}
    assert shops.load_counts(tmp_path / "missing", NOW) == {}


def test_a_fast_clock_does_not_pin_a_number(tmp_path):
    shops.save_counts(tmp_path, {"a": _entry(50, NOW + timedelta(hours=5))}, NOW + timedelta(hours=5))
    shops.save_counts(tmp_path, {"a": _entry(3)}, NOW)
    assert shops.load_counts(tmp_path, NOW)["a"]["value"] == 3


def test_saving_keeps_what_this_version_cannot_read():
    newer = {"name": "By tag", "filters": {**FILTERS, "tag": "x"}}
    config = _config()
    config["shops"][0]["counts"].append(newer)
    broken = {"name": "", "type": "shopify"}
    config["shops"].append(broken)
    edited = shops.saved_shops(config)
    after = shops.with_shops(config, edited)["shops"]
    assert after[0]["counts"] == [*edited[0]["counts"], newer] and after[1] == broken
    assert shops.saved_shops({"shops": [{"type": []}]}) == []


def test_a_www_redirect_is_the_same_shop():
    url = ORDERS.replace("herbs.example", "www.herbs.example")
    assert shops.read_woocommerce(WOO, url, {"login": True}).error == shops.SIGN_IN


def test_the_web_engine_is_kept_off_the_network(monkeypatch):
    import gui_main

    monkeypatch.setenv("QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox --disable-features=Foo")
    gui_main.configure_web_engine_env()
    gui_main.configure_web_engine_env()
    flags = os.environ["QTWEBENGINE_CHROMIUM_FLAGS"].split()
    assert "--disable-features=Foo,MediaRouter,DialMediaRouteProvider" in flags
    assert "--no-sandbox" in flags
    assert sum(f.startswith("--disable-features") for f in flags) == 1


def test_a_status_missing_from_part_of_the_links_is_not_a_zero():
    page = {"views": [_view("all", "(12)"), _view("wc-completed", "(3)")]}
    found = shops.read_woocommerce(WOO, ORDERS, page)
    assert shops.woo_total(found, {"statuses": ["wc-processing"]}) is None
    assert shops.woo_total(found, {"statuses": ["wc-completed"]}) == 3


def test_only_an_unfiltered_zero_is_checked():
    assert shops.zero_checks(FILTERS) == []  # last 30 days
    assert shops.zero_checks({**FILTERS, "days": 0, "payment": "pending"}) == []
    plain = {"fulfillment": "unfulfilled", "payment": "any", "days": 0}
    assert [f["fulfillment"] for f in shops.zero_checks(plain)] == [None, "shipped"]
    assert [f["fulfillment"] for f in shops.zero_checks({**plain, "fulfillment": "partial"})] == [
        "unfulfilled", "unshipped"]


# --- the wider filters ---


@pytest.mark.parametrize(
    "filters",
    [
        {"fulfillment": "shipped", "payment": "any", "days": 7, "status": "any"},
        {"fulfillment": "any", "payment": "partially_refunded", "days": 0},
        {"fulfillment": "unfulfilled", "payment": "voided", "days": "today"},
        {"fulfillment": "unfulfilled", "payment": "any", "days": "month", "status": "closed"},
        {"fulfillment": "partial", "payment": "authorized", "days": 14},
        {"fulfillment": "shipped", "payment": "any", "days": 365},
    ],
)
def test_the_wider_filters_are_read_back(filters):
    assert shops.saved_shops(_config(**filters))[0]["counts"][0]["filters"] == filters


def test_an_open_status_is_left_out_so_old_fingerprints_survive():
    read = shops.saved_shops(_config(status="open"))[0]["counts"][0]["filters"]
    assert read == FILTERS


def test_values_no_version_knows_are_still_refused():
    for bad in ({"status": "cancelled"}, {"days": 366}, {"days": -1}, {"days": "week"},
                {"days": "7"}, {"fulfillment": "restocked"}, {"days": [7]}, {"status": ["any"]}):
        assert shops.saved_shops(_config(**bad))[0]["counts"] == [], bad


def _query(filters, now=NOW):
    from urllib.parse import parse_qs, urlsplit

    url = shops.count_url({"address": SHOPIFY}, filters, now)
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def test_fulfilled_with_archived_orders():
    query = _query({"fulfillment": "shipped", "payment": "any", "days": 0, "status": "any"})
    assert query == {"status": "any", "fulfillment_status": "shipped"}


def test_any_fulfilment_and_any_payment_are_never_sent():
    assert _query({"fulfillment": "any", "payment": "any", "days": 0}) == {"status": "open"}


@pytest.mark.parametrize(("days", "first"), [("today", (2026, 12, 29)), ("month", (2026, 12, 1))])
def test_calendar_dates_start_at_local_midnight(days, first):
    since = datetime.fromisoformat(_query({**FILTERS, "days": days})["created_at_min"])
    assert since == datetime(*first).astimezone()


def _state(**over):
    return {"fulfillment": None, "payment": "any", "days": 0, **over}


def _checks(filters):
    return [(c["fulfillment"], c.get("status")) for c in shops.zero_checks(filters)]


def test_which_zeros_are_checked():
    # No fulfilment, payment or date filter: nothing to misunderstand.
    assert shops.zero_checks({"fulfillment": "any", "payment": "any", "days": 0}) == []
    assert shops.zero_checks({**FILTERS, "days": "today"}) == []
    assert _checks({**FILTERS, "fulfillment": "shipped", "days": 0}) == [(None, None), ("unfulfilled", None)]
    assert _checks({**FILTERS, "days": 0}) == [(None, None), ("shipped", None)]
    # The checks ask about the same orders as the count.
    assert _checks({**FILTERS, "days": 0, "status": "closed"}) == [(None, "closed"), ("shipped", "closed")]


@pytest.mark.parametrize(
    ("days", "read", "current"),
    [
        (30, datetime(2026, 11, 1), True),
        ("today", datetime(2026, 12, 29, 0, 5), True),
        ("today", datetime(2026, 12, 28, 23, 55), False),
        ("month", datetime(2026, 12, 1, 0, 5), True),
        ("month", datetime(2026, 11, 30, 23, 55), False),
    ],
)
def test_a_number_for_another_day_or_month_is_not_an_answer(days, read, current):
    now = datetime(2026, 12, 29, 12, 0).astimezone()
    assert shops.is_current({**FILTERS, "days": days}, read.astimezone(), now) is current
