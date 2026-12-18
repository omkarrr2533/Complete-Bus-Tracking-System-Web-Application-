"""Operator commands. Passwords are read from the terminal, never CLI arguments."""

import argparse
import getpass
import json
from pathlib import Path

from alembic import command
from alembic.config import Config
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .auth import hash_password, revoke_account
from .config import Settings
from .db import Account, Bus, Route, database
from .fleet import apply_route
from .schemas import RouteInput, Username


def migrate(url):
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    config.attributes["database_url"] = url
    command.upgrade(config, "head")


def seed(db):
    if db.scalar(select(Route.id).limit(1)):
        return False
    data = json.loads(Path(__file__).with_name("network.json").read_text())
    routes = {}
    for raw in data["routes"]:
        route = Route()
        apply_route(route, RouteInput.model_validate(raw))
        db.add(route)
        routes[route.route_number] = route
    for code, number in data["buses"].items():
        db.add(Bus(code=code, route=routes[number], active=True))
    return True


def password(username):
    value = getpass.getpass("New passphrase (15–128 characters): ")
    if value != getpass.getpass("Confirm passphrase: "):
        raise ValueError("Passphrases do not match")
    return hash_password(value, username)


def manage(db, args):
    username = TypeAdapter(Username).validate_python(args.username).lower()
    user = db.scalar(select(Account).where(Account.username == username))
    if args.command == "create-user":
        if user:
            raise ValueError("Username already exists")
        if (args.role == "DRIVER") != bool(args.bus):
            raise ValueError(
                "Specify --bus only for drivers. Every new driver needs an assigned bus."
            )
        name = (args.name or username).strip()
        if not 1 <= len(name) <= 100:
            raise ValueError("Display name must be 1–100 characters")
        user = Account(username=username, display_name=name, role=args.role)
        db.add(user)
    elif not user:
        raise ValueError("Unknown account")
    else:
        revoke_account(db, user)

    if args.command in ("assign", "unassign") and user.role != "DRIVER":
        raise ValueError("Only drivers have assignments")
    if getattr(args, "bus", None):
        with db.no_autoflush:
            bus = db.scalar(select(Bus).where(Bus.code == args.bus))
        if not bus:
            raise ValueError("Unknown bus code")
        user.bus = bus
    if args.command == "unassign":
        user.bus = None
    elif args.command in ("create-user", "reset-password"):
        user.password_hash = password(username)
    elif args.command in ("enable", "disable"):
        user.enabled = args.command == "enable"


def main():
    parser = argparse.ArgumentParser(prog="python -m citybus")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init").add_argument(
        "--seed", action="store_true", help="Add the Aurangabad network"
    )
    for action in (
        "create-user",
        "reset-password",
        "enable",
        "disable",
        "assign",
        "unassign",
        "revoke",
    ):
        p = sub.add_parser(action)
        p.add_argument("username")
        if action == "create-user":
            p.add_argument("--role", required=True, type=str.upper, choices=["ADMIN", "DRIVER"])
            p.add_argument("--name")
            p.add_argument("--bus")
        elif action == "assign":
            p.add_argument("bus")
    args = parser.parse_args()
    settings = Settings.load()
    sessions = database(settings.database_url)
    try:
        if args.command == "init":
            migrate(settings.database_url)
            if args.seed:
                with sessions.begin() as db:
                    print("Network seeded." if seed(db) else "Existing network preserved.")
        else:
            with sessions.begin() as db:
                manage(db, args)
    except ValidationError:
        parser.error("Use a 1–50 character username starting with a letter or digit.")
    except IntegrityError:
        parser.error("Duplicate or conflicting record.")
    except ValueError as exc:
        parser.error(str(exc))
    finally:
        sessions.kw["bind"].dispose()
    print("Done.")


if __name__ == "__main__":
    main()
