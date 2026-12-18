// Road geometry for published routes only. Rider and driver positions stay out of OSRM.
(() => {
    'use strict';
    const service = 'https://router.project-osrm.org/route/v1/driving/';
    const pending = new Map();
    const failed = new Map();
    const batch = 24;
    let queue = Promise.resolve();
    let nextRequest = 0;

    function valid(points) {
        return Array.isArray(points) && points.length >= 2 && points.every(p =>
            Array.isArray(p) && Number.isFinite(p[0]) && Math.abs(p[0]) <= 90 &&
            Number.isFinite(p[1]) && Math.abs(p[1]) <= 180);
    }

    function cached(key) {
        try {
            const entry = JSON.parse(localStorage.getItem(key));
            if (entry && Date.now() - entry.time < 7 * 86400000 && valid(entry.path)) return entry.path;
        } catch { /* Storage is optional. */ }
    }

    // Serialize lookups and leave at least one second between request starts.
    async function request(points) {
        const delay = nextRequest - Date.now();
        if (delay > 0) await new Promise(resolve => setTimeout(resolve, delay));
        nextRequest = Date.now() + 1100;
        const coords = points.map(([lat, lng]) => `${lng.toFixed(6)},${lat.toFixed(6)}`).join(';');
        const ctrl = new AbortController();
        const timer = setTimeout(() => ctrl.abort(), 7000);
        try {
            const res = await fetch(`${service}${coords}?overview=full&geometries=geojson`, { signal: ctrl.signal });
            if (!res.ok) throw new Error('Routing unavailable');
            const data = await res.json();
            const path = data.routes?.[0]?.geometry?.coordinates?.map(([lng, lat]) => [lat, lng]);
            if (data.code !== 'Ok' || !valid(path) || data.waypoints?.length !== points.length ||
                data.waypoints.some(w => !Number.isFinite(w.distance) || w.distance > 250)) {
                throw new Error('No suitable road near a stop');
            }
            return path;
        } finally {
            clearTimeout(timer);
        }
    }

    async function resolve(points) {
        const path = [];
        // Repeat the boundary point between batches so no stop or link is lost.
        for (let start = 0; start < points.length - 1; start += batch - 1) {
            const part = points.slice(start, start + batch);
            const task = queue.then(() => request(part));
            queue = task.catch(() => {});
            const segment = await task;
            for (const pt of segment) {
                if (pt[0] !== path.at(-1)?.[0] || pt[1] !== path.at(-1)?.[1]) path.push(pt);
            }
        }
        if (!valid(path)) throw new Error('Incomplete route');
        return path;
    }

    window.getRouteRoadGeom = async route => {
        if (route.roadGeom) return route.roadGeom;
        const points = route.path;
        // A supplied detailed track is authoritative.
        if (!valid(points) || points.length > route.stops.length * 2) return points;
        const key = 'roadsnap:v2:' + JSON.stringify(points);
        const saved = cached(key);
        if (saved) return route.roadGeom = saved;
        if (Date.now() < failed.get(key)) return points;
        if (!pending.has(key)) {
            pending.set(key, resolve(points).then(path => {
                try { localStorage.setItem(key, JSON.stringify({ time: Date.now(), path })); }
                catch { /* The route object still holds the result. */ }
                return path;
            }).catch(() => {
                failed.set(key, Date.now() + 30000);
                return null;
            }).finally(() => pending.delete(key)));
        }
        const path = await pending.get(key);
        if (path) route.roadGeom = path;
        return path || points;
    };
    window.addEventListener('online', () => failed.clear());
})();
