"""The roster model: the site's team rating (December 2026).

What it does, in order:
 1. Preseason. Learned from past seasons: how returning players, transfers and newcomers, with what each did last season
    and where, turn into team strength. The inputs are who has actually played in the season's first three weeks.
 2. Thirteen signals, each refit on every game so far, starting from that roster-based preseason: final margin, average
    lead, expected points from shot locations, two-point, three-point and free-throw shooting beyond expected, turnovers,
    offensive rebounds, shot value, assists, steals, blocks and three-point rate, for offense and defense separately.
 3. Weights on those signals plus home court, travel, altitude, conference games, last game's lineup and recent form,
    learned on 2019-20 to 2025-26.
Every team goes through the same steps. Betting lines are never an input.

Files: model.json (learned numbers), history/<year>.json.gz (each finished season's players and team values),
venues.json (coordinates of cities that have hosted games). A finished season's history file is built on first use.
"""
import collections, concurrent.futures as cf, datetime as dt, gzip, json, math, os
import numpy as np
import re, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PRIOR_GAMES = 8.0                 # how many games the roster-based preseason is worth, all season
MARGIN_CAP = 40.0
SIG = {"xp": (1.5, .375), "f2": (3, 1.25), "f3": (10, 20), "ft": (2.5, 200), "pace": (3, 3), "to": (4, 4), "orb": (4, 6),
       "xsh": (4, 6), "ast": (4, 4), "stl": (4, 4), "blk": (4, 4), "tpr": (3, 5)}
PER100 = ("xp", "f2", "f3", "ft", "to", "stl")
KEYS = ["xp", "f2", "f3", "ft", "MR", "LR", "to", "orb", "xsh", "ast", "stl", "blk", "tpr"]
NAMES = KEYS + ["home", "lineup", "travel", "neutral_near", "altitude", "conf_home", "form"]
COMPS = ["xp", "f2", "f3", "ft"]
FEAT = ["R1", "R2", "cm", "ap", "ret", "tr", "new", "retq", "trq", "trR", "newR", "retR", "lostq", "exp", "size", "old"]
SX = ["pts", "miss2", "miss3", "tpm", "missft", "fta", "orb", "drb", "ast", "to", "stl", "blk", "pf", "mpg"]
FEAT2 = SX + ["core", "allR", "ownR", "no_hist"]
FORM_HALF_LIFE, FORM_SHRINK = 30.0, 6.0
ROSTER_DAYS = 20                  # games before this day of the season (Nov 1 = 0) say who is on each team
ALT = {"laramie": 2.18, "flagstaff": 2.1, "colorado springs": 2.2, "usaf academy": 2.2, "air force academy": 2.2, "boulder": 1.65, "denver": 1.6,
       "fort collins": 1.52, "greeley": 1.43, "albuquerque": 1.62, "provo": 1.39, "logan": 1.38, "salt lake city": 1.29, "ogden": 1.3,
       "cedar city": 1.75, "bozeman": 1.46, "reno": 1.37, "pocatello": 1.36, "las cruces": 1.19, "el paso": 1.14, "lubbock": 0.99,
       "missoula": 0.98, "boise": 0.82, "nampa": 0.76, "orem": 1.45, "st. george": 0.86, "grand forks": 0.26}


ZONES = ["rim", "s2", "l2", "c3", "a3"]
GAME_NOISE = 10.2                 # spread of a single result around the true gap between two teams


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


class Index:
    def __init__(self, teams, nondi):
        self.ids = sorted(teams) + [nondi]
        self.ix = {t: i for i, t in enumerate(self.ids)}
        self.nt = len(self.ids); self.nd = self.nt - 1
        self.teams = teams

    def __call__(self, t):
        return self.ix.get(t, self.nd)


