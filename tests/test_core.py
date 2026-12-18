"""Behavioral characterization tests for core Bloomberg modules.

Local scriptable fakes only; ``tests/conftest.py`` is unchanged. Tests pin
current observable behavior, including known bugs (cited by issue number).
"""

import asyncio
import gc
import json
import logging
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Mapping
from datetime import datetime
from typing import Any, ClassVar, Optional, Union, cast

import blp1 as blp1_module
import blpapi
import numpy as np
import pandas as pd
import pytest
from async_handler import IntradayBarEventHandler, IntradayTickEventHandler, process_intra
from process import (
    checkFailures,
    elemValue,
    printContactSupportMessage,
    process_ref,
    processGenericMessage,
    processMiscEvents,
    rec_events,
)
from pytz import timezone as pytz_timezone
from session_pool import SessionPool
from stock_info_1 import StockInfoReportGenerator

# --- Local scriptable fakes -------------------------------------------------


class ScriptedElement:
    """Element-tree node carrying a name, value, children, and flags."""

    def __init__(
        self,
        name: str,
        value: Any = None,
        children: Optional[Iterable["ScriptedElement"]] = None,
        *,
        is_array: bool = False,
        is_null: bool = False,
        value_error: bool = False,
        value_as_string_error: bool = False,
    ) -> None:
        self._name = name
        self._value = value
        self._children: list[ScriptedElement] = list(children) if children else []
        self._is_array = is_array
        self._is_null = is_null
        self._value_error = value_error
        self._value_as_string_error = value_as_string_error
        self.set_calls: list[tuple[str, Any]] = []

    def name(self) -> blpapi.Name:
        return blpapi.Name(self._name)

    def getValue(self) -> Any:
        if self._value_error:
            raise ValueError("scripted getValue failure")
        return self._value

    def getValueAsString(self) -> str:
        if self._value_as_string_error:
            raise ValueError("scripted getValueAsString failure")
        return "" if self._value is None else str(self._value)

    def getElementAsString(self, elem_name: Any) -> str:
        return self.getElement(str(elem_name)).getValueAsString()

    def hasElement(self, elem_name: str) -> bool:
        elem_name = str(elem_name)
        return any(child._name == elem_name for child in self._children)

    def getElement(self, elem_name: str) -> "ScriptedElement":
        """Return matching child, or fabricate an empty null element if absent.

        Deliberate fake choice: missing-child access cannot crash here, so
        missing-element production paths need explicit pins (see
        ``test_process_ref_missing_security_element_…``).
        """
        elem_name = str(elem_name)
        for child in self._children:
            if child._name == elem_name:
                return child
        return ScriptedElement(elem_name, is_null=True)

    def elements(self) -> Iterator["ScriptedElement"]:
        return iter(self._children)

    def values(self) -> Iterator["ScriptedElement"]:
        return iter(self._children)

    def __iter__(self) -> Iterator["ScriptedElement"]:
        return iter(self._children)

    def isArray(self) -> bool:
        return self._is_array

    def isNull(self) -> bool:
        return self._is_null

    def appendElement(self) -> "ScriptedElement":
        child = ScriptedElement("")
        self._children.append(child)
        return child

    def setElement(self, elem_name: str, value: Any) -> None:
        elem_name = str(elem_name)
        self.set_calls.append((elem_name, value))
        self._children.append(ScriptedElement(elem_name, value))


def el(
    name: str,
    value: Any = None,
    children: Optional[Iterable[ScriptedElement]] = None,
    *,
    is_array: bool = False,
    is_null: bool = False,
    value_error: bool = False,
    value_as_string_error: bool = False,
) -> ScriptedElement:
    return ScriptedElement(
        name,
        value,
        children,
        is_array=is_array,
        is_null=is_null,
        value_error=value_error,
        value_as_string_error=value_as_string_error,
    )


def element_from(spec: Mapping[str, Any]) -> ScriptedElement:
    """Build an element tree from nested dicts/lists.

    Spec keys: ``name``, ``value``, ``null``, ``array``, ``children`` (a list
    of specs, or a mapping of child name to value/spec/list),
    ``value_error``, ``value_as_string_error``.
    """
    children: list[ScriptedElement] = []
    raw_children = spec.get("children", [])
    if isinstance(raw_children, Mapping):
        for child_name, child_raw in raw_children.items():
            children.append(_element_from_entry(str(child_name), child_raw))
    elif isinstance(raw_children, list):
        for item in raw_children:
            if isinstance(item, ScriptedElement):
                children.append(item)
            elif isinstance(item, Mapping):
                children.append(element_from(item))
            else:
                children.append(ScriptedElement("", value=item))
    return ScriptedElement(
        str(spec.get("name", "")),
        spec.get("value"),
        children,
        is_array=bool(spec.get("array", False)),
        is_null=bool(spec.get("null", False)),
        value_error=bool(spec.get("value_error", False)),
        value_as_string_error=bool(spec.get("value_as_string_error", False)),
    )


def _element_from_entry(name: str, raw: Any) -> ScriptedElement:
    if isinstance(raw, ScriptedElement):
        return raw
    if isinstance(raw, list):
        items = [
            element_from(item) if isinstance(item, Mapping) else ScriptedElement("", value=item)
            for item in raw
        ]
        return ScriptedElement(name, children=items, is_array=True)
    if isinstance(raw, Mapping):
        spec_keys = {"name", "value", "children", "array", "null", "value_error"}
        if spec_keys & set(raw.keys()):
            spec = dict(raw)
            spec.setdefault("name", name)
            return element_from(spec)
        return ScriptedElement(name, children=[_element_from_entry(k, v) for k, v in raw.items()])
    return ScriptedElement(name, value=raw)


class FakeRequest:
    """Request recording ``set``/``append`` calls in order."""

    def __init__(self, request_type: str = "") -> None:
        self.request_type = request_type
        self.calls: list[tuple[str, str, Any]] = []
        self._elements: dict[str, ScriptedElement] = {}

    def set(self, name: blpapi.Name, value: Any) -> None:
        assert isinstance(name, blpapi.Name), f"expected Name, got {type(name).__name__}"
        self.calls.append(("set", str(name), value))

    def append(self, name: blpapi.Name, value: Any) -> None:
        assert isinstance(name, blpapi.Name), f"expected Name, got {type(name).__name__}"
        self.calls.append(("append", str(name), value))

    def getElement(self, name: str) -> ScriptedElement:
        name = str(name)
        if name not in self._elements:
            self._elements[name] = ScriptedElement(name)
        return self._elements[name]

    def set_values(self) -> dict[str, Any]:
        return {name: value for op, name, value in self.calls if op == "set"}


class ScriptedService:
    def __init__(self) -> None:
        self.requests: list[FakeRequest] = []

    def createRequest(self, request_type: str) -> FakeRequest:
        request = FakeRequest(request_type)
        self.requests.append(request)
        return request


class ScriptedMessage:
    def __init__(
        self,
        children: Optional[Iterable[ScriptedElement]] = None,
        *,
        message_type: str = "",
        py_value: Any = None,
        payload: Optional[dict[str, Any]] = None,
        correlation_value: Any = None,
        element_as_string: Optional[Mapping[str, str]] = None,
        request_id: Any = None,
        has_correlation_id: bool = True,
    ) -> None:
        self._children: list[ScriptedElement] = list(children) if children else []
        self._message_type = message_type
        self._py_value = py_value
        self._payload: dict[str, Any] = payload if payload is not None else {}
        self._correlation_value = correlation_value
        self._element_as_string: dict[str, str] = (
            dict(element_as_string) if element_as_string else {}
        )
        self._request_id = request_id
        self._has_correlation_id = has_correlation_id

    def messageType(self) -> blpapi.Name:
        return blpapi.Name(self._message_type)

    def toPy(self) -> Any:
        return {} if self._py_value is None else self._py_value

    def __getitem__(self, key: str) -> Any:
        return self._payload[key]

    def hasElement(self, elem_name: str) -> bool:
        elem_name = str(elem_name)
        return any(child._name == elem_name for child in self._children)

    def getElement(self, elem_name: str) -> ScriptedElement:
        """Return matching child, or fabricate an empty null element if absent.

        Same deliberate fabrication as ``ScriptedElement.getElement``.
        """
        elem_name = str(elem_name)
        for child in self._children:
            if child._name == elem_name:
                return child
        return ScriptedElement(elem_name, is_null=True)

    def getElementAsString(self, elem_name: Any) -> str:
        key = str(elem_name)
        if key in self._element_as_string:
            return self._element_as_string[key]
        return self.getElement(key).getValueAsString()

    def correlationId(self) -> Optional[blpapi.CorrelationId]:
        if not self._has_correlation_id:
            return None
        return blpapi.CorrelationId(self._correlation_value)

    def correlationIds(self) -> list[blpapi.CorrelationId]:
        return [blpapi.CorrelationId(self._correlation_value)]

    def asElement(self) -> ScriptedElement:
        return ScriptedElement("", children=self._children)

    def getRequestId(self) -> Any:
        return self._request_id


class ScriptedEvent:
    """Event carrying scripted messages. Deliberately has no ``messageType``."""

    def __init__(
        self, event_type: int, messages: Optional[Iterable[ScriptedMessage]] = None
    ) -> None:
        self._event_type = event_type
        self._messages: list[ScriptedMessage] = list(messages) if messages else []

    def eventType(self) -> int:
        return self._event_type

    def __iter__(self) -> Iterator[ScriptedMessage]:
        return iter(self._messages)


class ScriptedSession:
    """Session fake: event queues, configurable outcomes, request capture."""

    def __init__(
        self,
        events: Optional[Iterable[ScriptedEvent]] = None,
        *,
        try_events: Optional[Iterable[ScriptedEvent]] = None,
        start_result: Union[bool, BaseException] = True,
        start_async_result: Union[bool, BaseException] = True,
        open_service_result: Union[bool, Mapping[str, bool], BaseException] = True,
        send_error: Optional[BaseException] = None,
        send_error_submitted: bool = False,
        try_error: Optional[BaseException] = None,
        stop_error: Optional[BaseException] = None,
        stop_result: Union[bool, None] = True,
        next_error: Optional[BaseException] = None,
        next_error_at: int = 1,
    ) -> None:
        self.queue: deque[ScriptedEvent] = deque(events if events else [])
        self.next_event_timeouts: list[Any] = []
        self.try_queue: deque[ScriptedEvent] = deque(try_events if try_events else [])
        self._start_result = start_result
        self._start_async_result = start_async_result
        self._open_service_result = open_service_result
        self._send_error = send_error
        self._send_error_submitted = send_error_submitted
        self._try_error = try_error
        self._stop_error = stop_error
        self._stop_result = stop_result
        self._next_error = next_error
        self._next_error_at = next_error_at
        self._next_calls = 0
        self.sent_requests: list[Any] = []
        self.subscribe_calls: list[Any] = []
        self.unsubscribe_calls: list[Any] = []
        self.start_calls = 0
        self.start_async_calls = 0
        self.stop_calls = 0
        self.open_service_calls: list[str] = []
        self.open_service_async_calls: list[tuple[str, Any]] = []
        self.services: dict[str, ScriptedService] = {}

    def nextEvent(self, timeout: Any = None) -> ScriptedEvent:
        self.next_event_timeouts.append(timeout)
        self._next_calls += 1
        if self._next_error is not None and self._next_calls == self._next_error_at:
            raise self._next_error
        if not self.queue:
            raise AssertionError("ScriptedSession event queue exhausted")
        return self.queue.popleft()

    def tryNextEvent(self) -> Optional[ScriptedEvent]:
        if self._try_error is not None:
            raise self._try_error
        return self.try_queue.popleft() if self.try_queue else None

    def start(self) -> bool:
        self.start_calls += 1
        if isinstance(self._start_result, BaseException):
            raise self._start_result
        return bool(self._start_result)

    def startAsync(self) -> bool:
        self.start_async_calls += 1
        if isinstance(self._start_async_result, BaseException):
            raise self._start_async_result
        return bool(self._start_async_result)

    def stop(self) -> Union[bool, None]:
        self.stop_calls += 1
        if self._stop_error is not None:
            raise self._stop_error
        if self._stop_result:
            # Real session stop discards queued events for abandoned requests.
            self.queue.clear()
        return self._stop_result

    def openService(self, service_name: str) -> bool:
        self.open_service_calls.append(service_name)
        if isinstance(self._open_service_result, BaseException):
            raise self._open_service_result
        if isinstance(self._open_service_result, Mapping):
            return bool(self._open_service_result.get(service_name, False))
        return bool(self._open_service_result)

    def openServiceAsync(self, service_name: str, correlation_id: Any = None) -> None:
        self.open_service_async_calls.append((service_name, correlation_id))

    def getService(self, service_name: str) -> ScriptedService:
        if service_name not in self.services:
            self.services[service_name] = ScriptedService()
        return self.services[service_name]

    def subscribe(self, subscriptions: Any) -> None:
        self.subscribe_calls.append(subscriptions)

    def unsubscribe(self, subscriptions: Any) -> None:
        self.unsubscribe_calls.append(subscriptions)

    def sendRequest(self, request: Any) -> None:
        if self._send_error is not None:
            if self._send_error_submitted:
                self.sent_requests.append(request)
            raise self._send_error
        self.sent_requests.append(request)

    def all_requests(self) -> list[FakeRequest]:
        return [req for service in self.services.values() for req in service.requests]


class TickItem(dict[str, Any]):
    """Tick payload item: dict access plus ``getElementAsString`` (tick handler)."""

    def getElementAsString(self, elem_name: Any) -> str:
        assert isinstance(elem_name, blpapi.Name), f"expected Name, got {type(elem_name).__name__}"
        return str(self[str(elem_name)])


class ScriptedAsyncSession:
    """Session for ``process_intra``; ``startAsync`` drives the handler sync."""

    events_to_drive: ClassVar[list[ScriptedEvent]] = []
    start_async_result: ClassVar[bool] = True
    start_async_raises: ClassVar[Optional[BaseException]] = None
    stop_result: ClassVar[bool] = True
    stop_raises: ClassVar[Optional[BaseException]] = None
    # Sync (threading) gates: stop() now runs on a worker thread via
    # asyncio.to_thread, so blocking must use threading primitives.
    stop_gate: ClassVar[Optional[Any]] = None
    stop_entered: ClassVar[Optional[Any]] = None
    started_event: ClassVar[Optional[asyncio.Event]] = None
    instances: ClassVar[list["ScriptedAsyncSession"]] = []

    def __init__(self, options: Any = None, handler: Any = None) -> None:
        self.options = options
        self.handler = handler
        self.stop_calls = 0
        self.sent_requests: list[Any] = []
        self.open_service_async_calls: list[tuple[str, Any]] = []
        self.service = ScriptedService()
        type(self).instances.append(self)

    def startAsync(self) -> bool:
        started = type(self).started_event
        if started is not None:
            started.set()
        start_error = type(self).start_async_raises
        if start_error is not None:
            raise start_error
        if not type(self).start_async_result:
            return False
        for event in type(self).events_to_drive:
            self.handler(event, self)
        return True

    def stop(self) -> bool:
        self.stop_calls += 1
        entered = type(self).stop_entered
        if entered is not None:
            entered.set()
        gate = type(self).stop_gate
        if gate is not None:
            gate.wait(timeout=10)
        stop_error = type(self).stop_raises
        if stop_error is not None:
            raise stop_error
        return type(self).stop_result

    def openServiceAsync(self, service_name: str, correlation_id: Any = None) -> None:
        self.open_service_async_calls.append((service_name, correlation_id))

    def getService(self, service_name: str) -> ScriptedService:
        return self.service

    def sendRequest(self, request: Any) -> None:
        self.sent_requests.append(request)


def _session_factory(session: ScriptedSession) -> Callable[..., ScriptedSession]:
    def factory(*args: Any, **kwargs: Any) -> ScriptedSession:
        return session

    return factory


def _make_api(
    monkeypatch: pytest.MonkeyPatch, session: ScriptedSession
) -> blp1_module.BloombergApi:
    monkeypatch.setattr(blpapi, "Session", _session_factory(session))
    return blp1_module.BloombergApi()


def _make_apibb(monkeypatch: pytest.MonkeyPatch, session: ScriptedSession) -> blp1_module.ApiBB:
    monkeypatch.setattr(blpapi, "Session", _session_factory(session))
    return blp1_module.ApiBB()


def _only_request(session: ScriptedSession) -> FakeRequest:
    requests = session.all_requests()
    assert len(requests) == 1
    return requests[0]


def _payloads(msg: ScriptedMessage) -> Iterator[Any]:
    yield msg.toPy()


# --- process.rec_events -------------------------------------------------------


def test_rec_events_partial_then_response_yields_both_and_stops() -> None:
    session = ScriptedSession(
        [
            ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [ScriptedMessage(py_value="partial-1")]),
            ScriptedEvent(blpapi.Event.RESPONSE, [ScriptedMessage(py_value="final")]),
            ScriptedEvent(blpapi.Event.RESPONSE, [ScriptedMessage(py_value="unseen")]),
        ]
    )
    result = list(rec_events(cast(blpapi.Session, session), _payloads))
    assert result == ["partial-1", "final"]
    assert len(session.queue) == 1


