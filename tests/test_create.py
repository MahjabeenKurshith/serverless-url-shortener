import json
import time


def event(body, domain="abc123.execute-api.us-east-1.amazonaws.com"):
    raw = body if isinstance(body, str) else json.dumps(body)
    return {"body": raw, "requestContext": {"domainName": domain}}


def seed_existing(table):
    table.put_item(
        Item={"code": "AAAAAAA", "long_url": "https://old.example", "expires_at": 9999999999, "clicks": 0}
    )


def test_creates_link(create_app, table):
    res = create_app.handler(event({"url": "https://example.com/a/b?c=1"}), None)
    assert res["statusCode"] == 201

    body = json.loads(res["body"])
    assert len(body["code"]) == 7
    assert body["short_url"].endswith(f"/{body['code']}")

    item = table.get_item(Key={"code": body["code"]})["Item"]
    assert item["long_url"] == "https://example.com/a/b?c=1"
    assert item["clicks"] == 0
    assert item["expires_at"] > time.time()


def test_custom_ttl(create_app, table):
    res = create_app.handler(event({"url": "https://example.com", "ttl_days": 1}), None)
    body = json.loads(res["body"])
    assert 0 < body["expires_at"] - time.time() <= 86400


def test_rejects_bad_json(create_app):
    assert create_app.handler(event("{not json"), None)["statusCode"] == 400


def test_rejects_non_object_body(create_app):
    assert create_app.handler(event("[1, 2]"), None)["statusCode"] == 400


def test_rejects_missing_url(create_app):
    assert create_app.handler(event({}), None)["statusCode"] == 400


def test_rejects_non_http_scheme(create_app):
    for bad in ("javascript:alert(1)", "ftp://example.com", "example.com", "https://"):
        res = create_app.handler(event({"url": bad}), None)
        assert res["statusCode"] == 400, bad


def test_rejects_overlong_url(create_app):
    res = create_app.handler(event({"url": "https://example.com/" + "a" * 2100}), None)
    assert res["statusCode"] == 400


def test_rejects_bad_ttl(create_app):
    for bad in (0, 366, -5, "7", 1.5, True):
        res = create_app.handler(event({"url": "https://example.com", "ttl_days": bad}), None)
        assert res["statusCode"] == 400, bad


def test_retries_on_code_collision(create_app, table, monkeypatch):
    seed_existing(table)
    codes = iter(["AAAAAAA", "BBBBBBB"])
    monkeypatch.setattr(create_app, "generate_code", lambda: next(codes))

    res = create_app.handler(event({"url": "https://new.example"}), None)

    assert res["statusCode"] == 201
    assert json.loads(res["body"])["code"] == "BBBBBBB"
    # The original link must be untouched.
    assert table.get_item(Key={"code": "AAAAAAA"})["Item"]["long_url"] == "https://old.example"


def test_gives_up_after_max_attempts(create_app, table, monkeypatch):
    seed_existing(table)
    monkeypatch.setattr(create_app, "generate_code", lambda: "AAAAAAA")

    res = create_app.handler(event({"url": "https://new.example"}), None)
    assert res["statusCode"] == 500


def test_blocks_unsafe_destinations(create_app):
    unsafe = [
        "http://localhost/admin",
        "http://app.localhost/",
        "http://printer.local/",
        "http://db.internal/",
        "http://127.0.0.1/",
        "http://10.0.0.5/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://2130706433/",
        "http://0x7f.0.0.1/",
        "https://user:pass@example.com/",
        "https://paypal.com@evil.example/",
        "https://example.com/has space",
        "https://example.com/line\nbreak",
        "https://example.com:99999/",
        "http://[bad",
    ]
    for bad in unsafe:
        res = create_app.handler(event({"url": bad}), None)
        assert res["statusCode"] == 400, bad


def test_allows_public_destinations(create_app):
    for good in (
        "https://example.com/",
        "http://example.com:8080/path?x=1#frag",
        "https://8.8.8.8/",
        "https://sub.example.co.uk/a%20b",
    ):
        res = create_app.handler(event({"url": good}), None)
        assert res["statusCode"] == 201, good


def test_blocks_links_back_to_the_shortener(create_app):
    domain = "abc123.execute-api.us-east-1.amazonaws.com"
    res = create_app.handler(event({"url": f"https://{domain}/xyz1234"}, domain=domain), None)
    assert res["statusCode"] == 400


def test_responses_carry_security_headers(create_app):
    res = create_app.handler(event({"url": "https://example.com"}), None)
    assert res["headers"]["X-Content-Type-Options"] == "nosniff"
    assert res["headers"]["Cache-Control"] == "no-store"
