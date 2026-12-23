"""Player WAB: how many of a team's wins above bubble each player is worth. Writes docs/data/players.json.

1. Box-score value. Each player's stats per 100 possessions, times learned weights (player_weights.json). The weights
   start from a plain scoring-friendly formula and were adjusted on three kinds of evidence: how lineups did with him on
   the floor, how teams did when a regular missed a game, and how teams did the next season with the players they had.
   His role counts too: minutes in the games he plays. Without it, bench players came out far too well: swapping one in
   for a starter costs a lineup about 6 points per 100 possessions, and box scores alone explain only a third of that.
2. Team fit. A constant is added to every player on a team so that together they match how the team has really played,
   adjusted for opponent and site. That credits the defense a box score can't see, split evenly.
3. Bubble player. Subtract the average player on a bubble team (the same team the site's WAB uses).
4. Wins. Points are turned into wins game by game: a point is worth more against an opponent the team could lose to.
   What's left between the players' total and the team's WAB is close games and luck, reported on its own.

Every team goes through the same steps, and only this season's games are used.
"""
import json
import math
import os
from collections import defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_FILE = os.path.join(os.path.dirname(HERE), "docs", "data", "players.json")
# columns of a box row after the id: min pts fgm fga tpm tpa ftm fta orb drb ast to stl blk pf starter
STATS = ["pts", "miss2", "miss3", "tpm", "missft", "fta", "orb", "drb", "ast", "to", "stl", "blk", "pf"]
GROUPS = {"Scoring": ["pts", "miss2", "miss3", "tpm", "missft", "fta"], "Passing": ["ast"], "Turnovers": ["to"],
          "Rebounding": ["orb", "drb"], "Steals and blocks": ["stl", "blk"], "Fouls": ["pf"]}
OFFENSE = {"pts", "miss2", "miss3", "tpm", "missft", "fta", "orb", "ast", "to"}
UNSEEN = 1.2          # points per 100 a box score typically misses about a player, from the lineup data
MIN_SHARE = 0.4       # a regular: on the floor for at least 40% of his team's minutes
MARGIN_CAP = 40.0


