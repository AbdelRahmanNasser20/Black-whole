// static/ui/card.js — the §1.4 feed card. One renderer for /deals, the map side list, "Similar lots", and the preview.
// Input: one `/deals/api/lots` row. `photo_url` (when the server sends one) is the SOURCE site's own image,
// hotlinked with no referrer — never a copy of ours.
import {esc, fmt, skeleton} from './state.js';
import {starId} from './stars.js';

const HOUR_MS = 3600 * 1000;

function bandLabel(row) {
  // `subcategory` is set for real-estate rows only (land / house / commercial / other).
  const cat = (row.canonical_category || 'lot').replace(/_/g, ' ').toUpperCase()
    + (row.subcategory ? ' · ' + esc(String(row.subcategory).toUpperCase()) : '');
  return row.state ? `${cat} · ${esc(row.state)}` : cat;
}

function timerHtml(row, nowMs) {
  if (row.outcome_complete) {
    const why = row.outcome ? ' · ' + String(row.outcome).replace(/_/g, ' ') : '';
    return `<span class="card-timer is-closed">closed${esc(why)}</span>`;
  }
  const iso = row.end_utc || '';
  const left = iso ? new Date(iso).getTime() - nowMs : NaN;
  const urgent = Number.isFinite(left) && left > 0 && left < HOUR_MS;
  return `<span class="card-timer${urgent ? ' is-urgent' : ''}" data-ends="${esc(iso)}">⏱ ${esc(fmt.endsIn(iso, nowMs))}</span>`;
}

export function card(row, {compact = false} = {}) {
  const nowMs = Date.now();
  const closed = !!row.outcome_complete;
  const price = closed && row.final_bid != null ? row.final_bid : row.current_bid;
  const bids = closed && row.final_bid_count != null ? row.final_bid_count : (row.bid_count ?? 0);
  const qty = Number(row.quantity) || 0;
  const showUnit = !compact && qty > 1 && row.quantity_source !== 'default' && row.unit_bid != null;
  const place = [row.city, row.state].filter(Boolean).map(esc).join(', ');
  const chips = [];
  if (!compact && row.landed_cost != null) chips.push(`<span class="chip chip-mono">landed ${esc(fmt.money(row.landed_cost))}</span>`);
  if (!compact && !closed && !bids) chips.push('<span class="chip chip-mono">no bids yet</span>');
  // Signed-in extras (present only on /deals/api/lots for onboarded platform users).
  if (!compact && row.flip_score != null) chips.push(`<span class="chip chip-mono">flip ${esc(String(Math.round(row.flip_score)))}</span>`);
  if (!compact && row.max_bid != null) chips.push(`<span class="chip chip-mono">max bid ${esc(fmt.money(row.max_bid))}</span>`);
  if (!compact && row.lot_key && row.saved != null) {
    chips.push(`<button type="button" class="btn btn-ghost btn-small card-save" data-save-source="${esc(row.source)}" data-save-key="${esc(row.lot_key)}" data-saved="${row.saved ? '1' : '0'}">${row.saved ? 'Saved' : 'Save'}</button>`);
  }
  // Source badge = the external link's word. Rows from deal_lots carry govdeals_url; rows from the other
  // recorder sites carry url + source_name (server-normalised, see deals_sources.py).
  const extUrl = row.url || row.govdeals_url;
  const source = row.source || 'govdeals';
  const sourceName = row.source_name || 'GovDeals';
  const ext = extUrl
    ? `<a class="card-ext" href="${esc(extUrl)}" target="_blank" rel="noopener" aria-label="Open on ${esc(sourceName)}"><span class="card-ext-word card-source" data-source="${esc(source)}">${esc(sourceName)}</span> ↗</a>` : '';
  // No viewer page for a non-GovDeals lot: the title goes straight to the source site.
  const title = esc(row.title || 'Untitled lot');
  const titleHtml = row.viewer_url
    ? `<a class="card-title card-link" href="${esc(row.viewer_url)}">${title}</a>`
    : extUrl ? `<a class="card-title card-link" href="${esc(extUrl)}" target="_blank" rel="noopener">${title}</a>`
    : `<span class="card-title">${title}</span>`;
  const photo = !compact && typeof row.photo_url === 'string' && /^https:\/\//.test(row.photo_url)
    ? `<a class="card-photo" href="${esc(row.viewer_url || extUrl || '#')}"${row.viewer_url ? '' : ' target="_blank" rel="noopener"'} tabindex="-1" aria-hidden="true"><img src="${esc(row.photo_url)}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror="this.parentNode.remove()"></a>` : '';
  // A star for everyone: stars.js keeps them in this browser (data-row carries what the star stores).
  const sid = starId(row);
  const star = !compact && sid ? `<button type="button" class="card-star" data-star-id="${esc(sid)}" aria-pressed="false" aria-label="Star this lot"></button>` : '';
  const rowAttr = star ? ` data-row="${esc(JSON.stringify(row))}"` : '';
  return `<article class="card${compact ? ' card-compact' : ''}${closed ? ' is-closed' : ''}" data-source="${esc(source)}"${rowAttr}>
  <div class="card-band"><span class="card-cat">${bandLabel(row)}</span>${ext}${timerHtml(row, nowMs)}</div>
  ${photo}${star}
  <div class="card-price-row"><span class="card-price">${esc(fmt.money(price))}</span>${showUnit
    ? `<span class="card-unit">${esc(fmt.int(qty))} × ${esc(fmt.money(row.unit_bid))} /unit</span>` : ''}</div>
  ${titleHtml}
  <div class="card-meta">${place || '—'} · <span class="card-bids${bids > 0 ? ' has-bids' : ''}">${esc(fmt.int(bids))} bid${bids === 1 ? '' : 's'}</span></div>
  ${chips.length ? `<div class="card-chips">${chips.join('')}</div>` : ''}
</article>`;
}

export function cardSkeleton(n = 8) { return skeleton('card', n); }

export function tickTimers(root = document) {
  const nowMs = Date.now();
  root.querySelectorAll('[data-ends]').forEach(el => {
    const iso = el.dataset.ends;
    if (!iso) return;
    const left = new Date(iso).getTime() - nowMs;
    el.textContent = '⏱ ' + fmt.endsIn(iso, nowMs);
    el.classList.toggle('is-urgent', left > 0 && left < HOUR_MS);
  });
}