def compact(api, g):
    """One game's summary, cut down to what the model uses."""
    d = None
    for k in range(4):
        try:
            d = json.load(urllib.request.urlopen(f"{api}/summary?event={g['id']}", timeout=40)); break
        except Exception:
            time.sleep(1 + 2 * k)
    if not d:
        return None
    side = {c["homeAway"]: c for c in d.get("header", {}).get("competitions", [{}])[0].get("competitors", [])}
    if "home" not in side:
        return None
    H, A = side["home"]["team"]["id"], side["away"]["team"]["id"]
    vi = (d.get("gameInfo") or {}).get("venue") or {}
    rec = {"id": g["id"], "date": g["date"], "home": H, "away": A, "neutral": g["neutral"], "conf": g["conf"], "hs": g["hs"], "as": g["as"],
           "venue": [(vi.get("address") or {}).get("city"), (vi.get("address") or {}).get("state")],
           "box": {}, "pl": {}, "nm": {}, "zones": {H: {}, A: {}}, "tl": []}
    for t in (d.get("boxscore") or {}).get("teams", []):
        s = {x["name"]: x["displayValue"] for x in t.get("statistics", [])}
        try:
            fgm, fga = map(int, s["fieldGoalsMade-fieldGoalsAttempted"].split("-"))
            tpm, tpa = map(int, s["threePointFieldGoalsMade-threePointFieldGoalsAttempted"].split("-"))
            ftm, fta = map(int, s["freeThrowsMade-freeThrowsAttempted"].split("-"))
            i = lambda *k: next((int(s[x] or 0) for x in k if x in s), 0)
            rec["box"][t["team"]["id"]] = [fgm, fga, tpm, tpa, ftm, fta, i("offensiveRebounds"), i("defensiveRebounds"),
                                           i("totalTurnovers", "turnovers"), i("fouls"), i("assists"), i("steals"), i("blocks")]
        except Exception:
            pass
    for t in (d.get("boxscore") or {}).get("players", []):
        st = t["statistics"][0]; names = st.get("names") or st.get("labels") or []; rows = []
        for a in st.get("athletes", []):
            v = dict(zip(names, a.get("stats", [])))
            if "id" not in (a.get("athlete") or {}) or not v:
                continue
            def sp(x):
                try:
                    m_, a_ = x.split("-"); return int(m_), int(a_)
                except Exception:
                    return 0, 0
            num = lambda k: int(v[k]) if str(v.get(k)).lstrip("-").isdigit() else 0
            if num("MIN") <= 0:
                continue
            who = a["athlete"]; rec["nm"][who["id"]] = [who.get("displayName") or "", (who.get("position") or {}).get("abbreviation") or ""]
            fg, tp, ft = sp(v.get("FG", "0-0")), sp(v.get("3PT", "0-0")), sp(v.get("FT", "0-0"))
            rows.append([a["athlete"]["id"], num("MIN"), num("PTS"), fg[0], fg[1], tp[0], tp[1], ft[0], ft[1], num("OREB"), num("DREB"),
                         num("AST"), num("TO"), num("STL"), num("BLK"), num("PF"), 1 if a.get("starter") else 0])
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


def season_records(api, finals, teams, year, refresh_days=2):
    """Compact summaries for a season's finished games, cached in pipeline/cache. Only new games, and games from the
    last two days in case ESPN corrects a box score, are downloaded."""
    path = os.path.join(HERE, "cache", f"full_{year}.jsonl"); have = {}
    if os.path.exists(path):
        for line in open(path):
            r = json.loads(line); have[r["id"]] = r
    recent = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=refresh_days)).isoformat()[:16]
    want = [g for g in finals if g["home"] in teams or g["away"] in teams]
    todo = [g for g in want if g["id"] not in have or g["date"] >= recent or "nm" not in have[g["id"]]]
    if todo:
        with cf.ThreadPoolExecutor(12) as ex:
            for r in ex.map(lambda g: compact(api, g), todo):
                if r:
                    have[r["id"]] = r
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            for r in have.values():
                f.write(json.dumps(r, separators=(",", ":")) + "\n")
        print(f"roster model: {len(todo)} game summaries downloaded for {year}, {len(have)} cached")
    info = {g["id"]: g for g in want}
    out = []
    for i, g in info.items():
        if i in have:
            out.append({**have[i], "hconf": g.get("hconf"), "aconf": g.get("aconf"), "hrank": g.get("hrank") or 99, "arank": g.get("arank") or 99})
    return out


