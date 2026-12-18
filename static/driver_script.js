// Driver Dashboard JavaScript - Updated with real-time location sharing

let driverMap = null;
let driverMarker = null;
let otherDriverMarkers = Object.create(null);
let ws = null;
let locationUpdates = 0;
let currentUser = null;
let watchId = null;
let showOtherDrivers = false;

// Handle login form submission with proper authentication
function setupLogin() {
    const loginForm = document.getElementById('driver-login-form');
    const loginError = document.getElementById('login-error-message');
    const loginPanel = document.getElementById('login-panel');
    const driverPanel = document.getElementById('driver-panel');

    if (!loginForm) {
        console.error('Login form not found');
        return;
    }

    loginForm.addEventListener('submit', async (e) => {
        e.preventDefault();

        const username = document.getElementById('username').value.trim();
        const password = document.getElementById('password').value;

        // Clear previous errors
        if (loginError) {
            loginError.style.display = 'none';
        }

        if (!username || !password) {
            showError('Please enter both driver ID and password');
            return;
        }

        // Show loading state
        const submitBtn = loginForm.querySelector('button[type="submit"]');
        const originalText = submitBtn.innerHTML;
        submitBtn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Logging in...';
        submitBtn.disabled = true;

        try {
            const response = await staffFetch('/api/v1/auth/login', {
                method: 'POST',
                body: JSON.stringify({ username, password })
            });

            const data = await response.json();

            if (response.ok) {
                // Check if user is a driver
                if (data.role !== 'DRIVER') {
                    showError('Access denied. Driver credentials required.');
                    return;
                }

                currentUser = data;
                loginForm.reset();

                // Hide login panel and show driver panel
                loginPanel.style.display = 'none';
                driverPanel.style.display = 'block';

                // Initialize dashboard
                await initializeDashboard(data);

            } else {
                const errorMsg = data.message || data.error || 'Login failed. Please check your credentials.';
                showError(errorMsg);
            }
        } catch (error) {
            console.error('Login error:', error);
            showError('Network error. Please check your connection and try again.');
        } finally {
            // Reset button state
            submitBtn.innerHTML = originalText;
            submitBtn.disabled = false;
        }
    });

    function showError(message) {
        if (loginError) {
            loginError.textContent = message;
            loginError.style.display = 'block';
            setTimeout(() => {
                loginError.style.display = 'none';
            }, 5000);
        }
    }
}

// Initialize dashboard after successful login
async function initializeDashboard(userData) {
    try {
        console.log('Initializing dashboard for:', userData.username);

        // Update driver info in UI
        updateDriverInfo(userData);

        // Initialize map
        await initDriverMap();

        // Setup control panel functionality
        if (!document.getElementById('driver-panel').dataset.ready) {
            setupControlPanel();
            document.getElementById('driver-panel').dataset.ready = 'true';
        }

        connectWebSocket();
        setupOtherDriversList();
    } catch (error) {
        console.error('Error initializing dashboard:', error);
        updateConnectionStatus('Initialization Error');
    }
}

// Update driver information in the UI
function updateDriverInfo(userData) {
    const elements = {
        'driver-username': userData.displayName || userData.username || 'Driver',
        'driver-bus-id': userData.busCode || 'N/A',
        'current-route': 'Loading...'
    };

    Object.entries(elements).forEach(([id, value]) => {
        const element = document.getElementById(id);
        if (element) {
            element.textContent = value;
        }
    });

    document.getElementById('current-route').textContent = userData.routeNumber
        ? 'Route ' + userData.routeNumber + ' - ' + userData.routeName : 'Unassigned';
}

// Initialize the map for driver
async function initDriverMap() {
    const mapElement = document.getElementById('driver-map');
    if (!mapElement) {
        console.error('Driver map element not found');
        return;
    }
    if (!window.L) {
        mapElement.classList.add('map-offline');
        document.querySelector('.map-controls').hidden = true;
        mapElement.textContent = 'Map unavailable. GPS sharing still works.';
        return;
    }

    if (driverMap) {
        driverMap.invalidateSize();
        return;
    }

    const map = driverMap = CityMaps.create('driver-map').setView([19.8762, 75.3433], 12);
    const number = currentUser?.routeNumber;
    // Loading the route must never hold up live location sharing.
    if (number) {
        fetch('/api/v1/routes').then(res => res.json()).then(routes => {
            if (driverMap !== map) return;
            const route = routes.find(r => r.routeNumber === number && r.active);
            if (!route) return;
            CityMaps.plot(map, [{
                ...route, number, stops: route.stops.map(s => ({ name: s.name, coords: [s.lat, s.lng] }))
            }], { fit: !driverMarker });
        }).catch(() => console.warn('Could not load the assigned route.'));
    }
    console.log('Driver map initialized');
}

