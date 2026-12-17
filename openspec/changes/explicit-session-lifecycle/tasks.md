# Tasks

## 1. Explicit lifecycle and receive safety

- [x] 1.1 Add explicit wrapper cleanup, guarded finalization, and fresh native sessions after invalidation. Treat a native stop that raises or returns `False` as a stop failure. Replace GC-dependent expectations in `tests/test_core.py` with checks for repeated close, never-started cleanup, partial construction, and stop failures (exception and `False` return) without error masking.
- [x] 1.2 Complete receive safety across pooled synchronous readers. Invalidate field search if send, receive, or parsing raises before final response processing completes; preserve the original error. Test a partial field-search response that fails parsing with unread events queued, then verify the next checkout uses a fresh native session after confirmed stop. End field/bulk `rec_events` iteration immediately on terminal request or session events; test partial rows followed by each terminal event, assert no further poll, retain existing result shapes, and verify the session is discarded. Keep existing timeout and chained-index regression coverage.
- [x] 1.3 Mark a session invalidated when native start raises or reports not started, and require a confirmed stop before creating a replacement after invalidation. Treat a native stop returning `False` as unconfirmed. Add scripted tests for pooled reuse after failed start and refresh stop failure caused by an exception or `False` return.

## 2. Pool and settings

- [x] 2.1 Add the lazy, exclusive pool with bounded waits and shutdown. Use fake sessions and synchronized threads to verify reuse, capacity under contention, checkout timeout, factory failure, single release, shutdown races, and quarantine on failed stop.
- [x] 2.2 Resolve and document both pool settings in the environment example and runtime docs. Test missing, valid, and invalid settings and verify module imports start no Bloomberg sessions.
- [x] 2.3 Carry factory-failure stop confirmation to pool accounting so unconfirmed cleanup after native session creation quarantines the slot. Add pool tests.

## 3. Gateway integration

- [x] 3.1 Wire synchronous routes and `/getInfo` through the pool, preserving response status and body shapes. Extend route fakes to check repeated calls, validation failures, checkout exhaustion, work exceptions, and release after serialization failures.
- [x] 3.2 Keep direct intraday calls out of the pool and release index lookup leases before fan-out. Capture independent session configuration inside the lookup lease or use a dedicated transient wrapper; do not call or read the released pooled wrapper during fan-out. Test both index routes with a blocked intraday fetch, assert a synchronous caller can use the released slot, and assert fan-out does not depend on the released wrapper remaining idle or healthy; preserve existing per-fetch timeout and cancellation tests.
- [x] 3.3 Close the pool from the serving lifecycle. Verify an orderly shutdown rejects new leases, stops idle sessions, and disposes of outstanding leases on return; confirm the deployed entrypoint invokes that lifecycle on normal termination.

## 4. End-to-end verification

- [x] 4.1 Rerun the repo's existing fake-backed quality gates, including the receive-safety regressions in 1.2. Verify repeated mixed route traffic maintains the configured synchronous cap, never reuses a poisoned session, and quarantines slots when a native stop returns `False`.
- [x] 4.2 Before enabling in production, record authorized terminal measurements for cold/warm latency, checkout saturation, simultaneous session headroom, native stop behavior, and orderly shutdown. Use results to confirm defaults or document a deployment override and rollback trigger.

## 5. PR #67 review follow-ups

- [x] 5.1 Reject lease handoff when shutdown closes the pool during native creation. Test with a blocked factory and start shutdown before unblocking it. Verify no lease or request escapes, confirmed stop frees the reservation, and a false return or exception quarantines the slot. Retain active-lease shutdown coverage.
- [x] 5.2 Restore missing-`indices` validation before checkout for `/getIndexBar` and `/getIndexTick`. Test both routes for the exact existing JSON error, with no checkout or fan-out.
- [x] 5.3 Reject wait settings above `threading.TIMEOUT_MAX`. Test that the limit is accepted, an above-limit value falls back to one second, and checkout exhaustion with the fallback takes the existing connection-error path. Rerun the fake-backed quality gates after 5.1-5.3 are implemented.

## 6. PR #68 review follow-ups

- [x] 6.1 Isolate the internal abnormal-completion hook from forwarded reference options. Test both synchronous index reference routes with `on_abnormal` supplied, complete fake responses, and verify normal results and healthy pool reuse. Retain abnormal receive coverage.
- [x] 6.2 Validate missing `indices` before checkout on the three synchronous index routes. Test exact status and JSON body with an unavailable pool and assert checkout is never called. Retain intraday validation coverage.
- [x] 6.3 Narrow `/getInfo` leases to its bond and reference Bloomberg calls. With a one-slot fake pool and a blocked FireAnt response, verify another request can acquire the slot after bond lookup. Verify lease release on Bloomberg errors and preserve existing successful report output.
- [x] 6.4 Run the fake-backed quality gates after 6.1-6.3 and record results before requesting review.

