# Design

## Context

See `proposal.md` for motivation. The gateway creates an `ApiBB` per route. The synchronous readers in `Bloomberg_API/blp1.py` and `Bloomberg_API/process.py` consume responses from the session queue without routing them by request ID. The production entrypoint serves 27 threads. Intraday fetches use separate callback sessions in `Bloomberg_API/async_handler.py`.

## Goals / Non-Goals

**Goals:** Keep one consumer per synchronous session; separate request ownership from session ownership; preserve the HTTP and timeout contracts.

**Non-Goals:** Multiplex one session, cap intraday fan-out, change report assembly, or redesign request deadlines.

## Decisions

### One pool per serving process

```text
HTTP callers
    |
    v
+-- Gateway process --------------------------------------------------+
| Routes / stock report                                               |
|   | synchronous calls              | awaited tick/bar work         |
|   v                                v                               |
| Exclusive lease pool               Per-fetch intraday handlers      |
|   |                                |                               |
| Synchronous BloombergApi sessions  Separate callback sessions       |
+---|--------------------------------|-------------------------------+
    v                                v
    Bloomberg Desktop API            Bloomberg Desktop API (same host)
```

The process owns one lazy pool. An exclusive lease covers the complete synchronous send/receive exchange. For `/getInfo`, lease separately for the bond BQL lookup and the reference data lookup. Release each lease on return or error; pass results, not the leased wrapper, back to report orchestration. A route-scoped lease would let FireAnt latency consume Bloomberg capacity. Index intraday routes end their lookup lease before fan-out. Before releasing the lookup lease, an index intraday route captures only independent session configuration or creates a dedicated transient wrapper. After release, fan-out must not call or read the pooled wrapper, because another checkout may own it, invalidate it, or the pool may close it. Direct intraday routes keep their current transient wrapper, explicitly closed by its owner; the pool cap does not cover that unstarted wrapper or active intraday sessions. Choose a pool over a singleton lock to avoid serializing all synchronous work, and over demultiplexing to retain existing response readers.

### Release based on request completion, not HTTP outcome

Materialize each pooled route's Bloomberg result within the lease, then release before JSON serialization. Serialization does not use the native session and must not consume pool capacity. Keep existing response status and body behavior.

Return a session only if every sent request ended cleanly and no session failure invalidated it. A pre-send validation failure does not poison a healthy session. For field search, track completion from the send attempt through processing the final response. If send, receive, or parsing raises before completion, invalidate the session and propagate the original exception. The lease then handles disposal. Existing field search and historical/BQL abort paths still stop before raising. In `rec_events`, invoke the abnormal-completion hook and return immediately on a terminal request or session event. Keep rows already yielded and preserve existing field and bulk return shapes. Do not infer health from a returned list or caught exception. If a composite operation proceeds, it must obtain a fresh session before another send. Preserve the existing service-open error result; no auto-retry of a sent request.

Guard each synchronous request from the native send attempt through final response processing. If an interruption such as `KeyboardInterrupt` escapes before completion, invalidate the session and re-raise the same interruption. Preserve existing `Exception` handling. Do not infer health from the exception passed to lease exit: an unrelated error after completion does not poison a healthy session. Leave disposal to lease release and retain existing confirmed-stop and quarantine behavior.

Treat a false return or exception from synchronous service open as uncertain session health, even before any request is sent. Mark the session invalidated and preserve the current operation's result or exception. Do not retry the failed call. Lease release owns disposal and applies the existing confirmed-stop or quarantine rules.

Bound non-progress in `rec_events` using the historical/BQL counter pattern: count non-timeout events without a final response or a row-yielding partial response, reset on a row-yielding partial, and invoke the abnormal-completion hook on the 21st counted event. Return already collected rows. Keep the existing timeout count independent. A checkout timeout alone cannot free a stuck lease. An absolute receive deadline would also cut off requests that are still making progress; this change adds neither a deadline nor a setting.

For field search and the shared historical/BQL reader, detect `SESSION_TERMINATED` and `SESSION_STARTUP_FAILURE` before counting the event as non-progress. Use each reader's guarded abort path to invalidate and attempt stop before raising `ConnectionError`. Do not poll again or retry the request. For field search partials, compare the row count before and after parsing. Only an added row resets the non-progress counter; empty partials count toward the same 21-event limit. Keep the timeout counter independent.

