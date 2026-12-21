# Session and file safety

- **Archive by activity.** Auto-archive and its countdown count from the last write (`last_updated` or packing progress), not from creation. The 30 days and manual statuses are unchanged.
- **`delete_session` removed.** Nothing but its own test called it.
- **Whole-or-nothing writes.** New clients write their JSON with `shared.atomic_write`. The analysis report and packing-list workbooks go to a `.tmp` file beside the target and are renamed (`shopify_tool/atomic_file.py`).
- **Inventory memory.** Load and save happen under a sidecar file lock (`shopify_config.json.lock`), waiting up to 10 s. On timeout the old memory stays and the app says so.

**Not covered.** A Settings save from another PC does not take this lock and can still overwrite the config. `follow_inventory_memory` checks which session owns the memory before it takes the lock.