## 7. PR #69 review follow-ups

- [x] 7.1 Invalidate pooled sessions when a synchronous native service open returns false or raises. Cover field search, reference field and bulk data, historical data, and BQL. Preserve existing results and errors without retry. Test fresh checkout after confirmed stop and quarantine after unconfirmed stop.
- [x] 7.2 Release synchronous route leases before JSON serialization. With a one-slot pool and blocked serialization, verify another checkout succeeds. Verify successful response status and JSON body stay unchanged and serialization failures leave no lease held.

## 8. PR #70 review follow-ups

- [x] 8.1 Bound non-progress in `rec_events`. Test field and bulk reads with partial rows followed by unrelated events or empty partial responses. Verify the exact cutoff, reset on a row-yielding partial, unchanged timeout limit, preserved result shapes, and fresh checkout from a one-slot pool after confirmed stop.
- [x] 8.2 End field search, historical, and BQL receives immediately on session termination or startup failure. Test both messages for each reader, with no extra poll, unchanged connection-error response shape, and no return of the invalidated session to idle.
- [x] 8.3 Run the existing fake-backed quality gates after 8.1 and 8.2. Retain coverage for confirmed stop, quarantine, and chained index requests. Record results before requesting another review.

## 9. PR #71 review follow-up

- [x] 9.1 Commit the lease grant under the same condition lock as the shutdown check in `SessionPool.acquire()`; keep native start and stop outside the lock. Add a synchronized test at the grant boundary, not only inside the factory. Verify that shutdown winning prevents checkout and preserves stop accounting, while the grant winning defers cleanup until release. Run the session pool tests.

## 10. PR #72 review follow-up

- [x] 10.1 In `SessionPool.acquire()`, enforce the original monotonic deadline after each condition wait and before taking an idle session or reserving capacity. Preserve the immediate checkout attempt, shutdown precedence, and factory execution outside the lock.
- [x] 10.2 Add deterministic regression coverage for late return to idle and late release of capacity for creation. Advance a controlled clock past the deadline before the waiter rechecks capacity. Assert the existing exhaustion error and verify a later checkout can use the available capacity. Run the session pool tests before requesting review.

## 11. PR #72 quarantine finding

- [x] 11.1 Add a one-slot pool regression for each refresh stop failure: `False` and exception. Configure a later cleanup stop to succeed if attempted. Verify the refresh error survives, no replacement is created, the slot stays quarantined after release, and checkout reports exhaustion.
- [x] 11.2 Carry the failed refresh stop outcome into pool release so later cleanup success cannot restore capacity. Preserve standalone retry behavior and keep native cleanup outside the pool lock.
- [x] 11.3 Run the new regression cases, existing standalone refresh tests, and the fake-backed suite. Record results before requesting review.

## 12. PR #73 review follow-ups

- [x] 12.1 Add one-slot field search regressions for 21 empty partials and for a row-producing partial after 20 non-progress events. Assert no poll after the abort, the existing connection error, and fresh checkout after confirmed stop.
- [x] 12.2 Update field search to count empty partials as non-progress, reset on added rows, and retain the independent timeout limit.
- [x] 12.3 Add one-slot receive-abort regressions for field search and the shared historical/BQL reader. Cover `False` and exception on the first stop followed by successful cleanup. Assert the original error, quarantine, checkout exhaustion, and no replacement.
- [x] 12.4 Retain the unconfirmed receive-abort stop outcome through lease release. Use the existing quarantine mechanism, preserve standalone stop retries, and keep native cleanup outside the pool lock.
- [x] 12.5 Run the new regression cases, existing refresh and shutdown tests, and the fake-backed suite. Record results before requesting review.

## 13. PR #74 interruption follow-up
- [x] 13.1 Add one-slot regressions for an interruption after field/bulk native send submission and during historical/BQL receive. Assert the original interruption propagates unchanged, unread events do not reach the next borrower, and confirmed stop permits a fresh checkout. Cover unconfirmed stop and assert quarantine prevents replacement.
- [x] 13.2 Invalidate on interruptions from send attempt through final response processing. Preserve existing ordinary exception handling and keep healthy sessions reusable after unrelated errors outside that window.
- [x] 13.3 Run the new regressions and fake-backed suite. Record results before requesting review.
