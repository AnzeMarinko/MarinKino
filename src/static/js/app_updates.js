/* Installed apps can resume an old document without requesting its assets. */
(() => {
  const script = document.currentScript;
  const installed = navigator.standalone === true ||
    ['standalone', 'fullscreen', 'minimal-ui'].some(mode =>
      window.matchMedia(`(display-mode: ${mode})`).matches);
  if (!installed || !script?.dataset.version) return;

  let edited = false;
  let checking = false;
  let pending = false;
  let reloading = false;
  let timer;

  const busy = () => edited || document.fullscreenElement ||
    document.querySelector('form[aria-busy="true"], iframe[src*="youtube"]') ||
    [...document.querySelectorAll('video, audio')].some(media =>
      !media.paused && !media.ended);

  function applyUpdate() {
    if (!pending || reloading || document.visibilityState !== 'visible') return;
    if (!busy()) {
      reloading = true;
      window.location.reload();
      return;
    }
    // Readers and media viewers wait quietly; only blog editing needs a notice.
    if (!document.getElementById('blogEditorForm') || !edited ||
        document.getElementById('app-update-notice')) return;
    const notice = document.createElement('div');
    notice.id = 'app-update-notice';
    notice.className = 'alert alert-info m-3 d-flex align-items-center gap-3 flex-wrap';
    notice.setAttribute('role', 'status');
    const message = document.createElement('span');
    message.textContent = 'Nova različica je pripravljena. Pred posodobitvijo shrani spremembe objave.';
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn btn-sm btn-primary';
    button.textContent = 'Posodobi';
    button.addEventListener('click', () => window.location.reload());
    notice.append(message, button);
    (document.getElementById('main-content') || document.body).prepend(notice);
  }

  async function check() {
    if (checking || reloading || document.visibilityState !== 'visible') return;
    if (pending) {
      applyUpdate();
      return;
    }
    checking = true;
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 5000);
    try {
      const response = await fetch(script.dataset.versionUrl, {
        cache: 'no-store', credentials: 'omit', redirect: 'error',
        headers: {Accept: 'application/json'}, signal: controller.signal,
      });
      if (!response.ok) return;
      const {version} = await response.json();
      if (typeof version === 'string' && version && version !== script.dataset.version) {
        pending = true;
        applyUpdate();
      }
    } catch {
      // Offline launches keep working; the next foreground event retries.
    } finally {
      clearTimeout(timeout);
      checking = false;
    }
  }

  function schedule() {
    clearTimeout(timer);
    timer = window.setTimeout(check, 250);
  }
  for (const event of ['input', 'change', 'submit']) {
    document.addEventListener(event, event => {
      if (event.target.closest('form, [contenteditable="true"]')) edited = true;
    }, true);
  }
  document.addEventListener('visibilitychange', schedule);
  document.addEventListener('fullscreenchange', applyUpdate);
  document.addEventListener('ended', applyUpdate, true);
  for (const event of ['pageshow', 'focus', 'online']) {
    window.addEventListener(event, schedule);
  }
  schedule();
})();
