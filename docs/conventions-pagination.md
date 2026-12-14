# refraq Pagination Conventions

Authoritative list-envelope contract for HTTP and MCP collection reads.
Hard trade-offs: [`docs/adr/0029-offset-page-as-platform-list-envelope.md`](adr/0029-offset-page-as-platform-list-envelope.md).
Domain terms: [`docs/glossary.md`](glossary.md).

## 1. Scope

This document defines how collection reads are paged: the **Offset Page** envelope, total ordering, the **Cursor Page** admission rule, **Top-K Read** admission, **Entity Data Keyset Page** admission, **Change Log Sequence Page** admission, Whole-Set Read exemptions, MCP mirroring, and Console list-footer rules.

It does not define Job/log retention, Catalog Sample row peeks, or Controlled Query row caps.

Related boundaries:

- HTTP failures: `docs/conventions-errors.md`
- Instants: `docs/conventions-time.md`
- Console list chrome: `docs/ui-console-layout.md`
- Per-endpoint defaults and filters: the matching `docs/api-contracts-*.md`

## 2. Offset Page

HTTP collection lists use this envelope by default. Catalog Search (§4.1), Entity Data keyset queries (§4.2) and the entity change-log list (§4.3) have separate envelopes. Omitting `limit` and `offset` applies the endpoint defaults and still returns all four fields.

```json
{
  "items": [],
  "total": 0,
  "limit": 50,
  "offset": 0
}
```

| Field | Rule |
| --- | --- |
| `items` | The page of resources |
| `total` | Count of the **filtered** set (not the unfiltered table) |
| `limit` | Page size actually applied (echo of the request, after defaulting) |
| `offset` | Skip actually applied (echo of the request, after defaulting) |

Query parameters:

| Param | Rule |
| --- | --- |
| `limit` | Integer ≥ 1; endpoint declares default and max |
| `offset` | Integer ≥ 0; default 0 |

The convention owns param names, envelope keys, the ordering guarantee, and the requirement that every Offset Page endpoint declare a max `limit`. Default and max `limit` stay per endpoint and are documented in that endpoint's API contract.

`total` is a real count of the filtered set (`COUNT(*)` on the same predicates, or `len` of the filtered in-memory set). Do not compute `total` by loading every row. Do not rename it `total_count`.

Entity Data offset queries and their MCP counterpart `query_rows` have one exception to mandatory counting. They add `has_more` and return a numeric `total` only for `total_mode: exact`. Otherwise `total` is null. See `docs/api-contracts-entity-data.md` §7 for the optional estimate and count modes.

Pagination bounds the **response**. It does not bound the table. A clock-appended stream (Jobs) still grows; retention is a separate mechanism.

An `offset` past the end of the filtered set is still `200`. The envelope returns empty `items` and the same `total`; it is not a `404` and it is not an error.

## 3. Total Ordering

An Offset Page requires a deterministic total order. `offset > 0` is undefined without it.

Newest-first lists order by `created_at DESC, id DESC` (or the equivalent durable primary key). Name-ordered lists include an `id` tiebreaker. Catalog search keeps its documented rank order, then a locator/`id` tiebreaker.

## 4. Cursor Page

A **Cursor Page** is `{ "items": [...], "limit": L, "next_cursor": null | "…" }`. It is admitted only for an immutable, append-only, high-volume event log that has no jump-to-page requirement.

Today that is exactly `GET /audit/events`. New endpoints must not choose a Cursor Page without an ADR that names the admission.

### 4.1 Top-K Read

A **Top-K Read** is `{ "items": [...], "limit": L, "offset": O, "rank_mode": "vector" | "lexical", "truncated": false }`. It has no `total`. `limit` / `offset` slice a declared window. `truncated` is true when that window has rows beyond this slice. An `offset` past the window is `200` with empty `items`.

It is admitted only for Catalog Search (ADR 0043). New endpoints must not choose a Top-K Read without an ADR that names the admission.

### 4.2 Entity Data Keyset Page

An **Entity Data Keyset Page** is `{ "items": [...], "limit": L, "next_after_row_id": null | N }`. It is admitted only for **Entity Data API** query keyset mode (`docs/api-contracts-entity-data.md`, ADR 0051). It is not a Cursor Page and not a serving opaque cursor. New endpoints must not reuse this envelope without an ADR that names the admission.

### 4.3 Change Log Sequence Page

A **Change Log Sequence Page** is `{ "items": [...], "limit": 50, "next_cursor": null | "<opaque>" }`. It has no `total` and no `offset`. `limit` is 50 visible events. `next_cursor` is an integrity-protected opaque continuation bound to the caller, the Entity, the query, and an expiry of 60 seconds, the signed access-context lifetime. The query binding includes the business-key lookup and the version-qualified row lookup. It is present when further candidates may remain, including when `items` is empty or shorter than 50. Null means the requested range is exhausted. The next request sends it as `cursor` and repeats the same query. A blank, tampered, expired, or rebound cursor, including one that omits or changes those lookup fields, is `422 REQUEST_INVALID` and does not reveal a position. A lookup the list cannot answer is `422 ENTITY_CHANGE_LOG_QUERY_UNSUPPORTED`, not a null cursor and not an empty exhausted page. A database error, including the platform statement timeout, is an error response, not a null cursor. The envelope does not promise noninterference, a measured time window, or a measured scan budget. This page does not add an identity index and does not claim the production indexed access path.

