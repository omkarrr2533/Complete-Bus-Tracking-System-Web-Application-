import pytest
from conftest import ORIGIN, login
from fastapi import WebSocketDisconnect
from sqlalchemy import select

from citybus.db import Account, LoginSession
from citybus.tracking import Peer

LIVE = "/api/v1/buses/live"
HISTORY = "/api/v1/buses/code/bus-1/history"
HERE = [19.851408, 75.209897]


def send(ws, kind, **data):
    ws.send_json(dict(type=kind, data=data))


def receive(ws, kind):
    message = ws.receive_json()
    assert message["type"] == kind, message
    return message["data"]


def rider(ws):
    receive(ws, "connection-established")
    send(ws, "user-register")
    receive(ws, "user-registered")
    receive(ws, "active-buses")


def register(ws, driver):
    receive(ws, "connection-established")
    send(ws, "driver-register", token=driver["Authorization"].split()[1], busId="bus-5")
    assert receive(ws, "driver-registered")["busId"] == "bus-1"


def position(ws):
    send(ws, "driver-location", coords=HERE, busId="bus-5", accuracy=12)
    assert receive(ws, "location-acknowledged")["busId"] == "bus-1"


def closed(ws, code):
    with pytest.raises(WebSocketDisconnect) as err:
        ws.receive_json()
    assert err.value.code == code


def test_driver_public_privacy_and_proximity(client, app, driver, admin):
    with (
        client.websocket_connect("ws://localhost/websocket") as user,
        client.websocket_connect("ws://localhost/websocket") as ws,
    ):
        rider(user)
        register(ws, driver)
        position(ws)
        receive(user, "new-driver-available")
        bus = receive(user, "bus-location-update")
        assert bus["busId"] == "bus-1" and bus["coords"] == HERE and "driverId" not in bus
        assert client.get(LIVE).json() == [bus]
        assert (
            client.get("/api/v1/operations/live", headers=admin).json()[0]["driverId"] == "driver1"
        )
        assert len(client.get(HISTORY).json()) == 1
        send(ws, "driver-occupancy", level="FULL")
        receive(ws, "occupancy-acknowledged")
        assert receive(user, "bus-occupancy-update")["occupancy"] == "FULL"
        send(user, "user-location", coords=HERE)
        send(user, "track-bus", busId="bus-1")
        receive(user, "tracking-started")
        client.portal.call(app.state.hub.tick)
        receive(user, "active-buses")
        assert receive(user, "proximity-alert")["distanceKm"] == 0
        client.portal.call(app.state.hub.tick)
        receive(user, "active-buses")
        send(user, "ping")
        receive(user, "pong")
        send(ws, "driver-visibility", visible=False)
        receive(user, "driver-left")
        position(ws)
        assert client.get(LIVE).json() == client.get(HISTORY).json() == []
        assert "live" not in client.get("/api/v1/buses/1").json()
        assert "live" not in client.get("/api/v1/buses").json()["content"][0]
        send(ws, "driver-visibility", visible=True)
        position(ws)
        assert len(client.get(HISTORY).json()) == 1
    assert client.get(LIVE).json() == []


def test_invalid_driver_and_origin(client, admin):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "ws://localhost/websocket", headers={"Origin": "https://attacker.example"}
        ):
            pytest.fail("Cross-origin socket accepted")
    for key in ["", admin["Authorization"].split()[1], "x" * 43]:
        with client.websocket_connect("ws://localhost/websocket") as ws:
            receive(ws, "connection-established")
            send(ws, "driver-register", token=key)
            closed(ws, 4401)


def test_rider_cannot_publish_or_upgrade(client, driver):
    with client.websocket_connect("ws://localhost/websocket") as ws:
        rider(ws)
        for kind in [
            "driver-location",
            "driver-visibility",
            "driver-occupancy",
            "get-other-drivers",
            "driver-register",
        ]:
            send(ws, kind, coords=HERE, level="FULL", token=driver["Authorization"].split()[1])
            receive(ws, "error")
        assert client.get(LIVE).json() == []


