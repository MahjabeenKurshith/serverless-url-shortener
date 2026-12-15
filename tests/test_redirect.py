import time


def event(code):
    return {"pathParameters": {"code": code}}


def seed(table, code="abc1234", url="https://example.com", expires_in=3600):
    table.put_item(
        Item={"code": code, "long_url": url, "expires_at": int(time.time()) + expires_in, "clicks": 0}
    )


def test_redirects_and_counts_clicks(redirect_app, table):
    seed(table)

    for expected in (1, 2):
        res = redirect_app.handler(event("abc1234"), None)
        assert res["statusCode"] == 302
        assert res["headers"]["Location"] == "https://example.com"
        assert table.get_item(Key={"code": "abc1234"})["Item"]["clicks"] == expected


def test_unknown_code_is_404_and_not_created(redirect_app, table):
    res = redirect_app.handler(event("nope123"), None)
    assert res["statusCode"] == 404
    # The conditional update must not create phantom items.
    assert "Item" not in table.get_item(Key={"code": "nope123"})


def test_malformed_code_is_400(redirect_app):
    for bad in ("", "a", "has space", "../etc", "x" * 50, "ab-cd12"):
        assert redirect_app.handler(event(bad), None)["statusCode"] == 400, bad


def test_missing_path_parameters_is_400(redirect_app):
    assert redirect_app.handler({}, None)["statusCode"] == 400


def test_expired_link_is_410(redirect_app, table):
    seed(table, expires_in=-10)
    assert redirect_app.handler(event("abc1234"), None)["statusCode"] == 410


def test_redirect_sets_security_headers(redirect_app, table):
    seed(table)
    headers = redirect_app.handler(event("abc1234"), None)["headers"]
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Referrer-Policy"] == "no-referrer"
