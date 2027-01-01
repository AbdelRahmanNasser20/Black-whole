// static/admin/inquiries.js — Inquiries tab (plan §10 E-inquiries).
// One read site (GET /api/inquiries → UI.load: skeleton twin shipped in index.html → ready | empty | error, keepOld on
// refresh/refilter/after a mutation) and two mutations (PATCH status, DELETE → UI.pending on the clicked button).
// The status filter lives in the URL (`?status=new|contacted|closed`, absent = all) so a filtered inbox is refresh-safe
// and shareable; popstate reaches us through the shell's activateTab → load().
// Cards are the shared `.card` (components.css) with the `card--inquiry` modifier — see static/admin/inquiries.css.
import {$, $$, toast, escapeHtml, escapeAttr, getParams, setParams} from './shared.js';
import {load as uiLoad, pending, api} from '../ui/state.js';
import {leadHead, leadFacts, ageTag, noteSlot, unhandledFirst, afterRender, archiveButton, wireArchive, archiveControls} from './sales_ui.js';

const STATUSES = ['new', 'contacted', 'closed'];
const filter = {status: '', archived: false};   // status mirrors ?status= ('' = all); archived = the "Show archived" toggle
let archiveUi = {setCount() {}, bump() {}, sync() {}};

const list = () => $('#inq-list');

// ───────── URL ↔ controls ─────────

function statusValues() { return $$('#inq-status-filter .seg-btn').map(b => b.dataset.value); }

function readParams() {
  const p = getParams();
  filter.status = statusValues().includes(p.status || '') ? (p.status || '') : '';
  syncControls();
}

function syncControls() {
  $$('#inq-status-filter .seg-btn').forEach(b => {
    const on = b.dataset.value === filter.status;
    b.classList.toggle('is-active', on);
    if (on) b.setAttribute('aria-pressed', 'true'); else b.removeAttribute('aria-pressed');
  });
}

function setStatus(value) {
  filter.status = value || '';
  filter.archived = false; archiveUi.sync();
  syncControls();
  setParams({status: filter.status || null});
  return loadInquiries({keepOld: true});
}

// ───────── render ─────────

const usd = (v) => (v < 0 ? '-$' : '$') + Math.abs(v).toLocaleString('en-US', {maximumFractionDigits: Number.isInteger(v) || Math.abs(v) >= 100 ? 0 : 2});
const CONDITION = {new: 'New', refurb: 'Refurbished', used: 'Used'};

// The seller price check (automation/seller_check.py): sell for · profit up front, the listings behind it in a toggle.
function priceCheck(c) {
  if (!c) return '';
  if (!c.offer) return '<div class="inquiry-check"><b>Price check</b> Not a chair offer.</div>';
  const s = c.resale, p = c.profit, v = p && (p.lot || p.each);
  const ads = c.listings || [];
  const rows = Object.keys(CONDITION).map(k => {
    const hits = ads.filter(a => a.condition === k);
    const links = hits.map(a => `<a href="${escapeAttr(/^https?:\/\//.test(a.url) ? a.url : '#')}" target="_blank" rel="noopener noreferrer" title="${escapeAttr(a.title)}">${escapeHtml(usd(a.price))}</a>${a.qty ? ` (${escapeHtml(a.qty)})` : ''}`);
    return `<li><span>${CONDITION[k]}</span> ${links.join(' · ') || (c.web === 'ok' ? 'none found' : 'web search failed')}</li>`;
  }).join('');
  return `<div class="inquiry-check">
    <div><b>Price check</b> ${escapeHtml(c.chair)}</div>
    ${s ? `<div class="inquiry-check-main">Sell for ~${escapeHtml(usd(s.mid))} · profit ~${escapeHtml(usd(v.mid))}${p.lot ? '' : ' per chair'}</div>
    <div class="inquiry-check-sub">${p.pay_is_ask ? 'They ask' : 'If we pay'} ${escapeHtml(usd(p.pay))} each. ${v.low === v.high ? 'Profit is' : `Profit range ${escapeHtml(usd(v.low))} to ${escapeHtml(usd(v.high))},`} before truck and storage.${s.thin ? ` <b>Weak number: ${escapeHtml(s.n)} used ad${s.n === 1 ? '' : 's'}.</b>` : ''}</div>`
    : '<div class="inquiry-check-main">No similar used listing. Check by hand.</div>'}
    <details><summary>Listed prices</summary><ul>${rows}
      ${s && !s.thin ? `<li><span>Used, daily sweep</span> ${escapeHtml(usd(s.low))} to ${escapeHtml(usd(s.high))} (${escapeHtml(s.n)} ads, ${escapeHtml(s.where)})</li>` : ''}
    </ul><p>Asking prices, not sold prices. Checked ${escapeHtml((c.at || '').slice(0, 10))}.</p></details>
  </div>`;
}

