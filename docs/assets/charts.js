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

/* ---------------------------------------------------------------------------
 * The dock: sections along the bottom, with a basketball that dribbles to the
 * section you point at and a shot-clock ring that fills as you scroll.
 * ------------------------------------------------------------------------- */
document.addEventListener('DOMContentLoaded', () => {
  const dock = document.querySelector('.dock');
  if (!dock) return;
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const row = dock.querySelector('.dock-sections');
  const links = [...dock.querySelectorAll('.dock-link')];
  const ball = dock.querySelector('.dock-ball');
  const body = ball && ball.querySelector('.dock-ball-body');
  const current = links.find((a) => a.getAttribute('aria-current') === 'page');
  const sections = window.SECTIONS || [];
  const here = sections.findIndex((s) => current && s.href === current.getAttribute('href'));
  let x = 0;
  const centerOf = (a) => a.offsetLeft + a.offsetWidth / 2 - ball.offsetWidth / 2;
  const place = (nx) => { x = nx; ball.style.transform = `translateX(${nx}px)`; };
  let anim = null;
  const dribbleTo = (nx) => {
    if (!ball) return;
    if (reduce || Math.abs(nx - x) < 1) { place(nx); return; }
    const from = x, dist = Math.abs(nx - from), hop = Math.min(26, 10 + dist / 8);
    if (anim) anim.cancel();
    anim = ball.animate([
      { transform: `translate(${from}px, 0)` },
      { transform: `translate(${(from + nx) / 2}px, ${-hop}px)`, offset: 0.5 },
      { transform: `translate(${nx}px, 0)` },
    ], { duration: Math.min(520, 260 + dist * 0.6), easing: 'cubic-bezier(.34,.12,.42,1)' });
    place(nx);
    anim.onfinish = () => { if (body) body.animate([{ transform: 'scale(1.12, .84)' }, { transform: 'scale(1, 1)' }], { duration: 220, easing: 'ease-out' }); };
  };
  if (ball) {
    ball.style.opacity = current ? '1' : '0';
    const target = current ? centerOf(current) : 0;
    const prev = Number(sessionStorage.getItem('dockX'));
    sessionStorage.removeItem('dockX');
    if (Number.isFinite(prev) && prev > 0 && !reduce) { place(prev); requestAnimationFrame(() => dribbleTo(target)); }
    else place(target);
    links.forEach((a) => {
      a.addEventListener('pointerenter', () => { ball.style.opacity = '1'; dribbleTo(centerOf(a)); });
      a.addEventListener('focus', () => { ball.style.opacity = '1'; dribbleTo(centerOf(a)); });
      a.addEventListener('click', () => sessionStorage.setItem('dockX', String(x)));
    });
    row.addEventListener('pointerleave', () => { if (current) dribbleTo(centerOf(current)); else ball.style.opacity = '0'; });
    window.addEventListener('resize', () => { if (current) place(centerOf(current)); });
    if (document.fonts) document.fonts.ready.then(() => { if (current) place(centerOf(current)); });
    // Shot-clock ring: how far down the page you are.
    const ring = ball.querySelector('.dock-clock-fill');
    const C = 2 * Math.PI * 18.5;
    if (ring) { ring.style.strokeDasharray = C; }
    const onScroll = () => {
      const max = document.documentElement.scrollHeight - window.innerHeight;
      const p = max > 0 ? Math.min(1, Math.max(0, window.scrollY / max)) : 0;
      if (ring) ring.style.strokeDashoffset = String(C * (1 - p));
    };
    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();
  }

  // (The chapter-by-chapter navigator that used to sit above the dock was removed: scrolling is enough.)
});

/* Fewer words: each chart's explanation folds behind a small "?" next to its heading. */
document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('main h2').forEach((h, n) => {
    const card = h.parentElement;
    if (!card) return;
    const sub = [...card.children].find((el) => el !== h && /(^| )(a-sub|pp-sub|sp-sub)( |$)/.test(el.className) && el.compareDocumentPosition(h) & Node.DOCUMENT_POSITION_PRECEDING && !el.hasAttribute('data-draw'));
    if (!sub || !sub.textContent.trim()) return;
    const id = 'how-' + n;
    sub.id = sub.id || id;
    sub.classList.add('fold');
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'how'; b.textContent = '?';
    b.setAttribute('aria-expanded', 'false'); b.setAttribute('aria-controls', sub.id);
    b.setAttribute('aria-label', 'How to read this chart');
    b.addEventListener('click', () => {
      const open = b.getAttribute('aria-expanded') !== 'true';
      b.setAttribute('aria-expanded', String(open));
      sub.classList.toggle('open', open);
    });
    h.appendChild(b);
  });
});
