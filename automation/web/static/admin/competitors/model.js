// competitors/model.js — pure rules of the Competitors tab: filter, sort, group, compare. No DOM, no fetch.
export const TYPES = ['banquet', 'church', 'stack', 'event', 'chiavari', 'other', 'folding'];
export const SORTS = {qty: 'most chairs', price: 'lowest price', new: 'newest'};
export const DEFAULTS = Object.freeze({min: 50, max: null, types: TYPES.filter(t => t !== 'folding'), seen: 0, sort: 'qty',
  gone: false, unknown: false, stars: ['PHX', 'ATL', 'CA', 'OH']});

const DAY_MS = 864e5;

/** Days since the ad was posted (or first seen), counted to the snapshot day. */
export function age(row, day) {
  const from = row.posted || row.first_seen;
  return from ? Math.max(0, Math.round((Date.parse(day) - Date.parse(from)) / DAY_MS)) : null;
}

export function passes(row, f, day, q = '') {
  if (row.qty == null ? !f.unknown : row.qty < f.min) return false;
  if (f.max != null && !(row.price != null && row.price <= f.max)) return false;
  if (!f.types.includes(row.type) || (row.gone && !f.gone)) return false;
  if (f.seen) { const a = age(row, day); if (a == null || a >= f.seen) return false; }
  return !q || `${row.title} ${row.place} ${row.seller}`.toLowerCase().includes(q.trim().toLowerCase());
}

const last = (v) => v ?? Infinity;
const byQty = (a, b) => (b.qty ?? 0) - (a.qty ?? 0);
export function sorter(sort, day) {
  if (sort === 'price') return (a, b) => (last(a.price) === last(b.price) ? byQty(a, b) : last(a.price) - last(b.price));
  if (sort === 'new') return (a, b) => { const x = last(age(a, day)), y = last(age(b, day)); return x === y ? byQty(a, b) : x - y; };
  return byQty;
}

export function median(values) {
  const v = values.filter(x => x != null).sort((a, b) => a - b), m = v.length >> 1;
  return v.length ? (v.length % 2 ? v[m] : (v[m - 1] + v[m]) / 2) : null;
}

export const stats = (rows) => ({n: rows.length, chairs: rows.reduce((s, r) => s + (r.qty || 0), 0), median: median(rows.map(r => r.price))});

/** Our price in a market = the price of our biggest lot there. */
export const ourPrice = (market) => market?.mine?.find(l => l.price != null)?.price ?? null;

/** Rival price minus ours: negative = they are cheaper. null when either side is unknown. */
export const gap = (row, market) => { const p = ourPrice(market); return row.wanted || p == null || row.price == null ? null : row.price - p; };

/** Starred markets first, each group in the server's order. */
export const ordered = (markets, stars) => [...markets.filter(m => stars.includes(m.id)), ...markets.filter(m => !stars.includes(m.id))];

/** The rows of a scope: 'mine' (starred), 'all' (every city) or one market id. */
export function select(data, f, scope, q = '') {
  const cities = new Set(data.markets.map(m => m.id));
  const inScope = scope === 'mine' ? (r) => f.stars.includes(r.market) : scope === 'all' ? (r) => cities.has(r.market) : (r) => r.market === scope;
  return data.rows.filter(r => inScope(r) && passes(r, f, data.day, q)).sort(sorter(f.sort, data.day));
}