# ---------------------------------------------------------------- arrays and signals
def arrays(records, I, start_year):
    R = sorted([r for r in records if len(r["box"]) == 2 and r["hs"] + r["as"] > 0], key=lambda r: (r["date"], r["id"]))
    n = len(R); d0 = dt.date(start_year, 11, 1)
    day = lambda s: ((dt.datetime.fromisoformat(s.replace("Z", "+00:00")) - dt.timedelta(hours=9)).date() - d0).days
    S = {"n": n, "id": [r["id"] for r in R], "h": np.array([I(r["home"]) for r in R], int), "a": np.array([I(r["away"]) for r in R], int),
         "hid": [r["home"] for r in R], "aid": [r["away"] for r in R], "neutral": np.array([bool(r["neutral"]) for r in R], bool),
         "conf": np.array([bool(r["conf"]) for r in R], bool), "hs": np.array([r["hs"] for r in R], float), "as": np.array([r["as"] for r in R], float),
         "bday": np.array([day(r["date"]) for r in R], int), "pl": [r["pl"] for r in R], "venue": [r.get("venue") or [None, None] for r in R],
         "hap": np.array([r.get("hrank") or 99 for r in R], int), "aap": np.array([r.get("arank") or 99 for r in R], int)}
    S["di"] = (S["h"] != I.nd) & (S["a"] != I.nd)
    conf = {}
    for i, r in enumerate(R):
        for t, c in ((S["h"][i], r.get("hconf")), (S["a"][i], r.get("aconf"))):
            if c is not None:
                conf[int(t)] = c
    S["confof"] = conf
    B = np.zeros((n, 2, 13)); Z = np.zeros((n, 2, 5, 2)); lead = np.full(n, np.nan)
    for i, r in enumerate(R):
        for s, tid in enumerate((r["home"], r["away"])):
            v = r["box"].get(tid, [0] * 13); B[i, s, :len(v)] = v
            for k, z in enumerate(ZONES):
                q = (r["zones"].get(tid) or {}).get(z)
                if q:
                    Z[i, s, k] = q
        tl = np.array(r["tl"], float).reshape(-1, 3)
        if len(tl) >= 5:      # average lead over regulation
            t = np.minimum(tl[:, 0], 2400); tt = np.concatenate([[0], t, [2400]]); ll = np.concatenate([[0], tl[:, 1] - tl[:, 2]])
            lead[i] = float((np.diff(tt) * ll).sum() / 2400)
    S["B"], S["Z"] = B, Z
    fga, fta, orb, to = B[:, :, 1], B[:, :, 5], B[:, :, 6], B[:, :, 8]
    S["poss"] = (fga - orb + to + 0.44 * fta).mean(1) if n else np.zeros(0)
    S["zok"] = (np.abs(Z[:, :, :, 1].sum(2) - fga) <= 0.15 * fga + 2).all(1) if n else np.zeros(0, bool)
    S["m"] = S["hs"] - S["as"]; S["lead"] = np.where(np.isnan(lead), 0.55 * S["m"], lead)
    return S


def league_rates(S):
    B, Z, ok = S["B"], S["Z"], S["zok"]
    za = Z[ok][:, :, :, 1].sum((0, 1)); zm = Z[ok][:, :, :, 0].sum((0, 1))
    zr = np.where(za > 50, zm / np.maximum(za, 1), np.array([0.58, 0.41, 0.37, 0.36, 0.34]))
    fgm, fga, tpm, tpa, ftm, fta = [B[:, :, k] for k in range(6)]
    return [zr.tolist(), float((fgm - tpm).sum() / (fga - tpa).sum()), float(tpm.sum() / tpa.sum()), float(ftm.sum() / fta.sum())]


def signals(S, rates):
    """Each signal per game and side (0 home offense, 1 away offense). Defensive steals and blocks are charged to the offense."""
    zr, r2, r3, rft = np.array(rates[0]), rates[1], rates[2], rates[3]; B, Z = S["B"], S["Z"]
    fgm, fga, tpm, tpa, ftm, fta, orb, drb, to, pf, ast, stl, blk = [B[:, :, k] for k in range(13)]
    z2, z3 = Z[:, :, :3, 1].sum(2), Z[:, :, 3:, 1].sum(2); ok = S["zok"][:, None]
    x2 = np.where(ok, (Z[:, :, :3, 1] * zr[:3] * 2).sum(2) * np.where(z2 > 0, (fga - tpa) / np.maximum(1, z2), 1), (fga - tpa) * r2 * 2)
    x3 = np.where(ok, (Z[:, :, 3:, 1] * zr[3:] * 3).sum(2) * np.where(z3 > 0, tpa / np.maximum(1, z3), 1), tpa * r3 * 3); xft = fta * rft
    p0 = S["poss"][:, None] / 100.0; p = np.maximum(S["poss"][:, None], 1) / 100.0; fgx = np.maximum(fga, 1); odrb = drb[:, ::-1]
    p0 = np.where(p0 > 0, p0, 0.01)
    C = {"xp": (x2 + x3 + xft) / p0, "f2": ((fgm - tpm) * 2 - x2) / p0, "f3": (tpm * 3 - x3) / p0, "ft": (ftm - xft) / p0,
         "pace": np.repeat(S["poss"][:, None], 2, 1)}
    return {**C, "to": -to / p, "orb": 100 * orb / np.maximum(orb + odrb, 1), "xsh": 100 * (C["xp"] * p - fta * rft) / fgx, "tpr": 100 * tpa / fgx,
            "ast": 100 * ast / np.maximum(fgm, 1), "stl": -stl[:, ::-1] / p, "blk": -100 * blk[:, ::-1] / fgx}


