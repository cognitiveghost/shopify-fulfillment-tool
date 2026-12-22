# Export pre-flight check

**Problem.** A run only checked that the mapped columns exist. Bad exports went into analysis.

**What happens now.** `shopify_tool/preflight.py` reads the orders file when it is loaded on Setup.

| Finding | Effect |
|---|---|
| No order lines; repeated or doubly mapped columns; every order number empty; a stock file picked as orders | Blocks: the orders card shows the problem |
| Quantity not a number, or zero or less; empty order numbers; duplicated order+SKU lines; same file as an earlier session; export older than 24 h; no usable line | Warns: Run waits for **Continue anyway** |

- A missing required column keeps the existing card message, which already names it in plain words.
- `run_full_analysis` raises on the blocking findings too, for any path that skips the page.
- After a successful run the orders file's SHA-256 is appended to `orders_hashes` in `session_info.json`. Sessions without it are simply never matched.
- The load reads only the session index for that lookup, with no locks, because it runs on the UI thread.
- A blank order number on a line with no shipping method is a continuation line, as analysis reads it, and is not warned about.
- Reused: the Setup file card and its `.banner`. The warning tone is styled in `gui/web/setup.css`, so `shared/` is untouched.

**Choices to revisit.**
- "Row count 0 after filters" is read as: no line has both an order number and a quantity above zero.
- A blank quantity counts as "not a number".
- A merged folder of CSVs is a new file, so the 24 h age check does not apply to it.
- The check reads inputs only and changes no analysis behaviour.
