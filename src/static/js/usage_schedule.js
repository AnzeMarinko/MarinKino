(() => {
    "use strict";
    const config = JSON.parse(document.getElementById("usage-lock-config").textContent);
    const minutes = value => Number(value.slice(0, 2)) * 60 + Number(value.slice(3));
    const localDate = now => `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
    const preferencesAt = now => config.temporary_date && config.temporary_date !== localDate(now) ? config.fallback : config;
    window.MarinkinoUsageLock = {
        get config() { return preferencesAt(new Date()); },
        preferencesAt,
        locked(now) {
            const effective = preferencesAt(now);
            const start = minutes(effective.start), end = minutes(effective.end);
            const time = now.getHours() * 60 + now.getMinutes();
            return effective.enabled && (start >= end ? time >= start || time < end : time >= start && time < end);
        },
        nextStart(now) {
            for (let day = 0; day <= 1; day++) {
                const date = new Date(now.getFullYear(), now.getMonth(), now.getDate() + day);
                const start = minutes(preferencesAt(date).start);
                date.setHours(Math.floor(start / 60), start % 60, 0, 0);
                if (date > now) return date;
            }
        },
        fullscreenHost: () => {
            const host = document.fullscreenElement || document.webkitFullscreenElement || document.querySelector(".plyr--fullscreen-fallback");
            return host?.matches("video, audio") ? null : host;
        },
    };
})();