def test_rec_events_more_than_20_timeouts_terminates_without_hanging() -> None:
    events = [ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(25)]
    events.append(ScriptedEvent(blpapi.Event.RESPONSE, [ScriptedMessage(py_value="late")]))
    session = ScriptedSession(events)
    assert list(rec_events(cast(blpapi.Session, session), _payloads)) == []
    # Broke on the 21st consecutive timeout; later events stay queued.
    assert len(session.queue) == 5


def test_rec_events_non_response_non_timeout_consumed_and_continues() -> None:
    session = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.SESSION_STATUS, [ScriptedMessage(message_type="SessionStarted")]
            ),
            ScriptedEvent(blpapi.Event.REQUEST_STATUS, [ScriptedMessage(py_value="ignored")]),
            ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [ScriptedMessage(py_value="partial")]),
            ScriptedEvent(blpapi.Event.RESPONSE, [ScriptedMessage(py_value="final")]),
        ]
    )
    assert list(rec_events(cast(blpapi.Session, session), _payloads)) == [
        "partial",
        "final",
    ]


def test_rec_events_session_terminated_message_ends_iteration_without_poll() -> None:
    # Supersedes issue #20 pin: messageType lives on Message; a terminal
    # message ends iteration immediately, so the queued RESPONSE is never polled.
    session = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.SESSION_STATUS,
                [ScriptedMessage(message_type="SessionTerminated")],
            ),
            ScriptedEvent(blpapi.Event.RESPONSE, [ScriptedMessage(py_value="after")]),
        ]
    )
    assert list(rec_events(cast(blpapi.Session, session), _payloads)) == []
    assert session.next_event_timeouts == [500]
    assert len(session.queue) == 1


def _abnormal_tracker() -> tuple[list[bool], Callable[[], None]]:
    calls: list[bool] = []
    return calls, lambda: calls.append(True)


def test_rec_events_clean_response_does_not_call_on_abnormal() -> None:
    calls, on_abnormal = _abnormal_tracker()
    session = ScriptedSession(
        [ScriptedEvent(blpapi.Event.RESPONSE, [ScriptedMessage(py_value="ok")])]
    )
    assert list(rec_events(cast(blpapi.Session, session), _payloads, on_abnormal)) == ["ok"]
    assert calls == []


def test_rec_events_timeout_calls_on_abnormal_and_preserves_partial() -> None:
    calls, on_abnormal = _abnormal_tracker()
    events = [
        ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [ScriptedMessage(py_value="partial")]),
        *[ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(21)],
        ScriptedEvent(blpapi.Event.RESPONSE, [ScriptedMessage(py_value="late")]),
    ]
    session = ScriptedSession(events)
    assert list(rec_events(cast(blpapi.Session, session), _payloads, on_abnormal)) == ["partial"]
    assert calls == [True]


def test_rec_events_parse_failure_calls_on_abnormal_and_reraises() -> None:
    calls, on_abnormal = _abnormal_tracker()

    def bad_payloads(msg: ScriptedMessage) -> Iterator[Any]:
        raise RuntimeError("parse boom")
        yield  # pragma: no cover

    session = ScriptedSession(
        [ScriptedEvent(blpapi.Event.RESPONSE, [ScriptedMessage(py_value="x")])]
    )
    with pytest.raises(RuntimeError, match="parse boom"):
        list(rec_events(cast(blpapi.Session, session), bad_payloads, on_abnormal))
    assert calls == [True]


def test_rec_events_session_terminated_calls_on_abnormal() -> None:
    calls, on_abnormal = _abnormal_tracker()
    session = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.SESSION_STATUS,
                [ScriptedMessage(message_type="SessionTerminated")],
            ),
            ScriptedEvent(blpapi.Event.RESPONSE, [ScriptedMessage(py_value="after")]),
        ]
    )
    assert list(rec_events(cast(blpapi.Session, session), _payloads, on_abnormal)) == []
    assert calls == [True]
    assert session.next_event_timeouts == [500]
    assert len(session.queue) == 1


_TERMINAL_EVENTS: list[tuple[str, int]] = [
    ("RequestFailure", blpapi.Event.REQUEST_STATUS),
    ("SessionTerminated", blpapi.Event.SESSION_STATUS),
    ("SessionStartupFailure", blpapi.Event.SESSION_STATUS),
]


@pytest.mark.parametrize(("message_type", "event_type"), _TERMINAL_EVENTS)
def test_rec_events_terminal_event_ends_iteration_without_poll(
    message_type: str, event_type: int
) -> None:
    calls, on_abnormal = _abnormal_tracker()
    session = ScriptedSession(
        [
            ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [ScriptedMessage(py_value="partial")]),
            ScriptedEvent(event_type, [ScriptedMessage(message_type=message_type)]),
            ScriptedEvent(blpapi.Event.RESPONSE, [ScriptedMessage(py_value="late")]),
        ]
    )
    assert list(rec_events(cast(blpapi.Session, session), _payloads, on_abnormal)) == ["partial"]
    assert calls == [True]
    # No poll after the terminal event; the late RESPONSE stays unread.
    assert session.next_event_timeouts == [500, 500]
    assert len(session.queue) == 1


def _unrelated_event() -> ScriptedEvent:
    return ScriptedEvent(
        blpapi.Event.SESSION_STATUS, [ScriptedMessage(message_type="SessionStarted")]
    )


def test_rec_events_21_unrelated_events_end_without_poll_and_call_on_abnormal() -> None:
    calls, on_abnormal = _abnormal_tracker()
    session = ScriptedSession(
        [
            ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [ScriptedMessage(py_value="partial")]),
            *[_unrelated_event() for _ in range(21)],
            ScriptedEvent(blpapi.Event.RESPONSE, [ScriptedMessage(py_value="late")]),
        ]
    )
    assert list(rec_events(cast(blpapi.Session, session), _payloads, on_abnormal)) == ["partial"]
    assert calls == [True]
    # Ended on the 21st counted event: 1 partial poll + 21 unrelated polls.
    assert session.next_event_timeouts == [500] * 22
    assert len(session.queue) == 1


def test_rec_events_empty_partials_count_toward_non_progress() -> None:
    calls, on_abnormal = _abnormal_tracker()

    def nonempty_payloads(msg: ScriptedMessage) -> Iterator[Any]:
        value = msg.toPy()
        if value:
            yield value

    session = ScriptedSession(
        [
            ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [ScriptedMessage(py_value="partial")]),
            *[ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [ScriptedMessage()]) for _ in range(21)],
            ScriptedEvent(blpapi.Event.RESPONSE, [ScriptedMessage(py_value="late")]),
        ]
    )
    result = list(rec_events(cast(blpapi.Session, session), nonempty_payloads, on_abnormal))
    assert result == ["partial"]
    assert calls == [True]
    assert session.next_event_timeouts == [500] * 22
    assert len(session.queue) == 1


def test_rec_events_row_yielding_partial_resets_non_progress() -> None:
    calls, on_abnormal = _abnormal_tracker()
    session = ScriptedSession(
        [
            ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [ScriptedMessage(py_value="partial")]),
            *[_unrelated_event() for _ in range(20)],
            ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [ScriptedMessage(py_value="partial-2")]),
            *[_unrelated_event() for _ in range(20)],
            ScriptedEvent(blpapi.Event.RESPONSE, [ScriptedMessage(py_value="final")]),
        ]
    )
    assert list(rec_events(cast(blpapi.Session, session), _payloads, on_abnormal)) == [
        "partial",
        "partial-2",
        "final",
    ]
    assert calls == []


def test_rec_events_timeout_does_not_reset_non_progress() -> None:
    calls, on_abnormal = _abnormal_tracker()
    session = ScriptedSession(
        [
            ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [ScriptedMessage(py_value="partial")]),
            *[_unrelated_event() for _ in range(20)],
            ScriptedEvent(blpapi.Event.TIMEOUT),
            _unrelated_event(),
            ScriptedEvent(blpapi.Event.RESPONSE, [ScriptedMessage(py_value="late")]),
        ]
    )
    assert list(rec_events(cast(blpapi.Session, session), _payloads, on_abnormal)) == ["partial"]
    assert calls == [True]
    # 1 partial + 20 unrelated + 1 timeout + 1 unrelated (21st counted) polls.
    assert session.next_event_timeouts == [500] * 23
    assert len(session.queue) == 1


def _distinct_factory(
    monkeypatch: pytest.MonkeyPatch, sessions: list[ScriptedSession]
) -> list[ScriptedSession]:
    created: list[ScriptedSession] = []
    remaining = iter(sessions)

    def factory(*args: Any, **kwargs: Any) -> ScriptedSession:
        session = next(remaining)
        created.append(session)
        return session

    monkeypatch.setattr(blpapi, "Session", factory)
    return created


def _one_slot_pool(
    monkeypatch: pytest.MonkeyPatch, sessions: list[ScriptedSession]
) -> tuple[SessionPool, list[ScriptedSession]]:
    created = _distinct_factory(monkeypatch, sessions)

    def factory() -> blp1_module.ApiBB:
        api = blp1_module.ApiBB()
        api.start()
        return api

    return SessionPool(factory, size=1, wait_seconds=0.2), created


def test_field_data_timeout_preserves_partial_then_fresh_session_only_own_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.PARTIAL_RESPONSE,
                [_ref_message("ACB VN Equity", [el("PX_LAST", 10.5)])],
            ),
            *[ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(21)],
            ScriptedEvent(
                blpapi.Event.RESPONSE,
                [_ref_message("ZZZ VN Equity", [el("PX_LAST", 99)])],
            ),
        ]
    )
    second = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.RESPONSE,
                [_ref_message("FPT VN Equity", [el("PX_LAST", 42)])],
            )
        ]
    )
    created = _distinct_factory(monkeypatch, [first, second])
    api = blp1_module.ApiBB()
    assert api.get_field_data(["ACB VN Equity"], ["PX_LAST"]) == [
        {"ticker": "ACB VN Equity", "PX_LAST": 10.5}
    ]
    assert api.invalidated is True
    assert api.get_field_data(["FPT VN Equity"], ["PX_LAST"]) == [
        {"ticker": "FPT VN Equity", "PX_LAST": 42.0}
    ]
    assert created == [first, second]
    assert first.stop_calls == 1


def test_bulk_data_timeout_marks_invalidated_and_next_call_uses_fresh_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.PARTIAL_RESPONSE,
                [_ref_message("ACB VN Equity", [el("PX_LAST", 10.5)])],
            ),
            *[ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(21)],
        ]
    )
    second = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.RESPONSE,
                [_ref_message("FPT VN Equity", [el("PX_LAST", 42)])],
            )
        ]
    )
    created = _distinct_factory(monkeypatch, [first, second])
    api = blp1_module.ApiBB()
    partial = api.get_bulk_data(["ACB VN Equity"], ["PX_LAST"])
    assert partial == [{"ticker": "ACB VN Equity", "field": "PX_LAST", "value": 10.5}]
    assert api.invalidated is True
    assert api.get_bulk_data(["FPT VN Equity"], ["PX_LAST"]) == [
        {"ticker": "FPT VN Equity", "field": "PX_LAST", "value": 42}
    ]
    assert created == [first, second]
    assert first.stop_calls == 1


def test_field_data_interrupted_parse_marks_invalidated_and_next_call_fresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bad_security = el(
        "securityData",
        children=[
            el(
                "entry",
                children=[
                    el("security", value_error=True),
                    el("fieldData", children=[el("PX_LAST", 10.5)]),
                ],
            )
        ],
    )
    first = ScriptedSession(
        [ScriptedEvent(blpapi.Event.RESPONSE, [ScriptedMessage([bad_security])])]
    )
    second = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.RESPONSE,
                [_ref_message("FPT VN Equity", [el("PX_LAST", 42)])],
            )
        ]
    )
    created = _distinct_factory(monkeypatch, [first, second])
    api = blp1_module.ApiBB()
    with pytest.raises(ConnectionError, match="Failed to retrieve field data"):
        api.get_field_data(["ACB VN Equity"], ["PX_LAST"])
    assert api.invalidated is True
    assert api.get_field_data(["FPT VN Equity"], ["PX_LAST"]) == [
        {"ticker": "FPT VN Equity", "PX_LAST": 42.0}
    ]
    assert created == [first, second]


@pytest.mark.parametrize(("message_type", "event_type"), _TERMINAL_EVENTS)
def test_field_data_terminal_event_preserves_partial_shape_and_discards_session(
    monkeypatch: pytest.MonkeyPatch, message_type: str, event_type: int
) -> None:
    first = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.PARTIAL_RESPONSE,
                [_ref_message("ACB VN Equity", [el("PX_LAST", 10.5)])],
            ),
            ScriptedEvent(event_type, [ScriptedMessage(message_type=message_type)]),
            ScriptedEvent(
                blpapi.Event.RESPONSE,
                [_ref_message("ZZZ VN Equity", [el("PX_LAST", 99)])],
            ),
        ]
    )
    second = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.RESPONSE,
                [_ref_message("FPT VN Equity", [el("PX_LAST", 42)])],
            )
        ]
    )
    created = _distinct_factory(monkeypatch, [first, second])
    api = blp1_module.ApiBB()
    assert api.get_field_data(["ACB VN Equity"], ["PX_LAST"]) == [
        {"ticker": "ACB VN Equity", "PX_LAST": 10.5}
    ]
    assert api.invalidated is True
    # Terminal ended the read: no poll after it, late RESPONSE unread.
    assert first.next_event_timeouts == [500, 500]
    assert len(first.queue) == 1
    assert api.get_field_data(["FPT VN Equity"], ["PX_LAST"]) == [
        {"ticker": "FPT VN Equity", "PX_LAST": 42.0}
    ]
    assert created == [first, second]
    assert first.stop_calls == 1


@pytest.mark.parametrize(("message_type", "event_type"), _TERMINAL_EVENTS)
def test_bulk_data_terminal_event_preserves_partial_shape_and_discards_session(
    monkeypatch: pytest.MonkeyPatch, message_type: str, event_type: int
) -> None:
    first = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.PARTIAL_RESPONSE,
                [_ref_message("ACB VN Equity", [el("PX_LAST", 10.5)])],
            ),
            ScriptedEvent(event_type, [ScriptedMessage(message_type=message_type)]),
            ScriptedEvent(
                blpapi.Event.RESPONSE,
                [_ref_message("ZZZ VN Equity", [el("PX_LAST", 99)])],
            ),
        ]
    )
    second = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.RESPONSE,
                [_ref_message("FPT VN Equity", [el("PX_LAST", 42)])],
            )
        ]
    )
    created = _distinct_factory(monkeypatch, [first, second])
    api = blp1_module.ApiBB()
    assert api.get_bulk_data(["ACB VN Equity"], ["PX_LAST"]) == [
        {"ticker": "ACB VN Equity", "field": "PX_LAST", "value": 10.5}
    ]
    assert api.invalidated is True
    assert first.next_event_timeouts == [500, 500]
    assert len(first.queue) == 1
    assert api.get_bulk_data(["FPT VN Equity"], ["PX_LAST"]) == [
        {"ticker": "FPT VN Equity", "field": "PX_LAST", "value": 42}
    ]
    assert created == [first, second]
    assert first.stop_calls == 1


def test_field_data_empty_partial_stall_preserves_shape_and_pool_fresh_checkout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.PARTIAL_RESPONSE,
                [_ref_message("ACB VN Equity", [el("PX_LAST", 10.5)])],
            ),
            *[ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [ScriptedMessage()]) for _ in range(21)],
            ScriptedEvent(
                blpapi.Event.RESPONSE,
                [_ref_message("ZZZ VN Equity", [el("PX_LAST", 99)])],
            ),
        ]
    )
    second = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.RESPONSE,
                [_ref_message("FPT VN Equity", [el("PX_LAST", 42)])],
            )
        ]
    )
    pool, created = _one_slot_pool(monkeypatch, [first, second])
    with pool.acquire() as api:
        assert api.get_field_data(["ACB VN Equity"], ["PX_LAST"]) == [
            {"ticker": "ACB VN Equity", "PX_LAST": 10.5}
        ]
        assert api.invalidated is True
    # Ended on the 21st empty partial; release confirmed-stop frees the slot.
    assert first.next_event_timeouts == [500] * 22
    assert first.stop_calls == 1
    assert pool.idle_count == 0
    with pool.acquire() as api:
        assert api.get_field_data(["FPT VN Equity"], ["PX_LAST"]) == [
            {"ticker": "FPT VN Equity", "PX_LAST": 42.0}
        ]
    assert created == [first, second]
    pool.shutdown()


def test_bulk_data_unrelated_stall_preserves_shape_and_pool_fresh_checkout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.PARTIAL_RESPONSE,
                [_ref_message("ACB VN Equity", [el("PX_LAST", 10.5)])],
            ),
            *[_unrelated_event() for _ in range(21)],
            ScriptedEvent(
                blpapi.Event.RESPONSE,
                [_ref_message("ZZZ VN Equity", [el("PX_LAST", 99)])],
            ),
        ]
    )
    second = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.RESPONSE,
                [_ref_message("FPT VN Equity", [el("PX_LAST", 42)])],
            )
        ]
    )
    pool, created = _one_slot_pool(monkeypatch, [first, second])
    with pool.acquire() as api:
        assert api.get_bulk_data(["ACB VN Equity"], ["PX_LAST"]) == [
            {"ticker": "ACB VN Equity", "field": "PX_LAST", "value": 10.5}
        ]
        assert api.invalidated is True
    assert first.next_event_timeouts == [500] * 22
    assert first.stop_calls == 1
    assert pool.idle_count == 0
    with pool.acquire() as api:
        assert api.get_bulk_data(["FPT VN Equity"], ["PX_LAST"]) == [
            {"ticker": "FPT VN Equity", "field": "PX_LAST", "value": 42}
        ]
    assert created == [first, second]
    pool.shutdown()


