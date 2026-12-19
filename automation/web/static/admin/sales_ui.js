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
