// static/admin/sales_ui.js — what every Sales view shares (Quotes · Inquiries · Deposits · Subscribers · Chats ·
// Customers): the "who" block of a row, the search box of the header bar, and the person notes.
// A note belongs to the PERSON (10-digit phone, else email), not to the row: GET/POST /api/people/notes
// (automation/customer_notes.py appends a dated line to the CRM `contacts.notes`).
// Styles: static/admin/sales.css.
import {escapeHtml, escapeAttr, toast, getParams, setParams} from './shared.js';
import {api, pending} from '../ui/state.js';

// ───────── formatters ─────────

export function phone10(value) {
  let d = String(value || '').replace(/\D/g, '');
  if (d.length === 11 && d[0] === '1') d = d.slice(1);
  return d.length === 10 ? d : '';
}

export function fmtPhone(value) {
  const d = phone10(value);
  return d ? `(${d.slice(0, 3)}) ${d.slice(3, 6)}-${d.slice(6)}` : String(value || '');
}

/** "5 min ago", "3 h ago", "2 d ago", then the date. */
export function ago(iso) {
  const at = new Date(iso);
  if (!iso || isNaN(at)) return '';
  const min = Math.max(0, Math.round((Date.now() - at.getTime()) / 60000));
  if (min < 60) return `${min} min ago`;
  if (min < 48 * 60) return `${Math.round(min / 60)} h ago`;
  if (min < 30 * 24 * 60) return `${Math.round(min / 1440)} d ago`;
  return at.toLocaleDateString(undefined, {year: 'numeric', month: 'short', day: 'numeric'});
}

/** The age of a row, with the full local time on hover. */
export function ageTag(iso) {
  const at = new Date(iso);
  if (!iso || isNaN(at)) return '';
  return `<time class="lead-age" datetime="${escapeAttr(iso)}" title="${escapeAttr(at.toLocaleString())}">${escapeHtml(ago(iso))}</time>`;
}

/** The person key the server uses too: 10 digits, else the lower-case email. */
export function personKey(phone, email) {
  const mail = String(email || '').trim().toLowerCase();
  return phone10(phone) || (/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(mail) ? mail : '');
}

// ───────── the "who" block ─────────

/** Name, then the ways to reach the person as large tap targets. Stored strings are made safe for the URL they
 *  go into: the phone is digits only, the address is percent-encoded. */
export function leadHead({name = '', phone = '', email = '', extra = ''} = {}) {
  const p10 = phone10(phone);
  const tel = p10 ? '+1' + p10 : String(phone || '').replace(/[^0-9+]/g, '');
  const mailto = email ? 'mailto:' + encodeURIComponent(email).replace(/%40/g, '@') : '';
  // With no name on file, the phone (or the email) is the headline and is not repeated under it.
  const title = name || fmtPhone(phone) || email || 'No name yet';
  const reach = [
    phone && name ? `<a class="lead-link" href="tel:${escapeAttr(tel)}">${escapeHtml(fmtPhone(phone))}</a>` : '',
    email && (name || phone) ? `<a class="lead-link" href="${escapeAttr(mailto)}">${escapeHtml(email)}</a>` : '',
    extra,
  ].filter(Boolean).join('');
  const href = name ? '' : (phone ? 'tel:' + tel : mailto);
  const head = href ? `<a href="${escapeAttr(href)}">${escapeHtml(title)}</a>` : escapeHtml(title);
  const none = phone || email ? '' : '<div class="lead-reach lead-none">No phone or email on this row.</div>';
  return `<div class="lead-who">${head}</div>` + (reach ? `<div class="lead-reach">${reach}</div>` : none);
}

/** One line of plain facts ("200 chairs", "El Paso, TX 79930", "346 mi to the nearest lot"). */
export function leadFacts(facts) {
  const items = (facts || []).filter(Boolean).map(f => `<span>${escapeHtml(f)}</span>`).join('');
  return items ? `<div class="lead-facts">${items}</div>` : '';
}

export function srcChip(label) {
  return label ? `<span class="lead-src">${escapeHtml(label)}</span>` : '';
}

