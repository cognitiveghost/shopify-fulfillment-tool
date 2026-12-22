"""Client sites: per-client addresses in the shared config, sign-ins on this PC."""

import pytest

from shopify_tool import client_sites


@pytest.mark.parametrize(
    "url",
    ["https://admin.shopify.com/store/x/orders", "https://dpd.example:8443/a?b=1#c"],
)
def test_https_addresses_are_accepted(url):
    assert client_sites.is_valid_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "",
        None,
        5,
        "http://example.com",
        "file:///C:/Windows/system32",
        "javascript:alert(1)",
        "https://",
        "https://user:secret@example.com",
        "https://token@example.com",
        "https://exa mple.com",
        "https://[broken",
    ],
)
def test_anything_else_is_refused(url):
    assert not client_sites.is_valid_url(url)


def test_shopify_has_a_default_and_the_couriers_do_not():
    assert client_sites.site_url({}, "shopify") == "https://admin.shopify.com/"
    assert client_sites.site_url({}, "postone") is None
    assert client_sites.site_url(None, "dpd") is None


def test_a_bad_address_in_the_shared_config_is_not_opened():
    config = {"site_links": {"shopify": "file:///etc/passwd", "dpd": "http://dpd.bg"}}
    assert client_sites.site_url(config, "shopify") is None
    assert client_sites.site_url(config, "dpd") is None


@pytest.mark.parametrize("links", [None, [], "https://x.bg"])
def test_a_malformed_section_counts_as_empty(links):
    assert client_sites.saved_links({"site_links": links}) == {}


def test_typed_addresses_get_https():
    assert client_sites.normalize_url("  dpd.bg/login ") == "https://dpd.bg/login"
    assert client_sites.normalize_url("http://dpd.bg") == "http://dpd.bg"
    assert client_sites.normalize_url("   ") == ""


def test_saving_keeps_other_fields_and_unknown_sites():
    config = {
        "client_name": "M",
        "site_links": {"speedy": "https://speedy.bg", "dpd": "https://dpd.bg"},
    }
    updated = client_sites.with_site_links(
        config, {"dpd": "", "postone": "https://p.bg"}
    )
    assert updated["client_name"] == "M"
    assert updated["site_links"] == {
        "speedy": "https://speedy.bg",
        "postone": "https://p.bg",
    }
    assert config["site_links"]["dpd"] == "https://dpd.bg"  # input untouched


def test_saving_a_bad_address_raises():
    with pytest.raises(ValueError, match="dpd"):
        client_sites.with_site_links({}, {"dpd": "file:///x"})


def test_each_client_has_its_own_profile_name():
    a = client_sites.profile_key("m", {"created_at": "2026-01-01"})
    b = client_sites.profile_key("A", {"created_at": "2026-01-01"})
    remade = client_sites.profile_key("M", {"created_at": "2026-05-05"})
    assert a.startswith("CLIENT_M_")
    assert len({a, b, remade}) == 3
    assert a == client_sites.profile_key("M", {"created_at": "2026-01-01"})


def test_the_links_survive_a_save_by_the_profile_manager(profile_manager):
    """An older app loads and saves the whole config, so the key passes through."""
    pm = profile_manager
    pm.create_client_profile("M", "M Cosmetics")
    updated = client_sites.with_site_links(
        pm.load_client_config("M"), {"postone": "https://p.bg"}
    )
    pm.save_client_config("M", updated)
    pm.update_client_profile("M", name="Renamed")
    assert pm.load_client_config("M")["site_links"] == {"postone": "https://p.bg"}
