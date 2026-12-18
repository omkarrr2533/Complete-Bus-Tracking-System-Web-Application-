// The portal header selects the appropriate HttpOnly cookie. The server checks its owner.
const portal = document.body.dataset.portal;
function staffFetch(path, options = {}) {
    const headers = { Accept: 'application/json', ...options.headers, 'X-CityBus-Portal': portal };
    if (options.body) headers['Content-Type'] = 'application/json';
    return fetch(path, { ...options, headers, mode: 'same-origin', cache: 'no-store' });
}

async function endSession() {
    try {
        const response = await staffFetch('/api/v1/auth/logout', { method: 'POST' });
        if (response.ok || response.status === 401) {
            window.location.reload();
            return;
        }
    } catch { /* Keep the logout control available for retry. */ }
    window.alert('Could not sign out. Check your connection and try again.');
}

const passwordDialog = document.getElementById('password-dialog');
const passwordForm = passwordDialog.querySelector('form');
const passwordError = passwordDialog.querySelector('[role=alert]');
document.getElementById('change-password').addEventListener('click', () => passwordDialog.showModal());
passwordDialog.querySelector('[data-cancel]').addEventListener('click', () => passwordDialog.close());
passwordDialog.addEventListener('close', () => {
    passwordForm.reset();
    passwordError.textContent = '';
});
passwordForm.addEventListener('submit', async event => {
    event.preventDefault();
    const { currentPassword, newPassword, confirmPassword } = passwordForm.elements;
    if (newPassword.value !== confirmPassword.value) {
        passwordError.textContent = 'The new passwords do not match.';
        return;
    }
    const button = passwordForm.querySelector('[type=submit]');
    button.disabled = true;
    try {
        const result = await staffFetch('/api/v1/auth/password', {
            method: 'POST',
            body: JSON.stringify({ currentPassword: currentPassword.value, newPassword: newPassword.value })
        });
        if (result.ok || result.status === 401) {
            window.location.reload();
            return;
        }
        passwordError.textContent = (await result.json()).message;
    } catch {
        passwordError.textContent = 'Could not change your password. Check your connection.';
    } finally {
        button.disabled = false;
    }
});

// Recheck the account when returning from the browser's back/forward cache.
window.addEventListener('pageshow', event => { if (event.persisted) window.location.reload(); });
