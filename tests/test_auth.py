import pytest
from conftest import ORIGIN, PASSPHRASE, bearer, login, token
from fastapi.testclient import TestClient
from sqlalchemy import select

from citybus.auth import digest
from citybus.config import Settings
from citybus.db import Account, LoginSession
from citybus.main import create_app

AUTH = "/api/v1/auth"
PORTAL = {"X-CityBus-Portal": "ADMIN", "Origin": ORIGIN}


def test_session_hash_and_expiry(client, app):
    raw = token(client, "admin")
    assert client.get(AUTH + "/me", headers=bearer(raw)).json()["role"] == "ADMIN"
    assert client.get(AUTH + "/me", headers=bearer(raw[::-1])).status_code == 401
    with app.state.db.begin() as db:
        row = db.get(LoginSession, digest(raw))
        assert row.digest != raw
        assert row.account.password_hash.startswith("$argon2id$")
        row.expires = 1
    assert client.get(AUTH + "/me", headers=bearer(raw)).status_code == 401


def test_disabled_account(client, app, driver):
    with app.state.db.begin() as db:
        db.scalar(select(Account).where(Account.username == "driver1")).enabled = False
    assert client.get(AUTH + "/me", headers=driver).status_code == 401
    assert (
        client.post(AUTH + "/login", json=dict(username="driver1", password=PASSPHRASE)).status_code
        == 401
    )


def test_bad_login_and_rate_limiting(client):
    for i in range(11):
        response = client.post(
            AUTH + "/login",
            json=dict(username="UNKNOWN", password="invalid"),
            headers={"X-Forwarded-For": f"127.0.0.{i}"},
        )
        if i < 10:
            assert response.status_code == 401
            assert response.json()["message"] == "Invalid username or password"
    assert response.status_code == 429 and response.headers["Retry-After"] == "60"
    response = client.post(AUTH + "/login", json=dict(username="admin", password="wrong"))
    assert response.json()["message"] == "Invalid username or password"


def test_portal_requires_origin_cookie_and_correct_role(client):
    assert (
        client.post(
            AUTH + "/login", headers=PORTAL, json=dict(username="driver1", password=PASSPHRASE)
        ).status_code
        == 403
    )
    result = login(client, "admin", PORTAL)
    assert "accessToken" not in result.json()
    assert result.headers["cache-control"] == "no-store"
    cookie = result.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert client.get(AUTH + "/me").status_code == 401
    assert client.get(AUTH + "/me", headers=PORTAL).status_code == 200
    assert client.get(AUTH + "/me", headers={"X-CityBus-Portal": "DRIVER"}).status_code == 401
    key = client.cookies["citybus_admin"]
    assert client.get(AUTH + "/me", headers=bearer(key)).status_code == 401
    for bad in [{"Origin": "https://bad.example"}, {"Origin": "null"}, {"Origin": ""}]:
        assert client.post(AUTH + "/logout", headers=PORTAL | bad).status_code == 403
    assert client.post(AUTH + "/logout", headers={"X-CityBus-Portal": "ADMIN"}).status_code == 403
    assert client.post(AUTH + "/logout", headers=PORTAL).status_code == 204
    assert "citybus_admin" not in client.cookies
    client.cookies.set("citybus_admin", key)
    assert client.get(AUTH + "/me", headers=PORTAL).status_code == 401


def test_production_policy(app, url, monkeypatch):
    monkeypatch.setenv("CITYBUS_ENV", "production")
    monkeypatch.delenv("CITYBUS_ORIGIN", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValueError):
        Settings.load()
    origin = "https://bus.example"
    monkeypatch.setenv("CITYBUS_ORIGIN", origin)
    with pytest.raises(ValueError):
        Settings.load()
    with TestClient(create_app(Settings(url, origin)), base_url=origin) as c:
        assert c.get("/swagger-ui.html").status_code == 404
        response = login(c, "admin", PORTAL | {"Origin": origin})
        assert "__Host-citybus_admin" in response.headers["set-cookie"]
        assert "Secure" in response.headers["set-cookie"]
        assert c.get("/admin", headers={"host": "elsewhere.example"}).status_code == 400


def test_password_change_revokes_every_session(client, admin):
    other = bearer(token(client, "admin"))
    payload = dict(currentPassword=PASSPHRASE, newPassword=PASSPHRASE + "x")
    assert (
        client.post(
            AUTH + "/password", headers=admin, json=payload | {"currentPassword": "wrong"}
        ).status_code
        == 403
    )
    assert client.post(AUTH + "/password", headers=admin, json=payload).status_code == 204
    for headers in [admin, other]:
        assert client.get(AUTH + "/me", headers=headers).status_code == 401
    assert (
        client.post(AUTH + "/login", json=dict(username="admin", password=PASSPHRASE)).status_code
        == 401
    )
    assert (
        client.post(
            AUTH + "/login", json=dict(username="admin", password=PASSPHRASE + "x")
        ).status_code
        == 200
    )


@pytest.mark.parametrize("resource", ["routes", "buses", "alerts"])
def test_admin_only_writes(client, driver, resource):
    path = "/api/v1/" + resource
    for headers, expected in [({}, 401), (driver, 403)]:
        for method, url in [("POST", path), ("PUT", path + "/1"), ("DELETE", path + "/1")]:
            assert client.request(method, url, headers=headers, json={}).status_code == expected


def test_protected_reads(client, driver, admin):
    for path in ["/api/v1/alerts/all", "/api/v1/operations/live", "/actuator/metrics"]:
        for headers, status in [({}, 401), (driver, 403), (admin, 200)]:
            assert client.get(path, headers=headers).status_code == status


def test_no_public_registration_or_role_input(client):
    assert client.post(AUTH + "/register", json={}).status_code in (404, 405)
    res = client.post(
        AUTH + "/login", json=dict(username="driver1", password=PASSPHRASE, role="ADMIN")
    )
    assert res.status_code == 400 and PASSPHRASE not in res.text
    assert (
        client.post(
            AUTH + "/login", content="{}", headers={"Content-Type": "text/plain"}
        ).status_code
        == 415
    )
    assert client.post(AUTH + "/login", json={"value": "x" * 300000}).status_code == 413
    assert client.get("/.env").status_code == 404
    assert client.get("/data/citybus.sqlite3").status_code == 404
    assert client.get("/h2-console").status_code == 404


def test_enforce_tls_and_wss(app, url):
    from fastapi import WebSocketDisconnect

    origin = "https://bus.example"
    with TestClient(create_app(Settings(url, origin)), base_url=origin) as c:
        assert c.get("http://bus.example/admin").status_code == 403
        assert c.get("http://bus.example/actuator/health").status_code == 200
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("ws://bus.example/websocket", headers={"Origin": origin}):
                pytest.fail("Insecure socket")
        login(c, "driver1", {"X-CityBus-Portal": "DRIVER", "Origin": origin})
        with c.websocket_connect("wss://bus.example/websocket", headers={"Origin": origin}) as ws:
            assert ws.receive_json()["type"] == "connection-established"
            ws.send_json({"type": "driver-register"})
            assert ws.receive_json()["type"] == "driver-registered"
