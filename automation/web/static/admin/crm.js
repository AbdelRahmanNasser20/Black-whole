// static/admin/crm.js — Sales › Customers, the ONE screen: the customer list, the map of the SAME filtered
// people, and the person panel. Ported in behaviour from the Marketplace CRM (list ↔ map ↔ detail), in the
// admin's own vanilla modules: no framework, the shared Leaflet helper (static/admin_map.js, window.AdminMap).
//
// One read: GET /api/sales-crm (automation/sales_crm.py) answers the list rows, every pin, the site-lead
// layers, our lots and the chips. The SERVER filters; this file only draws and keeps the list and the map in
// step. Two writes, both about the person: a note (sales_ui.js → /api/people/notes) and the stage
// (POST /api/people/stage). Nothing here writes to a buyer.
//
// State lives in the URL: cq search, cs stages, cf / ct dates, cc min chairs, cw waiting, ca map area,
// co layers off, ck the open person; ?src= and ?lot= are the shared source and lot choices (sales_ui.js).
import {$, $$, escapeHtml, escapeAttr, getParams, setParams, toast} from './shared.js';
import {load as uiLoad, pending, api} from '../ui/state.js';
import {leadHead, leadFacts, srcChip, ageTag, ago, noteSlot, wireNotes, hydrateNotes,
        readSources, writeSources, sourceChips, toggleSource,
        readLots, writeLots, wireLots, renderLots, lotTags} from './sales_ui.js';
import {personHtml} from './people.js';
import {replySlot, wireReply, hydrateReply} from './reply.js';

const LAYERS = ['people', 'inquiries', 'subscribers', 'lots'];
const LEAD_LABEL = {inquiries: 'Inquiry', subscribers: 'Subscriber'};
const DAY = /^\d{4}-\d{2}-\d{2}$/;
const filter = {q: '', sources: null, lots: null, stages: [], since: '', until: '', min: '', waiting: false,
                area: false, off: new Set()};
let data = null;            // the last payload
let selected = '';          // the open person's key
let map = null;             // AdminMap handle
let lotGroup = null;        // our lots: their own layer, never clustered with people
let ring = null;            // the marker around the selected person
let mapFailed = false;
let fitted = false;
let moveTimer = null;
let moreSeen = false;     // "More filters" opens by itself only once
let quietMove = false;      // a pan this file made: it must not read as "the operator moved the map"

// ───────── pure helpers (also read by the tests) ─────────

/** `<option>`s for the stage picker. `stages` = the server chips; "No stage" is not a stage to pick. */
export function stageOptions(stages, current) {
  const real = (stages || []).filter(s => s.key !== 'none');
  const known = real.some(s => s.key === current);
  return (known ? '' : `<option value="" selected>${escapeHtml(current || 'no stage')}</option>`)
    + real.map(s => `<option value="${escapeAttr(s.key)}"${s.key === current ? ' selected' : ''}>${escapeHtml(s.label)}</option>`).join('');
}

/** The key after a step in the list: `dir` = +1 / -1 from `current`. No current = the first (or last) row. */
export function stepKey(keys, current, dir) {
  if (!keys.length) return '';
  const at = keys.indexOf(current);
  if (at < 0) return dir > 0 ? keys[0] : keys[keys.length - 1];
  return keys[Math.min(keys.length - 1, Math.max(0, at + dir))];
}

const stageLabel = (key) => (data?.chips?.stages || []).find(s => s.key === key)?.label || key || '';
const stageClass = (key) => 'crm-stage crm-stage--' + String(key || 'none').replace(/[^a-z_]/g, '');
const rowName = (r) => r.name || r.phone || r.email || 'No name';

// ───────── URL ↔ controls ─────────

