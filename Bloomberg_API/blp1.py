import asyncio
import logging
import os
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any, NoReturn, Optional, Protocol, Union, cast

import blpapi
import pandas as pd
import utils
from async_handler import process_intra
from dotenv import dotenv_values
from overrides import proc_elms, proc_ovrds
from process import checkFailures, elemValue, process_ref, processMiscEvents, rec_events

config = {**dotenv_values(".env.development"), **os.environ}

blpHost = "localhost"

if utils.resolve_env(config) == "production":
    blpHost = "host.docker.internal"

logger = logging.getLogger(__name__)


class NativeSessionLimiter(Protocol):
    """Admission surface ``get_intraday_data`` needs from a session limiter.

    ``asyncio.Semaphore`` satisfies the acquire/release side; the shared
    MCP limiter (``mcp_tools.NativeSessionLimiter``) additionally
    quarantines unconfirmed-stop permits via ``quarantine``.
    """

    async def acquire(self) -> Any:
        """Wait for one permit."""
        ...

    def release(self) -> Any:
        """Return one permit to circulation."""
        ...


def _settle_permit(limiter: NativeSessionLimiter, stop_confirmed: Optional[bool]) -> None:
    """Settle one acquired permit once from its recorded cleanup outcome.

    Only an explicit ``False`` (unconfirmed stop) quarantines; ``True``
    and ``None`` (no native session ran, e.g. admission-time failure
    inside the callee) release. Limiters without ``quarantine`` (plain
    per-call semaphores) always release, preserving Flask policy.
    """
    if stop_confirmed is False:
        quarantine = getattr(limiter, "quarantine", None)
        if callable(quarantine):
            quarantine()
            return
    limiter.release()


