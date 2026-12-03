// static/admin/customers.js — Sales › Customers: everyone we can sell to now, as a table and a map.
// Read-only. GET /api/customers = the current CRM contacts merged with the subscribers, one row per person
// (automation/lead_funnel.py::customers). The filter and the search run in the browser over that one list.
// The map is the shared MapLibre helper (static/ui/glmap.js); a failed map hides itself, the table still works.
import {$, $$, escapeHtml, escapeAttr, getParams, setParams} from './shared.js';
import {load as uiLoad, pending, api} from '../ui/state.js';
import {mount as mountMap} from '../ui/glmap.js';

const VIEWS = ['all', 'subscribers', 'crm', 'nomap'];
const filter = {view: 'all', q: ''};      // mirrors ?uview= (the search is not kept in the URL)
let items = [];
let map = null;
let mapTried = false;
const list = () => $('#cust-list');

const hasPoint = (c) => c.lat != null && c.lon != null;

function shown() {
  const q = filter.q.trim().toLowerCase();
  return items.filter(c => {
    if (filter.view === 'subscribers' && (!c.subscriber || c.subscriber === 'unsubscribed')) return false;
    if (filter.view === 'crm' && !c.in_crm) return false;
    if (filter.view === 'nomap' && hasPoint(c)) return false;
    if (!q) return true;
    return [c.name, c.phone, c.email, c.city, c.state, c.zip_code, c.source].some(v => String(v || '').toLowerCase().includes(q));
  });
}

function fmtPhone(p) {
  const d = String(p || '').replace(/\D/g, '').slice(-10);
  return d.length === 10 ? `(${d.slice(0, 3)}) ${d.slice(3, 6)}-${d.slice(6)}` : String(p || '');
}

function fmtWhen(iso) { return iso ? String(iso).slice(0, 10) : ''; }

function place(c) { return [[c.city, c.state].filter(Boolean).join(', '), c.zip_code].filter(Boolean).join(' '); }

function rowHtml(c) {
  const contact = [
    c.phone ? `<a href="tel:${escapeAttr(c.phone)}">${escapeHtml(fmtPhone(c.phone))}</a>` : '',
    c.email ? `<a href="mailto:${escapeAttr(c.email)}">${escapeHtml(c.email)}</a>` : '',
  ].filter(Boolean).join('<br>');
  const badges = [
    c.subscriber ? `<span class="badge cust-badge ${c.subscriber === 'unsubscribed' ? '' : 'cust-sub'}">${c.subscriber === 'unsubscribed' ? 'unsubscribed' : 'subscriber'}</span>` : '',
    c.in_crm ? `<span class="badge cust-badge">${escapeHtml(c.stage || 'in CRM')}</span>` : '',
  ].join(' ');
  return `<tr>
    <td><div class="cust-name">${escapeHtml(c.name || 'No name')}</div>${c.wants ? `<div class="cust-dim">${escapeHtml(c.wants)}</div>` : ''}</td>
    <td>${contact}</td>
    <td>${escapeHtml(place(c)) || '<span class="cust-dim">no location</span>'}</td>
    <td class="cust-num">${c.quantity ? escapeHtml(String(c.quantity)) : ''}</td>
    <td>${escapeHtml(c.source || '')}</td>
    <td>${badges}</td>
    <td class="cust-num">${escapeHtml(fmtWhen(c.last_at))}</td>
  </tr>`;
}

function tableFragment(rows) {
  const wrap = document.createElement('div');
  wrap.className = 'cust-table-wrap';
  wrap.innerHTML = `<table class="cust-table"><thead><tr>
      <th>Name</th><th>Contact</th><th>Where</th><th class="cust-num">Chairs</th><th>Source</th><th>Status</th><th class="cust-num">Last</th>
    </tr></thead><tbody>${rows.map(rowHtml).join('')}</tbody></table>`;
  const frag = document.createDocumentFragment();
  frag.appendChild(wrap);
  return frag;
}

function popupHtml(c) {
  return `<div class="gl-popup-item"><strong>${escapeHtml(c.name || 'No name')}</strong><br>`
       + [c.quantity ? `${escapeHtml(String(c.quantity))} chairs` : '', escapeHtml(place(c)), escapeHtml(c.source || ''),
          c.phone ? escapeHtml(fmtPhone(c.phone)) : '', c.email ? escapeHtml(c.email) : ''].filter(Boolean).join('<br>')
       + '</div>';
}

async function drawMap() {
  const box = $('#cust-map');
  const note = $('#cust-map-note');
  if (!box) return;
  if (!map && !mapTried) {
    mapTried = true;
    box.hidden = false;
    try {
      map = await mountMap(box, {styleUrl: box.dataset.styleUrl});
    } catch (err) {
      box.hidden = true;
      if (note) { note.textContent = 'The map did not load. The list below is complete.'; note.hidden = false; }
      return;
    }
  }
  if (!map) return;
  // Read the rows now, not before the mount: the filter may have changed while the map loaded.
  const points = shown().filter(hasPoint).map(c => ({lat: c.lat, lng: c.lon, title: c.name || '', popup: popupHtml(c)}));
  map.invalidateSize();   // the box was hidden when the page loaded
  map.setPoints(points);
  if (points.length) map.fit();
}

function render() {
  const el = list();
  if (!el || el.dataset.state !== 'ready') return;
  const rows = shown();
  const count = $('#cust-count');
  if (count) count.textContent = `${rows.length} of ${items.length} people · ${rows.filter(hasPoint).length} on the map`;
  el.replaceChildren(tableFragment(rows));
  drawMap();
}

function syncControls() {
  $$('#cust-view-filter .seg-btn').forEach(b => {
    const on = b.dataset.value === filter.view;
    b.classList.toggle('is-active', on);
    if (on) b.setAttribute('aria-pressed', 'true'); else b.removeAttribute('aria-pressed');
  });
}

function setView(value) {
  filter.view = VIEWS.includes(value) ? value : 'all';
  setParams({uview: filter.view === 'all' ? '' : filter.view});
  syncControls();
  render();
}

async function loadCustomers({keepOld = false} = {}) {
  const el = list();
  if (!el) return undefined;
  const out = await uiLoad(el, ({signal}) => api('/api/customers', {signal}), {
    skeleton: 'row', count: 5, keepOld,
    isEmpty(data) { items = data.items || []; return !items.length; },
    empty: {glyph: '◌', title: 'No customers yet', body: 'A site inquiry, a freight quote or a subscriber shows up here.'},
    render: () => tableFragment(shown()),
    errorMessage: (err) => err.status ? `Couldn't load customers. The server said ${err.status}.`
                                      : "Couldn't load customers. The database didn't answer in 15 s.",
  });
  render();
  return out;
}

let mounted = false;

export function mount() {
  if (mounted) return;
  mounted = true;
  const el = list();
  const pane = el?.closest('[data-pane]');
  if (el && pane?.hidden) { delete el.dataset.state; el.removeAttribute('aria-busy'); }
  $('#cust-refresh')?.addEventListener('click', (e) => { pending(e.currentTarget, '↻ loading…', () => loadCustomers({keepOld: true})); });
  $$('#cust-view-filter .seg-btn').forEach(b => b.addEventListener('click', () => setView(b.dataset.value)));
  $('#cust-search')?.addEventListener('input', (e) => { filter.q = e.target.value; render(); });
}

export async function load() {
  const p = getParams();
  filter.view = VIEWS.includes(p.uview || '') ? p.uview : 'all';
  syncControls();
  const el = list();
  return loadCustomers({keepOld: !!el && el.dataset.state === 'ready'});
}