def test_index_field_chained_request_after_lookup_timeout_uses_fresh_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    member_field = el(
        "INDX_MEMBERS",
        children=[
            el("item", children=[el("Member Ticker and Exchange Code", "AAA")]),
        ],
        is_array=True,
    )
    first = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.PARTIAL_RESPONSE,
                [_ref_message("VNINDEX INDEX", [member_field])],
            ),
            *[ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(21)],
            ScriptedEvent(
                blpapi.Event.RESPONSE,
                [_ref_message("ZZZ VN Equity", [el("PX_LAST", 99)])],
            ),
        ]
    )
    second = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.RESPONSE,
                [_ref_message("AAA Equity", [el("PX_LAST", 7)])],
            )
        ]
    )
    created = _distinct_factory(monkeypatch, [first, second])
    api = blp1_module.ApiBB()
    assert api.get_field_data_by_index(["VNINDEX"], ["PX_LAST"]) == [
        {"ticker": "AAA Equity", "PX_LAST": 7.0}
    ]
    assert created == [first, second]
    assert first.stop_calls == 1


def test_index_field_forwarded_on_abnormal_option_does_not_break_complete_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    member_field = el(
        "INDX_MEMBERS",
        children=[el("item", children=[el("Member Ticker and Exchange Code", "AAA")])],
        is_array=True,
    )
    session = ScriptedSession(
        [
            ScriptedEvent(blpapi.Event.RESPONSE, [_ref_message("VNINDEX INDEX", [member_field])]),
            ScriptedEvent(blpapi.Event.RESPONSE, [_ref_message("AAA Equity", [el("PX_LAST", 7)])]),
        ]
    )
    api = _make_apibb(monkeypatch, session)
    result = api.get_field_data_by_index(["VNINDEX"], ["PX_LAST"], on_abnormal="forwarded")
    assert result == [{"ticker": "AAA Equity", "PX_LAST": 7.0}]
    assert api.invalidated is False


def test_index_bulk_forwarded_on_abnormal_option_does_not_break_complete_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    member_field = el(
        "INDX_MEMBERS",
        children=[el("item", children=[el("Member Ticker and Exchange Code", "AAA")])],
        is_array=True,
    )
    session = ScriptedSession(
        [
            ScriptedEvent(blpapi.Event.RESPONSE, [_ref_message("VNINDEX INDEX", [member_field])]),
            ScriptedEvent(blpapi.Event.RESPONSE, [_ref_message("AAA Equity", [el("PX_LAST", 7)])]),
        ]
    )
    api = _make_apibb(monkeypatch, session)
    result = api.get_bulk_data_by_index(["VNINDEX"], ["PX_LAST"], on_abnormal="forwarded")
    assert result == [{"ticker": "AAA Equity", "field": "PX_LAST", "value": 7}]
    assert api.invalidated is False


# --- blp1 field_search --------------------------------------------------------


def _field_search_message(field_id: str) -> ScriptedMessage:
    return ScriptedMessage(
        payload={
            "fieldData": [
                {
                    "id": field_id,
                    "fieldInfo": {
                        "mnemonic": field_id,
                        "description": f"{field_id} description",
                        "categoryName": ["Pricing"],
                    },
                }
            ]
        }
    )


def _field_search_row(field_id: str) -> dict[str, Any]:
    return {
        "fieldId": field_id,
        "mnemonic": field_id,
        "description": f"{field_id} description",
        "categoryName": ["Pricing"],
    }


def _empty_field_search_event() -> ScriptedEvent:
    return ScriptedEvent(
        blpapi.Event.PARTIAL_RESPONSE,
        [ScriptedMessage(payload={"fieldData": []})],
    )


def test_field_search_only_timeouts_raise_connection_error_issue8(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(25)]
    events.append(ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("PX_LAST")]))
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="timed out"):
        api.field_search("volume")
    # Raised on the 21st timeout; session stopped, so the remaining queued
    # timeouts and the abandoned request's late RESPONSE are discarded.
    assert session.stop_calls == 1
    assert len(session.queue) == 0
    # Every wait carried the 500ms timeout that makes TIMEOUT events occur.
    assert session.next_event_timeouts == [500] * 21


def test_field_search_partial_then_response_returns_all_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession(
        [
            ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [_field_search_message("PX_LAST")]),
            ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("VOLUME")]),
        ]
    )
    api = _make_api(monkeypatch, session)
    assert api.field_search("volume") == [
        _field_search_row("PX_LAST"),
        _field_search_row("VOLUME"),
    ]
    assert session.stop_calls == 0


def test_field_search_timeouts_below_bound_then_response_returns_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(3)]
    events.append(ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("PX_LAST")]))
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    assert api.field_search("volume") == [_field_search_row("PX_LAST")]


def test_field_search_timeouts_exactly_at_bound_then_response_returns_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(20)]
    events.append(ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("PX_LAST")]))
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    assert api.field_search("volume") == [_field_search_row("PX_LAST")]
    assert session.next_event_timeouts == [500] * 21


def test_field_search_cumulative_timeouts_across_partials_raise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [
        ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [_field_search_message("PX_LAST")]),
        *[ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(10)],
        ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [_field_search_message("VOLUME")]),
        *[ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(11)],
        ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("HIGH")]),
    ]
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    # 21 cumulative TIMEOUTs exceed the bound; partials do not reset the count.
    with pytest.raises(ConnectionError, match="timed out"):
        api.field_search("volume")
    assert session.stop_calls == 1


def test_field_search_only_session_status_events_raise_connection_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [ScriptedEvent(blpapi.Event.SESSION_STATUS) for _ in range(25)]
    events.append(ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("PX_LAST")]))
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="timed out"):
        api.field_search("volume")
    assert session.stop_calls == 1
    assert session.next_event_timeouts == [500] * 21


def test_field_search_only_non_failure_request_status_events_raise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [
        ScriptedEvent(
            blpapi.Event.REQUEST_STATUS,
            [ScriptedMessage(message_type="RequestStarted")],
        )
        for _ in range(25)
    ]
    events.append(ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("PX_LAST")]))
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="timed out"):
        api.field_search("volume")
    assert session.stop_calls == 1


def test_field_search_partial_response_resets_non_progress_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [
        *[ScriptedEvent(blpapi.Event.SESSION_STATUS) for _ in range(15)],
        ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [_field_search_message("PX_LAST")]),
        *[ScriptedEvent(blpapi.Event.SESSION_STATUS) for _ in range(15)],
        ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("VOLUME")]),
    ]
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    assert api.field_search("volume") == [
        _field_search_row("PX_LAST"),
        _field_search_row("VOLUME"),
    ]
    assert session.stop_calls == 0


def test_field_search_after_timeout_stop_later_search_returns_only_own_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(25)]
    events.append(ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("PX_LAST")]))
    session = ScriptedSession(events)
    api = _make_apibb(monkeypatch, session)
    with pytest.raises(ConnectionError, match="timed out"):
        api.field_search("volume")
    assert api._started is False
    # Stale PX_LAST RESPONSE was discarded with the stopped session; the
    # restarted session delivers only the new search's own RESPONSE.
    session.queue.append(ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("VOLUME")]))
    assert api.field_search("volume") == [_field_search_row("VOLUME")]
    assert session.start_calls == 2


def test_field_search_stop_failure_does_not_mask_timeout_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    events = [ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(25)]
    session = ScriptedSession(events, stop_error=RuntimeError("stop boom"))
    api = _make_apibb(monkeypatch, session)
    with (
        caplog.at_level(logging.ERROR, logger=blp1_module.logger.name),
        pytest.raises(ConnectionError, match="timed out"),
    ):
        api.field_search("volume")
    assert api._started is False
    assert session.stop_calls == 1
    stop_records = [r for r in caplog.records if "Failed to stop" in r.getMessage()]
    assert len(stop_records) == 1
    assert stop_records[0].levelno == logging.ERROR
    assert stop_records[0].exc_info is not None
    assert stop_records[0].exc_info[0] is RuntimeError
    # Clear the scripted error so GC-time __del__ stop stays silent.
    session._stop_error = None


def test_field_search_request_failure_returns_collected_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession(
        [
            ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [_field_search_message("PX_LAST")]),
            ScriptedEvent(
                blpapi.Event.REQUEST_STATUS,
                [ScriptedMessage(message_type="RequestFailure")],
            ),
        ]
    )
    api = _make_api(monkeypatch, session)
    assert api.field_search("volume") == [_field_search_row("PX_LAST")]
    assert session.stop_calls == 0
    assert api.invalidated is True


def test_field_search_send_failure_preserves_error_and_invalidates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession(
        [ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("PX_LAST")])],
        send_error=RuntimeError("send boom"),
    )
    api = _make_api(monkeypatch, session)
    with pytest.raises(RuntimeError, match="send boom"):
        api.field_search("volume")
    assert api.invalidated is True
    assert session.next_event_timeouts == []
    assert len(session.queue) == 1


def test_field_search_receive_failure_preserves_error_and_invalidates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession(
        [
            ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [_field_search_message("PX_LAST")]),
            ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("VOLUME")]),
        ],
        next_error=RuntimeError("receive boom"),
        next_error_at=2,
    )
    api = _make_api(monkeypatch, session)
    with pytest.raises(RuntimeError, match="receive boom"):
        api.field_search("volume")
    assert api.invalidated is True
    assert session.next_event_timeouts == [500, 500]
    assert len(session.queue) == 1


def test_field_search_parse_failure_pooled_next_checkout_fresh_after_confirmed_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = ScriptedSession(
        [
            ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [_field_search_message("PX_LAST")]),
            # Bad payload: no "fieldData" key -> KeyError during parsing,
            # with the final RESPONSE still queued unread.
            ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [ScriptedMessage(payload={})]),
            ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("VOLUME")]),
        ]
    )
    second = ScriptedSession(
        [ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("HIGH")])]
    )
    created = _distinct_factory(monkeypatch, [first, second])

    def factory() -> blp1_module.ApiBB:
        api = blp1_module.ApiBB()
        api.start()
        return api

    pool = SessionPool(factory, size=1, wait_seconds=0.2)
    with pool.acquire() as api:
        with pytest.raises(KeyError):
            api.field_search("volume")
        assert api.invalidated is True
        # Not yet stopped inside the lease; unread RESPONSE still queued.
        assert len(first.queue) == 1
    # Release stops the poisoned session (confirmed) and frees the slot.
    assert first.stop_calls == 1
    assert len(first.queue) == 0
    with pool.acquire() as api:
        assert api.field_search("volume") == [_field_search_row("HIGH")]
    assert created == [first, second]
    pool.shutdown()


@pytest.mark.parametrize("message_type", ["SessionTerminated", "SessionStartupFailure"])
def test_field_search_terminal_session_event_raises_without_poll_and_not_idle(
    monkeypatch: pytest.MonkeyPatch, message_type: str
) -> None:
    first = ScriptedSession(
        [
            ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [_field_search_message("PX_LAST")]),
            ScriptedEvent(
                blpapi.Event.SESSION_STATUS,
                [ScriptedMessage(message_type=message_type)],
            ),
            ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("VOLUME")]),
        ]
    )
    second = ScriptedSession(
        [ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("HIGH")])]
    )
    pool, created = _one_slot_pool(monkeypatch, [first, second])
    with pool.acquire() as api:
        with pytest.raises(ConnectionError, match="timed out"):
            api.field_search("volume")
        assert api.invalidated is True
    # No poll after the terminal event; guarded abort stopped the session.
    assert first.next_event_timeouts == [500, 500]
    assert first.stop_calls == 1
    assert pool.idle_count == 0
    with pool.acquire() as api:
        assert api.field_search("volume") == [_field_search_row("HIGH")]
    assert created == [first, second]
    pool.shutdown()


def test_field_search_empty_partials_abort_at_bound_pooled_fresh_checkout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = ScriptedSession(
        [
            *[_empty_field_search_event() for _ in range(21)],
            ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("PX_LAST")]),
        ]
    )
    second = ScriptedSession(
        [ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("HIGH")])]
    )
    pool, created = _one_slot_pool(monkeypatch, [first, second])
    with pool.acquire() as api:
        with pytest.raises(ConnectionError, match="timed out"):
            api.field_search("volume")
        assert api.invalidated is True
    # Aborted on the 21st empty partial; no poll for the queued RESPONSE.
    assert first.next_event_timeouts == [500] * 21
    assert first.stop_calls == 1
    assert pool.idle_count == 0
    with pool.acquire() as api:
        assert api.field_search("volume") == [_field_search_row("HIGH")]
    assert created == [first, second]
    pool.shutdown()


def test_field_search_row_after_20_empty_partials_resets_then_aborts_pooled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = ScriptedSession(
        [
            *[_empty_field_search_event() for _ in range(20)],
            ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [_field_search_message("PX_LAST")]),
            *[_empty_field_search_event() for _ in range(21)],
            ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("VOLUME")]),
        ]
    )
    second = ScriptedSession(
        [ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("HIGH")])]
    )
    pool, created = _one_slot_pool(monkeypatch, [first, second])
    with pool.acquire() as api:
        with pytest.raises(ConnectionError, match="timed out"):
            api.field_search("volume")
        assert api.invalidated is True
    # 20 empty + row partial (reset) + 21 empty: abort, no poll afterwards.
    assert first.next_event_timeouts == [500] * 42
    assert first.stop_calls == 1
    assert pool.idle_count == 0
    with pool.acquire() as api:
        assert api.field_search("volume") == [_field_search_row("HIGH")]
    assert created == [first, second]
    pool.shutdown()


@pytest.mark.parametrize(
    ("stop_error", "stop_result"),
    [(RuntimeError("stop boom"), True), (None, False)],
    ids=["exception", "false"],
)
def test_pooled_field_search_abort_stop_failure_stays_quarantined_after_cleanup_confirms(
    monkeypatch: pytest.MonkeyPatch,
    stop_error: Optional[BaseException],
    stop_result: bool,
) -> None:
    first = ScriptedSession(
        [
            ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [_field_search_message("PX_LAST")]),
            ScriptedEvent(
                blpapi.Event.SESSION_STATUS,
                [ScriptedMessage(message_type="SessionTerminated")],
            ),
            ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("VOLUME")]),
        ],
        stop_error=stop_error,
        stop_result=stop_result,
    )
    second = ScriptedSession(
        [ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("HIGH")])]
    )
    pool, created = _one_slot_pool(monkeypatch, [first, second])
    with pool.acquire() as api:
        with pytest.raises(ConnectionError, match="timed out"):
            api.field_search("volume")
        assert api.invalidated is True
        assert created == [first]
        assert first.next_event_timeouts == [500, 500]
        # Later cleanup stop succeeds if attempted.
        first._stop_error = None
        first._stop_result = True
    assert first.stop_calls == 2
    assert pool.quarantined_count == 1
    assert pool.slots_used == 1
    with pytest.raises(ConnectionError, match="pool exhausted"):
        pool.acquire()
    assert created == [first]
    pool.shutdown()


# --- process.process_ref / elemValue / failure classification -----------------


def _ref_message(ticker: str, fields: list[ScriptedElement]) -> ScriptedMessage:
    security_data = element_from(
        {
            "name": "securityData",
            "children": [
                {
                    "name": "entry",
                    "children": [
                        {"name": "security", "value": ticker},
                        {
                            "name": "fieldData",
                            "children": [
                                {"name": f._name, "value": f._value, "array": f._is_array}
                                if not f._children and not f._is_null
                                else f
                                for f in fields
                            ],
                        },
                    ],
                }
            ],
        }
    )
    return ScriptedMessage([security_data])


def test_process_ref_no_security_data_yields_nothing() -> None:
    msg = ScriptedMessage([el("other", 1)])
    assert list(process_ref(cast(blpapi.Message, msg))) == []
    nested = ScriptedMessage([el("data", children=[el("other", 2)])])
    assert list(process_ref(cast(blpapi.Message, nested))) == []


def test_process_ref_scalar_field_yields_value() -> None:
    msg = _ref_message("ACB VN Equity", [el("PX_LAST", 10.5)])
    assert list(process_ref(cast(blpapi.Message, msg))) == [
        {"ticker": "ACB VN Equity", "field": "PX_LAST", "value": 10.5}
    ]


def test_process_ref_array_field_yields_one_row_per_item() -> None:
    array_field = el(
        "holdings",
        children=[
            el(
                "item",
                children=[
                    el("name", "x"),
                    el("shares", 100),
                    el("note", is_null=True),
                ],
            ),
            el("item", children=[el("name", "y"), el("shares", 200), el("note", "ok")]),
        ],
        is_array=True,
    )
    msg = _ref_message("ACB VN Equity", [array_field])
    assert list(process_ref(cast(blpapi.Message, msg))) == [
        {
            "ticker": "ACB VN Equity",
            "field": "holdings",
            "name": "x",
            "shares": 100,
            "note": None,
        },
        {
            "ticker": "ACB VN Equity",
            "field": "holdings",
            "name": "y",
            "shares": 200,
            "note": "ok",
        },
    ]


