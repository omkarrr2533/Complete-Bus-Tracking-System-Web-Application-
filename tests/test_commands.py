import json
import sys
from pathlib import Path

import pytest
from conftest import PASSPHRASE
from sqlalchemy import select

from citybus.__main__ import main, seed, update_network
from citybus.db import Account, Bus, Route, Stop, database


def test_operator_commands(url, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setattr("getpass.getpass", lambda prompt: PASSPHRASE)

    def command(*args):
        monkeypatch.setattr(sys, "argv", ["citybus", *args])
        main()

    command("init", "--seed")
    command("create-user", "Owner", "--role", "admin")
    command("create-user", "staff", "--role", "driver", "--bus", "bus-1")
    with pytest.raises(SystemExit):
        command("create-user", "unknown", "--role", "driver", "--bus", "bus-10")
    with pytest.raises(SystemExit):
        command("assign", "owner", "bus-2")
    command("disable", "staff")
    command("assign", "staff", "bus-2")
    sessions = database(url)
    with sessions() as db:
        staff = db.scalar(select(Account).where(Account.username == "staff"))
        assert not staff.enabled and staff.bus.code == "bus-2"
    command("enable", "staff")
    command("reset-password", "staff")
    command("unassign", "staff")
    with sessions() as db:
        staff = db.scalar(select(Account).where(Account.username == "staff"))
        assert staff.enabled and staff.bus is None
    sessions.kw["bind"].dispose()


def test_network_upgrade_preserves_customizations_and_ids(url):
    old = json.loads((Path(__file__).parents[1] / "citybus/original_routes.json").read_text())
    sessions = database(url)
    with sessions.begin() as db:
        seed(db)
        for route in db.scalars(select(Route)):
            original = old[str(route.route_number)]
            route.path = original["path"]
            route.stops = [
                Stop(position=i, name=name, lat=lat, lng=lng)
                for i, (name, lat, lng) in enumerate(original["stops"])
            ]
            if route.route_number == 1:
                route.frequency_minutes = 34
            if route.route_number == 2:
                route.stops[0].name = "Custom pickup"
            if route.route_number == 3:
                route.path = route.path + [[19.84, 75.31]]
    with sessions.begin() as db:
        bus = db.scalar(select(Bus).where(Bus.code == "bus-1"))
        before = (bus.id, bus.route_id, bus.route.stops[-1].id, bus.route.version)
        assert update_network(db) == [1, 4]
    with sessions.begin() as db:
        assert not update_network(db)
        bus = db.scalar(select(Bus).where(Bus.code == "bus-1"))
        assert (bus.id, bus.route_id, bus.route.stops[-1].id) == before[:3]
        assert bus.route.version == before[3] + 1
        assert len(bus.route.stops) == 11 and bus.route.frequency_minutes == 34
        assert (
            db.scalar(select(Route).where(Route.route_number == 2)).stops[0].name == "Custom pickup"
        )
        assert db.scalar(select(Route).where(Route.route_number == 3)).path[-1] == [19.84, 75.31]
    sessions.kw["bind"].dispose()
