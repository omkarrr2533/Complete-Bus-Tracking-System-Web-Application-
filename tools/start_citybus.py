"""Launch the development site on loopback and open it once it is ready."""

import argparse
import asyncio
import socket
import webbrowser
from urllib.request import ProxyHandler, build_opener

import uvicorn

from citybus.__main__ import migrate
from citybus.config import Settings


def local_socket():
    for port in (8081, 8082):
        sock = socket.socket()
        try:
            sock.bind(("127.0.0.1", port))
            return sock
        except OSError:
            sock.close()
    raise SystemExit("Ports 8081 and 8082 are both unavailable.")


def verify(url):
    client = build_opener(ProxyHandler({}))
    for path in ("actuator/health", "", "admin", "driver"):
        with client.open(url + path, timeout=8) as response:
            print(response.status, url + path, flush=True)


async def launch(check):
    settings = Settings.load()
    if settings.production:
        raise SystemExit("Use the production startup instructions in README.md.")
    migrate(settings.database_url)
    with local_socket() as sock:
        url = f"http://127.0.0.1:{sock.getsockname()[1]}/"
        config = uvicorn.Config(
            "citybus.main:app", ws="websockets-sansio", ws_max_size=4096, access_log=False
        )
        server = uvicorn.Server(config)
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started and not task.done():
                await asyncio.sleep(0.1)
            if not server.started:
                await task
                raise SystemExit("Server did not start.")
            await asyncio.to_thread(verify, url)
            if not check:
                print(f"CityBus is running at {url}  Press Ctrl+C to stop.", flush=True)
                await asyncio.to_thread(webbrowser.open, url)
                await task
        finally:
            server.should_exit = True
            await task


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="Check the server and exit")
    try:
        asyncio.run(launch(parser.parse_args().check))
    except KeyboardInterrupt:
        pass
