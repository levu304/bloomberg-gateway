import asyncio
import logging
import math
import time
from datetime import datetime, timedelta
from typing import Any, Optional, Union, cast

import blpapi
import nest_asyncio
from overrides import proc_elms
from pytz import timezone

nest_asyncio.apply()

logger = logging.getLogger(__name__)


class IntradayBarEventHandler(object):
    # CREATORS
    def __init__(
        self,
        ticker: str,
        eventType: Union[str, list[str]] = "TRADE",
        start_datetime: Optional[str] = None,
        end_datetime: Optional[str] = None,
        interval: int = 1,
        tz: str = "Asia/Ho_Chi_Minh",
        duration: int = 140,
        **kwargs: Any,
    ) -> None:
        self.ticker = ticker
        self.eventType = eventType
        self.interval = interval
        self.tz = tz
        self.duration = duration
        self.ticker_price: list[dict[str, Any]] = []
        self._process_time(start_datetime, end_datetime)
        self.kwargs = kwargs
        self.bEnd = False
        self.error: Optional[str] = None

    def _process_time(self, start: Optional[str], end: Optional[str]) -> None:
        # if no end_date_time and no start_date_time, set default start_date_time to now - interval
        if start is None and end is None:
            self.end_date_time = datetime.now(tz=timezone(self.tz))
            self.start_date_time = self.end_date_time - timedelta(seconds=self.duration)
        # if no end date time and start_date_time is not None,
        # set default end_date_time to start_date_time + interval
        elif end is None and start is not None:
            self.start_date_time = datetime.strptime(start, "%Y-%m-%dT%H:%M:%S").astimezone(
                timezone(self.tz)
            )
            self.end_date_time = self.start_date_time + timedelta(seconds=self.duration)
        # if no start_date_time and end_date_time is not None,
        # set default start_date_time to end_date_time - interval
        elif start is None and end is not None:
            self.end_date_time = datetime.strptime(end, "%Y-%m-%dT%H:%M:%S").astimezone(
                timezone(self.tz)
            )
            self.start_date_time = self.end_date_time - timedelta(seconds=self.duration)
        # if both start_date_time and end_date_time are not None
        else:
            self.end_date_time = datetime.strptime(cast(str, end), "%Y-%m-%dT%H:%M:%S").astimezone(
                timezone(self.tz)
            )
            self.start_date_time = datetime.strptime(
                cast(str, start), "%Y-%m-%dT%H:%M:%S"
            ).astimezone(timezone(self.tz))

    # MANIPULATORS

    def processEvent(self, event: blpapi.Event, session: blpapi.Session) -> None:
        event_type = event.eventType()

        if event_type == blpapi.Event.SESSION_STATUS:
            # print(f"Processing {self.ticker} SESSION_STATUS event")
            for message in event:
                if message.messageType() == blpapi.Name("SessionStarted"):
                    session.openServiceAsync("//blp/refdata", blpapi.CorrelationId(self.ticker))
                elif message.messageType() in (
                    blpapi.Name("SessionStartupFailure"),
                    blpapi.Name("SessionTerminated"),
                ):
                    self.error = str(message.messageType())
                    self.bEnd = True

        elif event_type == blpapi.Event.SERVICE_STATUS:
            # print(f"Processing {self.ticker} SERVICE_STATUS event")
            for message in event:
                if message.messageType() == blpapi.Name("ServiceOpenFailure"):
                    self.error = str(message.messageType())
                    self.bEnd = True
                elif message.correlationIds()[
                    0
                ].value() == self.ticker and message.messageType() == blpapi.Name("ServiceOpened"):
                    # Construct and issue a Request
                    service = session.getService("//blp/refdata")
                    request = service.createRequest("IntradayBarRequest")
                    request.set(blpapi.Name("security"), self.ticker)
                    request.set(blpapi.Name("eventType"), self.eventType)
                    request.set(blpapi.Name("interval"), self.interval)

                    adjust = self.kwargs.pop("adjust", "all")
                    if isinstance(adjust, str) and adjust:
                        if adjust == "all":
                            self.kwargs["CshAdjNormal"] = True
                            self.kwargs["CshAdjAbnormal"] = True
                            self.kwargs["CapChg"] = True
                        else:
                            self.kwargs["CshAdjNormal"] = "normal" in adjust or "dvd" in adjust
                            self.kwargs["CshAdjAbnormal"] = "abn" in adjust or "dvd" in adjust
                            self.kwargs["CapChg"] = "split" in adjust

                    for elem_name, elem_val in proc_elms(**self.kwargs):
                        request.set(blpapi.Name(elem_name), elem_val)

                    request.set(blpapi.Name("startDateTime"), self.start_date_time)
                    request.set(blpapi.Name("endDateTime"), self.end_date_time)

                    session.sendRequest(request)

                else:
                    print("Unexpected message")
                    print(message)

        # elif event_type == blpapi.Event.PARTIAL_RESPONSE:
        #     print ("Processing PARTIAL_RESPONSE event")
        #     self.handleTickEvent(event)

        elif event_type == blpapi.Event.RESPONSE:
            # print (f"Processing {self.ticker} RESPONSE event")
            for msg in event:
                msgDict = msg.toPy()

                if "responseError" in msgDict:
                    # PR #86 (17.1): native rejection is an upstream
                    # failure, not valid empty data. Record a generic
                    # rejection (raw payload stays server-side, never in
                    # client errors); process_intra maps handler.error
                    # to ConnectionError.
                    self.error = "Intraday request rejected"
                    continue

                data = msg["barData"]["barTickData"]

                for item in data:
                    dict_temp = {
                        "ticker": self.ticker,
                        "time": item["time"],
                        "open": item["open"],
                        "high": item["high"],
                        "low": item["low"],
                        "close": item["close"],
                        "numEvents": item["numEvents"],
                        "volume": item["volume"],
                    }
                    self.ticker_price.append(dict_temp)

            self.bEnd = True

        else:
            print("Unexpected Event Type", event_type)

    def get_price(self) -> list[dict[str, Any]]:
        return self.ticker_price


