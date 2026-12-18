# CityBus system design

## Runtime and data ownership

One FastAPI process serves the three web pages, versioned HTTP routes and WebSocket endpoint. Deploy one worker and one replica. The in-memory driver registry, subscriptions, message queues and login limits are local to that process. Multiple workers would give riders incomplete live views and inconsistent throttling.

| Component | Responsibility |
| --- | --- |
| `citybus/main.py` | Application startup, allowed hosts, request limits, response headers, errors, health and metrics |
| `citybus/auth.py` | Credential verification, login throttling, session issuance, authorization, revocation and password changes |
| `citybus/db.py`, `migrations/` | SQLAlchemy models, foreign keys, version checks and Alembic migrations |
| `citybus/fleet.py`, `citybus/schemas.py` | Routes, ordered stops, fleet, alerts and request validation |
| `citybus/tracking.py` | Socket authorization, snapshots, crowding, traces, measured speeds and proximity events |
| `citybus/planner.py` | Stop graph, path projection and journey reconstruction |
| `citybus/__main__.py`, `citybus/network.json` | Operator commands and optional network fixture |
| `static/` | Rider, driver and admin clients. All data access checks run on the server. |

The relational database holds routes, ordered stops, buses, alerts, accounts and session digests. Route paths are ordered JSON coordinate pairs. Each bus references one route. Drivers have at most one assigned bus. Multiple drivers may cover different shifts on one bus. The newest authorized socket replaces any previous publisher for that bus. The outgoing socket receives code 4409.

The database enforces uniqueness and assignment references. Updates accept an optional `version` returned by the API. The admin forms send it to detect stale edits. SQLAlchemy also compares versions at write time. Conflicts return HTTP 409. The initial migration is `0001`. Review future migrations before applying them to production.

## Authentication

A server operator creates accounts and assigns roles. Browsers sign in through `POST /api/v1/auth/login` with a JSON username and password. Passwords are verified with Argon2id. A dummy hash check covers unknown accounts. The process caps concurrent hash operations at four. A rolling one-minute window permits 30 attempts per source IP and 10 per normalized username, including password changes. Configure the trusted reverse proxy correctly so the application receives the real client IP.

Each successful login creates a random 256-bit token. The database stores its SHA-256 digest, account ID, account version, channel and absolute expiry. Requests check expiry and current account state. Login responses and API data use `Cache-Control: no-store`. The service worker bypasses API and metrics calls.

- The dashboards select a portal with `X-CityBus-Portal: ADMIN` or `DRIVER`. The server validates the selected role against the account. The resulting host-only HttpOnly cookie is separate for each portal, with SameSite Strict and a root path. Production adds Secure and the `__Host-` prefix. Browser writes require a matching Origin and the custom portal header. Cross-origin API access is disabled.
- Programmatic clients omit the portal header. The login response includes `accessToken`, `tokenType` and `expiresInSeconds`. Send `Authorization: Bearer <accessToken>` on subsequent calls. The token is opaque. Browser cookies and API bearer credentials cannot be substituted for each other.
- `GET /api/v1/auth/me` returns the authenticated profile. `POST /api/v1/auth/logout` revokes one session. `POST /api/v1/auth/password` takes `currentPassword` and `newPassword`, then revokes all sessions. Both successful writes return 204. The operator can also revoke access from the CLI.
- Anonymous or expired sessions receive 401. Insufficient privileges receive 403. Login throttling returns 429 with `Retry-After`. Validation returns 400 and a `fieldErrors` list. Unsupported content types return 415. Errors include `status`, `error`, `message`, `path` and `timestamp`.

## Authorization matrix

The dashboard URLs serve public sign-in shells. Loading a shell or changing HTML grants no permission. Authorization is enforced on HTTP endpoints and on driver messages.

| Operation | Public | Driver | Admin |
| --- | --- | --- | --- |
| Read routes, buses, visible traces, live alerts and journey plans | Yes | Yes | Yes |
| Read own profile, change own password and log out | No | Yes | Yes |
| Publish GPS, change visibility or report crowding | No | Assigned active bus only | No |
| Request a list of other active drivers via WebSocket | No | Yes | No |
| Read driver identities through `/operations/live`, all alerts or metrics | No | No | Yes |
| Create, update or delete routes, buses and alerts | No | No | Yes |
| Create staff accounts or change assignments | Server operator CLI only | Server operator CLI only | Server operator CLI only |

