// competitors/filters.js — the toolbar: controls ↔ state. Markup ships in index.html; type chips and the view switch are built here.
import {$, $$} from '../shared.js';
import {TYPES} from './model.js';
import {state} from './store.js';
import {VIEWS} from './views.js';

const button = (cls, attr, id, label) => `<button type="button" class="${cls}" ${attr}="${id}" aria-pressed="false">${label}</button>`;

export function sync() {
  const f = state.filter, set = (id, v) => { const el = $(id); if (el && document.activeElement !== el) el.value = v ?? ''; };
  set('#cmp-min', f.min); set('#cmp-max', f.max); set('#cmp-seen', f.seen); set('#cmp-sort', f.sort); set('#cmp-q', state.q);
  $('#cmp-gone').checked = f.gone; $('#cmp-unknown').checked = f.unknown;
  const press = (b, on) => { b.classList.toggle('is-active', on); b.setAttribute('aria-pressed', String(on)); };
  $$('#cmp-types [data-type]').forEach(b => press(b, f.types.includes(b.dataset.type)));
  $$('#cmp-views [data-view]').forEach(b => press(b, state.view === b.dataset.view));
}

/** `onChange` runs after the state changed; the tab redraws and writes the URL. */
export function mountFilters(onChange) {
  $('#cmp-types').innerHTML = TYPES.map(t => button('seg-btn', 'data-type', t, t)).join('');
  $('#cmp-views').innerHTML = VIEWS.map(v => button('seg-btn', 'data-view', v.id, v.label)).join('');
  $('#cmp-bar').addEventListener('input', () => {
    const num = (id, empty) => { const v = $(id).value; return v === '' || Number(v) < 0 ? empty : Number(v); };
    Object.assign(state.filter, {min: num('#cmp-min', 0), max: num('#cmp-max', null), seen: Number($('#cmp-seen').value), sort: $('#cmp-sort').value,
      gone: $('#cmp-gone').checked, unknown: $('#cmp-unknown').checked});
    state.q = $('#cmp-q').value;
    onChange();
  });
  $('#cmp-types').addEventListener('click', (e) => {
    const t = e.target.closest('[data-type]')?.dataset.type;
    if (!t) return;
    const on = state.filter.types;
    state.filter.types = TYPES.filter(x => (x === t ? !on.includes(x) : on.includes(x)));
    onChange();
  });
  $('#cmp-views').addEventListener('click', (e) => {
    const v = e.target.closest('[data-view]')?.dataset.view;
    if (v) { state.view = v; onChange(); }
  });
}
