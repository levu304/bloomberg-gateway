# Design

## Context

See proposal.md Why. Current state: `process_intra` polls `handler.bEnd` with `asyncio.sleep(0)` and returns prices from `finally`, which swallows all exceptions and cancellation. Both handlers duplicate the `SESSION_STATUS`/`SERVICE_STATUS`/`RESPONSE` handling. Failure-message names already exist in the codebase (`process.py` `processGenericMessage`, and the `Names` constants in the `blpapi` stub). Lightweight C4-inspired view (format/rigor assumption recorded per c4-diagrams gate; user not asked during propose):

```
[HTTP caller] --> [blp1.get_intraday_data] --gather(return_exceptions=True)--> [process_intra]
                                                                                  |
                                                              deadline + terminal state
                                                                                  v
                                                              [Tick/Bar handler] <-- blpapi events (sync callback)
```

Boundaries: `app.py` and `blp1.py` contracts unchanged; all new behavior lives in `async_handler.py`. `blp1` gather already logs and drops per-ticker exceptions, so raising inside `process_intra` does not change route behavior for successful tickers.

## Goals / Non-Goals

**Goals:**
- Bound every intraday fetch by a monotonic deadline.
- Fail fast on terminal session/service failures instead of waiting out the deadline.
- Preserve session cleanup (`stop()`) on success, failure, deadline, and cancellation.

**Non-Goals:**
- No HTTP-exposed timeout parameter (no `INTRADAY_ALLOWED_KEYS` change).
- No refactor of the duplicated tick/bar handlers into a shared base.
- No change to `responseError` handling: a `RESPONSE` already terminates the fetch and returns collected prices.

## Decisions

### D1: Monotonic deadline inside the existing poll loop

`process_intra` computes `deadline = time.monotonic() + timeout` and checks it each `sleep(0)` iteration; expiry raises `TimeoutError`.

- Why: handlers mutate plain attributes (`bEnd`) from sync blpapi callbacks today; a monotonic check in the existing loop follows that thread model with no new async plumbing.
- Alternative rejected: `asyncio.wait_for` around the fetch. Cancellation still hits the `finally`-return swallow, so the restructure (D3) is required anyway, and per-ticker timeouts inside `blp1` gather would not be covered.
- Alternative rejected: `asyncio.Event` signaling from handlers. Cross-thread `Event.set()` from blpapi callback threads adds synchronization risk for no benefit at this scale.

### D2: Fail-fast terminal state in both handlers

On `SESSION_STATUS` with `SessionStartupFailure`/`SessionTerminated`, and on `SERVICE_STATUS` with `ServiceOpenFailure`, each handler records an error (e.g. `handler.error`) and sets `bEnd`. Check the failure message type before the correlation-id guard, so a failure message cannot raise `IndexError` on `correlationIds()[0]` and mask the terminal state.

- Why: mirrors the failure names already classified in `process.py:131-138`; keeps the file-local `blpapi.Name("...")` literal style used by both handlers.
- Alternative rejected: deadline-only. Bounded, but every connection failure burns the full deadline per ticker.
- Alternative rejected: shared handler base class to de-duplicate. Out of scope; surgical change matches existing duplication.

### D3: Restructure exit so errors propagate

Remove `return` from `finally`. `finally` only calls `session.stop()`. After the loop: if the handler recorded an error, raise `ConnectionError`; return prices only on the `RESPONSE` path. Deadline expiry raises `TimeoutError` (D1); caller cancellation propagates as `CancelledError`.

- Why: return-in-`finally` currently swallows `TimeoutError`/`CancelledError` alike; any in-loop raise would be eaten. Start-failure path stays as-is: `startAsync()` false raises `ConnectionError` before the `try`, `stop()` not called (existing test pins this).

### D4: Explicit internal `timeout` parameter, default 60 seconds

`process_intra(..., timeout: float = 60.0)`. The value is consumed by `process_intra` only and never forwarded to handler constructors (tick constructor takes no `**kwargs`; bar forwards `**kwargs` to Bloomberg elements). Validate at function entry, before creating a Bloomberg session: non-positive or non-finite timeouts raise `ValueError`. `NaN` defeats the deadline comparison, and positive infinity makes the deadline unreachable. The default and HTTP behavior stay unchanged.

- Why: explicit parameter over the existing `kwargs.pop` pattern, so the forwarding trap cannot recur; internal-only keeps `app.py`/`overrides.py` untouched.
- Alternative rejected: HTTP query parameter. Adds allowlist, parsing, and bound validation for a tuning knob with no current consumer.
- Assumption: 60s default. No latency evidence exists in the repo; the number is a placeholder to validate against production intraday latency at apply time (see Open Questions).

## Risks / Trade-offs

- [Default 60s too low for legitimately long windows] → Mitigation: internal kwarg permits per-call override without deploy; validate against production p99 latency before enabling broadly, adjust constant if needed.
- [Raising discards partial prices already collected] → Mitigation: accepted semantics (user-selected during explore); failure is now distinguishable from a legitimately empty result, which silent partials were not.
- [Failure message shape differs (missing correlation ids)] → Mitigation: D2 checks message type before correlation access; covered by fake-session tests.
- [Busy poll with `sleep(0)` remains] → Trade-off: deadline check adds negligible cost; replacing the spin with event waiting is deferred (D1 alternatives).

## Migration Plan

Code-only change; no schema, data, or API migration. Ship `async_handler.py` plus tests. Rollback: revert the change; behavior returns to unbounded wait (the bug), so rollback only for a confirmed regression such as deadline-too-low false positives, which can alternatively be fixed by raising the default.

## Open Questions

- What is production intraday tick/bar p99 latency, and does the 60s default clear it with margin? Deferrable: spec requires only a bounded default, and D4 makes the value a one-line constant change.
