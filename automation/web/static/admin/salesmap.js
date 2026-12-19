// static/admin/salesmap.js — Sales › Map: inquiries, subscribers and CRM people as pins, our lots as a fixed layer.
// Read-only. GET /api/sales-map (automation/sales_map.py) answers the filtered pins, the lots, the people with
// no location and the counts. The filters are server-side; the four layer switches hide pins in the browser.
// The map is the shared Leaflet helper (static/admin_map.js, window.AdminMap). A pin opens the same person
// panel as the list views: the Customers panel for a CRM person, the lead block + notes for a site lead.
// State lives in the URL: ?mo= layers off, ?src= sources and ?lot= lots (shared with Customers, sales_ui.js), ?mf= ?mt= dates,
// ?mc= min chairs, ?mw=1 waiting on us.
import {$, $$, escapeHtml, escapeAttr, getParams, setParams} from './shared.js';
import {load as uiLoad, pending, api} from '../ui/state.js';
import {leadHead, leadFacts, srcChip, ageTag, noteSlot, wireNotes, hydrateNotes,
        readSources, writeSources, sourceChips, toggleSource} from './sales_ui.js';
import {readLots, writeLots, wireLots, renderLots, lotTags} from './sales_ui.js';
import {personHtml, nameOf} from './people.js';

const LAYERS = ['inquiries', 'subscribers', 'buyers', 'lots'];
const LAYER_LABEL = {inquiries: 'Inquiry', subscribers: 'Subscriber', buyers: 'Customer'};
const filter = {off: new Set(), sources: null, lots: null, since: '', until: '', min: '', waiting: false};
let data = null;          // the last payload
let map = null;           // AdminMap handle
let lotGroup = null;      // Leaflet layer group for the lots (never clustered with people)
let mapFailed = false;
let fitted = false;

// ───────── URL ↔ controls ─────────

function readParams() {
  const p = getParams();
  filter.off = new Set((p.mo || '').split(',').filter(l => LAYERS.includes(l)));
  filter.sources = readSources();
  filter.lots = readLots();
  filter.since = /^\d{4}-\d{2}-\d{2}$/.test(p.mf || '') ? p.mf : '';
  filter.until = /^\d{4}-\d{2}-\d{2}$/.test(p.mt || '') ? p.mt : '';
  filter.min = /^\d+$/.test(p.mc || '') ? p.mc : '';
  filter.waiting = p.mw === '1';
  syncControls();
}

function writeParams() {
  setParams({mo: [...filter.off].join(','), mf: filter.since, mt: filter.until, mc: filter.min, mw: filter.waiting ? '1' : ''});
  writeSources(filter.sources);
  writeLots(filter.lots);
}

function press(btn, on) {
  btn.classList.toggle('is-active', on);
  btn.setAttribute('aria-pressed', on ? 'true' : 'false');
}

function syncControls() {
  $$('#smap-layers [data-layer]').forEach(b => press(b, !filter.off.has(b.dataset.layer)));
  const set = (id, v) => { const el = $(id); if (el && el.value !== v) el.value = v; };
  set('#smap-since', filter.since);
  set('#smap-until', filter.until);
  set('#smap-min', filter.min);
  const w = $('#smap-waiting');
  if (w) w.checked = filter.waiting;
}

function apiUrl() {
  const sp = new URLSearchParams();
  if (filter.sources) sp.set('sources', filter.sources.join(','));
  if (filter.lots) sp.set('lots', filter.lots.join(','));
  if (filter.since) sp.set('since', filter.since);
  if (filter.until) sp.set('until', filter.until);
  if (filter.min) sp.set('min_chairs', filter.min);
  if (filter.waiting) sp.set('waiting', '1');
  const qs = sp.toString();
  return '/api/sales-map' + (qs ? '?' + qs : '');
}

// ───────── drawing ─────────

function renderSources() {
  const box = $('#smap-sources');
  if (box && data) box.innerHTML = sourceChips(data.sources);
  if (data) renderLots($('#smap-lots'), data.lot_chips);
}