/** New rows first, then newest. `fresh` = the statuses that still need work. */
export function unhandledFirst(items, {status = 'status', date = 'created_at', fresh = ['new']} = {}) {
  return [...(items || [])].sort((a, b) =>
    (fresh.includes(b[status]) - fresh.includes(a[status])) || String(b[date] || '').localeCompare(String(a[date] || '')));
}

// ───────── person notes ─────────

/** The notes block of a row. Empty string when the row has no phone and no email: a note needs a person. */
export function noteSlot({phone = '', email = '', name = ''} = {}) {
  const key = personKey(phone, email);
  if (!key) return '';
  return `<div class="lead-notes" data-note-key="${escapeAttr(key)}" data-note-phone="${escapeAttr(phone10(phone))}"`
    + ` data-note-email="${escapeAttr(String(email || '').trim())}" data-note-name="${escapeAttr(name || '')}">`
    + '<ul class="lead-notes-list" hidden></ul>'
    + '<form class="lead-note-form">'
    + '<input type="text" maxlength="500" placeholder="Add a note about this person" aria-label="Add a note about this person">'
    + '<button type="submit" class="btn btn-small">Add note</button>'
    + '</form></div>';
}

/** Put the note lines into one slot. Note text is set as text, never as markup. */
export function fillNotes(slot, lines) {
  const list = slot.querySelector('.lead-notes-list');
  if (!list) return;
  list.textContent = '';
  for (const line of lines || []) {
    const m = /^(\d{4}-\d{2}-\d{2})\s+(.*)$/.exec(line);
    const li = document.createElement('li');
    if (m) {
      const when = document.createElement('time');
      when.textContent = m[1];
      li.append(when, ' ' + m[2]);
    } else {
      li.textContent = line;
    }
    list.appendChild(li);
  }
  list.hidden = !list.children.length;
}

function slotsFor(root, key) {
  return Array.from(root.querySelectorAll('[data-note-key]')).filter(s => s.dataset.noteKey === key);
}

/** Load the notes of every person shown under `root`: one request per 60 people. */
export async function hydrateNotes(root) {
  if (!root) return;
  const keys = [...new Set(Array.from(root.querySelectorAll('[data-note-key]')).map(s => s.dataset.noteKey))];
  for (let i = 0; i < keys.length; i += 60) {
    try {
      const data = await api('/api/people/notes?keys=' + encodeURIComponent(keys.slice(i, i + 60).join(',')));
      for (const [key, lines] of Object.entries(data.notes || {})) slotsFor(root, key).forEach(s => fillNotes(s, lines));
    } catch (err) { /* the rows stay usable; a note can still be added */ }
  }
}

const NOTE_ERRORS = {
  empty: 'Write the note first.',
  no_person: 'This row has no phone or email, so the note has no person to go to.',
  full: 'This person already has the maximum amount of notes.',
};

/** Delegated "Add note" for every slot under `root`. Safe to call on each load: it wires once. */
export function wireNotes(root) {
  if (!root || root.dataset.notesWired) return;
  root.dataset.notesWired = '1';
  root.addEventListener('submit', (e) => {
    const form = e.target.closest('.lead-note-form');
    if (!form) return;
    e.preventDefault();
    const slot = form.closest('[data-note-key]');
    const input = form.querySelector('input');
    const text = input.value.trim();
    if (!text) { toast(NOTE_ERRORS.empty, 'err'); return; }
    pending(form.querySelector('button'), 'Adding…', async () => {
      try {
        const out = await api('/api/people/notes', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({phone: slot.dataset.notePhone, email: slot.dataset.noteEmail,
                                name: slot.dataset.noteName, text}),
        });
        slotsFor(document, slot.dataset.noteKey).forEach(s => fillNotes(s, out.notes));
        input.value = '';
        toast(out.added ? 'Note added' : 'That note is already there', 'ok');
      } catch (err) {
        toast('Note not added. ' + (NOTE_ERRORS[err.detail?.error] || err.message || ''), 'err');
      }
    });
  });
}

// ───────── the search box of the header bar ─────────

