"""Home page data: player leaders tied to a real made shot, and a one-line insight per game.

Reads the files the rest of the pipeline already wrote (shots, win probability, stints, team)
and writes docs/data/home.json. Everything here is rule-based, so each line can be traced
back to the play-by-play.
"""
import datetime as dt
import json
import os
from collections import defaultdict

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "data")
OUT_FILE = os.path.join(DATA, "home.json")

ZONE_WORDS = {
    "Rim": "finish at the rim", "Short 2": "short two", "Long 2": "long two",
    "Left corner 3": "corner three", "Right corner 3": "corner three",
    "Left wing 3": "wing three", "Right wing 3": "wing three", "Top 3": "three from the top",
}


def load(name):
    with open(os.path.join(DATA, name)) as f:
        return json.load(f)


def day(iso):
    d = dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(dt.timezone(dt.timedelta(hours=-6)))
    return f"{d:%b} {d.day}"


def game_index(team, wp):
    """Game id -> short opponent name, site and date, joining win-probability games to the résumé by date."""
    by_date = {r["date"]: r for r in team.get("resume", [])}
    out = {}
    for g in wp:
        r = by_date.get(g["Date"])
        out[g["Game"]] = {
            "date": g["Date"], "opp": r["opp"] if r else g["Opponent"], "site": g["Site"],
            "us": r["us"] if r else None, "them": r["them"] if r else None, "quad": r["quad"] if r else None,
            "wab": r.get("wab") if r else None, "expected": r.get("expected") if r else None,
            "ot": g.get("periods", 2) > 2, "result": g["Result"],
        }
    return out


def where(meta):
    return "at" if meta["site"] == "Away" else "vs"


def insights(games, shots, wp):
    """One line per game, from the most notable thing that happened in it."""
    neb = defaultdict(list)
    opp = defaultdict(list)
    for r in shots:
        (neb if r["Side"] == "Nebraska" else opp)[r["Game"]].append(r)
    corner = {g: sum(1 for r in v if "corner" in r["Zone"]) for g, v in neb.items()}
    best_corner = max(corner.values()) if corner else 0
    wp_by = {g["Game"]: g for g in wp}
    out = {}
    for gid, m in games.items():
        if m["us"] is None:
            continue
        won = m["us"] > m["them"]
        n, o = neb.get(gid, []), opp.get(gid, [])
        off = sum(r["Pts"] for r in n) - sum(r["xPts"] for r in n)
        dfn = sum(r["Pts"] for r in o) - sum(r["xPts"] for r in o)
        g = wp_by.get(gid, {})
        series = g.get("series") or []
        low = min((p for _, p in series), default=1)
        top = max((g.get("wpa") or {}).items(), key=lambda kv: kv[1], default=(None, 0))
        if won and low < 0.25:
            line = f"Down to a {round(low * 100)}% chance, then won{' in overtime' if m['ot'] else ''}."
        elif not won:
            if dfn >= 6:
                line = f"The loss. {m['opp']} made {round(dfn)} points more than its shots were worth."
            elif off <= -6:
                line = f"The loss. Nebraska made {round(-off)} points fewer than its shots were worth."
            else:
                line = f"The loss, by {m['them'] - m['us']}."
        elif m["quad"] == 1:
            line = "A Quadrant 1 win" + (f". {top[0].split()[-1]} added {top[1]:+.2f} wins on the floor." if top[0] and top[1] > 0.2 else ".")
        elif corner.get(gid, 0) == best_corner and best_corner >= 10:
            line = f"{best_corner} corner-three attempts, a season high."
        elif max(off, -dfn) >= 10:
            if off >= -dfn:
                line = f"Scored {round(off)} points more than its shots were worth."
            else:
                line = f"Held to {round(sum(r['Pts'] for r in o))} points from the field on shots worth {round(sum(r['xPts'] for r in o))}."
        elif m["expected"] is not None:
            margin = m["us"] - m["them"]
            line = f"Won by {margin} as a {abs(m['expected']):.0f}-point favorite." if m["expected"] > 0 else f"Won by {margin} as a {abs(m['expected']):.0f}-point underdog."
        else:
            line = f"Won by {m['us'] - m['them']}."
        out[gid] = line
    return out


