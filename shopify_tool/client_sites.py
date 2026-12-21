"""Each client's own sites (Shopify, PostOne, DPD): addresses and profile names.

The addresses live in client_config.json under "site_links", so every PC sees
them. Sign-ins never do: they stay in a browser profile on each PC
(gui/site_browser.py). No Qt import.
"""

import hashlib
from urllib.parse import urlsplit

CONFIG_KEY = "site_links"
SITES: tuple[tuple[str, str], ...] = (
    ("shopify", "Shopify"),
    ("postone", "PostOne"),
    ("dpd", "DPD"),
)
# Only an address every client shares. PostOne and DPD differ per client or
# contract, so they are typed in.
DEFAULT_URLS = {"shopify": "https://admin.shopify.com/"}


def is_valid_url(url: object) -> bool:
    """An https address with a host and no user name or password in it.

    The config is on a shared server, so anything else (file:, javascript:,
    a credential in the address) is refused both on save and on open.
    """
    if not isinstance(url, str) or any(c.isspace() or not c.isprintable() for c in url):
        return False
    try:
        parts = urlsplit(url)
        return (
            parts.scheme == "https"
            and bool(parts.hostname)
            and parts.username is None
            and parts.password is None
        )
    except ValueError:  # e.g. an unclosed IPv6 bracket
        return False


def saved_links(config: dict | None) -> dict:
    """What the client config holds, or {} when it holds nothing usable."""
    links = (config or {}).get(CONFIG_KEY)
    return dict(links) if isinstance(links, dict) else {}


def site_url(config: dict | None, site: str) -> str | None:
    """The address to open for `site`, or None when there is none to trust."""
    url = saved_links(config).get(site) or DEFAULT_URLS.get(site)
    return url if is_valid_url(url) else None


def normalize_url(text: str) -> str:
    """What was typed, trimmed, with https:// added when no scheme was typed."""
    url = text.strip()
    if url and "://" not in url:
        url = f"https://{url}"
    return url


def with_site_links(config: dict, links: dict[str, str]) -> dict:
    """`config` with these addresses; a blank one is removed.

    Sites this version does not know are kept, so a newer app's entry survives.

    Raises:
        ValueError: with the site key, when an address is not acceptable.
    """
    merged = saved_links(config)
    for site, url in links.items():
        if not url:
            merged.pop(site, None)
        elif is_valid_url(url):
            merged[site] = url
        else:
            raise ValueError(site)
    return {**config, CONFIG_KEY: merged}


def profile_key(client_id: str, config: dict | None) -> str:
    """The name of this client's browser profile on this PC.

    The creation time is part of it, so a client deleted and made again under
    the same ID does not inherit the old one's sign-ins.
    """
    created = str((config or {}).get("created_at") or "")
    digest = hashlib.sha256(created.encode("utf-8")).hexdigest()[:8]
    return f"CLIENT_{client_id.upper()}_{digest}"
