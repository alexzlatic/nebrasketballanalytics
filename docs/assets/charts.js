/*
 * A small runtime for the site's chart pages.
 *
 * Each page declares its data files and default filters before loading this:
 *   <script>window.SITE = { data: { stints: 'data/stints.json' }, params: { view: 'season' } };</script>
 *
 * Page scripts then use `dash`:
 *   dash.data(id)            -> { status: 'loading' | 'ok' | 'error', data, meta, message }
 *                               (meta is the whole file, for files that carry more than rows)
 *   dash.calc(id, {inputs, fn})  a value worked out from data files; recomputed on every render
 *   dash.draw(name, fn | {mount, update})  fills every element with data-draw="name"
 *   dash.draw(name)          redraws one drawing
 *   dash.onData(fn)          runs before the drawings on every render
 *   dash.params() / dash.setParams({...}) / dash.resetParams()  page filters (kept in the URL)
 *   dash.colors              series colors (CSS variables)
 */
(function () {
  const cfg = window.SITE || {};
  const sources = {};
  const calcs = {};
  const draws = {};
  const order = [];
  const onDataFns = [];
  const made = new WeakMap();
  const defaults = Object.assign({}, cfg.params || {});
  let params = Object.assign({}, defaults, readHash());
  let cache = new Map();
  let started = false;
  let queued = false;

  function readHash() {
    try {
      const h = decodeURIComponent(location.hash.replace(/^#/, ''));
      if (!h.startsWith('{')) return {};
      const v = JSON.parse(h);
      return v && typeof v === 'object' ? v : {};
    } catch (e) { return {}; }
  }
  function writeHash() {
    const diff = {};
    Object.keys(params).forEach((k) => {
      if (JSON.stringify(params[k]) !== JSON.stringify(defaults[k])) diff[k] = params[k];
    });
    const h = Object.keys(diff).length ? '#' + encodeURIComponent(JSON.stringify(diff)) : '';
    try { history.replaceState(null, '', location.pathname + location.search + h); } catch (e) { /* ignore */ }
  }

  function safe(fn, label) {
    try { return fn(); } catch (e) { console.error('[charts] ' + label, e); return undefined; }
  }

  function data(id) {
    if (sources[id]) return sources[id];
    const c = calcs[id];
    if (!c) return { status: 'error', data: [], message: 'Unknown data: ' + id };
    if (cache.has(id)) return cache.get(id);
    const ins = c.inputs.map(data);
    let out;
    if (ins.some((d) => d.status === 'error')) out = { status: 'error', data: null, message: 'An input failed to load' };
    else if (ins.some((d) => d.status !== 'ok')) out = { status: 'loading', data: null };
    else {
      try { out = { status: 'ok', data: c.fn(...ins.map((d) => d.data)) }; }
      catch (e) { console.error('[charts] calc ' + id, e); out = { status: 'error', data: null, message: String(e) }; }
    }
    cache.set(id, out);
    return out;
  }

  function runDraw(name) {
    const d = draws[name];
    if (!d) return;
    document.querySelectorAll('[data-draw="' + name + '"]').forEach((el) => {
      if (el.closest('[hidden]')) return;
      safe(() => {
        if (typeof d === 'function') { d(el); return; }
        let m = made.get(el);
        if (m === undefined) { el.replaceChildren(); m = d.mount ? d.mount(el) : null; made.set(el, m === undefined ? null : m); }
        if (d.update) d.update(el, made.get(el));
      }, 'draw ' + name);
    });
  }

  function render() {
    queued = false;
    cache = new Map();
    onDataFns.forEach((fn) => safe(fn, 'onData'));
    order.forEach(runDraw);
  }
  function schedule() {
    if (!started || queued) return;
    queued = true;
    requestAnimationFrame(render);
  }

  const palette = ['--c1', '--c2', '--c3', '--c4', '--c5', '--c6', '--c7', '--c8', '--c9', '--c10', '--c11', '--c12'];
  window.dash = {
    colors: palette.map((v) => 'var(' + v + ')'),
    data,
    calc(id, o) { calcs[id] = { inputs: o.inputs || [], fn: o.fn }; },
    loader() {},
    draw(name, fn) {
      if (fn === undefined) { cache = new Map(); runDraw(name); return; }
      if (!draws[name]) order.push(name);
      draws[name] = fn;
    },
    onData(fn) { onDataFns.push(fn); if (started) safe(fn, 'onData'); },
    params() { return JSON.parse(JSON.stringify(params)); },
    setParams(o) {
      Object.keys(o).forEach((k) => { if (o[k] === null) delete params[k]; else params[k] = o[k]; });
      writeHash();
      schedule();
    },
    resetParams() { params = Object.assign({}, defaults); writeHash(); schedule(); },
    refresh() {},
    setLink() {},
  };

  Object.keys(cfg.data || {}).forEach((id) => {
    sources[id] = { status: 'loading', data: [] };
    fetch(cfg.data[id], { cache: 'no-cache' })
      .then((r) => { if (!r.ok) throw new Error(r.status + ' ' + r.statusText); return r.json(); })
      .then((j) => { sources[id] = { status: 'ok', data: Array.isArray(j) ? j : (j.rows || j.data || j), meta: Array.isArray(j) ? null : j }; schedule(); })
      .catch((e) => { console.error('[charts] load ' + id, e); sources[id] = { status: 'error', data: [], message: String(e) }; schedule(); });
  });

  let lastW = 0;
  document.addEventListener('DOMContentLoaded', () => {
    started = true;
    render();
    if ('ResizeObserver' in window) {
      new ResizeObserver(() => {
        const w = document.documentElement.clientWidth;
        if (Math.abs(w - lastW) > 4) { lastW = w; schedule(); }
      }).observe(document.documentElement);
    }
    window.addEventListener('hashchange', () => { params = Object.assign({}, defaults, readHash()); schedule(); });
  });
})();

/* Footer: when the data was last refreshed. */
document.addEventListener('DOMContentLoaded', () => {
  const el = document.querySelector('[data-updated]');
  if (!el) return;
  fetch(el.getAttribute('data-updated'), { cache: 'no-cache' })
    .then((r) => r.json())
    .then((m) => {
      const t = new Date(m.updated);
      el.textContent = `${m.games.length} games, updated ${t.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })} from ${m.source}`;
    })
    .catch(() => { el.textContent = 'Data source: ESPN play-by-play'; });
});

/* Navigation: a scarlet bar that follows the pointer and rests under the current page. */
document.addEventListener('DOMContentLoaded', () => {
  const nav = document.querySelector('.site-nav');
  const bar = nav && nav.querySelector('.site-nav-bar');
  if (!nav || !bar) return;
  const links = [...nav.querySelectorAll('a')];
  const current = links.find((a) => a.getAttribute('aria-current') === 'page');
  const moveTo = (a) => {
    if (!a) { bar.style.width = '0px'; return; }
    const pad = parseFloat(getComputedStyle(a).paddingLeft) || 0;
    bar.style.width = Math.max(0, a.offsetWidth - pad * 2) + 'px';
    bar.style.transform = `translateX(${a.offsetLeft + pad}px)`;
  };
  moveTo(current);
  requestAnimationFrame(() => bar.classList.add('is-ready'));
  links.forEach((a) => {
    a.addEventListener('pointerenter', () => moveTo(a));
    a.addEventListener('focus', () => moveTo(a));
  });
  nav.addEventListener('pointerleave', () => moveTo(current));
  nav.addEventListener('focusout', (e) => { if (!nav.contains(e.relatedTarget)) moveTo(current); });
  window.addEventListener('resize', () => moveTo(current));
  if (document.fonts) document.fonts.ready.then(() => moveTo(current));
});
