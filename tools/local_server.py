"""End-to-end staff login and GPS smoke test with an isolated DB and simulated GPS."""

import secrets
import socket
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import uvicorn
from sqlalchemy import select

from citybus.__main__ import migrate, seed
from citybus.auth import hash_password
from citybus.config import Settings
from citybus.db import Account, Bus
from citybus.main import create_app


@contextmanager
def server_fixture():
    with tempfile.TemporaryDirectory() as folder, socket.socket() as sock:
        url = f"sqlite:///{Path(folder) / 'test.db'}"
        migrate(url)
        app = create_app(Settings(url))
        password = secrets.token_urlsafe(20)
        with app.state.db.begin() as db:
            seed(db)
            hashed = hash_password(password, "operator")
            db.add(
                Account(
                    username="operator",
                    display_name="Test Admin",
                    role="ADMIN",
                    password_hash=hashed,
                )
            )
            for bus in db.scalars(select(Bus)).all():
                db.add(
                    Account(
                        username="pilot" + str(bus.id),
                        display_name="Test Driver",
                        role="DRIVER",
                        bus=bus,
                        password_hash=hashed,
                    )
                )
        sock.bind(("127.0.0.1", 0))
        config = uvicorn.Config(app, log_level="warning", ws="websockets-sansio", ws_max_size=4096)
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            yield f"http://127.0.0.1:{sock.getsockname()[1]}", password
        finally:
            server.should_exit = True
            thread.join(timeout=10)
