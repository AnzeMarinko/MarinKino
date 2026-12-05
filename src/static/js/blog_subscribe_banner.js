/* One signup panel: prominent on arrival, a compact tab while reading, then inline. */
(() => {
    const slot = document.querySelector('[data-subscribe-slot]');
    const banner = slot?.querySelector('.blog-subscribe-banner');
    if (!banner) return;
    const handle = banner.querySelector('.blog-subscribe-peek');
    const content = [...banner.children].filter(element => element !== handle);
    let introDone = window.scrollY > 64;
    let opened = false;
    let reached = false;
    let openedAtScroll = window.scrollY;
    let scheduled = false;
    let hideTimeout = null;

    function update() {
        scheduled = false;
        const rect = slot.getBoundingClientRect();
        if (rect.top < window.innerHeight - 24) reached = true;
        const floating = !reached;
        const collapsed = floating && introDone && !opened;
        if (floating) {
            banner.style.setProperty('--subscribe-width', `${rect.width}px`);
        }
        banner.classList.toggle('is-floating', floating);
        banner.classList.toggle('is-peeking', collapsed);
        slot.style.minHeight = floating ? `${banner.offsetHeight}px` : '';
        handle.hidden = !floating;
        handle.setAttribute('aria-expanded', String(!collapsed));
        handle.setAttribute('aria-label', collapsed
            ? 'Naroči se.' : 'Skrij možnost naročanja');
        content.forEach(element => { element.inert = collapsed; });
    }

    function schedule() {
        if (scheduled) return;
        scheduled = true;
        requestAnimationFrame(update);
    }
    handle.addEventListener('click', () => {
        const collapsed = banner.classList.contains('is-peeking');
        introDone = true;
        opened = collapsed;
        openedAtScroll = window.scrollY;
        update();
    });
    window.addEventListener('scroll', () => {
        if (window.scrollY > 64) introDone = true;
        if (Math.abs(window.scrollY - openedAtScroll) > 8) {
            if (!hideTimeout) {
                hideTimeout = setTimeout(() => {
                    opened = false;
                    schedule();
                    hideTimeout = null;
                }, 2000);
            }
        } else {
            if (hideTimeout) {
                clearTimeout(hideTimeout);
                hideTimeout = null;
                opened = true;
            }
        }
        schedule();
    }, {passive: true});
    window.addEventListener('resize', schedule, {passive: true});
    window.addEventListener('pageshow', schedule);
    const observer = new ResizeObserver(schedule);
    observer.observe(slot);
    observer.observe(banner);
    update();
})();