def test_process_ref_null_field_element_yields_none() -> None:
    msg = _ref_message("ACB VN Equity", [el("PX_LAST", is_null=True)])
    assert list(process_ref(cast(blpapi.Message, msg))) == [
        {"ticker": "ACB VN Equity", "field": "PX_LAST", "value": None}
    ]


def test_process_ref_nested_data_security_data() -> None:
    inner = _ref_message("FPT VN Equity", [el("PX_LAST", 42)])
    nested = ScriptedMessage([el("data", children=inner._children)])
    assert list(process_ref(cast(blpapi.Message, nested))) == [
        {"ticker": "FPT VN Equity", "field": "PX_LAST", "value": 42}
    ]


def test_process_ref_missing_security_element_yields_none_ticker() -> None:
    # Pin fake fabrication: ScriptedElement.getElement returns a null element
    # for the absent "security" child, so prod reads ticker=None and yields
    # the field row instead of raising on the missing element.
    sec = el("sec", children=[el("fieldData", children=[el("PX_LAST", 42)])])
    msg = ScriptedMessage([el("securityData", children=[sec])])
    assert list(process_ref(cast(blpapi.Message, msg))) == [
        {"ticker": None, "field": "PX_LAST", "value": 42}
    ]


def test_elem_value_null_returns_none() -> None:
    assert elemValue(cast(blpapi.Element, el("x", 1, is_null=True))) is None


def test_elem_value_value_error_returns_none() -> None:
    assert elemValue(cast(blpapi.Element, el("x", value_error=True))) is None


def test_elem_value_np_bool_returns_python_bool() -> None:
    result = elemValue(cast(blpapi.Element, el("x", np.bool_(True))))
    assert result is True


def test_elem_value_name_returns_str() -> None:
    result = elemValue(cast(blpapi.Element, el("x", blpapi.Name("ABC"))))
    assert result == "ABC"
    assert isinstance(result, str)


def test_elem_value_plain_value_passes_through() -> None:
    assert elemValue(cast(blpapi.Element, el("x", 42))) == 42


def test_check_failures_session_terminated_and_empty_queue() -> None:
    # Empty try queue: returns without raising.
    checkFailures(cast(blpapi.Session, ScriptedSession()))
    # Non-failure then SessionTerminated+StartupFailure classification consumed.
    session = ScriptedSession(
        try_events=[
            ScriptedEvent(
                blpapi.Event.SESSION_STATUS,
                [ScriptedMessage(message_type="SessionStarted")],
            ),
            ScriptedEvent(
                blpapi.Event.SESSION_STATUS,
                [ScriptedMessage(message_type="SessionTerminated")],
            ),
        ]
    )
    checkFailures(cast(blpapi.Session, session))
    assert len(session.try_queue) == 0


def test_check_failures_returns_after_first_failure_leaving_trailing_events() -> None:
    # Prod checkFailures returns on the first truthy classification, so
    # events queued after SessionTerminated must remain unconsumed.
    trailing = ScriptedEvent(
        blpapi.Event.SESSION_STATUS,
        [ScriptedMessage(message_type="SessionStarted")],
    )
    session = ScriptedSession(
        try_events=[
            ScriptedEvent(
                blpapi.Event.SESSION_STATUS,
                [ScriptedMessage(message_type="SessionStarted")],
            ),
            ScriptedEvent(
                blpapi.Event.SESSION_STATUS,
                [ScriptedMessage(message_type="SessionTerminated")],
            ),
            trailing,
        ]
    )
    checkFailures(cast(blpapi.Session, session))
    assert list(session.try_queue) == [trailing]


def test_failure_classification_generic_message_strings() -> None:
    terminated = ScriptedMessage(message_type="SessionTerminated")
    assert (
        processGenericMessage(blpapi.Event.SESSION_STATUS, cast(blpapi.Message, terminated))
        == "Session failed to start or terminated"
    )
    startup = ScriptedMessage(message_type="SessionStartupFailure")
    assert (
        processGenericMessage(blpapi.Event.SESSION_STATUS, cast(blpapi.Message, startup))
        == "Session failed to start or terminated"
    )
    service = ScriptedMessage(
        message_type="ServiceOpenFailure",
        element_as_string={"serviceName": "//blp/refdata"},
    )
    assert (
        processGenericMessage(blpapi.Event.SERVICE_STATUS, cast(blpapi.Message, service))
        == "Failed to open //blp/refdata"
    )
    other = ScriptedMessage(message_type="SomethingElse")
    assert processGenericMessage(blpapi.Event.SESSION_STATUS, cast(blpapi.Message, other)) is False


def test_failure_classification_misc_event_strings() -> None:
    slow = ScriptedMessage(message_type="SlowConsumerWarning")
    result = processMiscEvents(cast(blpapi.Message, slow))
    assert isinstance(result, str)
    assert result.startswith("SlowConsumerWarning - The event queue is beginning")
    cleared = ScriptedMessage(message_type="SlowConsumerWarningCleared")
    cleared_result = processMiscEvents(cast(blpapi.Message, cleared))
    assert isinstance(cleared_result, str)
    assert cleared_result.startswith("SlowConsumerWarningCleared - the event queue has shrunk")
    loss = ScriptedMessage(message_type="DataLoss", correlation_value="ACB-topic")
    loss_result = processMiscEvents(cast(blpapi.Message, loss))
    assert isinstance(loss_result, str)
    assert loss_result.startswith("DataLoss - The application is too slow")
    assert "DataLoss" in loss_result
    assert "ACB-topic" in loss_result
    assert processMiscEvents(cast(blpapi.Message, ScriptedMessage(message_type="OK"))) is False


def test_process_misc_events_data_loss_without_correlation_id_reports_none_topic() -> None:
    loss = ScriptedMessage(message_type="DataLoss", has_correlation_id=False)
    result = processMiscEvents(cast(blpapi.Message, loss))
    assert isinstance(result, str)
    assert "DataLoss" in result
    assert "lost for topic None" in result


def test_get_market_data_without_correlation_id_yields_none_ticker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    message = ScriptedMessage(children=[el("PX_LAST", 10.5)], has_correlation_id=False)
    session = ScriptedSession([ScriptedEvent(blpapi.Event.SUBSCRIPTION_DATA, [message])])
    api = _make_api(monkeypatch, session)
    rows = api.get_market_data("ACB VN Equity", ["PX_LAST"], info="PX_LAST")
    row = next(rows)
    assert row == {"TICKER": None, "FIELD": "PX_LAST", "PX_LAST": 10.5}
    cast(Any, rows).close()
    assert len(session.subscribe_calls) == 1
    assert len(session.unsubscribe_calls) == 1


def test_print_contact_support_message(capsys: pytest.CaptureFixture[str]) -> None:
    printContactSupportMessage(cast(blpapi.Message, ScriptedMessage(request_id="REQ-1")))
    assert "REQ-1" in capsys.readouterr().out
    printContactSupportMessage(cast(blpapi.Message, ScriptedMessage(request_id=None)))
    assert capsys.readouterr().out == ""


# --- stock_info_1 filtering + report ------------------------------------------


class RecordingStockApi:
    def __init__(
        self, field_rows: list[dict[str, Any]], bond_rows: Optional[list[dict[str, Any]]] = None
    ) -> None:
        self.field_rows = field_rows
        self.bond_rows = bond_rows if bond_rows is not None else []
        self.field_calls: list[tuple[Any, Any]] = []
        self.bql_calls: list[Any] = []

    def get_field_data(
        self, tickers: Any = None, flds: Any = None, **kwargs: Any
    ) -> list[dict[str, Any]]:
        self.field_calls.append((tickers, flds))
        if isinstance(tickers, list):
            by_ticker = {row["ticker"]: row for row in self.field_rows}
            return [by_ticker[t] for t in tickers if t in by_ticker]
        return list(self.field_rows)

    def get_bql_data(self, expression: Any = None) -> list[dict[str, Any]]:
        self.bql_calls.append(expression)
        return self.bond_rows


EXPECTED_STOCK_FIELDS = [
    "MARKET_STATUS",
    "NAME",
    "LISTING_DATE",
    "ID_ISIN",
    "FISN",
    "EXCH_CODE",
    "ISSUE_DT",
    "MATURITY",
]


def test_stock_filter_qualified_instruments_and_bonds() -> None:
    gen = StockInfoReportGenerator(RecordingStockApi([]))
    bb_info = pd.DataFrame(
        [
            {"ticker": "ACB VN Equity", "MARKET_STATUS": "ACTV"},
            {"ticker": "FPT VN Equity", "MARKET_STATUS": "PRNA"},
            {"ticker": "BOND1", "MARKET_STATUS": None},
            {"ticker": "DEAD VN Equity", "MARKET_STATUS": "INACT"},
            {"ticker": "SUSP VN Equity", "MARKET_STATUS": "SUSP"},
        ]
    )
    instruments, bonds = gen.filter_qualified_tickers(bb_info)
    assert instruments == ["ACB VN Equity", "FPT VN Equity", "BOND1"]
    assert bonds == ["BOND1"]


def test_stock_product_code_prefixes() -> None:
    assert StockInfoReportGenerator.get_product_code("E1VN30 VN Equity") == "ETF"
    assert StockInfoReportGenerator.get_product_code("FUEVFVND VN Equity") == "ETF"
    assert StockInfoReportGenerator.get_product_code("ACB VN Equity") == "ST"


def test_stock_fetch_bb_info_forwards_exact_fields_and_tickers() -> None:
    rows = [
        {"ticker": "ACB VN Equity", "MARKET_STATUS": "ACTV"},
        {"ticker": "FPT VN Equity", "MARKET_STATUS": "PRNA"},
    ]
    api = RecordingStockApi(rows)
    gen = StockInfoReportGenerator(api)
    tickers = ["ACB VN Equity", "FPT VN Equity"]
    result = gen.fetch_bb_info(tickers=tickers)
    assert api.field_calls == [(tickers, EXPECTED_STOCK_FIELDS)]
    assert result["ticker"].tolist() == tickers


def test_stock_prepare_info_df_concatenates_ids() -> None:
    gen = StockInfoReportGenerator(RecordingStockApi([]))
    instruments = pd.DataFrame([{"ID": "ACB VN Equity"}, {"ID": "FPT VN Equity"}])
    bonds = pd.DataFrame([{"ID": "BOND1"}])
    info_df = gen.prepare_info_df(instruments, bonds)
    assert info_df["BB_Ticker"].tolist() == ["ACB VN Equity", "FPT VN Equity", "BOND1"]


def _stock_field_rows() -> list[dict[str, Any]]:
    return [
        {
            "ticker": "ACB VN Equity",
            "MARKET_STATUS": "ACTV",
            "NAME": "Asia Commercial Bank",
            "LISTING_DATE": "2000-01-01",
            "ID_ISIN": "ISIN-ACB",
            "FISN": "ACB Fisn",
            "EXCH_CODE": "HCM CITY EXCH",
            "ISSUE_DT": "",
            "MATURITY": "",
        },
        {
            "ticker": "FPT VN Equity",
            "MARKET_STATUS": "PRNA",
            "NAME": "FPT Corp",
            "LISTING_DATE": "2001-01-01",
            "ID_ISIN": "ISIN-FPT",
            "FISN": "FPT Fisn",
            "EXCH_CODE": "HANOI",
            "ISSUE_DT": "",
            "MATURITY": "",
        },
        {
            "ticker": "BOND1",
            "MARKET_STATUS": None,
            "NAME": "",
            "LISTING_DATE": "2010-01-01",
            "ID_ISIN": "ISIN-BOND",
            "FISN": "BondCo Ltd",
            "EXCH_CODE": "HANOI",
            "ISSUE_DT": "",
            "MATURITY": "2030-01-01",
        },
    ]


def _make_stock_generator(
    monkeypatch: pytest.MonkeyPatch, api: RecordingStockApi
) -> StockInfoReportGenerator:
    gen = StockInfoReportGenerator(api)

    async def fake_stock_info(session: Any) -> pd.DataFrame:
        return pd.DataFrame(
            [
                {"symbol": "ACB", "exchange": "HSX", "ID": "ACB VN Equity"},
                {"symbol": "FPT", "exchange": "HNX", "ID": "FPT VN Equity"},
            ]
        )

    async def fake_bond_info() -> pd.DataFrame:
        return pd.DataFrame([{"ID": "BOND1"}])

    monkeypatch.setattr(gen, "get_stock_cw_info", fake_stock_info)
    monkeypatch.setattr(gen, "get_bond_info", fake_bond_info)
    return gen


