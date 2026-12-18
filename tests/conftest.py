import os
import secrets
import shutil

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.schema import CreateSchema, DropSchema

from citybus.__main__ import migrate, seed
from citybus.auth import hash_password
from citybus.config import Settings
from citybus.db import Account, Bus
from citybus.main import create_app

PASSPHRASE = "test only " + secrets.token_urlsafe(16)
ORIGIN = "http://localhost"


@pytest.fixture(scope="session")
def password_hash():
    return hash_password(PASSPHRASE, "test")


@pytest.fixture(scope="session")
def sqlite_template(tmp_path_factory):
    path = tmp_path_factory.mktemp("template") / "empty.db"
    migrate(f"sqlite:///{path}")
    return path


@pytest.fixture
def url(tmp_path, sqlite_template):
    postgres = os.environ.get("TEST_DATABASE_URL")
    if postgres:
        assert postgres.startswith("postgresql+psycopg://")
        engine = create_engine(postgres)
        schema = "citybus_test_" + secrets.token_hex(8)
        with engine.begin() as conn:
            conn.execute(CreateSchema(schema))
        try:
            url = engine.url.update_query_dict({"options": f"-csearch_path={schema}"})
            db = url.render_as_string(hide_password=False)
            migrate(db)
            yield db
        finally:
            with engine.begin() as conn:
                conn.execute(DropSchema(schema, cascade=True))
            engine.dispose()
    else:
        path = tmp_path / "db.sqlite3"
        shutil.copyfile(sqlite_template, path)
        yield f"sqlite:///{path}"


@pytest.fixture
def app(url, password_hash):
    app = create_app(Settings(url))
    with app.state.db.begin() as db:
        assert seed(db)
        assert not seed(db)
        assert not db.scalar(select(Account))
        for name, role, code in [
            ("admin", "ADMIN", None),
            ("driver1", "DRIVER", "bus-1"),
            ("driver2", "DRIVER", "bus-2"),
        ]:
            bus = db.scalar(select(Bus).where(Bus.code == code)) if code else None
            db.add(
                Account(
                    username=name,
                    display_name=name,
                    role=role,
                    bus=bus,
                    password_hash=password_hash,
                )
            )
    return app


@pytest.fixture
def client(app):
    with TestClient(app, base_url=ORIGIN) as client:
        yield client


def login(client, name, headers=None):
    response = client.post(
        "/api/v1/auth/login", headers=headers, json={"username": name, "password": PASSPHRASE}
    )
    assert response.status_code == 200, response.status_code
    return response


def token(client, name):
    return login(client, name).json()["accessToken"]


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def admin(client):
    return bearer(token(client, "admin"))


@pytest.fixture
def driver(client):
    return bearer(token(client, "driver1"))