/** Hide the rows that do not hold every search word. Returns [shown, total]. */
export function applySearch(input, listEl, rowSelector = '.card') {
  const words = String(input?.value || '').toLowerCase().split(/\s+/).filter(Boolean);
  const digits = String(input?.value || '').replace(/\D/g, '');
  const rows = Array.from(listEl?.querySelectorAll(rowSelector) || []);
  let shown = 0;
  for (const row of rows) {
    const hay = row.textContent.toLowerCase();
    const hit = !words.length || words.every(w => hay.includes(w))
      || (digits.length >= 3 && hay.replace(/\D/g, '').includes(digits));
    row.hidden = !hit;
    if (hit) shown += 1;
  }
  return [shown, rows.length];
}

/** Call after every render of a Sales list: search, count, notes. `noun` = "inquiry", "quote"… */
export function afterRender(listEl, {search = null, count = null, noun = ''} = {}) {
  if (!listEl) return;
  const paint = () => {
    const [shown, total] = applySearch(search, listEl);
    if (!count) return;
    const plural = `${noun}${total === 1 ? '' : (noun.endsWith('y') ? '' : 's')}`.replace(/y$/, total === 1 ? 'y' : 'ies');
    count.textContent = search?.value.trim() ? `${shown} of ${total} ${plural}` : `${total} ${plural}`;
  };
  paint();
  if (search && !search.dataset.wired) {
    search.dataset.wired = '1';
    search.addEventListener('input', () => search._paint && search._paint());
  }
  if (search) search._paint = paint;
  wireNotes(listEl);
  hydrateNotes(listEl);
}

// ───────── archive (Inquiries · Quotes) ─────────
// Archive = hide, never delete (automation/row_archive.py). A linked row stays on the person's page in Customers.

/** The per-row button: "Archive" on a live row, "Unarchive" on an archived one. */
export function archiveButton(row) {
  return row.archived
    ? '<button type="button" class="btn btn-small" data-unarchive>Unarchive</button>'
    : '<button type="button" class="btn btn-small btn-ghost" data-archive title="Hide this row. It stays on the customer page.">Archive</button>';
}

/**
 * Wire a card's archive button. One click, no dialog: the card turns into a one-line strip with Undo.
 * `base` = '/api/inquiries' | '/api/freight-quotes'; `ids` = the rows the button covers (a group = several);
 * `changed(delta)` moves the "Show archived (N)" count.
 */
export function wireArchive(card, {base, ids, noun, reload, changed = () => {}}) {
  const all = [].concat(ids);
  const post = (verb) => Promise.all(all.map(id => api(`${base}/${id}/${verb}`, {method: 'POST'})));
  const label = all.length === 1 ? `${noun} #${all[0]}` : `${all.length} ${noun.toLowerCase()}s`;
  card.querySelector('[data-archive]')?.addEventListener('click', (e) => pending(e.currentTarget, '…', async () => {
    try {
      await post('archive');
    } catch (err) { toast('Archive failed: ' + (err.message || err), 'err'); return reload(); }
    changed(all.length);
    card.classList.add('is-archived-strip');
    card.innerHTML = `<div class="sales-undo"><span>${escapeHtml(label)} archived.</span>`
      + '<button type="button" class="btn btn-small" data-undo>Undo</button></div>';
    card.querySelector('[data-undo]').addEventListener('click', (ev) => pending(ev.currentTarget, '…', async () => {
      try { await post('unarchive'); changed(-all.length); await reload(); }
      catch (err) { toast('Undo failed: ' + (err.message || err), 'err'); }
    }));
  }));
  card.querySelector('[data-unarchive]')?.addEventListener('click', (e) => pending(e.currentTarget, '…', async () => {
    try { await post('unarchive'); changed(-all.length); toast(`${label} back in the list.`, 'ok'); await reload(); }
    catch (err) { toast('Unarchive failed: ' + (err.message || err), 'err'); }
  }));
}

/**
 * The two header controls, placed before the view's Refresh button: "Show archived (N)" and "Archive all linked".
 * `kind` = 'inquiries' | 'quotes'. `state.archived` is the view's own flag; `reload()` refetches the list.
 * Returns {setCount(n), bump(delta), sync()}.
 */
