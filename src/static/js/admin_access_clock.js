(() => {
    "use strict";
    const schedule = window.MarinkinoUsageLock;
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (zone) document.cookie = `marinkino_device_timezone=${encodeURIComponent(zone)}; Path=/; Max-Age=31536000; SameSite=Lax${location.protocol === "https:" ? "; Secure" : ""}`;
    const path = location.pathname;
    const lockPage = path === "/account/usage-lock";
    if (path === "/account" || path.startsWith("/account/") && !lockPage) return;
    if (path === "/blog" || path.startsWith("/blog/") || path === "/admin/blog" || path.startsWith("/admin/blog/")) return;
    if (path === "/admin/fitness" || path.startsWith("/admin/fitness/") || path === "/health" || path.startsWith("/health/") || ["/login", "/logout", "/welcome", "/admin/clear-view-as"].includes(path) || path.startsWith("/password/")) return;

    let timer, redirecting = false;
    function check() {
        clearTimeout(timer);
        const now = new Date();
        const locked = schedule.locked(now);
        if (lockPage) {
            if (!locked) location.replace("/");
        } else if (locked) {
            if (!redirecting) {
                redirecting = true;
                document.querySelectorAll("audio, video").forEach(media => media.pause());
                location.replace("/account/usage-lock");
            }
            return;
        }
        const nextStart = schedule.nextStart(now);
        const upcoming = schedule.preferencesAt(nextStart);
        const remaining = nextStart - now;
        let banner = document.getElementById("admin-night-warning");
        const movieWarning = document.getElementById("admin-movie-duration-warning");
        if (!lockPage && schedule.config.enabled && remaining <= 10 * 60000 && document.body && (!movieWarning || movieWarning.hidden)) {
            if (!banner) {
                banner = document.createElement("div");
                banner.id = "admin-night-warning";
                banner.className = "usage-lock-warning";
                banner.setAttribute("role", "alert");
            }
            const fullscreen = schedule.fullscreenHost();
            const host = fullscreen || document.body;
            if (banner.parentElement !== host) host.appendChild(banner);
            banner.classList.toggle("usage-fullscreen-warning", Boolean(fullscreen));
            const minutes = Math.ceil(remaining / 60000);
            banner.textContent = `Nočni počitek: zaklep ob ${upcoming.start} čez ${minutes} min, do ${upcoming.end}. Blog ostane dostopen.`;
        } else if (banner) banner.remove();
        timer = setTimeout(check, Math.min(30000, 60000 - now.getSeconds() * 1000 - now.getMilliseconds()));
    }
    check();
    ["DOMContentLoaded", "visibilitychange", "fullscreenchange", "webkitfullscreenchange", "enterfullscreen", "exitfullscreen"].forEach(type => document.addEventListener(type, check));
    window.addEventListener("focus", check);
    window.addEventListener("pageshow", check);
})();
