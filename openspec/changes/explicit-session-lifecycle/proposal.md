# Proposal

## Why

Gateway routes depend on garbage collection to stop synchronous Bloomberg sessions, and cleanup can raise after failed construction. Issue #16 also identifies session accumulation under load; bounded reuse addresses that risk without creating a session for each synchronous request.

## What Changes

- Give the gateway explicit ownership of a bounded, per-process pool of synchronous sessions. Lease each session exclusively, reuse it only when safe, and stop discarded and shutdown sessions deterministically.
- Replace issue #16's stop-after-each-request criterion with exclusive bounded reuse and deterministic disposal. Retain safe cleanup after failed construction and regression coverage for repeated route calls.
- Preserve existing field and bulk results on incomplete responses, but invalidate the abandoned session before any subsequent request can use it.
- Bound stalled field, bulk, and field search receives, including empty partial responses. End field search, historical, and BQL receives promptly on terminal session events.
- Quarantine pooled slots after an unconfirmed receive-abort stop, even if lease cleanup later confirms stop.
- Discard synchronous sessions after a failed service open without changing the current response. Release pooled route leases before JSON serialization.
- Keep per-fetch intraday session ownership unchanged. Index intraday routes lease a synchronous session only for member lookup.
- Keep stock report leases scoped to Bloomberg calls, and validate missing index arguments before checkout. Keep forwarded request options separate from internal receive controls.
- Expose pool size and checkout wait settings. Preserve existing HTTP contracts; report checkout exhaustion through the route's existing connection-error handling.

## Capabilities

### New Capabilities

- `session-lifecycle`: Exclusive leases, safe reuse, bounded checkout, and deterministic cleanup of synchronous gateway sessions.

### Modified Capabilities

None. Existing request timeout, validation, and environment-selection requirements still apply.

## Impact

Gateway route wiring, `BloombergApi`/`ApiBB`, reference event consumption, startup and shutdown wiring, runtime documentation, and fake-session tests. No new dependency, shared intraday session, request demultiplexer, or standalone script migration.
