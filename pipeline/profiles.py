"""Player profiles: box-score stats, advanced rates with national percentiles, and what the rest of the site knows
about each Husker (shots, assists, on/off, wins added, Player WAB). Writes docs/data/profiles.json.

Box-score stats come from ESPN's box scores for every Division I game, so each rate can be ranked against every
regular in the country (at least 40% of his team's minutes). Team and opponent totals in a rate are from the games
the player appeared in.
"""
import json
import os
import re
from bisect import bisect_left, bisect_right
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(os.path.dirname(HERE), "docs", "data")
OUT_FILE = os.path.join(DATA, "profiles.json")
COLS = ["min", "pts", "fgm", "fga", "tpm", "tpa", "ftm", "fta", "orb", "drb", "ast", "to", "stl", "blk", "pf", "gs"]
REGULAR = 0.4          # share of a team's minutes to count as a regular
SHOW_RANKS = 0.1       # below this share, rates are too thin to rank
# stat: (attempts column, how many are needed before the percentage is ranked)
NEED = {"tpp": ("tpa", 20), "ftp": ("fta", 15), "ts": ("fga", 25), "efg": ("fga", 25), "ortg": ("fga", 25)}
LOWER_IS_BETTER = {"tov"}
ZONES = ["Rim", "Short 2", "Long 2", "Left corner 3", "Left wing 3", "Top 3", "Right wing 3", "Right corner 3"]


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower().replace("'", "")).strip("-")


def div(a, b, k=1.0):
    return k * a / b if b else None


def offensive_rating(p, t, o):
    """Dean Oliver's individual offensive rating: points produced per 100 possessions used. p player, t team, o opponent totals."""
    if not p["min"] or not t["fgm"] or not t["min"]:
        return None
    m = p["min"] / (t["min"] / 5)
    share = t["fgm"] / t["min"] * p["min"] * 5 - p["fgm"]
    q = m * 1.14 * (t["ast"] - p["ast"]) / t["fgm"] + (((t["ast"] / t["min"]) * p["min"] * 5 - p["ast"]) / share if share else 0) * (1 - m)
    from_field = p["pts"] - p["ftm"]
    assisted = 1 - 0.5 * (from_field / (2 * p["fga"])) * q if p["fga"] else 0
    others = ((t["pts"] - t["ftm"]) - from_field) / (2 * (t["fga"] - p["fga"])) if t["fga"] > p["fga"] else 0
    miss = 1 - p["ftm"] / p["fta"] if p["fta"] else 0
    tmiss = 1 - t["ftm"] / t["fta"] if t["fta"] else 0
    team_sc = t["fgm"] + (1 - tmiss ** 2) * t["fta"] * 0.4
    orb = t["orb"] / (t["orb"] + o["drb"]) if t["orb"] + o["drb"] else 0
    play = team_sc / (t["fga"] + t["fta"] * 0.4 + t["to"])
    w = (1 - orb) * play / ((1 - orb) * play + orb * (1 - play))
    keep = 1 - t["orb"] / team_sc * w * play
    sc = (p["fgm"] * assisted + 0.5 * others * p["ast"] + (1 - miss ** 2) * 0.4 * p["fta"]) * keep + p["orb"] * w * play
    used = sc + (p["fga"] - p["fgm"]) * (1 - 1.07 * orb) + miss ** 2 * 0.4 * p["fta"] + p["to"]
    rest = t["fgm"] - p["fgm"]
    ast_pts = 2 * ((rest + 0.5 * (t["tpm"] - p["tpm"])) / rest) * 0.5 * others * p["ast"] if rest else 0
    made = (2 * (p["fgm"] + 0.5 * p["tpm"]) * assisted + ast_pts + p["ftm"]) * keep + p["orb"] * w * play * t["pts"] / team_sc
    return 100 * made / used if used > 0 else None


