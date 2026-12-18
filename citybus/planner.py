"""Shortest expected travel time, including access, transfers, waits and dwell."""

from dataclasses import dataclass
from heapq import heappop, heappush
from itertools import combinations, pairwise
from math import asin, cos, inf, radians, sin, sqrt
from threading import Lock

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from .db import DB, Route

router = APIRouter(tags=["Riders"])
WALK_KMH, BUS_KMH = 4.5, 20
ACCESS_KM, TRANSFER_KM, WALK_ONLY_KM = 1.5, 0.4, 2
INDIRECTNESS, DWELL_MIN = 1.25, 0.4


def distance(a, b):
    lat1, lon1 = map(radians, a)
    lat2, lon2 = map(radians, b)
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 12742 * asin(sqrt(min(1, h)))


def project(point, path):
    """Find nearest segment, projected point and cumulative distance along the path."""
    best, cumulative = inf, 0
    for i, (a, b) in enumerate(pairwise(path)):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length_sq = dx * dx + dy * dy
        t = ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length_sq if length_sq else 0
        t = max(0, min(t, 1))
        projected = [a[0] + dx * t, a[1] + dy * t]
        d, segment_km = distance(point, projected), distance(a, b)
        if d < best:
            best = d
            match = (i, projected, cumulative + segment_km * t)
        cumulative += segment_km
    return match


@dataclass
class Node:
    route: Route
    name: str
    coords: tuple
    segment: int
    projected: list
    km: float


def geometry(a, b):
    if a.km > b.km:
        return geometry(b, a)[::-1]
    if b.km - a.km <= 0.001:
        return [a.coords, b.coords]
    return [a.projected, *a.route.path[a.segment + 1 : b.segment + 1], b.projected]


def walk_minutes(km):
    return km / WALK_KMH * 60


def wait(node):
    return node.route.frequency_minutes / 2


def walk(start, end, a, b, km):
    return dict(
        mode="WALK",
        fromName=start,
        toName=end,
        geometry=[a, b],
        distanceKm=round(km, 2),
        durationMinutes=round(walk_minutes(km), 1),
    )


def ride(a, b, count, km):
    route = a.route
    return dict(
        mode="RIDE",
        fromName=a.name,
        toName=b.name,
        geometry=geometry(a, b),
        distanceKm=round(km, 2),
        durationMinutes=round(km / BUS_KMH * 60 + count * DWELL_MIN, 1),
        routeNumber=route.route_number,
        routeName=route.name,
        routeColor=route.color,
        stopCount=count,
        waitMinutes=wait(a),
    )


class Graph:
    def __init__(self, routes):
        self.nodes, self.edges = [], []
        for route in routes:
            for k, stop in enumerate(route.stops):
                coords = (stop.lat, stop.lng)
                node = Node(route, stop.name, coords, *project(coords, route.path))
                i = len(self.nodes)
                self.nodes.append(node)
                self.edges.append([])
                if k:
                    prev = self.nodes[i - 1]
                    km = node.km - prev.km
                    if km <= 0.001:
                        km = distance(prev.coords, coords) * INDIRECTNESS
                    minutes = km / BUS_KMH * 60 + DWELL_MIN
                    self.edges[i - 1].append((i, minutes, km))
                    self.edges[i].append((i - 1, minutes, km))
        for (i, a), (j, b) in combinations(enumerate(self.nodes), 2):
            if a.route is b.route:
                continue
            km = distance(a.coords, b.coords)
            if km <= TRANSFER_KM:
                self.edges[i].append((j, walk_minutes(km) + wait(b), km))
                self.edges[j].append((i, walk_minutes(km) + wait(a), km))

    def nearby(self, point):
        candidates = sorted((distance(point, n.coords), i) for i, n in enumerate(self.nodes))
        return [(km * INDIRECTNESS, i) for km, i in candidates[:10] if km <= ACCESS_KM]

    def transit(self, start, end):
        queue, previous = [], {}
        costs = [inf] * len(self.nodes)
        for km, i in self.nearby(start):
            costs[i] = walk_minutes(km) + wait(self.nodes[i])
            heappush(queue, (costs[i], i))
        while queue:
            cost, i = heappop(queue)
            if cost > costs[i]:
                continue
            for j, minutes, km in self.edges[i]:
                if cost + minutes < costs[j]:
                    costs[j] = cost + minutes
                    previous[j] = (i, km)
                    heappush(queue, (costs[j], j))
        best = min(
            ((costs[i] + walk_minutes(km), i, km) for km, i in self.nearby(end) if costs[i] < inf),
            default=None,
        )
        if not best:
            return None
        minutes, i, egress = best
        hops = []
        while i in previous:
            j, km = previous[i]
            hops.append((self.nodes[j], self.nodes[i], km))
            i = j

        # Merge adjacent ride edges. Walking between lines starts a new ride.
        board = last = self.nodes[i]
        access = distance(start, board.coords) * INDIRECTNESS
        legs = [walk("Your location", board.name, start, board.coords, access)]
        count, ridden, total = 0, 0, access + egress
        for a, last, km in reversed(hops):
            total += km
            if a.route is last.route:
                count += 1
                ridden += km
            else:
                if count:
                    legs.append(ride(board, a, count, ridden))
                legs.append(walk(a.name, last.name, a.coords, last.coords, km))
                board, count, ridden = last, 0, 0
        if count:
            legs.append(ride(board, last, count, ridden))
        legs.append(walk(last.name, "Destination", last.coords, end, egress))
        lines = [f"Route {leg['routeNumber']}" for leg in legs if leg["mode"] == "RIDE"]
        if lines:
            return dict(
                totalMinutes=round(minutes, 1),
                totalKm=round(total, 2),
                transfers=len(lines) - 1,
                summary=" → ".join(lines),
                legs=legs,
            )
        return None


class Planner:
    def __init__(self):
        self.lock = Lock()
        self.key = self.graph = None

    def network(self, db):
        # One small revision query also catches edits made outside this process.
        key = tuple(
            db.execute(
                select(Route.id, Route.version, Route.updated_at)
                .where(Route.active)
                .order_by(Route.id)
            )
        )
        with self.lock:
            if self.key != key:
                routes = db.scalars(
                    select(Route)
                    .options(selectinload(Route.stops))
                    .where(Route.active)
                    .order_by(Route.route_number)
                ).all()
                for route in routes:
                    db.expunge(route)
                self.graph = Graph(routes)
                self.key = key
            return self.graph


@router.get("/api/v1/journeys")
def journey(
    request: Request,
    db: DB,
    from_lat: float = Query(alias="fromLat", ge=-90, le=90),
    from_lng: float = Query(alias="fromLng", ge=-180, le=180),
    to_lat: float = Query(alias="toLat", ge=-90, le=90),
    to_lng: float = Query(alias="toLng", ge=-180, le=180),
):
    start, end = (from_lat, from_lng), (to_lat, to_lng)
    km = distance(start, end) * INDIRECTNESS
    if km < 0.02:
        raise HTTPException(400, "Origin and destination are the same place")
    plan = request.app.state.planner.network(db).transit(start, end)
    if km <= WALK_ONLY_KM and (not plan or walk_minutes(km) <= plan["totalMinutes"]):
        return dict(
            totalMinutes=round(walk_minutes(km), 1),
            totalKm=round(km, 2),
            transfers=0,
            summary=f"Walk {km:.1f} km",
            legs=[walk("Your location", "Destination", start, end, km)],
        )
    if not plan:
        raise HTTPException(404, "No journey found near these points")
    return plan
