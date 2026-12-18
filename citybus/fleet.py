"""Public rider APIs and protected fleet administration."""

from datetime import UTC
from math import ceil

from anyio import from_thread
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import joinedload, selectinload

from .auth import admin
from .db import DB, Account, Alert, Bus, Route, Stop, now, require, utc
from .schemas import AlertInput, BusInput, RouteInput

public = APIRouter(prefix="/api/v1", tags=["Riders"])
staff = APIRouter(prefix="/api/v1", tags=["Administration"], dependencies=[Depends(admin)])


def check_version(row, payload):
    if payload.version is not None and row.version != payload.version:
        raise HTTPException(409, "This record changed. Reload and try again.")


def apply_route(route, payload):
    for field, value in payload.model_dump(exclude={"version", "stops"}).items():
        setattr(route, field, value)
    route.color = route.color.lower()
    route.stops = [
        Stop(position=i, name=s.name, lat=s.lat, lng=s.lng) for i, s in enumerate(payload.stops)
    ]
    route.updated_at = now()


def route_data(route, count):
    return dict(
        id=route.id,
        routeNumber=route.route_number,
        name=route.name,
        color=route.color,
        firstBus=route.first_bus,
        lastBus=route.last_bus,
        frequencyMinutes=route.frequency_minutes,
        active=route.active,
        path=route.path,
        stops=[dict(id=s.id, name=s.name, lat=s.lat, lng=s.lng) for s in route.stops],
        busCount=count,
        version=route.version,
        updatedAt=utc(route.updated_at),
    )


def bus_count(db, route_id):
    return db.scalar(select(func.count(Bus.id)).where(Bus.route_id == route_id))


@public.get("/routes")
def routes(db: DB):
    counts = dict(db.execute(select(Bus.route_id, func.count(Bus.id)).group_by(Bus.route_id)).all())
    rows = db.scalars(select(Route).options(selectinload(Route.stops)).order_by(Route.route_number))
    return [route_data(r, counts.get(r.id, 0)) for r in rows]


@public.get("/routes/{id}")
def route_by_id(id: int, db: DB):
    return route_data(require(db, Route, id), bus_count(db, id))


@staff.post("/routes", status_code=201)
def create_route(payload: RouteInput, db: DB, response: Response):
    route = Route()
    apply_route(route, payload)
    db.add(route)
    db.commit()
    response.headers["Location"] = f"/api/v1/routes/{route.id}"
    return route_data(route, 0)


@staff.put("/routes/{id}")
def update_route(id: int, payload: RouteInput, db: DB, request: Request):
    route = require(db, Route, id)
    check_version(route, payload)
    apply_route(route, payload)
    db.commit()
    from_thread.run_sync(
        request.app.state.hub.refresh_route, route.id, route.route_number, route.color, route.active
    )
    return route_data(route, bus_count(db, id))


@staff.delete("/routes/{id}", status_code=204)
def delete_route(id: int, db: DB):
    route = require(db, Route, id)
    if bus_count(db, id) or db.scalar(select(Alert.id).where(Alert.route_id == id).limit(1)):
        raise HTTPException(409, "Reassign the route's buses and alerts before deleting it.")
    db.delete(route)
    db.commit()


def route_info(route):
    if route is None:
        return {}
    return dict(
        routeId=route.id,
        routeNumber=route.route_number,
        routeName=route.name,
        routeColor=route.color,
    )


def bus_data(bus, positions):
    data = dict(
        id=bus.id,
        code=bus.code,
        active=bus.active,
        updatedAt=utc(bus.updated_at),
        version=bus.version,
        **route_info(bus.route),
    )
    if bus.active and bus.route.active and bus.code in positions:
        data["live"] = positions[bus.code]
    return data


