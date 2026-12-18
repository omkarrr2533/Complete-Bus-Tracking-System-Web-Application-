# CityBus Tracker

Live bus tracking and journey planning for Aurangabad. The Python application serves the rider site, driver dashboard, administration console, REST API and WebSocket feed on one origin. The sample network has four routes, 67 stop entries at 55 distinct locations and five buses. Real positions appear when a driver shares GPS.

| Page | Access | What you can do |
| --- | --- | --- |
| `/` | Public | Browse routes and schedules, plan journeys, see live buses, crowding, ETAs and service notices |
| `/driver` | Driver | Share GPS for your assigned bus, report crowding and see colleagues on duty |
| `/admin` | Administrator | Manage routes, stops, buses and alerts, and monitor live operations |
| `/swagger-ui.html` | Development only | Explore the REST API |
| `/actuator/health` | Public | Check database connectivity |

## Run on Windows

Use Python 3.13 in a terminal at the repository root. For a new checkout, create the environment and install the dependencies.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

Initialize the database and provision staff. Run each account creation command only once. The terminal prompts for a private passphrase of 15–128 characters. Choose a different one for each person.

```powershell
.\.venv\Scripts\python.exe -m citybus init --seed
.\.venv\Scripts\python.exe -m citybus create-user admin --role ADMIN --name "Fleet Administrator"
.\.venv\Scripts\python.exe -m citybus create-user driver1 --role DRIVER --bus bus-1
```

Start the application. Use the same hostname in all browser tabs.

```powershell
.\.venv\Scripts\python.exe -m uvicorn citybus.main:app --host 127.0.0.1 --port 8081 --workers 1 --ws websockets-sansio --ws-max-size 4096 --no-access-log
```

