import pytest

ROUTES = "/api/v1/routes"
BUSES = "/api/v1/buses"
ALERTS = "/api/v1/alerts"
TRIP = "/api/v1/journeys"
ROUTE = dict(
    routeNumber=22,
    name="Line 22",
    color="#ABCDEF",
    firstBus="05:00",
    lastBus="21:00",
    frequencyMinutes=10,
    path=[[22, 75], [22.03, 75], [22.06, 75]],
    stops=[
        dict(name="A", lat=22, lng=75),
        dict(name="B", lat=22.03, lng=75),
        dict(name="C", lat=22.06, lng=75),
    ],
)


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/driver",
        "/admin",
        "/admin.js",
        "/driver_script.js",
        "/staff.js",
        "/styles.css",
        "/sw.js",
        "/swagger-ui.html",
        "/openapi.json",
        "/actuator/health",
    ],
)
def test_pages(client, path):
    assert client.get(path).status_code == 200


def test_seed_and_pages(client):
    rows = client.get(ROUTES).json()
    assert [len(r["stops"]) for r in rows] == [11, 23, 18, 15]
    coordinates = {}
    for route in rows:
        indices = []
        for stop in route["stops"]:
            point = [stop["lat"], stop["lng"]]
            assert coordinates.setdefault(stop["name"], point) == point
            indices.append(route["path"].index(point))
        assert indices == sorted(set(indices))
        assert route["stops"][-1]["name"] == "CSMSS"
    assert len(coordinates) == 55
    assert rows[0]["busCount"] == 2
    assert client.get(ROUTES + "/1").json() == rows[0]
    page = client.get(BUSES + "?size=2&page=1").json()
    assert (page["totalPages"], page["totalElements"], page["content"][0]["code"]) == (
        3,
        5,
        "bus-3",
    )
    assert client.get(BUSES + "?size=145&page=-1").json()["size"] == 100
    for path in (ROUTES, BUSES):
        response = client.get(path + "/1000")
        assert response.status_code == 404 and response.json()["path"] == path + "/1000"


def test_routes_fleet_crud(client, admin):
    def post(path, payload):
        return client.post(path, json=payload, headers=admin)

    res = post(ROUTES, ROUTE)
    assert res.status_code == 201
    url = res.headers["location"]
    assert res.json()["color"] == "#abcdef"
    assert post(ROUTES, ROUTE).status_code == 409
    replacement = ROUTE | dict(name="Updated", version=res.json()["version"])
    updated = client.put(url, json=replacement, headers=admin)
    assert updated.json()["name"] == "Updated"
    assert client.put(url, json=replacement, headers=admin).status_code == 409
    payload = dict(code="bus-22", routeId=res.json()["id"])
    new = post(BUSES, payload)
    assert new.status_code == 201
    assert post(BUSES, payload).status_code == 409
    bus_url = new.headers["location"]
    assert client.get(bus_url).json()["routeName"] == "Updated"
    assert client.delete(url, headers=admin).status_code == 409
    assert client.delete(BUSES + "/1", headers=admin).status_code == 409
    assert (
        client.put(bus_url, json=payload | dict(routeId=1), headers=admin).json()["routeNumber"]
        == 1
    )
    assert client.delete(url, headers=admin).status_code == 204
    assert client.delete(bus_url, headers=admin).status_code == 204
    assert post(BUSES, payload).status_code == 404


def test_invalid_route(client, admin):
    result = client.post(
        ROUTES,
        json=ROUTE
        | dict(name="", routeNumber=0, color="red", frequencyMinutes=0, path=[[2, 3], [91, -182]]),
        headers=admin,
    )
    assert result.status_code == 400
    assert len(result.json()["fieldErrors"]) >= 6


def test_alerts(client, admin):
    alert = dict(title="Detour", message="Use north gate", severity="WARNING", routeId=1)
    res = client.post(ALERTS, json=alert, headers=admin)
    assert res.status_code == 201
    url = ALERTS + "/" + str(res.json()["id"])
    assert client.get(ALERTS).json()[0]["routeNumber"] == 1
    for changes in [dict(active=False), dict(expiresAt="2021-01-01T06:00:00+05:30")]:
        assert not client.put(url, json=alert | changes, headers=admin).json()["live"]
        assert client.get(ALERTS).json() == []
        assert len(client.get(ALERTS + "/all", headers=admin).json()) == 1
    assert client.put(url, json=alert | dict(routeId=None), headers=admin).json()["live"]
    assert client.delete(url, headers=admin).status_code == 204
    assert client.get(ALERTS).json() == []


def test_journey_graph(client, admin):
    def trip(a, b):
        return client.get(TRIP, params=dict(fromLat=a, fromLng=75, toLat=b, toLng=75))

    assert trip(22, 22.06).status_code == 404
    url = client.post(ROUTES, json=ROUTE, headers=admin).headers["location"]
    for a, b in [(22, 22.06), (22.06, 22)]:
        ride = trip(a, b).json()["legs"][1]
        assert ride["stopCount"] == 2 and ride["waitMinutes"] == 5
        assert ride["geometry"][0][0] == a and ride["geometry"][-1][0] == b
    line2 = ROUTE | dict(
        routeNumber=23,
        path=[[22.061, 75], [22.12, 75]],
        stops=[dict(name="D", lat=22.061, lng=75), dict(name="E", lat=22.12, lng=75)],
    )
    client.post(ROUTES, json=line2, headers=admin)
    result = trip(22, 22.12).json()
    assert result["summary"] == "Route 22 → Route 23" and result["transfers"] == 1
    assert [leg["mode"] for leg in result["legs"]] == ["WALK", "RIDE", "WALK", "RIDE", "WALK"]
    assert client.put(url, json=ROUTE | dict(active=False), headers=admin).status_code == 200
    assert trip(22, 22.12).status_code == 404
    assert trip(22, 22.001).json()["legs"][0]["mode"] == "WALK"
    assert trip(22, 22).status_code == 400
    assert trip(91, 22).status_code == 400