class IntradayTickEventHandler(object):
    # CREATORS
    def __init__(
        self,
        ticker: str,
        eventType: Union[str, list[str]] = "TRADE",
        start_datetime: Optional[Any] = None,
        end_datetime: Optional[Any] = None,
        duration: int = 60,
        tz: str = "Asia/Ho_Chi_Minh",
    ) -> None:
        self.ticker = ticker
        self.eventType = eventType
        self.duration = duration
        self.tz = tz
        self.ticker_price: list[dict[str, Any]] = []
        self.bEnd = False
        self.error: Optional[str] = None
        self._process_time(start_datetime, end_datetime)

    def _process_time(self, start: Optional[Any], end: Optional[Any]) -> None:
        # PRE-RESOLVED (MCP) ENDPOINTS: already aware datetimes from
        # mcp_tools resolution pass through unchanged. Legacy callers pass
        # naive server-local strings and keep the pre-existing astimezone
        # behavior below (Flask /getTick unchanged).
        resolved_start = start if isinstance(start, datetime) and start.tzinfo is not None else None
        resolved_end = end if isinstance(end, datetime) and end.tzinfo is not None else None

        def located(value: Optional[Any], resolved: Optional[datetime]) -> datetime:
            if resolved is not None:
                return resolved
            return datetime.strptime(cast(str, value), "%Y-%m-%dT%H:%M:%S").astimezone(
                timezone(self.tz)
            )

        # if no end_date_time and no start_date_time, set default start_date_time to now - interval
        if start is None and end is None:
            self.end_date_time = datetime.now(tz=timezone(self.tz))
            self.start_date_time = self.end_date_time - timedelta(seconds=self.duration)
        # if no end date time and start_date_time is not None,
        # set default end_date_time to start_date_time + interval
        elif end is None and start is not None:
            self.start_date_time = located(start, resolved_start)
            self.end_date_time = self.start_date_time + timedelta(seconds=self.duration)
        # if no start_date_time and end_date_time is not None,
        # set default start_date_time to end_date_time - interval
        elif start is None and end is not None:
            self.end_date_time = located(end, resolved_end)
            self.start_date_time = self.end_date_time - timedelta(seconds=self.duration)
        # if both start_date_time and end_date_time are not None
        else:
            self.end_date_time = located(end, resolved_end)
            self.start_date_time = located(start, resolved_start)

    def processEvent(self, event: blpapi.Event, session: blpapi.Session) -> None:
        event_type = event.eventType()

        if event_type == blpapi.Event.SESSION_STATUS:
            # print(f"Processing {self.ticker} SESSION_STATUS event")
            for message in event:
                # print(message)
                if message.messageType() == blpapi.Name("SessionStarted"):
                    session.openServiceAsync("//blp/refdata", blpapi.CorrelationId(self.ticker))
                elif message.messageType() in (
                    blpapi.Name("SessionStartupFailure"),
                    blpapi.Name("SessionTerminated"),
                ):
                    self.error = str(message.messageType())
                    self.bEnd = True

        elif event_type == blpapi.Event.SERVICE_STATUS:
            # print(f"Processing {self.ticker} SERVICE_STATUS event")
            for message in event:
                # print(message)
                if message.messageType() == blpapi.Name("ServiceOpenFailure"):
                    self.error = str(message.messageType())
                    self.bEnd = True
                elif message.correlationIds()[
                    0
                ].value() == self.ticker and message.messageType() == blpapi.Name("ServiceOpened"):
                    # Construct and issue a Request
                    service = session.getService("//blp/refdata")
                    request = service.createRequest("IntradayTickRequest")
                    request.set(blpapi.Name("security"), self.ticker)
                    for typ in self.eventType:
                        request.append(blpapi.Name("eventTypes"), typ)

                    # print(self.start_date_time)
                    # print(self.end_date_time)
                    request.set(blpapi.Name("startDateTime"), self.start_date_time)
                    request.set(blpapi.Name("endDateTime"), self.end_date_time)

                    session.sendRequest(request)

                else:
                    print("Unexpected message")
                    print(message)

        # elif event_type == blpapi.Event.PARTIAL_RESPONSE:
        #     print ("Processing PARTIAL_RESPONSE event")
        #     self.handleTickEvent(event)

        elif event_type == blpapi.Event.RESPONSE:
            # print (f"Processing {self.ticker} RESPONSE event")
            for msg in event:
                # print(msg)
                msgDict = msg.toPy()

                if "responseError" in msgDict:
                    # PR #86 (17.1): see bar handler -- generic rejection
                    # via handler.error, raw payload never reaches clients.
                    self.error = "Intraday request rejected"
                    continue

                data = msg["tickData"]["tickData"]
                # print('id:',msg.correlationIds()[0].value())

                for item in data:
                    dict_temp = {
                        "ticker": self.ticker,
                        "time": item["time"],
                        "type": item.getElementAsString(blpapi.Name("type")),
                        "value": item["value"],
                        "size": item["size"],
                    }
                    self.ticker_price.append(dict_temp)

            # print(f"terminate process from {self.ticker} handler")
            self.bEnd = True

        else:
            print("Unexpected Event Type", event_type)

    def get_price(self) -> list[dict[str, Any]]:
        return self.ticker_price