export function archiveControls({before, kind, noun, state, reload}) {
  if (!before || before.parentNode.querySelector('[data-archive-toggle]')) return {setCount() {}, bump() {}, sync() {}};
  let count = 0;
  const toggle = document.createElement('button');
  toggle.type = 'button'; toggle.className = 'btn btn-small btn-ghost'; toggle.dataset.archiveToggle = '';
  const bulk = document.createElement('button');
  bulk.type = 'button'; bulk.className = 'btn btn-small btn-ghost'; bulk.dataset.archiveLinked = '';
  bulk.textContent = 'Archive all linked';
  bulk.title = 'Archive every row that belongs to a known customer (same phone or email). The rows stay on the customer page.';
  before.before(toggle, bulk);
  const sync = () => {
    toggle.textContent = state.archived ? 'Back to the list' : `Show archived (${count})`;
    toggle.setAttribute('aria-pressed', state.archived ? 'true' : 'false');
    toggle.hidden = !state.archived && count === 0;
    bulk.hidden = !!state.archived;
  };
  toggle.addEventListener('click', () => { state.archived = !state.archived; sync(); return reload(); });
  bulk.addEventListener('click', (e) => pending(e.currentTarget, 'counting…', async () => {
    try {
      const n = (await api('/api/sales/archive-linked'))[kind] || 0;
      if (!n) { toast(`No ${noun} is linked to a customer right now.`, 'info'); return; }
      // One confirm, with the count. A dialog here is the operator's own explicit check before a bulk change.
      if (!confirm(`Archive ${n} ${noun}${n === 1 ? '' : 's'} that belong to a known customer?\nThey stay on the customer page. You can unarchive them.`)) return;
      const out = await api('/api/sales/archive-linked', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({kind}),
      });
      toast(`${out.archived} archived.`, 'ok');
      await reload();
    } catch (err) { toast('Archive failed: ' + (err.message || err), 'err'); }
  }));
  sync();
  return {
    setCount(n) { count = Math.max(0, Number(n) || 0); sync(); },
    bump(delta) { count = Math.max(0, count + delta); sync(); },
    sync,
  };
}

// ───────── source chips (Customers list + Map) ─────────
// Where a person came from (automation/customers_store.py SOURCES). The SERVER filters; the chips only say which
// sources to ask for. One choice for both views: `?src=a,b` in the URL (wins), else localStorage, else the
// server default (every source but the old Marketplace).

const SOURCES_KEY = 'sales.sources';

/** The chosen source keys, or null for the server default. */
export function readSources() {
  let raw = getParams().src;
  if (!raw) { try { raw = localStorage.getItem(SOURCES_KEY) || ''; } catch (_) { raw = ''; } }
  const keys = String(raw || '').split(',').filter(k => /^[a-z_]+$/.test(k));
  return keys.length ? keys : null;
}

/** Keep the choice in the URL and in localStorage. null = back to the default. */
export function writeSources(keys) {
  const value = keys && keys.length ? keys.join(',') : '';
  setParams({src: value});
  try { if (value) localStorage.setItem(SOURCES_KEY, value); else localStorage.removeItem(SOURCES_KEY); } catch (_) {}
}

/** `sources` = the server list [{key, label, count, on, default}]. One multi-select chip per source. */
export function sourceChips(sources) {
  return (sources || []).map(s =>
    `<button type="button" class="seg-btn${s.on ? ' is-active' : ''}" data-source="${escapeAttr(s.key)}"`
    + ` aria-pressed="${s.on ? 'true' : 'false'}">${escapeHtml(s.label)} <span class="src-n">${escapeHtml(String(s.count))}</span></button>`).join('');
}

/** The key list after one chip is clicked. null = the default set. undefined = no change (one source stays on). */
export function toggleSource(sources, key) {
  const on = new Set((sources || []).filter(s => s.on).map(s => s.key));
  if (on.has(key)) on.delete(key); else on.add(key);
  if (!on.size) return undefined;
  const isDefault = sources.every(s => on.has(s.key) === !!s.default);
  return isDefault ? null : sources.map(s => s.key).filter(k => on.has(k));
}

