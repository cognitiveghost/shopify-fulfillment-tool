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
- **A Shopify 0 is checked.** The admin answers 0, not an error, to a filter it
  doesn't understand (`financial_status=any` did). So "any" filters are left
  out, and a 0 is shown only when plainer counts bear it out: narrowed by
  payment or age, the same count without them must be 0 too; otherwise two
  related counts must match (`shops.zero_checks`). A true 0 that can't be borne
  out reads as "couldn't read".
- Numbers are saved per client in `shop_counts.json`, keyed by shop address and
  filters, so changed filters never show an old answer. Failures are not saved:
  a PC that isn't signed in must not write over another's read.

## Consequences

- These pages are not a public API. A shop update can stop a read, and the
  screen then says so.
- WooCommerce leaves a status with no orders out of its links, so a missing
  ticked status counts 0, but only when the listed statuses add up to "All". A
  status removed by a plugin can still read as 0.
- A reading page must be destroyed before its profile (sign out, quit).
