// static/site/platform/window.js — three sections of the /platform window. ES module.
//
//   Deals           REAL   the /deals page itself in a frame (/deals?embed=1): the same filters, cards, table
//                          and map, the same policy (public_deals.py), the same renderers (deals/views.js).
//                          This file only points the frame at a search; it renders no lots of its own.
//   Great deals     REAL   GET /platform/api/great-deals — lots whose bid is lowest against what similar lots
//                          closed for. Everyone sees the first few and the true count; the full list is the
//                          Standard plan's (the server decides, from the account). The locked rows are empty
//                          placeholders: no lot of the locked part is ever sent to the browser.
//   Saved searches  presets (finds_store STARTERS + searches shaped like the operator's Chairs and Auctions
//                          views) and the visitor's own searches, kept by finds_store.js — the one store.
//                          One click opens a search in Deals.
// Writes nothing to the server. The visitor's own searches go through finds_store.js only.
import {api, esc, fmt} from '../../ui/state.js';
import {STARTERS, readPending, addPending, removePending, toQuery, fromParams, describe, sameFilters} from './finds_store.js';

const $ = (s, r = document) => r.querySelector(s);

let hooks = {showSection() {}};

// ═════════════════════════════ Deals: the real page, framed ═════════════════════════════
const FRAME_BASE = '/deals?embed=1';

// `params` = URLSearchParams of /deals keys (filters, sort, dir, view). Opens Deals on that search.
export function openDeals(params) {
  const frame = $('#pf-deals-frame');
  if (!frame) return;
  const qs = params ? params.toString() : '';
  frame.src = FRAME_BASE + (qs ? '&' + qs : '');
  hooks.showSection('deals');
}

// The search the visitor has open in the frame (same origin), minus the frame's own flag.
function frameParams() {
  try {
    const p = new URLSearchParams($('#pf-deals-frame').contentWindow.location.search);
    p.delete('embed');
    return p;
  } catch { return null; }
}

function initDeals() {
  const frame = $('#pf-deals-frame'), out = $('#pf-deals-open');
  if (!frame || !out) return;
  // "Open the full page" follows the search the visitor built inside the frame.
  frame.addEventListener('load', () => {
    const p = frameParams();
    out.href = '/deals' + (p && p.toString() ? '?' + p : '');
  });
}

// ═════════════════════════════ Great deals ═════════════════════════════
const gd = {data: null, q: ''};
const money0 = (n) => '$' + Number(n).toLocaleString('en-US', {maximumFractionDigits: 0});

