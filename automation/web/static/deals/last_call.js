// static/deals/last_call.js — the /deals/last-call page. ES module.
// One reader of /deals/api/last-call, three views (cards | table | map) over the same page of rows.
// The pager, the map and the fetch/empty/error states are the /deals ones (views.js, glmap.js, state.js);
// the card is this page's own because its facts differ: a kind label, an opening bid, a confirmed price,
// a comp value. No policy and no gate live here: the server decides what a viewer gets, and it answers a
// viewer with no paid plan with the same fixed preview whatever this file sends.
import {load, api, esc, fmt} from '../ui/state.js';
import {renderPager, mountMap} from './views.js';

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const root = $('#lc');
const FULL = root.dataset.access === 'full';
const FILTERS = ['kind', 'q', 'category', 'state', 'site', 'near', 'radius', 'min_price', 'max_price', 'closed_from', 'closed_to'];
const KEYS = [...FILTERS, 'sort', 'page', 'view'];
const DEFAULTS = {sort: 'newest', page: '1', view: 'cards'};
const VIEWS = ['cards', 'table', 'map'];
const PER_PAGE = {cards: 50, table: 50, map: 100};
const DEFAULT_RADIUS = '100';
const KIND = {no_bid: 'No bids', sold_cheap: 'Sold cheap'};
const TIMEOUT_MS = 25000;       // a page without the 039 index is a table scan

const qs = new URLSearchParams(location.search);
const st = Object.assign({}, DEFAULTS, Object.fromEntries(KEYS.map(k => [k, qs.get(k)]).filter(([, v]) => v)));
if (!VIEWS.includes(st.view)) st.view = DEFAULTS.view;
let body = null;
let map = null, mapFailed = false;

// ── formatting ──────────────────────────────────────────────────────────
// A dollar sign is for US dollars only. Another currency keeps its code; no currency on file, no price.
function money(v, currency) {
  if (v == null || !currency) return null;
  const n = Number(v).toLocaleString(undefined, {maximumFractionDigits: 2});
  return currency === 'USD' ? '$' + n : `${currency} ${n}`;
}
const day = iso => (iso ? new Date(iso).toLocaleDateString(undefined, {year: 'numeric', month: 'short', day: 'numeric'}) : '—');
const catLabel = v => String(v || 'lot').replace(/_/g, ' ');
const place = r => [r.city, r.state].filter(Boolean).map(esc).join(', ') || '—';
const sold = r => r.kind === 'sold_cheap';
const price = r => money(sold(r) ? r.final_price : r.opening_bid, r.currency);
const priceWord = r => (sold(r) ? 'sold, confirmed' : 'opening bid');
const comp = r => (sold(r) && r.comp_value != null ? money(r.comp_value, 'USD') : null);

function titleLink(r, cls) {
  const t = esc(r.title || 'Untitled lot');
  if (r.viewer_url) return `<a class="${cls}" href="${esc(r.viewer_url)}">${t}</a>`;
  if (r.url) return `<a class="${cls}" href="${esc(r.url)}" target="_blank" rel="noopener">${t}</a>`;
  return `<span class="${cls}">${t}</span>`;
}