// Setup control panel functionality
function setupControlPanel() {
    // Center map button
    const centerMapBtn = document.getElementById('center-map');
    if (centerMapBtn) {
        centerMapBtn.addEventListener('click', () => {
            if (driverMarker && driverMap) {
                driverMap.setView(driverMarker.getLatLng(), 16);
                driverMarker.openPopup();
            }
        });
    }

    // Toggle other drivers button
    const toggleDriversBtn = document.getElementById('toggle-other-drivers');
    if (toggleDriversBtn) {
        toggleDriversBtn.addEventListener('click', () => {
            showOtherDrivers = !showOtherDrivers;
            toggleOtherDriversDisplay();

            // Update button text
            const icon = toggleDriversBtn.querySelector('i');
            const text = showOtherDrivers ? 'Hide Other Drivers' : 'Show Other Drivers';
            toggleDriversBtn.innerHTML = `<i class="${icon.className}"></i> ${text}`;
        });
    }

    // Visibility toggle
    if (visibilityToggle) {
        visibilityToggle.addEventListener('change', (e) => {
            const isVisible = e.target.checked;
            handleVisibilityToggle(isVisible);
        });
    }

    // Refresh drivers button
    const refreshBtn = document.getElementById('refresh-drivers');
    if (refreshBtn) {
        refreshBtn.addEventListener('click', () => {
            refreshOtherDriversList();
        });
    }

    setupOccupancyButtons();
}

// One-tap crowding report — riders see the badge instantly
const OCCUPANCY_LABELS = { LOW: 'Seats free', MEDIUM: 'Filling up', FULL: 'Full' };

function setupOccupancyButtons() {
    document.querySelectorAll('.occupancy-btn').forEach(btn => {
        btn.addEventListener('click', () => {
            const level = btn.dataset.level;
            if (!ws || ws.readyState !== WebSocket.OPEN) {
                console.warn('Cannot report occupancy: not connected');
                return;
            }
            ws.send(JSON.stringify({ type: 'driver-occupancy', data: { level } }));
            document.querySelectorAll('.occupancy-btn').forEach(b =>
                b.classList.toggle('active', b === btn));
            const current = document.getElementById('occupancy-current');
            if (current) current.textContent = OCCUPANCY_LABELS[level] || level;
        });
    });
}

const visibilityToggle = document.getElementById('visibility-toggle');
let registered = false;
let heartbeat = null;
let reconnect = null;

function stopTracking() {
    if (watchId !== null) navigator.geolocation.clearWatch(watchId);
    watchId = null;
    document.getElementById('sharing-status').textContent = 'GPS sharing off';
}

function handleVisibilityToggle(visible) {
    if (registered && ws?.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: 'driver-visibility', data: { visible } }));
    }
    if (visible && registered) startLocationTracking();
    else stopTracking();
}

// Toggle other drivers display
function toggleOtherDriversDisplay() {
    if (showOtherDrivers) {
        // Request other drivers data
        if (ws && ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({
                type: 'get-other-drivers',
                data: { driverId: currentUser?.username }
            }));
        }
    } else {
        // Hide other drivers
        Object.keys(otherDriverMarkers).forEach(driverId => {
            driverMap.removeLayer(otherDriverMarkers[driverId]);
        });
        otherDriverMarkers = Object.create(null);
        setupOtherDriversList();
    }
}

// Start location tracking
function startLocationTracking() {
    function fail() {
        visibilityToggle.checked = false;
        handleVisibilityToggle(false);
        updateConnectionStatus('Location access unavailable');
    }
    if (!navigator.geolocation) return fail();
    if (watchId !== null) return;
    document.getElementById('sharing-status').textContent = 'Waiting for GPS…';
    watchId = navigator.geolocation.watchPosition(handleLocationUpdate, fail,
        { enableHighAccuracy: true, timeout: 30000, maximumAge: 5000 });
}

