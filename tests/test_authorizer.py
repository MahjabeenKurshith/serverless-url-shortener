import boto3
from conftest import API_KEY, API_KEY_PARAMETER


def event(key=None):
    headers = {} if key is None else {"x-api-key": key}
    return {"headers": headers}


def test_accepts_correct_key(authorizer_app, api_key):
    assert authorizer_app.handler(event(api_key), None) == {"isAuthorized": True}


def test_rejects_wrong_key(authorizer_app, api_key):
    assert authorizer_app.handler(event("wrong-" + "x" * 40), None) == {"isAuthorized": False}


def test_rejects_prefix_of_key(authorizer_app, api_key):
    assert authorizer_app.handler(event(api_key[:-1]), None) == {"isAuthorized": False}


def test_rejects_missing_or_empty_key(authorizer_app, api_key):
    assert authorizer_app.handler(event(), None) == {"isAuthorized": False}
    assert authorizer_app.handler(event(""), None) == {"isAuthorized": False}
    assert authorizer_app.handler({}, None) == {"isAuthorized": False}


def test_fails_closed_when_parameter_is_missing(authorizer_app):
    # No SSM parameter exists in this test.
    assert authorizer_app.handler(event(API_KEY), None) == {"isAuthorized": False}


def test_fails_closed_when_configured_key_is_weak(authorizer_app, aws):
    boto3.client("ssm").put_parameter(Name=API_KEY_PARAMETER, Value="short", Type="SecureString")
    assert authorizer_app.handler(event("short"), None) == {"isAuthorized": False}


def test_key_is_cached_then_refreshed(authorizer_app, api_key, monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(authorizer_app.time, "monotonic", lambda: clock["now"])
    assert authorizer_app.handler(event(api_key), None)["isAuthorized"]

    new_key = "rotated-" + "y" * 40
    boto3.client("ssm").put_parameter(
        Name=API_KEY_PARAMETER, Value=new_key, Type="SecureString", Overwrite=True
    )

    # Within the cache window the old key still works...
    assert authorizer_app.handler(event(api_key), None)["isAuthorized"]
    # ...and after it expires only the new key does.
    clock["now"] += authorizer_app.CACHE_SECONDS + 1
    assert not authorizer_app.handler(event(api_key), None)["isAuthorized"]
    assert authorizer_app.handler(event(new_key), None)["isAuthorized"]
