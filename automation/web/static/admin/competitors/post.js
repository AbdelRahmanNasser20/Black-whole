// competitors/post.js — one listing, rebuilt from what the sweep kept, so nobody has to open the original ad.
import {escapeHtml, escapeAttr} from '../shared.js';
import {fmt} from '../../ui/state.js';
import {age, gap, ourPrice} from './model.js';
import {gapClass, marketOf, money, photo, tag} from './parts.js';

function compare(row, market) {
  const g = gap(row, market);
  if (g == null) return '';
  const text = g === 0 ? 'Same price as ours' : `${money(Math.abs(g))} ${g < 0 ? 'cheaper than' : 'more than'} ours`;
  return `<p class="cmp-gap ${gapClass(row, market)}">${text} (${money(ourPrice(market))})</p>`;
}

export function renderPost({data, row, at, total, pic = 0}) {
  const market = marketOf(data, row.market), a = age(row, data.day), seen = row.posted || row.first_seen;
  const facts = [
    ['Chairs', row.qty == null ? 'not stated' : fmt.int(row.qty)],
    ['Whole lot', row.qty && row.price != null ? `about ${money(Math.round(row.qty * row.price))}` : ''],
    ['Condition', row.condition], ['Location', row.place], ['Market', market?.name], ['Seller', row.seller],
    [row.posted ? 'Posted' : 'First seen', seen ? `${seen} (${a} days)` : ''], ['Gone since', row.gone],
    ['Asking price', row.history.length > 1 ? row.history.map(money).join(' → ') : ''], ['Source', row.source],
  ].filter(([, v]) => v);
  const pics = row.photos;
  return `<div class="cmp-post-bar"><button type="button" class="btn btn-small" data-post="close">← back</button>
      <span class="result-count"><strong>${at + 1}</strong> of ${total}</span>
      <button type="button" class="btn btn-small" data-post="prev"${at > 0 ? '' : ' disabled'}>previous</button>
      <button type="button" class="btn btn-small" data-post="next"${at < total - 1 ? '' : ' disabled'}>next</button></div>
    <div class="cmp-post-body"><div class="cmp-gallery"><div class="cmp-big"><span>${pics.length ? 'photo expired' : 'no photo in this ad'}</span>${photo(pics[pic], row.title)}</div>${
    pics.length > 1 ? `<div class="cmp-pics">${pics.map((u, i) => `<button type="button" data-pic="${i}" aria-current="${i === pic}" aria-label="Photo ${i + 1}">${photo(u)}</button>`).join('')}</div>` : ''}</div>
    <div class="cmp-info">${tag(row, data.day)}<h2>${escapeHtml(row.title)}</h2>
      <p class="cmp-price">${money(row.price)} <span>${row.wanted ? 'offered per chair' : 'per chair'}</span></p>${compare(row, market)}
      <dl class="cmp-dl">${facts.map(([k, v]) => `<dt>${k}</dt><dd>${escapeHtml(v)}</dd>`).join('')}</dl>
      <h3>${row.wanted ? 'What they want' : 'What the seller says'}</h3><div class="cmp-desc">${escapeHtml(row.desc || 'The sweep has no description for this ad.')}</div>
      ${row.url ? `<a class="btn btn-small" href="${escapeAttr(row.url)}" target="_blank" rel="noopener noreferrer">open original ad ↗</a>` : ''}</div></div>`;
}
