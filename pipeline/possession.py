"""The possession model: the site's team rating.

Built and tested in December 2026 (tuned on 2024-25, judged on 2025-26 and 2026-27 against betting lines).
For each team it estimates offense, defense and pace per possession, with each team's points split into
  xp  expected points from where its shots came from (rim, short 2, long 2, corner 3, above-the-break 3, free-throw trips)
  f2  two-point shot-making beyond expected      f3  three-point shot-making beyond expected
  ft  free-throw shooting beyond expected
Each piece has its own offense and defense ratings with its own shrinkage: opponents' free-throw shooting is
treated as nearly pure luck, three-point defense as mostly luck, rim protection and shot quality as real.
That rating is blended 60/40 with a plain margin rating, then calibrated (mismatches stretch, home edge trimmed),
and a game's prediction shifts when a team's current lineup differs from the one its rating was built on.
"""
import collections, datetime as dt, json, math, os, re, time, urllib.request
import concurrent.futures as cf
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = {"lam": {"xp": (1.5, 0.375), "f2": (3.0, 1.25), "f3": (10.0, 20.0), "ft": (2.5, 200.0), "pace": (3.0, 3.0)},
       "keep": {"xp": 0.85, "f2": 0.75, "f3": 0.5, "ft": 0.5, "pace": 0.8},
       "pre_games": 3.0, "pre_days": 90, "garbage": 0.25}
COMPS = ["xp", "f2", "f3", "ft"]
ZONES = ["rim", "s2", "l2", "c3", "a3"]
ZPTS = np.array([2, 2, 2, 3, 3], float)
BLEND = 0.6                      # share of the component rating; the rest is the margin rating
CALIB = (1.0129, 0.0456, -0.504)  # prediction = a*e + b*e^3/400 + c*(home game)
AVAIL = 1.1495                   # points per unit of lineup change
SPREAD = 11.3                    # spread of results around a prediction (win probabilities)
MARGIN_CAP, MARGIN_HOME, MARGIN_LAM = 40.0, 3.0, 1.5
PRE_KEEP, PRE_GAMES, PRE_DAYS, NEW_TEAM = 0.7, 6.0, 90, -5.0


# ---------------------------------------------------------------- game summaries
def _clock(period, disp):
    try:
        m, s = disp.split(":"); left = int(m) * 60 + float(s)
    except Exception:
        left = 0
    return (period - 1) * 1200 + (1200 - left) if period <= 2 else 2400 + (period - 3) * 300 + (300 - left)


def _zone(pl):
    txt = pl.get("text", "").lower(); typ = pl["type"]["text"]
    if pl.get("pointsAttempted") == 1 or "free throw" in txt:
        return None
    three = pl.get("pointsAttempted") == 3 or "three point" in txt
    c = pl.get("coordinate") or {}
    x, y = c.get("x"), c.get("y"); dist = None
    if x is not None and y is not None and -10 < x < 60 and -10 < y < 100:
        dist = math.hypot(x - 25, y)
    m = re.search(r"(\d+)-foot", txt)
    if m:
        dist = float(m.group(1))
    if three:
        return "c3" if (dist is not None and y is not None and -10 < y < 9 and dist < 23.5) else "a3"
    if typ in ("LayUpShot", "DunkShot", "TipShot") or (dist is not None and dist <= 5):
        return "rim"
    return "l2" if dist is not None and dist >= 15 else "s2"


