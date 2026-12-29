# 0026 — The app reads shop pages, through the client's own sign-ins

**Status:** Accepted, 2026-12-29

## Context

The operator wants to see, on Today, how many orders wait in each client's
shops. There are no API keys, and Client sites (the window) only shows pages.

## Decision

- A hidden page on the client's browser profile loads the shop's admin and reads
  its text. It never clicks, types or sends, and has no web channel
  (`gui/shop_reader.py`).
- The setup (`client_config.json` → `shops`) is data: an address and filters.
  Never a script or a free URL to run.
- **A number only from the page asked for.** Shopify: the body is exactly
  `{"count": N}` at the address requested. WooCommerce: the order list's status
  links, with "All" present. Anything else is "couldn't read". An older number
  is shown only with its time.
- Numbers are saved per client in `shop_counts.json`, keyed by shop address and
  filters, so changed filters never show an old answer. Failures are not saved:
  a PC that isn't signed in must not write over another's read.

## Consequences

- These pages are not a public API. A shop update can stop a read, and the
  screen then says so.
- WooCommerce leaves a status with no orders out of its links, so a missing
  ticked status counts 0. A status renamed or removed by a plugin reads as 0 too.
- A reading page must be destroyed before its profile (sign out, quit).
