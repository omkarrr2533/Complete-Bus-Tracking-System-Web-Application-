"""Live state belongs to one event loop. Only authenticated drivers publish fixes."""

import asyncio
import json
import secrets
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Literal

from anyio import CancelScope
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, StrictBool, TypeAdapter, ValidationError
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from .auth import digest, lookup
from .planner import distance
from .schemas import Code, Latitude, Longitude

router = APIRouter()
coords = TypeAdapter(tuple[Latitude, Longitude])
bus_code = TypeAdapter(Code)
level = TypeAdapter(Literal["LOW", "MEDIUM", "FULL"])
visibility = TypeAdapter(StrictBool)


class Fix(BaseModel):
    coords: tuple[Latitude, Longitude]
    accuracy: float | None = Field(None, ge=0, strict=True, allow_inf_nan=False)
    visible: StrictBool | None = None


def millis():
    return time.time_ns() // 1_000_000


@dataclass(frozen=True)
class Assignment:
    username: str
    code: str
    route_id: int
    number: int
    color: str
    expires: int


def assignment(db_factory, key, browser):
    with db_factory() as db:
        login = lookup(db, key, browser)
        if not login or login.account.role != "DRIVER":
            return None
        bus = login.account.bus
        if not bus or not bus.active or not bus.route.active:
            return None
        return Assignment(
            login.account.username,
            bus.code,
            bus.route_id,
            bus.route.route_number,
            bus.route.color,
            login.expires,
        )


@dataclass(eq=False)
class Peer:
    socket: WebSocket
    sid: str = field(default_factory=lambda: secrets.token_hex(12))
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=32))
    last_seen: float = field(default_factory=time.monotonic)
    incoming: deque = field(default_factory=deque)
    rider: bool = False
    subscription: int | None = None
    tracking: str | None = None
    location: tuple | None = None
    last_alert: float = -float("inf")
    key: str | None = None
    browser: bool = False
    driver: Assignment | None = None
    visible: bool = True
    occupancy: str | None = None
    accuracy: float | None = None
    points: deque = field(default_factory=lambda: deque(maxlen=60))
    closing: bool = False

    def send(self, kind, data):
        if not self.closing:
            if self.queue.full():
                self.close(1013)
            else:
                self.queue.put_nowait({"type": kind, "data": data})

    def close(self, code):
        self.closing = True
        while not self.queue.empty():
            self.queue.get_nowait()
        self.queue.put_nowait(code)

    def error(self, message):
        self.send("error", {"message": message})

    def speed(self):
        km, elapsed = 0, 0
        for a, b in pairwise(self.points):
            dt = b["timestamp"] - a["timestamp"]
            if dt >= 500:
                elapsed += dt
                km += distance(a["coords"], b["coords"])
        if elapsed >= 3000:
            return round(min(120, km * 3_600_000 / elapsed), 1)

    def broadcasting(self):
        return (
            not self.closing
            and self.visible
            and self.points
            and self.driver.expires > time.time()
            and millis() - self.points[-1]["timestamp"] < 120000
        )

    def snapshot(self, staff=False):
        point = self.points[-1]
        data = dict(
            busId=self.driver.code,
            routeNumber=self.driver.number,
            routeColor=self.driver.color,
            coords=point["coords"],
            accuracy=self.accuracy,
            lastSeen=point["timestamp"],
            speedKmh=self.speed(),
            visible=True,
            occupancy=self.occupancy,
        )
        if staff:
            data["driverId"] = self.driver.username
        return {k: v for k, v in data.items() if v is not None}


