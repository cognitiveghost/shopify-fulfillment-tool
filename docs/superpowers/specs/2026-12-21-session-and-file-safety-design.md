# Session and file safety

- **Archive by activity.** Auto-archive and its countdown count from the last write (`last_updated` or packing progress), not from creation. The 30 days and manual statuses are unchanged. A session written to between the listing and the archive is left alone.
- **`delete_session` removed.** Nothing but its own test called it.
- **Whole-or-nothing writes.** New clients write their JSON with `shared.atomic_write`. The analysis report and packing-list workbooks go to a `.tmp` file beside the target and are renamed (`shopify_tool/atomic_file.py`).
- **Inventory memory.** Load and save happen under a sidecar file lock (`shopify_config.json.lock`), waiting up to 10 s. On timeout the old memory stays and the app says to load a stock file next time. A write that depends on who owns the memory checks that under the lock.

**Not covered.**
- A Settings save from another PC does not take this lock and can still overwrite the config.
- After a lock timeout, re-running the same memory-mode session may not rewrite the memory. Loading a stock file does.
- Starting a run or closing the app waits for queued writes, so a lock held elsewhere can stall that wait.