# ---------------------------------------------------------------- solvers
class OD:
    """Offense/defense ridge for one signal: y = mu + o[offense] - d[defense] + hv * (+1 home, -1 away)."""
    def __init__(self, nt):
        self.nt = nt; self.P = 2 * nt + 2

    def pieces(self, S, idx):
        nt = self.nt; off = np.concatenate([S["h"][idx], S["a"][idx]]); dfn = np.concatenate([S["a"][idx], S["h"][idx]]); n = len(off)
        hs = np.where(S["neutral"][idx], 0.0, 1.0)
        return (np.stack([off, nt + dfn, np.full(n, 2 * nt), np.full(n, 2 * nt + 1)]), np.stack([np.ones(n), -np.ones(n), np.ones(n), np.concatenate([hs, -hs])]))

    def add(self, N, bs, S, idx, ys):
        cols, vals = self.pieces(S, idx)
        for i in range(4):
            for j in range(4):
                np.add.at(N, (cols[i], cols[j]), vals[i] * vals[j])
            for b, y in zip(bs, ys):
                np.add.at(b, cols[i], vals[i] * np.concatenate([y[idx, 0], y[idx, 1]]))

    def full(self, S, ys, lams):
        """End-of-season values for several signals at once (they share the same games)."""
        N = np.zeros((self.P, self.P)); bs = [np.zeros(self.P) for _ in ys]; self.add(N, bs, S, np.arange(S["n"]), ys); nt, out = self.nt, []
        for b, (lo, ld) in zip(bs, lams):
            A = N.copy(); d = np.arange(self.P); A[d[:nt], d[:nt]] += lo; A[d[nt:2 * nt], d[nt:2 * nt]] += ld; A[2 * nt + 1, 2 * nt + 1] += 1e-3; A[2 * nt, 2 * nt] += 1e-6
            s = np.linalg.solve(A, b); out.append((s[:nt], s[nt:2 * nt]))
        return out


def full_margin(S, I, y, lam, home=3.0):
    NT = I.nt; a, b = S["h"], S["a"]; hc = np.where(S["neutral"], 0.0, 1.0); N = np.zeros((NT, NT)); one = np.ones(len(a))
    np.add.at(N, (a, a), one); np.add.at(N, (b, b), one); np.add.at(N, (a, b), -one); np.add.at(N, (b, a), -one)
    N[np.arange(NT), np.arange(NT)] += lam; yy = y - home * hc
    r = np.linalg.solve(N, np.bincount(a, yy, NT) - np.bincount(b, yy, NT)); return r - r[:I.nd].mean()


def conf_mean(S, I, v, seen):
    cm = np.zeros(I.nt); g = {}
    for t, c in S["confof"].items():
        if t != I.nd and seen[t]:
            g.setdefault(c, []).append(t)
    for ii in g.values():
        cm[ii] = v[ii].mean()
    return cm


# ---------------------------------------------------------------- finished seasons
def player_table(S, I, hi=9999):
    P = collections.defaultdict(lambda: collections.defaultdict(lambda: np.zeros(17))); G = np.zeros(I.nt)
    for i in np.where(S["bday"] < hi)[0]:
        for t, ix in ((S["hid"][i], S["h"][i]), (S["aid"][i], S["a"][i])):
            rows = S["pl"][i].get(t)
            if not rows or ix == I.nd:
                continue
            G[ix] += 1
            for r in rows:
                if r[1] > 0:
                    v = P[r[0]][int(ix)]; v[:16] += r[1:]; v[16] += 1
    return P, G


def build_history(records, I, start_year, rates_before):
    """What later seasons need to know about a finished one."""
    S = arrays(records, I, start_year); Y = signals(S, rates_before or league_rates(S)); P, _ = player_table(S, I)
    ks = list(SIG); od = OD(I.nt).full(S, [Y[k] for k in ks], [(max(1, SIG[k][0] * .5), max(1, SIG[k][1] * .5)) for k in ks]); nd = I.nd
    seen = sorted({I.ids[t] for t in np.concatenate([S["h"], S["a"]]) if t != nd})
    r = lambda v: {I.ids[t]: round(float(v[t]), 5) for t in range(I.nt)}
    return {"year": start_year + 1, "games": S["n"], "seen": seen, "rates": league_rates(S), "RT": r(full_margin(S, I, np.clip(S["m"], -MARGIN_CAP, MARGIN_CAP), 1.0)),
            "LT": r(full_margin(S, I, S["lead"], 1.0, 1.7)), "mu": {k: float(np.nanmean(Y[k])) for k in ks},
            "sig": {k: [r(o - o[:nd].mean()), r(d - d[:nd].mean())] for k, (o, d) in zip(ks, od)},
            "players": {p: [[I.ids[t]] + [int(x) for x in v] for t, v in d.items()] for p, d in P.items()}}