// ───────── lot chips (Customers list + Map) ─────────
// The lot a person is after (automation/customer_lots.py). The SERVER filters. No chip on = every lot.
// One choice for both views: `?lot=a,b` in the URL (wins), else localStorage. `none` = "No lot yet".

const LOTS_KEY = 'sales.lots';

/** The chosen lot keys, or null for no lot filter. */
export function readLots() {
  let raw = getParams().lot;
  if (!raw) { try { raw = localStorage.getItem(LOTS_KEY) || ''; } catch (_) { raw = ''; } }
  const keys = String(raw || '').split(',').filter(Boolean);
  return keys.length ? keys : null;
}

/** Keep the choice in the URL and in localStorage. null = no lot filter. */
export function writeLots(keys) {
  const value = keys && keys.length ? keys.join(',') : '';
  setParams({lot: value});
  try { if (value) localStorage.setItem(LOTS_KEY, value); else localStorage.removeItem(LOTS_KEY); } catch (_) {}
}

/** `chips` = the server list [{key, label, count, on, live}]. A lot we no longer sell is marked and sits
 *  behind "Past lots" until it is picked. */
export function lotChips(chips) {
  const list = chips || [];
  const past = list.filter(c => !c.live);
  const one = (c) => `<button type="button" class="seg-btn lot-chip${c.on ? ' is-active' : ''}${c.live ? '' : ' is-past'}"`
    + ` data-lot="${escapeAttr(c.key)}" aria-pressed="${c.on ? 'true' : 'false'}"`
    + `${c.live ? '' : ' title="This lot is sold out or ended."'}>${escapeHtml(c.label)}${c.live ? '' : ' <span class="lot-past">past</span>'}`
    + ` <span class="src-n">${escapeHtml(String(c.count))}</span></button>`;
  return '<span class="lot-chips-label">Lot</span>' + list.map(one).join('')
    + (past.length ? `<button type="button" class="seg-btn lot-more" data-lot-more aria-expanded="false">Past lots (${past.length})</button>` : '');
}

/** The key list after one chip is clicked. null = no lot is picked = every lot. */
export function toggleLot(chips, key) {
  const on = new Set((chips || []).filter(c => c.on).map(c => c.key));
  if (on.has(key)) on.delete(key); else on.add(key);
  return on.size ? [...on] : null;
}

/** Wire a chip box once: `pick(keys)` gets the new choice; "Past lots" only opens the box. */
export function wireLots(box, getChips, pick) {
  box?.addEventListener('click', (e) => {
    const more = e.target.closest('[data-lot-more]');
    if (more) {
      const open = box.classList.toggle('show-past');
      more.setAttribute('aria-expanded', open ? 'true' : 'false');
      return;
    }
    const chip = e.target.closest('[data-lot]');
    if (chip) pick(toggleLot(getChips(), chip.dataset.lot));
  });
}

/** Fill a chip box and keep "Past lots" open when it was open. */
export function renderLots(box, chips) {
  if (!box) return;
  const open = box.classList.contains('show-past');
  box.innerHTML = lotChips(chips);
  box.hidden = !(chips || []).length;
  if (open) box.querySelector('[data-lot-more]')?.setAttribute('aria-expanded', 'true');
}

/** A person's lots as small tags (`lots` = [{key, label, live}]). `max` = how many before "+N". */
export function lotTags(lots, max = 0) {
  const list = lots || [];
  if (!list.length) return '';
  const cut = max && list.length > max ? list.slice(0, max) : list;
  return '<span class="lot-tags">' + cut.map(l =>
    `<span class="lot-tag${l.live ? '' : ' is-past'}" title="${escapeAttr(l.live ? 'Lot ' + l.key : 'Lot ' + l.key + ' (sold out or ended)')}">${escapeHtml(l.label)}</span>`).join('')
    + (cut.length < list.length ? `<span class="lot-tag lot-tag-more">+${list.length - cut.length}</span>` : '') + '</span>';
}
