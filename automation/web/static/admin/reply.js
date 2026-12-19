// static/admin/reply.js — the reply composer in the person panel of Sales › Customers.
// The operator writes ONE text (Quo) or email and presses Send, then confirms in the page. Nothing here
// sends on its own, and the server picks the destination from the CRM row (automation/sales_send.py).
// With sending off (the default) the composer is "draft only": copy the text or open the phone's own app.
// Customer text goes in as text (textContent / escapeHtml), never as markup.
import {escapeHtml, escapeAttr, toast} from './shared.js';
import {api, pending} from '../ui/state.js';
import {fmtPhone} from './sales_ui.js';

const LABEL = {text: 'Text', email: 'Email'};
const OTHER = {facebook: 'Facebook', ebay: 'eBay', craigslist: 'Craigslist', usedpews: 'UsedPews'};
const ERRORS = {
  send_off: 'Sending is off. Copy the text or open your own app.',
  day_cap: (d) => `The limit of ${d.per_day || ''} sends in 24 hours is reached.`,
  too_soon: (d) => `Wait ${d.wait_s || 'a few'} s. Two sends need a gap between them.`,
  opted_out: 'This person answered STOP. No message was sent.',
  do_not_contact: 'This person is marked fraud or do not contact. No message was sent.',
  secret: 'The text has a gate, entry or door code. Remove it. Codes are never sent from here.',
  empty: 'Write a message first.',
  too_long: (d) => `The message is too long. The limit is ${d.limit || ''} characters.`,
  no_subject: 'An email needs a subject.',
  no_destination: 'This person has no number or address for that channel.',
  no_person: 'This customer is not on file any more.',
  provider: (d) => `Not sent. ${d.detail || 'The provider refused the message.'}`,
  full: 'The notes of this person are full.',
};
const GSM = /^[A-Za-z0-9 \r\n@£$¥èéùìòÇØøÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ!"#¤%&'()*+,\-./:;<=>?¡ÄÖÑÜ§¿äöñüà^{}\\[~\]|€]*$/;

/** How many SMS parts a text takes: 160 / 153 a part in plain characters, 70 / 67 with an emoji or accent. */
export function segments(text) {
  const n = [...(text || '')].length;
  if (!n) return 0;
  const [one, many] = GSM.test(text) ? [160, 153] : [70, 67];
  return n <= one ? 1 : Math.ceil(n / many);
}

function message(err) {
  const d = (err && typeof err.detail === 'object' && err.detail) || {};
  const m = ERRORS[d.error];
  return typeof m === 'function' ? m(d) : m || (err && err.message) || 'Something went wrong.';
}

/** The empty composer block of one person. `hydrateReply` fills it. Empty string = nothing to write to. */
export function replySlot(p) {
  if (!p || !p.key) return '';
  const others = [...new Set((p.thread_list || []).map(t => OTHER[t.platform]).filter(Boolean))];
  return `<section class="reply" data-reply-key="${escapeAttr(p.key)}" data-reply-others="${escapeAttr(others.join(', '))}">`
    + '<h3 class="ppl-h">Reply</h3><p class="reply-dim" data-reply-loading>Loading…</p></section>';
}

function recentHtml(recent) {
  if (!recent.length) return '';
  return '<div class="reply-recent" aria-label="Last messages">' + recent.map(m =>
    `<div class="reply-recent-row"><span class="reply-who">${m.from === 'us' ? 'You' : 'Them'}</span>`
    + `<span class="reply-recent-body">${escapeHtml(m.body || '')}</span></div>`).join('') + '</div>';
}

function render(slot, c) {
  const others = slot.dataset.replyOthers;
  const otherLine = others
    ? `<p class="reply-dim">${escapeHtml(others)}: use “Open thread” below. This page does not send there.</p>` : '';
  if (!c.channels.length) {
    slot.innerHTML = '<h3 class="ppl-h">Reply</h3>'
      + '<p class="reply-dim">No phone number and no email on file. Nothing can be sent from here.</p>' + otherLine;
    return;
  }
  const picks = c.channels.map((ch, i) => `<button type="button" class="seg-btn${i ? '' : ' is-active'}" `
    + `data-reply-channel="${escapeAttr(ch.key)}" aria-pressed="${i ? 'false' : 'true'}">${LABEL[ch.key]} · `
    + `${escapeHtml(ch.key === 'text' ? fmtPhone(ch.to) : ch.to)}</button>`).join('');
  const inserts = (c.inserts || []).map(it => `<button type="button" class="reply-insert" `
    + `data-reply-insert="${escapeAttr(it.text)}" title="${escapeAttr(it.text)}">+ ${escapeHtml(it.label)}</button>`).join('');
  slot.innerHTML = '<h3 class="ppl-h">Reply</h3>'
    + recentHtml(c.recent || [])
    + `<div class="seg reply-channels" role="group" aria-label="Send by">${picks}</div>`
    + '<p class="reply-state" data-reply-state></p>'
    + '<input type="text" class="reply-subject" data-reply-subject maxlength="150" placeholder="Subject" aria-label="Subject" hidden>'
    + '<textarea class="reply-box" data-reply-box rows="4" placeholder="Write your reply" aria-label="Your reply"></textarea>'
    + (inserts ? `<div class="reply-inserts" aria-label="Quick inserts">${inserts}</div>` : '')
    + '<div class="reply-foot"><span class="reply-count" data-reply-count></span>'
    + '<span class="reply-actions">'
    + '<button type="button" class="btn btn-small" data-reply-draft>Save draft</button>'
    + '<button type="button" class="btn btn-small" data-reply-copy>Copy</button>'
    + '<a class="btn btn-small" data-reply-app target="_blank" rel="noopener noreferrer"></a>'
    + '<button type="button" class="btn btn-small btn-primary" data-reply-send>Send</button>'
    + '</span></div>'
    + '<div class="reply-confirm" data-reply-confirm hidden role="group" aria-label="Confirm the send">'
    + '<span class="reply-confirm-q" data-reply-confirm-q></span>'
    + '<button type="button" class="btn btn-small btn-primary" data-reply-yes>Send now</button>'
    + '<button type="button" class="btn btn-small" data-reply-no>Cancel</button></div>'
    + otherLine;
  slot._compose = c;
  if (c.suggested) slot.querySelector('[data-reply-box]').value = c.suggested;
  pick(slot, c.channels[0].key);
}

const current = (slot) => slot._compose.channels.find(ch => ch.key === slot.dataset.replyChannel);
const boxOf = (slot) => slot.querySelector('[data-reply-box]');

function pick(slot, key) {
  slot.dataset.replyChannel = key;
  slot.querySelectorAll('[data-reply-channel]').forEach(b => {
    const on = b.dataset.replyChannel === key;
    b.classList.toggle('is-active', on);
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
  slot.querySelector('[data-reply-subject]').hidden = key !== 'email';
  hideConfirm(slot);
  refresh(slot);
}

function refresh(slot) {
  const c = slot._compose, ch = current(slot), text = boxOf(slot).value;
  const max = ch.key === 'text' ? c.limits.text_max : c.limits.email_max;
  const n = [...text].length;
  const count = slot.querySelector('[data-reply-count]');
  count.textContent = ch.key === 'text'
    ? `${n} / ${max} · ${segments(text)} SMS part${segments(text) === 1 ? '' : 's'}` : `${n} / ${max}`;
  count.classList.toggle('is-over', n > max);
  const state = slot.querySelector('[data-reply-state]');
  const blocked = ch.blocked ? ERRORS[ch.blocked] : '';
  state.classList.toggle('is-blocked', !!blocked);
  state.textContent = blocked || (ch.can_send
    ? `${c.limits.left} of ${c.limits.per_day} sends left in 24 hours.`
    : 'Draft only. Sending is off: copy the text, or open your own app.');
  const send = slot.querySelector('[data-reply-send]');
  send.hidden = !ch.can_send;
  send.disabled = !!blocked || !text.trim() || n > max;
  const app = slot.querySelector('[data-reply-app]');
  const subject = slot.querySelector('[data-reply-subject]').value;
  if (ch.key === 'text') {
    app.textContent = 'Open Messages';
    app.href = `sms:${ch.to}${text ? '?&body=' + encodeURIComponent(text) : ''}`;
  } else {
    app.textContent = 'Open Mail';
    app.href = `mailto:${encodeURIComponent(ch.to).replace('%40', '@')}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(text)}`;
  }
  app.hidden = !!blocked;
}

function showConfirm(slot) {
  const c = slot._compose, ch = current(slot);
  const where = ch.key === 'text' ? fmtPhone(ch.to) : ch.to;
  slot.querySelector('[data-reply-confirm-q]').textContent = `Send to ${c.name || 'this customer'} at ${where}?`;
  slot.querySelector('[data-reply-confirm]').hidden = false;
  slot.querySelector('[data-reply-send]').hidden = true;
  slot.querySelector('[data-reply-yes]').focus();
}

function hideConfirm(slot) {
  const bar = slot.querySelector('[data-reply-confirm]');
  if (bar) bar.hidden = true;
}

const post = (url, body) => api(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});

async function sendNow(slot, button, onSent) {
  const ch = current(slot);
  await pending(button, 'Sending…', async () => {
    try {
      const out = await post('/api/people/send', {key: slot.dataset.replyKey, channel: ch.key, body: boxOf(slot).value,
                                                  subject: slot.querySelector('[data-reply-subject]').value});
      toast(out.saved ? 'Sent.' : 'Sent. The timeline will show it after the next sync.', 'ok');
      onSent(slot.dataset.replyKey);
    } catch (err) {
      toast(message(err), 'err');
      hideConfirm(slot);
      refresh(slot);
    }
  });
}

/** Fill every composer block under `root`. */
export async function hydrateReply(root) {
  for (const slot of root.querySelectorAll('[data-reply-key]')) {
    try {
      render(slot, await api('/api/people/compose?key=' + encodeURIComponent(slot.dataset.replyKey)));
    } catch (err) {
      const note = slot.querySelector('[data-reply-loading]');
      if (note) note.textContent = "The reply box didn't load. " + message(err);
    }
  }
}

/** One set of listeners on the panel body. `onSent(key)` runs after a message went out. */
export function wireReply(root, {onSent = () => {}} = {}) {
  if (!root || root.dataset.replyWired) return;
  root.dataset.replyWired = '1';
  root.addEventListener('input', (e) => {
    const slot = e.target.closest('[data-reply-key]');
    if (slot && slot._compose) { hideConfirm(slot); refresh(slot); }
  });
  root.addEventListener('click', (e) => {
    const slot = e.target.closest('[data-reply-key]');
    if (!slot || !slot._compose) return;
    const t = e.target.closest('button');
    if (!t) return;
    const box = boxOf(slot);
    if (t.dataset.replyChannel) return pick(slot, t.dataset.replyChannel);
    if (t.dataset.replyInsert !== undefined) {
      const at = box.selectionStart ?? box.value.length, add = t.dataset.replyInsert;
      box.setRangeText(add, at, box.selectionEnd ?? at, 'end');
      box.focus();
      hideConfirm(slot);
      return refresh(slot);
    }
    if ('replySend' in t.dataset) return showConfirm(slot);
    if ('replyNo' in t.dataset) { hideConfirm(slot); return refresh(slot); }
    if ('replyYes' in t.dataset) return sendNow(slot, t, onSent);
    if ('replyCopy' in t.dataset) {
      if (!box.value.trim()) return toast(ERRORS.empty, 'err');
      return navigator.clipboard.writeText(box.value).then(() => toast('Copied.', 'ok'),
                                                           () => toast('Copy failed. Select the text and copy it.', 'err'));
    }
    if ('replyDraft' in t.dataset) {
      if (!box.value.trim()) return toast(ERRORS.empty, 'err');
      return pending(t, 'Saving…', async () => {
        try {
          const out = await post('/api/people/draft', {key: slot.dataset.replyKey, body: box.value});
          toast(out.added ? 'Draft saved in the notes.' : 'That draft is already in the notes.', 'ok');
        } catch (err) { toast(message(err), 'err'); }
      });
    }
  });
}
