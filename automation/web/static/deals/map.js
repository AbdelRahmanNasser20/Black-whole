// static/deals/map.js — /deals?view=map (plan §8, Workstream D).
// Owns only the map box (#feed-map) and its side panel (#feed-map-panel). feed.js owns the URL, the
// grid, the toggle, and the filters; the two talk through the §6 contract:
//   feed.js → document 'feed:params'  detail = {params: URLSearchParams, total, rows}   (after every lots load)
//   map.js  → document 'feed:bbox'    detail = {bbox: 'S,W,N,E' | ''}                  (viewport moved / list restored)
//   feed.js → body[data-view="map"]   (from ?view=map or the #feed-view-toggle switch) — map.js watches it.
//   map.js  → document 'feed:view-request' detail = {view: 'cards'}                  (the empty state's "Show list")
// Public pins carry no verdicts and no distance. `photo_url` (when the server sends one) is the SOURCE site's
// own image, hotlinked like the feed card's: no referrer, removed on error.
import {load, api, esc, fmt, skeleton} from '../ui/state.js';
import {card, tickTimers} from '../ui/card.js';
import {mount as mountGlMap} from '../ui/glmap.js';   // MapLibre GL; the style URL comes from #feed-map[data-style-url]

const $ = (s, r = document) => r.querySelector(s);
const FILTER_KEYS = ['q', 'category', 'subcategory', 'state', 'max_bids', 'ending_within', 'status', 'min_price', 'max_price', 'site', 'near', 'radius'];
const PINS_CAP_LABEL = '5,000';
const VIEWPORT_DEBOUNCE_MS = 400;

let map = null;            // glmap handle (lazy — costs nothing until the map view opens)
let mounting = null;       // in-flight mount() promise
let shown = false;
let fitted = false;        // fit once per map session; later pin refreshes keep the operator's viewport
let lastParams = null;     // URLSearchParams from the last feed:params
let lastRows = [];         // rows from the last feed:params (the side list)
let pinsKey = null;        // filter signature of the pins currently on the map
let els = null;            // {box, panel, split}

const debounce = (ms, fn) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

/* ── wiring that does not depend on feed.js ─────────────────────────────── */
function ensureCss() {
  if (document.querySelector('link[href^="/static/deals/map.css"]')) return;
  const link = document.createElement('link');
  link.rel = 'stylesheet'; link.href = '/static/deals/map.css';
  document.head.appendChild(link);
}

// feed.js may have placed #feed-map and #feed-map-panel as siblings anywhere in main; the 70/30 split
// needs one grid parent, so wrap them once (idempotent).
function ensureEls() {
  if (els) return els;
  const box = $('#feed-map'), panel = $('#feed-map-panel');
  if (!box || !panel) return null;
  let split = box.closest('.feed-map-split');
  if (!split) {
    split = document.createElement('div');
    split.className = 'feed-map-split'; split.hidden = true;
    const gutter = document.createElement('div');
    gutter.className = 'feed-map-gutter'; gutter.setAttribute('role', 'separator');
    gutter.setAttribute('aria-orientation', 'vertical'); gutter.setAttribute('aria-label', 'Drag to resize the map');
    gutter.title = 'Drag to resize the map';
    box.before(split); split.append(box, gutter, panel);
    wireResize(split, box, gutter, panel);
  }
  box.setAttribute('role', 'region'); box.setAttribute('aria-label', 'Map of lots');
  panel.setAttribute('aria-label', 'Lots in view');
  els = {box, panel, split};
  return els;
}