def hist_path(year):
    return os.path.join(HERE, "history", f"{year}.json.gz")


def save_history(h):
    os.makedirs(os.path.join(HERE, "history"), exist_ok=True)
    with open(hist_path(h["year"]), "wb") as f:
        f.write(gzip.compress(json.dumps(h, separators=(",", ":")).encode(), mtime=0))


class History:
    def __init__(self, year, I):
        h = json.loads(gzip.decompress(open(hist_path(year), "rb").read())); self.year = year; self.rates, self.mu = h["rates"], h["mu"]
        take = lambda d, z=0.0: np.array([d.get(t, z) for t in I.ids]); self.seen = np.isin(np.array(I.ids), np.array(h["seen"]))
        self.RT, self.LT = take(h["RT"]), take(h["LT"]); self.sig = {k: (take(o), take(d)) for k, (o, d) in h["sig"].items()}
        self.P = {p: {I(r[0]): np.array(r[1:], float) for r in rows} for p, rows in h["players"].items()}
        tot = sum(v for d in self.P.values() for v in d.values()); self.avg = tot[:16] / tot[0]
        TM = np.zeros(I.nt)
        for d in self.P.values():
            for t, v in d.items():
                TM[t] += v[0]
        b0 = _box(self.avg * 40); self.val = {}
        for p, d in self.P.items():
            t = max(d, key=lambda k: d[k][0]); v = sum(d.values())
            self.val[p] = (t, v[0], _box((v[:16] + self.avg * 120.0) / (v[0] + 120.0) * 40) - b0, self.RT[t], d[t][0] / max(1, TM[t] / 5))


def _box(v):
    return v[1] - 0.92 * (v[3] - v[2]) - 0.92 * v[2] - 0.44 * v[7] + 0.55 * v[8] + 0.25 * v[9] + 0.55 * v[10] - 1.0 * v[11] + 1.2 * v[12] + 0.6 * v[13] - 0.25 * v[14]


def _rates(v, avg):
    r = (v[:16] + avg * 150.0) / (v[0] + 150.0) * 40 - avg * 40
    return np.array([r[1], (r[3] - r[5]) - (r[2] - r[4]), r[5] - r[4], r[4], r[7] - r[6], r[7], r[8], r[9], r[10], r[11], r[12], r[13], r[14], 0.0])


# ---------------------------------------------------------------- preseason from rosters
def roster_features(S, I, h1, h2, h3, hi=ROSTER_DAYS):
    """One row per team: last season's and the season before's strength, conference, first poll, and what the players it
    has actually used did before they got here."""
    NT, ND = I.nt, I.nd; cur, G = player_table(S, I, hi); TM = np.zeros(NT); by = collections.defaultdict(list)
    for d in cur.values():
        for t, v in d.items():
            TM[t] += v[0]
    for p, d in cur.items():
        for t, v in d.items():
            by[t].append((p, v[0] / TM[t]))
    R1 = np.where(h1.seen, h1.RT, -9.0); R2 = h2.RT; cm = conf_mean(S, I, R1, h1.seen)
    ap = np.full(NT, 30.0)
    for i in np.where(S["bday"] < 14)[0]:
        for t, a in ((S["h"][i], S["hap"][i]), (S["a"][i], S["aap"][i])):
            if ap[t] == 30.0 and a <= 25:
                ap[t] = a
    ap[ND] = 30; ap = np.maximum(0, 28 - ap) / 10; prevteam = collections.defaultdict(list)
    for p, z in h1.val.items():
        prevteam[z[0]].append((p, z))
    X = np.zeros((NT, len(FEAT))); Y = np.zeros((NT, len(FEAT2)))
    for t in range(ND):
        f = dict.fromkeys(FEAT, 0.0); f.update(R1=R1[t], R2=R2[t], cm=cm[t], ap=ap[t]); ids = set()
        for p, sh in by.get(t, []):
            ids.add(p); z = h1.val.get(p); car = (z[1] if z else 0) + (h2.val[p][1] if p in h2.val else 0) + (h3.val[p][1] if p in h3.val else 0)
            f["exp"] += sh * np.log1p(car / 300)
            if z is None or z[1] < 40:
                if p in h2.val:
                    f["old"] += sh
                f["new"] += sh; f["newR"] += sh * R1[t]
            elif z[0] == t:
                f["ret"] += sh; f["retq"] += sh * z[2]; f["retR"] += sh * R1[t]
            else:
                f["tr"] += sh; f["trq"] += sh * z[2]; f["trR"] += sh * z[3]
        for p, z in prevteam.get(t, []):
            if p not in ids:
                f["lostq"] += z[4] / 5 * z[2]
        X[t] = [f[k] for k in FEAT]
    for p, d in cur.items():
        a = sum(h1.P[p].values()) if p in h1.P else None; b = sum(h2.P[p].values()) if p in h2.P else None
        tot = (a if a is not None else 0) + (0.5 * b if b is not None else 0)
        for t, v in d.items():
            sh = v[0] / TM[t]
            if a is None and b is None:
                Y[t, -1] += sh; continue
            r = _rates(tot, h1.avg); r[-1] = min(36, tot[0] / max(1, tot[16])) - 20; Y[t, :len(SX)] += sh * r; Y[t, -4] += sh * (sh > 0.14)
            src = h1 if p in h1.P else h2; tm = max(src.P[p], key=lambda q: src.P[p][q][0]); R = src.RT[tm]; Y[t, -3] += sh * R; Y[t, -2] += sh * R * (tm == t)
    ok = (G > 0) & h1.seen; ok[ND] = False
    return np.hstack([X, Y]), ok, G


