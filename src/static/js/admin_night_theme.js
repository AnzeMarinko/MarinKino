(() => {
    "use strict";
    const root = document.documentElement;
    const previousBootstrapTheme = root.getAttribute("data-bs-theme");
    const config = document.currentScript.dataset;
    const minutes = value => Number(value.slice(0, 2)) * 60 + Number(value.slice(3));
    const start = minutes(config.nightStart || "23:00");
    const end = minutes(config.nightEnd || "05:00");
    let timer;
    function update() {
        clearTimeout(timer);
        const now = new Date();
        const time = now.getHours() * 60 + now.getMinutes();
        const dark = config.nightEnabled !== "false" &&
            (start > end ? time >= start || time < end : time >= start && time < end);
        root.toggleAttribute("data-admin-night-theme", dark);
        if (dark) root.setAttribute("data-bs-theme", "dark");
        else if (previousBootstrapTheme === null) root.removeAttribute("data-bs-theme");
        else root.setAttribute("data-bs-theme", previousBootstrapTheme);
        timer = setTimeout(update, 60000 - now.getSeconds() * 1000 - now.getMilliseconds());
    }
    update();
    window.addEventListener("focus", update);
    window.addEventListener("pageshow", update);
    document.addEventListener("visibilitychange", update);
})();