def rates(p, t, o):
    """Per-game and advanced stats from season totals."""
    g = p["g"]; m = p["min"] / (t["min"] / 5) if t["min"] else 0
    use = p["fga"] + 0.44 * p["fta"] + p["to"]
    oposs = o["fga"] - o["orb"] + o["to"] + 0.475 * o["fta"]
    return {
        "ppg": p["pts"] / g, "rpg": (p["orb"] + p["drb"]) / g, "apg": p["ast"] / g, "spg": p["stl"] / g, "bpg": p["blk"] / g, "tpg": p["to"] / g,
        "fgp": div(p["fgm"], p["fga"], 100), "tpp": div(p["tpm"], p["tpa"], 100), "ftp": div(p["ftm"], p["fta"], 100),
        "efg": div(p["fgm"] + 0.5 * p["tpm"], p["fga"], 100), "ts": div(p["pts"], 2 * (p["fga"] + 0.44 * p["fta"]), 100),
        "usg": div(use, (t["fga"] + 0.44 * t["fta"] + t["to"]) * m, 100) if m else None, "ortg": offensive_rating(p, t, o),
        "astr": div(p["ast"], m * t["fgm"] - p["fgm"], 100) if m * t["fgm"] > p["fgm"] else None, "tov": div(p["to"], use, 100),
        "orbr": div(p["orb"], m * (t["orb"] + o["drb"]), 100) if m else None, "drbr": div(p["drb"], m * (t["drb"] + o["orb"]), 100) if m else None,
        "stlr": div(p["stl"], m * oposs, 100) if m else None, "blkr": div(p["blk"], m * (o["fga"] - o["tpa"]), 100) if m else None,
        "tpr": div(p["tpa"], p["fga"], 100), "ftr": div(p["fta"], p["fga"], 100),
    }


def load(name):
    with open(os.path.join(DATA, name)) as f:
        return json.load(f)


