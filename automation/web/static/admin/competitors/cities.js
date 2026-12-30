// competitors/cities.js — the market list on the left: rivals, chairs, median and our price per city, starred first.
import {escapeHtml, escapeAttr} from '../shared.js';
import {fmt} from '../../ui/state.js';
import {ordered, ourPrice, select, stats} from './model.js';
import {money} from './parts.js';

export function renderCities({data, filter, scope, q}) {
  const line = (id, name, {star = null, ours = null, swept = true} = {}) => {
    const s = stats(select(data, filter, id, q));
    return `<tr data-scope="${escapeAttr(id)}" class="${scope === id ? 'is-selected' : ''}">
      <td class="cmp-city">${star == null ? '<span class="cmp-star" aria-hidden="true"></span>' : `<button type="button" class="cmp-star" data-star="${escapeAttr(id)}" aria-pressed="${star}" aria-label="My city: ${escapeAttr(name)}">${star ? '★' : '☆'}</button>`}<button type="button" class="cmp-city-name"${scope === id ? ' aria-current="true"' : ''}>${escapeHtml(name)}</button></td>
      ${swept ? `<td class="num">${s.n}</td><td class="num">${fmt.int(s.chairs)}</td><td class="num">${money(s.median)}</td>` : '<td class="num cmp-off" colspan="3">not swept yet</td>'}
      <td class="num cmp-ours">${ours == null ? '' : money(ours)}</td></tr>`;
  };
  return `<table class="table cmp-cities"><thead><tr><th>City</th><th class="num">Rivals</th><th class="num">Chairs</th><th class="num">Median</th><th class="num">Ours</th></tr></thead><tbody>${
    line('mine', 'My cities')}${line('all', `All ${data.markets.length} cities`)}${
    ordered(data.markets, filter.stars).map(m => line(m.id, m.name, {star: filter.stars.includes(m.id), ours: ourPrice(m), swept: m.swept})).join('')}${
    data.other.filter(o => data.rows.some(r => r.market === o.id)).map(o => line(o.id, o.name)).join('')}</tbody></table>`;
}