function readParams() {
  const p = getParams();
  filter.q = p.cq || p.pq || '';
  filter.stages = (p.cs || '').split(',').filter(Boolean);
  filter.since = DAY.test(p.cf || '') ? p.cf : '';
  filter.until = DAY.test(p.ct || '') ? p.ct : '';
  filter.min = /^\d+$/.test(p.cc || '') ? p.cc : '';
  filter.waiting = p.cw === '1';
  filter.area = p.ca === '1';
  filter.off = new Set((p.co || '').split(',').filter(l => LAYERS.includes(l)));
  filter.sources = readSources();
  filter.lots = readLots();
  selected = p.ck || p.pk || '';
  syncControls();
}

function writeParams() {
  setParams({cq: filter.q, cs: filter.stages.join(','), cf: filter.since, ct: filter.until, cc: filter.min,
             cw: filter.waiting ? '1' : '', ca: filter.area ? '1' : '', co: [...filter.off].join(','),
             ck: selected, pq: '', pk: ''});
  writeSources(filter.sources);
  writeLots(filter.lots);
}

function syncControls() {
  const set = (id, v) => { const el = $(id); if (el && el.value !== v) el.value = v; };
  set('#crm-search', filter.q);
  set('#crm-since', filter.since);
  set('#crm-until', filter.until);
  set('#crm-min', filter.min);
  const check = (id, on) => { const el = $(id); if (el) el.checked = on; };
  check('#crm-waiting', filter.waiting);
  check('#crm-area', filter.area);
  $$('#crm-layers [data-layer]').forEach(b => {
    const on = !filter.off.has(b.dataset.layer);
    b.classList.toggle('is-active', on);
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
}

function apiUrl() {
  const sp = new URLSearchParams();
  if (filter.q) sp.set('q', filter.q);
  if (filter.sources) sp.set('sources', filter.sources.join(','));
  if (filter.lots) sp.set('lots', filter.lots.join(','));
  if (filter.stages.length) sp.set('stages', filter.stages.join(','));
  if (filter.since) sp.set('since', filter.since);
  if (filter.until) sp.set('until', filter.until);
  if (filter.min) sp.set('min_chairs', filter.min);
  if (filter.waiting) sp.set('waiting', '1');
  if (filter.area && map) sp.set('bbox', map.bboxParam());
  const qs = sp.toString();
  return '/api/sales-crm' + (qs ? '?' + qs : '');
}

function setFilter(patch) {
  Object.assign(filter, patch);
  writeParams();
  syncControls();
  return loadScreen({keepOld: true});
}

// ───────── the list ─────────

function rowHtml(r) {
  const facts = [r.chairs ? `${Number(r.chairs).toLocaleString()} chairs` : '', r.place || 'no location'].filter(Boolean).join(' · ');
  const line = r.next ? `<span class="crm-next-label">Next</span> ${escapeHtml(r.next)}` : escapeHtml(r.snippet || '');
  return `<div class="crm-row${r.waiting ? ' is-waiting' : ''}${r.key === selected ? ' is-selected' : ''}" role="option" tabindex="0"`
    + ` data-key="${escapeAttr(r.key)}" aria-selected="${r.key === selected ? 'true' : 'false'}">`
    + `<div class="crm-row-top"><span class="crm-name">${escapeHtml(rowName(r))}</span>`
    + (r.stage ? `<span class="${stageClass(r.stage)}">${escapeHtml(stageLabel(r.stage))}</span>` : '')
    + `<span class="crm-ago">${escapeHtml(ago(r.last_at) || '')}</span></div>`
    + `<div class="crm-row-facts${r.lat == null ? ' is-nowhere' : ''}">${escapeHtml(facts)}${lotTags(r.lots, 2)}</div>`
    + (line ? `<div class="crm-row-line">${line}</div>` : '') + '</div>';
}

function listHtml(d) {
  const more = d.total > d.people.length
    ? `<p class="crm-dim crm-more">Showing the first ${d.people.length} of ${d.total}. Narrow the filters to see the others. Every one of them with a location is on the map.</p>` : '';
  return `<div class="crm-rows" role="listbox" aria-label="Customers">${d.people.map(rowHtml).join('')}</div>${more}`;
}

function renderCount() {
  const el = $('#crm-count');
  if (!el || !data) return;
  el.innerHTML = `<strong>${escapeHtml(String(data.total))}</strong> customer${data.total === 1 ? '' : 's'}`
    + ` · <strong>${escapeHtml(String(data.waiting_us))}</strong> waiting`
    + ` · ${escapeHtml(String(data.located))} on map`;
}

function renderChips() {
  const c = data.chips;
  const src = $('#crm-sources');
  if (src) src.innerHTML = sourceChips(c.sources);
  renderLots($('#crm-lots'), c.lots);
  const st = $('#crm-stages');
  if (st) st.innerHTML = c.stages.filter(s => s.count || s.on).map(s =>
    `<button type="button" class="seg-btn${s.on ? ' is-active' : ''}" data-stage="${escapeAttr(s.key)}" aria-pressed="${s.on ? 'true' : 'false'}">`
    + `${escapeHtml(s.label)} <span class="src-n">${escapeHtml(String(s.count))}</span></button>`).join('');
  // "More filters" says how many of its filters are on, and opens by itself on the first load when one is
  const srcChanged = c.sources.some(x => x.on === (x.key === 'old_marketplace'));
  const on = [filter.since, filter.until, filter.min, srcChanged, filter.lots?.length].filter(Boolean).length;
  const moreOn = $('#crm-more-on');
  if (moreOn) moreOn.textContent = on ? `· ${on} on` : '';
  if (on && !moreSeen) { const more = $('#crm-more'); if (more) more.open = true; }
  moreSeen = true;
  const n = {people: data.pins.length, inquiries: data.leads.inquiries.length,
             subscribers: data.leads.subscribers.length, lots: data.lots.length};
  for (const l of LAYERS) { const el = $(`#crm-n-${l}`); if (el) el.textContent = ` ${n[l]}`; }
}

// ───────── the map ─────────

async function ensureMap() {
  if (map || mapFailed) return;
  const box = $('#crm-map');
  if (!box || !window.AdminMap) { mapFailed = true; return; }
  try {
    map = await window.AdminMap.mount(box);
    lotGroup = window.L.layerGroup().addTo(map.leaflet);
    map.onViewport(() => {
      if (quietMove) { quietMove = false; return; }
      if (!filter.area) return;
      clearTimeout(moveTimer);
      moveTimer = setTimeout(() => loadScreen({keepOld: true}), 400);
    });
  } catch (err) {
    mapFailed = true;
    box.textContent = 'The map did not load. The list is complete.';
    box.classList.add('crm-map-failed');
  }
}

function lotPopup(l) {
  return `<strong>${escapeHtml(l.title || 'Lot ' + l.lot_id)}</strong><br>`
    + [l.quantity ? `${escapeHtml(Number(l.quantity).toLocaleString())} chairs in stock` : '',
       l.price_per_chair ? `$${escapeHtml(String(l.price_per_chair))} per chair` : '', escapeHtml(l.place || ''),
       `<span class="mono">lot ${escapeHtml(l.lot_id)}</span>`].filter(Boolean).join('<br>');
}

function drawRing() {
  if (!map) return;
  if (ring) { ring.remove(); ring = null; }
  const pin = selected && data ? data.pins.find(p => p.key === selected) : null;
  if (!pin || filter.off.has('people')) return;
  ring = window.L.marker([pin.lat, pin.lon], {
    icon: window.L.divIcon({className: 'crm-ring', iconSize: [30, 30], html: ''}), interactive: false, zIndexOffset: 2000,
  }).addTo(map.leaflet);
}

function drawMap() {
  if (!map || !data) return;
  map.invalidateSize();                               // the pane was hidden when the page loaded
  const points = [];
  if (!filter.off.has('people')) {
    for (const p of data.pins) {
      points.push({lat: p.lat, lng: p.lon, title: p.name || '',
                   cls: `crm-pin ${stageClass(p.stage).split(' ')[1]}${p.waiting ? ' is-waiting' : ''}`,
                   onClick: () => selectKey(p.key, {from: 'map'})});
    }
  }
  for (const layer of ['inquiries', 'subscribers']) {
    if (filter.off.has(layer)) continue;
    for (const it of data.leads[layer]) {
      points.push({lat: it.lat, lng: it.lon, title: it.name || '', cls: `crm-pin crm-pin-${layer}`, onClick: () => openLead(it)});
    }
  }
  map.setPoints(points);
  lotGroup.clearLayers();
  if (!filter.off.has('lots')) {
    for (const l of data.lots) {
      window.L.marker([l.lat, l.lon], {
        icon: window.L.divIcon({className: 'crm-lot', iconSize: [18, 18], html: ''}), title: l.title || '', zIndexOffset: 1000,
      }).bindPopup(lotPopup(l), {maxWidth: 280}).addTo(lotGroup);
    }
  }
  // fit once, and only while the map has a size: on a phone it is hidden until the Map view is picked
  if (!fitted && points.length && !filter.area && $('#crm-map')?.offsetWidth) { quietMove = true; map.fit(); fitted = true; }
  drawRing();
}

// ───────── selection: the list, the map and the panel stay in step ─────────

function markRows() {
  $$('#crm-list .crm-row').forEach(el => {
    const on = el.dataset.key === selected;
    el.classList.toggle('is-selected', on);
    el.setAttribute('aria-selected', on ? 'true' : 'false');
  });
}

/** Bring the open person's pin into view. Not while "Only this map area" is on: the move would change the list. */
function showPin() {
  const pin = selected && data ? data.pins.find(p => p.key === selected) : null;
  if (!pin || !map || filter.area || !$('#crm-map')?.offsetWidth) return;
  quietMove = true;
  map.leaflet.setView([pin.lat, pin.lon], Math.max(map.leaflet.getZoom(), 5));
}

/** Open one person. `from` = 'list' (the map goes to the pin) | 'map' (the list scrolls to the row) | 'url'. */
export function selectKey(key, {from = 'list'} = {}) {
  if (!key) return closePerson();
  selected = key;
  setParams({ck: key});
  markRows();
  const row = $$('#crm-list .crm-row').find(el => el.dataset.key === key);
  const box = $('#crm-list');                          // scroll the list box only, never the page
  if (row && box && from !== 'list' && box.scrollHeight > box.clientHeight) {
    box.scrollTop = row.offsetTop - box.clientHeight / 3;   // .crm-list is the row's offset parent
  }
  if (from !== 'map') showPin();
  drawRing();
  openPerson(key);
  return key;
}

function showPanel(title) {
  const panel = $('#crm-person');
  if (!panel) return null;
  panel.hidden = false;
  $('#crm-body')?.classList.add('has-person');
  $('#crm-person-title').textContent = title;
  setView('person');
  map?.invalidateSize();
  return $('#crm-person-body');
}

function stageBar(p) {
  return `<div class="crm-stage-bar"><label for="crm-stage-pick">Stage</label>`
    + `<select class="select" id="crm-stage-pick" data-key="${escapeAttr(p.key)}" data-stage="${escapeAttr(p.stage || '')}">`
    + `${stageOptions(data?.chips?.stages, p.stage || '')}</select>`
    + `<span class="crm-dim">${escapeHtml((p.sources || []).map(s => (data?.chips?.sources || []).find(c => c.key === s)?.label || s).join(' · '))}</span></div>`;
}

function openPerson(key) {
  const body = showPanel('Customer');
  if (!body) return;
  uiLoad(body, ({signal}) => api('/api/people/person?key=' + encodeURIComponent(key), {signal}), {
    skeleton: 'line', count: 8,
    render: (p) => stageBar(p) + personHtml(p, {reply: replySlot(p)}),   // the name is the first line of personHtml
    errorMessage: (err) => err.status === 404 ? 'This customer is not on file any more.'
      : err.status ? `Couldn't load this customer. The server said ${err.status}.`
                   : "Couldn't load this customer. The database didn't answer in 15 s.",
  }).then(() => { hydrateNotes(body); hydrateReply(body); });
}

function openLead(it) {
  const body = showPanel(LEAD_LABEL[it.layer] || 'Site lead');
  if (!body) return;
  selected = '';
  setParams({ck: ''});
  markRows();
  drawRing();
  const who = {name: it.name || '', phone: it.phone || '', email: it.email || ''};
  delete body.dataset.state;
  body.innerHTML = `<div class="crm-lead-band">${it.status ? srcChip(it.status) : ''}${ageTag(it.last_at)}</div>`
    + leadHead(who)
    + leadFacts([it.chairs ? `${Number(it.chairs).toLocaleString()} chairs` : '', it.place || 'No location on file'])
    + (it.detail ? `<p class="crm-detail">${escapeHtml(it.detail)}</p>` : '')
    + noteSlot(who)
    + `<p class="crm-dim">Not a customer in the CRM yet. Work this row on the ${it.layer === 'inquiries' ? 'Inquiries' : 'Subscribers'} view. A note here makes them one.</p>`;
  hydrateNotes(body);
}

function closePerson() {
  selected = '';
  setParams({ck: ''});
  const panel = $('#crm-person');
  if (panel) panel.hidden = true;
  $('#crm-body')?.classList.remove('has-person');
  markRows();
  drawRing();
  if ($('#crm-body')?.dataset.view === 'person') setView('list');
  map?.invalidateSize();
  return '';
}

async function changeStage(select) {
  const key = select.dataset.key, stage = select.value, was = select.dataset.stage;
  if (!stage || stage === was) return;
  select.disabled = true;
  try {
    await api('/api/people/stage', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                    body: JSON.stringify({key, stage})});
    toast(`Stage: ${stageLabel(stage)}.`, 'ok');
    select.dataset.stage = stage;
    await loadScreen({keepOld: true});
    if (selected === key) openPerson(key);
  } catch (err) {
    select.value = was;
    toast('The stage was not saved: ' + (err.message || err), 'err');
  } finally { select.disabled = false; }
}

// ───────── phone: one of list / map / person at a time ─────────

function setView(view) {
  const body = $('#crm-body');
  if (!body) return;
  body.dataset.view = view;
  $$('#crm-views [data-crm-view]').forEach(b => {
    const on = b.dataset.crmView === view;
    b.classList.toggle('is-active', on);
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
    if (b.dataset.crmView === 'person') b.disabled = $('#crm-person')?.hidden !== false;
  });
  if (view === 'map') setTimeout(() => { map?.invalidateSize(); drawMap(); showPin(); }, 0);
}

// ───────── load ─────────

async function loadScreen({keepOld = false} = {}) {
  const el = $('#crm-list');
  if (!el) return undefined;
  await ensureMap();
  await uiLoad(el, ({signal}) => api(apiUrl(), {signal}).then(d => (data = d)), {
    skeleton: 'row', count: 8, keepOld,
    isEmpty: (d) => { renderCount(); renderChips(); return !d.people.length; },
    empty: {title: 'No customers match', body: 'Clear the search, a chip, or "Only this map area" to see everyone.'},
    render: listHtml,
    errorMessage: (err) => err.status ? `Couldn't load customers. The server said ${err.status}.`
                                      : "Couldn't load customers. The database didn't answer in 15 s.",
  });
  if (data) drawMap();
  return data;
}

// ───────── mount ─────────

let mounted = false;
let typeTimer = null;
const paneOpen = () => { const p = $('[data-pane="crm"]'); return !!p && !p.hidden; };
const typing = (el) => !!el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName || ''));

