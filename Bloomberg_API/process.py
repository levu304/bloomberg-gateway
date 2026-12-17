from collections import OrderedDict
from collections.abc import Callable, Iterator
from typing import Any, Optional, Union

import blpapi
import numpy as np
from blpapi import Names
from quota_guard import raise_if_quota_limit


def rec_events(
    session: blpapi.Session,
    func: Callable[..., Iterator[Any]],
    on_abnormal: Optional[Callable[[], None]] = None,
    /,
    **kwargs: Any,
) -> Iterator[Any]:
    """
    Receive events received from Bloomberg
    Args:
        func: must be generator function
        on_abnormal: called once if completion is unconfirmed (timeout break,
            non-progress stall, terminal/failure message, or interrupted
            parsing/iteration)
        **kwargs: arguments for input function
    Yields:
        Elements of Bloomberg responses
    """
    timeout_counts = 0
    non_progress_counts = 0
    responses = [blpapi.Event.PARTIAL_RESPONSE, blpapi.Event.RESPONSE]
    timeout = kwargs.pop("timeout", 500)
    abnormal = False

    def _mark_abnormal() -> None:
        nonlocal abnormal
        if not abnormal:
            abnormal = True
            if on_abnormal is not None:
                on_abnormal()

    try:
        while True:
            ev = session.nextEvent(timeout=timeout)
            if ev.eventType() in responses:
                yielded = False
                for msg in ev:
                    for r in func(msg=msg, **kwargs):
                        yielded = True
                        yield r
                if ev.eventType() == blpapi.Event.RESPONSE:
                    break
                if yielded:
                    non_progress_counts = 0
                else:
                    non_progress_counts += 1
                    if non_progress_counts > 20:
                        _mark_abnormal()
                        break
            elif ev.eventType() == blpapi.Event.TIMEOUT:
                timeout_counts += 1
                if timeout_counts > 20:
                    _mark_abnormal()
                    break
            else:
                for msg in ev:
                    message_type = msg.messageType()
                    if message_type == blpapi.Names.REQUEST_FAILURE:
                        # Daily-exhaustion LIMIT in REQUEST_FAILURE: raise
                        # (when guard enabled) instead of the generic
                        # abnormal return; the except below marks abnormal.
                        raise_if_quota_limit(msg)
                    if message_type in (
                        blpapi.Names.SESSION_TERMINATED,
                        blpapi.Names.SESSION_STARTUP_FAILURE,
                        blpapi.Names.REQUEST_FAILURE,
                    ):
                        _mark_abnormal()
                        return
                non_progress_counts += 1
                if non_progress_counts > 20:
                    _mark_abnormal()
                    break
    except GeneratorExit:
        _mark_abnormal()
        raise
    except BaseException:
        _mark_abnormal()
        raise


def process_ref(msg: blpapi.message.Message, **kwargs: Any) -> Iterator[OrderedDict[str, Any]]:
    """
    Process reference messages from Bloomberg
    Args:
        msg: Bloomberg reference data messages from events
    Returns:
        dict
    """
    # LIMIT responses carry no securityData; raise instead of yielding [].
    raise_if_quota_limit(msg)
    data = None
    if msg.hasElement(blpapi.Name("securityData")):
        data = msg.getElement(blpapi.Name("securityData"))
    elif msg.hasElement(blpapi.Name("data")) and msg.getElement(blpapi.Name("data")).hasElement(
        blpapi.Name("securityData")
    ):
        data = msg.getElement(blpapi.Name("data")).getElement(blpapi.Name("securityData"))
    if not data:
        return iter([])  # type: ignore[return-value]  # early exit; for-loop callers discard the value

    for sec in data.values():
        ticker = sec.getElement(blpapi.Name("security")).getValue()
        for fld in sec.getElement(blpapi.Name("fieldData")).elements():
            info = [("ticker", ticker), ("field", str(fld.name()))]
            if fld.isArray():
                for item in fld.values():
                    yield OrderedDict(
                        info
                        + [
                            (str(elem.name()), None if elem.isNull() else elem.getValue())
                            for elem in item.elements()
                        ]
                    )
            else:
                yield OrderedDict(
                    info
                    + [
                        ("value", None if fld.isNull() else fld.getValue()),
                    ]
                )


def elemValue(element: blpapi.Element) -> Any:
    """
    Get value from element

    Args:
        element: Bloomberg element

    Returns:
        value
    """
    if element.isNull():
        return None
    try:
        value = element.getValue()
    except ValueError:
        return None
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, blpapi.name.Name):
        return str(value)
    return value


def checkFailures(session: blpapi.Session) -> None:
    """Checks failure events published by the session."""

    # Note that the loop uses 'session.tryNextEvent' as all events have
    # been produced before calling this function, but there could be no events
    # at all in the queue if the OS fails to allocate resources.
    while True:
        event = session.tryNextEvent()
        if event is None:
            return

        eventType = event.eventType()
        for msg in event:
            if processGenericMessage(eventType, msg):
                return


def processGenericMessage(eventType: int, message: blpapi.Message) -> Union[str, bool]:
    """Prints error information if the 'message' is a failure message."""

    messageType = message.messageType()

    # When using a session identity, i.e.
    # 'SessionOptions.setSessionIdentityOptions(AuthOptions)', token
    # generation failure, authorization failure or revocation terminates the
    # session, in which case, applications only need to check session status
    # messages. Applications don't need to handle token or authorization messages
    if eventType == blpapi.Event.SESSION_STATUS:
        if messageType == Names.SESSION_TERMINATED or messageType == Names.SESSION_STARTUP_FAILURE:
            return "Session failed to start or terminated"
    elif eventType == blpapi.Event.SERVICE_STATUS:
        if messageType == Names.SERVICE_OPEN_FAILURE:
            SERVICE_NAME = blpapi.Name("serviceName")
            serviceName = message.getElementAsString(SERVICE_NAME)
            return f"Failed to open {serviceName}"

    # Session OK
    return False


def processMiscEvents(msg: blpapi.Message) -> Union[str, bool]:
    if msg.messageType() == blpapi.Names.SLOW_CONSUMER_WARNING:
        return (
            f"{blpapi.Names.SLOW_CONSUMER_WARNING} - The event queue is "
            + "beginning to approach its maximum capacity and "
            + "the application is not processing the data fast "
            + "enough. This could lead to ticks being dropped"
            + " (DataLoss).\n"
        )
    elif msg.messageType() == blpapi.Names.SLOW_CONSUMER_WARNING_CLEARED:
        return (
            f"{blpapi.Names.SLOW_CONSUMER_WARNING_CLEARED} - the event "
            + "queue has shrunk enough that there is no "
            + "longer any immediate danger of overflowing the "
            + "queue. If any precautionary actions were taken "
            + "when SlowConsumerWarning message was delivered, "
            + "it is now safe to continue as normal.\n"
        )
    elif msg.messageType() == blpapi.Names.DATA_LOSS:
        print(msg)
        cid = msg.correlationId()
        topic = cid.value() if cid is not None else None
        return (
            f"{blpapi.Names.DATA_LOSS} - The application is too slow to "
            + "process events and the event queue is overflowing. "
            + f"Data is lost for topic {topic}.\n"
        )

    return False


def printContactSupportMessage(msg: blpapi.Message) -> None:
    """Prints contact support message."""

    # Messages can have associated RequestIds which
    # identify operations (related to them) through the network.
    requestId = msg.getRequestId()
    if requestId is not None:
        print(f"When contacting support, please provide RequestId {requestId}")
