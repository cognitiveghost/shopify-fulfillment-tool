# Session stages are derived, not stored

A session shows one stage: Loaded, Analysed, Packing, Packed, Shipped or Closed, with Paused, Stale,
Incomplete, Abandoned and Archived beside them. `shopify_tool/session_lifecycle.display_status` works it
out on every read from what both apps already write: the analysis flag, `packing_progress`, and
`shipments.csv` (ADR 0024).

- The stored values of `session_info.status` stay `active`, `completed`, `abandoned`, `archived`, so
  installs of other versions keep reading the same file.
- Closing is a person's act. `completed` counts only with `status_manually_set`; earlier builds wrote it
  by themselves once every list was packed, and those sessions now show Packed or Shipped.
- Shipped means every packed order has a tracking number. Only the PostOne and Speedy label tools record
  one, so a session sent another way stays Packed and can be closed from there.

A stored stage was rejected: two apps on several PCs would have to keep it true, and an older install
would not.

Cost: a session a person marked Completed before `status_manually_set` existed reads as open again.

**Amended 2026-12-29:** a closed session is Incomplete only when packing was started and not finished. One that
never reached Packing Tool shows Closed. Today's rows offer Close on Packed and Analysed sessions. Older installs
still show a closed, never-packed session as Incomplete.