export function mount() {
  if (mounted) return;
  mounted = true;
  const list = $('#crm-list');
  const pane = list?.closest('[data-pane]');
  if (list && pane?.hidden) { delete list.dataset.state; list.removeAttribute('aria-busy'); }
  $('#crm-search')?.addEventListener('input', (e) => {
    clearTimeout(typeTimer);
    const q = e.target.value.trim();
    typeTimer = setTimeout(() => setFilter({q}), 300);
  });
  $('#crm-since')?.addEventListener('change', (e) => setFilter({since: e.target.value}));
  $('#crm-until')?.addEventListener('change', (e) => setFilter({until: e.target.value}));
  $('#crm-min')?.addEventListener('input', (e) => {
    clearTimeout(typeTimer);
    const min = /^\d+$/.test(e.target.value) && Number(e.target.value) > 0 ? e.target.value : '';
    typeTimer = setTimeout(() => setFilter({min}), 300);
  });
  $('#crm-waiting')?.addEventListener('change', (e) => setFilter({waiting: e.target.checked}));
  $('#crm-area')?.addEventListener('change', (e) => setFilter({area: e.target.checked}));
  $('#crm-refresh')?.addEventListener('click', (e) => { pending(e.currentTarget, '↻ loading…', () => loadScreen({keepOld: true})); });
  $('#crm-sources')?.addEventListener('click', (e) => {
    const chip = e.target.closest('[data-source]');
    const next = chip && data ? toggleSource(data.chips.sources, chip.dataset.source) : undefined;
    if (next !== undefined) setFilter({sources: next});          // undefined = the last source stays on
  });
  wireLots($('#crm-lots'), () => data?.chips?.lots || [], (lots) => setFilter({lots}));
  $('#crm-stages')?.addEventListener('click', (e) => {
    const chip = e.target.closest('[data-stage]');
    if (!chip) return;
    const on = new Set(filter.stages);
    if (on.has(chip.dataset.stage)) on.delete(chip.dataset.stage); else on.add(chip.dataset.stage);
    setFilter({stages: [...on]});
  });
  $$('#crm-layers [data-layer]').forEach(b => b.addEventListener('click', () => {
    const l = b.dataset.layer;
    if (filter.off.has(l)) filter.off.delete(l); else filter.off.add(l);
    writeParams();
    syncControls();
    drawMap();
  }));
  $$('#crm-views [data-crm-view]').forEach(b => b.addEventListener('click', () => setView(b.dataset.crmView)));
  list?.addEventListener('click', (e) => {
    const row = e.target.closest('.crm-row');
    if (row) selectKey(row.dataset.key, {from: 'list'});
  });
  list?.addEventListener('keydown', (e) => {
    const row = e.target.closest('.crm-row');
    if (row && (e.code === 'Enter' || e.code === 'Space')) { e.preventDefault(); selectKey(row.dataset.key, {from: 'list'}); }
  });
  const body = $('#crm-person-body');
  wireNotes(body);
  body?.addEventListener('change', (e) => { if (e.target.id === 'crm-stage-pick') changeStage(e.target); });
  wireReply(body, {onSent: async (key) => { await loadScreen({keepOld: true}); if (selected === key) openPerson(key); }});
  $('#crm-person-close')?.addEventListener('click', closePerson);
  // j / k step through the list, / goes to the search box, Escape closes the person. Physical keys (e.code):
  // an Arabic layout types other characters on the same keys.
  document.addEventListener('keydown', (e) => {
    if (!paneOpen() || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.code === 'Escape' && !$('#crm-person')?.hidden) { closePerson(); return; }
    if (typing(e.target) || !data) return;
    if (e.code === 'Slash') { e.preventDefault(); $('#crm-search')?.focus(); return; }
    if (e.code === 'KeyJ' || e.code === 'KeyK') {
      e.preventDefault();
      const next = stepKey(data.people.map(r => r.key), selected, e.code === 'KeyJ' ? 1 : -1);
      if (next) selectKey(next, {from: 'keys'});
    }
  });
}

export async function load() {
  readParams();
  const el = $('#crm-list');
  await loadScreen({keepOld: !!el && el.dataset.state === 'ready'});
  if (selected) selectKey(selected, {from: 'url'});
  else setView($('#crm-body')?.dataset.view || 'list');
  return data;
}
