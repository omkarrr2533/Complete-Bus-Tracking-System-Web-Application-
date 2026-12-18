"""Exercise REST and WebSockets against a temporary loopback-only instance."""

import argparse
import asyncio
import json
import time
from contextlib import AsyncExitStack
from statistics import median

import httpx
from websockets.asyncio.client import connect

from .local_server import server_fixture


async def run(origin, password, riders, workers, seconds):
    url = origin.replace("http:", "ws:") + "/websocket"
    paths = [
        "/api/v1/routes",
        "/api/v1/journeys?fromLat=19.851408&fromLng=75.209897&toLat=19.832516&toLng=75.290357",
    ]
    latencies = {path: [] for path in paths}
    async with AsyncExitStack() as resources:
        http = await resources.enter_async_context(
            httpx.AsyncClient(base_url=origin, trust_env=False)
        )

        async def open_socket(kind, data):
            ws = await resources.enter_async_context(connect(url, proxy=None))
            await ws.recv()
            await ws.send(json.dumps(dict(type=kind + "-register", data=data)))
            if json.loads(await ws.recv())["type"] != kind + "-registered":
                raise RuntimeError("Registration failed")
            return ws

        clients = await asyncio.gather(*(open_socket("user", {}) for _ in range(riders)))
        drivers = []
        for n in range(1, 6):
            result = await http.post(
                "/api/v1/auth/login", json={"username": f"pilot{n}", "password": password}
            )
            drivers.append(
                await open_socket(
                    "driver", {"token": result.raise_for_status().json()["accessToken"]}
                )
            )

        end = time.monotonic() + seconds

        async def listen(ws):
            count = 0
            while time.monotonic() < end:
                try:
                    msg = await asyncio.wait_for(ws.recv(), max(0, end - time.monotonic()))
                except TimeoutError:
                    break
                count += json.loads(msg)["type"] == "bus-location-update"
            return count

        async def broadcast(ws):
            while time.monotonic() < end:
                await ws.send(
                    json.dumps(dict(type="driver-location", data=dict(coords=[19.85, 75.21])))
                )
                while (
                    json.loads(await asyncio.wait_for(ws.recv(), 5))["type"]
                    != "location-acknowledged"
                ):
                    pass
                await asyncio.sleep(1)

        async def rest():
            while time.monotonic() < end:
                for path in paths:
                    before = time.perf_counter()
                    (await http.get(path)).raise_for_status()
                    latencies[path].append((time.perf_counter() - before) * 1000)

        results = await asyncio.gather(
            *(listen(ws) for ws in clients),
            *(broadcast(ws) for ws in drivers),
            *(rest() for _ in range(workers)),
        )
        print(f"GPS deliveries: {sum(results[:riders])} to {riders} riders from 5 drivers")
        if min(results[:riders]) == 0:
            raise RuntimeError("At least one rider received no locations")
        for path, samples in latencies.items():
            samples.sort()
            print(
                f"{path.split('?')[0]}: n={len(samples)}, p50={median(samples):.1f}ms, p95={samples[int(0.95 * len(samples))]:.1f}ms"
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--riders", type=int, default=30)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--seconds", type=int, default=10)
    args = parser.parse_args()
    if min(args.riders, args.workers, args.seconds) < 1:
        parser.error("Counts and duration must be positive")
    with server_fixture() as (origin, password):
        asyncio.run(run(origin, password, **vars(args)))
