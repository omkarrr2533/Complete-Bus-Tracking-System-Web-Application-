// Rider home. The same network and departure clock feed the planner and bus list.
(() => {
    'use strict';
    const $ = id => document.getElementById(id);
    const menu = $('menu');
    const staff = document.querySelector('.staff-links');
    const toggle = $('menu-toggle');

    function showMenu(open) {
        menu.classList.toggle('open', open);
        toggle.setAttribute('aria-expanded', String(open));
    }

    toggle.addEventListener('click', () => showMenu(!menu.classList.contains('open')));
    document.addEventListener('click', event => {
        if (!toggle.contains(event.target)) showMenu(false);
        if (!staff.contains(event.target)) staff.open = false;
    });
    document.addEventListener('keydown', event => {
        if (event.key !== 'Escape') return;
        if (staff.open) staff.querySelector('summary').focus();
        if (menu.classList.contains('open')) toggle.focus();
        showMenu(false);
        staff.open = false;
    });

    const origin = $('origin');
    const destination = $('destination');
    const locationName = 'My current location';
    const stops = new Map();
    const normalize = name => name.trim().toLowerCase();

    function loadStops(routes) {
        $('origin-stops').append(new Option(locationName, locationName));
        const allStops = routes.flatMap(([, route]) => route.stops);
        for (const stop of allStops.sort((a, b) => a.name.localeCompare(b.name))) {
            const key = normalize(stop.name);
            if (stops.has(key)) continue;
            stops.set(key, stop.coords.join(','));
            $('origin-stops').append(new Option(stop.name, stop.name));
            $('destination-stops').append(new Option(stop.name, stop.name));
        }
    }

    function clearValidation() {
        origin.setCustomValidity('');
        destination.setCustomValidity('');
    }

    $('trip-search').addEventListener('input', clearValidation);
    $('swap').addEventListener('click', () => {
        clearValidation();
        const from = origin.value === locationName ? '' : origin.value;
        [origin.value, destination.value] = [destination.value, from];
        (origin.value ? destination : origin).focus();
    });
    $('trip-search').addEventListener('submit', event => {
        event.preventDefault();
        clearValidation();
        const from = normalize(origin.value) === normalize(locationName)
            ? 'my-location' : stops.get(normalize(origin.value));
        const to = stops.get(normalize(destination.value));
        if (!from) origin.setCustomValidity('Choose a starting stop from the list.');
        if (!to) destination.setCustomValidity('Choose a destination from the list.');
        if (from && from === to) destination.setCustomValidity('Choose a different destination.');
        if (!event.target.reportValidity()) return;
        document.dispatchEvent(new CustomEvent('planjourney', { detail: { from, to } }));
    });

    $('find-nearest').addEventListener('click', initNearestRoute);
    $('departures').addEventListener('click', event => {
        const row = event.target.closest('[data-departure]');
        if (!row) return;
        switchToPage('tracking');
        selectBusRoute(row.dataset.departure, null);
    });

    function renderDepartures(routes) {
        const departures = routes.map(([id, route]) => ({
            id, route, next: nextDepartures(route, 1)[0]
        }));
        departures.sort((a, b) => {
            if (a.next && b.next) return a.next.inMin - b.next.inMin;
            if (!a.next && !b.next) return a.route.firstBus.localeCompare(b.route.firstBus);
            return a.next ? -1 : 1;
        });
        const focused = document.activeElement?.dataset.departure;
        $('departures').innerHTML = departures.slice(0, 4).map(({ id, route, next }) => {
            const start = route.stops[0].name;
            const end = route.stops.at(-1).name;
            const time = next?.label || formatTime12h(route.firstBus);
            const when = !next ? 'Tomorrow' : next.inMin ? `In ${next.inMin} min` : 'Due now';
            return `<button class="departure" data-departure="${id}" title="Track route ${id}">
                <span class="route-chip" style="--chip-color:${route.color}">${id.padStart(2, '0')}</span>
                <span class="route-name">${escapeHtml(start)}<small>To ${escapeHtml(end)}</small></span>
                <span class="depart-time">${time}<small>${when}</small></span>
                <svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="m9 5 7 7-7 7"/></svg>
            </button>`;
        }).join('') || 'No departures are scheduled.';
        if (focused) $('departures').querySelector(`[data-departure="${focused}"]`)?.focus({ preventScroll: true });
    }

    // Fit the route diagram to the active terminals without downloading map tiles.
    function drawNetwork(routes) {
        const points = routes.flatMap(([, route]) => route.stops);
        if (!points.length) {
            $('network-preview').textContent = 'No active routes.';
            $('expand-map').disabled = true;
            return;
        }
        const lat = points.map(stop => stop.coords[0]);
        const lon = points.map(stop => stop.coords[1]);
        const south = Math.min(...lat), north = Math.max(...lat);
        const west = Math.min(...lon), east = Math.max(...lon);
        const scale = Math.min(452 / (east - west || 1e-6), 212 / (north - south || 1e-6));
        const project = ([y, x]) => [
            Math.round(282 + (x - (east + west) / 2) * scale),
            Math.round(151 - (y - (north + south) / 2) * scale)
        ];
        const lines = [], dots = [], labels = [], boxes = [];
        const terminals = new Map();
        for (const [, route] of routes) {
            const path = route.stops.map(stop => project(stop.coords));
            lines.push(`<polyline points="${path.join(' ')}" stroke="${route.color}" />`);
            route.stops.forEach((stop, i) => {
                const [x, y] = path[i];
                const terminal = i === 0 || i === path.length - 1;
                if (terminal) terminals.set(stop.name, [x,y]);
                dots.push(`<circle cx="${x}" cy="${y}" r="${terminal ? 5 : 3.6}" stroke="${route.color}"><title>${escapeHtml(stop.name)}</title></circle>`);
            });
        }
        for (const [name, [x, y]] of terminals) {
            const width = Math.min(180, name.length * 7.25);
            const left = Math.max(10, Math.min(x - width / 2, 554 - width));
            const top = [y - 17, y + 25, y - 39, y + 48].find(v =>
                v >= 16 && v < 293 && boxes.every(([a, b, c]) =>
                    Math.abs(v - c) > 17 || left + width < a || left > b));
            if (!top) continue;
            boxes.push([left, left + width, top]);
            labels.push(`<text x="${left + width / 2}" y="${top}">${escapeHtml(name)}</text>`);
        }
        $('network-preview').innerHTML = `<svg viewBox="0 0 564 302" role="img" aria-label="Schematic bus routes and terminals">
            <rect width="100%" height="100%" fill="#edf1f5"/>
            <image href="/map-paper.svg" width="564" height="302"/>
            <g stroke-linejoin="round" stroke-width="4.5" fill="none">${lines.join('')}</g>
            <g fill="white" stroke-width="2.4">${dots.join('')}</g>
            <g fill="#354c68" font-size="13" font-weight="600" stroke="#f8fbff" stroke-width="4" stroke-linejoin="round" paint-order="stroke" text-anchor="middle">${labels.join('')}</g>
        </svg>`;
    }

    function expandMap() {
        $('network-dialog').showModal();
        initHomeMap();
    }
    $('expand-map').addEventListener('click', expandMap);
    $('network-preview').addEventListener('click', () => $('expand-map').click());
    $('close-map').addEventListener('click', () => $('network-dialog').close());

    loadBusRoutes().then(routes => {
        const active = Object.entries(routes).filter(([, r]) => r.active && r.stops.length);
        loadStops(active);
        renderDepartures(active);
        drawNetwork(active);
        setInterval(() => renderDepartures(active), 30000);
    });
})();