def leaders(games, shots, wp, stints):
    """Five leaders, each a different player, each linked to one of his own made shots."""
    gp = defaultdict(set)
    for r in stints:
        if r["Seconds"] > 0:
            gp[r["Player"]].add(r["Game"])
    mine = defaultdict(list)
    for r in shots:
        if r["Side"] == "Nebraska":
            mine[r["Shooter"]].append(r)
    wpa = defaultdict(float)
    wpa_game = defaultdict(dict)
    for g in wp:
        for p, v in (g.get("wpa") or {}).items():
            wpa[p] += v
            wpa_game[p][g["Game"]] = v

    def latest(p, cond=lambda r: True):
        made = [r for r in mine[p] if r["Made"] and cond(r)]
        return max(made, key=lambda r: r["Date"]) if made else None

    def caption(r, lead="Latest make"):
        m = games.get(r["Game"])
        opp = f" {where(m)} {m['opp']}" if m else ""
        return f"{lead}: {ZONE_WORDS.get(r['Zone'], 'make')}{opp}, {day(r['Date'])}"

    def stat(p, key):
        s = mine[p]
        g = max(1, len(gp[p]))
        if key == "wpa":
            return wpa[p]
        if key == "pts":
            return sum(r["Pts"] for r in s) / g
        if key == "threes":
            return sum(1 for r in s if r["Three"] and r["Made"])
        if key == "pps":
            return sum(r["Pts"] for r in s) / len(s) if len(s) >= 40 else None
        if key == "rim":
            return sum(1 for r in s if r["Zone"] == "Rim" and r["Made"])

    cats = [
        ("wpa", "Wins added", lambda v: f"{v:+.2f}", None),
        ("pts", "Points from the field a game", lambda v: f"{v:.1f}", None),
        ("threes", "Threes made", lambda v: f"{v:.0f}", lambda r: r["Three"]),
        ("pps", "Points a shot", lambda v: f"{v:.2f}", None),
        ("rim", "Makes at the rim", lambda v: f"{v:.0f}", lambda r: r["Zone"] == "Rim"),
    ]
    used, out = set(), []
    players = [p for p in mine if len(gp[p]) >= 3]
    for key, label, fmt, cond in cats:
        ranked = sorted((p for p in players if stat(p, key) is not None), key=lambda p: -stat(p, key))
        if not ranked:
            continue
        leader = ranked[0]
        pick = next((p for p in ranked if p not in used), None)
        if pick is None:
            continue
        used.add(pick)
        if key == "wpa" and wpa_game[pick]:
            big = max(wpa_game[pick].items(), key=lambda kv: kv[1])[0]
            shot = latest(pick, lambda r: r["Game"] == big) or latest(pick)
            lead = "A make in his biggest game"
        else:
            shot = latest(pick, cond or (lambda r: True))
            lead = "Latest three" if key == "threes" else ("Latest finish" if key == "rim" else "Latest make")
        if not shot:
            continue
        sub = "Team leader" if pick == leader else f"{leader} leads, {fmt(stat(leader, key))}"
        if key == "threes":
            att = sum(1 for r in mine[pick] if r["Three"])
            sub = f"{stat(pick, key) / att:.0%} from three" + ("" if pick == leader else f". {leader} leads")
        out.append({"key": key, "label": label, "value": round(stat(pick, key), 3), "text": fmt(stat(pick, key)),
                    "player": pick, "sub": sub,
                    "shot": {"game": shot["Game"], "x": shot["X"], "y": shot["Y"], "zone": shot["Zone"], "date": shot["Date"]},
                    "caption": caption(shot, lead) if lead != "Latest finish" else caption(shot, "Latest finish").replace("finish at the rim", "at the rim")})
    return out


def build():
    shots = [r for r in load("shots.json")["rows"] if r.get("Zone") and r["Zone"] != "FT"]
    wp = load("winprob.json")["games"]
    stints = load("stints.json")["rows"]
    team = load("team.json")
    games = game_index(team, wp)
    lines = insights(games, shots, wp)
    recent = []
    for gid, m in sorted(games.items(), key=lambda kv: kv[1]["date"], reverse=True):
        if m["us"] is None:
            continue
        recent.append({"game": gid, "date": m["date"], "opp": m["opp"], "site": m["site"], "us": m["us"], "them": m["them"],
                       "won": m["us"] > m["them"], "ot": m["ot"], "quad": m["quad"], "wab": m["wab"], "insight": lines.get(gid, "")})
    out = {"updated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "leaders": leaders(games, shots, wp, stints), "games": recent}
    try:
        old = load("home.json")
    except (OSError, ValueError):
        old = None
    if old and {k: v for k, v in old.items() if k != "updated"} == {k: v for k, v in out.items() if k != "updated"}:
        print("home: no changes")
        return
    with open(OUT_FILE, "w") as f:
        json.dump(out, f, separators=(",", ":"))
    print(f"home: {len(out['leaders'])} leaders, {len(recent)} games")


if __name__ == "__main__":
    build()
