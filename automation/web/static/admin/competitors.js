// static/admin/competitors.js — Competitors tab (13): rival chair listings from the daily sweep. ADMIN-ONLY, read-only.
// One read site: GET /api/market/competitors → UI.load. This file only wires the modules in ./competitors/:
//   model.js rules · store.js state + URL (k* keys) · filters.js toolbar · cities.js left list · views.js view registry · post.js one listing
import {$, getParams} from './shared.js';
import {api, load as uiLoad, toast} from '../ui/state.js';
import {renderCities} from './competitors/cities.js';
import {mountFilters, sync} from './competitors/filters.js';
import {select} from './competitors/model.js';
import {renderPost} from './competitors/post.js';
import {readUrl, resetDefault, saveDefault, state, toggleStar, writeUrl} from './competitors/store.js';
import {viewById, viewIds} from './competitors/views.js';

const body = () => $('#cmp-body');
let order = [];          // the listing ids previous / next walk through: the list the operator clicked in
let pic = 0;

const context = () => ({...state, rows: select(state.data, state.filter, state.scope, state.q)});

function drawPost() {
  const box = $('#cmp-post'), row = state.open && state.data.rows.find(r => r.id === state.open);
  if (!box) return;
  box.hidden = !row;
  $('#cmp-view').inert = !!row;
  if (!row) { box.innerHTML = ''; return; }
  if (!order.includes(row.id)) order = [row.id];
  box.innerHTML = renderPost({data: state.data, row, at: order.indexOf(row.id), total: order.length, pic});
}

function draw() {
  sync();
  if (!state.data?.ready || !$('#cmp-view')) return;
  const ctx = context();
  $('#cmp-cities').innerHTML = renderCities(ctx);
  $('#cmp-view').innerHTML = viewById(state.view).render(ctx);
  $('#cmp-count').innerHTML = `<strong>${ctx.rows.length}</strong> listings`;
  drawPost();
}

function change() { state.open = null; writeUrl(); draw(); }

function openLot(id, {push = false} = {}) {
  state.open = id; pic = 0;
  writeUrl({push});
  drawPost();
  if (id) $('#cmp-post [data-post="close"]')?.focus();
}
function step(by) { const id = order[order.indexOf(state.open) + by]; if (id) openLot(id); }
function closeLot() {
  const id = state.open;
  openLot(null);
  body().querySelector(`[data-lot="${CSS.escape(id)}"] .cmp-open`)?.focus();
}

function onClick(e) {
  const star = e.target.closest('[data-star]'), scope = e.target.closest('[data-scope]'), lot = e.target.closest('[data-lot]');
  const nav = e.target.closest('[data-post]'), thumb = e.target.closest('[data-pic]');
  if (star) { toggleStar(star.dataset.star); draw(); }
  else if (scope) { state.scope = scope.dataset.scope; change(); }
  else if (thumb) { pic = Number(thumb.dataset.pic); drawPost(); }
  else if (nav) ({close: closeLot, prev: () => step(-1), next: () => step(1)})[nav.dataset.post]();
  else if (lot) { order = [...lot.parentElement.children].map(x => x.dataset.lot); openLot(lot.dataset.lot, {push: true}); }
}

function onKey(e) {
  if (!state.open || getParams().tab !== 'competitors' || e.metaKey || e.ctrlKey || e.altKey) return;
  if (/^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName || '')) return;
  const act = {Escape: closeLot, ArrowLeft: () => step(-1), ArrowRight: () => step(1)}[e.code];
  if (act) { e.preventDefault(); act(); }
}

const shell = () => `<div class="cmp-side" id="cmp-cities"></div><div class="cmp-main"><div class="cmp-view" id="cmp-view"></div>
  <div class="cmp-post" id="cmp-post" role="region" aria-label="Listing" hidden></div></div>`;

function when(data) {
  const el = $('#cmp-day'), at = new Date(data.pushed_at);
  el.classList.toggle('is-stale', data.stale);
  el.textContent = (data.stale ? 'STALE · last update ' : 'updated ') + at.toLocaleString('en-US', {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'});
}

function fetchData({keepOld = false} = {}) {
  return uiLoad(body(), async ({signal}) => (state.data = await api('/api/market/competitors', {signal})), {
    skeleton: 'row', count: 10, keepOld, timeoutMs: 30000,
    isEmpty: (d) => !d.ready || !d.rows.length,
    render: shell,
    empty: {title: 'No sweep uploaded yet', body: 'The Mac uploads the listings after the 7:00 sweep. The first upload fills this page.'},
  }).then((d) => { if (d?.ready && d.rows.length) { when(d); draw(); } });
}

export function mount() {
  mountFilters(change);
  body().addEventListener('click', onClick);
  document.addEventListener('keydown', onKey);
  $('#cmp-save').addEventListener('click', () => { saveDefault(); toast('Saved as your default', 'ok'); });
  $('#cmp-reset').addEventListener('click', () => { resetDefault(); state.open = null; draw(); });
  $('#cmp-refresh').addEventListener('click', () => fetchData({keepOld: true}));
}

export async function load() {
  readUrl(viewIds);
  sync();
  if (state.data?.ready && $('#cmp-view')) draw();       // back / forward and tab revisits redraw from memory
  else await fetchData();
}
