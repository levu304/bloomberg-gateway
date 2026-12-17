"""Test bootstrap: path setup, ENV, and a fake `blpapi` module.

Real `blpapi` is lockfile-installed (see `blpapi==3.26.11.1` in
`Bloomberg_API/pyproject.toml`); tests inject the fake below before any
app import and must never import the real package.
"""

import os
import sys
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any, ClassVar, Optional

ROOT = Path(__file__).resolve().parent.parent
for _name in ("Handle_BB_API", "Bloomberg_API"):
    _path = str(ROOT / _name)
    if _path not in sys.path:
        sys.path.insert(0, _path)

os.environ.setdefault("ENV", "test")


class FakeName:
    def __init__(self, value: str) -> None:
        self._value = value

    def __str__(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return self._value

    def __eq__(self, other: object) -> bool:
        return isinstance(other, FakeName) and self._value == other._value

    def __hash__(self) -> int:
        return hash(self._value)


class FakeCorrelationId:
    def __init__(self, value: Any = None) -> None:
        self._value = value

    def value(self) -> Any:
        return self._value


class FakeEvent:
    SESSION_STATUS: ClassVar[int] = 1
    SERVICE_STATUS: ClassVar[int] = 2
    PARTIAL_RESPONSE: ClassVar[int] = 3
    RESPONSE: ClassVar[int] = 4
    REQUEST_STATUS: ClassVar[int] = 5
    SUBSCRIPTION_DATA: ClassVar[int] = 6
    TIMEOUT: ClassVar[int] = 7

    def __init__(self, value: int = 4) -> None:
        self._value = value

    def eventType(self) -> int:
        return self._value

    def __iter__(self) -> Iterator[Any]:
        return iter(())


class FakeNames:
    DATA_LOSS: ClassVar[FakeName] = FakeName("DataLoss")
    REQUEST_FAILURE: ClassVar[FakeName] = FakeName("RequestFailure")
    SERVICE_OPEN_FAILURE: ClassVar[FakeName] = FakeName("ServiceOpenFailure")
    SESSION_STARTUP_FAILURE: ClassVar[FakeName] = FakeName("SessionStartupFailure")
    SESSION_TERMINATED: ClassVar[FakeName] = FakeName("SessionTerminated")
    SLOW_CONSUMER_WARNING: ClassVar[FakeName] = FakeName("SlowConsumerWarning")
    SLOW_CONSUMER_WARNING_CLEARED: ClassVar[FakeName] = FakeName("SlowConsumerWarningCleared")


class FakeSessionOptions:
    def __init__(self) -> None:
        self.host: Optional[str] = None
        self.mode: Optional[int] = None

    def setServerHost(self, host: str) -> None:
        self.host = host

    def setClientMode(self, mode: int) -> None:
        self.mode = mode

    def setServerPort(self, port: int) -> None:
        pass


class FakeSubscriptionList:
    def __init__(self) -> None:
        self.items: list[tuple[str, Any, Any]] = []

    def add(self, topic: str, fields: Any = None, *, correlationId: Any = None) -> None:
        self.items.append((topic, fields, correlationId))


class FakeMessage:
    def messageType(self) -> FakeName:
        return FakeName("")

    def toPy(self) -> dict[str, Any]:
        return {}

    def __getitem__(self, key: str) -> Any:
        return {}


class FakeSession:
    def __init__(self, options: Any = None, handler: Any = None) -> None:
        self.options = options
        self.handler = handler

    def start(self) -> bool:
        return False

    def startAsync(self) -> bool:
        return False

    def stop(self) -> bool:
        return True

    def openService(self, serviceName: str) -> bool:
        return False

    def getService(self, serviceName: str) -> Any:
        return None


class FakeElement:
    def hasElement(self, name: str) -> bool:
        return False

    def getElement(self, name: str) -> "FakeElement":
        return FakeElement()

    def getValue(self) -> Any:
        return None

    def isNull(self) -> bool:
        return True


class FakeRequest:
    def set(self, name: str, value: Any) -> None:
        pass

    def append(self, name: str, value: Any) -> None:
        pass

    def getElement(self, name: str) -> FakeElement:
        return FakeElement()


class FakeService:
    def createRequest(self, requestType: str) -> FakeRequest:
        return FakeRequest()


def _install_fake_blpapi() -> None:
    mod = types.ModuleType("blpapi")
    for attr_name, attr_value in {
        "Session": FakeSession,
        "SessionOptions": FakeSessionOptions,
        "Event": FakeEvent,
        "Name": FakeName,
        "Names": FakeNames,
        "CorrelationId": FakeCorrelationId,
        "SubscriptionList": FakeSubscriptionList,
        "Message": FakeMessage,
        "Element": FakeElement,
        "Request": FakeRequest,
        "Service": FakeService,
    }.items():
        setattr(mod, attr_name, attr_value)

    message_mod = types.ModuleType("blpapi.message")
    setattr(message_mod, "Message", FakeMessage)
    name_mod = types.ModuleType("blpapi.name")
    setattr(name_mod, "Name", FakeName)
    setattr(mod, "message", message_mod)
    setattr(mod, "name", name_mod)

    sys.modules["blpapi"] = mod
    sys.modules["blpapi.message"] = message_mod
    sys.modules["blpapi.name"] = name_mod


_install_fake_blpapi()