function inquiryCard(q) {
  const card = document.createElement('article');
  card.className = `card card--inquiry is-${escapeAttr(q.status)}`;
  card.dataset.id = q.id;
  const lotLink = q.lot_id
    ? `<a href="/listings/${encodeURIComponent(q.lot_id)}" target="_blank" rel="noopener">Lot ${escapeHtml(q.lot_id)}</a>`
    : '';
  const where = q.zip_code ? `${q.place ? q.place + ' ' : 'ZIP '}${q.zip_code}` : '';
  const who = {name: q.name, phone: q.phone, email: q.email};
  card.innerHTML = `
    <div class="card-band">
      <span class="inquiry-kind inquiry-kind--${escapeAttr(q.kind)}">${q.kind === 'buy' ? 'Wants to buy' : 'Wants to sell'}</span>
      <span class="inquiry-id">#${escapeHtml(q.id)}</span>
      ${lotLink ? `<span class="card-cat inquiry-lot">${lotLink}</span>` : ''}
      <span class="badge inquiry-status is-${escapeAttr(q.status)}">${escapeHtml(q.status)}</span>
      ${ageTag(q.created_at)}
    </div>
    ${leadHead(who)}
    ${leadFacts([
      q.quantity_interested ? `${q.quantity_interested} chairs` : '',
      where,
      q.nearest ? `${q.nearest.miles} mi to the nearest lot (${q.nearest.place || q.nearest.lot_id})` : '',
    ])}
    ${q.message ? `<blockquote class="lead-said inquiry-msg">${escapeHtml(q.message)}</blockquote>` : ''}
    ${priceCheck(q.price_check)}
    ${(q.photos || []).length ? `<div class="inquiry-photos">${q.photos.map(k => {
        const u = '/api/inquiry-photos/' + k.split('/').map(encodeURIComponent).join('/');
        return `<a href="${escapeAttr(u)}" target="_blank" rel="noopener"><img src="${escapeAttr(u)}" alt="seller photo" loading="lazy"></a>`;
      }).join('')}</div>` : ''}
    ${noteSlot(who)}
    <div class="sales-actions inquiry-actions">
      ${q.archived ? '' : STATUSES.filter(s => s !== q.status)
        .map(s => `<button type="button" class="btn btn-small" data-set-status="${s}">Mark ${s}</button>`).join('')}
      ${archiveButton(q)}
      <button type="button" class="btn btn-small btn-ghost sales-danger" data-delete>Delete</button>
    </div>
  `;
  wireArchive(card, {base: '/api/inquiries', ids: [q.id], noun: 'Inquiry',
                     reload: () => loadInquiries({keepOld: true}), changed: (d) => archiveUi.bump(d)});
  card.querySelectorAll('[data-set-status]').forEach(b => b.addEventListener('click', () => {
    const status = b.dataset.setStatus;
    return pending(b, '…', async () => {
      try {
        await api(`/api/inquiries/${q.id}`, {
          method: 'PATCH',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({status}),
        });
        toast(`Inquiry #${q.id} → ${status}`, 'ok');
        await loadInquiries({keepOld: true});
      } catch (err) {
        toast('Status change failed: ' + (err.message || err), 'err');
      }
    });
  }));
  card.querySelector('[data-delete]').addEventListener('click', (e) => {
    if (!confirm(`Delete inquiry #${q.id}?`)) return;
    return pending(e.currentTarget, '…', async () => {
      try {
        await api(`/api/inquiries/${q.id}`, {method: 'DELETE'});
        toast(`Inquiry #${q.id} deleted.`, 'ok');
        await loadInquiries({keepOld: true});
      } catch (err) {
        toast('Delete failed: ' + (err.message || err), 'err');
      }
    });
  });
  return card;
}

