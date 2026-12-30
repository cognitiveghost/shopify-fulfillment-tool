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
- **One order, on a press.** "Compare with the page" in the order panel loads
  `orders/{id}.json` of the one order shown, in the same hidden kind of page:
  no timer, nothing on next or previous. The admin page's own text was too poor
  to read (seen 2026-12-30). The answer also holds the customer's details:
  only each line's SKU, name and units and two order flags are kept
  (`shopify_tool/order_compare.py`), and the app logs and saves none of it (the
  browser profile on this PC may cache the answer, as it does any admin page).
  A match is only said when every line on both sides could be counted, and the
  order is neither fulfilled nor cancelled. Shopify only;
  WooCommerce waits until a real order page has been seen.
- **A Shopify 0 is checked.** The admin answers 0, not an error, to a filter it
  doesn't understand (`financial_status=any` did). So "any" filters are left
  out. A 0 with a payment or date filter is shown as read, and so is a 0 with
  no fulfilment filter. Any other 0 is shown only when two related counts of
  the same open, archived or all orders match (`shops.zero_checks`), else
  "couldn't read". Each filter value must be compared with the admin's own
  number on a real shop before a release: a new value is otherwise unproven.
- **Filters.** Shopify: fulfilment, payment, order date and open/archived.
  `status` is left out when open, so numbers saved by 2.10.0 still match; a
  version that doesn't know a value skips that count and keeps it on Save.
  "Today only" and "This month" start at the PC's local midnight, and a saved
  number from an earlier day or month is not shown.
- WooCommerce is counted by status only. A date filter would need the list's
  own total, which hasn't been tried on a real site.
- The Shops window is a web page (`gui/web/shops.js` draws
  `gui/shops_state.py`).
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