def compact(api, g):
    """One game's summary, cut down to what the model uses."""
    d = None
    for k in range(3):
        try:
            d = json.load(urllib.request.urlopen(f"{api}/summary?event={g['id']}", timeout=40)); break
        except Exception:
            time.sleep(1 + k)
    if not d:
        return None
    side = {c["homeAway"]: c for c in d.get("header", {}).get("competitions", [{}])[0].get("competitors", [])}
    if "home" not in side:
        return None
    H, A = side["home"]["team"]["id"], side["away"]["team"]["id"]
    rec = {"id": g["id"], "date": g["date"], "home": H, "away": A, "neutral": g["neutral"], "conf": g["conf"],
           "hs": g["hs"], "as": g["as"], "box": {}, "pl": {}, "zones": {H: {}, A: {}}, "tl": []}
    for t in (d.get("boxscore") or {}).get("teams", []):
        s = {x["name"]: x["displayValue"] for x in t.get("statistics", [])}
        try:
            fgm, fga = map(int, s["fieldGoalsMade-fieldGoalsAttempted"].split("-"))
            tpm, tpa = map(int, s["threePointFieldGoalsMade-threePointFieldGoalsAttempted"].split("-"))
            ftm, fta = map(int, s["freeThrowsMade-freeThrowsAttempted"].split("-"))
            rec["box"][t["team"]["id"]] = [fgm, fga, tpm, tpa, ftm, fta, int(s.get("offensiveRebounds", 0)), int(s.get("defensiveRebounds", 0)),
                                           int(s.get("totalTurnovers", s.get("turnovers", 0)) or 0)]
        except Exception:
            pass
    for t in (d.get("boxscore") or {}).get("players", []):
        st = t["statistics"][0]; names = st.get("names") or []
        rows = []
        for a in st.get("athletes", []):
            if "id" not in (a.get("athlete") or {}):
                continue
            v = dict(zip(names, a.get("stats", [])))
            def sp(x):
                try:
                    m_, a_ = x.split("-"); return int(m_), int(a_)
                except Exception:
                    return 0, 0
            num = lambda k: int(v[k]) if str(v.get(k)).lstrip("-").isdigit() else 0
            if num("MIN") <= 0:
                continue
            fg, tp, ft = sp(v.get("FG", "0-0")), sp(v.get("3PT", "0-0")), sp(v.get("FT", "0-0"))
            gs = (num("PTS") + 0.4 * fg[0] - 0.7 * fg[1] - 0.4 * (ft[1] - ft[0]) + 0.7 * num("OREB") + 0.3 * num("DREB")
                  + num("STL") + 0.7 * num("AST") + 0.7 * num("BLK") - 0.4 * num("PF") - num("TO"))
            rows.append([a["athlete"]["id"], num("MIN"), round(gs, 1)])
        rec["pl"][t["team"]["id"]] = rows
    last = (0, 0)
    for p in d.get("plays") or []:
        tid = (p.get("team") or {}).get("id")
        if p.get("shootingPlay") and tid in rec["zones"]:
            z = _zone(p)
            if z:
                c = rec["zones"][tid].setdefault(z, [0, 0]); c[1] += 1; c[0] += 1 if p.get("scoringPlay") else 0
        if p.get("scoringPlay"):
            sc = (p.get("homeScore", 0), p.get("awayScore", 0))
            if sc != last:
                rec["tl"].append([int(_clock(p["period"]["number"], p["clock"]["displayValue"])), sc[0], sc[1]]); last = sc
    return rec


def season_records(api, finals, teams, label, refresh_days=2):
    """Compact summaries for every final game, cached in pipeline/cache/games_<label>.jsonl. Only new games
    (and games from the last couple of days, in case ESPN corrects a box score) are downloaded."""
    path = os.path.join(HERE, "cache", f"games_{label}.jsonl")
    have = {}
    if os.path.exists(path):
        for line in open(path):
            r = json.loads(line); have[r["id"]] = r
    recent = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=refresh_days)).isoformat()[:16]
    todo = [g for g in finals if (g["home"] in teams or g["away"] in teams) and (g["id"] not in have or g["date"] >= recent)]
    if todo:
        with cf.ThreadPoolExecutor(12) as ex:
            for r in ex.map(lambda g: compact(api, g), todo):
                if r:
                    have[r["id"]] = r
        with open(path, "w") as f:
            for r in have.values():
                f.write(json.dumps(r, separators=(",", ":")) + "\n")
        print(f"possession model: {len(todo)} game summaries downloaded, {len(have)} cached")
    want = {g["id"] for g in finals}
    return [r for r in have.values() if r["id"] in want]


# ---------------------------------------------------------------- arrays
class Index:
    def __init__(self, teams, nondi):
        self.ids = sorted(teams) + [nondi]
        self.ix = {t: i for i, t in enumerate(self.ids)}
        self.nt = len(self.ids); self.nd = self.nt - 1
        self.teams = teams

    def __call__(self, t):
        return self.ix.get(t, self.nd)