@public.get("/buses")
def buses(request: Request, db: DB, page: int = 0, size: int = 20):
    page, size = min(2**31 - 1, max(0, page)), min(100, max(1, size))
    total = db.scalar(select(func.count(Bus.id)))
    pages = ceil(total / size)
    rows = db.scalars(
        select(Bus)
        .options(joinedload(Bus.route))
        .order_by(Bus.code)
        .offset(page * size)
        .limit(size)
    ).all()
    positions = from_thread.run_sync(request.app.state.hub.positions)
    return dict(
        content=[bus_data(b, positions) for b in rows],
        totalElements=total,
        totalPages=pages,
        page=page,
        size=size,
        first=page == 0,
        last=page + 1 >= pages,
    )


@public.get("/buses/live")
async def live(request: Request):
    return list(request.app.state.hub.positions().values())


@staff.get("/operations/live")
async def operations(request: Request):
    return list(request.app.state.hub.positions(staff=True).values())


@public.get("/buses/code/{code}/history")
async def history(code: str, request: Request):
    return request.app.state.hub.history(code)


@public.get("/buses/{id}")
def bus_by_id(id: int, request: Request, db: DB):
    return bus_data(require(db, Bus, id), from_thread.run_sync(request.app.state.hub.positions))


@staff.post("/buses", status_code=201)
def create_bus(payload: BusInput, db: DB, response: Response):
    bus = Bus(code=payload.code, active=payload.active, route=require(db, Route, payload.route_id))
    db.add(bus)
    db.commit()
    response.headers["Location"] = f"/api/v1/buses/{bus.id}"
    return bus_data(bus, {})


@staff.put("/buses/{id}")
def update_bus(id: int, payload: BusInput, db: DB, request: Request):
    bus = require(db, Bus, id)
    check_version(bus, payload)
    old_code = bus.code
    bus.code = payload.code
    if "active" in payload.model_fields_set:
        bus.active = payload.active
    bus.route = require(db, Route, payload.route_id)
    db.commit()
    from_thread.run_sync(request.app.state.hub.retire, old_code)
    return bus_data(bus, {})


@staff.delete("/buses/{id}", status_code=204)
def delete_bus(id: int, db: DB, request: Request):
    bus = require(db, Bus, id)
    if db.scalar(select(Account.id).where(Account.bus_id == id).limit(1)):
        raise HTTPException(409, "Unassign the driver before deleting this bus.")
    db.delete(bus)
    db.commit()
    from_thread.run_sync(request.app.state.hub.retire, bus.code)


def alert_data(alert):
    expires = utc(alert.expires_at) if alert.expires_at else None
    return dict(
        id=alert.id,
        title=alert.title,
        message=alert.message,
        severity=alert.severity,
        active=alert.active,
        live=alert.active and (expires is None or expires > now()),
        createdAt=utc(alert.created_at),
        expiresAt=expires,
        version=alert.version,
        **route_info(alert.route),
    )


def alerts_query():
    return select(Alert).options(joinedload(Alert.route)).order_by(Alert.created_at.desc())


@public.get("/alerts")
def alerts(db: DB):
    rows = db.scalars(
        alerts_query().where(
            Alert.active, (Alert.expires_at.is_(None)) | (Alert.expires_at > now())
        )
    )
    return [alert_data(a) for a in rows]


@staff.get("/alerts/all")
def all_alerts(db: DB):
    return [alert_data(a) for a in db.scalars(alerts_query())]


def save_alert(db, alert, payload):
    alert.route = require(db, Route, payload.route_id) if payload.route_id else None
    alert.title, alert.message = payload.title, payload.message
    alert.active, alert.severity = payload.active, payload.severity
    alert.expires_at = payload.expires_at.astimezone(UTC) if payload.expires_at else None
    db.add(alert)
    db.commit()
    return alert_data(alert)


@staff.post("/alerts", status_code=201)
def create_alert(payload: AlertInput, db: DB):
    return save_alert(db, Alert(), payload)


@staff.put("/alerts/{id}")
def update_alert(id: int, payload: AlertInput, db: DB):
    alert = require(db, Alert, id)
    check_version(alert, payload)
    return save_alert(db, alert, payload)


@staff.delete("/alerts/{id}", status_code=204)
def delete_alert(id: int, db: DB):
    db.delete(require(db, Alert, id))
    db.commit()