function pickSource(key) {
  const next = toggleSource(data.sources, key);
  if (next === undefined) return;                     // at least one source stays on
  filter.sources = next;
  writeParams();
  loadMap();
}

function renderCounts() {
  const c = data.counts;
  const el = $('#smap-count');
  if (el) el.innerHTML = `<strong>${escapeHtml(String(c.on_map))}</strong> people on map, `
    + `<strong>${escapeHtml(String(c.unknown))}</strong> without a location`;
  for (const l of LAYERS) {
    const n = $(`#smap-n-${l}`);
    if (n) n.textContent = ` ${c[l]}`;
  }
}

function unknownRow(it, i) {
  return `<button type="button" class="smap-unknown-row" data-unknown="${i}">`
    + `<span class="smap-dot smap-${escapeAttr(it.layer)}"></span>`
    + `<span class="smap-unknown-name">${escapeHtml(it.name || it.phone || it.email || 'No name')}</span>`
    + `<span class="smap-dim">${escapeHtml([LAYER_LABEL[it.layer], it.place, it.chairs ? `${it.chairs} chairs` : '',
        it.sources.join(' · ')].filter(Boolean).join(' · '))}</span></button>`;
}

function renderUnknown() {
  const rows = data.unknown.filter(it => !filter.off.has(it.layer));
  const n = $('#smap-unknown-n');
  if (n) n.textContent = String(rows.length);
  const list = $('#smap-unknown-list');
  if (list) list.innerHTML = rows.length ? rows.map(it => unknownRow(it, data.unknown.indexOf(it))).join('')
    : '<p class="smap-dim">Every person in this view has a ZIP or a city.</p>';
}

async function ensureMap() {
  if (map || mapFailed) return;
  const box = $('#smap-map');
  try {
    map = await window.AdminMap.mount(box);
    lotGroup = window.L.layerGroup().addTo(map.leaflet);
  } catch (err) {
    mapFailed = true;
    box.textContent = 'The map did not load. The counts and the list under it are complete.';
    box.classList.add('smap-map-failed');
  }
}

function lotPopup(l) {
  return `<strong>${escapeHtml(l.title || 'Lot ' + l.lot_id)}</strong><br>`
    + [l.quantity ? `${escapeHtml(Number(l.quantity).toLocaleString())} chairs in stock` : '',
       l.price_per_chair ? `$${escapeHtml(String(l.price_per_chair))} per chair` : '', escapeHtml(l.place || ''),
       `<span class="mono">lot ${escapeHtml(l.lot_id)}</span>`].filter(Boolean).join('<br>');
}

function draw() {
  if (!data) return;
  renderCounts();
  renderUnknown();
  if (!map) return;
  map.invalidateSize();                               // the pane was hidden when the page loaded
  const points = [];
  for (const layer of ['buyers', 'subscribers', 'inquiries']) {
    if (filter.off.has(layer)) continue;
    for (const it of data.layers[layer]) {
      points.push({lat: it.lat, lng: it.lon, title: it.name || '', cls: `smap-${layer}`, onClick: () => openItem(it)});
    }
  }
  map.setPoints(points);
  lotGroup.clearLayers();
  if (!filter.off.has('lots')) {
    for (const l of data.lots) {
      window.L.marker([l.lat, l.lon], {
        icon: window.L.divIcon({className: 'smap-lot', iconSize: [18, 18], html: ''}),
        title: l.title || '', zIndexOffset: 1000,
      }).bindPopup(lotPopup(l), {maxWidth: 280}).addTo(lotGroup);
    }
  }
  if (!fitted && points.length) { map.fit(); fitted = true; }
}

async function loadMap() {
  const count = $('#smap-count');
  await ensureMap();
  try {
    data = await api(apiUrl());
  } catch (err) {
    if (count) count.textContent = err.status ? `Couldn't load the map. The server said ${err.status}.`
                                              : "Couldn't load the map. The database didn't answer in 15 s.";
    return;
  }
  renderSources();
  draw();
}

// ───────── the side panel ─────────