def arrays(records, I):
    R = sorted([r for r in records if len(r["box"]) == 2 and r["hs"] + r["as"] > 0], key=lambda r: (r["date"], r["id"]))
    n = len(R)
    S = {"n": n, "date": np.array([r["date"][:10] for r in R]), "h": np.array([I(r["home"]) for r in R], int),
         "a": np.array([I(r["away"]) for r in R], int), "hid": [r["home"] for r in R], "aid": [r["away"] for r in R],
         "neutral": np.array([bool(r["neutral"]) for r in R]), "conf": np.array([bool(r["conf"]) for r in R]),
         "hs": np.array([r["hs"] for r in R], float), "as": np.array([r["as"] for r in R], float),
         "tl": [np.array(r["tl"], float).reshape(-1, 3) for r in R], "pl": [r["pl"] for r in R]}
    if n:
        d0 = dt.date.fromisoformat(S["date"][0])
        S["day"] = np.array([(dt.date.fromisoformat(x) - d0).days for x in S["date"]])
    else:
        S["day"] = np.zeros(0, int)
    B = np.zeros((n, 2, 9)); Z = np.zeros((n, 2, 5, 2))
    for i, r in enumerate(R):
        for s, tid in enumerate((r["home"], r["away"])):
            B[i, s] = r["box"].get(tid, [0] * 9)[:9]
            for k, z in enumerate(ZONES):
                v = (r["zones"].get(tid) or {}).get(z)
                if v:
                    Z[i, s, k] = v
    S["B"], S["Z"] = B, Z
    fgm, fga, tpm, tpa, ftm, fta, orb, drb, to = [B[:, :, k] for k in range(9)]
    S["poss"] = (fga - orb + to + 0.44 * fta).mean(1) if n else np.zeros(0)
    S["zok"] = (np.abs(Z[:, :, :, 1].sum(2) - fga) <= 0.15 * fga + 2).all(1) if n else np.zeros(0, bool)
    return S


def league_rates(S):
    B, Z, ok = S["B"], S["Z"], S["zok"]
    za = Z[ok][:, :, :, 1].sum((0, 1)); zm = Z[ok][:, :, :, 0].sum((0, 1))
    zr = np.where(za > 50, zm / np.maximum(za, 1), np.array([0.58, 0.41, 0.37, 0.36, 0.34]))
    fgm, fga, tpm, tpa, ftm, fta = [B[:, :, k] for k in range(6)]
    return [zr.tolist(), float((fgm - tpm).sum() / max(1, (fga - tpa).sum())), float(tpm.sum() / max(1, tpa.sum())), float(ftm.sum() / max(1, fta.sum()))]


def components(S, rates):
    zr, r2, r3, rft = np.array(rates[0]), rates[1], rates[2], rates[3]
    B, Z = S["B"], S["Z"]
    fgm, fga, tpm, tpa, ftm, fta = [B[:, :, k] for k in range(6)]
    z2, z3 = Z[:, :, :3, 1].sum(2), Z[:, :, 3:, 1].sum(2)
    x2z = (Z[:, :, :3, 1] * zr[:3] * 2).sum(2) * np.where(z2 > 0, (fga - tpa) / np.maximum(1, z2), 1)
    x3z = (Z[:, :, 3:, 1] * zr[3:] * 3).sum(2) * np.where(z3 > 0, tpa / np.maximum(1, z3), 1)
    ok = S["zok"][:, None]
    x2 = np.where(ok, x2z, (fga - tpa) * r2 * 2); x3 = np.where(ok, x3z, tpa * r3 * 3); xft = fta * rft
    p = np.maximum(S["poss"][:, None], 1) / 100.0
    return {"xp": (x2 + x3 + xft) / p, "f2": ((fgm - tpm) * 2 - x2) / p, "f3": (tpm * 3 - x3) / p,
            "ft": (ftm - xft) / p, "pace": np.repeat(S["poss"][:, None], 2, 1)}


def garbage_weight(S, g):
    w = np.ones(S["n"])
    for i, tl in enumerate(S["tl"]):
        if len(tl) < 5:
            continue
        lead = np.abs(tl[:, 1] - tl[:, 2]); left = np.maximum(0, 2400 - tl[:, 0]) / 60
        dec = np.where((lead >= 10 + 1.2 * left) & (left < 20))[0]
        if len(dec):
            w[i] = 1 - g * max(0.0, (2400 - tl[dec[0], 0]) / 2400)
    return w


def solve_od(S, I, y, w, prior_o, prior_d, lam_o, lam_d):
    """y[i, s] for side s (0 home offense, 1 away offense): mu + o[offense] - d[defense] + hv*(+1 home, -1 away)."""
    NT = I.nt
    off = np.concatenate([S["h"], S["a"]]); dfn = np.concatenate([S["a"], S["h"]])
    yy = np.concatenate([y[:, 0], y[:, 1]]); ww = np.concatenate([w, w])
    hs = np.where(S["neutral"], 0.0, 1.0); hh = np.concatenate([hs, -hs])
    P = 2 * NT + 2; N = np.zeros((P, P)); b = np.zeros(P)
    cols = [off, NT + dfn, np.full(len(yy), 2 * NT), np.full(len(yy), 2 * NT + 1)]
    vals = [np.ones(len(yy)), -np.ones(len(yy)), np.ones(len(yy)), hh]
    for ci, vi in zip(cols, vals):
        np.add.at(b, ci, ww * vi * yy)
        for cj, vj in zip(cols, vals):
            np.add.at(N, (ci, cj), ww * vi * vj)
    N[np.arange(NT), np.arange(NT)] += lam_o; b[:NT] += lam_o * prior_o
    N[NT + np.arange(NT), NT + np.arange(NT)] += lam_d; b[NT:2 * NT] += lam_d * prior_d
    N[2 * NT + 1, 2 * NT + 1] += 1e-3; N[2 * NT, 2 * NT] += 1e-6
    sol = np.linalg.solve(N, b)
    return sol[:NT], sol[NT:2 * NT], float(sol[2 * NT]), float(sol[2 * NT + 1])