function renderInquiries(items) {
  const frag = document.createDocumentFragment();
  for (const q of items) frag.appendChild(inquiryCard(q));
  return frag;
}

function emptyState() {
  if (filter.archived) {
    return {glyph: '◌', title: 'No archived inquiries', body: 'An archived inquiry shows here.',
            cta: {label: 'Back to the list', onClick: () => { filter.archived = false; archiveUi.sync(); return loadInquiries({keepOld: true}); }}};
  }
  if (filter.status) {
    return {
      glyph: '◌',
      title: `No ${filter.status} inquiries`,
      body: 'Nothing carries this status right now.',
      cta: {label: 'Show all', onClick: () => setStatus('')},
    };
  }
  return {
    glyph: '◌',
    title: 'No inquiries yet',
    body: 'Share /listings with customers to collect leads.',
    cta: {label: 'Open /listings', href: '/listings'},
  };
}

// ───────── load ─────────

// Skeleton kind is `card` (band + 4 lines): the twin of an inquiry card (band · name · contact · message · actions),
// and the same markup the pane ships server-side via skeleton_cards(5) — so first paint and refetch do not reflow.
async function loadInquiries({keepOld = false} = {}) {
  const el = list();
  if (!el) return;
  const url = '/api/inquiries' + (filter.archived ? '?archived=1'
    : filter.status ? `?status=${encodeURIComponent(filter.status)}` : '');
  return uiLoad(el, async ({signal}) => {
    const data = await api(url, {signal});
    archiveUi.setCount(data.archived_count);
    return unhandledFirst(data.items || []);
  }, {
    skeleton: 'card',
    count: 5,
    keepOld,
    render: renderInquiries,
    empty: emptyState(),
    errorMessage: (err) => "Couldn't load inquiries. " + (err.status
      ? `The server said ${err.status}${err.message ? ': ' + err.message : ''}.`
      : "The database didn't answer in 15 s."),
  }).then(() => afterRender(el, {search: $('#inq-search'), count: $('#inq-count'), noun: 'inquiry'}));
}

let mounted = false;
export function mount() {
  if (mounted) return;
  mounted = true;
  // The pane ships its skeleton twin inside data-state="loading". Until this tab is activated (shell.js → load()),
  // nothing is loading — drop the state so a smoke on another tab is not blocked on a hidden pane.
  const el = list();
  const pane = el?.closest('[data-pane]');
  if (el && pane?.hidden) { delete el.dataset.state; el.removeAttribute('aria-busy'); }

  readParams();
  $('#inq-refresh')?.addEventListener('click', (e) => {
    pending(e.currentTarget, '↻ refreshing…', () => loadInquiries({keepOld: true}));
  });
  $$('#inq-status-filter .seg-btn').forEach(b => b.addEventListener('click', () => setStatus(b.dataset.value)));
  archiveUi = archiveControls({before: $('#inq-refresh'), kind: 'inquiries', noun: 'inquiry', state: filter,
                               reload: () => loadInquiries({keepOld: true})});
}

/** Tab activation (and popstate via the shell): resync from the URL, then fetch — dimming old cards if we have any. */
export async function load() {
  readParams();
  // Another tab's `status` value (or junk) is not ours to keep. Here, not in readParams: mount() also reads the
  // URL, for every tab, and must not eat the Deals tab's `?status=`.
  if (getParams().status && !filter.status) setParams({status: null});
  const el = list();
  return loadInquiries({keepOld: !!el && el.dataset.state === 'ready'});
}