class BloombergApi(object):
    def __init__(self) -> None:
        self.session: blpapi.Session = cast(blpapi.Session, None)
        self.sessionOptions: blpapi.SessionOptions = cast(blpapi.SessionOptions, None)
        self._started = False
        self._invalidated = False
        self._stopped = False
        self._closed = False
        self._close_ok = True
        self._refresh_stop_unconfirmed = False
        self._abort_stop_unconfirmed = False
        self._create_session()

    def _create_session(self) -> None:
        options = blpapi.SessionOptions()
        options.setServerHost(blpHost)
        options.setClientMode(2)
        self.sessionOptions = options
        self.session = blpapi.Session(options)
        self._started = False
        self._invalidated = False
        self._stopped = False
        self._refresh_stop_unconfirmed = False
        self._abort_stop_unconfirmed = False

    @property
    def invalidated(self) -> bool:
        return bool(getattr(self, "_invalidated", False))

    def _mark_invalidated(self) -> None:
        self._invalidated = True

    def _open_service(self, service: str) -> bool:
        """Open a service; a false return or raise invalidates this session."""
        try:
            opened = self.session.openService(service)
        except Exception:
            self._mark_invalidated()
            raise
        if not opened:
            self._mark_invalidated()
        return bool(opened)

    def _stop_session(self, cause: str) -> bool:
        session = getattr(self, "session", None)
        if session is None or getattr(self, "_stopped", True):
            self._started = False
            return True
        try:
            stopped = session.stop()
        except Exception:
            logger.exception("Failed to stop Bloomberg session on %s", cause)
            self._started = False
            return False
        if not stopped:
            logger.error(
                "Failed to stop Bloomberg session on %s: stop() returned %r", cause, stopped
            )
            self._started = False
            return False
        self._stopped = True
        self._started = False
        return True

    def _invalidate_and_stop(self, cause: str) -> bool:
        """Mark reuse unsafe and stop; log stop failure, never raise."""
        self._mark_invalidated()
        if not self._stop_session(cause):
            # Retain until lease release: later cleanup confirming stop
            # must not clear this outcome for a pooled wrapper. Standalone
            # start() still retries stop before creating a replacement.
            self._abort_stop_unconfirmed = True
            return False
        return True

    def close(self) -> bool:
        """Stop session once. Return True when stop is confirmed or no session."""
        if getattr(self, "_closed", False):
            return bool(getattr(self, "_close_ok", True))
        self._closed = True
        if getattr(self, "session", None) is None:
            self._close_ok = True
            return True
        ok = self._stop_session("close")
        self._close_ok = ok
        if not ok:
            self._mark_invalidated()
        return ok

    def __del__(self) -> None:
        """Guarded finalizer for legacy callers; pooled use never relies on it."""
        try:
            self.close()
        except Exception:
            pass

    def __enter__(self) -> "BloombergApi":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def start(self) -> None:
        """Start session, creating a fresh native session after invalidation/stop."""
        if getattr(self, "_started", False) and not self.invalidated:
            return
        if getattr(self, "_closed", False):
            raise ConnectionError("Bloomberg session is closed")
        if (
            getattr(self, "session", None) is None
            or self.invalidated
            or getattr(self, "_stopped", False)
        ):
            if getattr(self, "session", None) is not None and not getattr(self, "_stopped", True):
                if not self._stop_session("session refresh"):
                    # Retain until lease release: later cleanup confirming stop
                    # must not clear this outcome for a pooled wrapper.
                    self._refresh_stop_unconfirmed = True
                    raise ConnectionError("Bloomberg session stop could not be confirmed")
            self._create_session()
        session = self.session
        assert session is not None
        if not self._started:
            try:
                started = session.start()
                self._started = bool(started)
            except Exception as e:
                self._started = False
                self._mark_invalidated()
                logger.exception("Exception when starting Bloomberg session")
                raise ConnectionError("Failed to start Bloomberg session") from e
            if not self._started:
                # Safely attempt to read diagnostic event(s) without assuming availability
                try:
                    it = self.session.tryNextEvent()
                    msg: Any = None
                    try:
                        msg = next(iter(cast(blpapi.Event, it)))
                    except StopIteration:
                        msg = "<no diagnostic message>"
                    logger.info(f"Failed to connect to Bloomberg:\n{msg}")
                except Exception:
                    logger.info("Failed to connect to Bloomberg and no diagnostic events available")
                self._mark_invalidated()
                raise ConnectionError("Failed to start Bloomberg session")
            logger.debug(f"Started {self!r}")

    def _consume_bounded_events(
        self, consume_response_event: Callable[[Any], int], request_label: str
    ) -> None:
        """Consume events until terminal RESPONSE, bounding every non-terminal stream.

        `consume_response_event` parses one PARTIAL_RESPONSE/RESPONSE event and
        returns how many results it yielded; only a result-yielding partial
        resets the non-progress counter. Abnormal termination stops the
        session (guarded) and raises ConnectionError with the distinct cause.
        """
        timeout_counts = 0
        non_progress_counts = 0

        def _abort(cause: str) -> NoReturn:
            # Stop discards abandoned events; failure must not mask abort error.
            self._invalidate_and_stop(f"{cause} abort")
            raise ConnectionError(f"{request_label} aborted: {cause}")

        while True:
            ev = self.session.nextEvent(timeout=500)
            event_type = ev.eventType()

            if event_type == blpapi.Event.TIMEOUT:
                timeout_counts += 1
                if timeout_counts > 20:
                    _abort("timed out waiting for Bloomberg response")
                continue

            if event_type == blpapi.Event.REQUEST_STATUS:
                failure: Any = None
                for msg in ev:
                    if msg.messageType() == blpapi.Names.REQUEST_FAILURE:
                        failure = msg
                        break
                if failure is not None:
                    try:
                        detail = failure.toPy()
                    except Exception:
                        detail = "<unprintable REQUEST_FAILURE message>"
                    logger.error("%s failure: %r", request_label, detail)
                    _abort("REQUEST_FAILURE from Bloomberg")
                non_progress_counts += 1
                if non_progress_counts > 20:
                    _abort("stalled without progress waiting for Bloomberg response")
            elif event_type in (blpapi.Event.PARTIAL_RESPONSE, blpapi.Event.RESPONSE):
                parsed = consume_response_event(ev)
                if event_type == blpapi.Event.PARTIAL_RESPONSE:
                    if parsed > 0:
                        non_progress_counts = 0
                    else:
                        non_progress_counts += 1
                        if non_progress_counts > 20:
                            _abort("stalled without progress waiting for Bloomberg response")
            else:
                for msg in ev:
                    if msg.messageType() in (
                        blpapi.Names.SESSION_TERMINATED,
                        blpapi.Names.SESSION_STARTUP_FAILURE,
                    ):
                        _abort(f"{msg.messageType()} from Bloomberg")
                non_progress_counts += 1
                if non_progress_counts > 20:
                    _abort("stalled without progress waiting for Bloomberg response")

            if event_type == blpapi.Event.RESPONSE:
                break

    def field_search(self, search_spec: Optional[str]) -> list[dict[str, Any]]:
        """ "
        Bloomberg field search tool
        Args:
            search_spec: search keyword
        """
        rows: list[dict[str, Any]] = []
        if self._open_service("//blp/apiflds"):
            apifldsService = self.session.getService("//blp/apiflds")

            request = apifldsService.createRequest("FieldSearchRequest")

            request.set(blpapi.Name("searchSpec"), search_spec)
            _exclude = request.getElement(blpapi.Name("include"))
            # _exclude.setElement('productType','Equity')
            # _exclude.setElement("fieldType", "Static")

            request.set(blpapi.Name("returnFieldDocumentation"), False)

            try:
                self.session.sendRequest(request)

                done = False
                timeout_counts = 0
                non_progress_counts = 0

                def _raise_aborted() -> NoReturn:
                    # Stop discards abandoned events; failure must not mask the
                    # abort error. All abort causes keep this existing message.
                    self._invalidate_and_stop("field search abort")
                    raise ConnectionError("Field search timed out waiting for Bloomberg response")

                while not done:
                    event = self.session.nextEvent(timeout=500)
                    eventType = event.eventType()

                    if eventType == blpapi.Event.TIMEOUT:
                        timeout_counts += 1
                        if timeout_counts > 20:
                            _raise_aborted()
                        continue

                    if eventType == blpapi.Event.REQUEST_STATUS:
                        request_failed = False
                        for msg in event:
                            if msg.messageType() == blpapi.Names.REQUEST_FAILURE:
                                # Request has failed, exit
                                print(msg)

                                done = True
                                request_failed = True
                                self._mark_invalidated()
                                break
                        if not request_failed:
                            non_progress_counts += 1
                            if non_progress_counts > 20:
                                _raise_aborted()

                    elif (
                        eventType == blpapi.Event.PARTIAL_RESPONSE
                        or eventType == blpapi.Event.RESPONSE
                    ):
                        rows_before = len(rows)
                        for msg in event:
                            fields = msg["fieldData"]
                            for field in fields:
                                fieldId = field["id"]
                                if "fieldInfo" in field:
                                    fieldInfo = field["fieldInfo"]
                                    # fieldMnemonic = fieldInfo["mnemonic"]
                                    # fieldDesc = fieldInfo["description"]

                                    cat_objs = fieldInfo["categoryName"]
                                    categs = []
                                    for categ in cat_objs:
                                        categs.append(categ)

                                    row = {
                                        "fieldId": fieldId,
                                        "mnemonic": fieldInfo["mnemonic"],
                                        "description": fieldInfo["description"],
                                        "categoryName": categs,
                                    }
                                    rows.append(row)
                                else:
                                    errorMsg = field["fieldError"]["message"]
                                    print(f" ERROR: {fieldId} - {errorMsg}")
                                    row = {"fieldId": fieldId, "errorMsg": errorMsg}
                                    rows.append(row)
                        if eventType == blpapi.Event.PARTIAL_RESPONSE:
                            # Only a partial that added rows (incl. field-error
                            # rows) resets; empty partials count as non-progress.
                            if len(rows) > rows_before:
                                non_progress_counts = 0
                            else:
                                non_progress_counts += 1
                                if non_progress_counts > 20:
                                    _raise_aborted()
                    else:
                        for msg in event:
                            if msg.messageType() in (
                                blpapi.Names.SESSION_TERMINATED,
                                blpapi.Names.SESSION_STARTUP_FAILURE,
                            ):
                                _raise_aborted()
                        non_progress_counts += 1
                        if non_progress_counts > 20:
                            _raise_aborted()
                    if eventType == blpapi.Event.RESPONSE:
                        done = True
            except BaseException:
                self._mark_invalidated()
                raise
        else:
            raise ConnectionError("Failed to open //blp/apiflds")
        return rows

    def field_info(self, field_ids: Union[str, list[str]]) -> Union[list[dict[str, Any]], str]:
        """Field documentation for field ids/mnemonics via ``//blp/apiflds``.

        Request element names verified against ``blpapi==3.26.11.1`` schema
        docs (see add-mcp-facade notes): repeated ``id`` appends plus
        ``returnFieldDocumentation=True``. Bounded consumption; a
        REQUEST_FAILURE returns rows collected so far (mirrors
        ``field_search``), a stall aborts via ``ConnectionError``.
        """
        if not field_ids:
            raise ValueError("Please provide field ids!")
        if isinstance(field_ids, str):
            field_ids = [field_ids]

        if not self._open_service("//blp/apiflds"):
            raise ConnectionError("Failed to open //blp/apiflds")

        rows: list[dict[str, Any]] = []

        def _consume_field_info_event(ev: Any) -> int:
            parsed = 0
            for msg in ev:
                if not msg.hasElement(blpapi.Name("fieldData")):
                    continue
                for field in msg.getElement(blpapi.Name("fieldData")):
                    fid = (
                        field.getElementAsString(blpapi.Name("id"))
                        if field.hasElement(blpapi.Name("id"))
                        else None
                    )
                    if field.hasElement(blpapi.Name("fieldInfo")):
                        info = field.getElement(blpapi.Name("fieldInfo"))

                        def _text(name: str) -> Optional[str]:
                            return (
                                info.getElementAsString(blpapi.Name(name))
                                if info.hasElement(blpapi.Name(name))
                                else None
                            )

                        category_name = blpapi.Name("categoryName")
                        categories = (
                            [c.getValueAsString() for c in info.getElement(category_name)]
                            if info.hasElement(category_name)
                            else []
                        )
                        rows.append(
                            {
                                "fieldId": fid,
                                "mnemonic": _text("mnemonic"),
                                "description": _text("description"),
                                "datatype": _text("datatype"),
                                "documentation": _text("documentation"),
                                "categoryName": categories,
                                "ftype": _text("ftype"),
                            }
                        )
                    else:
                        error_msg = (
                            field.getElement(blpapi.Name("fieldError")).getElementAsString(
                                blpapi.Name("message")
                            )
                            if field.hasElement(blpapi.Name("fieldError"))
                            else None
                        )
                        rows.append({"fieldId": fid, "errorMsg": error_msg})
                    parsed += 1
            return parsed

        try:
            svc = self.session.getService("//blp/apiflds")
            request = svc.createRequest("FieldInfoRequest")
            for field_id in field_ids:
                request.append(blpapi.Name("id"), field_id)
            request.set(blpapi.Name("returnFieldDocumentation"), True)
            self.session.sendRequest(request)
            self._consume_bounded_events(_consume_field_info_event, "Field info request")
        except ConnectionError as e:
            # _consume_bounded_events already invalidated+stopped the session.
            if "REQUEST_FAILURE" in str(e):
                return rows
            raise
        except Exception as e:
            self._mark_invalidated()
            logger.exception("Error while getting field info")
            raise ConnectionError("Failed to retrieve field info from Bloomberg") from e
        except BaseException:
            self._mark_invalidated()
            raise
        return rows

    def get_field_data(
        self, tickers: Union[str, list[str]], flds: Union[str, list[str]], **kwargs: Any
    ) -> Union[list[Any], str]:
        """
        Bloomberg reference data
        Args:
            tickers: tickers
            flds: fields to query
            **kwargs: Bloomberg overrides
        Returns:
            list
        """
        if not flds:
            raise ValueError("Please provide fields!")
        if not tickers:
            raise ValueError("Please provide tickers!")

        if isinstance(tickers, str):
            tickers = [tickers]
        if isinstance(flds, str):
            flds = [flds]

        if not self._open_service("//blp/refdata"):
            return "Failed to open //blp/refdata"

        svc = self.session.getService("//blp/refdata")

        req = svc.createRequest("ReferenceDataRequest")
        for ticker in tickers:
            req.append(blpapi.Name("securities"), ticker)

        for field in flds:
            req.append(blpapi.Name("fields"), field)

        ovrds = req.getElement(blpapi.Name("overrides"))
        for ovrd_fld, ovrd_val in proc_ovrds(**kwargs):
            ovrd = ovrds.appendElement()
            ovrd.setElement(blpapi.Name("fieldId"), ovrd_fld)
            ovrd.setElement(blpapi.Name("value"), ovrd_val)

        completed = False
        try:
            self.session.sendRequest(req)

            # Accumulate batches to avoid deprecated DataFrame.append in loops
            batch_size = 1000
            current_batch = []
            batch_frames = []

            for entry in rec_events(self.session, process_ref, self._mark_invalidated, **kwargs):
                current_batch.append(entry)
                if len(current_batch) >= batch_size:
                    batch_frames.append(pd.DataFrame(current_batch))
                    current_batch = []

            completed = not self.invalidated
            if current_batch:
                batch_frames.append(pd.DataFrame(current_batch))

            if not batch_frames:
                return []

            result = pd.concat(batch_frames, ignore_index=True)
            if result.empty:
                return []

            result = result.pivot(index="ticker", columns="field", values="value").reset_index()
            result.columns.name = None
            return result.to_dict("records")
        except Exception as e:
            if not completed:
                self._mark_invalidated()
            logger.exception("Error while getting field data")
            raise ConnectionError("Failed to retrieve field data from Bloomberg") from e
        except BaseException:
            if not completed:
                self._mark_invalidated()
            raise

    def get_bulk_data(
        self, tickers: Union[str, list[str]], flds: Union[str, list[str]], **kwargs: Any
    ) -> Union[list[Any], str]:
        """
        Bloomberg block data
        Args:
            tickers: ticker(s)
            flds: field
            **kwargs: other overrides for query
                df: True/ False
                    if False, return dataframe. Else return raw list
        Returns:
            list: block data
        """
        if not flds:
            raise ValueError("Please provide fields!")
        if not tickers:
            raise ValueError("Please provide tickers!")

        if isinstance(tickers, str):
            tickers = [tickers]
        if isinstance(flds, str):
            flds = [flds]

        if not self._open_service("//blp/refdata"):
            return "Failed to open //blp/refdata"

        svc = self.session.getService("//blp/refdata")

        req = svc.createRequest("ReferenceDataRequest")
        for ticker in tickers:
            req.append(blpapi.Name("securities"), ticker)

        for field in flds:
            req.append(blpapi.Name("fields"), field)

        ovrds = req.getElement(blpapi.Name("overrides"))
        for ovrd_fld, ovrd_val in proc_ovrds(**kwargs):
            ovrd = ovrds.appendElement()
            ovrd.setElement(blpapi.Name("fieldId"), ovrd_fld)
            ovrd.setElement(blpapi.Name("value"), ovrd_val)

        completed = False
        try:
            self.session.sendRequest(req)
            res = list(rec_events(self.session, process_ref, self._mark_invalidated, **kwargs))
            completed = not self.invalidated
            return res
        except Exception as e:
            if not completed:
                self._mark_invalidated()
            logger.exception("Error while getting bulk data")
            raise ConnectionError("Failed to retrieve bulk data from Bloomberg") from e
        except BaseException:
            if not completed:
                self._mark_invalidated()
            raise

    def get_historical_data(
        self,
        tickers: Union[str, list[str]],
        fields: Union[str, list[str]],
        start_date: Optional[str],
        end_date: Optional[str],
        **kwargs: Any,
    ) -> Any:
        """
        Bloomberg historical data
        Args:
            tickers: ticker(s)
            fields: field(s)
            start_date: start date. {string} format "yyyymmdd"
            end_date: end date. {string} format "yyyymmdd"
            **kwargs: overrides
                adjust: `all`, `dvd`, `normal`, `abn` (=abnormal), `split`, `-` or None
                    exact match of above words will adjust for corresponding events
                    Case 0: `-` no adjustment for dividend or split
                    Case 1: `dvd` or `normal|abn` will adjust for all dividends except splits
                    Case 2: `split` will adjust for splits and ignore all dividends
                    Case 3: `all` == `dvd|split` == adjust for all
                    Case 4: None == Bloomberg default OR use kwargs
                df: True/ False
                    if False, return dataframe. Else return raw list
        Returns:
            pd.DataFrame or list
        """
        if not fields:
            raise ValueError("Please provide fields!")
        if not tickers:
            raise ValueError("Please provide tickers!")

        end_date = utils.fmt_dt(end_date, fmt="%Y%m%d")
        start_date = utils.fmt_dt(start_date, fmt="%Y%m%d")

        if not self._open_service("//blp/refdata"):
            return "Failed to open //blp/refdata"

        refDataService = self.session.getService("//blp/refdata")
        request = refDataService.createRequest("HistoricalDataRequest")

        if isinstance(tickers, str):
            tickers = [tickers]
        ticker: Optional[str]
        for ticker in tickers:
            request.append(blpapi.Name("securities"), ticker)
        if isinstance(fields, str):
            fields = [fields]
        for fld in fields:
            request.append(blpapi.Name("fields"), fld)

        adjust = kwargs.pop("adjust", "all")
        df = kwargs.pop("df", False)
        if isinstance(adjust, str) and adjust:
            if adjust == "all":
                kwargs["CshAdjNormal"] = True
                kwargs["CshAdjAbnormal"] = True
                kwargs["CapChg"] = True
            else:
                kwargs["CshAdjNormal"] = "normal" in adjust or "dvd" in adjust
                kwargs["CshAdjAbnormal"] = "abn" in adjust or "dvd" in adjust
                kwargs["CapChg"] = "split" in adjust

        request.set(blpapi.Name("startDate"), start_date)
        request.set(blpapi.Name("endDate"), end_date)

        for elem_name, elem_val in proc_elms(**kwargs):
            request.set(blpapi.Name(elem_name), elem_val)

        try:
            # Send the request
            self.session.sendRequest(request)

            items = []

            def _consume_historical_event(ev: Any) -> int:
                parsed = 0
                for msg in ev:
                    if not msg.hasElement(blpapi.Name("securityData")):
                        continue
                    security = msg.getElement(blpapi.Name("securityData"))
                    ticker = (
                        security.getElementAsString(blpapi.Name("security"))
                        if security.hasElement(blpapi.Name("security"))
                        else None
                    )
                    if not security.hasElement(blpapi.Name("fieldData")):
                        continue
                    data_fields = security.getElement(blpapi.Name("fieldData"))

                    for f in data_fields:
                        date_str = (
                            f.getElement(blpapi.Name("date")).getValueAsString()
                            if f.hasElement(blpapi.Name("date"))
                            else None
                        )
                        row: dict[str, Any] = {"ticker": ticker, "date": date_str}
                        for field in fields:
                            if f.hasElement(blpapi.Name(field)):
                                try:
                                    row[field] = f.getElement(blpapi.Name(field)).getValueAsString()
                                except Exception:
                                    # Fall back to generic string of value
                                    row[field] = str(f.getElement(blpapi.Name(field)).getValue())
                        items.append(row)
                        parsed += 1
                return parsed

            # Process received events
            self._consume_bounded_events(_consume_historical_event, "Historical data request")
        except Exception as e:
            self._mark_invalidated()
            logger.exception("Error while getting historical data")
            raise ConnectionError("Failed to retrieve historical data from Bloomberg") from e
        except BaseException:
            self._mark_invalidated()
            raise

        if df:
            res: Any = pd.DataFrame(items)
            if res.empty or any(fld not in res for fld in ["ticker", "field"]):
                return pd.DataFrame()
            return (
                res.set_index(["ticker", "date"])
                .unstack(level=0)
                .rename_axis(index=None, columns=[None, None])
                .swaplevel(0, 1, axis=1)
                .reindex(columns=utils.flatten(tickers), level=0)
                .reindex(columns=utils.flatten(fields), level=1)
            )
        return items

    async def get_intraday_data(
        self,
        data_type: str,
        tickers: Any,
        eventTypes: Union[str, list[str]],
        session_limiter: Optional[NativeSessionLimiter] = None,
        stop_executor: Optional[ThreadPoolExecutor] = None,
        **kwargs: Any,
    ) -> list[Any]:
        """
        Bloomberg historical intraday tick / bar data
        Args:
            data_type: 'tick' or 'bar'
            tickers: ticker(s) name
            eventTypes: str or list, one or combinations of
                bar: [TRADE, BID, ASK, BID_BEST, ASK_BEST, BEST_BID, BEST_ASK]
                tick: [
            TRADE, AT_TRADE, BID, ASK, MID_PRICE,
            BID_BEST, ASK_BEST, BEST_BID, BEST_ASK,
        ]
        kwargs:
            start_datetime: {string} format "yyyy-mm-ddThh:mm:ss"
            end_date: {string} format "yyyy-mm-ddThh:mm:ss". If omitted, the request
            will default to current time
            interval: {int: 1 to 1440}: Sets the length of each time bar in the response in minutes.
            If omitted, the request will default to 1 minute
        """
        if not tickers:
            raise ValueError("Please provide ticker(s)!")

        if isinstance(tickers, str):
            tickers = [tickers]
        if isinstance(eventTypes, str):
            eventTypes = [eventTypes]
        # Bound live native sessions. An injected limiter is shared across
        # calls (the MCP server passes one two-permit limiter); without one
        # each call keeps its own two-permit bound (Flask routes, script.py).
        limiter = session_limiter if session_limiter is not None else asyncio.Semaphore(2)

        async def _bounded(ticker: str, event_type: Union[str, list[str]]) -> list[dict[str, Any]]:
            # Awaited acquire (not `async with`) so the explicit cleanup
            # outcome can decide the permit exactly once: release on
            # confirmed stop, quarantine on unconfirmed stop.
            # process_intra stops the native session before returning or
            # raising, and records confirmation in this worker-owned dict
            # before any outcome escapes, so settlement never depends on
            # exception attributes surviving cancellation (Python 3.10
            # drops them across task boundaries). Plain semaphores (the
            # per-call Flask bound) have no quarantine hook and always
            # release. Admission failure (all permits quarantined) raises
            # ConnectionError before any session is created; cancellation
            # while queued spends no permit.
            await limiter.acquire()
            stop_outcome: dict[str, bool] = {}
            prices: list[dict[str, Any]]
            # Only forward a real executor: an explicit ``None`` would
            # leak into ``**kwargs`` for callers (Flask, tests) that
            # forward the intraday kwargs verbatim.
            stop_kwargs: dict[str, Any] = (
                {} if stop_executor is None else {"stop_executor": stop_executor}
            )
            try:
                prices, stop_confirmed = await process_intra(
                    self.sessionOptions,
                    data_type,
                    ticker,
                    event_type,
                    stop_outcome=stop_outcome,
                    **stop_kwargs,
                    **kwargs,
                )
            except BaseException:
                _settle_permit(limiter, stop_outcome.get("stop_confirmed"))
                raise
            _settle_permit(limiter, stop_outcome.get("stop_confirmed", stop_confirmed))
            return prices

        if data_type == "tick":
            tasks = [_bounded(ticker, eventTypes) for ticker in tickers]
        else:
            tasks = [_bounded(ticker, eventType) for ticker in tickers for eventType in eventTypes]
        prices = await asyncio.gather(*tasks, return_exceptions=True)
        # PR #86 (17.2): a cancelled worker propagates before flattening.
        # Cancellation is not an ordinary upstream failure: never return
        # sibling rows. Cleanup and permit settlement already ran inside
        # each _bounded worker (worker-owned stop_outcome) before gather
        # settled, so raising here loses no settlement.
        for result in prices:
            if isinstance(result, asyncio.CancelledError):
                raise result
        # Log and filter out exceptions, keep successful lists
        safe_results: list[Any] = []
        first_failure: Optional[Exception] = None
        for result in prices:
            if isinstance(result, Exception):
                if first_failure is None:
                    first_failure = result
                logger.exception("Error during intraday data fetch (async)", exc_info=result)
                continue
            safe_results.append(result)
        if prices and not safe_results and first_failure is not None:
            raise ConnectionError(str(first_failure)) from first_failure
        return safe_results

    def get_market_data(
        self,
        tickers: Union[str, list[str]],
        flds: Optional[Union[str, list[str]]] = None,
        info: Optional[Union[str, list[str], Iterable[str], set[str]]] = None,
        maxEvents: int = 0,
    ) -> Iterator[dict[str, Any]]:
        from itertools import product

        if isinstance(tickers, str):
            tickers = [tickers]

        if not flds:
            raise ValueError("Please provide field(s)")

        else:
            if isinstance(flds, str):
                flds = [flds]
            s_flds = [fld.upper() for fld in flds]

        if isinstance(info, str):
            info = [info]
        if isinstance(info, Iterable):
            info = [key.upper() for key in info]
        if info is None:
            info = {
                "LAST_PRICE",
                "BID",
                "ASK",
                "LAST_PRICE_TIME_TODAY_REALTIME",
                "LAST_BID_TIME_TODAY_REALTIME",
                "LAST_ASK_TIME_TODAY_REALTIME",
                "PRICE_LAST_TIME_RT",
            }

        if not self._open_service("//blp/mktdata"):
            checkFailures(self.session)
            return "Failed to openSerivce //blp/mktdata"  # type: ignore[return-value]  # generator early-exit

        subscriptions = blpapi.SubscriptionList()
        for ticker in tickers:
            topic = f"//blp/mktdata/{ticker}"
            cid = blpapi.CorrelationId(ticker)
            subscriptions.add(topic, s_flds, correlationId=cid)

        try:
            self.session.subscribe(subscriptions)

            eventCount = 0
            while True and (eventCount <= maxEvents if maxEvents else True):
                # Use a timeout to avoid blocking forever
                try:
                    event: Any = self.session.nextEvent(1000)
                except Exception:
                    logger.exception("Error while waiting for market data event")
                    break
                if event is None:
                    continue
                if event.eventType() != blpapi.Event.SUBSCRIPTION_DATA:
                    continue

                for msg, fld in product(event, flds):
                    try:
                        if processMiscEvents(msg):
                            return
                        if not msg.hasElement(blpapi.Name(fld)):
                            continue
                        if msg.getElement(blpapi.Name(fld)).isNull():
                            continue

                        cid = msg.correlationId()
                        yield {
                            **{
                                "TICKER": cid.value() if cid is not None else None,
                                "FIELD": fld,
                            },
                            **{
                                str(elem.name()): elemValue(elem)
                                for elem in msg.asElement().elements()
                                if (True if not info else str(elem.name()) in info)
                            },
                        }
                        if maxEvents:
                            eventCount += 1
                            if eventCount > maxEvents:
                                return
                    except Exception:
                        logger.exception("Error processing market data message; skipping")
                        continue
        finally:
            try:
                self.session.unsubscribe(subscriptions)
            except Exception:
                pass

    def get_bql_data(self, expression: Optional[str]) -> Union[dict[str, Any], str]:
        import json

        """
        Bloomberg historical intraday tick / bar data
        Args:
            expression: str
        """
        if not self._open_service("//blp/bqlsvc"):
            return "Failed to open //blp/bqlsvc"

        svc = self.session.getService("//blp/bqlsvc")

        request = svc.createRequest("sendQuery")
        request.set(blpapi.Name("expression"), expression)
        try:
            self.session.sendRequest(request)

            response: dict[str, Any] = {}
            last_result: Any = None

            def _consume_bql_event(event: Any) -> int:
                nonlocal last_result
                parsed = 0
                for msg in event:
                    resDict = json.loads(msg.toPy())
                    results = resDict.get("results", {})
                    for key, result in results.items():
                        column_name = key.replace("_", " ").title()
                        values = result.get("valuesColumn", {}).get("values", [])
                        response[column_name] = values
                        last_result = result
                        parsed += 1
                return parsed

            self._consume_bounded_events(_consume_bql_event, "BQL request")

            if last_result and "idColumn" in last_result:
                response["ID"] = last_result["idColumn"].get("values", [])
            return response
        except Exception as e:
            self._mark_invalidated()
            logger.exception("Error while executing BQL query")
            raise ConnectionError("Failed to execute BQL query") from e
        except BaseException:
            self._mark_invalidated()
            raise