def fit_components(S, I, rates, priors, pre_w):
    C = components(S, rates); w = garbage_weight(S, CFG["garbage"])
    out = {}
    for k in COMPS + ["pace"]:
        lo, ld = CFG["lam"][k]
        po, pd_ = priors[k] if priors else (np.zeros(I.nt), np.zeros(I.nt))
        out[k] = solve_od(S, I, C[k], w, po, pd_, lo + pre_w, ld + pre_w)
    return out


def fit_margin(S, I, prior, lam):
    NT = I.nt; a, b = S["h"], S["a"]
    m = np.clip(S["hs"] - S["as"], -MARGIN_CAP, MARGIN_CAP); hc = np.where(S["neutral"], 0.0, 1.0)
    N = np.zeros((NT, NT)); bb = np.zeros(NT); W = np.ones(len(a))
    np.add.at(N, (a, a), W); np.add.at(N, (b, b), W); np.add.at(N, (a, b), -W); np.add.at(N, (b, a), -W)
    N[np.arange(NT), np.arange(NT)] += lam
    yy = m - MARGIN_HOME * hc
    np.add.at(bb, a, yy); np.add.at(bb, b, -yy); bb += lam * prior
    r = np.linalg.solve(N, bb)
    return r - r[:I.nd].mean()


def _conf_mean(I, v, seen):
    cm = np.zeros(I.nt); groups = collections.defaultdict(list)
    for t in I.teams:
        if seen[I(t)]:
            groups[I.teams[t].get("conf")].append(I(t))
    for ii in groups.values():
        cm[ii] = v[ii].mean()
    return cm


# ---------------------------------------------------------------- preseason priors
def build_priors(prev_records, I):
    """End-of-last-season values, regressed: each component toward its conference average by its own amount,
    and the margin rating 70% kept, the rest toward the conference average."""
    S = arrays(prev_records, I); rates = league_rates(S)
    seen = np.zeros(I.nt, bool); seen[S["h"]] = True; seen[S["a"]] = True
    f = fit_components(S, I, rates, None, 0.0)
    comp = {}
    for k, (o, d, mu, hv) in f.items():
        keep = CFG["keep"][k]
        comp[k] = [(keep * v + (1 - keep) * _conf_mean(I, v, seen)).tolist() for v in (o, d)]
    r = fit_margin(S, I, np.zeros(I.nt), MARGIN_LAM)
    p = np.where(seen, PRE_KEEP * r + (1 - PRE_KEEP) * _conf_mean(I, r, seen), NEW_TEAM); p[I.nd] = PRE_KEEP * r[I.nd]
    p[:I.nd] -= p[:I.nd].mean()
    return {"ids": I.ids, "rates": rates, "comp": comp, "margin": p.tolist(), "games": S["n"]}


def load_priors(I, path, build_from=None):
    if os.path.exists(path):
        P = json.load(open(path))
    else:
        P = build_from()
        json.dump(P, open(path, "w"))
    pos = {t: k for k, t in enumerate(P["ids"])}
    take = lambda v, default: np.array([v[pos[t]] if t in pos else default for t in I.ids])
    comp = {k: (take(o, 0.0), take(d, 0.0)) for k, (o, d) in P["comp"].items()}
    return {"rates": P["rates"], "comp": comp, "margin": take(P["margin"], NEW_TEAM)}


