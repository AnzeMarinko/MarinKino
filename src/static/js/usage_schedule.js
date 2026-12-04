(() => {
    "use strict";
    const config = JSON.parse(document.getElementById("usage-lock-config").textContent);
    const minutes = value => Number(value.slice(0, 2)) * 60 + Number(value.slice(3));
    const start = minutes(config.start), end = minutes(config.end);
    function next(now, minute) {
        const date = new Date(now.getFullYear(), now.getMonth(), now.getDate(), Math.floor(minute / 60), minute % 60);
        if (date <= now) date.setDate(date.getDate() + 1);
        return date;
    }
    window.MarinkinoUsageLock = {
        config,
        locked(now) {
            const time = now.getHours() * 60 + now.getMinutes();
            return config.enabled && (start > end ? time >= start || time < end : time >= start && time < end);
        },
        nextStart: now => next(now, start),
        fullscreenHost: () => {
            const host = document.fullscreenElement || document.webkitFullscreenElement || document.querySelector(".plyr--fullscreen-fallback");
            return host?.matches("video, audio") ? null : host;
        },
    };
})();
