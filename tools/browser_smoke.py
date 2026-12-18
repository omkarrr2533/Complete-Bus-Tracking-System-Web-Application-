import os
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from .local_server import server_fixture


def exercise(origin, password):
    errors = []
    with sync_playwright() as browser_api:
        browser = browser_api.chromium.launch(channel=os.getenv("BROWSER_CHANNEL", "chrome"))
        context = browser.new_context(
            geolocation={"latitude": 19.85, "longitude": 75.21},
            permissions=["geolocation"],
            service_workers="block",
        )
        context.set_default_timeout(7000)
        # Keep the same handler while maps resize and requests are in flight.
        tile = Path(__file__).parents[1] / "static/vendor/leaflet/images/marker-shadow.png"
        image = tile.read_bytes()
        tiles_online = False
        requested_tiles = []

        def intercept(route):
            url = route.request.url
            if url.startswith(origin + "/"):
                route.continue_()
            elif tiles_online and url.startswith("https://tile.openstreetmap.org/"):
                requested_tiles.append(route.request)
                route.fulfill(body=image, content_type="image/png")
            else:
                route.abort()

        context.route("**/*", intercept)

        def page(path):
            tab = context.new_page()
            tab.on("pageerror", lambda error: errors.append(str(error)))
            tab.goto(origin + path)
            return tab

        admin = page("/admin")
        admin.fill("#admin-username", "operator")
        admin.fill("#admin-password", password)
        admin.click("#admin-login-btn")
        expect(admin.locator("#stat-routes")).to_have_text("4")
        admin.reload()
        expect(admin.locator("#stat-buses")).to_have_text("5")
        admin.click('[data-section="routes"]')
        admin.click('[data-edit-route="1"]')
        admin.fill('#route-form [name="name"]', "Route test")
        admin.click("#route-save-btn")
        expect(admin.locator("#routes-admin-body")).to_contain_text("Route test")
        admin.click('[data-section="fleet"]')
        admin.click('[data-edit-bus="5"]')
        admin.fill('#bus-form [name="code"]', "bus-55")
        admin.click("#bus-save-btn")
        expect(admin.locator("#fleet-admin-body")).to_contain_text("BUS-55")
        admin.click('[data-section="alerts"]')
        admin.click("#add-alert-btn")
        admin.fill('#alert-form [name="title"]', "Temporary detour")
        admin.fill('#alert-form [name="message"]', "Use the east gate.")
        admin.click("#alert-save-btn")
        expect(admin.locator("#alerts-admin-body")).to_contain_text("Temporary detour")
        print("Admin login, reload, route edit, bus edit and publishing passed")
        rider = page("/")
        expect(rider.locator("#alerts-banner")).to_contain_text("Temporary detour")
        expect(rider.locator(".departure")).to_have_count(4)
        assert "Bajrang Chowk" in rider.evaluate("citybusChatbot.analyzeIntent('route 4 stops')")
        assert "GPS is currently off" in rider.evaluate("citybusChatbot.analyzeIntent('bus 1')")
        expect(rider.locator("#network-preview polyline")).to_have_count(4)
        rider.click("#expand-map")
        expect(rider.locator("#network-dialog")).to_be_visible()
        expect(rider.locator("#home-map .network-line")).to_have_count(4)
        expect(rider.locator("#home-map .network-stop")).to_have_count(55)
        retry = rider.locator("#home-map .map-retry")
        expect(retry).to_be_visible()
        rider.select_option("#network-route", "2")
        expect(rider.locator("#home-map .network-line")).to_have_count(1)
        expect(rider.locator("#home-map .network-stop")).to_have_count(23)
        rider.select_option("#network-route", "")
        expect(rider.locator("#home-map .network-stop")).to_have_count(55)
        expect(retry).to_be_visible()

        # Exercise recovery with an image fixture, without making real tile requests.
        tiles_online = True
        retry.click()
        expect(rider.locator("#home-map img.leaflet-tile-loaded").first).to_be_visible()
        expect(retry).to_be_hidden()
        assert requested_tiles and all("?" not in req.url for req in requested_tiles)
        assert requested_tiles[0].headers.get("referer") == origin + "/"
        rider.set_viewport_size({"width": 390, "height": 844})
        rider.wait_for_function("""() => {
            const map = document.querySelector('#home-map').getBoundingClientRect();
            const dots = [...document.querySelectorAll('#home-map .network-stop')];
            return map.width < 390 && dots.length === 55 && dots.every(dot => {
                const rect = dot.getBoundingClientRect();
                return rect.width > 0 && rect.left >= map.left && rect.right <= map.right
                    && rect.top >= map.top && rect.bottom <= map.bottom;
            });
        }""")
        rider.set_viewport_size({"width": 1280, "height": 800})
        tiles_online = False
        rider.click("#close-map")
        rider.fill("#origin", "CSMSS")
        rider.fill("#destination", "Ranjangaon Phata")
        rider.click("#swap")
        rider.click("#trip-search [type=submit]")
        expect(rider.locator("#journey-legs")).to_contain_text("Ranjangaon Phata")
        expect(rider.locator("#planner-to option:checked")).to_have_text("CSMSS")
        rider.click('.nav-link[data-page="home"]')
        rider.set_viewport_size({"width": 390, "height": 844})
        rider.click("#dark-mode-toggle")
        expect(rider.locator("html")).to_have_attribute("data-theme", "dark")
        rider.click("#dark-mode-toggle")
        rider.click("#menu-toggle")
        rider.click('.nav-link[data-page="schedule"]')
        rider.click('.schedule-filter-btn[data-route="1"]')
        rider.click('.schedule-card[data-route="1"] summary')
        times = rider.locator('.schedule-card[data-route="1"] li')
        expect(times).to_have_count(65)
        expect(times.last).to_have_text("10:00 PM")
        assert rider.evaluate("document.documentElement.scrollWidth <= innerWidth")
        rider.click(".brand[data-page]")
        rider.click('.departure[data-departure="1"]')
        expect(rider.locator("#tracking")).to_be_visible()
        expect(rider.locator("#ladder-body .ladder-stop")).to_have_count(11)
        rider.locator(".ladder-stop").filter(has_text="More Chowk").click()
        expect(rider.locator("#tracking-map .leaflet-popup")).to_contain_text("More Chowk")
        rider.click("#ladder-close")
        expect(rider.locator("#tracking-map .network-line")).to_have_count(4)
        rider.click('.fav-btn[data-route="1"] >> nth=0')
        rider.click(".brand[data-page]")
        expect(rider.locator("#fav-strip")).to_contain_text("Route test")
        rider.click(".fav-remove")
        expect(rider.locator("#fav-strip")).to_be_hidden()
        rider.set_viewport_size({"width": 1280, "height": 800})
        print("Home search, map fallback, mobile menu, timetable and saved routes passed")
        rider.click('.nav-link[data-page="planner"]')
        expect(rider.locator("#planner-map .network-stop")).to_have_count(55)
        rider.locator("#planner-map .network-stop").nth(4).click()
        expect(rider.locator("#planner-from option:checked")).to_have_text("More Chowk")
        rider.select_option("#planner-from", label="API Corner")
        rider.select_option("#planner-to", label="Sutgirni Chowk")
        rider.click("#planner-go")
        expect(rider.locator("#journey-legs")).to_contain_text("Seven Hills Signal")
        expect(rider.locator("#planner-map .journey-line")).to_have_count(2)
        rider.select_option("#planner-from", label="Ranjangaon Phata")
        rider.select_option("#planner-to", label="CSMSS")
        rider.click("#planner-go")
        expect(rider.locator("#journey-legs")).to_contain_text("CSMSS")
        rider.click('.nav-link[data-page="tracking"]')
        expect(rider.locator("#bus-list .bus-card:not(.skeleton-card)")).to_have_count(5)
        expect(rider.locator("#planner-map .journey-line")).to_have_count(1)
        rider.fill("#route-search", "SBOA")
        expect(rider.locator("#bus-list .bus-card:visible").first).to_have_attribute(
            "data-route-id", "2"
        )
        expect(rider.locator('#bus-list .bus-card[data-route-id="1"]:visible')).to_have_count(0)
        rider.fill("#route-search", "")
        rider.click('.nav-link[data-page="routes"]')
        rider.click('[data-show-route="3"]')
        expect(rider.locator("#ladder-body .ladder-stop")).to_have_count(18)
        rider.click("#ladder-close")
        print("Public rider alerts, journey, route selection, map recovery and fleet passed")
        driver = page("/driver")
        driver.fill("#username", "pilot1")
        driver.fill("#password", password)
        driver.click("#driver-login-form button")
        toggle = driver.locator("#visibility-toggle")
        expect(toggle).to_be_enabled()
        expect(driver.locator("#driver-map .network-line")).to_have_count(1)
        expect(driver.locator("#driver-map .network-stop")).to_have_count(11)
        expect(toggle).not_to_be_checked()
        driver.click(".toggle-slider")
        expect(driver.locator("#sharing-status")).to_have_text("Sharing live GPS")
        driver.click('[data-level="FULL"]')

        def live():
            return context.request.get(origin + "/api/v1/buses/live").json()

        for _ in range(40):
            if live() and live()[0].get("occupancy") == "FULL":
                break
            time.sleep(0.1)
        assert live()[0]["busId"] == "bus-1" and live()[0]["occupancy"] == "FULL"
        assert "driverId" not in live()[0]
        expect(rider.locator('.bus-card[data-bus-id="bus-1"] .bus-status')).to_contain_text("Live")
        driver.click(".toggle-slider")
        expect(rider.locator('.bus-card[data-bus-id="bus-1"] .bus-status')).to_contain_text(
            "Offline"
        )
        for _ in range(40):
            if not live():
                break
            time.sleep(0.1)
        assert not live()
        print("Driver login, GPS, occupancy and privacy passed")
        driver.click("#logout-btn")
        expect(driver.locator("#driver-login-form")).to_be_visible()
        admin.click("#change-password")
        admin.fill("[name=currentPassword]", password)
        admin.fill("[name=newPassword]", password + "!")
        admin.fill("[name=confirmPassword]", password + "!")
        admin.click("#password-dialog [type=submit]")
        expect(admin.locator("#admin-login-form")).to_be_visible()
        assert not context.cookies()
        admin.fill("#admin-username", "operator")
        admin.fill("#admin-password", password + "!")
        admin.click("#admin-login-btn")
        expect(admin.locator("#stat-routes")).to_have_text("4")
        admin.click("#admin-logout")
        expect(admin.locator("#admin-login-form")).to_be_visible()
        assert not context.cookies()
        print("Staff logout, admin password rotation and re-login passed")
        context.close()
        browser.close()
        assert not errors, errors


if __name__ == "__main__":
    with server_fixture() as (origin, password):
        exercise(origin, password)