# ---------------------------------------------------------------- lineups
def lineup_changes(S):
    """For every game, and for each team's next game: how much stronger the players who appeared in the last game are than
    the season's minutes, from box-score production per minute."""
    n = S["n"]; hist = collections.defaultdict(list); out = np.zeros(n)
    def now(t):
        L = hist.get(t)
        if not L or len(L) < 3:
            return 0.0
        tot, gp = {}, {}
        for g in L:
            for p, v in g.items():
                tot[p] = tot.get(p, 0) + v; gp[p] = gp.get(p, 0) + 1
        T = sum(v[0] for v in tot.values())
        gs = {p: v[1] + .4 * v[2] - .7 * v[3] - .4 * (v[7] - v[6]) + .7 * v[8] + .3 * v[9] + v[12] + .7 * v[10] + .7 * v[13] - .4 * v[14] - v[11] for p, v in tot.items()}
        tr = sum(gs.values()) / T; q = {p: ((gs[p] + 150 * tr) / (tot[p][0] + 150) - tr) * 40 for p in tot}
        ex = {p: tot[p][0] / gp[p] for p in L[-1]}; te = sum(ex.values())
        return sum((ex.get(p, 0) / te - tot[p][0] / T) * q[p] for p in tot)
    for day in np.unique(S["bday"]):
        ids = np.where(S["bday"] == day)[0]
        for i in ids:
            out[i] = now(S["hid"][i]) - now(S["aid"][i])
        for i in ids:
            for t in (S["hid"][i], S["aid"][i]):
                g = {r[0]: np.array(r[1:], float) for r in (S["pl"][i].get(t) or []) if r[1] > 0}
                if g:
                    hist[t].append(g)
    return out, {t: now(t) for t in list(hist)}


