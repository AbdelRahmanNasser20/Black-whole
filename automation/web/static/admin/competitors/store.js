// competitors/store.js — the tab's state. The URL wins (k-prefixed keys, so a link keeps the view), then the
// browser's saved default, then DEFAULTS. Stars are saved at once, the other filters on "save default".
import {getParams, setParams} from '../shared.js';
import {DEFAULTS, SORTS, TYPES} from './model.js';

const KEY = 'admin.competitors.v1';
export const state = {data: null, filter: {...DEFAULTS}, scope: 'mine', view: 'board', q: '', open: null};

function saved() { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch (_) { return {}; } }
function write(patch) { try { localStorage.setItem(KEY, JSON.stringify({...saved(), ...patch})); } catch (_) { /* private mode */ } }

const base = () => ({...DEFAULTS, ...saved()});
const number = (v, fallback) => (v != null && v !== '' && Number(v) >= 0 ? Number(v) : fallback);
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

export function readUrl(views) {
  const p = getParams(), b = base();
  const types = p.ktype == null ? b.types : p.ktype.split(',').filter(t => TYPES.includes(t));
  state.filter = {
    min: number(p.kmin, b.min), max: p.kmax === 'any' ? null : number(p.kmax, b.max), types, stars: b.stars,
    seen: number(p.kseen, b.seen), sort: SORTS[p.ksort] ? p.ksort : b.sort,
    gone: p.kgone ? p.kgone === '1' : b.gone, unknown: p.kunk ? p.kunk === '1' : b.unknown,
  };
  state.scope = p.kcity || 'mine';
  state.view = views.includes(p.kview) ? p.kview : views[0];
  state.q = p.kq || '';
  state.open = p.klot || null;
}

export function writeUrl({push = false} = {}) {
  const f = state.filter, b = base(), diff = (k, text) => (same(f[k], b[k]) ? null : text);
  setParams({
    kmin: diff('min', String(f.min)), kmax: diff('max', f.max == null ? 'any' : String(f.max)), ktype: diff('types', f.types.join(',')),
    kseen: diff('seen', String(f.seen)), ksort: diff('sort', f.sort), kgone: diff('gone', f.gone ? '1' : '0'),
    kunk: diff('unknown', f.unknown ? '1' : '0'), kq: state.q || null, kcity: state.scope === 'mine' ? null : state.scope,
    kview: state.view === 'board' ? null : state.view, klot: state.open,
  }, {replace: !push});
}

export function saveDefault() { const {stars, ...f} = state.filter; write(f); writeUrl(); }
export function resetDefault() {
  const stars = state.filter.stars;
  try { localStorage.setItem(KEY, JSON.stringify({stars})); } catch (_) { /* private mode */ }
  state.filter = {...DEFAULTS, stars}; state.q = ''; writeUrl();
}
export function toggleStar(id) {
  const s = state.filter.stars;
  state.filter.stars = s.includes(id) ? s.filter(x => x !== id) : [...s, id];
  write({stars: state.filter.stars});
}
