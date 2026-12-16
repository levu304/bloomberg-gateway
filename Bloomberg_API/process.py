import blpapi
from blpapi import Names

from collections import OrderedDict
import numpy as np


def rec_events(session, func, **kwargs):
    """
    Receive events received from Bloomberg
    Args:
        func: must be generator function
        **kwargs: arguments for input function
    Yields:
        Elements of Bloomberg responses
    """
    timeout_counts = 0
    responses = [blpapi.Event.PARTIAL_RESPONSE, blpapi.Event.RESPONSE]
    timeout = kwargs.pop('timeout', 500)

    while True:
        ev = session.nextEvent(timeout=timeout)
        if ev.eventType() in responses:
            for msg in ev:
                for r in func(msg=msg, **kwargs):
                    yield r
            if ev.eventType() == blpapi.Event.RESPONSE:
                break
        elif ev.eventType() == blpapi.Event.TIMEOUT:
            timeout_counts += 1
            if timeout_counts > 20:
                break
        else:
            for _ in ev:
                if getattr(ev, 'messageType', lambda: None)() \
                        == blpapi.Name("SessionTerminated"): break


def process_ref(msg: blpapi.message.Message, **kwargs) -> dict:
    """
    Process reference messages from Bloomberg
    Args:
        msg: Bloomberg reference data messages from events
    Returns:
        dict
    """
    data = None
    if msg.hasElement('securityData'):
        data = msg.getElement('securityData')
    elif msg.hasElement('data') and \
            msg.getElement('data').hasElement('securityData'):
        data = msg.getElement('data').getElement('securityData')
    if not data: return iter([])

    for sec in data.values():
        ticker = sec.getElement('security').getValue()
        for fld in sec.getElement('fieldData').elements():
            info = [('ticker', ticker), ('field', str(fld.name()))]
            if fld.isArray():
                for item in fld.values():
                    yield OrderedDict(info + [
                        (
                            str(elem.name()),
                            None if elem.isNull() else elem.getValue()
                        )
                        for elem in item.elements()
                    ])
            else:
                yield OrderedDict(info + [
                    ('value', None if fld.isNull() else fld.getValue()),
                ])


def elemValue(element):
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


def checkFailures(session):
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


def processGenericMessage(eventType, message):
    """Prints error information if the 'message' is a failure message."""

    messageType = message.messageType()

    # When using a session identity, i.e.
    # 'SessionOptions.setSessionIdentityOptions(AuthOptions)', token
    # generation failure, authorization failure or revocation terminates the
    # session, in which case, applications only need to check session status
    # messages. Applications don't need to handle token or authorization messages
    if eventType == blpapi.Event.SESSION_STATUS:
        if (
                messageType == Names.SESSION_TERMINATED
                or messageType == Names.SESSION_STARTUP_FAILURE
        ):
            return "Session failed to start or terminated"
            printContactSupportMessage(message)
            # Session failed to start/terminated
            return True
    elif eventType == blpapi.Event.SERVICE_STATUS:
        if messageType == Names.SERVICE_OPEN_FAILURE:
            SERVICE_NAME = blpapi.Name("serviceName")
            serviceName = message.getElementAsString(SERVICE_NAME)
            return f"Failed to open {serviceName}"
            printContactSupportMessage(message)

    # Session OK
    return False


def processMiscEvents(msg):
    if msg.messageType() == blpapi.Names.SLOW_CONSUMER_WARNING:
        return (
            f"{blpapi.Names.SLOW_CONSUMER_WARNING} - The event queue is "
            + "beginning to approach its maximum capacity and "
            + "the application is not processing the data fast "
            + "enough. This could lead to ticks being dropped"
            + " (DataLoss).\n"
        )
        return True
    elif (
            msg.messageType() == blpapi.Names.SLOW_CONSUMER_WARNING_CLEARED
    ):
        return (
            f"{blpapi.Names.SLOW_CONSUMER_WARNING_CLEARED} - the event "
            + "queue has shrunk enough that there is no "
            + "longer any immediate danger of overflowing the "
            + "queue. If any precautionary actions were taken "
            + "when SlowConsumerWarning message was delivered, "
            + "it is now safe to continue as normal.\n"
        )
        return True
    elif msg.messageType() == blpapi.Names.DATA_LOSS:
        print(msg)
        topic = msg.correlationId().value()
        return (
            f"{blpapi.Names.DATA_LOSS} - The application is too slow to "
            + "process events and the event queue is overflowing. "
            + f"Data is lost for topic {topic}.\n"
        )
        return True
    
    return False

                    
                    
def printContactSupportMessage(msg):
    """Prints contact support message."""

    # Messages can have associated RequestIds which
    # identify operations (related to them) through the network.
    requestId = msg.getRequestId()
    if requestId is not None:
        print(f"When contacting support, please provide RequestId {requestId}")
