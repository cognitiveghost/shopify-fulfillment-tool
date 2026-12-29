# 0026 — The app reads shop pages, through the client's own sign-ins

**Status:** Accepted, 2026-12-29

## Context

The operator wants to see, on Today, how many orders wait in each client's
shops. There are no API keys, and Client sites (the window) only shows pages.

## Decision

- A hidden page on the client's browser profile loads the shop's admin and reads
  its text. It never clicks, types or sends, and has no web channel
  (`gui/shop_reader.py`).
- **Reads are light.** A shop is asked only when a person presses Read now or
  Test read, one page at a time. No timer, and nothing on start or on opening
  Today. Read now reuses a number younger than 5 minutes, also one another PC
  saved. This lowers the request count only. Nothing hides the app or imitates
  a person.
- The setup (`client_config.json` → `shops`) is data: an address and filters.
  Never a script or a free URL to run.
- **A number only from the page asked for.** Shopify: the body is exactly
  `{"count": N}` at the address requested. WooCommerce: the order list's status
  links, with "All" present. Anything else is "couldn't read". An older number
  is shown only with its time.
- **A Shopify 0 is checked.** The admin answers 0, not an error, to a filter it
  doesn't understand (`financial_status=any` did). So "any" filters are left
  out. A 0 with a payment or age filter is shown as read: those filters matched
  the admin on a real shop, and such a 0 is ordinary. A 0 with neither is shown
  only when two related counts match (`shops.zero_checks`), else "couldn't
  read".
- Numbers are saved per client in `shop_counts.json`, keyed by shop address and
  filters, so changed filters never show an old answer. Failures are not saved:
  a PC that isn't signed in must not write over another's read.

## Consequences

- Shopify's terms restrict automated reading; light reads don't change that.
  The official API is the permitted route.
- These pages are not a public API. A shop update can stop a read, and the
  screen then says so.
- WooCommerce leaves a status with no orders out of its links, so a missing
  ticked status counts 0, but only when the listed statuses add up to "All". A
  status removed by a plugin can still read as 0.
- A reading page must be destroyed before its profile (sign out, quit).