# ---------------------------------------------------------------- lineups
def lineup_shift(S, I):
    """Per team: the lineup in its latest game vs the games its rating was built on, weighted by each player's
    production per minute relative to the team (Game Score). Positive = stronger now."""
    logs = collections.defaultdict(list)
    for i in range(S["n"]):
        for tid in (S["hid"][i], S["aid"][i]):
            rows = S["pl"][i].get(tid)
            if rows:
                logs[tid].append({r[0]: (r[1], r[2]) for r in rows if r[1] > 0})
    out = {}
    for tid, L in logs.items():
        if len(L) < 3:
            continue
        mins = collections.Counter(); prod = collections.Counter(); played = collections.Counter()
        for g in L:
            for p, (mn, gs) in g.items():
                mins[p] += mn; prod[p] += gs; played[p] += 1
        tot = sum(mins.values())
        if tot <= 0:
            continue
        rate = sum(prod.values()) / tot
        q = {p: ((prod[p] + 150 * rate) / (mins[p] + 150) - rate) * 40 for p in mins}
        exp = {p: mins[p] / played[p] for p in L[-1]}
        te = sum(exp.values())
        if te <= 0:
            continue
        now = {p: v / te for p, v in exp.items()}
        out[tid] = AVAIL * sum((now.get(p, 0) - mins[p] / tot) * q[p] for p in mins)
    return out


# ---------------------------------------------------------------- the model
class PossessionModel:
    def __init__(self, records, teams, nondi, priors_path, prev_records_fn, today=None):
        self.I = I = Index(teams, nondi)
        pri = load_priors(I, priors_path, lambda: build_priors(prev_records_fn(), I))
        S = self.S = arrays(records, I)
        today = today or dt.datetime.now(dt.timezone.utc).date()
        days = (today - dt.date.fromisoformat(S["date"][0])).days if S["n"] else 0
        pre_c = CFG["pre_games"] * max(0.0, 1 - days / CFG["pre_days"])
        pre_m = PRE_GAMES * max(0.0, 1 - days / PRE_DAYS)
        rates = league_rates(S) if S["n"] > 500 else pri["rates"]
        self.f = f = fit_components(S, I, rates, pri["comp"], pre_c)
        self.rm = fit_margin(S, I, pri["margin"], MARGIN_LAM + pre_m)
        self.prior_games = pre_m + MARGIN_LAM
        # Team values per 100 possessions against an average opponent
        self.off = sum(f[k][2] + f[k][0] for k in COMPS)
        self.dfn = sum(f[k][2] - f[k][1] for k in COMPS)
        self.pace = f["pace"][2] + f["pace"][0] - f["pace"][1]
        self.avg_pace = f["pace"][2]
        self.shot_o = f["xp"][0]; self.shot_d = -f["xp"][1]
        self.make_o = f["f2"][0] + f["f3"][0] + f["ft"][0]
        comp_r = (self.off - self.dfn) * self.avg_pace / 100.0
        # Single number: points better than an average team on a neutral floor (linear part of the calibration)
        self.rating = CALIB[0] * (BLEND * comp_r + (1 - BLEND) * self.rm)
        self.rating -= self.rating[:I.nd].mean()
        # Home edge in points, as the prediction applies it
        comp_home = 2 * sum(f[k][3] for k in COMPS) * self.avg_pace / 100.0
        self.home = CALIB[0] * (BLEND * comp_home + (1 - BLEND) * MARGIN_HOME) + CALIB[2]
        self.lineup = lineup_shift(S, I)
        self.n_played = collections.Counter()
        for i in range(S["n"]):
            self.n_played[S["hid"][i]] += 1; self.n_played[S["aid"][i]] += 1

    def ratings(self):
        return {t: float(self.rating[i]) for t, i in self.I.ix.items()}

    def predict(self, home_id, away_id, neutral, lineups=True):
        """Expected margin for the home (or first-listed) team."""
        f, I = self.f, self.I
        h, a = I(home_id), I(away_id); hs = 0.0 if neutral else 1.0
        ph = sum(f[k][2] + f[k][0][h] - f[k][1][a] + f[k][3] * hs for k in COMPS)
        pa = sum(f[k][2] + f[k][0][a] - f[k][1][h] - f[k][3] * hs for k in COMPS)
        p = f["pace"]
        poss = 0.5 * ((p[2] + p[0][h] - p[1][a] + p[3] * hs) + (p[2] + p[0][a] - p[1][h] - p[3] * hs))
        e = BLEND * poss * (ph - pa) / 100.0 + (1 - BLEND) * (self.rm[h] - self.rm[a] + MARGIN_HOME * hs)
        out = CALIB[0] * e + CALIB[1] * e ** 3 / 400 + CALIB[2] * hs
        if lineups:
            out += self.lineup.get(home_id, 0.0) - self.lineup.get(away_id, 0.0)
        return float(out), float(poss)

    @staticmethod
    def win_prob(margin):
        return 0.5 * (1 + math.erf(margin / (SPREAD * math.sqrt(2))))
