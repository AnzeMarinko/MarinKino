(() => {
  const panel = document.querySelector('#racuni');
  if (!panel) return;
  const rows = [...panel.querySelectorAll('tbody[data-state]')];
  const search = panel.querySelector('#rd-search');
  const state = panel.querySelector('#rd-state');
  const normalize = text => text.trim().toLocaleLowerCase('sl');
  function filter() {
    const query = normalize(search.value);
    let shown = 0;
    for (const row of rows) {
      row.hidden = (state.value && row.dataset.state !== state.value) ||
        !normalize(row.querySelector('th').textContent).includes(query);
      if (!row.hidden) shown++;
    }
    panel.querySelector('#rd-count').textContent = shown + ' / ' + rows.length;
    panel.querySelector('#rd-empty').hidden = shown > 0;
  }
  panel.querySelector('#rd-filters').hidden = !rows.length;
  search.addEventListener('input', filter);
  state.addEventListener('change', filter);
  filter();
})();