class Hub:
    def __init__(self, db):
        self.db = db
        self.peers = set()
        self.drivers = {}
        self.counts = Counter()

    def positions(self, staff=False):
        return {code: p.snapshot(staff) for code, p in self.drivers.items() if p.broadcasting()}

    def history(self, code):
        peer = self.drivers.get(code)
        return list(peer.points) if peer and peer.broadcasting() else []

    def announce_left(self, peer):
        for other in self.peers:
            if other.rider:
                other.send("driver-left", {"busId": peer.driver.code})
            elif other.driver and other is not peer:
                other.send(
                    "driver-left", {"busId": peer.driver.code, "driverId": peer.driver.username}
                )

    def remove(self, peer):
        self.peers.discard(peer)
        if peer.driver and self.drivers.get(peer.driver.code) is peer:
            del self.drivers[peer.driver.code]
            if peer.visible and peer.points:
                self.announce_left(peer)

    def drop(self, peer, code=4401):
        self.remove(peer)
        peer.close(code)

    def revoke(self, key):
        for peer in list(self.drivers.values()):
            if peer.key == key:
                self.drop(peer)

    def revoke_user(self, username):
        for peer in list(self.drivers.values()):
            if peer.driver.username == username:
                self.drop(peer)

    def retire(self, code):
        if peer := self.drivers.get(code):
            self.drop(peer, 4403)

    def refresh_route(self, route_id, number, color, active):
        for peer in list(self.drivers.values()):
            if peer.driver.route_id == route_id and (
                not active or (number, color) != (peer.driver.number, peer.driver.color)
            ):
                self.drop(peer, 4403)

    async def authorize(self, peer):
        try:
            current = await run_in_threadpool(assignment, self.db, peer.key, peer.browser)
        except SQLAlchemyError:
            self.drop(peer, 1013)
            return False
        if peer.closing:
            return False
        if not current or (peer.driver and peer.driver != current):
            self.drop(peer, 4401 if not current else 4403)
            return False
        if not peer.driver:
            if old := self.drivers.get(current.code):
                self.drop(old, 4409)
            peer.driver = current
            self.drivers[current.code] = peer
        return True

    async def register(self, peer, data):
        settings = peer.socket.app.state.settings
        token = data.get("token")
        if token is None and peer.socket.headers.get("origin"):
            token = peer.socket.cookies.get(settings.cookie("DRIVER"))
            peer.browser = True
        if not isinstance(token, str) or len(token) != 43:
            self.drop(peer)
            return
        peer.key = digest(token)
        if await self.authorize(peer):
            peer.send(
                "driver-registered",
                dict(driverId=peer.driver.username, busId=peer.driver.code, status="success"),
            )

    def publish(self, peer, kind):
        if not peer.broadcasting():
            return
        data = peer.snapshot()
        for other in self.peers:
            if other.rider and other.subscription in (None, peer.driver.number):
                other.send(kind, data)
            elif other.driver and other is not peer and kind == "bus-location-update":
                other.send("driver-location-update", dict(data, driverId=peer.driver.username))

    def set_visible(self, peer, visible):
        if peer.visible and not visible:
            if peer.points:
                self.announce_left(peer)
            peer.points.clear()
        peer.visible = visible

    def driver_message(self, peer, kind, data):
        if kind == "driver-location":
            fix = Fix.model_validate(data)
            if fix.visible is not None:
                self.set_visible(peer, fix.visible)
            self.counts["pings"] += 1
            peer.send("location-acknowledged", dict(busId=peer.driver.code, timestamp=millis()))
            if not peer.visible:
                return
            if not peer.points:
                for other in self.peers:
                    if other.rider:
                        other.send(
                            "new-driver-available",
                            {"busId": peer.driver.code, "timestamp": millis()},
                        )
            peer.points.append(dict(coords=fix.coords, timestamp=millis()))
            peer.accuracy = fix.accuracy
            self.publish(peer, "bus-location-update")
        elif kind == "driver-occupancy":
            peer.occupancy = level.validate_python(data.get("level"))
            peer.send("occupancy-acknowledged", {"level": peer.occupancy})
            self.publish(peer, "bus-occupancy-update")
        elif kind == "driver-visibility":
            self.set_visible(peer, visibility.validate_python(data.get("visible")))
        elif kind == "get-other-drivers":
            peer.send(
                "other-drivers",
                [
                    p.snapshot(True)
                    for p in self.drivers.values()
                    if p is not peer and p.broadcasting()
                ],
            )
        else:
            peer.error("Unknown driver message")

    async def handle(self, peer, message):
        if not isinstance(message, dict) or not isinstance(message.get("data", {}), dict):
            return peer.error("Expected a message object")
        kind, data = message.get("type"), message.get("data", {})
        if kind == "ping":
            peer.send("pong", {"timestamp": millis()})
        elif kind == "get-active-buses":
            peer.send("active-buses", list(self.positions().values()))
        elif kind in ("driver-register", "user-register"):
            if peer.driver or peer.rider:
                return peer.error("Already registered")
            if kind == "driver-register":
                await self.register(peer, data)
            else:
                peer.rider = True
                peer.send("user-registered", dict(userId=peer.sid, status="success"))
                peer.send("active-buses", list(self.positions().values()))
        elif kind in (
            "driver-location",
            "driver-occupancy",
            "driver-visibility",
            "get-other-drivers",
        ):
            if not peer.driver:
                return peer.error("Driver authentication required")
            if await self.authorize(peer):
                self.driver_message(peer, kind, data)
        elif not peer.rider:
            peer.error("Register first")
        elif kind == "user-location":
            peer.location = coords.validate_python(data.get("coords"))
        elif kind == "track-bus":
            peer.tracking = bus_code.validate_python(data.get("busId"))
            peer.send("tracking-started", dict(busId=peer.tracking, status="success"))
        elif kind == "subscribe-route":
            number = data.get("routeNumber")
            if number is not None and (type(number) is not int or not 1 <= number <= 999):
                return peer.error("Invalid route")
            peer.subscription = number
            peer.send("route-subscribed", {"routeNumber": number or "all"})
        else:
            peer.error("Unknown message type")

    async def tick(self):
        await asyncio.gather(*(self.authorize(p) for p in list(self.drivers.values())))
        now = time.monotonic()
        for peer in list(self.peers):
            if now - peer.last_seen > 120:
                self.drop(peer, 1001)
            elif peer.driver and peer.points and not peer.broadcasting():
                self.announce_left(peer)
                peer.points.clear()
        positions = self.positions()
        for peer in self.peers:
            if not peer.rider:
                continue
            peer.send("active-buses", list(positions.values()))
            bus = positions.get(peer.tracking)
            if bus and peer.location and now - peer.last_alert >= 120:
                km = distance(peer.location, bus["coords"])
                if km <= 0.5:
                    peer.last_alert = now
                    peer.send(
                        "proximity-alert",
                        dict(
                            busId=peer.tracking,
                            distanceKm=round(km, 2),
                            message=f"Your bus {peer.tracking} is {km * 1000:.0f} m away!",
                        ),
                    )

    async def maintain(self):
        while True:
            await asyncio.sleep(10)
            await self.tick()