// ── renderers ───────────────────────────────────────────────────────────
function card(r) {
  const chips = [`<span class="chip chip-mono lc-kind lc-kind--${esc(r.kind)}">${esc(KIND[r.kind] || r.kind)}</span>`];
  if (comp(r)) {
    chips.push(`<span class="chip chip-mono">comp ${esc(comp(r))}</span>`);
    chips.push(`<span class="chip chip-mono">${esc(String(r.pct_of_comp))}% of comp · ${esc(fmt.int(r.comp_count))} sales</span>`);
    const open = money(r.opening_bid, r.currency);
    if (open) chips.push(`<span class="chip chip-mono">opened ${esc(open)}</span>`);
  }
  const ext = r.url
    ? `<a class="card-ext" href="${esc(r.url)}" target="_blank" rel="noopener" aria-label="Open on ${esc(r.source_name)}"><span class="card-ext-word card-source" data-source="${esc(r.source)}">${esc(r.source_name)}</span> ↗</a>` : '';
  const photo = typeof r.photo_url === 'string' && /^https:\/\//.test(r.photo_url)
    ? `<a class="card-photo" href="${esc(r.viewer_url || r.url || '#')}" tabindex="-1" aria-hidden="true"><img src="${esc(r.photo_url)}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror="this.parentNode.remove()"></a>` : '';
  const p = price(r);
  return `<article class="card is-closed lc-card" data-source="${esc(r.source)}" data-kind="${esc(r.kind)}">
  <div class="card-band"><span class="card-cat">${esc(catLabel(r.canonical_category).toUpperCase())}${r.state ? ' · ' + esc(r.state) : ''}</span>${ext}<span class="card-timer is-closed">closed ${esc(day(r.closed_at))}</span></div>
  ${photo}
  <div class="card-price-row"><span class="card-price">${p ? esc(p) : '—'}</span><span class="card-unit">${p ? priceWord(r) : 'price not on file'}</span></div>
  ${titleLink(r, 'card-title card-link')}
  <div class="card-meta">${place(r)}</div>
  <div class="card-chips">${chips.join('')}</div>
</article>`;
}
const renderCards = rows => rows.map(card).join('');

function renderTable(rows) {
  const cell = v => (v ? esc(v) : '—');
  const tr = r => `<tr>
  <td>${titleLink(r, 'feed-td-title')}</td>
  <td><span class="lc-kind lc-kind--${esc(r.kind)}">${esc(KIND[r.kind] || r.kind)}</span></td>
  <td class="feed-td-site">${r.url ? `<a href="${esc(r.url)}" target="_blank" rel="noopener">${esc(r.source_name)} ↗</a>` : esc(r.source_name)}</td>
  <td>${place(r)}</td>
  <td class="num">${cell(money(r.opening_bid, r.currency))}</td>
  <td class="num">${cell(sold(r) ? money(r.final_price, r.currency) : null)}</td>
  <td class="num">${cell(comp(r))}</td>
  <td class="num">${comp(r) ? esc(String(r.pct_of_comp)) + '%' : '—'}</td>
  <td class="feed-td-ends">${esc(day(r.closed_at))}</td>
</tr>`;
  return `<table class="table feed-table">
<thead><tr><th scope="col">Lot</th><th scope="col">Kind</th><th scope="col" class="feed-td-site">Site</th><th scope="col">Location</th>
<th scope="col" class="num">Opening bid</th><th scope="col" class="num">Final price</th><th scope="col" class="num">Comp value</th>
<th scope="col" class="num">% of comp</th><th scope="col">Closed</th></tr></thead>
<tbody>${rows.map(tr).join('')}</tbody></table>`;
}

function popup(r) {
  const p = price(r);
  return `${titleLink(r, 'lc-pop-title')}<br><span class="mono">${esc(KIND[r.kind] || r.kind)}${p ? ' · ' + esc(p) + ' ' + priceWord(r) : ''}`
    + `${comp(r) ? ' · comp ' + esc(comp(r)) : ''}</span><br>${place(r)} · closed ${esc(day(r.closed_at))}`;
}
async function paintMap(rows) {
  const box = $('#lc-map');
  if (mapFailed) return;
  try {
    if (!map) map = await mountMap(box, {styleUrl: root.dataset.styleUrl || undefined});
  } catch (_) {
    mapFailed = true;
    box.innerHTML = '<p class="lc-map-off">The map did not load. Cards and table still work.</p>';
    return;
  }
  map.invalidateSize();
  map.setPoints(rows.filter(r => r.lat != null && r.lng != null).map(r => ({lat: r.lat, lng: r.lng, title: r.title, popup: popup(r)})));
  map.fit();
}