// The visitor sizes the map: drag the gutter for width (kept in localStorage), drag the box's corner for
// height. Either way MapLibre has to be told its box changed, and the list keeps the map's height.
const SPLIT_STORE = 'feed.map.w';
function wireResize(split, box, gutter, panel) {
  try { const w = localStorage.getItem(SPLIT_STORE); if (w && /^\d{2}%$/.test(w)) split.style.setProperty('--map-w', w); } catch (_) {}
  let drag = null;
  gutter.addEventListener('pointerdown', (e) => {
    drag = {x0: e.clientX, w0: box.getBoundingClientRect().width, total: split.getBoundingClientRect().width};
    gutter.setPointerCapture(e.pointerId); gutter.classList.add('is-dragging'); split.classList.add('is-dragging');
  });
  gutter.addEventListener('pointermove', (e) => {
    if (!drag) return;
    const pct = Math.round(Math.min(80, Math.max(30, ((drag.w0 + e.clientX - drag.x0) / drag.total) * 100)));
    split.style.setProperty('--map-w', pct + '%');
  });
  const end = () => {
    if (!drag) return;
    drag = null; gutter.classList.remove('is-dragging'); split.classList.remove('is-dragging');
    try { localStorage.setItem(SPLIT_STORE, split.style.getPropertyValue('--map-w').trim()); } catch (_) {}
    if (map) map.invalidateSize();
  };
  gutter.addEventListener('pointerup', end); gutter.addEventListener('pointercancel', end);
  gutter.addEventListener('dblclick', () => { split.style.removeProperty('--map-w'); try { localStorage.removeItem(SPLIT_STORE); } catch (_) {} if (map) map.invalidateSize(); });
  let raf = 0;
  new ResizeObserver(() => {
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(() => {
      if (box.hidden) return;
      const h = box.getBoundingClientRect().height;
      if (h > 0) panel.style.height = `${Math.round(h)}px`;
      if (map) map.invalidateSize();
    });
  }).observe(box);
}

/* ── params ─────────────────────────────────────────────────────────────── */
function filterParams() {
  const src = lastParams || new URLSearchParams(location.search);
  const p = new URLSearchParams();
  for (const k of FILTER_KEYS) { const v = src.get(k); if (v) p.set(k, v); }
  return p;
}
const filterKey = (p) => [...p.entries()].sort().map(([k, v]) => `${k}=${v}`).join('&');

/* ── pins → map ─────────────────────────────────────────────────────────── */
// A deal_lots pin carries viewer_url (the archived-lot page); a pin from another recorder site has none —
// only its external url + source_name (server-normalised, see deals_sources.py).
function popupHtml(pt) {
  const place = [pt.city, pt.state].filter(Boolean).map(esc).join(', ');
  const bids = pt.bid_count ?? 0;
  const extUrl = pt.url || pt.govdeals_url;
  const links = [];
  if (pt.viewer_url) links.push(`<a href="${esc(pt.viewer_url)}">View lot</a>`);
  if (extUrl) links.push(`<a href="${esc(extUrl)}" target="_blank" rel="noopener">${esc(pt.source_name || 'GovDeals')} ↗</a>`);
  const photo = typeof pt.photo_url === 'string' && /^https:\/\//.test(pt.photo_url)
    ? `<img class="gl-popup-photo" src="${esc(pt.photo_url)}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror="this.remove()">` : '';
  return photo + `<strong>${esc(pt.title || 'Untitled lot')}</strong><br>`
    + `${place || '—'}<br>`
    + `<span class="mono">${esc(fmt.money(pt.current_bid))} · ${esc(fmt.int(bids))} bid${bids === 1 ? '' : 's'} · ⏱ ${esc(fmt.endsIn(pt.end_utc))}</span>`
    + (links.length ? `<br>${links.join(' · ')}` : '');
}

async function mountMap() {
  if (map) return map;
  if (!mounting) {
    mounting = mountGlMap(els.box, {styleUrl: els.box.dataset.styleUrl || ''}).then((m) => {
      map = m;
      let lastBbox = '';
      const announce = debounce(VIEWPORT_DEBOUNCE_MS, () => {
        if (!shown) return;
        const bbox = map.bboxParam();
        if (bbox === lastBbox) return;            // invalidateSize + fit both fire moveend — announce once
        lastBbox = bbox;
        document.dispatchEvent(new CustomEvent('feed:bbox', {detail: {bbox}}));
      });
      map.onViewport(() => { updateCount(); announce(); });
      return m;
    }).catch((err) => { mounting = null; throw err; });
  }
  return mounting;
}

async function fetchPins({signal}) {
  const p = filterParams();
  const key = filterKey(p);
  const [data] = await Promise.all([api('/deals/api/pins?' + p.toString(), {signal}), mountMap()]);
  if (signal.aborted) return data;
  const points = (data.points || []).map((pt) => ({
    lat: pt.lat, lng: pt.lng, title: pt.title || '', popup: popupHtml(pt),
  }));
  const filtersChanged = key !== pinsKey;
  map.setPoints(points);
  pinsKey = key;
  els.box.classList.remove('map-loading');
  map.invalidateSize();
  // Fit on the first load and whenever a filter changed (new pins may be off-screen); a plain refresh keeps
  // the operator's viewport. fit → moveend → feed:bbox → the grid follows.
  if ((!fitted || filtersChanged) && points.length) { fitted = true; map.fit(); }
  return data;
}

