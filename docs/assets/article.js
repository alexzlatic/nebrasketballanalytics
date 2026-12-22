/* Articles: turns the Markdown an article is written in into the page readers see.
   The writer's preview uses this same file, so the preview is exactly what gets published.

   Writing syntax (all optional):
     ## Heading            ### Smaller heading
     **bold**  *italic*  ==highlight==  [link](https://...)  `code`
     > A pull quote           (a last line starting with -- names who said it)
     - list item           1. numbered item
     ---                   (a divider)
     ![Caption](articles/img/photo.jpg)     an image with a caption, on its own line
     | table | rows |      (second row of dashes)
     [[stat +6.5 | Projected wins above bubble | note]]
     [[wab]] [[seeds]] [[reach]] [[sites]] [[shots Player Name]] [[winprob Opponent]]   live site charts
     ```chart             a chart from your own numbers (see the writer's help)
*/
(() => {
  const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const safeUrl = (u) => {
    u = String(u || '').trim();
    if (/^(https?:|mailto:)/i.test(u) || /^[\w./#?=&%-]+$/.test(u)) return u;
    return '#';
  };

  // ------------------------------------------------------------------ inline
  function inline(text, opts) {
    const codes = [];
    let s = esc(text).replace(/`([^`]+)`/g, (m, c) => { codes.push(c); return `\u0000${codes.length - 1}\u0000`; });
    s = s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (m, t, u) => {
      const url = safeUrl(u.replace(/&amp;/g, '&'));
      const ext = /^https?:/i.test(url) && !url.includes(location.host);
      return `<a href="${esc(url)}"${ext ? ' target="_blank" rel="noopener"' : ''}>${t}</a>`;
    });
    s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/(^|[^\w*])\*([^*\s][^*]*)\*(?!\w)/g, '$1<em>$2</em>')
      .replace(/(^|[^\w])_([^_\s][^_]*)_(?!\w)/g, '$1<em>$2</em>')
      .replace(/==([^=]+)==/g, '<mark>$1</mark>');
    return s.replace(/\u0000(\d+)\u0000/g, (m, i) => `<code>${codes[+i]}</code>`);
  }

  // ------------------------------------------------------------------ blocks
  function parse(md) {
    const lines = String(md || '').replace(/\r\n?/g, '\n').split('\n');
    const out = [];
    let para = [];
    const flush = () => { if (para.length) { out.push({ t: 'p', text: para.join(' ') }); para = []; } };
    for (let i = 0; i < lines.length; i++) {
      const raw = lines[i], line = raw.trim();
      if (/^```/.test(line)) {
        flush();
        const lang = line.slice(3).trim().toLowerCase(), body = [];
        while (++i < lines.length && !/^```/.test(lines[i].trim())) body.push(lines[i]);
        out.push(lang === 'chart' ? { t: 'chart', body: body.join('\n') } : { t: 'code', text: body.join('\n') });
        continue;
      }
      if (!line) { flush(); continue; }
      let m;
      if ((m = line.match(/^(#{1,3})\s+(.*)$/))) { flush(); out.push({ t: m[1].length === 3 ? 'h3' : 'h2', text: m[2] }); continue; }
      if (/^(-{3,}|\*{3,}|_{3,})$/.test(line)) { flush(); out.push({ t: 'hr' }); continue; }
      if ((m = line.match(/^\[\[\s*([\s\S]+?)\s*\]\]$/))) { flush(); out.push({ t: 'embed', text: m[1] }); continue; }
      if ((m = line.match(/^!\[([^\]]*)\]\(([^)\s]+)(?:\s+"([^"]*)")?\)$/))) { flush(); out.push({ t: 'img', alt: m[1], src: m[2], cap: m[3] || m[1] }); continue; }
      if (/^>/.test(line)) {
        flush();
        const q = [];
        for (; i < lines.length && /^>/.test(lines[i].trim()); i++) q.push(lines[i].trim().replace(/^>\s?/, ''));
        i--;
        let cite = '';
        if (q.length > 1 && /^(--|—)\s*/.test(q[q.length - 1])) cite = q.pop().replace(/^(--|—)\s*/, '');
        out.push({ t: 'quote', text: q.join(' '), cite });
        continue;
      }
      if (/^([-*+]|\d+[.)])\s+/.test(line)) {
        flush();
        const ordered = /^\d/.test(line), items = [];
        for (; i < lines.length; i++) {
          const l = lines[i].trim();
          if (/^([-*+]|\d+[.)])\s+/.test(l)) items.push(l.replace(/^([-*+]|\d+[.)])\s+/, ''));
          else if (l && items.length && /^\s{2,}/.test(lines[i])) items[items.length - 1] += ' ' + l;
          else break;
        }
        i--;
        out.push({ t: ordered ? 'ol' : 'ul', items });
        continue;
      }
      if (/^\|.*\|$/.test(line) && i + 1 < lines.length && /^\|?\s*:?-{2,}/.test(lines[i + 1].trim())) {
        flush();
        const row = (l) => l.trim().replace(/^\||\|$/g, '').split('|').map((c) => c.trim());
        const head = row(line), rows = [];
        const align = row(lines[i + 1]).map((c) => (/:$/.test(c) ? 'right' : ''));
        for (i += 2; i < lines.length && /^\|/.test(lines[i].trim()); i++) rows.push(row(lines[i]));
        i--;
        out.push({ t: 'table', head, rows, align });
        continue;
      }
      para.push(line);
    }
    flush();
    return out;
  }

  // ------------------------------------------------------------------ render
  function render(md, root, opts = {}) {
    const resolve = opts.resolve || ((s) => s);
    // Charts that haven't changed since the last render are kept as they are (the writer re-renders as you type).
    const prev = root._charts || new Map(), next = new Map();
    root.replaceChildren();
    root.classList.add('ar-body');
    const pending = [];
    for (const b of parse(md)) {
      let el;
      if (b.t === 'p') { el = document.createElement('p'); el.innerHTML = inline(b.text); }
      else if (b.t === 'h2' || b.t === 'h3') {
        el = document.createElement(b.t); el.innerHTML = inline(b.text);
        if (b.t === 'h2' && opts.chapters) el.setAttribute('data-chapter', el.textContent);
      } else if (b.t === 'hr') { el = document.createElement('hr'); }
      else if (b.t === 'code') { el = document.createElement('pre'); el.textContent = b.text; }
      else if (b.t === 'quote') {
        el = document.createElement('blockquote'); el.className = 'ar-quote';
        el.innerHTML = `<p>${inline(b.text)}</p>` + (b.cite ? `<cite>${inline(b.cite)}</cite>` : '');
      } else if (b.t === 'ul' || b.t === 'ol') {
        el = document.createElement(b.t); el.innerHTML = b.items.map((x) => `<li>${inline(x)}</li>`).join('');
      } else if (b.t === 'table') {
        el = document.createElement('div'); el.className = 'ar-table';
        const td = (c, j, tag) => `<${tag}${b.align[j] ? ' class="num"' : ''}>${inline(c)}</${tag}>`;
        el.innerHTML = `<table><thead><tr>${b.head.map((c, j) => td(c, j, 'th')).join('')}</tr></thead><tbody>${
          b.rows.map((r) => `<tr>${r.map((c, j) => td(c, j, 'td')).join('')}</tr>`).join('')}</tbody></table>`;
      } else if (b.t === 'img') {
        el = document.createElement('figure'); el.className = 'ar-figure ar-photo';
        const img = document.createElement('img');
        img.src = resolve(safeUrl(b.src)); img.alt = b.alt || ''; img.loading = 'lazy'; img.decoding = 'async';
        el.appendChild(img);
        if (b.cap) { const c = document.createElement('figcaption'); c.innerHTML = inline(b.cap); el.appendChild(c); }
      } else if (b.t === 'embed' || b.t === 'chart') {
        const key = b.t + '\u0001' + (b.text || b.body);
        const old = prev.get(key);
        if (old && old.length) { el = old.shift(); }
        else { el = document.createElement('figure'); el.className = 'ar-figure ar-chart'; pending.push([el, b]); }
        if (!next.has(key)) next.set(key, []);
        next.get(key).push(el);
      }
      if (el) root.appendChild(el);
    }
    root._charts = next;
    for (const [el, b] of pending) {
      try { (b.t === 'chart' ? customChart(el, b.body) : embed(el, b.text)); }
      catch (e) { problem(el, String(e.message || e)); }
    }
    return root;
  }

  // ------------------------------------------------------------------ chart helpers
  const cache = {};
  const load = (name) => (cache[name] = cache[name] || fetch(`data/${name}.json`, { cache: 'no-cache' }).then((r) => {
    if (!r.ok) throw new Error(`Couldn't load ${name} data.`);
    return r.json();
  }));
  const COLORS = ['#d00000', '#4f6d8f', '#d49a1f', '#1f9e8f', '#7b5ea7', '#8a919c'];
  const pct = (v) => (v >= 0.995 ? '>99%' : v > 0 && v < 0.005 ? '<1%' : Math.round(v * 100) + '%');
  const fmtDay = (iso) => new Date(iso).toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'America/Chicago' });

  function frame(el, title, sub, live) {
    el.replaceChildren();
    const head = document.createElement('div'); head.className = 'ar-chart-head';
    if (title) { const h = document.createElement('div'); h.className = 'ar-chart-title'; h.textContent = title; head.appendChild(h); }
    if (sub) { const s = document.createElement('div'); s.className = 'ar-chart-sub'; s.textContent = sub; head.appendChild(s); }
    el.appendChild(head);
    const body = document.createElement('div'); body.className = 'ar-chart-body'; el.appendChild(body);
    const cap = document.createElement('figcaption'); el.appendChild(cap);
    if (live) { cap.innerHTML = '<span class="ar-live" title="Redrawn from the latest data each time the page loads">Live</span> '; }
    return { body, cap };
  }
  function problem(el, msg) {
    el.replaceChildren(); el.classList.add('ar-chart-problem');
    el.textContent = msg;
  }
  // Draws with the container's real width, and again whenever it changes.
  function sized(body, draw) {
    let last = 0;
    const go = () => { const w = Math.round(body.clientWidth); if (w && Math.abs(w - last) > 4) { last = w; body.replaceChildren(); draw(w); } };
    if (window.ResizeObserver) new ResizeObserver(go).observe(body);
    requestAnimationFrame(go);
  }
  const svgOf = (body, w, h, label) => d3.select(body).append('svg').attr('viewBox', `0 0 ${w} ${h}`).attr('width', w).attr('height', h)
    .attr('role', 'img').attr('aria-label', label || 'Chart');

  // Horizontal bars, one row per label, values written at the bar ends.
  function hbars(body, rows, o = {}) {
    sized(body, (w) => {
      const lw = Math.min(o.labelW || 120, w * 0.34), row = o.row || 30, h = rows.length * row + 6;
      const svg = svgOf(body, w, h, o.label);
      const max = o.max || d3.max(rows, (r) => d3.max(r.values.map(Math.abs))) || 1;
      const x = d3.scaleLinear().domain([0, max]).range([0, w - lw - 58]);
      const n = rows[0].values.length, bh = Math.min(16, (row - 10) / n);
      rows.forEach((r, i) => {
        const g = svg.append('g').attr('transform', `translate(0,${i * row + 4})`);
        g.append('text').attr('x', lw - 10).attr('y', row / 2).attr('dy', '0.35em').attr('text-anchor', 'end').attr('class', 'ar-ax-label' + (r.hi ? ' hi' : '')).text(r.label);
        r.values.forEach((v, j) => {
          const y = (row - n * bh - (n - 1) * 2) / 2 + j * (bh + 2);
          g.append('rect').attr('x', lw).attr('y', y).attr('height', bh).attr('rx', 2)
            .attr('width', Math.max(v ? 2 : 0, x(Math.abs(v)))).attr('fill', r.color || (n > 1 ? COLORS[j] : o.color || COLORS[0]));
          g.append('text').attr('x', lw + x(Math.abs(v)) + 6).attr('y', y + bh / 2).attr('dy', '0.35em').attr('class', 'ar-val').text(o.fmt ? o.fmt(v) : v);
        });
      });
    });
  }

  // ------------------------------------------------------------------ live charts
  const EMBEDS = {
    stat(el, args) {
      const [value, label, note] = args;
      el.classList.remove('ar-chart'); el.classList.add('ar-stat');
      el.innerHTML = `<div class="ar-stat-value">${inline(value || '')}</div><div class="ar-stat-label">${inline(label || '')}</div>${note ? `<figcaption>${inline(note)}</figcaption>` : ''}`;
    },

    async seeds(el) {
      const f = frame(el, 'Projected seed line', 'Share of simulated seasons ending on each line', true);
      const t = await load('team'); const sd = t.projection.seedDist;
      const keys = Object.keys(sd).filter((k) => k !== 'out' && sd[k] >= 0.005).sort((a, b) => a - b);
      const rows = keys.map((k) => ({ label: `${k} seed`, values: [sd[k]] }));
      if (sd.out >= 0.005) rows.push({ label: 'Missed field', values: [sd.out], color: '#8a919c' });
      const best = rows.reduce((a, b) => (b.values[0] > a.values[0] ? b : a)); best.hi = true;
      rows.forEach((r) => { if (!r.color) r.color = r.hi ? COLORS[0] : '#b9c1cb'; });
      hbars(f.body, rows, { fmt: pct, row: 26, labelW: 104, label: 'Seed line odds' });
      f.cap.append(`From ${t.model?.sims ? t.model.sims.toLocaleString() + ' ' : ''}simulated seasons and brackets.`);
    },

    async reach(el) {
      const f = frame(el, 'How far Nebraska goes', 'Chance to reach each round of the NCAA tournament', true);
      const t = await load('team'); const r = t.projection.reach;
      const rows = Object.entries(r).map(([k, v]) => ({ label: k, values: [v] }));
      hbars(f.body, rows, { fmt: pct, row: 26, max: 1, labelW: 110, label: 'Odds to reach each round' });
      f.cap.append('From the season and bracket simulations.');
    },

    async sites(el) {
      const f = frame(el, 'Where Nebraska plays first', 'First-weekend site odds', true);
      const b = await load('bracket');
      const rows = b.firstWeekend.sites.filter((s) => s[1] >= 0.005).map(([c, p], i) => ({ label: c, values: [p], color: i === 0 ? COLORS[0] : '#b9c1cb' }));
      hbars(f.body, rows, { fmt: pct, row: 26, labelW: 104, label: 'First-weekend site odds' });
      f.cap.append(`${b.firstWeekend.dates}. Final Four in ${b.finalFour.city}: ${pct(b.finalFour.p)}.`);
    },

    async wab(el) {
      const f = frame(el, 'Wins above bubble, through Selection Sunday', 'Banked so far, then the projected path with its middle 80% of outcomes', true);
      const w = await load('wab');
      let acc = 0;
      const played = w.played.map((g) => ({ d: new Date(g.date), v: (acc += g.wab), g }));
      const start = played.length ? played[played.length - 1].v : 0;
      // The same simulation as the WAB page, without picks: one shared strength draw per run.
      const N = 2000, fut = w.future, paths = fut.map(() => []);
      let seed = 7; const rnd = () => { seed |= 0; seed = (seed + 0x6d2b79f5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
      const gauss = () => Math.sqrt(-2 * Math.log(1 - rnd())) * Math.cos(2 * Math.PI * rnd());
      const Phi = (x) => 0.5 * (1 + Math.tanh(0.7978845608 * (x + 0.044715 * x * x * x)));
      for (let r = 0; r < N; r++) {
        const z = gauss() * w.ratingSE; let a = start;
        fut.forEach((g, i) => { a += rnd() < Phi((g.margin + z) / w.sigma) ? g.wabWin : g.wabLoss; paths[i].push(a); });
      }
      const q = (a, p) => { const s = a.slice().sort((x, y) => x - y); return s[Math.floor(p * (s.length - 1))]; };
      const proj = fut.map((g, i) => ({ d: new Date(g.date), lo: q(paths[i], 0.1), hi: q(paths[i], 0.9), m: d3.mean(paths[i]) }));
      const lines = Object.entries(w.map?.lines || {}).filter(([k]) => +k <= 6);
      sized(f.body, (W) => {
        const H = Math.max(220, Math.min(320, W * 0.55)), m = { t: 10, r: 58, b: 26, l: 30 };
        const svg = svgOf(f.body, W, H, 'Cumulative wins above bubble with projection');
        const all = [...played.map((p) => p.d), ...proj.map((p) => p.d)];
        const x = d3.scaleTime().domain(d3.extent(all)).range([m.l, W - m.r]);
        const ys = [0, ...played.map((p) => p.v), ...proj.map((p) => p.hi), ...proj.map((p) => p.lo), ...lines.map((l) => l[1])];
        const y = d3.scaleLinear().domain([Math.min(0, d3.min(ys)) - 0.5, d3.max(ys) + 0.5]).nice().range([H - m.b, m.t]);
        svg.append('g').attr('class', 'ar-grid').selectAll('line').data(y.ticks(5)).join('line').attr('x1', m.l).attr('x2', W - m.r).attr('y1', y).attr('y2', y);
        svg.append('g').selectAll('text').data(y.ticks(5)).join('text').attr('class', 'ar-tick').attr('x', m.l - 6).attr('y', y).attr('dy', '0.35em').attr('text-anchor', 'end').text((v) => (v > 0 ? '+' : '') + v);
        svg.append('g').selectAll('text').data(x.ticks(d3.timeMonth.every(1))).join('text').attr('class', 'ar-tick').attr('x', x).attr('y', H - 6).attr('text-anchor', 'middle').text(d3.timeFormat('%b'));
        lines.forEach(([k, v]) => {
          svg.append('line').attr('class', 'ar-seedline' + (+k <= 4 ? ' top' : '')).attr('x1', m.l).attr('x2', W - m.r).attr('y1', y(v)).attr('y2', y(v));
          svg.append('text').attr('class', 'ar-seedlabel' + (+k <= 4 ? ' top' : '')).attr('x', W - m.r + 6).attr('y', y(v)).attr('dy', '0.35em').text(`${k} seed`);
        });
        const link = played.length ? [{ d: played[played.length - 1].d, lo: start, hi: start, m: start }] : [];
        const band = [...link, ...proj];
        svg.append('path').attr('class', 'ar-band').attr('d', d3.area().x((p) => x(p.d)).y0((p) => y(p.lo)).y1((p) => y(p.hi)).curve(d3.curveMonotoneX)(band));
        svg.append('path').attr('class', 'ar-proj').attr('d', d3.line().x((p) => x(p.d)).y((p) => y(p.m)).curve(d3.curveMonotoneX)(band));
        svg.append('path').attr('class', 'ar-line').attr('d', d3.line().x((p) => x(p.d)).y((p) => y(p.v))([{ d: played.length ? played[0].d : x.domain()[0], v: 0 }, ...played]));
        svg.append('g').selectAll('circle').data(played).join('circle').attr('cx', (p) => x(p.d)).attr('cy', (p) => y(p.v)).attr('r', 2.6).attr('class', (p) => (p.g.won ? 'ar-dot' : 'ar-dot loss'));
        const end = proj[proj.length - 1];
        if (end) svg.append('text').attr('class', 'ar-endlabel').attr('x', x(end.d)).attr('y', y(end.m) - 10).attr('text-anchor', 'end').text((end.m > 0 ? '+' : '') + end.m.toFixed(1));
      });
      f.cap.append(`Banked: ${w.banked > 0 ? '+' : ''}${w.banked.toFixed(2)} (#${w.wabRank}). Dashed lines mark the final total each seed line usually takes. `);
      const a = document.createElement('a'); a.href = 'wab.html'; a.textContent = 'Pick the rest of the season'; f.cap.appendChild(a);
    },

    async shots(el, args) {
      const who = (args[0] || '').trim();
      const d = await load('shots');
      let rows = d.rows.filter((r) => r.Side === 'Nebraska');
      let name = 'Nebraska';
      if (who && !/^nebraska$/i.test(who)) {
        const names = [...new Set(rows.map((r) => r.Shooter))];
        const hit = names.find((n) => n.toLowerCase() === who.toLowerCase()) || names.find((n) => n.toLowerCase().includes(who.toLowerCase()));
        if (!hit) throw new Error(`No Nebraska shots found for "${who}".`);
        rows = rows.filter((r) => r.Shooter === hit); name = hit;
      }
      const made = rows.filter((r) => r.Made).length, pts = d3.sum(rows, (r) => r.Pts);
      const f = frame(el, `${name}: every shot`, `${made} of ${rows.length} made, ${(pts / rows.length).toFixed(2)} points per shot`, true);
      const R3 = 22.146, CX = 21.65, BASE = -5.25, TOPY = 32, H = TOPY - BASE, cornerY = Math.sqrt(R3 * R3 - CX * CX), a0 = Math.atan2(cornerY, CX);
      const arc = (r, b0, b1, cx = 25, cy = 0, n = 60) => d3.range(n + 1).map((i) => { const a = b0 + (b1 - b0) * i / n; return [cx + r * Math.cos(a), cy + r * Math.sin(a)]; });
      const line = d3.line().x((p) => p[0]).y((p) => TOPY - p[1]);
      const svg = d3.select(f.body).append('svg').attr('viewBox', `0 0 50 ${H}`).attr('class', 'ar-court').attr('role', 'img').attr('aria-label', `Shot chart for ${name}`);
      const g = svg.append('g').attr('fill', 'none').attr('stroke', '#c9cfd6').attr('stroke-width', 0.18);
      g.append('path').attr('d', line([[25 - CX, BASE], [25 - CX, cornerY], ...arc(R3, Math.PI - a0, a0), [25 + CX, cornerY], [25 + CX, BASE]]));
      g.append('rect').attr('x', 19).attr('y', TOPY - 13.75).attr('width', 12).attr('height', 13.75 - BASE);
      g.append('path').attr('d', line(arc(6, 0, Math.PI, 25, 13.75, 40)));
      g.append('path').attr('d', line(arc(4, 0, Math.PI, 25, 0, 32)));
      g.append('circle').attr('cx', 25).attr('cy', TOPY).attr('r', 0.75);
      g.append('line').attr('x1', 0).attr('x2', 50).attr('y1', TOPY - BASE).attr('y2', TOPY - BASE);
      const jit = (r, i, k) => { let h = 2166136261; const t = r.Game + i + k + r.X + r.Y; for (let c = 0; c < t.length; c++) { h ^= t.charCodeAt(c); h = Math.imul(h, 16777619); } return ((h >>> 0) / 4294967295 - 0.5); };
      const pts2 = rows.map((r, i) => ({ r, x: Math.max(0.4, Math.min(49.6, r.X + jit(r, i, 'x'))), y: Math.max(BASE + 0.3, Math.min(TOPY - 0.4, r.Y + jit(r, i, 'y'))) }));
      svg.append('g').selectAll('circle').data(pts2.filter((p) => !p.r.Made)).join('circle').attr('cx', (p) => p.x).attr('cy', (p) => TOPY - p.y).attr('r', 0.42).attr('class', 'ar-miss');
      svg.append('g').selectAll('circle').data(pts2.filter((p) => p.r.Made)).join('circle').attr('cx', (p) => p.x).attr('cy', (p) => TOPY - p.y).attr('r', 0.5).attr('class', 'ar-make');
      f.cap.append('Makes in scarlet, misses as grey rings. ');
      const a = document.createElement('a'); a.href = 'shots.html' + (name !== 'Nebraska' ? '#' + encodeURIComponent(JSON.stringify({ shooter: name })) : ''); a.textContent = 'Open the shot map'; f.cap.appendChild(a);
    },

    async winprob(el, args) {
      const key = (args[0] || '').trim().toLowerCase();
      const d = await load('winprob');
      const games = d.games;
      const g = !key ? games[games.length - 1]
        : games.find((x) => x.Game === key) || [...games].reverse().find((x) => x.Opp.toLowerCase() === key || x.Opponent.toLowerCase().includes(key));
      if (!g) throw new Error(`No game found for "${args[0]}".`);
      const f = frame(el, `Nebraska's win probability: ${g.Site === 'Away' ? 'at ' : g.Site === 'Neutral' ? 'vs. ' : ''}${g.Opponent}`, `${g.Result}, ${fmtDay(g.Date)}`, false);
      sized(f.body, (W) => {
        const H = Math.max(180, Math.min(260, W * 0.45)), m = { t: 10, r: 12, b: 24, l: 36 };
        const svg = svgOf(f.body, W, H, `Win probability chart, ${g.Opponent}`);
        const x = d3.scaleLinear().domain([0, g.length]).range([m.l, W - m.r]);
        const y = d3.scaleLinear().domain([0, 1]).range([H - m.b, m.t]);
        [0, 0.5, 1].forEach((v) => {
          svg.append('line').attr('class', v === 0.5 ? 'ar-mid' : 'ar-grid-l').attr('x1', m.l).attr('x2', W - m.r).attr('y1', y(v)).attr('y2', y(v));
          svg.append('text').attr('class', 'ar-tick').attr('x', m.l - 6).attr('y', y(v)).attr('dy', '0.35em').attr('text-anchor', 'end').text(pct(v));
        });
        const half = g.length / (g.periods || 2);
        d3.range(1, g.periods || 2).forEach((p) => svg.append('line').attr('class', 'ar-grid-l').attr('x1', x(p * half)).attr('x2', x(p * half)).attr('y1', m.t).attr('y2', H - m.b));
        ['Tip', 'Half', 'End'].forEach((t, i) => svg.append('text').attr('class', 'ar-tick').attr('x', x(i * g.length / 2)).attr('y', H - 6).attr('text-anchor', i === 0 ? 'start' : i === 2 ? 'end' : 'middle').text(t));
        svg.append('path').attr('class', 'ar-area').attr('d', d3.area().x((p) => x(p[0])).y0(y(0.5)).y1((p) => y(p[1])).curve(d3.curveStepAfter)(g.series));
        svg.append('path').attr('class', 'ar-line').attr('d', d3.line().x((p) => x(p[0])).y((p) => y(p[1])).curve(d3.curveStepAfter)(g.series));
      });
      const a = document.createElement('a'); a.href = 'winprob.html#' + encodeURIComponent(JSON.stringify({ game: g.Game })); a.textContent = 'See who moved it'; f.cap.appendChild(a);
    },
  };

  function embed(el, text) {
    const [name, ...rest] = text.split(/\s+/);
    const fn = EMBEDS[name.toLowerCase()];
    if (!fn) { problem(el, `Unknown chart "${name}". Try wab, seeds, reach, sites, shots or winprob.`); return; }
    const args = rest.join(' ').split('|').map((s) => s.trim()).filter((s, i) => s || i === 0);
    if (name.toLowerCase() !== 'stat') { el.innerHTML = '<div class="ar-chart-loading">Loading chart…</div>'; }
    Promise.resolve(fn(el, args)).catch((e) => problem(el, String(e.message || e)));
  }

  // ------------------------------------------------------------------ charts from your own numbers
  const RESERVED = new Set(['type', 'title', 'subtitle', 'labels', 'unit', 'source', 'note', 'highlight', 'max', 'min', 'decimals']);
  function customChart(el, body) {
    const o = {}, series = [];
    let typed = 0;   // the most decimals typed in any number, so 1.31 and 0.88 both show two
    body.split('\n').forEach((l) => {
      const i = l.indexOf(':'); if (i < 0 || /^\s*#/.test(l)) return;
      const k = l.slice(0, i).trim(), v = l.slice(i + 1).trim();
      if (!k) return;
      if (RESERVED.has(k.toLowerCase())) o[k.toLowerCase()] = v;
      else {
        const parts = v.split(',').map((x) => x.replace(/[^\d.+-]/g, ''));
        parts.forEach((x) => { const d = (x.split('.')[1] || '').length; typed = Math.max(typed, d); });
        series.push({ name: k, values: parts.map(parseFloat) });
      }
    });
    const labels = (o.labels || '').split(',').map((s) => s.trim()).filter(Boolean);
    if (!series.length) throw new Error('This chart has no numbers yet. Add a line like "Nebraska: 12, 18, 9".');
    const n = labels.length || series[0].values.length;
    series.forEach((s) => { s.values = s.values.slice(0, n); while (s.values.length < n) s.values.push(NaN); });
    const unit = o.unit || '', dec = o.decimals != null ? +o.decimals : null;
    const fmt = (v) => {
      if (!isFinite(v)) return '';
      const d = dec != null ? dec : typed;
      return (unit === '+' && v > 0 ? '+' : '') + v.toFixed(d) + (unit && unit !== '+' ? (unit === '%' ? '%' : ' ' + unit) : '');
    };
    const type = (o.type || 'bar').toLowerCase();
    const f = frame(el, o.title || '', o.subtitle || '', false);
    if (o.source || o.note) f.cap.textContent = [o.note, o.source && `Source: ${o.source}`].filter(Boolean).join(' ');
    const hi = (o.highlight || '').toLowerCase();
    const L = labels.length ? labels : d3.range(n).map((i) => String(i + 1));

    if (type === 'line') {
      sized(f.body, (W) => {
        const H = Math.max(200, Math.min(300, W * 0.5));
        const lastW = Math.min(110, d3.max(series, (s) => s.name.length) * 7 + 12);
        const m = { t: 12, r: series.length > 1 ? lastW : 24, b: 26, l: 40 };
        const svg = svgOf(f.body, W, H, o.title);
        const all = series.flatMap((s) => s.values).filter(isFinite);
        // Lines don't need a zero baseline; pad the range so small changes stay visible.
        const lo = d3.min(all), hi2 = d3.max(all), pad = (hi2 - lo || Math.abs(hi2) || 1) * 0.15;
        const y = d3.scaleLinear().domain([o.min != null ? +o.min : lo - pad, o.max != null ? +o.max : hi2 + pad]).nice().range([H - m.b, m.t]);
        const x = d3.scalePoint().domain(L).range([m.l + 6, W - m.r]);
        svg.append('g').attr('class', 'ar-grid').selectAll('line').data(y.ticks(5)).join('line').attr('x1', m.l).attr('x2', W - m.r).attr('y1', y).attr('y2', y);
        svg.append('g').selectAll('text').data(y.ticks(5)).join('text').attr('class', 'ar-tick').attr('x', m.l - 6).attr('y', y).attr('dy', '0.35em').attr('text-anchor', 'end').text((v) => fmt(v));
        const every = Math.ceil(L.length / Math.max(2, Math.floor((W - m.l - m.r) / 54)));
        svg.append('g').selectAll('text').data(L.filter((_, i) => i % every === 0)).join('text').attr('class', 'ar-tick').attr('x', x).attr('y', H - 6).attr('text-anchor', 'middle').text((d) => d);
        series.forEach((s, j) => {
          const c = COLORS[j % COLORS.length], pts = s.values.map((v, i) => [L[i], v]).filter((p) => isFinite(p[1]));
          svg.append('path').attr('fill', 'none').attr('stroke', c).attr('stroke-width', j === 0 ? 2.6 : 2).attr('d', d3.line().x((p) => x(p[0])).y((p) => y(p[1]))(pts));
          svg.append('g').selectAll('circle').data(pts).join('circle').attr('cx', (p) => x(p[0])).attr('cy', (p) => y(p[1])).attr('r', pts.length > 20 ? 0 : 3).attr('fill', c);
          const lp = pts[pts.length - 1];
          if (lp && series.length > 1) svg.append('text').attr('class', 'ar-serieslabel').attr('x', x(lp[0]) + 8).attr('y', y(lp[1])).attr('dy', '0.35em').attr('fill', c).text(s.name);
        });
      });
    } else if (type === 'column') {
      sized(f.body, (W) => {
        const H = Math.max(200, Math.min(280, W * 0.5)), m = { t: 18, r: 8, b: 28, l: 8 };
        const svg = svgOf(f.body, W, H, o.title);
        const all = series.flatMap((s) => s.values).filter(isFinite);
        const y = d3.scaleLinear().domain([Math.min(0, d3.min(all)), o.max != null ? +o.max : d3.max(all)]).nice().range([H - m.b, m.t]);
        const x = d3.scaleBand().domain(L).range([m.l, W - m.r]).paddingInner(0.25).paddingOuter(0.1);
        const xs = d3.scaleBand().domain(series.map((s) => s.name)).range([0, x.bandwidth()]).padding(0.08);
        svg.append('line').attr('class', 'ar-base').attr('x1', m.l).attr('x2', W - m.r).attr('y1', y(0)).attr('y2', y(0));
        series.forEach((s, j) => s.values.forEach((v, i) => {
          if (!isFinite(v)) return;
          const isHi = hi ? L[i].toLowerCase() === hi || s.name.toLowerCase() === hi : true;
          const c = series.length > 1 ? COLORS[j % COLORS.length] : isHi ? COLORS[0] : '#b9c1cb';
          svg.append('rect').attr('x', x(L[i]) + xs(s.name)).attr('width', xs.bandwidth()).attr('y', Math.min(y(v), y(0))).attr('height', Math.abs(y(v) - y(0))).attr('rx', 2).attr('fill', c);
          if (xs.bandwidth() > 22) svg.append('text').attr('class', 'ar-val').attr('x', x(L[i]) + xs(s.name) + xs.bandwidth() / 2).attr('y', v >= 0 ? y(v) - 5 : y(v) + 12).attr('text-anchor', 'middle').text(fmt(v));
        }));
        svg.append('g').selectAll('text').data(L).join('text').attr('class', 'ar-tick').attr('x', (d) => x(d) + x.bandwidth() / 2).attr('y', H - 8).attr('text-anchor', 'middle').text((d) => d);
      });
    } else {
      const rows = L.map((lab, i) => ({ label: lab, values: series.map((s) => s.values[i] || 0), hi: hi && lab.toLowerCase() === hi }));
      if (series.length === 1 && hi) rows.forEach((r) => { r.color = r.hi ? COLORS[0] : '#b9c1cb'; });
      hbars(f.body, rows, { fmt, labelW: 140, max: o.max != null ? +o.max : null, label: o.title });
    }
    if (series.length > 1) {
      const lg = document.createElement('div'); lg.className = 'ar-legend';
      lg.innerHTML = series.map((s, j) => `<span><i style="background:${COLORS[j % COLORS.length]}"></i>${esc(s.name)}</span>`).join('');
      f.body.before(lg);
    }
  }

  const words = (md) => String(md || '').replace(/```[\s\S]*?```/g, ' ').replace(/\[\[[^\]]*\]\]/g, ' ').split(/\s+/).filter((w) => /\w/.test(w)).length;
  window.Article = { render, parse, inline, minutes: (md) => Math.max(1, Math.round(words(md) / 230)), words };
})();