# ---------------------------------------------------------------- venues
def _km(p, q):
    if not p or not q:
        return np.nan
    la1, lo1, la2, lo2 = map(math.radians, (p[0], p[1], q[0], q[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


class Venues:
    def __init__(self):
        self.city = {k: tuple(v) for k, v in json.load(open(os.path.join(HERE, "venues.json"))).items()}
        self.home = {t: tuple(v) for t, v in json.load(open(os.path.join(HERE, "geo.json")))["teams"].items()}

    def terms(self, home, away, neutral, venue):
        """travel, neutral_near, altitude"""
        c, st = (venue or [None, None])[:2]; loc = self.city.get(f"{(c or '').lower()}|{st or ''}"); gh, ga = self.home.get(home), self.home.get(away)
        if loc is None and not neutral:
            loc = gh
        nz = lambda x, v: v if np.isnan(x) else x; da, dh = _km(ga, loc), _km(gh, loc)
        if neutral:
            return 0.0, math.log1p(nz(da, 800) / 100) - math.log1p(nz(dh, 800) / 100), 0.0
        return math.log1p(nz(da, 500) / 100) - 1.8, 0.0, ALT.get((c or "").lower(), 0.0)


# ---------------------------------------------------------------- the model
class RosterModel:
    def __init__(self, records, teams, nondi, start_year, history_fn=None):
        """history_fn(year) -> records of a finished season, used once if its history file is missing."""
        self.I = I = Index(teams, nondi); NT, ND = I.nt, I.nd; self.M = M = json.load(open(os.path.join(HERE, "model.json")))
        for y in (start_year - 2, start_year - 1, start_year):      # seasons are named by the year they end in
            if not os.path.exists(hist_path(y)):
                before = History(y - 1, I).rates if os.path.exists(hist_path(y - 1)) else None
                save_history(build_history(history_fn(y), I, y - 1, before)); print(f"roster model: built history for {y}")
        h1, h2, h3 = History(start_year, I), History(start_year - 1, I), History(start_year - 2, I)
        self.S = S = arrays(records, I, start_year); Y = signals(S, h1.rates); self.spread = M["spread"]; self.prior_games = PRIOR_GAMES; self.venues = Venues()

        # 1. preseason
        F, ok, G = roster_features(S, I, h1, h2, h3); idle = h1.seen & (G == 0); idle[ND] = False; every = np.arange(NT) != ND
        def learned(name, own=None):
            m = M["preseason"][name]; X = F if own is None else np.hstack([F, own[:, None], conf_mean(S, I, own, every)[:, None]])
            return m["base"] + (X - np.array(m["mu"])) / np.array(m["sd"]) @ np.array(m["b"])
        def carry(v):       # a team that hasn't played yet: last season, 30% toward its conference
            return 0.7 * v + 0.3 * conf_mean(S, I, v, every)
        def start(name, own):
            p = learned(name, own); low = np.quantile(p[ok], 0.1) if ok.any() else np.quantile(own[:ND], 0.1); return np.where(ok, p, np.where(idle, carry(own), low))
        pm = learned("MR"); pm = np.where(ok, pm, np.where(idle, carry(h1.RT), np.minimum(np.where(h1.seen, h1.RT, -9.0), -5))); pm[:ND] -= pm[:ND].mean(); self.preseason = pm
        pl = start("LR", h1.LT); pl = pl - pl[:ND].mean()
        prior = {k: (start(k + "_o", h1.sig[k][0]), start(k + "_d", h1.sig[k][1])) for k in SIG}

        # 2. every signal, refit each day; past days' predictions feed the form term
        days = np.unique(S["bday"]); ks = list(SIG); od = OD(NT); P = od.P; N = np.zeros((P, P)); bs = {k: np.zeros(P) for k in ks}; di = np.arange(P)
        Nm = np.zeros((NT, NT)); bm, bl = np.zeros(NT), np.zeros(NT); hc = np.where(S["neutral"], 0.0, 1.0); n = S["n"]; ym = np.clip(S["m"], -MARGIN_CAP, MARGIN_CAP)
        pred = {k: np.zeros((n, 2)) for k in ks}; pred["MR"], pred["LR"] = np.zeros(n), np.zeros(n)
        def solve():
            st = {}
            for k in ks:
                lo, ld = SIG[k]; A = N.copy(); r = bs[k].copy(); A[di[:NT], di[:NT]] += lo + 5; A[di[NT:2 * NT], di[NT:2 * NT]] += ld + 5
                r[:NT] += (lo + 5) * prior[k][0]; r[NT:2 * NT] += (ld + 5) * prior[k][1]; A[2 * NT, 2 * NT] += 30; r[2 * NT] += 30 * h1.mu[k]; A[2 * NT + 1, 2 * NT + 1] += 30
                s = np.linalg.solve(A, r); st[k] = (s[:NT], s[NT:2 * NT], float(s[2 * NT]), float(s[2 * NT + 1]))
            A = Nm.copy(); A[di[:NT], di[:NT]] += PRIOR_GAMES; z = np.linalg.solve(A, np.stack([bm + PRIOR_GAMES * pm, bl + PRIOR_GAMES * pl], 1)); st["MR"], st["LR"] = z[:, 0], z[:, 1]
            return st
        for day in days:
            te = np.where(S["bday"] == day)[0]; st = solve(); h, a, hs = S["h"][te], S["a"][te], hc[te]
            for k in ks:
                o, d, mu, hv = st[k]; pred[k][te, 0] = mu + o[h] - d[a] + hv * hs; pred[k][te, 1] = mu + o[a] - d[h] - hv * hs
            for k in ("MR", "LR"):
                pred[k][te] = st[k][h] - st[k][a]
            od.add(N, [bs[k] for k in ks], S, te, [Y[k] for k in ks]); one = np.ones(len(te))
            np.add.at(Nm, (h, h), one); np.add.at(Nm, (a, a), one); np.add.at(Nm, (h, a), -one); np.add.at(Nm, (a, h), -one)
            for b, y, e in ((bm, ym, 3.0), (bl, S["lead"], 1.7)):
                yy = y[te] - e * hs; np.add.at(b, h, yy); np.add.at(b, a, -yy)
        self.f = st = solve(); w = self.w = dict(zip(NAMES, M["w"])); w1 = dict(zip(NAMES[:-1], M["w1"]))

        # 3. past predictions, lineups and form
        line, self.lineup = lineup_changes(S); po = pred["pace"].mean(1)
        ven = np.array([self.venues.terms(S["hid"][i], S["aid"][i], S["neutral"][i], S["venue"][i]) for i in range(n)]).reshape(-1, 3)
        cols = {k: (pred[k] if pred[k].ndim == 1 else (pred[k][:, 0] - pred[k][:, 1]) * (po / 100 if k in PER100 else 1.0)) for k in KEYS}
        cols.update(home=hc, lineup=line, travel=ven[:, 0], neutral_near=ven[:, 1], altitude=ven[:, 2], conf_home=hc * S["conf"])
        e1 = sum(w1[k] * cols[k] for k in NAMES[:-1]); res = S["m"] - e1; H = collections.defaultdict(list); form = np.zeros(n)
        def fm(t, day):
            q = [0.5 ** ((day - d) / FORM_HALF_LIFE) for d, _ in H[t]]; return sum(x * v for x, (_, v) in zip(q, H[t])) / (sum(q) + FORM_SHRINK)
        for day in days:
            g = np.where(S["bday"] == day)[0]
            for i in g:
                form[i] = fm(S["h"][i], day) - fm(S["a"][i], day)
            for i in g:
                if S["di"][i]:
                    H[S["h"][i]].append((day, res[i])); H[S["a"][i]].append((day, -res[i]))
        nxt = (days[-1] + 1) if len(days) else 0; self.form = np.array([fm(t, nxt) for t in range(NT)]); self.past = sum(w[k] * cols[k] for k in NAMES[:-1]) + w["form"] * form

        # 4. team values
        self.off = sum(st[k][2] + st[k][0] for k in COMPS); self.dfn = sum(st[k][2] - st[k][1] for k in COMPS)
        self.pace = st["pace"][2] + st["pace"][0] - st["pace"][1]; self.avg_pace = st["pace"][2]; self.shot_o, self.shot_d = st["xp"][0], -st["xp"][1]
        r = sum(w[k] * (st[k] if k in ("MR", "LR") else (st[k][0] + st[k][1]) * (self.avg_pace / 100 if k in PER100 else 1.0)) for k in KEYS) + w["form"] * self.form
        self.rating = r - r[:ND].mean(); self.n_played = collections.Counter()
        for i in range(n):
            self.n_played[S["hid"][i]] += 1; self.n_played[S["aid"][i]] += 1
        self.home = 3.0

    def ratings(self):
        return {t: float(self.rating[i]) for t, i in self.I.ix.items()}

    def predict(self, home_id, away_id, neutral, lineups=True, conf=True, venue=None):
        """Expected margin for the home (or first-listed) team, and expected possessions."""
        st, w, I = self.f, self.w, self.I; h, a = I(home_id), I(away_id); hs = 0.0 if neutral else 1.0
        poss = st["pace"][2] + 0.5 * (st["pace"][0][h] - st["pace"][1][a] + st["pace"][0][a] - st["pace"][1][h]); e = 0.0
        for k in KEYS:
            if k in ("MR", "LR"):
                e += w[k] * (st[k][h] - st[k][a]); continue
            o, d, mu, hv = st[k]; e += w[k] * ((o[h] - d[a]) - (o[a] - d[h]) + 2 * hv * hs) * (poss / 100 if k in PER100 else 1.0)
        tr, nn, al = self.venues.terms(home_id, away_id, neutral, venue)
        e += w["home"] * hs + w["travel"] * tr + w["neutral_near"] * (nn if venue else 0.0) + w["altitude"] * al + w["conf_home"] * hs * bool(conf) + w["form"] * (self.form[h] - self.form[a])
        if lineups:
            e += w["lineup"] * (self.lineup.get(home_id, 0.0) - self.lineup.get(away_id, 0.0))
        return float(e), float(poss)

    def set_home(self, games):
        """One home-court number for the simulator: the average edge over the season's remaining (or all) home games."""
        v = [self.predict(g["home"], g["away"], False, conf=g["conf"])[0] - self.predict(g["home"], g["away"], True, conf=g["conf"])[0]
             for g in games if not g["neutral"] and g["home"] in self.I.ix and g["away"] in self.I.ix]
        if v:
            self.home = float(np.mean(v))
        return self.home