class ApiBB(BloombergApi):
    def __init__(self) -> None:
        super().__init__()

    def _index_member_tickers(self, indices: Union[str, list[str]]) -> list[str]:
        """Fetch INDX_MEMBERS tickers; a failure string becomes ConnectionError."""
        if isinstance(indices, str):
            indices = [indices]
        self.start()
        tickers = super().get_bulk_data([index + " INDEX" for index in indices], ["INDX_MEMBERS"])
        if isinstance(tickers, str):
            raise ConnectionError(tickers)
        members: list[str] = []
        for row in tickers:
            value = row.get("Member Ticker and Exchange Code") if isinstance(row, dict) else None
            if not isinstance(value, str) or not value:
                raise ConnectionError("Failed to get index members: malformed INDX_MEMBERS rows")
            members.append(value + " Equity")
        if not members:
            raise ConnectionError("Failed to get index members: no INDX_MEMBERS rows")
        return members

    def getIndexMembers(self, indices: Union[str, list[str]]) -> list[Any]:
        return self._index_member_tickers(indices)

    def field_search(self, search_spec: Optional[str]) -> list[dict[str, Any]]:
        """ "
        Bloomberg field search tool
        Args:
            search_spec: search keyword
        """
        self.start()
        info = super().field_search(search_spec)
        return info

    def field_info(self, field_ids: Union[str, list[str]]) -> Union[list[dict[str, Any]], str]:
        self.start()
        return super().field_info(field_ids)

    def get_field_data(
        self, tickers: Union[str, list[str]], flds: Union[str, list[str]], **kwargs: Any
    ) -> Union[list[Any], str]:
        """
        Bloomberg reference data
        Args:
            tickers: tickers
            flds: fields to query
            **kwargs: Bloomberg overrides
        Returns:
            list
        """
        self.start()
        data = super().get_field_data(tickers, flds, **kwargs)
        return data

    def get_bulk_data(
        self, tickers: Union[str, list[str]], flds: Union[str, list[str]], **kwargs: Any
    ) -> Union[list[Any], str]:
        """
        Bloomberg block data
        Args:
            tickers: ticker(s)
            flds: field
            **kwargs: other overrides for query
                df: True/ False
                    if False, return dataframe. Else return raw list
        Returns:
            list: block data
        """
        self.start()
        data = super().get_bulk_data(tickers, flds, **kwargs)
        return data

    def get_historical_data(
        self,
        tickers: Union[str, list[str]],
        fields: Union[str, list[str]],
        start_date: Optional[str],
        end_date: Optional[str],
        **kwargs: Any,
    ) -> Any:
        """
        Bloomberg historical data
        Args:
            tickers: ticker(s)
            fields: field(s)
            start_date: start date. {string} format "yyyymmdd"
            end_date: end date. {string} format "yyyymmdd"
            **kwargs: overrides
                adjust: `all`, `dvd`, `normal`, `abn` (=abnormal), `split`, `-` or None
                    exact match of above words will adjust for corresponding events
                    Case 0: `-` no adjustment for dividend or split
                    Case 1: `dvd` or `normal|abn` will adjust for all dividends except splits
                    Case 2: `split` will adjust for splits and ignore all dividends
                    Case 3: `all` == `dvd|split` == adjust for all
                    Case 4: None == Bloomberg default OR use kwargs
        Returns:
            pd.DataFrame or list
        """
        self.start()
        data = super().get_historical_data(tickers, fields, start_date, end_date, **kwargs)
        return data

    async def get_tick_data(
        self,
        tickers: Union[str, list[str]],
        eventTypes: Union[str, list[str]],
        session_limiter: Optional[NativeSessionLimiter] = None,
        stop_executor: Optional[ThreadPoolExecutor] = None,
        **kwargs: Any,
    ) -> list[Any]:
        """
        Bloomberg historical intraday tick / bar data
        Args:
            tickers: ticker(s) name
            eventTypes: str or list, one or combinations of
                tick: [
            TRADE, AT_TRADE, BID, ASK, MID_PRICE,
            BID_BEST, ASK_BEST, BEST_BID, BEST_ASK,
        ]
        kwargs:
            start_datetime: {string} format "yyyy-mm-ddThh:mm:ss"
            end_datetime: {string} format "yyyy-mm-ddThh:mm:ss". If omitted, the request
            will default to current time
            duration: time period of data (in seconds). If omitted, the request will
            default to 60 seconds
        """
        stop_kw: dict[str, Any] = {} if stop_executor is None else {"stop_executor": stop_executor}
        data = await super().get_intraday_data(
            data_type="tick",
            tickers=tickers,
            eventTypes=eventTypes,
            session_limiter=session_limiter,
            **stop_kw,
            **kwargs,
        )
        res: list[Any] = []
        for sublist in data:
            res.extend(sublist)
        return res

    async def get_bar_data(
        self,
        tickers: Union[str, list[str]],
        eventTypes: Union[str, list[str]],
        session_limiter: Optional[NativeSessionLimiter] = None,
        stop_executor: Optional[ThreadPoolExecutor] = None,
        **kwargs: Any,
    ) -> list[Any]:
        """
        Bloomberg historical intraday tick / bar data
        Args:
            tickers: ticker(s) name
            eventTypes: str or list, one or combinations of
                bar: [TRADE, BID, ASK, BID_BEST, ASK_BEST, BEST_BID, BEST_ASK]
        kwargs:
            start_datetime: {string} format "yyyy-mm-ddThh:mm:ss"
            end_datetime: {string} format "yyyy-mm-ddThh:mm:ss". If omitted, the request
            will default to current time
            interval: {int: 1 to 1440}: Sets the length of each time bar in the response in minutes.
            If omitted, the request will default to 1 minute
            duration: time period of data (in days). If omitted, the request will
            default to 140 days
            tz: timezone. If omitted, 'Asia/Ho_Chi_Minh' will be used.

            adjust: `all`, `dvd`, `normal`, `abn` (=abnormal), `split`, `-` or None
                exact match of above words will adjust for corresponding events
                Case 0: `-` no adjustment for dividend or split
                Case 1: `dvd` or `normal|abn` will adjust for all dividends except splits
                Case 2: `split` will adjust for splits and ignore all dividends
                Case 3: `all` == `dvd|split` == adjust for all
                Case 4: None == Bloomberg default OR use kwargs
        """
        stop_kw: dict[str, Any] = {} if stop_executor is None else {"stop_executor": stop_executor}
        data = await super().get_intraday_data(
            data_type="bar",
            tickers=tickers,
            eventTypes=eventTypes,
            session_limiter=session_limiter,
            **stop_kw,
            **kwargs,
        )
        res: list[Any] = []
        for sublist in data:
            res.extend(sublist)
        return res

    def get_historical_data_by_index(
        self,
        indices: Union[str, list[str]],
        fields: Union[str, list[str]],
        start_date: Optional[str],
        end_date: Optional[str],
        **kwargs: Any,
    ) -> Any:
        """
        Bloomberg historical data for all index(s) tickers
        Args:
            indices: index(s)
            fields: field(s)
            start_date: start date. {string} format "yyyymmdd"
            end_date: end date. {string} format "yyyymmdd"
            **kwargs: overrides
                adjust: `all`, `dvd`, `normal`, `abn` (=abnormal), `split`, `-` or None
                    exact match of above words will adjust for corresponding events
                    Case 0: `-` no adjustment for dividend or split
                    Case 1: `dvd` or `normal|abn` will adjust for all dividends except splits
                    Case 2: `split` will adjust for splits and ignore all dividends
                    Case 3: `all` == `dvd|split` == adjust for all
                    Case 4: None == Bloomberg default OR use kwargs
        Returns:
            pd.DataFrame or list
        """
        if not indices:
            raise ValueError("Please provide index(es)!")

        members_list = self._index_member_tickers(indices)
        self.start()
        data = super().get_historical_data(members_list, fields, start_date, end_date, **kwargs)
        return data

    def get_field_data_by_index(
        self, indices: Union[str, list[str]], flds: Union[str, list[str]], **kwargs: Any
    ) -> Any:
        if not indices:
            raise ValueError("Please provide index(es)!")

        members_list = self._index_member_tickers(indices)
        self.start()
        data = super().get_field_data(members_list, flds, **kwargs)
        return data

    def get_bulk_data_by_index(
        self, indices: Union[str, list[str]], flds: Union[str, list[str]], **kwargs: Any
    ) -> Any:
        if not indices:
            raise ValueError("Please provide index(es)!")

        members_list = self._index_member_tickers(indices)
        self.start()
        data = super().get_bulk_data(members_list, flds, **kwargs)
        return data

    async def get_tick_data_by_index(
        self,
        indices: Union[str, list[str]],
        eventTypes: Union[str, list[str]],
        session_limiter: Optional[NativeSessionLimiter] = None,
        stop_executor: Optional[ThreadPoolExecutor] = None,
        **kwargs: Any,
    ) -> list[Any]:
        if not indices:
            raise ValueError("Please provide index(es)!")

        members_list = self.getIndexMembers(indices)
        stop_kw: dict[str, Any] = {} if stop_executor is None else {"stop_executor": stop_executor}
        data = await super().get_intraday_data(
            data_type="tick",
            tickers=members_list,
            eventTypes=eventTypes,
            session_limiter=session_limiter,
            **stop_kw,
            **kwargs,
        )
        res: list[Any] = []
        for sublist in data:
            res.extend(sublist)
        return res

    async def get_bar_data_by_index(
        self,
        indices: Union[str, list[str]],
        eventTypes: Union[str, list[str]],
        session_limiter: Optional[NativeSessionLimiter] = None,
        stop_executor: Optional[ThreadPoolExecutor] = None,
        **kwargs: Any,
    ) -> list[Any]:
        if not indices:
            raise ValueError("Please provide index(es)!")

        members_list = self.getIndexMembers(indices)
        stop_kw: dict[str, Any] = {} if stop_executor is None else {"stop_executor": stop_executor}
        data = await super().get_intraday_data(
            data_type="bar",
            tickers=members_list,
            eventTypes=eventTypes,
            session_limiter=session_limiter,
            **stop_kw,
            **kwargs,
        )
        res: list[Any] = []
        for sublist in data:
            res.extend(sublist)
        return res

    def get_bql_data(self, expression: Optional[str]) -> Union[dict[str, Any], str]:
        self.start()
        data = super().get_bql_data(expression=expression)
        return data