def test_stock_generate_report_records_carry_exchange_minqty_company(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = RecordingStockApi(_stock_field_rows(), bond_rows=[{"ID": "BOND1"}])
    gen = _make_stock_generator(monkeypatch, api)
    records = asyncio.run(gen.generate_stock_info_report())
    assert api.field_calls == [(["ACB VN Equity", "FPT VN Equity", "BOND1"], EXPECTED_STOCK_FIELDS)]
    by_symbol = {record["Symbol"]: record for record in records}
    assert set(by_symbol) == {"ACB", "FPT", "BOND1"}
    assert by_symbol["ACB"]["Exchange"] == "HSX"
    assert by_symbol["ACB"]["Min Qty"] == 100
    assert by_symbol["ACB"]["Company Name"] == "Asia Commercial Bank"
    assert by_symbol["ACB"]["Product Code"] == "ST"
    assert by_symbol["FPT"]["Exchange"] == "HNX"
    assert by_symbol["FPT"]["Min Qty"] == 10
    assert by_symbol["FPT"]["Company Name"] == "FPT Corp"
    # Bond: EXCH_CODE "HANOI" maps to HNX; company name comes from FISN.
    assert by_symbol["BOND1"]["Exchange"] == "HNX"
    assert by_symbol["BOND1"]["Min Qty"] == 10
    assert by_symbol["BOND1"]["Company Name"] == "BondCo Ltd"


def test_stock_generate_report_ticker_mismatch_raises_issue18(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Pin (issue #18): a Bloomberg-qualified instrument missing from the
    # FireAnt instrument list crashes with KeyError instead of a partial report.
    rows = _stock_field_rows()
    rows.append(
        {
            "ticker": "EXTRA VN Equity",
            "MARKET_STATUS": "ACTV",
            "NAME": "Extra Co",
            "LISTING_DATE": "2020-01-01",
            "ID_ISIN": "ISIN-X",
            "FISN": "",
            "EXCH_CODE": "HANOI",
            "ISSUE_DT": "",
            "MATURITY": "",
        }
    )
    api = RecordingStockApi(rows, bond_rows=[{"ID": "BOND1"}])
    gen = _make_stock_generator(monkeypatch, api)
    # fetch_bb_info is only asked for info_df tickers; make the fake return EXTRA too.
    original = api.get_field_data

    def get_field_data_with_extra(
        tickers: Any = None, flds: Any = None, **kwargs: Any
    ) -> list[dict[str, Any]]:
        result = original(tickers=tickers, flds=flds, **kwargs)
        result.append(rows[-1])
        return result

    monkeypatch.setattr(api, "get_field_data", get_field_data_with_extra)
    with pytest.raises(KeyError):
        asyncio.run(gen.generate_stock_info_report())


# --- blp1 session lifecycle ---------------------------------------------------


def test_blp1_start_success_and_idempotent_second_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession(start_result=True)
    api = _make_api(monkeypatch, session)
    api.start()
    assert api._started is True
    assert session.start_calls == 1
    api.start()
    assert session.start_calls == 1


def test_blp1_start_false_raises_connection_error_with_diagnostic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    diagnostic = ScriptedEvent(
        blpapi.Event.SESSION_STATUS,
        [ScriptedMessage(message_type="SessionStartupFailure")],
    )
    session = ScriptedSession(start_result=False, try_events=[diagnostic])
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to start Bloomberg session"):
        api.start()
    assert api._started is False
    # No diagnostic event available: still ConnectionError, no secondary crash.
    session2 = ScriptedSession(start_result=False)
    api2 = _make_api(monkeypatch, session2)
    with pytest.raises(ConnectionError, match="Failed to start Bloomberg session"):
        api2.start()


def test_blp1_start_raising_raises_connection_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession(start_result=RuntimeError("boom"))
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to start Bloomberg session"):
        api.start()
    assert api._started is False


def test_blp1_start_raising_marks_invalidated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession(start_result=RuntimeError("boom"))
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to start Bloomberg session"):
        api.start()
    assert api.invalidated is True


def test_blp1_start_false_marks_invalidated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession(start_result=False)
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to start Bloomberg session"):
        api.start()
    assert api.invalidated is True


def test_blp1_refresh_stop_failure_blocks_replacement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = ScriptedSession(start_result=True)
    second = ScriptedSession(start_result=True)
    created: list[ScriptedSession] = []

    def factory(*args: Any, **kwargs: Any) -> ScriptedSession:
        session = first if not created else second
        created.append(session)
        return session

    monkeypatch.setattr(blpapi, "Session", factory)
    api = blp1_module.BloombergApi()
    api.start()
    api._mark_invalidated()
    first._stop_error = RuntimeError("stop boom")
    with pytest.raises(ConnectionError, match="stop could not be confirmed"):
        api.start()
    assert created == [first]
    assert first.stop_calls == 1
    assert api.invalidated is True
    first._stop_error = None
    api.start()
    assert created == [first, second]
    assert second.start_calls == 1


def test_blp1_refresh_stop_false_blocks_replacement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = ScriptedSession(start_result=True, stop_result=False)
    second = ScriptedSession(start_result=True)
    created: list[ScriptedSession] = []

    def factory(*args: Any, **kwargs: Any) -> ScriptedSession:
        session = first if not created else second
        created.append(session)
        return session

    monkeypatch.setattr(blpapi, "Session", factory)
    api = blp1_module.BloombergApi()
    api.start()
    api._mark_invalidated()
    with pytest.raises(ConnectionError, match="stop could not be confirmed"):
        api.start()
    assert created == [first]
    assert first.stop_calls == 1
    assert api.invalidated is True
    first._stop_result = True
    api.start()
    assert created == [first, second]
    assert second.start_calls == 1


@pytest.mark.parametrize("start_result", [False, RuntimeError("boom")])
def test_blp1_failed_start_then_next_start_uses_fresh_session(
    monkeypatch: pytest.MonkeyPatch, start_result: Union[bool, BaseException]
) -> None:
    first = ScriptedSession(start_result=start_result)
    second = ScriptedSession(start_result=True)
    created: list[ScriptedSession] = []

    def factory(*args: Any, **kwargs: Any) -> ScriptedSession:
        session = first if not created else second
        created.append(session)
        return session

    monkeypatch.setattr(blpapi, "Session", factory)
    api = blp1_module.BloombergApi()
    with pytest.raises(ConnectionError, match="Failed to start Bloomberg session"):
        api.start()
    assert api.invalidated is True
    api.start()
    assert created == [first, second]
    assert first.stop_calls == 1
    assert second.start_calls == 1
    assert api.invalidated is False
    assert api._started is True


def test_blp1_close_after_start_stops_once_and_is_idempotent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession(start_result=True)
    api = _make_api(monkeypatch, session)
    api.start()
    assert session.stop_calls == 0
    assert api.close() is True
    assert api.close() is True
    assert session.stop_calls == 1
    assert api._started is False


def test_blp1_close_without_start_stops_once(monkeypatch: pytest.MonkeyPatch) -> None:
    session = ScriptedSession(start_result=True)
    api = _make_api(monkeypatch, session)
    assert session.start_calls == 0
    assert api.close() is True
    assert api.close() is True
    assert session.stop_calls == 1


def test_blp1_close_partial_construction_does_not_raise() -> None:
    api = object.__new__(blp1_module.BloombergApi)
    assert api.close() is True
    api.__del__()


def test_blp1_close_stop_failure_logged_without_raising(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    session = ScriptedSession(start_result=True, stop_error=RuntimeError("stop boom"))
    api = _make_api(monkeypatch, session)
    api.start()
    with caplog.at_level(logging.ERROR, logger=blp1_module.logger.name):
        assert api.close() is False
    assert api.close() is False
    assert session.stop_calls == 1
    assert api._started is False
    records = [r for r in caplog.records if "Failed to stop" in r.getMessage()]
    assert len(records) == 1
    assert records[0].exc_info is not None
    assert records[0].exc_info[0] is RuntimeError


def test_blp1_close_stop_false_is_not_confirmed(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    session = ScriptedSession(start_result=True, stop_result=False)
    api = _make_api(monkeypatch, session)
    api.start()
    with caplog.at_level(logging.ERROR, logger=blp1_module.logger.name):
        assert api.close() is False
    assert api.close() is False
    assert session.stop_calls == 1
    assert api._started is False
    assert api.invalidated is True
    records = [r for r in caplog.records if "Failed to stop" in r.getMessage()]
    assert len(records) == 1
    assert records[0].levelno == logging.ERROR


def test_pooled_native_stop_false_quarantines_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession(start_result=True, stop_result=False)
    monkeypatch.setattr(blpapi, "Session", _session_factory(session))

    def factory() -> blp1_module.BloombergApi:
        api = blp1_module.BloombergApi()
        api.start()
        return api

    pool = SessionPool(factory, size=1, wait_seconds=0.1)
    with pool.acquire() as api:
        api._mark_invalidated()
    assert session.stop_calls == 1
    assert pool.quarantined_count == 1
    assert pool.slots_used == 1
    with pytest.raises(ConnectionError, match="pool exhausted"):
        pool.acquire()
    pool.shutdown()


@pytest.mark.parametrize(
    ("stop_error", "stop_result"),
    [(RuntimeError("stop boom"), True), (None, False)],
    ids=["exception", "false"],
)
def test_pooled_refresh_stop_failure_stays_quarantined_after_cleanup_confirms(
    monkeypatch: pytest.MonkeyPatch,
    stop_error: Optional[BaseException],
    stop_result: bool,
) -> None:
    first = ScriptedSession(start_result=True)
    second = ScriptedSession(start_result=True)
    created: list[ScriptedSession] = []

    def session_factory(*args: Any, **kwargs: Any) -> ScriptedSession:
        session = first if not created else second
        created.append(session)
        return session

    monkeypatch.setattr(blpapi, "Session", session_factory)

    def api_factory() -> blp1_module.BloombergApi:
        api = blp1_module.BloombergApi()
        api.start()
        return api

    pool = SessionPool(api_factory, size=1, wait_seconds=0.1)
    with pool.acquire() as api:
        api._mark_invalidated()
        first._stop_error = stop_error
        first._stop_result = stop_result
        with pytest.raises(ConnectionError, match="stop could not be confirmed"):
            api.start()
        assert created == [first]
        assert first.stop_calls == 1
        # Later cleanup stop succeeds if attempted.
        first._stop_error = None
        first._stop_result = True
    assert first.stop_calls == 2
    assert pool.quarantined_count == 1
    assert pool.slots_used == 1
    with pytest.raises(ConnectionError, match="pool exhausted"):
        pool.acquire()
    assert created == [first]
    pool.shutdown()


_OPEN_FAILURE_CASES: list[tuple[str, str, Any]] = [
    ("field_search", "//blp/apiflds", "Failed to open //blp/apiflds"),
    ("get_field_data", "//blp/refdata", "Failed to open //blp/refdata"),
    ("get_bulk_data", "//blp/refdata", "Failed to open //blp/refdata"),
    ("get_historical_data", "//blp/refdata", "Failed to open //blp/refdata"),
    ("get_bql_data", "//blp/bqlsvc", "Failed to open //blp/bqlsvc"),
]


def _call_sync_method(api: blp1_module.BloombergApi, method: str) -> Any:
    if method == "field_search":
        return api.field_search("volume")
    if method == "get_field_data":
        return api.get_field_data(["ACB VN Equity"], ["PX_LAST"])
    if method == "get_bulk_data":
        return api.get_bulk_data(["ACB VN Equity"], ["PX_LAST"])
    if method == "get_historical_data":
        return api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
    return api.get_bql_data(expression="get(id)")


@pytest.mark.parametrize(("method", "service", "expected"), _OPEN_FAILURE_CASES)
def test_service_open_false_invalidates_without_retry(
    monkeypatch: pytest.MonkeyPatch, method: str, service: str, expected: Any
) -> None:
    session = ScriptedSession(open_service_result=False)
    api = _make_api(monkeypatch, session)
    if method == "field_search":
        with pytest.raises(ConnectionError, match="Failed to open //blp/apiflds"):
            _call_sync_method(api, method)
    else:
        assert _call_sync_method(api, method) == expected
    assert api.invalidated is True
    assert session.open_service_calls == [service]
    assert session.sent_requests == []


@pytest.mark.parametrize(("method", "service", "expected"), _OPEN_FAILURE_CASES)
def test_service_open_raise_invalidates_and_preserves_error(
    monkeypatch: pytest.MonkeyPatch, method: str, service: str, expected: Any
) -> None:
    session = ScriptedSession(open_service_result=RuntimeError("open boom"))
    api = _make_api(monkeypatch, session)
    with pytest.raises(RuntimeError, match="open boom"):
        _call_sync_method(api, method)
    assert api.invalidated is True
    assert session.open_service_calls == [service]
    assert session.sent_requests == []


def test_pooled_service_open_false_fresh_checkout_after_confirmed_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = ScriptedSession(open_service_result=False)
    second = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.RESPONSE,
                [_ref_message("FPT VN Equity", [el("PX_LAST", 42)])],
            )
        ]
    )
    created = _distinct_factory(monkeypatch, [first, second])

    def factory() -> blp1_module.ApiBB:
        api = blp1_module.ApiBB()
        api.start()
        return api

    pool = SessionPool(factory, size=1, wait_seconds=0.2)
    with pool.acquire() as api:
        assert api.get_field_data(["ACB VN Equity"], ["PX_LAST"]) == "Failed to open //blp/refdata"
        assert api.invalidated is True
    assert first.stop_calls == 1
    assert pool.slots_used == 0
    assert pool.quarantined_count == 0
    with pool.acquire() as api:
        assert api.get_field_data(["FPT VN Equity"], ["PX_LAST"]) == [
            {"ticker": "FPT VN Equity", "PX_LAST": 42.0}
        ]
    assert created == [first, second]
    pool.shutdown()


@pytest.mark.parametrize(
    ("stop_result", "stop_error"), [(False, None), (True, RuntimeError("stop boom"))]
)
def test_pooled_service_open_false_quarantines_after_unconfirmed_stop(
    monkeypatch: pytest.MonkeyPatch,
    stop_result: bool,
    stop_error: Optional[BaseException],
) -> None:
    session = ScriptedSession(
        open_service_result=False, stop_result=stop_result, stop_error=stop_error
    )
    monkeypatch.setattr(blpapi, "Session", _session_factory(session))

    def factory() -> blp1_module.BloombergApi:
        api = blp1_module.BloombergApi()
        api.start()
        return api

    pool = SessionPool(factory, size=1, wait_seconds=0.1)
    with pool.acquire() as api:
        assert api.get_field_data(["ACB VN Equity"], ["PX_LAST"]) == "Failed to open //blp/refdata"
        assert api.invalidated is True
    assert session.stop_calls == 1
    assert pool.quarantined_count == 1
    assert pool.slots_used == 1
    with pytest.raises(ConnectionError, match="pool exhausted"):
        pool.acquire()
    pool.shutdown()


def test_blp1_finalizer_after_close_does_not_stop_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession(start_result=True)
    api = _make_api(monkeypatch, session)
    api.start()
    assert api.close() is True
    del api
    gc.collect()
    assert session.stop_calls == 1


def test_blp1_start_after_timeout_uses_fresh_native_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = ScriptedSession([ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(25)])
    second = ScriptedSession(
        [ScriptedEvent(blpapi.Event.RESPONSE, [_field_search_message("VOLUME")])]
    )
    created: list[ScriptedSession] = []

    def factory(*args: Any, **kwargs: Any) -> ScriptedSession:
        session = first if not created else second
        created.append(session)
        return session

    monkeypatch.setattr(blpapi, "Session", factory)
    api = blp1_module.ApiBB()
    with pytest.raises(ConnectionError, match="timed out"):
        api.field_search("volume")
    assert created == [first]
    assert first.stop_calls == 1
    assert api.field_search("volume") == [_field_search_row("VOLUME")]
    assert created == [first, second]
    assert second.start_calls == 1
    assert first.start_calls == 1


# --- blp1 historical data -------------------------------------------------------


def _historical_message(ticker: str, rows: list[ScriptedElement]) -> ScriptedMessage:
    security_data = el(
        "securityData",
        children=[el("security", ticker), el("fieldData", children=rows)],
    )
    return ScriptedMessage([security_data])


def _historical_row(date: str, fields: list[ScriptedElement]) -> ScriptedElement:
    return el("row", children=[el("date", date)] + fields)


def _historical_events() -> list[ScriptedEvent]:
    partial_row = _historical_row("2024-01-01", [el("PX_LAST", "10.5"), el("VOLUME", "100")])
    final_row = _historical_row(
        "2024-01-02",
        [
            el("PX_LAST", 11, value_as_string_error=True),
            el("VOLUME", "200"),
        ],
    )
    return [
        ScriptedEvent(
            blpapi.Event.PARTIAL_RESPONSE,
            [_historical_message("ACB VN Equity", [partial_row])],
        ),
        ScriptedEvent(
            blpapi.Event.RESPONSE,
            [_historical_message("ACB VN Equity", [final_row])],
        ),
    ]


def test_historical_missing_tickers_or_fields_raise_before_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession()
    api = _make_api(monkeypatch, session)
    with pytest.raises(ValueError, match="Please provide tickers"):
        api.get_historical_data([], ["PX_LAST"], "20240101", "20240102")
    with pytest.raises(ValueError, match="Please provide fields"):
        api.get_historical_data(["ACB VN Equity"], [], "20240101", "20240102")
    assert session.sent_requests == []
    assert session.all_requests() == []
    assert session.open_service_calls == []


def test_historical_service_open_failure_returns_string_issue15(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Pin (issue #15): service-open failure returns a string instead of raising.
    session = ScriptedSession(open_service_result=False)
    api = _make_api(monkeypatch, session)
    result = api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
    assert result == "Failed to open //blp/refdata"


def test_historical_partial_response_rows_with_stringified_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession(_historical_events())
    api = _make_api(monkeypatch, session)
    rows = api.get_historical_data(["ACB VN Equity"], ["PX_LAST", "VOLUME"], "20240101", "20240102")
    assert rows == [
        {
            "ticker": "ACB VN Equity",
            "date": "2024-01-01",
            "PX_LAST": "10.5",
            "VOLUME": "100",
        },
        {
            "ticker": "ACB VN Equity",
            "date": "2024-01-02",
            "PX_LAST": "11",
            "VOLUME": "200",
        },
    ]
    request = _only_request(session)
    assert ("append", "securities", "ACB VN Equity") in request.calls
    assert ("append", "fields", "PX_LAST") in request.calls
    assert ("set", "startDate", "20240101") in request.calls
    assert ("set", "endDate", "20240102") in request.calls


@pytest.mark.parametrize(
    "adjust,expected",
    [
        (
            "all",
            {
                "adjustmentNormal": True,
                "adjustmentAbnormal": True,
                "adjustmentSplit": True,
            },
        ),
        (
            "dvd",
            {
                "adjustmentNormal": True,
                "adjustmentAbnormal": True,
                "adjustmentSplit": False,
            },
        ),
        (
            "split",
            {
                "adjustmentNormal": False,
                "adjustmentAbnormal": False,
                "adjustmentSplit": True,
            },
        ),
        (
            "normal",
            {
                "adjustmentNormal": True,
                "adjustmentAbnormal": False,
                "adjustmentSplit": False,
            },
        ),
    ],
)
def test_historical_adjust_modes_map_to_request_elements(
    monkeypatch: pytest.MonkeyPatch, adjust: str, expected: dict[str, bool]
) -> None:
    session = ScriptedSession([ScriptedEvent(blpapi.Event.RESPONSE)])
    api = _make_api(monkeypatch, session)
    api.get_historical_data(
        ["ACB VN Equity"],
        ["PX_LAST"],
        "20240101",
        "20240102",
        adjust=adjust,
    )
    values = _only_request(session).set_values()
    actual = {key: values[key] for key in expected}
    assert actual == expected


def test_historical_df_true_returns_empty_dataframe_issue19(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Pin (issue #19): df=True guard looks for a "field" column that rows
    # never carry, so it always returns an empty DataFrame.
    session = ScriptedSession(_historical_events())
    api = _make_api(monkeypatch, session)
    result = api.get_historical_data(
        ["ACB VN Equity"],
        ["PX_LAST", "VOLUME"],
        "20240101",
        "20240102",
        df=True,
    )
    assert isinstance(result, pd.DataFrame)
    assert result.empty
    assert list(result.columns) == []


def _historical_response_event(date: str = "2024-01-01") -> ScriptedEvent:
    row = _historical_row(date, [el("PX_LAST", "10.5")])
    return ScriptedEvent(
        blpapi.Event.RESPONSE,
        [_historical_message("ACB VN Equity", [row])],
    )


def test_historical_only_timeouts_raise_connection_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(25)]
    events.append(_historical_response_event())
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to retrieve historical data from Bloomberg"):
        api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
    assert session.stop_calls == 1
    assert len(session.queue) == 0
    assert session.next_event_timeouts == [500] * 21


def test_historical_cumulative_timeouts_across_partials_raise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    partial = _historical_events()[0]
    events = [
        partial,
        *[ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(10)],
        partial,
        *[ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(11)],
        _historical_response_event(),
    ]
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to retrieve historical data from Bloomberg"):
        api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
    assert session.stop_calls == 1


def test_historical_only_session_status_events_raise_connection_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [ScriptedEvent(blpapi.Event.SESSION_STATUS) for _ in range(25)]
    events.append(_historical_response_event())
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to retrieve historical data from Bloomberg"):
        api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
    assert session.stop_calls == 1
    assert session.next_event_timeouts == [500] * 21


def test_historical_only_non_failure_request_status_events_raise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [
        ScriptedEvent(
            blpapi.Event.REQUEST_STATUS,
            [ScriptedMessage(message_type="RequestStarted")],
        )
        for _ in range(25)
    ]
    events.append(_historical_response_event())
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to retrieve historical data from Bloomberg"):
        api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
    assert session.stop_calls == 1


def test_historical_request_failure_first_event_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.REQUEST_STATUS,
                [ScriptedMessage(message_type="RequestFailure")],
            ),
            _historical_response_event(),
        ]
    )
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to retrieve historical data from Bloomberg"):
        api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
    assert session.stop_calls == 1


def test_historical_request_failure_after_partial_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession(
        [
            _historical_events()[0],
            ScriptedEvent(
                blpapi.Event.REQUEST_STATUS,
                [ScriptedMessage(message_type="RequestFailure")],
            ),
            _historical_response_event(),
        ]
    )
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to retrieve historical data from Bloomberg"):
        api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
    assert session.stop_calls == 1


def test_historical_timeouts_exactly_at_bound_then_response_returns_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(20)]
    events.append(_historical_response_event())
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    rows = api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
    assert rows == [{"ticker": "ACB VN Equity", "date": "2024-01-01", "PX_LAST": "10.5"}]
    assert session.stop_calls == 0
    assert session.next_event_timeouts == [500] * 21


def test_historical_after_timeout_stop_later_call_returns_only_own_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(25)]
    events.append(_historical_response_event())
    session = ScriptedSession(events)
    api = _make_apibb(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to retrieve historical data from Bloomberg"):
        api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
    assert api._started is False
    session.queue.append(_historical_response_event("2024-01-03"))
    rows = api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
    assert rows == [{"ticker": "ACB VN Equity", "date": "2024-01-03", "PX_LAST": "10.5"}]
    assert session.start_calls == 2


def test_historical_stop_failure_does_not_mask_timeout_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    events = [ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(25)]
    session = ScriptedSession(events, stop_error=RuntimeError("stop boom"))
    api = _make_apibb(monkeypatch, session)
    with (
        caplog.at_level(logging.ERROR, logger=blp1_module.logger.name),
        pytest.raises(ConnectionError, match="Failed to retrieve historical data from Bloomberg"),
    ):
        api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
    assert api._started is False
    assert session.stop_calls == 1
    stop_records = [r for r in caplog.records if "Failed to stop" in r.getMessage()]
    assert len(stop_records) == 1
    assert stop_records[0].levelno == logging.ERROR
    assert stop_records[0].exc_info is not None
    assert stop_records[0].exc_info[0] is RuntimeError
    session._stop_error = None


def test_historical_partial_response_resets_non_progress_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [
        *[ScriptedEvent(blpapi.Event.SESSION_STATUS) for _ in range(15)],
        _historical_events()[0],
        *[ScriptedEvent(blpapi.Event.SESSION_STATUS) for _ in range(15)],
        _historical_response_event("2024-01-02"),
    ]
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    rows = api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
    assert rows == [
        {"ticker": "ACB VN Equity", "date": "2024-01-01", "PX_LAST": "10.5"},
        {"ticker": "ACB VN Equity", "date": "2024-01-02", "PX_LAST": "10.5"},
    ]
    assert session.stop_calls == 0


def test_historical_content_free_partials_raise_at_non_progress_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [ScriptedMessage()]) for _ in range(25)]
    events.append(_historical_response_event())
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to retrieve historical data from Bloomberg"):
        api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
    assert session.stop_calls == 1
    assert session.next_event_timeouts == [500] * 21