It is admitted only for `GET /entities/{id}/change-log` (`docs/api-contracts-entity.md` §4.9). It is not an **Offset Page**, not a **Cursor Page**, and not an **Entity Data Keyset Page**. New endpoints must not reuse this envelope without an ADR that names the admission.

## 5. Whole-Set Read

A Whole-Set Read is not a page. It is a composite configuration document bounded by platform definition, not by data volume. Keys are not `items`:

| Endpoint | Envelope key |
| --- | --- |
| `GET /console/navigation` | `sections`, `utilities` |
| `GET /console/module-identities` | `modules` |
| `GET /permissions` | `items` (fixed Permission catalog) |
| `GET /settings` | `parameters` |

Do not rewrite these as Offset Pages.

## 6. MCP

MCP list tools that correspond to an Offset Page HTTP list use the same fields: `limit`, `offset`, and a result carrying `items`, `total`, `limit`, `offset`. They do not invent a second envelope. Catalog Search tools use the **Top-K Read** envelope (no `total`).

MCP list tools clamp out-of-range `limit` / `offset` to the documented default and max and echo the applied values. HTTP Offset Page lists reject the same inputs with `422 REQUEST_INVALID`.

Catalog Sample and Controlled Query are row peeks, not collection lists. They keep `has_more` (heuristic) and do not add `total`.

## 7. Console

Paged Management Console tables use one footer: `ListPager` (`frontend/src/components/display/ListPager.tsx`), composed by `ListTable` (`docs/ui-console-layout.md`). The Entity data browser requests `total_mode: exact` for this footer. Count text always renders; page numbers render only when there is more than one page. `ListTable` disables paging while the first page is loading or existing rows are refreshing. Filter controls stay in the content toolbar. Do not hand-roll prev/next buttons for an Offset Page. Catalog Columns uses the same Console module through an in-memory Offset Page adapter over the object payload; it is not an HTTP Offset Page. The entity change-log list is a **Change Log Sequence Page** (§4.3). It has no total and does not jump to a page number, so it does not use `ListTable` or `ListPager`. Older is shown when `next_cursor` is present, including when `items` is empty. The empty-history sentence is only the first page of an exhausted range. A continuation page that is empty, and a later page that is exhausted and empty, do not use that sentence. A rejected cursor shows the problem message and does not request another page by itself.

Pickers that need a closed option set (role Select, Source Select) fetch one page at that list's documented max `limit`. They are not a second envelope.

## 8. Forbidden

1. A collection list that pages with `{ "items": [...] }` only.
2. Returning `total` / `limit` / `offset` only “when pagination params are used”.
3. A third envelope (`has_more` on a collection list outside the Entity Data exception in §2, `total_count`, cursor without §4 admission, Top-K Read without §4.1 admission, Entity Data Keyset Page without §4.2 admission, Change Log Sequence Page without §4.3 admission).
4. Newest-first Offset Pages ordered by `created_at` without an `id` (or equivalent) tiebreaker.
5. Computing Offset Page `total` by materializing every filtered row.
6. A default `limit` with no documented max cap.
7. Treating page bounds as Job/log retention.
8. A new collection list that returns `{items}` only (Whole-Set Reads in §5 are the exception).

## 9. Implementation Entry

- HTTP params and envelope: `backend.core.pagination` (`page_params`, `PageBounds`, `OffsetPage`). Named catalog/source bounds live next to `page_params`; HTTP and MCP import the same names. MCP clamps out of range; HTTP rejects with `422`.
- Console: `frontend/src/lib/pagination.ts`, `frontend/src/lib/paged-list-session.ts`, `frontend/src/lib/list-state.ts`, `frontend/src/hooks/usePagedList.ts`, `frontend/src/hooks/useConsolePagedList.ts` (HTTP lists; binds Refine notification through `onError`), `frontend/src/components/display/ListTable.tsx` (binds the session; composes `ListPager`). A `resetDeps` change reloads from page 1 even when the session is already on page 1 (a local adapter with a stable `fetch` relies on that).
- See [`docs/modules.md`](modules.md) and [`docs/backend-layout.md`](backend-layout.md).

## 10. Non-Goals

- Job or log retention / pruning.
- Catalog Sample and Controlled Query row peeks (`has_more`, `query_max_rows` **System Parameter**).
- Migrating `GET /audit/events` off Cursor Page.
- A global page-size number imposed on every endpoint.
