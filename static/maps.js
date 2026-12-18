// One map implementation for riders and drivers. Street tiles are optional.
window.CityMaps = (() => {
    'use strict';
    const states = new WeakMap();

    function create(id) {
        const map = L.map(id, { zoomSnap: 0.25, maxZoom: 19, minZoom: 2 });
        const root = map.getContainer();
        const tiles = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
            maxZoom: 19,
            referrerPolicy: 'strict-origin-when-cross-origin',
            attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>'
        });
        const status = L.control({ position: 'bottomleft' });
        const notice = L.DomUtil.create('button', 'map-retry');
        notice.type = 'button';
        notice.hidden = true;
        notice.textContent = 'Street map unavailable · Retry';
        L.DomEvent.disableClickPropagation(notice);
        status.onAdd = () => notice;
        status.addTo(map);

        function setOffline(offline) {
            root.classList.toggle('street-fallback', offline);
            notice.hidden = !offline;
        }
        let timeout;
        tiles.on('loading', () => {
            clearTimeout(timeout);
            timeout = setTimeout(() => setOffline(true), 9000);
        });
        tiles.on('tileload', () => {
            clearTimeout(timeout);
            setOffline(false);
        });
        tiles.on('load', () => {
            clearTimeout(timeout);
            const images = [...root.querySelectorAll('img.leaflet-tile')];
            setOffline(!images.some(img => img.naturalWidth > 0));
        });
        tiles.on('tileerror', () => {
            if (!root.querySelector('img.leaflet-tile-loaded')) setOffline(true);
        });
        notice.addEventListener('click', () => {
            setOffline(false);
            tiles.redraw();
        });
        const retry = () => { if (!notice.hidden) tiles.redraw(); };
        window.addEventListener('online', retry);
        map.on('unload', () => {
            clearTimeout(timeout);
            window.removeEventListener('online', retry);
        });
        tiles.addTo(map);
        const state = { group: L.layerGroup().addTo(map), labels: L.layerGroup().addTo(map), stops: [] };
        states.set(map, state);
        map.on('resize', ({oldSize, newSize}) => {
            // Reframe after rotation or a desktop/mobile layout change. Ignore
            // hidden pages and small height changes from the mobile address bar.
            if (newSize.x > 0 && newSize.y > 0 && newSize.x !== oldSize.x) state.fit?.();
        });
        map.on('moveend resize', () => labelStops(map));
        return map;
    }

    function frame(map, bounds, selected = false) {
        const state = states.get(map);
        state.fit = () => {
            const inset = selected && window.innerWidth > 640 ? 276 : 36;
            map.fitBounds(bounds, {
                paddingTopLeft: [36, selected ? 58 : 44],
                paddingBottomRight: [inset, selected ? 62 : 44],
                maxZoom: 16, animate: false
            });
        };
        state.fit();
        if (map.getContainer().id === 'driver-map') state.fit = null;
    }

    // Reserve clear space for terminals first. Reveal intermediate names on zoom.
    function labelStops(map) {
        const state = states.get(map);
        state.labels.clearLayers();
        const size = map.getSize();
        // Reserve the marker footprints before placing any text. At low zoom
        // omit a name instead of drawing it over a nearby stop.
        const visible = state.stops.map(stop => ({
            stop, p: map.latLngToContainerPoint(stop.coords),
            pin: state.focused && stop.priority === 2
        })).filter(({p}) => p.x >= 0 && p.y >= 0 && p.x <= size.x && p.y <= size.y);
        const placed = visible.map(({p, pin}) => ({
            left: p.x - (pin ? 17 : 7), right: p.x + (pin ? 17 : 7),
            top: p.y - (pin ? 32 : 7), bottom: p.y + 7
        }));
        for (const {stop, p, pin} of visible) {
            const width = Math.min(178, stop.name.length * 7.2 + 16);
            const center = Math.min(Math.max(5, p.x - width / 2), size.x - width - 5);
            const offset = pin ? 20 : 10;
            const candidates = [
                [center, p.y - (pin ? 56 : 32)], [center, p.y + 10],
                [p.x + offset, p.y - 11], [p.x - width - offset, p.y - 11],
                [p.x + 4, p.y + 10], [p.x - width - 4, p.y + 10],
                [p.x + offset, p.y - 31], [p.x - width - offset, p.y - 31]
            ];
            const match = candidates.find(([x,y]) =>
                x > 1 && x + width < size.x && y > 1 && y + 21 < size.y - 15 &&
                !(x < 52 && y < 85) && !(x < 204 && y > size.y - 76) &&
                placed.every(b => y + 22 < b.top || y > b.bottom || x > b.right || x + width < b.left));
            if (!match) continue;
            const [left, top] = match;
            placed.push({ left, right: left + width, top, bottom: top + 22 });
            const text = document.createElement('span');
            text.textContent = stop.name;
            L.marker(stop.coords, {
                icon: L.divIcon({
                    className: 'map-stop-label',
                    html: text,
                    iconSize: [width, 21],
                    iconAnchor: [p.x - left, p.y - top]
                }),
                interactive: false, keyboard: false, zIndexOffset: -2000
            }).addTo(state.labels);
        }
    }

    function labelNetwork(map, routes) {
        const unique = new Map();
        for (const route of routes) {
            route.stops.forEach((stop, i) => {
                const key = stop.coords.join(',');
                const priority = i === 0 || i === route.stops.length - 1 ? 2 : 0;
                const current = unique.get(key);
                unique.set(key, { ...stop, priority: current ? Math.max(1, current.priority, priority) : priority });
            });
        }
        states.get(map).stops = [...unique.values()].sort((a, b) => b.priority - a.priority);
        labelStops(map);
    }

    function plot(map, routes, { fit = true, muted = false, onPick } = {}) {
        const state = states.get(map);
        state.focused = false;
        state.group.clearLayers();
        const all = routes.filter(route => route.active && route.stops.length);
        const points = all.flatMap(route => route.path);
        if (fit) {
            if (points.length) frame(map, points);
            else map.setView([19.8762, 75.3433], 12);
        }
        for (const route of all) {
            const line = L.polyline(route.roadGeom || route.path, {
                color: route.color, weight: muted ? 3 : 4.5, opacity: muted ? .45 : .9,
                interactive: false, className: 'network-line'
            }).addTo(state.group);
            getRouteRoadGeom(route).then(path => {
                if (state.group.hasLayer(line)) line.setLatLngs(path);
            });
        }
        const stops = new Map();
        for (const route of all) {
            route.stops.forEach((stop, i) => {
                const key = stop.coords.join(',');
                if (!stops.has(key)) stops.set(key, { ...stop, routes: [], terminal: false });
                const entry = stops.get(key);
                entry.routes.push(route);
                entry.terminal ||= i === 0 || i === route.stops.length - 1;
            });
        }
        for (const stop of stops.values()) {
            const marker = L.circleMarker(stop.coords, {
                color: stop.routes.length > 1 ? '#112846' : stop.routes[0].color,
                weight: 2.5, fillColor: '#fff', fillOpacity: 1, radius: stop.terminal ? 6 : 4.5,
                bubblingMouseEvents: false, className: 'network-stop'
            }).addTo(state.group);
            if (onPick) {
                marker.on('click', () => onPick(stop));
            } else {
                const popup = document.createElement('div');
                const title = document.createElement('strong');
                title.textContent = stop.name;
                popup.append(title);
                for (const r of stop.routes) {
                    const item = document.createElement('div');
                    item.textContent = `Route ${r.number} · ${r.name}`;
                    popup.append(item);
                    if (typeof window.nextDepartures === 'function') {
                        const next = window.nextDepartures(r, 2);
                        const times = document.createElement('small');
                        times.textContent = next.length
                            ? 'From origin at ' + next.map(d => d.label).join(' and ')
                            : 'Service ended for today';
                        popup.append(times);
                    }
                }
                marker.bindPopup(popup);
            }
        }
        labelNetwork(map, all);
    }

    function focus(map, route, bounds) {
        states.get(map).focused = true;
        states.get(map).group.clearLayers();
        frame(map, bounds, true);
        labelNetwork(map, [route]);
    }

    return { create, plot, focus, frame };
})();
