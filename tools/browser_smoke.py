import os
import time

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
        # Isolate the auth test from third-party fonts, animation libraries and tile providers.
        context.route(
            "**/*",
            lambda route: (
                route.continue_() if route.request.url.startswith(origin + "/") else route.abort()
            ),
        )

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
        expect(rider.locator("#network-preview polyline")).to_have_count(4)
        rider.click("#expand-map")
        expect(rider.locator("#network-dialog")).to_be_visible()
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
        rider.click('.fav-btn[data-route="1"] >> nth=0')
        rider.click(".brand[data-page]")
        expect(rider.locator("#fav-strip")).to_contain_text("Route test")
        rider.click(".fav-remove")
        expect(rider.locator("#fav-strip")).to_be_hidden()
        rider.set_viewport_size({"width": 1280, "height": 800})
        print("Home search, map fallback, mobile menu, timetable and saved routes passed")
        rider.click('.nav-link[data-page="planner"]')
        rider.select_option("#planner-from", label="Ranjangaon Phata")
        rider.select_option("#planner-to", label="CSMSS")
        rider.click("#planner-go")
        expect(rider.locator("#journey-legs")).to_contain_text("CSMSS")
        rider.click('.nav-link[data-page="tracking"]')
        expect(rider.locator("#bus-list .bus-card:not(.skeleton-card)")).to_have_count(5)
        print("Public rider alerts, journey and fleet passed")
        driver = page("/driver")
        driver.fill("#username", "pilot1")
        driver.fill("#password", password)
        driver.click("#driver-login-form button")
        toggle = driver.locator("#visibility-toggle")
        expect(toggle).to_be_enabled()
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
        browser.close()
        assert not errors, errors


if __name__ == "__main__":
    with server_fixture() as (origin, password):
        exercise(origin, password)
