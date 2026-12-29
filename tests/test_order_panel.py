"""The order panel's data: addresses, courier links, ticks, shop choice."""

import json

import pytest

from shopify_tool import order_panel
from shopify_tool.shipments import tracking_by_order, upsert_shipments

SHOPIFY = {"type": "shopify", "name": "BG", "address": "https://admin.shopify.com/store/alma"}
WOO = {"type": "woocommerce", "name": "Woo", "address": "https://shop.invalid"}
CONFIG = {"column_mappings": {"orders": {"Name": "Order_Number"}}}


def _session(tmp_path, text, name="orders_export.csv"):
    (tmp_path / "input").mkdir(exist_ok=True)
    (tmp_path / "input" / name).write_text(text, encoding="utf-8-sig")
    (tmp_path / "session_info.json").write_text(json.dumps({"orders_file": name}))
    return tmp_path


def test_ids_come_from_the_first_line_that_has_one(tmp_path):
    session = _session(
        tmp_path,
        "Name,Id,Lineitem sku,_source_file\n"
        "#4109,6004109000001,A,bg.csv\n"
        "#4109,,B,bg.csv\n"
        ",,C,bg.csv\n"
        "#4110,6.0041E+12,A,ro.csv\n",
    )
    refs = order_panel.read_order_refs(session, CONFIG)
    assert refs["4109"] == {"shopify": "6004109000001", "woocommerce": "", "source": "bg.csv"}
    # Excel's 6.0041E+12 is no id: the order is searched for instead.
    assert refs["4110"]["shopify"] == ""
    assert refs["4110"]["source"] == "ro.csv"


def test_a_woocommerce_export_numbered_by_its_order_id(tmp_path):
    session = _session(tmp_path, "Order ID;SKU\n771;A\n")
    config = {"column_mappings": {"orders": {"Order ID": "Order_Number"}}}
    assert order_panel.read_order_refs(session, config)["771"]["woocommerce"] == "771"


@pytest.mark.parametrize("text", ["", "Other,Id\n1,2\n"])
def test_a_file_without_order_numbers_gives_nothing(tmp_path, text):
    assert order_panel.read_order_refs(_session(tmp_path, text), CONFIG) is None


def test_no_session_files_give_nothing(tmp_path):
    assert order_panel.read_order_refs(tmp_path, CONFIG) is None


def test_a_single_file_is_its_own_source(tmp_path):
    session = _session(tmp_path, "Name,Id\n#1,5\n", "orders_export_2.csv")
    assert order_panel.read_order_refs(session, CONFIG)["1"]["source"] == "orders_export_2.csv"


@pytest.mark.parametrize(
    ("shop", "ref", "url", "exact"),
    [
        (SHOPIFY, {"shopify": "600"}, "https://admin.shopify.com/store/alma/orders/600", True),
        (SHOPIFY, {}, "https://admin.shopify.com/store/alma/orders?query=%234109", False),
        (WOO, {"woocommerce": "77"}, "https://shop.invalid/wp-admin/admin.php?page=wc-orders&action=edit&id=77", True),
        (WOO, None, "https://shop.invalid/wp-admin/admin.php?page=wc-orders&s=4109", False),
    ],
)
def test_the_address_of_an_order(shop, ref, url, exact):
    assert order_panel.order_url(shop, "#4109", ref) == (url, exact)


@pytest.mark.parametrize(
    ("courier", "number", "language", "url"),
    [
        ("PostOne", "P123", "bg", "https://postone.eu/bg/track?code=P123"),
        ("PostOne", "R123", "en", ""),
        ("Speedy", "612 3&", "de", "https://www.speedy.bg/en/track-shipment?shipmentNumber=612+3%26"),
        ("DPD", "612", "bg", "https://www.speedy.bg/bg/track-shipment?shipmentNumber=612"),
        ("DHL", "612", "en", ""),
        ("Speedy", " ", "en", ""),
    ],
)
def test_courier_links(courier, number, language, url):
    assert order_panel.tracking_url(courier, number, language) == url


def test_a_tick_holds_until_the_order_changes(tmp_path):
    lines = [{"SKU": "A", "Quantity": 1}, {"SKU": "B", "Quantity": 2}]
    order_panel.set_checked(tmp_path, "#1", lines, True)
    order_panel.set_checked(tmp_path, "#2", lines, True)  # another PC's tick stays
    saved = order_panel.read_checked(tmp_path)
    assert order_panel.is_checked(saved, "1", list(reversed(lines)))
    assert not order_panel.is_checked(saved, "#1", [{"SKU": "A", "Quantity": 2}])
    assert saved["1"]["pc"]
    order_panel.set_checked(tmp_path, "1", lines, False)
    assert list(order_panel.read_checked(tmp_path)) == ["2"]


@pytest.mark.parametrize("content", ["{broken", "[1]"])
def test_a_file_that_cant_be_read_is_not_written_over(tmp_path, content):
    path = tmp_path / order_panel.CHECKED_FILE
    path.write_text(content)
    with pytest.raises(ValueError):
        order_panel.read_checked(tmp_path)
    with pytest.raises(ValueError):
        order_panel.set_checked(tmp_path, "1", [], True)
    assert path.read_text() == content


def test_a_session_folder_that_is_gone_stays_gone(tmp_path):
    with pytest.raises(OSError):
        order_panel.set_checked(tmp_path / "gone", "1", [], True)
    assert not (tmp_path / "gone").exists()


def test_the_shop_of_each_file_is_remembered(tmp_path):
    order_panel.save_shop_choice(tmp_path, "bg.csv", "https://a.invalid")
    order_panel.save_shop_choice(tmp_path, "ro.csv", "https://b.invalid")
    assert order_panel.read_shop_choices(tmp_path) == {
        "bg.csv": "https://a.invalid",
        "ro.csv": "https://b.invalid",
    }


def test_tracking_by_order(tmp_path):
    assert tracking_by_order(tmp_path) == {}
    upsert_shipments(
        tmp_path,
        [
            {"order_number": "#1", "courier": "Speedy", "tracking": "11"},
            {"order_number": "1", "courier": "PostOne", "tracking": "R2"},
        ],
    )
    assert tracking_by_order(tmp_path) == {
        "1": [{"courier": "Speedy", "tracking": "11"}, {"courier": "PostOne", "tracking": "R2"}]
    }