def test_historical_abort_causes_are_logged_distinctly(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    timeout_session = ScriptedSession([ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(25)])
    timeout_api = _make_api(monkeypatch, timeout_session)
    with (
        caplog.at_level(logging.ERROR, logger=blp1_module.logger.name),
        pytest.raises(ConnectionError, match="Failed to retrieve historical data from Bloomberg"),
    ):
        timeout_api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
    timeout_causes = [
        str(r.exc_info[1]) for r in caplog.records if r.exc_info and r.exc_info[1] is not None
    ]
    assert any("timed out" in cause for cause in timeout_causes)

    caplog.clear()
    stalled_session = ScriptedSession(
        [ScriptedEvent(blpapi.Event.SESSION_STATUS) for _ in range(25)]
    )
    stalled_api = _make_api(monkeypatch, stalled_session)
    with (
        caplog.at_level(logging.ERROR, logger=blp1_module.logger.name),
        pytest.raises(ConnectionError, match="Failed to retrieve historical data from Bloomberg"),
    ):
        stalled_api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
    stalled_causes = [
        str(r.exc_info[1]) for r in caplog.records if r.exc_info and r.exc_info[1] is not None
    ]
    assert any("stalled" in cause for cause in stalled_causes)


def test_historical_request_failure_logs_failure_message(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    session = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.REQUEST_STATUS,
                [ScriptedMessage(message_type="RequestFailure", py_value="invalid field XYZ")],
            ),
            _historical_response_event(),
        ]
    )
    api = _make_api(monkeypatch, session)
    with (
        caplog.at_level(logging.ERROR, logger=blp1_module.logger.name),
        pytest.raises(ConnectionError, match="Failed to retrieve historical data from Bloomberg"),
    ):
        api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
    failure_records = [r for r in caplog.records if "invalid field XYZ" in r.getMessage()]
    assert len(failure_records) == 1
    assert failure_records[0].levelno == logging.ERROR
    assert session.stop_calls == 1


@pytest.mark.parametrize("message_type", ["SessionTerminated", "SessionStartupFailure"])
def test_historical_terminal_session_event_raises_without_poll_and_not_idle(
    monkeypatch: pytest.MonkeyPatch, message_type: str
) -> None:
    first = ScriptedSession(
        [
            _historical_events()[0],
            ScriptedEvent(
                blpapi.Event.SESSION_STATUS,
                [ScriptedMessage(message_type=message_type)],
            ),
            _historical_response_event("2024-01-02"),
        ]
    )
    second = ScriptedSession([_historical_response_event("2024-01-03")])
    pool, created = _one_slot_pool(monkeypatch, [first, second])
    with pool.acquire() as api:
        with pytest.raises(
            ConnectionError, match="Failed to retrieve historical data from Bloomberg"
        ):
            api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
        assert api.invalidated is True
    assert first.next_event_timeouts == [500, 500]
    assert first.stop_calls == 1
    assert pool.idle_count == 0
    with pool.acquire() as api:
        rows = api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
        assert rows == [{"ticker": "ACB VN Equity", "date": "2024-01-03", "PX_LAST": "10.5"}]
    assert created == [first, second]
    pool.shutdown()


@pytest.mark.parametrize(
    ("stop_error", "stop_result"),
    [(RuntimeError("stop boom"), True), (None, False)],
    ids=["exception", "false"],
)
def test_pooled_historical_abort_stop_failure_stays_quarantined_after_cleanup_confirms(
    monkeypatch: pytest.MonkeyPatch,
    stop_error: Optional[BaseException],
    stop_result: bool,
) -> None:
    first = ScriptedSession(
        [
            _historical_events()[0],
            ScriptedEvent(
                blpapi.Event.SESSION_STATUS,
                [ScriptedMessage(message_type="SessionTerminated")],
            ),
            _historical_response_event("2024-01-02"),
        ],
        stop_error=stop_error,
        stop_result=stop_result,
    )
    second = ScriptedSession([_historical_response_event("2024-01-03")])
    pool, created = _one_slot_pool(monkeypatch, [first, second])
    with pool.acquire() as api:
        with pytest.raises(
            ConnectionError, match="Failed to retrieve historical data from Bloomberg"
        ):
            api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
        assert api.invalidated is True
        assert created == [first]
        assert first.next_event_timeouts == [500, 500]
        # Later cleanup stop succeeds if attempted.
        first._stop_error = None
        first._stop_result = True
    assert first.stop_calls == 2
    assert pool.quarantined_count == 1
    assert pool.slots_used == 1
    with pytest.raises(ConnectionError, match="pool exhausted"):
        pool.acquire()
    assert created == [first]
    pool.shutdown()


@pytest.mark.parametrize("method", ["get_field_data", "get_bulk_data"])
def test_pooled_reference_interrupt_at_send_discards_session(
    monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    interrupt = KeyboardInterrupt()
    first = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.RESPONSE, [_ref_message("ZZZ VN Equity", [el("PX_LAST", 99)])]
            )
        ],
        send_error=interrupt,
        send_error_submitted=True,
    )
    second = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.RESPONSE, [_ref_message("ACB VN Equity", [el("PX_LAST", 10.5)])]
            )
        ]
    )
    pool, created = _one_slot_pool(monkeypatch, [first, second])
    with pool.acquire() as api:
        with pytest.raises(KeyboardInterrupt) as excinfo:
            getattr(api, method)(["ACB VN Equity"], ["PX_LAST"])
        assert excinfo.value is interrupt
        assert len(first.sent_requests) == 1
        assert api.invalidated is True
        assert created == [first]
    assert first.stop_calls == 1
    with pool.acquire() as api:
        result = getattr(api, method)(["ACB VN Equity"], ["PX_LAST"])
    assert created == [first, second]
    assert result[0]["ticker"] == "ACB VN Equity"
    pool.shutdown()


@pytest.mark.parametrize("operation", ["historical", "bql"])
def test_pooled_interrupt_during_receive_discards_session(
    monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    if operation == "historical":
        queued = _historical_response_event("2024-01-02")
        fresh = _historical_response_event("2024-01-03")

        def call(api: Any) -> Any:
            return api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
    else:
        queued = ScriptedEvent(
            blpapi.Event.RESPONSE,
            [_bql_message({"last_price": {"valuesColumn": {"values": [10.5]}}})],
        )
        fresh = ScriptedEvent(
            blpapi.Event.RESPONSE,
            [_bql_message({"last_price": {"valuesColumn": {"values": [42]}}})],
        )

        def call(api: Any) -> Any:
            return api.get_bql_data(expression="get(id)")

    first = ScriptedSession([queued], next_error=KeyboardInterrupt())
    second = ScriptedSession([fresh])
    pool, created = _one_slot_pool(monkeypatch, [first, second])
    with pool.acquire() as api:
        with pytest.raises(KeyboardInterrupt):
            call(api)
        assert api.invalidated is True
        assert created == [first]
        assert first.next_event_timeouts == [500]
    assert first.stop_calls == 1
    with pool.acquire() as api:
        result = call(api)
    assert created == [first, second]
    if operation == "historical":
        assert "2024-01-03" in {str(row["date"])[:10] for row in result}
    else:
        assert result == {"Last Price": [42]}
    pool.shutdown()


def test_pooled_interrupt_with_unconfirmed_stop_is_quarantined(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = ScriptedSession(
        [_historical_response_event("2024-01-02")],
        next_error=KeyboardInterrupt(),
        stop_result=False,
    )
    second = ScriptedSession([_historical_response_event("2024-01-03")])
    pool, created = _one_slot_pool(monkeypatch, [first, second])
    with pool.acquire() as api:
        with pytest.raises(KeyboardInterrupt):
            api.get_historical_data(["ACB VN Equity"], ["PX_LAST"], "20240101", "20240102")
        assert api.invalidated is True
    assert pool.quarantined_count == 1
    assert pool.slots_used == 1
    with pytest.raises(ConnectionError, match="pool exhausted"):
        pool.acquire()
    assert created == [first]
    pool.shutdown()


# --- blp1 BQL -------------------------------------------------------------------


def _bql_message(results: dict[str, Any]) -> ScriptedMessage:
    return ScriptedMessage(py_value=json.dumps({"results": results}))


def test_bql_service_open_failure_returns_string_issue15(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Pin (issue #15): service-open failure returns a string instead of raising.
    session = ScriptedSession(open_service_result=False)
    api = _make_api(monkeypatch, session)
    assert api.get_bql_data(expression="get(id)") == "Failed to open //blp/bqlsvc"


def test_bql_parses_results_id_column_and_title_cases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    partial = _bql_message({"volume_by_day": {"valuesColumn": {"values": [100, 200]}}})
    final = _bql_message(
        {
            "last_price": {
                "valuesColumn": {"values": [10.5, 11.0]},
                "idColumn": {"values": ["ACB VN Equity", "FPT VN Equity"]},
            }
        }
    )
    session = ScriptedSession(
        [
            ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [partial]),
            ScriptedEvent(blpapi.Event.RESPONSE, [final]),
        ]
    )
    api = _make_api(monkeypatch, session)
    result = api.get_bql_data(expression="get(id)")
    assert result == {
        "Volume By Day": [100, 200],
        "Last Price": [10.5, 11.0],
        "ID": ["ACB VN Equity", "FPT VN Equity"],
    }
    request = _only_request(session)
    assert ("set", "expression", "get(id)") in request.calls


def test_bql_send_exception_raises_connection_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession(send_error=RuntimeError("send failed"))
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to execute BQL query"):
        api.get_bql_data(expression="get(id)")


def test_bql_parse_exception_raises_connection_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession(
        [ScriptedEvent(blpapi.Event.RESPONSE, [ScriptedMessage(py_value="not-json")])]
    )
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to execute BQL query"):
        api.get_bql_data(expression="get(id)")


def _bql_response_event() -> ScriptedEvent:
    return ScriptedEvent(
        blpapi.Event.RESPONSE,
        [_bql_message({"last_price": {"valuesColumn": {"values": [10.5]}}})],
    )


def test_bql_only_timeouts_raise_connection_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(25)]
    events.append(_bql_response_event())
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to execute BQL query"):
        api.get_bql_data(expression="get(id)")
    assert session.stop_calls == 1
    assert session.next_event_timeouts == [500] * 21


def test_bql_only_session_status_events_raise_connection_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [ScriptedEvent(blpapi.Event.SESSION_STATUS) for _ in range(25)]
    events.append(_bql_response_event())
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to execute BQL query"):
        api.get_bql_data(expression="get(id)")
    assert session.stop_calls == 1
    assert session.next_event_timeouts == [500] * 21


def test_bql_only_non_failure_request_status_events_raise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [
        ScriptedEvent(
            blpapi.Event.REQUEST_STATUS,
            [ScriptedMessage(message_type="RequestStarted")],
        )
        for _ in range(25)
    ]
    events.append(_bql_response_event())
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to execute BQL query"):
        api.get_bql_data(expression="get(id)")
    assert session.stop_calls == 1


def test_bql_request_failure_first_event_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.REQUEST_STATUS,
                [ScriptedMessage(message_type="RequestFailure")],
            ),
            _bql_response_event(),
        ]
    )
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to execute BQL query"):
        api.get_bql_data(expression="get(id)")
    assert session.stop_calls == 1


def test_bql_request_failure_after_partial_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    partial = _bql_message({"volume_by_day": {"valuesColumn": {"values": [100, 200]}}})
    session = ScriptedSession(
        [
            ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [partial]),
            ScriptedEvent(
                blpapi.Event.REQUEST_STATUS,
                [ScriptedMessage(message_type="RequestFailure")],
            ),
            _bql_response_event(),
        ]
    )
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to execute BQL query"):
        api.get_bql_data(expression="get(id)")
    assert session.stop_calls == 1


def test_bql_partial_response_resets_non_progress_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    partial = _bql_message({"volume_by_day": {"valuesColumn": {"values": [100, 200]}}})
    events = [
        *[ScriptedEvent(blpapi.Event.SESSION_STATUS) for _ in range(15)],
        ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [partial]),
        *[ScriptedEvent(blpapi.Event.SESSION_STATUS) for _ in range(15)],
        _bql_response_event(),
    ]
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    assert api.get_bql_data(expression="get(id)") == {
        "Volume By Day": [100, 200],
        "Last Price": [10.5],
    }
    assert session.stop_calls == 0


def test_bql_content_free_partials_raise_at_non_progress_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [_bql_message({})]) for _ in range(25)]
    events.append(_bql_response_event())
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to execute BQL query"):
        api.get_bql_data(expression="get(id)")
    assert session.stop_calls == 1
    assert session.next_event_timeouts == [500] * 21


def test_bql_cumulative_timeouts_across_partials_raise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    partial = _bql_message({"volume_by_day": {"valuesColumn": {"values": [100, 200]}}})
    events = [
        ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [partial]),
        *[ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(10)],
        ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [partial]),
        *[ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(11)],
        _bql_response_event(),
    ]
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to execute BQL query"):
        api.get_bql_data(expression="get(id)")
    assert session.stop_calls == 1


def test_bql_timeouts_exactly_at_bound_then_response_returns_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(20)]
    events.append(_bql_response_event())
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)
    assert api.get_bql_data(expression="get(id)") == {"Last Price": [10.5]}
    assert session.stop_calls == 0
    assert session.next_event_timeouts == [500] * 21


