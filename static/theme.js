// Keep all three portals on the same explicit theme preference.
(() => {
    const root = document.documentElement;
    try {
        if (localStorage.getItem('theme') === 'dark') root.dataset.theme = 'dark';
    } catch { /* Storage can be disabled in private windows. */ }
    document.getElementById('dark-mode-toggle').addEventListener('click', () => {
        const next = root.dataset.theme === 'dark' ? 'light' : 'dark';
        root.dataset.theme = next;
        try { localStorage.setItem('theme', next); } catch { /* This tab only. */ }
        document.dispatchEvent(new Event('themechange'));
    });
})();
