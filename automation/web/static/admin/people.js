// static/admin/people.js — Sales › Customers: every CRM contact as one person, who is waiting on us, and the
// merged message history. Read-only. GET /api/people (table), /api/people/stats (chips), /api/people/person
// (side panel) go through UI.load / UI.api. State lives in the URL: ?pq= search, ?pw= us|them, ?pch= channel,
// ?pk= the open person. The view key is `people` because PR #188 owns `customers`.
import {$, $$, escapeHtml, escapeAttr, getParams, setParams} from './shared.js';
import {load as uiLoad, pending, api} from '../ui/state.js';
import {leadHead, leadFacts, noteSlot, wireNotes, hydrateNotes,
        readSources, writeSources, sourceChips, toggleSource} from './sales_ui.js';
import {readLots, writeLots, wireLots, renderLots, lotTags} from './sales_ui.js';

const PAGE = 200;
const filter = {q: '', waiting: '', channel: '', sources: null, lots: null};   // mirrors ?pq= ?pw= ?pch= ?src= ?lot=
let sourceList = [];
let lotList = [];                                      // the server's lot chips: [{key, label, count, on, live}]                                   // the server's chips: [{key, label, count, on, default}]
let shown = 0;                                         // rows in the table now
const list = () => $('#ppl-list');

// ───────── URL ↔ controls ─────────

function readParams() {
  const p = getParams();
  filter.q = p.pq || '';
  filter.waiting = ['us', 'them'].includes(p.pw) ? p.pw : '';
  filter.channel = p.pch || '';
  filter.sources = readSources();
  filter.lots = readLots();
  syncControls();
}

function syncControls() {
  const search = $('#ppl-search');
  if (search && search.value !== filter.q) search.value = filter.q;
  $$('#ppl-waiting-filter .seg-btn').forEach(b => {
    const on = b.dataset.value === filter.waiting;
    b.classList.toggle('is-active', on);
    if (on) b.setAttribute('aria-pressed', 'true'); else b.removeAttribute('aria-pressed');
  });
  const channel = $('#ppl-channel');
  if (channel) channel.value = filter.channel;
}

function setFilter(patch) {
  Object.assign(filter, patch);
  setParams({pq: filter.q, pw: filter.waiting, pch: filter.channel});
  writeSources(filter.sources);
  writeLots(filter.lots);
  syncControls();
  loadPeople({keepOld: true});
}

// ───────── formatting ─────────

function fmtPhone(p) {
  const d = String(p || '');
  return d.length === 10 ? `(${d.slice(0, 3)}) ${d.slice(3, 6)}-${d.slice(6)}` : d;
}

function ago(iso) {
  const at = new Date(iso).getTime();
  if (!iso || isNaN(at)) return '';
  const min = Math.round((Date.now() - at) / 60000);
  if (min < 1) return 'just now';
  if (min < 60) return `${min} min`;
  if (min < 1440) return `${Math.round(min / 60)} h`;
  if (min < 43200) return `${Math.round(min / 1440)} d`;
  return new Date(at).toLocaleDateString(undefined, {year: 'numeric', month: 'short', day: 'numeric'});
}