## HTTP API

Paths below are relative to `/api/v1`. See the development OpenAPI page for request models. All coordinates use latitude followed by longitude.

| Method | Path | Result |
| --- | --- | --- |
| GET | `/routes`, `/routes/{id}` | Network or one route, including path, stops, interval and bus count |
| GET | `/buses?page=0&size=20`, `/buses/{id}` | Fleet page or one bus with available telemetry. Size is capped at 100. |
| GET | `/buses/live`, `/buses/code/{code}/history` | Currently visible positions or a short trace for one visible bus |
| GET | `/journeys?fromLat=19.851408&fromLng=75.209897&toLat=19.832516&toLng=75.290357` | Walking and riding legs with duration, distance, geometry and transfers |
| GET | `/alerts`, `/alerts/all` | Live notices or the full admin list |
| GET | `/operations/live` | Visible buses with driver identities |
| POST | `/routes`, `/buses`, `/alerts` | Create a resource and return 201 |
| PUT, DELETE | `/routes/{id}`, `/buses/{id}`, `/alerts/{id}` | Replace a resource or delete it with 204 |

`/actuator/health` checks the routes table. `/actuator/info` returns the application name and version. `/actuator/metrics` reports worker-local rider, driver, bus and message counts.

## WebSockets and privacy

Use `/websocket` on the application host. Every message has `type` and `data`. Browser handshakes must come from the allowed origin. Production requires WSS. Cookie-based driver registration requires an Origin. An API client can send a bearer session in the registration frame. Keep credentials out of URLs.

```json
{"type":"user-register","data":{}}
{"type":"subscribe-route","data":{"routeNumber":1}}
{"type":"track-bus","data":{"busId":"bus-1"}}
{"type":"user-location","data":{"coords":[19.85,75.21]}}
```

Riders receive `active-buses` on registration and every ten seconds. A subscription filters incremental location and occupancy updates. A null route number restores all routes. A rider following a bus within 500 metres receives a proximity alert at most once every two minutes. Rider coordinates stay in the connected peer's memory.

```json
{"type":"driver-register","data":{}}
{"type":"driver-visibility","data":{"visible":true}}
{"type":"driver-location","data":{"coords":[19.85,75.21],"accuracy":12}}
{"type":"driver-occupancy","data":{"level":"LOW"}}
```

Wait for `driver-registered` before publishing. Non-browser clients supply `data.token` in the first frame. Driver identity, route and vehicle come from the session's database assignment. Each driver command rechecks the session and assignment. A periodic check covers idle sockets. Logout and password changes remove matching connections. Revocation through the CLI takes effect on the next operation or periodic check.

GPS fixes remain in a 60-point memory buffer. The server timestamps each fix. Rolling speed ignores intervals under 500 ms, requires at least three seconds of samples and caps estimates at 120 km/h. Turning visibility off clears the trace and removes the bus from public feeds. Hidden fixes are discarded. The public feed omits driver usernames. Clients can still record any position already made public.

Clients send `ping` every 30 seconds. The server expires idle clients and stale fixes after two minutes, limits incoming messages to 100 per ten seconds per connection and disconnects slow consumers using bounded outgoing queues. Code 4401 indicates invalid authorization, 4403 indicates an assignment change and 4409 indicates replacement by a newer driver connection.

## Planner and deployment limits

The planner projects each stop onto its route polyline. Ride edges connect consecutive stops in both directions. Transfers connect stops on different routes within 400 metres. For both ends it considers up to ten stops within 1.5 km. Dijkstra minimizes expected elapsed time including half a service interval when boarding, 24 seconds of dwell per stop, walking at 4.5 km/h and travel at 20 km/h. Walking can win on trips up to 2 km. Active route versions invalidate the cached graph. Transfer construction is quadratic in the number of stops.

The planner assumes symmetric service and estimates expected waits. It does not validate departures against the service clock, live delays or a timetable feed. Maps use third-party libraries and tiles. The road-snapping client may send route waypoints to an external routing service. Review provider terms, capacity and privacy before public rollout.

A restart clears live state. Persistent sessions remain valid until revoked or expired. For multiple replicas, introduce a shared live registry, event delivery between workers, distributed rate limits and cross-worker revocation before increasing replica count. Browser geolocation depends on user permission, device power management and foreground operation. Verify those conditions in a field trial.
