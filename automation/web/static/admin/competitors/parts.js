// competitors/parts.js — markup shared by the views: money, photo, price gap, tags, the listing table.
import {escapeHtml, escapeAttr} from '../shared.js';
import {fmt} from '../../ui/state.js';
import {age, gap} from './model.js';

export const money = (v) => (v == null ? '—' : '$' + Number(v).toLocaleString('en-US', {minimumFractionDigits: v % 1 ? 2 : 0, maximumFractionDigits: 2}));
export const qty = (v) => (v == null ? '?' : fmt.int(v));
export const marketOf = (data, id) => data.markets.find(m => m.id === id) || data.other.find(m => m.id === id);
/** Rival photos are hotlinked and expire after some days: no referrer, and a dead one removes itself. */
export const photo = (url, alt = '') => (url ? `<img src="${escapeAttr(url)}" alt="${escapeAttr(alt)}" loading="lazy" referrerpolicy="no-referrer" onerror="this.remove()">` : '');

export function gapText(row, market) {
  const g = gap(row, market);
  return g == null ? '—' : g === 0 ? 'same' : `${g < 0 ? '−' : '+'}${money(Math.abs(g))}`;
}
export function gapClass(row, market) { const g = gap(row, market); return g == null ? '' : g < 0 ? 'is-under' : 'is-over'; }

export function tag(row, day) {
  if (row.wanted) return '<span class="badge cmp-tag is-buyer">buyer</span>';
  if (row.gone) return '<span class="badge badge-closed cmp-tag">gone</span>';
  return age(row, day) === 0 ? '<span class="badge badge-live cmp-tag">new</span>' : '';
}

export function facts(row, day) {
  const a = age(row, day);
  return [row.place, a == null ? '' : `${a}d`, row.source === 'Facebook' ? '' : row.source, row.seller].filter(Boolean).map(escapeHtml).join(' · ');
}

/** The listing table. `wide` adds the gap to our price and the market. Every row opens the listing (data-lot). */
export function table(data, rows, {wide = false} = {}) {
  return `<table class="table cmp-table"><thead><tr><th class="cmp-pic"><span class="visually-hidden">Photo</span></th><th class="num">Chairs</th><th class="num">$ each</th>${
    wide ? '<th class="num">vs ours</th>' : ''}<th>Listing</th>${wide ? '<th>Market</th>' : ''}</tr></thead><tbody>${rows.map(r => {
    const m = marketOf(data, r.market);
    return `<tr data-lot="${escapeAttr(r.id)}"${r.gone ? ' class="is-gone"' : ''}>
      <td class="cmp-pic"><span class="cmp-thumb">${photo(r.photos[0])}</span></td>
      <td class="num cmp-qty">${qty(r.qty)}</td>
      <td class="num ${gapClass(r, m)}">${r.was != null ? `<s>${money(r.was)}</s> ` : ''}${money(r.price)}</td>
      ${wide ? `<td class="num ${gapClass(r, m)}">${gapText(r, m)}</td>` : ''}
      <td class="cmp-what"><button type="button" class="cmp-open" title="${escapeAttr(r.title)}">${escapeHtml(r.title)}</button><span class="cmp-facts">${tag(r, data.day)}${facts(r, data.day)}</span></td>
      ${wide ? `<td class="cmp-market">${escapeHtml(m?.name || '')}</td>` : ''}</tr>`;
  }).join('')}</tbody></table>`;
}
export const none = (text = 'No listing matches these filters.') => `<p class="cmp-none">${escapeHtml(text)}</p>`;
