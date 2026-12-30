// competitors/views.js — the view registry. A view = {id, label, render(ctx) → html}, ctx = {data, filter, scope, q, rows}.
// To add a view, add one entry: the switch in the toolbar, the URL key and the listing drawer pick it up.
import {escapeHtml, escapeAttr} from '../shared.js';
import {fmt} from '../../ui/state.js';
import {ordered, select, stats} from './model.js';
import {facts, gapClass, gapText, marketOf, money, none, photo, qty, table, tag} from './parts.js';

const emptyText = (m) => (m && m.swept === false ? 'The daily sweep does not cover this city yet.' : undefined);

function head(title, rows, mine = []) {
  const s = stats(rows);
  return `<header class="cmp-head"><h2>${escapeHtml(title)}</h2><span class="cmp-sum"><strong>${s.n}</strong> rivals · <strong>${fmt.int(s.chairs)}</strong> chairs · median <strong>${money(s.median)}</strong></span>${
    mine.length ? `<span class="cmp-mine">ours ${mine.map(l => `<span class="cmp-lot">${escapeHtml(l.name)} · ${fmt.int(l.qty)} · ${money(l.price)}</span>`).join('')}</span>` : ''}</header>`;
}

const scopeName = ({data, scope}) => (scope === 'mine' ? 'My cities' : scope === 'all' ? `All ${data.markets.length} cities` : marketOf(data, scope)?.name || scope);
const scopeHead = (ctx) => head(scopeName(ctx), ctx.rows, ctx.data.markets.find(m => m.id === ctx.scope)?.mine);

const board = {
  id: 'board', label: 'board',
  render(ctx) {
    const {data, filter, scope, q} = ctx;
    if (scope !== 'mine') return tableView.render(ctx);
    const mine = ordered(data.markets, filter.stars).filter(m => filter.stars.includes(m.id));
    if (!mine.length) return none('Star a city on the left to see it here.');
    return `<div class="cmp-board">${mine.map(m => {
      const rows = select(data, filter, m.id, q);
      return `<section class="cmp-pane" aria-label="${escapeAttr(m.name)}">${head(m.name, rows, m.mine)}<div class="cmp-scroll">${rows.length ? table(data, rows) : none(emptyText(m))}</div></section>`;
    }).join('')}</div>`;
  },
};

const tableView = {
  id: 'table', label: 'table',
  render: (ctx) => `${scopeHead(ctx)}<div class="cmp-scroll">${ctx.rows.length ? table(ctx.data, ctx.rows, {wide: true}) : none(emptyText(marketOf(ctx.data, ctx.scope)))}</div>`,
};

const cards = {
  id: 'cards', label: 'photos',
  render: (ctx) => `${scopeHead(ctx)}<div class="cmp-scroll">${ctx.rows.length ? `<div class="cmp-cards">${ctx.rows.map(r => {
    const m = marketOf(ctx.data, r.market);
    return `<article class="cmp-card${r.gone ? ' is-gone' : ''}" data-lot="${escapeAttr(r.id)}"><span class="cmp-card-pic">${photo(r.photos[0])}</span>
      <span class="cmp-card-price"><strong>${money(r.price)}</strong><span>${qty(r.qty)} chairs</span><span class="${gapClass(r, m)}">${gapText(r, m)}</span></span>
      <button type="button" class="cmp-open">${escapeHtml(r.title)}</button><span class="cmp-facts">${tag(r, ctx.data.day)}${facts(r, ctx.data.day)}</span></article>`;
  }).join('')}</div>` : none(emptyText(marketOf(ctx.data, ctx.scope)))}</div>`,
};

export const VIEWS = [board, tableView, cards];
export const viewIds = VIEWS.map(v => v.id);
export const viewById = (id) => VIEWS.find(v => v.id === id) || VIEWS[0];
