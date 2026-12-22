/* The rest of Nebraska's season under picked results, shared by the WAB page and the Team page.
   Each run draws one value for how good Nebraska really is (so good and bad stretches cluster, as in real
   seasons), plays every game that isn't picked, and turns the final wins above bubble into tournament odds
   with the full simulator's table (data/wab.json). Picks live in the page link as a string of W, L and dots. */
window.Season = (() => {
  const phi = (x) => { const t = 1 / (1 + 0.2316419 * Math.abs(x)); const dd = 0.3989423 * Math.exp(-x * x / 2); const p = dd * t * (0.3193815 + t * (-0.3565638 + t * (1.781478 + t * (-1.821256 + t * 1.330274)))); return x > 0 ? 1 - p : p; };
  const parse = (d, s) => (d ? d.future.map((_, i) => (s && (s[i] === 'W' || s[i] === 'L') ? s[i] : null)) : []);
  const encode = (picks) => picks.map((x) => x || '.').join('').replace(/\.+$/, '');
  const KEYS = ['seed1_4', 'home', 's16', 'e8', 'f4', 'champ', 'bid'];

  function sim(d, picks, runs = 6000) {
    let seed = 20261221;
    const rnd = () => { seed |= 0; seed = (seed + 0x6D2B79F5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
    const gauss = () => { const u = Math.max(rnd(), 1e-12), v = rnd(); return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v); };
    const n = d.future.length;
    const paths = Array.from({ length: n }, () => new Float64Array(runs));
    const finals = new Float64Array(runs);
    const wins = new Float64Array(n);          // how often each game is won, for projected records
    for (let r = 0; r < runs; r++) {
      const z = gauss() * d.ratingSE;
      let w = d.banked;
      for (let j = 0; j < n; j++) {
        const g = d.future[j];
        const won = picks[j] ? picks[j] === 'W' : rnd() < phi((g.margin + z) / d.sigma);
        if (won) wins[j] += 1 / runs;
        w += won ? g.wabWin : g.wabLoss;
        paths[j][r] = w;
      }
      finals[r] = w;
    }
    const q = (arr, p) => { const s = Float64Array.from(arr).sort(); return s[Math.min(s.length - 1, Math.floor(p * s.length))]; };
    const mean = (a) => a.reduce((x, y) => x + y, 0) / a.length;
    const bands = paths.map((a) => ({ p10: q(a, 0.1), p25: q(a, 0.25), p50: mean(a), p75: q(a, 0.75), p90: q(a, 0.9) }));
    const tab = d.map.table, step = d.map.step, lo = tab[0].wab;
    const acc = { seeds: {} }; KEYS.forEach((k) => { acc[k] = 0; });
    for (let r = 0; r < runs; r++) {
      const row = tab[Math.max(0, Math.min(tab.length - 1, Math.round((finals[r] - lo) / step)))];
      Object.entries(row.seeds).forEach(([l, v]) => { acc.seeds[l] = (acc.seeds[l] || 0) + v / runs; });
      KEYS.forEach((k) => { acc[k] += (row[k] || 0) / runs; });
    }
    acc.seeds.out = Math.max(0, 1 - acc.bid);
    return { bands, final: { p10: q(finals, 0.1), p50: mean(finals), p90: q(finals, 0.9) }, proj: acc, wins };
  }

  // Projected final quadrant records: current record, plus each remaining game's chance of a win.
  function quads(d, current, res) {
    const out = {};
    [1, 2, 3, 4].forEach((k) => { const c = current[k] || [0, 0]; out[k] = [c[0], c[1]]; });
    d.future.forEach((g, j) => { const k = g.quad || 4; out[k][0] += res.wins[j]; out[k][1] += 1 - res.wins[j]; });
    return out;
  }

  const cache = {};
  function run(d, picks) {
    const key = picks.map((x) => x || '.').join('');
    if (!(key in cache)) cache[key] = sim(d, picks);
    return cache[key];
  }
  return { phi, parse, encode, sim, run, quads, base: (d) => run(d, d.future.map(() => null)) };
})();
