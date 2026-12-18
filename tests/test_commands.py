import sys

import pytest
from conftest import PASSPHRASE
from sqlalchemy import select

from citybus.__main__ import main
from citybus.db import Account, database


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
