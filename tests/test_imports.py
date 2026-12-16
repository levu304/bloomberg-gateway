def test_app_imports_without_real_blpapi() -> None:
    import app as app_module

    rules = [r for r in app_module.app.url_map.iter_rules() if r.endpoint != "static"]
    assert len(rules) == 16
