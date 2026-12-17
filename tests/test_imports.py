import importlib
from typing import Any

import blpapi
import pytest


def test_app_imports_without_real_blpapi() -> None:
    import app as app_module

    rules = [r for r in app_module.app.url_map.iter_rules() if r.endpoint != "static"]
    assert len(rules) == 16


def test_app_imports_without_env_and_production_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    # WHY: issue #10 — fresh-clone import crashed with KeyError when ENV was unset.
    import app as app_module
    import blp1 as blp1_module

    monkeypatch.delenv("ENV", raising=False)
    importlib.reload(blp1_module)
    reloaded_app = importlib.reload(app_module)
    assert reloaded_app.env == "development"
    assert blp1_module.blpHost == "localhost"

    monkeypatch.setenv("ENV", "production")
    importlib.reload(blp1_module)
    reloaded_app = importlib.reload(app_module)
    assert reloaded_app.env == "production"
    assert blp1_module.blpHost == "host.docker.internal"

    # Restore development state for later tests sharing these modules.
    monkeypatch.setenv("ENV", "test")
    importlib.reload(blp1_module)
    importlib.reload(app_module)


def test_module_imports_start_no_bloomberg_sessions(monkeypatch: pytest.MonkeyPatch) -> None:
    import app as app_module
    import blp1 as blp1_module

    calls: list[Any] = []

    def counting_session(*args: Any, **kwargs: Any) -> Any:
        calls.append((args, kwargs))
        return object()

    monkeypatch.setattr(blpapi, "Session", counting_session)
    monkeypatch.delenv("BLOOMBERG_SYNC_POOL_SIZE", raising=False)
    monkeypatch.delenv("BLOOMBERG_SYNC_POOL_WAIT_SECONDS", raising=False)
    importlib.reload(blp1_module)
    reloaded_app = importlib.reload(app_module)
    assert calls == []
    assert reloaded_app.session_pool.slots_used == 0
    assert reloaded_app.session_pool.size == 2
    assert reloaded_app.session_pool.wait_seconds == 1.0

    monkeypatch.setenv("ENV", "test")
    importlib.reload(blp1_module)
    importlib.reload(app_module)