function handleLocationUpdate(position) {
    const { latitude, longitude, accuracy } = position.coords;
    if (!currentUser || !registered || !visibilityToggle.checked) return;
    // Update map marker
    if (driverMap) {
        const newLatLng = [latitude, longitude];

        if (!driverMarker) {
            // Create driver marker with pulsing effect
            const driverIcon = L.divIcon({
                className: 'driver-marker',
                html: `
                    <div style="
                        background: linear-gradient(135deg, #2563eb, #1d4ed8);
                        width: 24px;
                        height: 24px;
                        border-radius: 50%;
                        border: 4px solid white;
                        display: flex;
                        align-items: center;
                        justify-content: center;
                        color: white;
                        font-weight: bold;
                        font-size: 12px;
                        box-shadow: 0 4px 15px rgba(37, 99, 235, 0.4);
                        animation: pulse 2s infinite;
                    ">B</div>
                `,
                iconSize: [32, 32],
                iconAnchor: [16, 16]
            });

            driverMarker = L.marker(newLatLng, { icon: driverIcon })
                .addTo(driverMap)
                .bindPopup(`
                    <div style="text-align: center;">
                        <strong>Your Bus Location</strong><br>
                        <small>Driver: ${currentUser?.username || 'Unknown'}</small><br>
                        <small>Bus: ${currentUser?.busCode || 'Unknown'}</small>
                    </div>
                `);

            // Center map on driver location
            driverMap.setView(newLatLng, 16);
        } else {
            driverMarker.setLatLng(newLatLng);
        }

        // Update popup with current location and accuracy
        driverMarker.setPopupContent(`
            <div style="text-align: center;">
                <strong>Your Bus Location</strong><br>
                <small>Driver: ${currentUser?.username || 'Unknown'}</small><br>
                <small>Bus: ${currentUser?.busCode || 'Unknown'}</small><br>
                <hr style="margin: 5px 0;">
                <small>Lat: ${latitude.toFixed(6)}</small><br>
                <small>Lng: ${longitude.toFixed(6)}</small><br>
                <small>Accuracy: &plusmn;${Math.round(accuracy)}m</small><br>
                <small style="color: var(--success);">Last updated: ${new Date().toLocaleTimeString()}</small>
            </div>
        `);
    }

    // Send location to server via WebSocket
    if (ws && ws.readyState === WebSocket.OPEN && currentUser) {
        const locationData = {
            type: 'driver-location',
            data: {
                coords: [latitude, longitude],
                accuracy: accuracy,
                timestamp: Date.now(),
                visible: visibilityToggle.checked
            }
        };

        ws.send(JSON.stringify(locationData));

        // Update metrics
        locationUpdates++;
        updateLocationUpdates(locationUpdates);
        updateLastUpdate(new Date());
    }
}

function connectWebSocket() {
    if (!currentUser) return;
    const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
    ws = new WebSocket(protocol + '//' + location.host + '/websocket');
    ws.onopen = () => {
        ws.send(JSON.stringify({ type: 'driver-register', data: {} }));
        heartbeat = setInterval(() => {
            if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'ping' }));
        }, 30000);
    };
    ws.onmessage = event => handleWebSocketMessage(JSON.parse(event.data));
    ws.onclose = event => {
        registered = false;
        clearInterval(heartbeat);
        stopTracking();
        visibilityToggle.disabled = true;
        updateConnectionStatus('Disconnected');
        if (!currentUser) return;
        if ([4401, 4403, 4409].includes(event.code)) {
            visibilityToggle.checked = false;
            passwordDialog.close();
            currentUser = null;
            document.getElementById('driver-panel').style.display = 'none';
            document.getElementById('login-panel').style.display = 'flex';
            const error = document.getElementById('login-error-message');
            error.textContent = event.code === 4409
                ? 'This bus is connected on another device.'
                : 'Session or assignment changed. Please sign in again.';
            error.style.display = 'block';
            return;
        }
        reconnect = setTimeout(connectWebSocket, 5000);
    };
}