def test_bql_after_timeout_stop_later_call_returns_only_own_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(25)]
    events.append(_bql_response_event())
    session = ScriptedSession(events)
    api = _make_apibb(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to execute BQL query"):
        api.get_bql_data(expression="get(id)")
    assert api._started is False
    session.queue.append(
        ScriptedEvent(
            blpapi.Event.RESPONSE,
            [_bql_message({"other_metric": {"valuesColumn": {"values": [42]}}})],
        )
    )
    assert api.get_bql_data(expression="get(id)") == {"Other Metric": [42]}
    assert session.start_calls == 2


def test_bql_stop_failure_does_not_mask_timeout_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    events = [ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(25)]
    session = ScriptedSession(events, stop_error=RuntimeError("stop boom"))
    api = _make_apibb(monkeypatch, session)
    with (
        caplog.at_level(logging.ERROR, logger=blp1_module.logger.name),
        pytest.raises(ConnectionError, match="Failed to execute BQL query"),
    ):
        api.get_bql_data(expression="get(id)")
    assert api._started is False
    assert session.stop_calls == 1
    stop_records = [r for r in caplog.records if "Failed to stop" in r.getMessage()]
    assert len(stop_records) == 1
    assert stop_records[0].levelno == logging.ERROR
    assert stop_records[0].exc_info is not None
    assert stop_records[0].exc_info[0] is RuntimeError


def test_bql_request_failure_logs_failure_message(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    session = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.REQUEST_STATUS,
                [ScriptedMessage(message_type="RequestFailure", py_value="invalid field XYZ")],
            ),
            _bql_response_event(),
        ]
    )
    api = _make_api(monkeypatch, session)
    with (
        caplog.at_level(logging.ERROR, logger=blp1_module.logger.name),
        pytest.raises(ConnectionError, match="Failed to execute BQL query"),
    ):
        api.get_bql_data(expression="get(id)")
    failure_records = [r for r in caplog.records if "invalid field XYZ" in r.getMessage()]
    assert len(failure_records) == 1
    assert failure_records[0].levelno == logging.ERROR
    assert session.stop_calls == 1


@pytest.mark.parametrize("message_type", ["SessionTerminated", "SessionStartupFailure"])
def test_bql_terminal_session_event_raises_without_poll_and_not_idle(
    monkeypatch: pytest.MonkeyPatch, message_type: str
) -> None:
    first = ScriptedSession(
        [
            ScriptedEvent(
                blpapi.Event.PARTIAL_RESPONSE,
                [_bql_message({"volume_by_day": {"valuesColumn": {"values": [100, 200]}}})],
            ),
            ScriptedEvent(
                blpapi.Event.SESSION_STATUS,
                [ScriptedMessage(message_type=message_type)],
            ),
            _bql_response_event(),
        ]
    )
    second = ScriptedSession([_bql_response_event()])
    pool, created = _one_slot_pool(monkeypatch, [first, second])
    with pool.acquire() as api:
        with pytest.raises(ConnectionError, match="Failed to execute BQL query"):
            api.get_bql_data(expression="get(id)")
        assert api.invalidated is True
    assert first.next_event_timeouts == [500, 500]
    assert first.stop_calls == 1
    assert pool.idle_count == 0
    with pool.acquire() as api:
        assert api.get_bql_data(expression="get(id)") == {"Last Price": [10.5]}
    assert created == [first, second]
    pool.shutdown()


# --- ApiBB wrapper forwarding ---------------------------------------------------


def _patch_apibb_super(
    monkeypatch: pytest.MonkeyPatch, calls: list[tuple[str, dict[str, Any]]]
) -> None:
    def fake_field_search(_self: Any, search_spec: Any) -> Any:
        calls.append(("field_search", {"search_spec": search_spec}))
        return [{"field": 1}]

    def fake_get_field_data(_self: Any, tickers: Any, flds: Any, **kwargs: Any) -> Any:
        calls.append(("get_field_data", {"tickers": tickers, "flds": flds, "kwargs": kwargs}))
        return ["field-result"]

    def fake_get_bulk_data(_self: Any, tickers: Any, flds: Any, **kwargs: Any) -> Any:
        calls.append(("get_bulk_data", {"tickers": tickers, "flds": flds, "kwargs": kwargs}))
        return ["bulk-result"]

    def fake_get_historical_data(
        _self: Any, tickers: Any, fields: Any, start_date: Any, end_date: Any, **kwargs: Any
    ) -> Any:
        calls.append(
            (
                "get_historical_data",
                {
                    "tickers": tickers,
                    "fields": fields,
                    "start_date": start_date,
                    "end_date": end_date,
                    "kwargs": kwargs,
                },
            )
        )
        return [{"h": 1}]

    def fake_get_bql_data(_self: Any, expression: Any = None) -> Any:
        calls.append(("get_bql_data", {"expression": expression}))
        return {"ok": True}

    async def fake_get_intraday_data(
        _self: Any,
        data_type: Any = None,
        tickers: Any = None,
        eventTypes: Any = None,
        session_limiter: Any = None,
        **kwargs: Any,
    ) -> Any:
        # session_limiter is a named parameter (not part of kwargs): the
        # forwarding contract for Bloomberg intraday params is unchanged.
        assert session_limiter is None or isinstance(session_limiter, asyncio.Semaphore)
        calls.append(
            (
                "get_intraday_data",
                {
                    "data_type": data_type,
                    "tickers": tickers,
                    "eventTypes": eventTypes,
                    "kwargs": kwargs,
                },
            )
        )
        return [[{"row": 1}], [{"row": 2}]]

    def fake_get_index_members(_self: Any, indices: Any) -> Any:
        calls.append(("getIndexMembers", {"indices": indices}))
        return ["ACB VN Equity", "FPT VN Equity"]

    monkeypatch.setattr(blp1_module.BloombergApi, "field_search", fake_field_search)
    monkeypatch.setattr(blp1_module.BloombergApi, "get_field_data", fake_get_field_data)
    monkeypatch.setattr(blp1_module.BloombergApi, "get_bulk_data", fake_get_bulk_data)
    monkeypatch.setattr(blp1_module.BloombergApi, "get_historical_data", fake_get_historical_data)
    monkeypatch.setattr(blp1_module.BloombergApi, "get_bql_data", fake_get_bql_data)
    monkeypatch.setattr(blp1_module.BloombergApi, "get_intraday_data", fake_get_intraday_data)
    monkeypatch.setattr(blp1_module.ApiBB, "getIndexMembers", fake_get_index_members)


