# 0024 — One shipments file per session, upserted by order and tracking

**Status:** Accepted, 2026-12-15
**Context:** `docs/superpowers/specs/2026-12-15-session-inputs-shipments-design.md` (section 4). Owner decisions,
runner question 102.

## Context

No file recorded which courier tracking number belongs to which order. The only place the app sees tracking numbers
is Reference labels, which reads PostOne's "Shipments-…" export to stamp REFs on label pages, and then forgets the
pairs. More courier tools (DPD, DHL, Speedy) are planned, and each would invent its own output.

## Decision

1. **One file:** `<session>/shipments.csv`, UTF-8 with BOM, columns
   `order_number,courier,tracking,parcel_count,weight_kg`. `parcel_count` defaults to 1. `weight_kg` is empty when not
   known.
2. **One writer:** `shopify_tool.shipments.upsert_shipments(session_path, rows)`. Every courier path calls it, and
   nothing else writes the file.
3. **Upsert keyed by `(order_number, tracking)`.** A re-run replaces its rows in place instead of duplicating them.
   Several parcels of one order are several rows.
4. **Atomic and locked:** temp file plus `replace_with_retry`, under a `shipments.csv.lock` sidecar held only for the
   read-merge-write. This is the `session_state.save_state` pattern, with no session-wide lock (ADR 0011).
5. **Reference labels writes only the REFs it stamped**, with courier `PostOne`, and `weight_kg` from the session's
   volumetric order weight (`Order_Volumetric_Weight`) when the analysis has one.

Rejected:
- **One file per courier or per run.** Per-run files need merging later, which is the problem this solves.
- **JSON.** Operators open it in Excel, and later tools (a Shopify fulfilment upload) want rows.
- **Keying by order only.** That would lose the second parcel of a multi-parcel order.

## Consequences

- A session without `shipments.csv` is normal. Nothing reads it yet, and old sessions open as before.
- `weight_kg` is volumetric, not the courier's billed weight. Its source can change without changing the format.
- While Excel holds the file open on Windows, the replace fails after about 5 s. The label run still succeeds and
  warns that `shipments.csv` was not updated.