def _phi(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def _stats(v):
    """Counting stats in STATS order from box columns (rows of 15+)."""
    return np.stack([v[:, 1], (v[:, 3] - v[:, 5]) - (v[:, 2] - v[:, 4]), v[:, 5] - v[:, 4], v[:, 4], v[:, 7] - v[:, 6], v[:, 7],
                     v[:, 8], v[:, 9], v[:, 10], v[:, 11], v[:, 12], v[:, 13], v[:, 14]], 1)


def build(records, teams, ratings, wab, bubble, zone, sigma, home_edge, non_di, team_id, conf_name, updated, tempo=69.0):
    """zone: ids of the teams around the bubble line, used to split the bubble player's value into offense and defense."""
    W = json.load(open(os.path.join(HERE, "player_weights.json"))); beta = np.array([W["weights"][s] for s in STATS]); shrink = W["shrink"]
    opp_rating = lambda t: ratings.get(t if t in teams else non_di, 0.0)
    rows, raw = [], []                         # one line per player-game
    tg = defaultdict(list)                     # team -> its games
    names = {}
    for r in sorted(records, key=lambda r: r["date"]):
        names.update(r.get("nm") or {})
        box = r["box"]
        poss = np.mean([b[1] - b[6] + b[8] + 0.475 * b[5] for b in box.values()]) if len(box) == 2 else tempo
        poss = float(poss) if 40 < poss < 120 else tempo
        for me, op, us, them, s in ((r["home"], r["away"], r["hs"], r["as"], 1), (r["away"], r["home"], r["as"], r["hs"], -1)):
            pl = r["pl"].get(me) or []; mins = sum(q[1] for q in pl)
            if me not in teams:
                continue
            adj = 0.0 if r["neutral"] else home_edge * s
            k = len(tg[me]); tg[me].append(dict(op=op, adj=adj, us=us, them=them, poss=poss, date=r["date"], ok=mins >= 150))
            if mins < 150:
                continue
            for q in pl:
                rows.append((me, q[0], k, q[1] / mins * 5, poss)); raw.append(q[1:17])
    share = np.array([x[3] for x in rows]); gp = np.array([x[4] for x in rows]) * share
    C = _stats(np.array(raw, float))
    key = {}; pid = np.array([key.setdefault((x[0], x[1]), len(key)) for x in rows]); n = len(key); ks = list(key)
    P = np.bincount(pid, gp, n); T = np.stack([np.bincount(pid, C[:, j], n) for j in range(C.shape[1])], 1)
    lg = T.sum(0) / P.sum()
    rate = (T + lg * shrink) / (P[:, None] + shrink) * 100 - lg * 100
    part = rate * beta                         # points per 100 by stat, against an average Division I player
    # role: how much he plays when he plays. Coaches see what box scores miss, and lineups and missed games bear them out.
    seen = np.bincount(pid, np.array([x[4] for x in rows]), n)
    role = P / (seen + tempo) * 10 * W["role"]; role -= (P @ role) / P.sum()
    own = part.sum(1) + role
    # how steady is it from game to game
    dev = (C @ beta) * 100 - gp * (part.sum(1) + (lg @ beta) * 100)[pid]
    samp = np.sqrt(np.bincount(pid, dev ** 2, n)) / (P + shrink)
    off_ix = np.array([s in OFFENSE for s in STATS])
    of = {t: i for i, t in enumerate(tg)}; tm = np.array([of[k[0]] for k in ks]); nt = len(of)
    tp = np.bincount(tm, P, nt); mean = lambda v: np.bincount(tm, P * v, nt) / np.maximum(1, tp)
    # how each team has played: points better than an average team, per game and per 100 possessions, and its offense/defense split
    perf, scored, tempo_t = np.zeros(nt), np.zeros(nt), np.zeros(nt)
    avg_ppp = np.mean([(g["us"]) / g["poss"] for G in tg.values() for g in G if g["op"] in teams])
    for t, G in tg.items():
        i = of[t]
        perf[i] = np.mean([np.clip(g["us"] - g["them"], -MARGIN_CAP, MARGIN_CAP) + opp_rating(g["op"]) - g["adj"] for g in G])
        tempo_t[i] = np.mean([g["poss"] for g in G])
        scored[i] = np.mean([g["us"] / g["poss"] * 100 - avg_ppp * 100 + (opp_rating(g["op"]) - g["adj"]) / g["poss"] * 50 for g in G])
    per100 = perf / tempo_t * 100
    side = np.clip(scored, per100 / 2 - 15, per100 / 2 + 15)       # offense; defense is the rest
    o_raw, d_raw = part[:, off_ix].sum(1) + role / 2, part[:, ~off_ix].sum(1) + role / 2
    o = o_raw - mean(o_raw)[tm] + side[tm] / 5; d = d_raw - mean(d_raw)[tm] + (per100 - side)[tm] / 5
    v = o + d
    bar = np.array([bubble / tempo_t[i] * 100 / 5 for i in range(nt)])
    zi = [of[t] for t in zone if t in of]; z_off = float(np.mean(side[zi]) / np.mean(per100[zi])) if zi else 0.5
    z_off = min(0.7, max(0.3, z_off))
    above = v - bar[tm]; se = np.sqrt(samp ** 2 + UNSEEN ** 2)
    # points to wins, game by game
    slope = {}
    for t, G in tg.items():
        i = of[t]
        for k, g in enumerate(G):
            a, b = perf[i] - opp_rating(g["op"]) + g["adj"], bubble - opp_rating(g["op"]) + g["adj"]
            slope[t, k] = (_phi(a / sigma) - _phi(b / sigma)) / (a - b) if abs(a - b) > 0.2 else math.exp(-(b / sigma) ** 2 / 2) / math.sqrt(2 * math.pi) / sigma
    sl = np.array([slope[x[0], x[2]] for x in rows]); gpts = gp / 100 * above[pid]
    wins = np.bincount(pid, gpts * sl, n); lever = np.bincount(pid, gp / 100 * sl, n)
    tmin = np.array([sum(5 for g in tg[t] if g["ok"]) for t in of], float)
    sh = np.bincount(pid, share, n) / np.maximum(1, tmin[tm] / 5); games = np.bincount(pid, None, n)
    total = np.bincount(tm, wins, nt)
    order = np.argsort(-wins); rank = np.empty(n, int); rank[order] = np.arange(1, n + 1)
    reg = sh >= MIN_SHARE; ro = np.argsort(-np.where(reg, above, -99)); rrank = np.empty(n, int); rrank[ro] = np.arange(1, n + 1)

    def row(j, detail=False):
        t, p = ks[j]; nm = names.get(p) or ["", ""]
        r = {"id": p, "name": nm[0], "pos": nm[1], "teamId": t, "team": teams[t]["name"], "abbr": teams[t].get("abbr", ""), "color": teams[t]["color"],
             "conf": conf_name(t), "g": int(games[j]), "min": round(float(sh[j] * 40 * tmin[tm[j]] / 5 / games[j]), 1), "share": round(float(sh[j]), 3),
             "wab": round(float(wins[j]), 3), "rank": int(rank[j]), "rate": round(float(above[j]), 2), "rateRank": int(rrank[j]) if reg[j] else None,
             "off": round(float(o[j] - bar[tm[j]] * z_off), 2), "def": round(float(d[j] - bar[tm[j]] * (1 - z_off)), 2)}
        if detail:
            r["lo"], r["hi"] = round(float(wins[j] - 1.28 * se[j] * lever[j]), 3), round(float(wins[j] + 1.28 * se[j] * lever[j]), 3)
            avg = {g: float(sum((mean(part[:, STATS.index(s)])[tm[j]]) for s in ss)) for g, ss in GROUPS.items()}
            r["parts"] = {g: round(float(sum(part[j, STATS.index(s)] for s in ss)), 2) for g, ss in GROUPS.items()}
            r["parts"]["Role"] = round(float(role[j]), 2)
            r["teamAvg"] = {g: round(x, 2) for g, x in avg.items()}
            r["fit"] = round(float(v[j] - own[j]), 2)
        return r
    # a typical starter on a team around the bubble line, for scale
    five = [j for z in zi for j in sorted(np.where(tm == z)[0], key=lambda j: -sh[j])[:5]]
    starter = float(np.average(above[five], weights=sh[five])) if five else 0.0
    i = of[team_id]; mine = [j for j in order if tm[j] == i]
    big = [j for j in order if conf_name(ks[j][0]) == "Big Ten"][:25]
    cloud = [[round(float(sh[j]), 3), round(float(above[j]), 1)] for j in order[::-1] if sh[j] >= 0.1][::5]
    out = {"updated": updated, "team": {"wab": round(float(wab[team_id]), 3), "players": round(float(total[i]), 3), "close": round(float(wab[team_id] - total[i]), 3),
                                        "games": len(tg[team_id]), "perf": round(float(perf[i]), 1), "bubble": round(float(bubble), 1)},
           "bar": round(float(bar[i]), 2), "bubbleStarter": round(starter, 2), "players": [row(j, True) for j in mine], "nation": [row(j) for j in order[:50]], "bigTen": [row(j) for j in big],
           "counts": {"players": n, "regulars": int(reg.sum()), "above": round(float((above[reg] > 0).mean()), 3)}, "cloud": cloud}
    with open(OUT_FILE, "w") as f:
        json.dump(out, f, separators=(",", ":"))
    gap = np.array([wab.get(t, 0) - total[of[t]] for t in of]); good = np.array([ratings.get(t, 0) >= 5 for t in of])
    print(f"players: {n} rated, Nebraska {total[i]:+.2f} of {wab[team_id]:+.2f} WAB; typical gap {gap[good].std():.2f} wins")
    return out, dict(ks=ks, names=names, wins=wins, above=above, sh=sh, total=total, of=of, se=se, own=own)