def _started_apibb(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[blp1_module.ApiBB, list[tuple[str, dict[str, Any]]]]:
    calls: list[tuple[str, dict[str, Any]]] = []
    _patch_apibb_super(monkeypatch, calls)
    api = _make_apibb(monkeypatch, ScriptedSession(start_result=True))
    return api, calls


def test_apibb_field_search_forwards(monkeypatch: pytest.MonkeyPatch) -> None:
    api, calls = _started_apibb(monkeypatch)
    assert api.field_search("volume") == [{"field": 1}]
    assert calls == [("field_search", {"search_spec": "volume"})]


def test_apibb_get_field_data_forwards_exact_args(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api, calls = _started_apibb(monkeypatch)
    result = api.get_field_data(["ACB"], ["PX_LAST"], cache=True)
    assert result == ["field-result"]
    assert calls == [
        (
            "get_field_data",
            {"tickers": ["ACB"], "flds": ["PX_LAST"], "kwargs": {"cache": True}},
        )
    ]


def test_apibb_get_bulk_data_forwards_exact_args(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api, calls = _started_apibb(monkeypatch)
    assert api.get_bulk_data("ACB", "PX_LAST") == ["bulk-result"]
    assert calls == [("get_bulk_data", {"tickers": "ACB", "flds": "PX_LAST", "kwargs": {}})]


def test_apibb_get_historical_data_forwards_exact_args(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api, calls = _started_apibb(monkeypatch)
    result = api.get_historical_data(["ACB"], ["PX_LAST"], "20240101", "20240102", adjust="dvd")
    assert result == [{"h": 1}]
    assert calls == [
        (
            "get_historical_data",
            {
                "tickers": ["ACB"],
                "fields": ["PX_LAST"],
                "start_date": "20240101",
                "end_date": "20240102",
                "kwargs": {"adjust": "dvd"},
            },
        )
    ]


def test_apibb_get_bql_data_forwards_exact_args(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api, calls = _started_apibb(monkeypatch)
    assert api.get_bql_data(expression="get(id)") == {"ok": True}
    assert calls == [("get_bql_data", {"expression": "get(id)"})]


def test_apibb_get_tick_data_forwards_and_flattens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api, calls = _started_apibb(monkeypatch)
    result = asyncio.run(api.get_tick_data(["ACB"], ["TRADE"], duration=30))
    assert result == [{"row": 1}, {"row": 2}]
    assert calls == [
        (
            "get_intraday_data",
            {
                "data_type": "tick",
                "tickers": ["ACB"],
                "eventTypes": ["TRADE"],
                "kwargs": {"duration": 30},
            },
        )
    ]


def test_apibb_get_bar_data_forwards_and_flattens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api, calls = _started_apibb(monkeypatch)
    result = asyncio.run(api.get_bar_data("ACB", "TRADE", interval=5))
    assert result == [{"row": 1}, {"row": 2}]
    assert calls == [
        (
            "get_intraday_data",
            {
                "data_type": "bar",
                "tickers": "ACB",
                "eventTypes": "TRADE",
                "kwargs": {"interval": 5},
            },
        )
    ]


def test_apibb_get_tick_data_by_index_forwards_members(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api, calls = _started_apibb(monkeypatch)
    result = asyncio.run(api.get_tick_data_by_index("VNINDEX", ["TRADE"]))
    assert result == [{"row": 1}, {"row": 2}]
    assert calls == [
        ("getIndexMembers", {"indices": "VNINDEX"}),
        (
            "get_intraday_data",
            {
                "data_type": "tick",
                "tickers": ["ACB VN Equity", "FPT VN Equity"],
                "eventTypes": ["TRADE"],
                "kwargs": {},
            },
        ),
    ]


def test_apibb_get_bar_data_by_index_forwards_members(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api, calls = _started_apibb(monkeypatch)
    result = asyncio.run(api.get_bar_data_by_index("VNINDEX", ["TRADE"]))
    assert result == [{"row": 1}, {"row": 2}]
    assert calls[0] == ("getIndexMembers", {"indices": "VNINDEX"})
    assert calls[1][0] == "get_intraday_data"
    assert calls[1][1]["data_type"] == "bar"
    assert calls[1][1]["tickers"] == ["ACB VN Equity", "FPT VN Equity"]


# --- async_handler _process_time ------------------------------------------------


def _make_handler(kind: str, start: Optional[str], end: Optional[str]) -> Any:
    if kind == "tick":
        return IntradayTickEventHandler(
            "ACB",
            "TRADE",
            start_datetime=start,
            end_datetime=end,
            duration=3600,
            tz="Asia/Ho_Chi_Minh",
        )
    return IntradayBarEventHandler(
        "ACB",
        "TRADE",
        start_datetime=start,
        end_datetime=end,
        interval=1,
        duration=3600,
        tz="Asia/Ho_Chi_Minh",
    )


@pytest.mark.parametrize("kind", ["tick", "bar"])
def test_process_time_both_start_and_end(kind: str) -> None:
    handler = _make_handler(kind, "2024-01-01T09:00:00", "2024-01-01T10:00:00")
    assert (handler.end_date_time - handler.start_date_time).total_seconds() == 3600
    # Instant compare, not wall clock: prod parses naive input in system
    # local tz before converting, so wall time depends on the machine tz.
    assert handler.start_date_time == datetime(2024, 1, 1, 9, 0, 0).astimezone()
    assert handler.end_date_time == datetime(2024, 1, 1, 10, 0, 0).astimezone()
    assert handler.start_date_time.utcoffset().total_seconds() == 7 * 3600
    assert "Asia/Ho_Chi_Minh" in str(handler.start_date_time.tzinfo)


@pytest.mark.parametrize("kind", ["tick", "bar"])
def test_process_time_only_start_derives_end(kind: str) -> None:
    handler = _make_handler(kind, "2024-01-01T09:00:00", None)
    assert (handler.end_date_time - handler.start_date_time).total_seconds() == 3600
    assert handler.start_date_time == datetime(2024, 1, 1, 9, 0, 0).astimezone()
    assert handler.end_date_time == datetime(2024, 1, 1, 10, 0, 0).astimezone()
    assert handler.start_date_time.utcoffset().total_seconds() == 7 * 3600


@pytest.mark.parametrize("kind", ["tick", "bar"])
def test_process_time_only_end_derives_start(kind: str) -> None:
    handler = _make_handler(kind, None, "2024-01-01T10:00:00")
    assert (handler.end_date_time - handler.start_date_time).total_seconds() == 3600
    assert handler.start_date_time == datetime(2024, 1, 1, 9, 0, 0).astimezone()
    assert handler.end_date_time == datetime(2024, 1, 1, 10, 0, 0).astimezone()
    assert handler.end_date_time.utcoffset().total_seconds() == 7 * 3600


@pytest.mark.parametrize("kind", ["tick", "bar"])
def test_process_time_neither_defaults_to_now_window(kind: str) -> None:
    tz = pytz_timezone("Asia/Ho_Chi_Minh")
    before = datetime.now(tz=tz)
    handler = _make_handler(kind, None, None)
    after = datetime.now(tz=tz)
    assert (handler.end_date_time - handler.start_date_time).total_seconds() == 3600
    assert before <= handler.end_date_time <= after
    assert handler.start_date_time.tzinfo is not None


# --- async_handler process_intra --------------------------------------------------


def _reset_async_session(
    monkeypatch: pytest.MonkeyPatch,
    events: list[ScriptedEvent],
    start_async_result: bool = True,
    stop_result: bool = True,
    stop_raises: Optional[BaseException] = None,
    started_event: Optional[asyncio.Event] = None,
    start_async_raises: Optional[BaseException] = None,
    stop_gate: Optional[Any] = None,
    stop_entered: Optional[Any] = None,
) -> None:
    monkeypatch.setattr(ScriptedAsyncSession, "events_to_drive", events)
    monkeypatch.setattr(ScriptedAsyncSession, "start_async_result", start_async_result)
    monkeypatch.setattr(ScriptedAsyncSession, "start_async_raises", start_async_raises)
    monkeypatch.setattr(ScriptedAsyncSession, "stop_gate", stop_gate)
    monkeypatch.setattr(ScriptedAsyncSession, "stop_entered", stop_entered)
    monkeypatch.setattr(ScriptedAsyncSession, "stop_result", stop_result)
    monkeypatch.setattr(ScriptedAsyncSession, "stop_raises", stop_raises)
    monkeypatch.setattr(ScriptedAsyncSession, "started_event", started_event)
    monkeypatch.setattr(ScriptedAsyncSession, "instances", [])
    monkeypatch.setattr(blpapi, "Session", ScriptedAsyncSession)


def test_process_intra_tick_selects_tick_handler_and_returns_prices(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tick_msg = ScriptedMessage(
        payload={
            "tickData": {
                "tickData": [
                    TickItem(
                        {
                            "time": "2024-01-01T09:00:00",
                            "type": "TRADE",
                            "value": 10.5,
                            "size": 100,
                        }
                    )
                ]
            }
        }
    )
    _reset_async_session(monkeypatch, [ScriptedEvent(blpapi.Event.RESPONSE, [tick_msg])])
    prices, stop_confirmed = asyncio.run(
        process_intra(blpapi.SessionOptions(), "tick", "ACB", ["TRADE"])
    )
    assert stop_confirmed is True
    assert prices == [
        {
            "ticker": "ACB",
            "time": "2024-01-01T09:00:00",
            "type": "TRADE",
            "value": 10.5,
            "size": 100,
        }
    ]
    assert ScriptedAsyncSession.instances[0].stop_calls == 1


def test_process_intra_bar_selects_bar_handler_and_returns_prices(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bar_msg = ScriptedMessage(
        payload={
            "barData": {
                "barTickData": [
                    {
                        "time": "2024-01-01T09:00:00",
                        "open": 10.0,
                        "high": 11.0,
                        "low": 9.0,
                        "close": 10.5,
                        "numEvents": 3,
                        "volume": 300,
                    }
                ]
            }
        }
    )
    _reset_async_session(monkeypatch, [ScriptedEvent(blpapi.Event.RESPONSE, [bar_msg])])
    prices, stop_confirmed = asyncio.run(
        process_intra(blpapi.SessionOptions(), "bar", "ACB", "TRADE")
    )
    assert stop_confirmed is True
    assert prices == [
        {
            "ticker": "ACB",
            "time": "2024-01-01T09:00:00",
            "open": 10.0,
            "high": 11.0,
            "low": 9.0,
            "close": 10.5,
            "numEvents": 3,
            "volume": 300,
        }
    ]
    assert ScriptedAsyncSession.instances[0].stop_calls == 1


def test_process_intra_start_async_false_raises_connection_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY (16.1): a constructed session that fails to start may still hold
    # native resources, so startup failure (false or raise) gets exactly
    # one stop attempt; the startup error is preserved and a confirmed
    # stop reports stop_confirmed=True so admission can recover the permit.
    outcome: dict[str, bool] = {}
    _reset_async_session(monkeypatch, [], start_async_result=False)
    with pytest.raises(ConnectionError, match="Failed to start async session"):
        asyncio.run(
            process_intra(blpapi.SessionOptions(), "tick", "ACB", ["TRADE"], stop_outcome=outcome)
        )
    assert ScriptedAsyncSession.instances[0].stop_calls == 1
    assert outcome == {"stop_confirmed": True}


@pytest.mark.parametrize("stop_mode", ["false", "raise"])
def test_process_intra_start_async_false_unconfirmed_stop_is_reported(
    monkeypatch: pytest.MonkeyPatch, stop_mode: str
) -> None:
    # WHY (16.1): unconfirmed stop after failed startup must quarantine
    # the permit (session may still be live) without replacing the
    # startup ConnectionError that tool error handling classifies.
    outcome: dict[str, bool] = {}
    _reset_async_session(
        monkeypatch,
        [],
        start_async_result=False,
        stop_result=stop_mode != "false",
        stop_raises=RuntimeError("stop boom") if stop_mode == "raise" else None,
    )
    with pytest.raises(ConnectionError, match="Failed to start async session"):
        asyncio.run(
            process_intra(blpapi.SessionOptions(), "tick", "ACB", ["TRADE"], stop_outcome=outcome)
        )
    assert ScriptedAsyncSession.instances[0].stop_calls == 1
    assert outcome == {"stop_confirmed": False}


@pytest.mark.parametrize("stop_mode", ["confirmed", "false", "raise"])
def test_process_intra_start_async_raises_stops_once_and_preserves_startup_error(
    monkeypatch: pytest.MonkeyPatch, stop_mode: str
) -> None:
    # WHY (16.1): a raising startAsync is the same startup failure as a
    # false return — one stop attempt, original exception preserved,
    # outcome holder decides permit recovery vs quarantine.
    startup_error = RuntimeError("start boom")
    expected = {"confirmed": True, "false": False, "raise": False}[stop_mode]
    outcome: dict[str, bool] = {}
    _reset_async_session(
        monkeypatch,
        [],
        start_async_raises=startup_error,
        stop_result=stop_mode != "false",
        stop_raises=RuntimeError("stop boom") if stop_mode == "raise" else None,
    )
    with pytest.raises(RuntimeError, match="start boom"):
        asyncio.run(
            process_intra(blpapi.SessionOptions(), "tick", "ACB", ["TRADE"], stop_outcome=outcome)
        )
    assert ScriptedAsyncSession.instances[0].stop_calls == 1
    assert outcome == {"stop_confirmed": expected}


def test_process_intra_times_out_when_handler_never_reaches_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Issue #7 regression: handler never sets bEnd, so the fetch must raise
    # TimeoutError at its own deadline instead of spinning forever.
    _reset_async_session(monkeypatch, [])

    async def run() -> Any:
        return await asyncio.wait_for(
            process_intra(blpapi.SessionOptions(), "tick", "ACB", ["TRADE"], timeout=0.05),
            timeout=2,
        )

    with pytest.raises(TimeoutError, match="timed out"):
        asyncio.run(run())
    assert ScriptedAsyncSession.instances[0].stop_calls == 1


@pytest.mark.parametrize("timeout", [0.0, -1.0, float("nan"), float("inf"), float("-inf")])
def test_process_intra_rejects_invalid_timeout_before_session_start(
    monkeypatch: pytest.MonkeyPatch, timeout: float
) -> None:
    _reset_async_session(monkeypatch, [])

    async def run() -> Any:
        return await asyncio.wait_for(
            process_intra(blpapi.SessionOptions(), "tick", "ACB", ["TRADE"], timeout=timeout),
            timeout=2,
        )

    with pytest.raises(ValueError, match="timeout.*positive"):
        asyncio.run(run())
    assert ScriptedAsyncSession.instances == []


def test_process_intra_cancellation_propagates_and_stops_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _reset_async_session(monkeypatch, [])

    async def run() -> None:
        task = asyncio.create_task(
            process_intra(blpapi.SessionOptions(), "tick", "ACB", ["TRADE"], timeout=60.0)
        )
        await asyncio.sleep(0.1)
        task.cancel()
        await asyncio.wait({task}, timeout=2)
        assert task.done()
        assert task.cancelled()

    asyncio.run(run())
    assert ScriptedAsyncSession.instances[0].stop_calls == 1


@pytest.mark.parametrize("kind", ["tick", "bar"])
@pytest.mark.parametrize(
    "event_type,message_type",
    [
        (blpapi.Event.SESSION_STATUS, "SessionStartupFailure"),
        (blpapi.Event.SESSION_STATUS, "SessionTerminated"),
        (blpapi.Event.SERVICE_STATUS, "ServiceOpenFailure"),
    ],
)
def test_process_intra_terminal_failure_raises_connection_error_promptly(
    monkeypatch: pytest.MonkeyPatch, kind: str, event_type: int, message_type: str
) -> None:
    event_arg: Union[str, list[str]] = ["TRADE"] if kind == "tick" else "TRADE"
    _reset_async_session(
        monkeypatch,
        [ScriptedEvent(event_type, [ScriptedMessage(message_type=message_type)])],
    )

    async def run() -> Any:
        return await asyncio.wait_for(
            process_intra(blpapi.SessionOptions(), kind, "ACB", event_arg, timeout=60.0),
            timeout=2,
        )

    with pytest.raises(ConnectionError, match=message_type):
        asyncio.run(run())
    assert ScriptedAsyncSession.instances[0].stop_calls == 1


@pytest.mark.parametrize("kind", ["tick", "bar"])
def test_process_intra_response_error_raises_connection_error_promptly(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    # WHY (17.1): a native responseError is an upstream rejection, not a
    # valid empty series. process_intra must surface it through the
    # existing handler.error -> ConnectionError path so fan-out can
    # classify all-rejected calls as connection failures. The raw
    # upstream payload stays out of the raised message (sanitized):
    # handler.error holds only the generic rejection text.
    event_arg: Union[str, list[str]] = ["TRADE"] if kind == "tick" else "TRADE"
    msg = ScriptedMessage(
        py_value={"responseError": "bad ticker secret-payload"},
        payload={"responseError": "bad ticker secret-payload"},
    )
    _reset_async_session(monkeypatch, [ScriptedEvent(blpapi.Event.RESPONSE, [msg])])

    async def run() -> Any:
        return await asyncio.wait_for(
            process_intra(blpapi.SessionOptions(), kind, "ACB", event_arg, timeout=60.0),
            timeout=2,
        )

    with pytest.raises(ConnectionError) as excinfo:
        asyncio.run(run())
    assert "secret-payload" not in str(excinfo.value)
    assert "bad ticker" not in str(excinfo.value)
    assert ScriptedAsyncSession.instances[0].stop_calls == 1


@pytest.mark.parametrize("kind", ["tick", "bar"])
def test_process_intra_valid_empty_response_returns_empty(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    # WHY (17.1): a successful response with no rows is valid empty data,
    # distinct from responseError rejection: it returns ([], True) and
    # must not raise.
    event_arg: Union[str, list[str]] = ["TRADE"] if kind == "tick" else "TRADE"
    if kind == "tick":
        payload: dict[str, Any] = {"tickData": {"tickData": []}}
    else:
        payload = {"barData": {"barTickData": []}}
    msg = ScriptedMessage(py_value={"data": payload}, payload=payload)
    _reset_async_session(monkeypatch, [ScriptedEvent(blpapi.Event.RESPONSE, [msg])])

    async def run() -> Any:
        return await asyncio.wait_for(
            process_intra(blpapi.SessionOptions(), kind, "ACB", event_arg, timeout=60.0),
            timeout=2,
        )

    assert asyncio.run(run()) == ([], True)
    assert ScriptedAsyncSession.instances[0].stop_calls == 1


def test_get_intraday_data_all_failures_raise_connection_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def failing_process_intra(*args: Any, **kwargs: Any) -> Any:
        raise ConnectionError("session down")

    monkeypatch.setattr(blp1_module, "process_intra", failing_process_intra)
    api = _make_api(monkeypatch, ScriptedSession([]))
    with pytest.raises(ConnectionError, match="session down"):
        asyncio.run(api.get_intraday_data("tick", ["ACB", "XYZ"], ["TRADE"]))


def test_get_intraday_data_partial_failure_returns_successful_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def flaky_process_intra(
        _options: Any, _data_type: Any, ticker: Any, _event_types: Any, **_kwargs: Any
    ) -> Any:
        if ticker == "ACB":
            raise ConnectionError("session down")
        return ([{"row": 1}], True)

    monkeypatch.setattr(blp1_module, "process_intra", flaky_process_intra)
    api = _make_api(monkeypatch, ScriptedSession([]))
    assert asyncio.run(api.get_intraday_data("tick", ["ACB", "XYZ"], ["TRADE"])) == [[{"row": 1}]]


@pytest.mark.parametrize("kind", ["tick", "bar"])
def test_get_intraday_data_all_rejected_without_data_raises_sanitized(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    # WHY (17.1): every worker rejected via native responseError (surfaced
    # as ConnectionError by process_intra) must fail the whole call with a
    # sanitized connection error carrying no rows and no raw upstream
    # payload. Uses the real process_intra coroutine + scripted session.
    secret = "rejected-secret-payload"
    msg = ScriptedMessage(
        py_value={"responseError": secret},
        payload={"responseError": secret},
    )
    _reset_async_session(monkeypatch, [ScriptedEvent(blpapi.Event.RESPONSE, [msg])])
    api = _make_api(monkeypatch, ScriptedSession([]))
    _reset_async_session(monkeypatch, [ScriptedEvent(blpapi.Event.RESPONSE, [msg])])
    event_types: Any = ["TRADE"]
    with pytest.raises(ConnectionError) as excinfo:
        asyncio.run(api.get_intraday_data(kind, ["ACB", "XYZ"], event_types))
    assert secret not in str(excinfo.value)


def test_get_intraday_data_mixed_rejection_and_success_returns_success_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY (17.1): mixed outcome -- one worker rejected (responseError ->
    # ConnectionError via the real coroutine), one ordinary failure, one
    # success -- returns only the successful rows; failures logged, not
    # fatal. Per-ticker scripting needs per-instance events, so the
    # rejection is driven through a fake process_intra raising the same
    # ConnectionError shape the real coroutine raises for responseError.
    async def mixed_process_intra(
        _options: Any, _data_type: Any, ticker: Any, _event_types: Any, **_kwargs: Any
    ) -> Any:
        if ticker == "REJ":
            raise ConnectionError("Intraday request rejected for REJ")
        if ticker == "BAD":
            raise ConnectionError("session down")
        return ([{"row": 1}], True)

    monkeypatch.setattr(blp1_module, "process_intra", mixed_process_intra)
    api = _make_api(monkeypatch, ScriptedSession([]))
    assert asyncio.run(api.get_intraday_data("tick", ["REJ", "BAD", "OK"], ["TRADE"])) == [
        [{"row": 1}]
    ]


def test_get_intraday_data_valid_empty_success_returns_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY (17.1): at least one worker succeeded with no rows (valid empty
    # response) -> successful empty result, not a connection error.
    msg = ScriptedMessage(
        py_value={"tickData": {"tickData": []}},
        payload={"tickData": {"tickData": []}},
    )
    _reset_async_session(monkeypatch, [ScriptedEvent(blpapi.Event.RESPONSE, [msg])])
    api = _make_api(monkeypatch, ScriptedSession([]))
    _reset_async_session(monkeypatch, [ScriptedEvent(blpapi.Event.RESPONSE, [msg])])
    assert asyncio.run(api.get_intraday_data("tick", ["ACB"], ["TRADE"])) == [[]]


def test_get_intraday_data_fanout_bounded_to_two_live_sessions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state: dict[str, int] = {"active": 0, "peak": 0}

    async def slow_process_intra(
        _options: Any, _data_type: Any, ticker: Any, event_type: Any, **_kwargs: Any
    ) -> Any:
        state["active"] += 1
        state["peak"] = max(state["peak"], state["active"])
        await asyncio.sleep(0.05)
        state["active"] -= 1
        return ([{"ticker": ticker, "eventType": event_type}], True)

    monkeypatch.setattr(blp1_module, "process_intra", slow_process_intra)
    api = _make_api(monkeypatch, ScriptedSession([]))
    results = asyncio.run(api.get_intraday_data("bar", ["ACB", "XYZ", "AAA"], ["TRADE", "BID"]))
    assert state["peak"] == 2
    assert results == [
        [{"ticker": ticker, "eventType": event_type}]
        for ticker in ("ACB", "XYZ", "AAA")
        for event_type in ("TRADE", "BID")
    ]


# --- 14.1 native stop-confirmation boundary ------------------------------------


@pytest.mark.parametrize("kind", ["tick", "bar"])
@pytest.mark.parametrize("stop_mode", ["false", "raise"])
def test_process_intra_unconfirmed_stop_preserves_success_and_reports_outcome(
    monkeypatch: pytest.MonkeyPatch, kind: str, stop_mode: str, caplog: pytest.LogCaptureFixture
) -> None:
    # WHY (14.1): a stop that raises or returns False must not mask a
    # successful fetch; the explicit outcome lets MCP admission quarantine
    # the permit instead of reusing capacity whose session may still live.
    tick_msg = ScriptedMessage(
        payload={
            "tickData": {
                "tickData": [
                    TickItem(
                        {
                            "time": "2024-01-01T09:00:00",
                            "type": "TRADE",
                            "value": 10.5,
                            "size": 100,
                        }
                    )
                ]
            }
        }
    )
    bar_msg = ScriptedMessage(
        payload={
            "barData": {
                "barTickData": [
                    {
                        "time": "2024-01-01T09:00:00",
                        "open": 10.0,
                        "high": 11.0,
                        "low": 9.0,
                        "close": 10.5,
                        "numEvents": 3,
                        "volume": 300,
                    }
                ]
            }
        }
    )
    if kind == "tick":
        events: list[ScriptedEvent] = [ScriptedEvent(blpapi.Event.RESPONSE, [tick_msg])]
        event_arg: Union[str, list[str]] = ["TRADE"]
    else:
        events = [ScriptedEvent(blpapi.Event.RESPONSE, [bar_msg])]
        event_arg = "TRADE"
    _reset_async_session(
        monkeypatch,
        events,
        stop_result=stop_mode != "false",
        stop_raises=RuntimeError("stop boom") if stop_mode == "raise" else None,
    )
    with caplog.at_level(logging.ERROR, logger="async_handler"):
        prices, stop_confirmed = asyncio.run(
            process_intra(blpapi.SessionOptions(), kind, "ACB", event_arg)
        )
    assert stop_confirmed is False
    assert prices
    assert ScriptedAsyncSession.instances[0].stop_calls == 1
    assert "stop" in caplog.text.lower()


def test_process_intra_unconfirmed_stop_does_not_mask_connection_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY (14.1/15.1): the original outcome wins; the unconfirmed stop is
    # reported through the caller-owned outcome holder so admission can
    # quarantine without depending on exception attributes (15.2).
    _reset_async_session(
        monkeypatch,
        [
            ScriptedEvent(
                blpapi.Event.SESSION_STATUS,
                [ScriptedMessage(message_type="SessionStartupFailure")],
            )
        ],
        stop_raises=RuntimeError("stop boom"),
    )
    outcome: dict[str, bool] = {}
    with pytest.raises(ConnectionError, match="SessionStartupFailure"):
        asyncio.run(
            process_intra(blpapi.SessionOptions(), "tick", "ACB", ["TRADE"], stop_outcome=outcome)
        )
    assert outcome == {"stop_confirmed": False}
    assert ScriptedAsyncSession.instances[0].stop_calls == 1


def test_process_intra_cancellation_unconfirmed_stop_records_outcome(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # WHY (15.1): cancellation must propagate unchanged and cleanup must
    # still decide capacity. The outcome rides the caller-owned holder,
    # not the exception: on Python 3.10 a cancelled task hands its awaiter
    # a fresh CancelledError, dropping custom attributes. The started
    # signal replaces elapsed sleeps, so cancellation lands after native
    # startup and before any response.
    async def run() -> tuple[BaseException, dict[str, bool]]:
        started = asyncio.Event()
        _reset_async_session(monkeypatch, [], stop_result=False, started_event=started)
        outcome: dict[str, bool] = {}
        task = asyncio.create_task(
            process_intra(
                blpapi.SessionOptions(),
                "tick",
                "ACB",
                ["TRADE"],
                timeout=60.0,
                stop_outcome=outcome,
            )
        )
        await asyncio.wait_for(started.wait(), timeout=2)
        task.cancel()
        try:
            await task
        except BaseException as exc:
            return exc, outcome
        raise AssertionError("cancelled task must raise")

    with caplog.at_level(logging.ERROR, logger="async_handler"):
        err, outcome = asyncio.run(run())
    assert isinstance(err, asyncio.CancelledError)
    assert outcome == {"stop_confirmed": False}
    assert ScriptedAsyncSession.instances[0].stop_calls == 1


def test_process_intra_cancellation_confirmed_stop_records_outcome(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY (15.1): confirmed cleanup after cancellation restores capacity;
    # the holder must say so explicitly, not merely omit a failure mark.
    async def run() -> tuple[BaseException, dict[str, bool]]:
        started = asyncio.Event()
        _reset_async_session(monkeypatch, [], stop_result=True, started_event=started)
        outcome: dict[str, bool] = {}
        task = asyncio.create_task(
            process_intra(
                blpapi.SessionOptions(),
                "tick",
                "ACB",
                ["TRADE"],
                timeout=60.0,
                stop_outcome=outcome,
            )
        )
        await asyncio.wait_for(started.wait(), timeout=2)
        task.cancel()
        try:
            await task
        except BaseException as exc:
            return exc, outcome
        raise AssertionError("cancelled task must raise")

    err, outcome = asyncio.run(run())
    assert isinstance(err, asyncio.CancelledError)
    assert outcome == {"stop_confirmed": True}
    assert ScriptedAsyncSession.instances[0].stop_calls == 1