// ── state → URL → request ───────────────────────────────────────────────
function pushUrl() {
  const p = new URLSearchParams();
  for (const k of KEYS) { const v = st[k]; if (v && DEFAULTS[k] !== v) p.set(k, v); }
  if (!st.near) p.delete('radius');
  history.replaceState(null, '', location.pathname + (p.toString() ? '?' + p : ''));
}
function apiUrl() {
  if (!FULL) return '/deals/api/last-call';          // the preview takes no filter and no page
  const p = new URLSearchParams();
  for (const k of FILTERS) if (st[k]) p.set(k, st[k]);
  if (!st.near) p.delete('radius');
  p.set('sort', st.sort); p.set('page', st.page || '1'); p.set('per_page', String(PER_PAGE[st.view]));
  return '/deals/api/last-call?' + p;
}
function set(patch) {
  Object.assign(st, patch, {page: '1'});
  pushUrl(); syncControls(); loadRows();
}

function syncControls() {
  $('#lc-q').value = st.q || '';
  $$('#lc-kind .seg-btn').forEach(b => b.classList.toggle('is-active', (b.dataset.value || '') === (st.kind || '')));
  $('#lc-sort').value = st.sort;
  for (const [id, k] of [['category', 'category'], ['state', 'state'], ['site', 'site'], ['near', 'near'],
    ['min-price', 'min_price'], ['max-price', 'max_price'], ['closed-from', 'closed_from'], ['closed-to', 'closed_to']]) {
    const el = $('#lc-' + id); if (el.value !== (st[k] || '')) el.value = st[k] || '';
  }
  $('#lc-radius').value = st.radius || DEFAULT_RADIUS;
  $('#lc-radius-out').value = `${st.radius || DEFAULT_RADIUS} mi`;
  $$('#lc-view [data-view]').forEach(b => {
    const on = b.dataset.view === st.view;
    b.classList.toggle('is-active', on); b.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
  $('#lc-grid').hidden = st.view === 'table';
  $('#lc-table').hidden = st.view !== 'table';
  $('#lc-map').hidden = st.view !== 'map';
}

function paintMeta() {
  const count = $('#lc-count'), note = $('#lc-note'), pager = $('#lc-pager');
  const notes = [];
  if (!body) { count.textContent = ''; pager.hidden = true; note.hidden = true; return; }
  if (!FULL) {
    count.innerHTML = body.total != null
      ? `the <strong>${esc(fmt.int(body.rows.length))}</strong> newest of ${esc(fmt.int(body.total))} lots` : '';
    if (body.warming) notes.push('The list is being read for the first time. Reload this page in a minute.');
  } else {
    const near = body.near;
    count.innerHTML = near && near.resolved === false
      ? `<strong>0</strong> lots · we could not place “${esc(near.label)}”. Try a 5-digit ZIP.`
      : `<strong>${esc(fmt.int(body.total))}${body.total_capped ? '+' : ''}</strong> lot${body.total === 1 ? '' : 's'}`
        + (near ? ` · within ${esc(String(near.radius))} mi of ${esc(near.label)}` : '');
    if (!body.sold_cheap_ready) notes.push('Sold cheap lots are still being compared. They join the list in a minute.');
    if (body.total_capped) notes.push('This list is longer than 10,000 lots. Add a filter or a date range to reach the older ones.');
    if (st.sort === 'discount') notes.push('Only a sold lot has a comp, so this order lists Sold cheap lots.');
  }
  if (st.view === 'map') notes.push('The map shows the lots on this page that have a known city.');
  note.textContent = notes.join(' '); note.hidden = !notes.length;
  pager.innerHTML = FULL ? renderPager(body) : '';
  pager.hidden = !pager.innerHTML;
}

async function loadRows() {
  const view = st.view, table = view === 'table';
  const el = table ? $('#lc-table') : $('#lc-grid');
  const got = await load(el, ({signal}) => api(apiUrl(), {signal}), {
    skeleton: table ? 'row' : 'card', count: 8, timeoutMs: TIMEOUT_MS,
    isEmpty: b => !b.rows.length,
    empty: FULL ? {glyph: '⌕', title: 'No lots match these filters', body: 'Try fewer filters or a wider date range.',
      cta: {label: 'Clear filters', onClick: clearAll}}
      : {glyph: '◌', title: 'The list is not ready yet', body: 'Reload this page in a minute.'},
    render: b => (table ? renderTable(b.rows) : renderCards(b.rows)),
    errorMessage: err => (err.status === 429 ? 'Too many requests. Wait a minute and try again.'
      : 'The list did not load. ' + (err.status ? `The server said ${err.status}.` : 'The server did not answer in time.')),
  });
  if (st.view !== view) return;                      // the reader moved on
  body = got || null;
  paintMeta();
  if (body && view === 'map') paintMap(body.rows);
}

function clearAll() {
  for (const k of FILTERS) delete st[k];
  set({sort: DEFAULTS.sort});
}

// ── wiring ──────────────────────────────────────────────────────────────
const later = (ms, fn) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
$('#lc-q').addEventListener('input', later(350, e => set({q: e.target.value.trim()})));
$('#lc-kind').addEventListener('click', e => { const b = e.target.closest('.seg-btn'); if (b) set({kind: b.dataset.value}); });
$('#lc-sort').addEventListener('change', e => set({sort: e.target.value}));
for (const [id, k] of [['category', 'category'], ['state', 'state'], ['site', 'site'], ['closed-from', 'closed_from'], ['closed-to', 'closed_to']]) {
  $('#lc-' + id).addEventListener('change', e => set({[k]: e.target.value}));
}
const onPrice = later(400, () => set({min_price: $('#lc-min-price').value, max_price: $('#lc-max-price').value}));
for (const id of ['min-price', 'max-price']) $('#lc-' + id).addEventListener('input', onPrice);
$('#lc-near').addEventListener('input', later(500, e => set({near: e.target.value.trim(), radius: $('#lc-radius').value})));
$('#lc-radius').addEventListener('input', e => { $('#lc-radius-out').value = `${e.target.value} mi`; });
$('#lc-radius').addEventListener('change', e => { if (st.near) set({radius: e.target.value}); else st.radius = e.target.value; });
$('#lc-clear').addEventListener('click', clearAll);
$('#lc-filters-toggle').addEventListener('click', e => {
  const panel = $('#lc-panel'); panel.hidden = !panel.hidden;
  e.currentTarget.setAttribute('aria-expanded', panel.hidden ? 'false' : 'true');
});
$('#lc-view').addEventListener('click', e => {
  const b = e.target.closest('[data-view]');
  if (!b || b.dataset.view === st.view) return;
  st.view = b.dataset.view; st.page = '1';
  pushUrl(); syncControls(); loadRows();
});
$('#lc-pager').addEventListener('click', e => {
  const b = e.target.closest('[data-page]');
  if (!b || b.disabled) return;
  st.page = String(Math.max(1, Number(b.dataset.page) || 1));
  pushUrl();
  loadRows().then(() => $('.lc-viewbar').scrollIntoView({block: 'start'}));
});

// Filter choices: the public facets (the values only; their counts are for live lots).
api('/deals/api/facets').then(f => {
  const fill = (sel, items, label) => items.forEach(i => {
    const o = document.createElement('option'); o.value = i.value; o.textContent = label(i); sel.appendChild(o);
  });
  fill($('#lc-category'), f.categories || [], i => catLabel(i.value));
  fill($('#lc-state'), f.states || [], i => i.value);
  fill($('#lc-site'), f.sites || [], i => i.name || i.value);
  syncControls();
}).catch(() => { /* the selects keep "All" */ });

if (FULL && FILTERS.some(k => st[k] && k !== 'kind' && k !== 'q')) { $('#lc-panel').hidden = false; }
syncControls();
loadRows();