def build(records, teams, roster, pw, pw_ids, team_id, updated):
    """roster: ESPN's roster athletes for our team. pw: the finished players.json. pw_ids: (team, player) -> points per 100 above bubble."""
    zero = lambda: dict.fromkeys(COLS + ["g"], 0)
    P, T, O, played, names = defaultdict(zero), defaultdict(zero), defaultdict(zero), defaultdict(float), {}
    logs = defaultdict(list)
    for r in sorted(records, key=lambda r: r["date"]):
        names.update(r.get("nm") or {})
        for me, op, us, them in ((r["home"], r["away"], r["hs"], r["as"]), (r["away"], r["home"], r["as"], r["hs"])):
            rows, b = r["pl"].get(me) or [], r["box"].get(op)
            if me not in teams or sum(q[1] for q in rows) < 150 or not b:
                continue
            tot = {c: sum(q[i + 1] for q in rows) for i, c in enumerate(COLS)}
            opp = dict(fga=b[1], tpa=b[3], fta=b[5], orb=b[6], drb=b[7], to=b[8])
            played[me] += tot["min"] / 5
            for q in rows:
                k = (me, q[0]); s = P[k]
                for i, c in enumerate(COLS):
                    s[c] += q[i + 1]; T[k][c] += tot[c]
                for c, v in opp.items():
                    O[k][c] += v
                s["g"] += 1
                if me == team_id:
                    logs[q[0]].append({"date": r["date"], "gid": r["id"], "us": us, "them": them, **{c: q[i + 1] for i, c in enumerate(COLS)}})
    share = {k: s["min"] / played[k[0]] for k, s in P.items()}
    stat = {k: rates(P[k], T[k], O[k]) for k in P if share[k] >= REGULAR or k[0] == team_id}
    pool = {}
    for name in next(iter(stat.values())):
        col, need = NEED.get(name, (None, 0))
        pool[name] = sorted(v[name] for k, v in stat.items() if share[k] >= REGULAR and v[name] is not None and (not col or P[k][col] >= need))
    pool["impact"] = sorted(v for k, v in pw_ids.items() if share.get(k, 0) >= REGULAR)

    def pct(name, v):
        a = pool[name]; q = (bisect_left(a, v) + bisect_right(a, v)) / 2 / len(a) * 100
        return max(1, min(99, round(100 - q if name in LOWER_IS_BETTER else q)))

    # what the play-by-play pages know
    shots = [r for r in load("shots.json")["rows"] if r["Side"] == "Nebraska"]; stints = load("stints.json")["rows"]; wp = load("winprob.json")["games"]
    poss = lambda r, s: r[f"{s} FGA"] - r[f"{s} ORB"] + r[f"{s} TO"] + 0.475 * r[f"{s} FTA"]
    team = [sum(r["NEB pts"] for r in stints) / 5, sum(poss(r, "Off") for r in stints) / 5, sum(r["Opp pts"] for r in stints) / 5, sum(poss(r, "Def") for r in stints) / 5]
    meta = {r["Game"]: r for r in stints}; pm = {(r["Player"], r["Game"]): r["NEB pts"] - r["Opp pts"] for r in stints}
    wpa = {(p, g["Game"]): v for g in wp for p, v in (g.get("wpa") or {}).items()}
    by_id = {p["id"]: p for p in pw["players"]}
    out = []
    for a in roster:
        pid, name = a["id"], a["displayName"]; k = (team_id, pid)
        d = {"id": pid, "slug": slug(name), "name": name, "num": a.get("jersey") or "", "pos": (a.get("position") or {}).get("displayName") or "",
             "ht": (a.get("displayHeight") or "").replace("' ", "'").replace('"', "”").replace("'", "’"), "wt": a.get("displayWeight") or "",
             "cls": (a.get("experience") or {}).get("displayValue") or "", "home": (a.get("birthPlace") or {}).get("displayText") or ""}
        if k not in P:
            out.append({**d, "g": 0}); continue
        s, v, sh = P[k], stat[k], share[k]
        d.update(g=s["g"], gs=s["gs"], share=round(sh, 3), tot={c: s[c] for c in COLS if c != "gs"},
                 stats={n: None if x is None else round(x, 4) for n, x in v.items()})
        if sh >= SHOW_RANKS:
            d["pct"] = {n: pct(n, x) for n, x in v.items() if x is not None and s.get(NEED.get(n, ("g", 0))[0], 0) >= NEED.get(n, ("g", 0))[1]}
        w = by_id.get(pid)
        if w:
            d["wab"] = {c: w.get(c) for c in ("wab", "lo", "hi", "rank", "rate", "rateRank", "off", "def")}
            if sh >= SHOW_RANKS:
                d["pct"]["impact"] = pct("impact", w["rate"])
        mine = [r for r in shots if r["Shooter"] == name]
        if mine:
            d["shots"] = [[r["X"], r["Y"], int(r["Made"]), ZONES.index(r["Zone"]) if r["Zone"] in ZONES else -1] for r in mine]
            z = defaultdict(lambda: [0, 0, 0, 0.0])
            for r in mine:
                q = z[r["Zone"]]; q[0] += int(r["Made"]); q[1] += 1; q[2] += r["Pts"]; q[3] += r["xPts"]
            d["zones"] = {n: [q[0], q[1], q[2], round(q[3], 1)] for n, q in z.items()}
            x = sum(r["xPts"] for r in mine); y = sum(r["Pts"] for r in mine)
            d["look"] = {"n": len(mine), "x": round(x / len(mine), 3), "a": round(y / len(mine), 3), "above": round(y - x, 1), "assisted": round(sum(1 for r in mine if r["Made"] and r["Assisted"]) / max(1, sum(1 for r in mine if r["Made"])), 3)}
        on = [r for r in stints if r["Player"] == name]
        if on:
            u = [sum(r["NEB pts"] for r in on), sum(poss(r, "Off") for r in on), sum(r["Opp pts"] for r in on), sum(poss(r, "Def") for r in on)]
            off = [team[i] - u[i] for i in range(4)]; f = lambda q, i: round(q[i] / q[i + 1], 3) if q[i + 1] > 0.5 else None
            d["floor"] = {"onO": f(u, 0), "onD": f(u, 2), "offO": f(off, 0), "offD": f(off, 2), "pm": round(u[0] - u[2]), "poss": round(u[1])}
            d["wpa"] = round(sum(x for (p, _), x in wpa.items() if p == name), 3)
        feeds, fed = defaultdict(lambda: [0, 0]), defaultdict(lambda: [0, 0])
        for r in shots:
            if r["Made"] and r["Assisted"] and r.get("Assister"):
                if r["Assister"] == name:
                    feeds[r["Shooter"]][0] += 1; feeds[r["Shooter"]][1] += r["Pts"]
                if r["Shooter"] == name:
                    fed[r["Assister"]][0] += 1; fed[r["Assister"]][1] += r["Pts"]
        rank = lambda c: [[n, *q] for n, q in sorted(c.items(), key=lambda x: (-x[1][0], -x[1][1], x[0]))]
        d["feeds"], d["fed"] = rank(feeds), rank(fed)
        log = []
        for g in logs[pid]:
            m = meta.get(g["gid"], {})
            log.append({"d": g["date"], "opp": m.get("Opponent", ""), "abbr": m.get("Opp", ""), "site": m.get("Site", ""), "us": g["us"], "them": g["them"],
                        **{c: g[c] for c in COLS}, "pm": pm.get((name, g["gid"])), "wpa": None if (name, g["gid"]) not in wpa else round(wpa[name, g["gid"]], 3)})
        d["log"] = log
        out.append(d)
    out.sort(key=lambda d: -(d.get("tot") or {}).get("min", 0))
    data = {"updated": updated, "games": len({g["gid"] for v in logs.values() for g in v}), "pool": sum(1 for x in share.values() if x >= REGULAR),
            "median": {n: round(a[len(a) // 2], 2) for n, a in pool.items() if a}, "zones": ZONES, "players": out}
    with open(OUT_FILE, "w") as f:
        json.dump(data, f, separators=(",", ":"))
    print(f"profiles: {len(out)} Huskers, ranked against {data['pool']} regulars")
    return data