// Handle WebSocket messages
function handleWebSocketMessage(message) {
    switch (message.type) {
        case 'driver-registered':
            if (!currentUser || message.data.driverId !== currentUser.username ||
                    message.data.busId !== currentUser.busCode) {
                ws.close(4403);
                return;
            }
            registered = true;
            visibilityToggle.disabled = false;
            updateConnectionStatus('Connected');
            handleVisibilityToggle(visibilityToggle.checked);
            if (showOtherDrivers) refreshOtherDriversList();
            break;
        case 'location-acknowledged':
            if (visibilityToggle.checked) document.getElementById('sharing-status').textContent = 'Sharing live GPS';
            break;
        case 'pong':
        case 'occupancy-acknowledged':
            break;
        case 'error':
            updateConnectionStatus(message.data.message);
            break;
        case 'other-drivers':
            if (showOtherDrivers && message.data) {
                updateOtherDriversOnMap(message.data);
                updateOtherDriversList(message.data);
            }
            break;

        case 'driver-location-update':
            if (showOtherDrivers && message.data) {
                updateSingleDriverLocation(message.data);
            }
            break;

        case 'new-driver-available':
            console.log('New driver available:', message.data);
            if (showOtherDrivers) {
                refreshOtherDriversList();
            }
            break;

        case 'driver-left':
            console.log('Driver left:', message.data);
            removeDriverMarker(message.data.driverId);
            if (showOtherDrivers) refreshOtherDriversList();
            break;

        default:
            console.log('Unknown WebSocket message type:', message.type);
    }
}

// Update other drivers on map
function updateOtherDriversOnMap(drivers) {
    if (!driverMap || !Array.isArray(drivers)) return;

    drivers.forEach(driver => {
        if (driver.driverId === currentUser?.username) return; // Skip self

        if (driver.coords && driver.coords.length >= 2) {
            const [lat, lng] = driver.coords;

            if (otherDriverMarkers[driver.driverId]) {
                // Update existing marker
                otherDriverMarkers[driver.driverId].setLatLng([lat, lng]);
            } else {
                // Create new marker for other driver
                const otherDriverIcon = L.divIcon({
                    className: 'other-driver-marker',
                    html: `
                        <div style="
                            background: #1357dd;
                            width: 20px;
                            height: 20px;
                            border-radius: 50%;
                            border: 3px solid white;
                            display: flex;
                            align-items: center;
                            justify-content: center;
                            color: white;
                            font-weight: bold;
                            font-size: 10px;
                            box-shadow: 0 3px 12px rgba(16, 185, 129, 0.4);
                            animation: pulse 2s infinite;
                        ">B</div>
                `,
                    iconSize: [26, 26],
                    iconAnchor: [13, 13]
                });

                otherDriverMarkers[driver.driverId] = L.marker([lat, lng], { icon: otherDriverIcon })
                    .addTo(driverMap)
                    .bindPopup(`
                        <div style="text-align: center;">
                            <strong>Driver: ${driver.driverId}</strong><br>
                            <small>Bus: ${driver.busId}</small><br>
                            <small>Last seen: ${new Date(driver.lastSeen || Date.now()).toLocaleTimeString()}</small>
                        </div>
                    `);
            }
        }
    });
}

// Update single driver location
function updateSingleDriverLocation(driver) {
    if (driver.driverId === currentUser?.username) return; // Skip self

    if (!driverMap) {
        refreshOtherDriversList();
        return;
    }
    if (!otherDriverMarkers[driver.driverId]) {
        updateOtherDriversOnMap([driver]);
        refreshOtherDriversList();
    } else if (driver.coords) {
        const [lat, lng] = driver.coords;
        otherDriverMarkers[driver.driverId].setLatLng([lat, lng]);

        // Update popup with latest time
        otherDriverMarkers[driver.driverId].setPopupContent(`
            <div style="text-align: center;">
                <strong>Driver: ${driver.driverId}</strong><br>
                <small>Bus: ${driver.busId}</small><br>
                <small>Last seen: ${new Date().toLocaleTimeString()}</small>
            </div>
        `);
    }
}

// Remove driver marker when driver disconnects
function removeDriverMarker(driverId) {
    if (otherDriverMarkers[driverId]) {
        driverMap.removeLayer(otherDriverMarkers[driverId]);
        delete otherDriverMarkers[driverId];
        updateOtherDriversList([]); // Refresh list
    }
}