async def write_messages(peer, hub):
    while True:
        item = await peer.queue.get()
        if isinstance(item, int):
            await peer.socket.close(code=item)
            return
        try:
            await asyncio.wait_for(peer.socket.send_json(item), 2)
        except TimeoutError:
            await peer.socket.close(code=1013)
            return
        hub.counts["out"] += 1


async def read_messages(peer, hub):
    while not peer.closing:
        frame = await peer.socket.receive()
        if frame["type"] == "websocket.disconnect":
            return
        text = frame.get("text")
        now = peer.last_seen = time.monotonic()
        while peer.incoming and now - peer.incoming[0] > 10:
            peer.incoming.popleft()
        if not text or len(text) > 4096 or len(peer.incoming) >= 100:
            return hub.drop(peer, 1008)
        peer.incoming.append(now)
        hub.counts["in"] += 1
        try:
            await hub.handle(peer, json.loads(text))
        except (ValueError, ValidationError, RecursionError, OverflowError):
            peer.error("Invalid message or coordinates")


@router.websocket("/websocket")
async def websocket(socket: WebSocket):
    settings = socket.app.state.settings
    if settings.production and socket.url.scheme != "wss":
        return await socket.close(code=1008)
    origin = socket.headers.get("origin")
    if origin is not None and not settings.allowed_origin(origin, socket.headers.get("host")):
        return await socket.close(code=1008)
    hub = socket.app.state.hub
    await socket.accept()
    peer = Peer(socket)
    hub.peers.add(peer)
    peer.send("connection-established", dict(sessionId=peer.sid, timestamp=millis()))
    reader = asyncio.create_task(read_messages(peer, hub))
    writer = asyncio.create_task(write_messages(peer, hub))
    try:
        done, _ = await asyncio.wait([reader, writer], return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
        if peer.closing:
            await writer
    except (WebSocketDisconnect, OSError):
        pass
    finally:
        hub.remove(peer)
        reader.cancel()
        writer.cancel()
        # A client can disconnect while its final acknowledgement is in flight.
        # Let both children unwind even if the ASGI request is being cancelled.
        with CancelScope(shield=True):
            await asyncio.gather(reader, writer, return_exceptions=True)