/* ── panel ──────────────────────────────────────────────────────────────── */
function listHtml() {
  return lastRows.length ? lastRows.map((r) => card(r)).join('') : skeleton('card', 3);
}

function panelHtml(data) {
  const n = map ? map.visibleCount() : (data.points || []).length;
  return `<div class="map-panel-head">
  <div class="map-panel-count"><strong class="mono" data-map-count>${esc(fmt.int(n))}</strong> lots in view</div>
  <p class="map-panel-hint">Pan or zoom to narrow the list.</p>
  ${data.capped ? `<p class="map-panel-note">Showing the first ${PINS_CAP_LABEL} pins — narrow the filters to see every lot.</p>` : ''}
</div>
<div class="grid grid-1 map-panel-list" data-map-list>${listHtml()}</div>`;
}

function updateCount() {
  const el = els && $('[data-map-count]', els.panel);
  if (el && map) el.textContent = fmt.int(map.visibleCount());
}

function renderList() {
  const list = els && $('[data-map-list]', els.panel);
  if (!list) return;
  list.innerHTML = listHtml();
  tickTimers(list);
}

function loadPanel({keepOld = false} = {}) {
  return load(els.panel, fetchPins, {
    skeleton: 'card', count: 3, keepOld,
    render: (d) => panelHtml(d),
    isEmpty: (d) => !(d.points || []).length,
    empty: {glyph: '⌖', title: 'No lots in this area', body: 'Zoom out or clear a filter.',
            cta: {label: 'Show list', onClick: showList}},
    // err.mapFailed = the map library or its style did not arrive (glmap.js); the lots themselves are fine.
    errorMessage: (err) => err.mapFailed ? 'The map could not load. The cards and the table still work.'
      : err.status ? `Couldn't load the map pins. The server said ${err.status}.`
      : `Couldn't load the map pins. ${err.message || 'Network error.'}`,
    onError: () => { if (els) els.box.classList.remove('map-loading'); },
  }).then((d) => { if (d) { tickTimers(els.panel); updateCount(); } return d; });
}

/* ── view switching ─────────────────────────────────────────────────────── */
function showMap() {
  if (!ensureEls()) return;
  if (shown) { if (map) map.invalidateSize(); return; }
  shown = true;
  els.split.hidden = false; els.box.hidden = false; els.panel.hidden = false;
  els.box.classList.add('map-loading');
  loadPanel();
}

function showList() {
  if (!els) return;
  shown = false; fitted = false;
  els.split.hidden = true; els.box.hidden = true; els.panel.hidden = true;
  document.dispatchEvent(new CustomEvent('feed:bbox', {detail: {bbox: ''}}));
  if (document.body.dataset.view === 'map') {     // feed.js owns the URL and the view — ask it to leave the map
    document.dispatchEvent(new CustomEvent('feed:view-request', {detail: {view: 'cards'}}));
  }
}

function syncView() {
  if (document.body.dataset.view === 'map') showMap(); else if (shown) showList();
}

/* ── feed contract ──────────────────────────────────────────────────────── */
document.addEventListener('feed:params', (e) => {
  const d = e.detail || {};
  lastParams = d.params instanceof URLSearchParams ? d.params : new URLSearchParams(d.params || '');
  lastRows = Array.isArray(d.rows) ? d.rows : [];
  if (!shown || !els) return;
  if (filterKey(filterParams()) !== pinsKey) loadPanel({keepOld: true});   // a filter changed (page/sort/bbox ignored)
  else if (els.panel.dataset.state === 'ready') renderList();
});

function init() {
  ensureCss();
  if (!ensureEls()) return;   // page without the §6 ids — nothing to do
  new MutationObserver(syncView).observe(document.body, {attributes: true, attributeFilter: ['data-view']});
  if (document.body.dataset.view !== 'map' && new URLSearchParams(location.search).get('view') === 'map') {
    document.body.dataset.view = 'map';   // feed.js normally sets this; cover the case where it has not yet
  }
  syncView();
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init, {once: true});
else init();

export {showMap, showList};