Use a fresh native session after stop, not restart-in-place. Bloomberg's [Session reference](https://bloomberg.github.io/blpapi-docs/python/3.25.7/_autosummary/blpapi.Session.html) documents a one-start limit; the repo pins a newer SDK, so verify the deployed runtime contract during rollout. Standalone wrappers keep explicit close plus a guarded finalizer for legacy callers; pooled ownership never depends on finalization. A failed native start counts as invalidation, so a never-started session never returns to idle. Replacement after invalidation creates the fresh session only once the old stop is confirmed; an unconfirmed stop raises instead of replacing. Bloomberg `Session.stop()` reports success as a boolean. Only `True` without raising confirms stop; an exception or `False` result is an unconfirmed stop. Cleanup and replacement paths must log the failure, leave the wrapper unusable, block replacement, and cause the pool to quarantine the slot. Fake sessions must model the boolean result, including `False` outcomes, rather than treating every no-raise stop as success.

For a pooled wrapper, retain an unconfirmed refresh or receive-abort stop outcome until lease release. Use the existing quarantine mechanism rather than infer capacity from the final `close()` result alone. A cleanup attempt may still confirm native stop, but it cannot clear the quarantine or mask the original error. Keep native cleanup outside the pool lock. Keep standalone retry behavior separate: a later standalone `start()` may retry stop, but cannot create a replacement before confirmation.

Keep the abnormal-completion hook separate from forwarded request options in field and bulk reads. Pass internal inputs positionally and expose the hook as positional-only so forwarded keywords cannot bind it. Preserve existing override handling; do not introduce a new route-wide option policy for this fix.

### Small, bounded coordination surface

Use one process-local condition and idle collection. Track reservations, leases, idle entries, and quarantined slots under the condition. Do not run native start/stop or read events while holding the pool lock. Use one monotonic deadline for waiting on capacity; it is not an SDK startup or request deadline. Release once, even when constructor, body, or cleanup fails. A reserved slot returns to capacity if no native session was created. Factory failures report whether a native session was created and whether its stop was confirmed; the pool frees the reserved slot only when no native session exists or after a confirmed stop, and quarantines it otherwise. A failed or unconfirmed stop quarantines the slot rather than allowing a replacement to exceed the cap. Log quarantine and require process restart to recover that capacity.

Use `BLOOMBERG_SYNC_POOL_SIZE` (positive integer; default `2`) and `BLOOMBERG_SYNC_POOL_WAIT_SECONDS` (positive finite seconds no greater than `threading.TIMEOUT_MAX`; default `1`). Reject larger waits during settings resolution so checkout cannot overflow the condition wait. Follow existing environment precedence. Checkout raises `ConnectionError` inside existing route error boundaries.

Keep the immediate attempt to reuse an idle session or reserve capacity. After any condition wait, check shutdown first, then check the original monotonic deadline under the same lock before either kind of grant. A wakeup is not a grant: checking capacity first would let a late release satisfy an expired checkout. Do not charge native startup against the capacity wait after a reservation is granted.

After native creation succeeds, check the closed state and create the lease in the same condition-lock critical section. Lease creation under that lock commits the grant; the caller may resume after shutdown starts. A reservation is not an active lease until the grant commits. If shutdown wins, stop the new session outside the lock, use the same confirmed-stop or quarantine accounting as for discarded sessions, and raise `ConnectionError` without returning a lease. Pool shutdown is explicit from the serving lifecycle: reject new acquisitions, wake waiters, stop idle sessions, and dispose of active leases on return. Wire orderly termination for the deployed entrypoint; an exit hook alone is not the shutdown contract.

All five index handlers that accept `indices` validate that the list is nonempty before checkout. Keep the existing HTTP status and JSON error so pool availability cannot change the response to a missing argument. Retain wrapper validation for direct callers.

## Risks / Trade-offs

- Slow Bloomberg calls can occupy slots. Separate report leases incur a second checkout and may use different healthy sessions. Measure checkout wait and saturation before changing defaults.
- A stop failure reduces capacity. Log the cause and alert operators during rollout; do not reuse the session or hide a primary request error.
- Synchronous lookup and checkout can hold an async route's thread. Keep leases out of intraday awaits and measure contention; do not introduce a dispatcher or executor redesign here.
- A process cap is not a terminal-wide cap. Count serving processes and existing intraday fan-out before tuning. Forced process kill cannot guarantee cleanup.

## Migration Plan

No data migration. Validate fake-backed isolation and shutdown first, then compare cold and warm latency, session counts, and checkout saturation against the current gateway on an authorized Bloomberg terminal. Verify orderly termination in the deployed process model. Tune settings only from observed terminal headroom. Roll back by redeploying the prior version; setting pool size to one serializes work and is not rollback.