function closesIn(iso) {
  const s = (new Date(iso).getTime() - Date.now()) / 1000;
  if (!Number.isFinite(s) || s <= 0) return 'closed';
  if (s < 3600) return `${Math.max(1, Math.floor(s / 60))} min`;
  const h = Math.floor(s / 3600);
  return h < 48 ? `${h} h` : `${Math.floor(h / 24)} d`;
}
const safePath = (u) => (typeof u === 'string' && /^\/(?!\/)/.test(u) ? u : null);
const safePhoto = (u) => (typeof u === 'string' && /^https:\/\//.test(u) ? u : null);

function dealCard(d) {
  const url = safePath(d.url), photo = safePhoto(d.photo_url);
  const body = `${photo ? `<img class="pf-best-img" src="${esc(photo)}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror="this.remove()">` : ''}
      <span class="pf-best-score" title="Flip Score">${esc(String(d.score))}</span>
      <span class="pf-best-body">
        <span class="pf-best-title">${esc(d.title)}</span>
        <span class="pf-best-nums"><b>${esc(money0(d.bid))}</b> bid · ${esc(fmt.int(d.bid_count))} bids</span>
        <span class="pf-best-comp">Similar lots closed near ${esc(money0(d.comp_value))} (${esc(fmt.int(d.comp_count))} sales)</span>
        <span class="pf-best-meta">${d.place ? esc(d.place) + ' · ' : ''}closes in ${esc(closesIn(d.ends))}</span>
      </span>`;
  return `<li class="pf-best-card">${url ? `<a class="pf-best-link" href="${esc(url)}">${body}</a>` : `<span class="pf-best-link">${body}</span>`}</li>`;
}

// Placeholders for the locked part of the list: shape only, no lot data.
function lockedRows(n) {
  return Array.from({length: Math.min(n, 4)}, () =>
    '<li class="pf-best-card pf-gd-ghost" aria-hidden="true"><span class="pf-best-link"><span class="pf-best-body">'
    + '<span class="pf-gd-bar"></span><span class="pf-gd-bar pf-gd-bar--short"></span><span class="pf-gd-bar"></span>'
    + '</span></span></li>').join('');
}

function renderGreat() {
  const list = $('#pf-gd-list'), lock = $('#pf-gd-lock'), count = $('#pf-gd-count');
  const d = gd.data;
  if (!d) return;
  if (!d.ready) {
    list.innerHTML = '<li class="pf-row-msg">The list is being built from the latest closing prices. Look again in a few minutes.</li>';
    lock.hidden = true; count.textContent = ''; return;
  }
  if (!d.total) {
    list.innerHTML = '<li class="pf-row-msg">No live lot is far enough under its comparable sales right now.</li>';
    lock.hidden = true; count.textContent = ''; return;
  }
  count.textContent = d.tier === 'full' ? `${fmt.int(d.total)} lots` : `${fmt.int(d.lots.length)} of ${fmt.int(d.total)} lots`;
  $('#pf-n-great').textContent = fmt.int(d.total);
  const q = gd.q.toLowerCase();
  const rows = q ? d.lots.filter((x) => `${x.title} ${x.place}`.toLowerCase().includes(q)) : d.lots;
  list.innerHTML = rows.map(dealCard).join('') || '<li class="pf-row-msg">No lot on the list matches this search.</li>';
  if (d.locked > 0) {
    const ask = d.signed_in
      ? '<a class="pf-btn pf-btn--go" href="#pricing">See Standard</a>'
      : '<a class="pf-btn pf-btn--go" href="/platform/signup">Sign in free</a> <a class="pf-btn" href="#pricing">See Standard</a>';
    lock.innerHTML = `<ol class="pf-best-list pf-gd-ghosts">${lockedRows(d.locked)}</ol>
      <p class="pf-gd-lock-say"><strong>${esc(fmt.int(d.locked))} more</strong> on today's list.
        The full list is part of Standard. ${ask}</p>`;
    lock.hidden = false;
  } else lock.hidden = true;
}

async function loadGreat() {
  const list = $('#pf-gd-list');
  try {
    gd.data = await api('/platform/api/great-deals', {credentials: 'same-origin'});
  } catch {
    list.innerHTML = '<li class="pf-row-msg">The list did not load. <button class="pf-btn" type="button" data-gd-retry>Try again</button></li>';
    return;
  }
  renderGreat();
}

function initGreat() {
  const pane = $('#pf-pane-great');
  if (!pane) return;
  pane.addEventListener('click', (e) => {
    if (e.target.closest('[data-gd-retry]')) { loadGreat(); return; }
    const go = e.target.closest('[data-open]');
    if (go) openDeals(new URLSearchParams(go.dataset.open));
  });
}
export function setGreatQuery(q) { gd.q = q; renderGreat(); }

// ═════════════════════════════ Saved searches ═════════════════════════════
// Presets. The first two are shaped like the operator's own views: the Chairs feed (seating from every
// site, cheapest first, in a table — the table shows $ per chair where the title states a count) and the
// Auctions tab's "no bids, closing soon" sweep. The rest are the shared STARTERS (one list for /deals,
// the Finds page and here). Public filters only: the operator's picks and verdicts never reach /deals.
const OWN_VIEWS = [
  {id: 'chairs', name: 'Chairs, cheapest first', note: 'Seating lots from every site, lowest bid first, in a table with $ per chair.',
   filters: {category: 'seating_furniture', q: 'chairs'}, sort: 'bid', dir: 'asc', view: 'table'},
  {id: 'quiet', name: 'No bids, closing in 24 h', note: 'Lots nobody has bid on yet, ending today. Soonest first.',
   filters: {max_bids: 0, ending_within: 24}, sort: 'ends', view: 'cards'},
  {id: 'map6', name: 'Closing in 6 h, on the map', note: 'Everything ending in the next six hours, plotted.',
   filters: {ending_within: 6}, sort: 'ends', view: 'map'},
];
function presets() {
  const out = OWN_VIEWS.map((p) => ({...p}));
  for (const s of STARTERS) {
    const {name, ...filters} = s;
    if (out.some((p) => sameFilters(p.filters, filters))) continue;
    out.push({id: 's-' + name, name, filters});
  }
  return out;
}
const VIEW_WORD = {cards: 'cards', table: 'table', map: 'map'};
function presetParams(p) {
  const q = toQuery(p.filters);
  if (p.sort) q.set('sort', p.sort);
  if (p.dir) q.set('dir', p.dir);
  if (p.view) q.set('view', p.view);
  return q;
}

const ss = {q: ''};
function ssRow(name, sub, open, extra = '') {
  return `<li class="pf-ss-row">
    <button class="pf-ss-open" type="button" data-open="${esc(open)}">
      <span class="pf-ss-name">${esc(name)}</span><span class="pf-ss-sub">${esc(sub)}</span>
    </button>${extra}</li>`;
}
function renderSearches() {
  const q = ss.q.toLowerCase();
  const hit = (s) => !q || s.toLowerCase().includes(q);
  const pre = presets().filter((p) => hit(`${p.name} ${p.note || ''} ${describe(p.filters)}`));
  $('#pf-ss-presets').innerHTML = pre.map((p) => ssRow(p.name,
    (p.note || describe(p.filters)) + (p.view ? ` · opens as ${VIEW_WORD[p.view]}` : ''), presetParams(p).toString(),
    `<button class="pf-btn pf-ss-keep" type="button" data-keep="${esc(p.id)}">Save</button>`)).join('')
    || '<li class="pf-row-msg">No preset matches this search.</li>';
  const mine = readPending();
  $('#pf-n-searches').textContent = mine.length ? fmt.int(mine.length) : '';
  $('#pf-ss-count').textContent = mine.length ? `${fmt.int(mine.length)} yours` : '';
  const own = mine.filter((m) => hit(`${m.name} ${describe(m)}`));
  $('#pf-ss-mine').innerHTML = own.map((m) => ssRow(m.name || describe(m), m.name ? describe(m) : 'Your search', toQuery(m).toString(),
    `<button class="pf-ss-del" type="button" data-del="${esc(m.id)}" aria-label="Delete ${esc(m.name || describe(m))}">×</button>`)).join('')
    || `<li class="pf-row-msg">${mine.length ? 'None of yours match this search.' : 'Nothing saved yet. Open a search in Deals, then save it here.'}</li>`;
}

const SAVE_SAY = {
  saved: 'Saved. It is kept in this browser.', duplicate: 'You already have this one.',
  full: 'You have 10 saved searches, the most there is room for. Delete one first.',
  empty: 'Set a filter in Deals first: a search with no filter is every lot.',
  storage: 'This browser is not keeping data for this site, so the search could not be saved.',
};
function say(text) { $('#pf-ss-msg').textContent = text; }

function initSearches() {
  const pane = $('#pf-pane-searches');
  if (!pane) return;
  pane.addEventListener('click', (e) => {
    const keep = e.target.closest('[data-keep]');
    if (keep) {
      const p = presets().find((x) => x.id === keep.dataset.keep);
      if (p) { say(SAVE_SAY[addPending(p.filters, p.name).reason]); renderSearches(); }
      return;
    }
    const del = e.target.closest('[data-del]');
    if (del) { removePending(del.dataset.del); renderSearches(); return; }
    const go = e.target.closest('[data-open]');
    if (go) { openDeals(new URLSearchParams(go.dataset.open)); return; }
    if (e.target.closest('#pf-ss-save')) {
      const p = frameParams();
      const f = p ? fromParams(p) : null;
      say(SAVE_SAY[addPending(f || {}).reason]);
      renderSearches();
    }
  });
  renderSearches();
}
export function setSearchesQuery(q) { ss.q = q; renderSearches(); }

// ═════════════════════════════ wiring ═════════════════════════════
export const loaders = {great: loadGreat};
export function init(shellHooks) {
  hooks = {...hooks, ...shellHooks};
  initDeals(); initGreat(); initSearches();
}