// Setup other drivers list
function setupOtherDriversList() {
    const otherDriversList = document.getElementById('other-drivers-list');
    if (!otherDriversList) return;

    // Initial empty state
    otherDriversList.innerHTML = `
        <div style="text-align: center; color: #64748b; padding: 2rem;">
            <i class="fas fa-users" style="font-size: 2rem; margin-bottom: 1rem;"></i><br>
            Click "Show Other Drivers" to see active drivers
        </div>
    `;
}

// Update other drivers list
function updateOtherDriversList(drivers) {
    const otherDriversList = document.getElementById('other-drivers-list');
    if (!otherDriversList || !Array.isArray(drivers)) return;

    const otherDrivers = drivers.filter(driver => driver.driverId !== currentUser?.username);

    if (otherDrivers.length === 0) {
        otherDriversList.innerHTML = `
            <div style="text-align: center; color: #64748b; padding: 2rem;">
                <i class="fas fa-user-slash" style="font-size: 2rem; margin-bottom: 1rem;"></i><br>
                No other active drivers found
            </div>
        `;
        return;
    }

    otherDriversList.innerHTML = otherDrivers.map(driver => `
        <div class="driver-item">
            <div class="driver-avatar">
                <i class="fas fa-user-circle"></i>
            </div>
            <div class="driver-details">
                <h4>${driver.driverId}</h4>
                <p>Bus: ${driver.busId || 'Unknown'}</p>
                <p>Status: <span class="status-active">Active</span></p>
                <p>Last seen: ${new Date(driver.lastSeen || Date.now()).toLocaleTimeString()}</p>
            </div>
        </div>
    `).join('');
}

// Refresh other drivers list
function refreshOtherDriversList() {
    if (ws && ws.readyState === WebSocket.OPEN && currentUser) {
        ws.send(JSON.stringify({
            type: 'get-other-drivers',
            data: { driverId: currentUser.username }
        }));

        // Show loading state
        const refreshBtn = document.getElementById('refresh-drivers');
        if (refreshBtn) {
            const icon = refreshBtn.querySelector('i');
            const originalClass = icon.className;
            icon.className = 'fas fa-spinner fa-spin';
            setTimeout(() => {
                icon.className = originalClass;
            }, 1000);
        }
    }
}

// Update UI elements
function updateConnectionStatus(status) {
    document.querySelector('.driver-status').textContent = status;
    const statusElement = document.getElementById('connection-status');
    if (statusElement) {
        statusElement.textContent = status;

        // Update color based on status
        const colors = {
            'Connected': 'var(--success)',
            'Disconnected': 'var(--danger)',
            'Connecting...': 'var(--warning)',
            'Connection Error': 'var(--danger)',
            'Connection Failed': 'var(--danger)',
            'Location not supported': 'var(--danger)',
            'Location access denied': 'var(--warning)',
            'Location error': 'var(--danger)'
        };

        statusElement.style.color = colors[status] || 'var(--warning)';
    }
}

function updateLocationUpdates(count) {
    const updatesElement = document.getElementById('location-updates');
    if (updatesElement) {
        updatesElement.textContent = count.toLocaleString();
    }
}

function updateLastUpdate(date) {
    const lastUpdateElement = document.getElementById('last-update');
    if (lastUpdateElement) {
        lastUpdateElement.textContent = date.toLocaleTimeString();
    }
}

function disconnect() {
    currentUser = null;
    driverMap?.remove();
    driverMap = driverMarker = null;
    otherDriverMarkers = Object.create(null);
    clearTimeout(reconnect);
    clearInterval(heartbeat);
    stopTracking();
    ws?.close();
}

document.addEventListener('DOMContentLoaded', async () => {
    setupLogin();
    document.getElementById('logout-btn').addEventListener('click', () => {
        disconnect();
        endSession();
    });
    try {
        const response = await staffFetch('/api/v1/auth/me');
        if (!response.ok || currentUser) return;
        const user = await response.json();
        if (user.role !== 'DRIVER') return;
        currentUser = user;
        document.getElementById('login-panel').style.display = 'none';
        document.getElementById('driver-panel').style.display = 'block';
        await initializeDashboard(user);
    } catch {
        updateConnectionStatus('Connection failed');
    }
});

window.addEventListener('pagehide', disconnect);

// Handle map resize
window.addEventListener('resize', () => {
    if (driverMap) {
        setTimeout(() => driverMap.invalidateSize(), 100);
    }
});