function fmtWhen(iso) {
  const at = new Date(iso);
  return isNaN(at) ? '' : at.toLocaleString(undefined, {year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit'});
}

function place(p) { return [p.city, p.state].filter(Boolean).join(', '); }

export function nameOf(p) { return p.name || fmtPhone(p.phone) || p.email || 'No name'; }

function waitingBadge(p) {
  return p.waiting_on === 'us' ? '<span class="badge ppl-wait-us">us</span>' : '<span class="ppl-wait-them">them</span>';
}

// ───────── the table ─────────

function rowHtml(p) {
  return `<tr class="ppl-row" data-key="${escapeAttr(p.key)}" tabindex="0">`
    + `<td class="ppl-name">${escapeHtml(nameOf(p))}${lotTags(p.lots, 2)}</td>`
    + `<td class="num">${p.chairs ? escapeHtml(Number(p.chairs).toLocaleString()) : ''}</td>`
    + `<td>${escapeHtml(place(p))}</td>`
    + `<td class="ppl-channels">${escapeHtml(p.channels.join(' · '))}${p.threads > 1 ? ` <span class="ppl-dim">×${escapeHtml(String(p.threads))}</span>` : ''}</td>`
    + `<td class="ppl-last"><span class="ppl-snippet">${escapeHtml(p.last_snippet || '')}</span> <span class="ppl-dim">${escapeHtml(ago(p.last_at))}</span></td>`
    + `<td>${waitingBadge(p)}</td></tr>`;
}

function tableHtml(items) {
  return '<div class="table-wrap"><table class="table ppl-table"><thead><tr>'
    + '<th>Name</th><th class="num">Chairs</th><th>City</th><th>Channels</th><th>Last message</th><th>Waiting</th>'
    + `</tr></thead><tbody id="ppl-rows">${items.map(rowHtml).join('')}</tbody></table></div>`;
}

function listUrl(offset) {
  const sp = new URLSearchParams({limit: String(PAGE), offset: String(offset)});
  if (filter.q) sp.set('q', filter.q);
  if (filter.waiting) sp.set('waiting', filter.waiting);
  if (filter.channel) sp.set('channel', filter.channel);
  if (filter.sources) sp.set('sources', filter.sources.join(','));
  if (filter.lots) sp.set('lots', filter.lots.join(','));
  return '/api/people?' + sp;
}

function renderCount(total) {
  const el = $('#ppl-count');
  if (el) el.textContent = total == null ? '' : `${shown} of ${total} customer${total === 1 ? '' : 's'}`;
  const more = $('#ppl-more');
  if (more) more.hidden = total == null || shown >= total;
}

function errorMessage(err) {
  return err.status ? `Couldn't load customers. The server said ${err.status}.`
                    : "Couldn't load customers. The database didn't answer in 15 s.";
}

async function loadStats() {
  try {
    const sp = new URLSearchParams();
    if (filter.sources) sp.set('sources', filter.sources.join(','));
    if (filter.lots) sp.set('lots', filter.lots.join(','));
    const s = await api('/api/people/stats' + (sp.toString() ? '?' + sp : ''));
    sourceList = s.sources || [];
    lotList = s.lots || [];
    renderLots($('#ppl-lots'), lotList);
    const chips = $('#ppl-sources');
    if (chips) chips.innerHTML = sourceChips(sourceList);
    const us = $('#ppl-count-us');
    if (us) us.textContent = ` (${s.waiting_us})`;
    const channel = $('#ppl-channel');
    if (channel) {
      channel.innerHTML = '<option value="">all channels</option>' + Object.entries(s.by_channel || {}).map(([name, n]) =>
        `<option value="${escapeAttr(name)}">${escapeHtml(name)} (${escapeHtml(String(n))})</option>`).join('');
      channel.value = filter.channel;
    }
  } catch (err) { /* the chips keep their plain labels */ }
}

async function loadPeople({keepOld = false} = {}) {
  const el = list();
  if (!el) return undefined;
  loadStats();
  return uiLoad(el, ({signal}) => api(listUrl(0), {signal}), {
    skeleton: 'row', count: 8, keepOld,
    isEmpty(data) {
      shown = (data.items || []).length;
      renderCount(data.total || 0);
      return !shown;
    },
    empty: {title: 'No customers match', body: 'Clear the search or the filters to see everyone.'},
    render: (data) => tableHtml(data.items || []),
    errorMessage,
    onError: () => renderCount(null),
  });
}

async function loadMore() {
  const rows = $('#ppl-rows');
  if (!rows) return;
  try {
    const data = await api(listUrl(shown));
    rows.insertAdjacentHTML('beforeend', (data.items || []).map(rowHtml).join(''));
    shown += (data.items || []).length;
    renderCount((data.items || []).length ? data.total : shown);
  } catch (err) {
    const el = $('#ppl-count');
    if (el) el.textContent = errorMessage(err);
  }
}

// ───────── the side panel ─────────

function msgHtml(m) {
  const media = m.media ? `<div class="ppl-dim">[${escapeHtml(String(m.media))} attachment${m.media === 1 ? '' : 's'}]</div>` : '';
  return `<div class="ppl-msg ppl-msg-${m.from === 'us' ? 'us' : 'them'}">`
    + `<div class="ppl-msg-body">${escapeHtml(m.body)}</div>${media}`
    + `<div class="ppl-msg-meta">${escapeHtml(m.platform || '')} · ${escapeHtml(fmtWhen(m.ts))}</div></div>`;
}

// The person's rows from the site (inquiries + freight quotes). Archived rows stay listed here, marked.
function siteRowsHtml(p) {
  const rows = p.site_rows || {};
  const day = (ts) => ts ? escapeHtml(String(ts).slice(0, 10)) : '';
  const mark = (r) => `<span class="ppl-stage${r.archived ? ' is-archived' : ''}">${escapeHtml(r.status || '')}</span>`;
  const inq = (rows.inquiries || []).map(r => `<li><a href="/admin?tab=inquiries">Inquiry #${escapeHtml(r.id)}</a> `
    + `<span class="ppl-dim">${day(r.created_at)}${r.quantity_interested ? ` · ${escapeHtml(r.quantity_interested)} chairs` : ''}`
    + `${r.kind === 'sell' ? ' · wants to sell' : ''}</span> ${mark(r)}</li>`);
  const quo = (rows.quotes || []).map(r => `<li><a href="/admin?tab=quotes&qstatus=all">Quote #${escapeHtml(r.id)}</a> `
    + `<span class="ppl-dim">ZIP ${escapeHtml(r.origin_zip || '?')} to ZIP ${escapeHtml(r.dest_zip || '?')}`
    + `${r.quantity ? ` · ${escapeHtml(r.quantity)} chairs` : ''} · ${day(r.quoted_at)}</span> ${mark(r)}</li>`);
  if (!inq.length && !quo.length) return '';
  return `<h3 class="ppl-h">From the site</h3><ul class="ppl-threads ppl-site-rows">${inq.join('')}${quo.join('')}</ul>`;
}

export function personHtml(p, {reply = ''} = {}) {   // `reply` = the composer block (reply.js), above the timeline
  const threads = (p.thread_list || []).map(t => {
    const safe = /^https:\/\//.test(t.open_url || '');
    return `<li>${escapeHtml(t.platform || 'thread')} ` + (safe
      ? `<a href="${escapeAttr(t.open_url)}" target="_blank" rel="noopener noreferrer">Open thread</a>`
      : `<span class="ppl-dim">${escapeHtml(t.thread_url)}</span>`) + '</li>';
  }).join('');
  const timeline = (p.timeline || []).map(msgHtml).join('');
  const who = {name: nameOf(p), phone: p.phone, email: p.email};
  return leadHead(who)
    + leadFacts([place(p), p.chairs ? `${Number(p.chairs).toLocaleString()} chairs` : ''])
    + lotTags(p.lots)
    + `<div class="ppl-facts">${waitingBadge(p)} <span class="ppl-dim">waiting on ${escapeHtml(p.waiting_on)}</span>`
    + `${p.stage ? ` <span class="ppl-stage">${escapeHtml(p.stage)}</span>` : ''}</div>`
    + (p.summary ? `<p class="ppl-summary">${escapeHtml(p.summary)}</p>` : '')
    + noteSlot(who)
    + `<ul class="ppl-threads">${threads}</ul>`
    + siteRowsHtml(p)
    + reply
    + `<h3 class="ppl-h">Timeline</h3>`
    + (timeline ? `<div class="ppl-timeline">${timeline}</div>` : '<p class="ppl-dim">No messages on file.</p>');
}

function openPerson(key) {
  const drawer = $('#ppl-drawer'), body = $('#ppl-drawer-body');
  if (!drawer || !body || !key) return;
  setParams({pk: key});
  drawer.classList.add('is-open');
  drawer.setAttribute('aria-hidden', 'false');
  $('#ppl-drawer-title').textContent = 'Customer';
  wireNotes(body);
  uiLoad(body, ({signal}) => api('/api/people/person?key=' + encodeURIComponent(key), {signal}), {
    skeleton: 'line', count: 8,
    render(p) {
      $('#ppl-drawer-title').textContent = nameOf(p);
      return personHtml(p);
    },
    errorMessage: (err) => err.status === 404 ? 'This customer is not on file any more.'
      : err.status ? `Couldn't load this customer. The server said ${err.status}.`
                   : "Couldn't load this customer. The database didn't answer in 15 s.",
  }).then(() => hydrateNotes(body));
}

function closePerson() {
  const drawer = $('#ppl-drawer');
  if (!drawer) return;
  drawer.classList.remove('is-open');
  drawer.setAttribute('aria-hidden', 'true');
  setParams({pk: ''});
}

// ───────── mount / load ─────────

let mounted = false;
let searchTimer = null;

export function mount() {
  if (mounted) return;
  mounted = true;
  const el = list();
  const pane = el?.closest('[data-pane]');
  if (el && pane?.hidden) { delete el.dataset.state; el.removeAttribute('aria-busy'); }
  $('#ppl-refresh')?.addEventListener('click', (e) => { pending(e.currentTarget, '↻ loading…', () => loadPeople({keepOld: true})); });
  $('#ppl-more')?.addEventListener('click', (e) => { pending(e.currentTarget, 'loading…', loadMore); });
  $$('#ppl-waiting-filter .seg-btn').forEach(b => b.addEventListener('click', () => setFilter({waiting: b.dataset.value})));
  $('#ppl-channel')?.addEventListener('change', (e) => setFilter({channel: e.target.value}));
  $('#ppl-sources')?.addEventListener('click', (e) => {
    const chip = e.target.closest('[data-source]');
    const next = chip ? toggleSource(sourceList, chip.dataset.source) : undefined;
    if (next !== undefined) setFilter({sources: next});          // undefined = the last source stays on
  });
  wireLots($('#ppl-lots'), () => lotList, (lots) => setFilter({lots}));
  $('#ppl-search')?.addEventListener('input', (e) => {
    clearTimeout(searchTimer);
    const q = e.target.value.trim();
    searchTimer = setTimeout(() => setFilter({q}), 300);
  });
  el?.addEventListener('click', (e) => {
    const row = e.target.closest('.ppl-row');
    if (row) openPerson(row.dataset.key);
  });
  el?.addEventListener('keydown', (e) => {
    const row = e.target.closest('.ppl-row');
    if (row && e.code === 'Enter') openPerson(row.dataset.key);
  });
  $('#ppl-drawer-close')?.addEventListener('click', closePerson);
  document.addEventListener('keydown', (e) => {
    if (e.code === 'Escape' && $('#ppl-drawer')?.classList.contains('is-open')) closePerson();
  });
}

export async function load() {
  readParams();
  const el = list();
  const out = loadPeople({keepOld: !!el && el.dataset.state === 'ready'});
  const key = getParams().pk;
  if (key) openPerson(key);
  return out;
}