async def process_intra(
    sessionOptions: blpapi.SessionOptions,
    data_type: str,
    ticker: str,
    eventType: Union[str, list[str]] = "TRADE",
    timeout: float = 60.0,
    **kwargs: Any,
) -> tuple[list[dict[str, Any]], bool]:
    """Fetch one intraday series on a transient native session.

    Returns ``(prices, stop_confirmed)``. Cleanup runs on every path and
    never replaces the fetch outcome: a stop that raises or returns false
    is logged and reported as ``stop_confirmed=False``, so admission
    control can quarantine capacity whose session may still be live until
    restart. Callers may pass ``stop_outcome={}`` to receive the same
    confirmation in worker-owned state: it is written before any raised
    outcome (including cancellation) escapes, so admission need not rely
    on exception attributes surviving task or gather boundaries (on
    Python 3.10 a cancelled task hands its awaiter a fresh
    ``CancelledError`` without custom attributes).

    Cleanup scope starts immediately after session construction: a
    ``startAsync()`` that returns false or raises still gets one stop
    attempt, and the startup failure stays the raised outcome. Blocking
    ``stop()`` runs off the event loop (verified thread-safe on
    installed blpapi: wrapper calls the native stop and joins the
    consumer thread from any thread) so a slow shutdown cannot stall
    unrelated requests on the event loop. Callers may pass
    ``stop_executor=`` to run the stop on a dedicated executor instead
    of the loop default; the MCP server does (PR #88), so saturated
    synchronous-tool workers cannot delay shutdown. Flask passes
    nothing and keeps the default-executor path. The cleanup task is
    shielded and awaited to completion even under repeated
    cancellation; the caller keeps its permit until the outcome is
    recorded.
    """
    stop_outcome = kwargs.pop("stop_outcome", None)
    stop_executor = kwargs.pop("stop_executor", None)
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be positive and finite")
    start_datetime = kwargs.pop("start_datetime", None)
    end_datetime = kwargs.pop("end_datetime", None)
    interval = kwargs.pop("interval", 1)
    duration = kwargs.pop("duration", 60)
    handler: Union[IntradayTickEventHandler, IntradayBarEventHandler]
    if data_type == "tick":
        # Forward tz for pre-resolved aware endpoints (MCP). Legacy string
        # endpoints keep the handler default with the pre-existing
        # server-local parse, so Flask /getTick behavior is unchanged.
        handler = IntradayTickEventHandler(
            ticker,
            eventType,
            start_datetime,
            end_datetime,
            duration,
            tz=kwargs.pop("tz", "Asia/Ho_Chi_Minh"),
        )
    else:
        handler = IntradayBarEventHandler(
            ticker, eventType, start_datetime, end_datetime, interval, duration=duration, **kwargs
        )
    session = blpapi.Session(sessionOptions, handler.processEvent)

    result: Optional[list[dict[str, Any]]] = None
    outcome: Optional[BaseException] = None
    try:
        # Start Session. False/exception here still enters cleanup below:
        # the constructed session may hold native resources.
        if not session.startAsync():
            raise ConnectionError("Failed to start async session.")
        deadline = time.monotonic() + timeout
        while not handler.bEnd:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Intraday {data_type} request timed out for {ticker}")
            await asyncio.sleep(0)
        if handler.error is not None:
            raise ConnectionError(f"{handler.error} for {ticker}")
        result = handler.get_price()
    except BaseException as exc:
        outcome = exc
        result = None

    async def _stop_once() -> bool:
        try:
            if stop_executor is None:
                stopped = await asyncio.to_thread(session.stop)
            else:
                loop = asyncio.get_running_loop()
                stopped = await loop.run_in_executor(stop_executor, session.stop)
        except Exception:
            logger.exception("Failed to stop intraday session for %s", ticker)
            return False
        if not stopped:
            logger.error(
                "Intraday session stop could not be confirmed for %s: stop() returned %r",
                ticker,
                stopped,
            )
        return bool(stopped)

    # Shield cleanup and keep awaiting the same task under repeated
    # cancellation: settling on cancellation alone would free capacity
    # while the native session may still be live.
    cleanup = asyncio.ensure_future(_stop_once())
    while not cleanup.done():
        try:
            await asyncio.shield(cleanup)
        except asyncio.CancelledError:
            if outcome is None:
                outcome = asyncio.CancelledError()
            continue
    stopped = cleanup.result()
    if isinstance(stop_outcome, dict):
        stop_outcome["stop_confirmed"] = bool(stopped)
    if outcome is not None:
        raise outcome
    return cast(list[dict[str, Any]], result), bool(stopped)