function leadHtml(it) {
  const who = {name: it.name || '', phone: it.phone || '', email: it.email || ''};
  return `<div class="smap-lead-band">${srcChip(LAYER_LABEL[it.layer])}${it.status ? srcChip(it.status) : ''}${ageTag(it.last_at)}</div>`
    + leadHead(who)
    + leadFacts([it.chairs ? `${Number(it.chairs).toLocaleString()} chairs` : '', it.place || 'No location on file'])
    + lotTags(it.lots)
    + (it.detail ? `<p class="smap-detail">${escapeHtml(it.detail)}</p>` : '')
    + noteSlot(who)
    + `<p class="smap-dim">Work this row on Sales › ${it.layer === 'inquiries' ? 'Inquiries' : 'Subscribers'}.</p>`;
}

function openItem(it) {
  const drawer = $('#smap-drawer'), body = $('#smap-drawer-body'), title = $('#smap-drawer-title');
  if (!drawer || !body) return;
  drawer.classList.add('is-open');
  drawer.setAttribute('aria-hidden', 'false');
  title.textContent = it.name || it.phone || it.email || 'No name';
  if (it.layer !== 'buyers') {
    delete body.dataset.state;
    body.innerHTML = leadHtml(it);
    hydrateNotes(body);
    return;
  }
  uiLoad(body, ({signal}) => api('/api/people/person?key=' + encodeURIComponent(it.key), {signal}), {
    skeleton: 'line', count: 8,
    render(p) { title.textContent = nameOf(p); return personHtml(p); },
    errorMessage: (err) => err.status === 404 ? 'This customer is not on file any more.'
      : err.status ? `Couldn't load this customer. The server said ${err.status}.`
                   : "Couldn't load this customer. The database didn't answer in 15 s.",
  }).then(() => hydrateNotes(body));
}

function closeDrawer() {
  const drawer = $('#smap-drawer');
  if (!drawer) return;
  drawer.classList.remove('is-open');
  drawer.setAttribute('aria-hidden', 'true');
}

// ───────── mount / load ─────────

let mounted = false;
let typeTimer = null;

function setFilter(patch) {
  Object.assign(filter, patch);
  writeParams();
  loadMap();
}

export function mount() {
  if (mounted) return;
  mounted = true;
  $$('#smap-layers [data-layer]').forEach(b => b.addEventListener('click', () => {
    const l = b.dataset.layer;
    if (filter.off.has(l)) filter.off.delete(l); else filter.off.add(l);
    writeParams();
    syncControls();
    draw();
  }));
  $('#smap-sources')?.addEventListener('click', (e) => {
    const b = e.target.closest('[data-source]');
    if (b && data) pickSource(b.dataset.source);
  });
  wireLots($('#smap-lots'), () => (data ? data.lot_chips : []), (lots) => setFilter({lots}));
  $('#smap-since')?.addEventListener('change', (e) => setFilter({since: e.target.value}));
  $('#smap-until')?.addEventListener('change', (e) => setFilter({until: e.target.value}));
  $('#smap-waiting')?.addEventListener('change', (e) => setFilter({waiting: e.target.checked}));
  $('#smap-min')?.addEventListener('input', (e) => {
    clearTimeout(typeTimer);
    const min = /^\d+$/.test(e.target.value) && Number(e.target.value) > 0 ? e.target.value : '';
    typeTimer = setTimeout(() => setFilter({min}), 300);
  });
  $('#smap-refresh')?.addEventListener('click', (e) => { pending(e.currentTarget, '↻ loading…', loadMap); });
  $('#smap-unknown-list')?.addEventListener('click', (e) => {
    const row = e.target.closest('[data-unknown]');
    if (row && data) openItem(data.unknown[Number(row.dataset.unknown)]);
  });
  wireNotes($('#smap-drawer-body'));
  $('#smap-drawer-close')?.addEventListener('click', closeDrawer);
  document.addEventListener('keydown', (e) => {
    if (e.code === 'Escape' && $('#smap-drawer')?.classList.contains('is-open')) closeDrawer();
  });
}

export async function load() {
  readParams();
  return loadMap();
}