Open [the rider site](http://127.0.0.1:8081/), [the driver dashboard](http://127.0.0.1:8081/driver) or [the admin console](http://127.0.0.1:8081/admin). To see a live bus, sign in as its driver, turn on **Share live GPS** and grant location permission. Keep the driver page open. Turning sharing off clears the public position and trace. A page reload leaves sharing off.

On Linux or macOS, use `python3.13 -m venv .venv`, then `source .venv/bin/activate` and replace `.\.venv\Scripts\python.exe` with `python`. The commands below assume that the environment is active.

## Routes and maps

Open **Home → Open map** to explore the full network or choose one route. Select a route name in **Routes** to see its ordered stops. In **Live tracking**, search by stop, route or bus and select a stop in the list to locate it. The trip planner also accepts clicks on stop markers.

| Route | Origin | Stops including CSMSS |
| --- | --- | ---: |
| 1 | Ranjangaon Phata | 11 |
| 2 | Fame Tapadia Signal | 23 |
| 3 | Chikalthana | 18 |
| 4 | Baliram Patil High School | 15 |

These are illustrative college routes. Confirm pickup points, permitted turns, travel directions and timings with the transport office before publishing. The planner assumes service in both directions and estimates distance and time from stored paths. For example, the sample journey from API Corner to Sutgirni Chowk changes from route 3 to route 4 at Seven Hills Signal.

The seed builds on this project's earlier stop lists (commit `1a1c48d`). Geographic references include [ASCDCL's junction inventory](https://aurangabadsmartcity.in/assets/career/Invitation_for_EOI_Final_16Jul2025.pdf), nearby MIT services through [Waluj](https://mit.asia/wp-content/uploads/2025/05/Regular-Shift-Route-5-Bajajnagar-Waluj-To-MIT.pdf) and [TV Centre](https://mit.asia/wp-content/uploads/2025/05/Regular-Shift-Route-3-TV-Center-To-MIT.pdf), and [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright) (ODbL). These references identify local landmarks. They do not confirm a CSMSS pickup.

For an existing sample installation, back up the database and run `python -m citybus update-network` using the same database settings as the server. Each route is upgraded only if its path and ordered stops still match the original seed. Custom paths and stops are skipped. The command preserves existing stop IDs, bus assignments, schedules, accounts and route names. Rerunning it is safe.

Leaflet 1.9.4 is bundled under `static/vendor/leaflet` with its license. The browser displays standard OpenStreetMap tiles without an API key. It requests optional driving geometry from OSRM using only published route waypoints. If tiles fail, the map keeps the route lines, stops and controls and offers **Retry**. If routing fails, the stored path remains visible. The browser caches only successful routing results for seven days. Loading the app and network data still requires the Python server.

For production, plan tile and routing capacity. Follow the [OpenStreetMap tile usage policy](https://operations.osmfoundation.org/policies/tiles/) and [OSRM demo server limits](https://github.com/Project-OSRM/osrm-backend/wiki/Demo-server). Browser throttling applies per page. Public servers provide no uptime guarantee. For higher traffic use dedicated services, update `static/maps.js` and `static/roads.js`, and allow the routing origin in the content security policy.

## Staff access

The seed command adds network data only. A server operator provisions accounts with the CLI. There is no public staff registration or default password. Both staff dashboards support changing passwords and signing out.

```bash
python -m citybus create-user driver2 --role DRIVER --bus bus-2 --name "Second Driver"
python -m citybus assign driver2 bus-3
python -m citybus revoke driver2
python -m citybus reset-password driver2
python -m citybus disable driver2
python -m citybus unassign driver2
python -m citybus enable driver2
```

Account changes revoke existing sessions. A driver needs an active assigned bus on an active route to log in and publish. Before deleting a bus, unassign or transfer every associated driver. Before deleting a route, move its buses and resolve linked alerts.

## Deployment

See [SYSTEM_DESIGN.md](SYSTEM_DESIGN.md) for the access rules, WebSocket protocol and capacity limits.

1. Provision a dedicated PostgreSQL database, backups and a separate least-privilege runtime user. Run migrations with a schema owner. Grant the runtime user access to the application tables and sequences.
2. Configure the environment in the hosting platform. Keep database credentials in its secret store.
3. Run `python -m citybus init` once per release. Add `--seed` only if the sample network is wanted. Seed skips a database that already contains routes. Create the first administrator in a private interactive terminal.
4. Start **one** Uvicorn worker behind a TLS reverse proxy. Bind the app to a private interface. Preserve the public Host header, replace client-supplied forwarding headers with verified values, send `X-Forwarded-Proto: https` and `X-Forwarded-For`, and support WebSocket upgrades at `/websocket`. Set the proxy idle timeout above 60 seconds. Redirect HTTP to HTTPS at the proxy.
5. Set a 256 KiB API body limit, connection limits and request rate limits at the proxy. Exclude credentials, cookies and journey coordinates from logs. Probe `/actuator/health` with the configured Host. Monitor availability, resource use and PostgreSQL backups.
6. Test sign-in, publishing, visibility, logout and recovery in staging. Use real devices to check geolocation, background behavior, coverage and external map providers before carrying passengers.

| Setting | Value |
| --- | --- |
| `CITYBUS_ENV` | `production` for deployment. Development accepts localhost and 127.0.0.1 only. |
| `CITYBUS_ORIGIN` | Required in production, e.g. `https://bus.example.org`. No path or wildcard. Leave unset locally. |
| `DATABASE_URL` | Required in production, e.g. `postgresql+psycopg://USER:PASSWORD@HOST/citybus?sslmode=verify-full` with an appropriate trust store. Development defaults to `sqlite:///data/citybus.sqlite3`. |
| `FORWARDED_ALLOW_IPS` | The IP address of your trusted proxy as seen by Uvicorn. Avoid `*`. Uvicorn defaults to loopback. |
| `CITYBUS_SESSION_MINUTES` | Optional absolute lifetime, 5–1440 minutes. Default 480. |

### Container

The image runs as an unprivileged user with production settings. The examples assume an existing PostgreSQL service and a private, untracked `.env` file containing the settings above. Docker passes this file to the process. Direct Python commands read the process environment.

```bash
docker build -t citybus .
docker run --rm --env-file .env citybus python -m citybus init --seed
docker run --rm -it --env-file .env citybus python -m citybus create-user admin --role ADMIN
docker run --rm --env-file .env -p 127.0.0.1:8081:8081 citybus
```

### Upgrading from Spring Boot

The Python service uses a new schema. Back up the old H2 files and export any custom routes, stops, fleet and alerts before cutover. `init --seed` restores the repository's network only. For a custom network, initialize without seeding, recreate routes first, then map the returned route IDs when importing buses and alerts through the admin APIs. Recreate staff with new passwords and assignments. The old JWTs, H2 console and demo logins are retired. Take a backup before each schema change. Keep the earlier service and data isolated for rollback.

## Verification

```bash
python -m pytest -q
alembic check
ruff check citybus migrations tests tools
ruff format --check citybus migrations tests tools
python -m tools.loadtest --riders 30 --workers 4 --seconds 10
```

The suite uses temporary SQLite databases by default. Set `TEST_DATABASE_URL` to a dedicated `postgresql+psycopg://` test database with schema creation rights to exercise PostgreSQL. Each test creates and drops its own randomly named schema.

For the browser smoke test, install Chrome and run the following commands. The test uses a temporary database, a fresh browser context and simulated GPS. It blocks third-party resources to test the fallback UI independently of map providers.

```bash
python -m pip install playwright==1.60.0
python -m tools.browser_smoke
```

The local load test starts its own temporary server and exercises five driver sockets, rider subscriptions and concurrent route and journey queries. CI runs Python checks, both database suites, a Chrome smoke test and an image build.