def test_route_subscription_and_validation(client, driver):
    with (
        client.websocket_connect("ws://localhost/websocket") as ws,
        client.websocket_connect("ws://localhost/websocket") as user,
    ):
        register(ws, driver)
        rider(user)
        send(user, "subscribe-route", routeNumber=2)
        receive(user, "route-subscribed")
        for bad in [[100, 20], [True, 20], [2], ["a", 4]]:
            send(ws, "driver-location", coords=bad)
            receive(ws, "error")
        send(ws, "driver-occupancy", level="OTHER")
        receive(ws, "error")
        position(ws)
        receive(user, "new-driver-available")
        send(user, "subscribe-route", routeNumber=1)
        receive(user, "route-subscribed")
        position(ws)
        receive(user, "bus-location-update")


@pytest.mark.parametrize("change", ["disable", "expired", "logout", "assignment", "inactive"])
def test_live_revocation(client, app, driver, admin, change):
    with client.websocket_connect("ws://localhost/websocket") as ws:
        register(ws, driver)
        position(ws)
        if change == "logout":
            assert client.post("/api/v1/auth/logout", headers=driver).status_code == 204
        elif change == "inactive":
            res = client.put(
                "/api/v1/buses/1", headers=admin, json=dict(code="bus-1", routeId=1, active=False)
            )
            assert res.status_code == 200
        else:
            with app.state.db.begin() as db:
                user = db.scalar(select(Account).where(Account.username == "driver1"))
                if change == "disable":
                    user.enabled = False
                elif change == "assignment":
                    user.bus_id = 2
                else:
                    db.scalar(
                        select(LoginSession).where(LoginSession.account_id == user.id)
                    ).expires = 1
            send(ws, "driver-location", coords=HERE)
        closed(ws, 4403 if change == "inactive" else 4401)
        assert client.get(LIVE).json() == []


def test_cookie_driver(client):
    login(client, "driver1", {"Origin": ORIGIN, "X-CityBus-Portal": "DRIVER"})
    with client.websocket_connect("ws://localhost/websocket", headers={"Origin": ORIGIN}) as ws:
        receive(ws, "connection-established")
        send(ws, "driver-register")
        assert receive(ws, "driver-registered")["busId"] == "bus-1"
        position(ws)


def test_single_active_publisher(client, driver):
    with (
        client.websocket_connect("ws://localhost/websocket") as ws,
        client.websocket_connect("ws://localhost/websocket") as newer,
    ):
        register(ws, driver)
        register(newer, driver)
        closed(ws, 4409)
        position(newer)
        assert len(client.get(LIVE).json()) == 1


def test_speed_and_buffer():
    p = Peer(None)
    p.points.append(dict(coords=HERE, timestamp=0))
    assert p.speed() is None
    p.points.append(dict(coords=[0, 0], timestamp=3100))
    assert p.speed() == 120
    for i in range(70):
        p.points.append(dict(coords=[0, i * 0.0001], timestamp=5000 + i * 1000))
    assert len(p.points) == 60
    assert 39 < p.speed() < 41


def test_idle_eviction_and_heartbeat(client, app):
    with client.websocket_connect("ws://localhost/websocket") as ws:
        rider(ws)
        send(ws, "ping")
        receive(ws, "pong")

        def age_client():
            for p in app.state.hub.peers:
                p.last_seen -= 121

        client.portal.call(age_client)
        client.portal.call(app.state.hub.tick)
        closed(ws, 1001)


def test_driver_visibility_to_colleagues(client, driver):
    from conftest import token

    with (
        client.websocket_connect("ws://localhost/websocket") as ws,
        client.websocket_connect("ws://localhost/websocket") as other,
    ):
        register(ws, driver)
        receive(other, "connection-established")
        send(other, "driver-register", token=token(client, "driver2"))
        receive(other, "driver-registered")
        position(ws)
        assert receive(other, "driver-location-update")["busId"] == "bus-1"
        send(other, "get-other-drivers")
        assert receive(other, "other-drivers")[0]["driverId"] == "driver1"
        send(ws, "driver-visibility", visible=False)
        receive(other, "driver-left")
        send(other, "get-other-drivers")
        assert receive(other, "other-drivers") == []
