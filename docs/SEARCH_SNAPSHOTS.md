# Repository search snapshots

For stable pagination, send `search_snapshot=true` with offset 0 to
`POST /api/search` or `local_ai_repo(action="search")`. The response contains
an opaque `search_revision`. Send it as `expected_revision` with the same root,
query, search mode, hints, and execution budget on subsequent requests. Use
`next_offset` for the next page. Page size may change.

The Hub stores one ordered result set in a bounded in-process cache. It holds
up to 200 results and 4 MiB per snapshot, with 16 entries and a 120-second TTL.
Eviction or restart can expire a token sooner. An oversized snapshot returns
`search_snapshot_unavailable`. An expired token or changed request returns HTTP
409 with `search_snapshot_expired` or `search_revision_mismatch`. Restart at
offset 0 to get a new snapshot. Root authorization is checked on every page.

When `continuation_unavailable=true`, the bounded result set ended before the
source could establish complete coverage. Legacy offset-only requests remain
available and can change between calls. A snapshot preserves the returned search
results, not the current contents of the underlying files.
