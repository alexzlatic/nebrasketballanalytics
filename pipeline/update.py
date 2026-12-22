"""Refresh the site's data from ESPN's college basketball feed.

1. Read Nebraska's schedule and download the play-by-play for every finished game
   (cached in pipeline/cache/, which is not committed).
2. Build docs/data/stints.json: one row per Nebraska player per game with on-floor
   seconds, points for and against, and each side's possession inputs.
3. Build docs/data/shots.json: every field-goal attempt with its location, zone,
   shooter, assister and the five Huskers on the floor.
4. Build docs/data/winprob.json: ESPN's win probability after every play, the
   time each Husker was on the floor, each game's biggest swings, and win
   probability added (WPA) while each player was on the court.
5. Add an expected-points value (xPts) to every shot from a simple model fit on
   every shot in Nebraska's games (see fit_shot_model).
6. Write docs/data/meta.json with the games included, the update time and any
   checks that didn't match the box score.
7. Build docs/data/team.json (pipeline/team.py): team ratings, résumé, projections.

Run:  python pipeline/update.py            (uses the cache, fetches new games)
      python pipeline/update.py --refetch  (downloads every game again)
"""
import argparse
import datetime as dt
import json
import math
import os
import sys
import time
import urllib.request
from collections import defaultdict

TEAM_ID = "158"  # Nebraska
API = "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball"
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CACHE = os.path.join(HERE, "cache")
OUT = os.path.join(ROOT, "docs", "data")


# ---------------------------------------------------------------- fetching

def get_json(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "nebrasketball-site/1.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except Exception as e:  # network hiccup: wait and retry
            if i == tries - 1:
                raise
            print(f"retrying {url}: {e}", file=sys.stderr)
            time.sleep(3 * (i + 1))


def finished_games():
    sched = get_json(f"{API}/teams/{TEAM_ID}/schedule")
    games = []
    for e in sched.get("events", []):
        c = e["competitions"][0]
        if c["status"]["type"].get("completed"):
            games.append(e["id"])
    return games


def load_game(gid, refetch=False):
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, f"{gid}.json")
    if refetch or not os.path.exists(path):
        d = get_json(f"{API}/summary?event={gid}")
        with open(path, "w") as f:
            json.dump(d, f)
        time.sleep(0.5)
    with open(path) as f:
        return json.load(f)


# ---------------------------------------------------------------- helpers

def secs_elapsed(period, clock):
    m, s = clock.split(":") if ":" in clock else ("0", clock)
    rem = int(m) * 60 + float(s)
    if period <= 2:
        return (period - 1) * 1200 + 1200 - rem
    return 2400 + (period - 3) * 300 + 300 - rem


def kind(p):
    t = p["type"]["text"]
    if t == "Substitution":
        return "IN" if "subbing in" in p["text"] else "OUT"
    if t == "MadeFreeThrow":
        return "FTA"
    if p.get("shootingPlay"):
        return "FGA"
    if t == "Offensive Rebound":
        return "ORB"
    if "Turnover" in t:
        return "TO"
    return None


def box_players(d):
    out = {}
    for team in d["boxscore"]["players"]:
        tid = team["team"]["id"]
        st = team["statistics"][0]
        for a in st["athletes"]:
            if a.get("didNotPlay") or not a["stats"]:
                continue
            s = dict(zip(st["labels"], a["stats"]))
            fgm, fga = map(int, s["FG"].split("-"))
            ftm, fta = map(int, s["FT"].split("-"))
            out[a["athlete"]["id"]] = dict(team=tid, name=a["athlete"]["displayName"], starter=a.get("starter", False),
                                         min=int(s["MIN"] or 0), fgm=fgm, fga=fga, ftm=ftm, fta=fta,
                                         orb=int(s["OREB"]), to=int(s["TO"]))
    return out


def box_teams(d):
    out = {}
    for t in d["boxscore"]["teams"]:
        st = {s["name"]: s["displayValue"] for s in t["statistics"]}
        out[t["team"]["id"]] = dict(
            fga=int(st["fieldGoalsMade-fieldGoalsAttempted"].split("-")[1]),
            fta=int(st["freeThrowsMade-freeThrowsAttempted"].split("-")[1]),
            orb=int(st.get("offensiveRebounds", 0)),
            to=int(st.get("totalTurnovers", st.get("turnovers", 0))))
    return out


def zone(x, y, three):
    if three:
        if y <= 5:
            return "Left corner 3" if x < 25 else "Right corner 3"
        ang = math.degrees(math.atan2(y, x - 25))
        if ang > 112.5:
            return "Left wing 3"
        if ang < 67.5:
            return "Right wing 3"
        return "Top 3"
    dist = math.hypot(x - 25, y)
    return "Rim" if dist < 4 else ("Short 2" if dist < 14 else "Long 2")


# ---------------------------------------------------------------- one game

def process(d):
    gid = d["header"]["id"]
    comp = d["header"]["competitions"][0]
    teams = {c["homeAway"]: c for c in comp["competitors"]}
    neb_home = teams["home"]["team"]["id"] == TEAM_ID
    opp = teams["away" if neb_home else "home"]
    neb = teams["home" if neb_home else "away"]
    site = "Neutral" if comp.get("neutralSite") else ("Home" if neb_home else "Away")
    game = dict(Game=gid, Date=comp["date"], Opponent=opp["team"]["displayName"], Opp=opp["team"]["abbreviation"],
                Site=site, Result=("W" if neb.get("winner") else "L") + f" {neb['score']}-{opp['score']}")
    box = box_players(d)
    names = {pid: b["name"] for pid, b in box.items()}
    for team in d["boxscore"]["players"]:
        for a in team["statistics"][0]["athletes"]:
            names.setdefault(a["athlete"]["id"], a["athlete"]["displayName"])
    plays = d["plays"]  # ESPN's order
    wp_by_play = {}
    for w in d.get("winprobability") or []:
        h = w.get("homeWinPercentage")
        if h is None:
            continue
        tie = w.get("tiePercentage") or 0
        wp_by_play[w.get("playId")] = h if neb_home else max(0.0, 1 - h - tie)
    series, moments = [], []
    wpa = defaultdict(float)
    intervals = defaultdict(list)
    prev_wp = None

    on = {pid for pid, b in box.items() if b["team"] == TEAM_ID and b["starter"]}
    entered = {pid: 0.0 for pid in on}
    S = defaultdict(lambda: defaultdict(float))
    team_feed = defaultdict(lambda: defaultdict(int))
    shots, warnings = [], []
    prev_t = prev_n = prev_o = 0
    last_period = 2
    for i, p in enumerate(plays):
        per = p["period"]["number"]
        last_period = max(last_period, per)
        t = secs_elapsed(per, p["clock"]["displayValue"])
        ns = p["homeScore"] if neb_home else p["awayScore"]
        os_ = p["awayScore"] if neb_home else p["homeScore"]
        dt_ = max(0.0, t - prev_t)
        for pid in on:
            S[pid]["secs"] += dt_
            S[pid]["pf"] += ns - prev_n
            S[pid]["pa"] += os_ - prev_o
        prev_t, prev_n, prev_o = max(prev_t, t), ns, os_
        wp = wp_by_play.get(p.get("id"))
        if wp is not None:
            if prev_wp is not None:
                delta = wp - prev_wp
                for q in on:
                    wpa[q] += delta
                # Plays logged at the same moment are one swing: ESPN's value can bounce
                # between them (fouls, free throws, dead-ball rebounds), so keep the net change.
                moment = (per, p["clock"]["displayValue"])
                if moments and moments[-1]["key"] == moment:
                    moments[-1]["after"] = wp
                    moments[-1]["plays"].append((delta, p["text"]))
                    moments[-1]["score"] = f"{ns}-{os_}"
                else:
                    moments.append({"key": moment, "t": t, "before": prev_wp, "after": wp, "plays": [(delta, p["text"])],
                                    "score": f"{ns}-{os_}"})
            if series and series[-1][0] == round(t, 1):
                series[-1][1] = round(wp, 3)
            else:
                series.append([round(t, 1), round(wp, 3)])
            prev_wp = wp
        k = kind(p)
        if k is None:
            continue
        team = (p.get("team") or {}).get("id")
        parts = p.get("participants") or []
        pid = parts[0]["athlete"]["id"] if parts else None
        if k in ("IN", "OUT"):
            if team == TEAM_ID and pid:
                if k == "IN" and pid not in on:
                    entered[pid] = t
                elif k == "OUT" and pid in on:
                    intervals[pid].append([round(entered.pop(pid, t)), round(t)])
                (on.add if k == "IN" else on.discard)(pid)
                nxt = plays[i + 1] if i + 1 < len(plays) else None
                if len(on) != 5 and not (nxt and kind(nxt) in ("IN", "OUT")):
                    warnings.append(f"{len(on)} Huskers on the floor after subs at {p['clock']['displayValue']} of period {per}")
            continue
        side = "o" if team == TEAM_ID else "d"
        team_feed[team][k.lower()] += 1
        for q in on:
            S[q][side + k.lower()] += 1
        if k == "FGA":
            c = p.get("coordinate") or {}
            three = "three point" in p["text"]
            made = " makes " in p["text"]
            assisted = "assists)" in p["text"]
            if c.get("x") is None or c["x"] < -100:
                continue
            shots.append({
                "Game": gid, "Date": comp["date"], "Opp": game["Opp"],
                "Side": "Nebraska" if team == TEAM_ID else "Opponent",
                "Shooter": names.get(pid) or p["text"].split(" makes ")[0].split(" misses ")[0],
                "Made": made, "Pts": (3 if three else 2) if made else 0, "Three": three, "Assisted": assisted,
                "Assister": names.get(parts[1]["athlete"]["id"], "") if assisted and len(parts) > 1 else "",
                "Zone": zone(c["x"], c["y"], three), "X": c["x"], "Y": c["y"],
                "Dist": round(math.hypot(c["x"] - 25, c["y"]), 1),
                "On court": "|".join(sorted(names.get(q, q) for q in on)),
            })
    end = 2400 + (last_period - 2) * 300
    for pid in on:
        S[pid]["secs"] += end - prev_t
        intervals[pid].append([round(entered.pop(pid, prev_t)), round(end)])

    # Checks against the box score, at team level (what the on/off numbers depend on).
    bt = box_teams(d)
    for tid, b in bt.items():
        f = team_feed[tid]
        for k in ("fga", "fta", "orb", "to"):
            if f[k] != b[k]:
                who = "Nebraska" if tid == TEAM_ID else game["Opp"]
                warnings.append(f"{who} {k.upper()}: play-by-play {f[k]}, box score {b[k]}")
    for pid, b in box.items():
        if b["team"] == TEAM_ID and abs(S[pid]["secs"] / 60 - b["min"]) > 1.5:
            warnings.append(f"{b['name']} minutes: stints {S[pid]['secs'] / 60:.1f}, box score {b['min']}")

    stints = []
    for pid, b in box.items():
        if b["team"] != TEAM_ID or S[pid]["secs"] == 0:
            continue
        s = S[pid]
        stints.append({**game, "Player": b["name"], "Starter": b["starter"], "Seconds": round(s["secs"]),
                       "NEB pts": int(s["pf"]), "Opp pts": int(s["pa"]),
                       "Off FGA": int(s["ofga"]), "Off ORB": int(s["oorb"]), "Off TO": int(s["oto"]), "Off FTA": int(s["ofta"]),
                       "Def FGA": int(s["dfga"]), "Def ORB": int(s["dorb"]), "Def TO": int(s["dto"]), "Def FTA": int(s["dfta"])})
    swings = []
    for mo in moments:
        net = mo["after"] - mo["before"]
        if abs(net) < 0.01:
            continue
        # describe the moment by the plays that moved it the way it went
        skip = ("subbing", "timeout", "Timeout", "End of", "Jump Ball")
        plays_ = [pl for pl in mo["plays"] if not any(k in pl[1] for k in skip)] or mo["plays"]
        movers = [pl for pl in plays_ if pl[0] * net > 0] or plays_
        top = sorted(movers, key=lambda pl: -abs(pl[0]))[:2]
        texts = []
        for pl in movers:  # keep game order
            if pl in top and pl[1] not in texts:
                texts.append(pl[1])
        swings.append({"t": round(mo["t"]), "period": mo["key"][0], "clock": mo["key"][1], "before": round(mo["before"], 3),
                       "after": round(mo["after"], 3), "delta": round(net, 3), "text": "; ".join(texts[:2]) or movers[0][1],
                       "score": mo["score"]})
    swings.sort(key=lambda w: -abs(w["delta"]))
    wpgame = {**game, "length": end, "periods": last_period, "series": series, "swings": swings[:8],
              "onCourt": {box[pid]["name"]: iv for pid, iv in intervals.items() if pid in box and box[pid]["team"] == TEAM_ID},
              "wpa": {box[pid]["name"]: round(v, 4) for pid, v in wpa.items() if pid in box and box[pid]["team"] == TEAM_ID},
              "seconds": {r["Player"]: r["Seconds"] for r in stints}}
    if not series:
        warnings.append("no win probability in ESPN's feed")
    return game, stints, shots, warnings, wpgame


# ---------------------------------------------------------------- shot model

def logistic_fit(X, y, iters=50, ridge=1e-3):
    """Logistic regression by Newton's method (no dependencies)."""
    k = len(X[0])
    w = [0.0] * k
    for _ in range(iters):
        g = [0.0] * k
        H = [[ridge if i == j else 0.0 for j in range(k)] for i in range(k)]
        for xi, yi in zip(X, y):
            z = sum(a * b for a, b in zip(w, xi))
            pr = 1 / (1 + math.exp(-max(-30, min(30, z))))
            for i in range(k):
                g[i] += (yi - pr) * xi[i]
                for j in range(k):
                    H[i][j] += pr * (1 - pr) * xi[i] * xi[j]
        # solve H * step = g (small system, Gaussian elimination)
        A = [row[:] + [g[i]] for i, row in enumerate(H)]
        for c in range(k):
            piv = max(range(c, k), key=lambda r: abs(A[r][c]))
            A[c], A[piv] = A[piv], A[c]
            for r in range(k):
                if r != c and A[c][c]:
                    f = A[r][c] / A[c][c]
                    A[r] = [a - f * b for a, b in zip(A[r], A[c])]
        step = [A[i][k] / A[i][i] if A[i][i] else 0.0 for i in range(k)]
        w = [a + b for a, b in zip(w, step)]
        if max(abs(x) for x in step) < 1e-8:
            break
    return w


def shot_features(s):
    d = s["Dist"]
    if not s["Three"]:
        # two slopes: the drop-off from the rim (first 6 ft), then the rest of the floor
        return "two", [1.0, min(d, 6.0), max(0.0, d - 6.0)]
    if s["Zone"].endswith("corner 3"):
        return "corner3", [1.0]
    return "break3", [1.0, max(0.0, d - 22)]


def fit_shot_model(shots):
    """Expected FG% from distance: twos (one slope inside 6 ft, another beyond), corner threes
    (a constant) and above-the-break threes (falling with distance past 22 ft).
    Fit on every shot in Nebraska's games, both teams."""
    groups = defaultdict(lambda: ([], []))
    for s in shots:
        g, x = shot_features(s)
        groups[g][0].append(x)
        groups[g][1].append(1 if s["Made"] else 0)
    model = {g: logistic_fit(X, y) for g, (X, y) in groups.items()}
    for s in shots:
        g, x = shot_features(s)
        pr = 1 / (1 + math.exp(-sum(a * b for a, b in zip(model[g], x))))
        s["xFG"] = round(pr, 4)
        s["xPts"] = round(pr * (3 if s["Three"] else 2), 4)
    return {g: [round(v, 6) for v in w] for g, w in model.items()}


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--refetch", action="store_true", help="download every game again")
    args = ap.parse_args()
    ids = finished_games()
    games, stints, shots, checks, wpgames = [], [], [], [], []
    for gid in ids:
        d = load_game(gid, refetch=args.refetch)
        if not d.get("plays"):
            print(f"{gid}: no play-by-play yet, skipping")
            continue
        g, st, sh, w, wg = process(d)
        games.append(g); stints += st; shots += sh; wpgames.append(wg)
        if w:
            checks.append({"Game": gid, "Opp": g["Opp"], "notes": w})
        print(f"{gid} {g['Opp']}: {len(st)} players, {len(sh)} shots" + (f", {len(w)} notes" if w else ""))
    games.sort(key=lambda g: g["Date"])
    wpgames.sort(key=lambda g: g["Date"])
    model = fit_shot_model(shots)
    os.makedirs(OUT, exist_ok=True)
    new = {"stints": {"rows": stints}, "shots": {"rows": shots, "model": model},
           "winprob": {"games": wpgames}}
    meta_path = os.path.join(OUT, "meta.json")
    old_meta = json.load(open(meta_path)) if os.path.exists(meta_path) else {}
    changed = old_meta.get("games") != games or old_meta.get("checks") != checks
    for name, doc in new.items():
        path = os.path.join(OUT, f"{name}.json")
        old = json.load(open(path)) if os.path.exists(path) else None
        if old != doc:
            changed = True
            with open(path, "w") as f:
                json.dump(doc, f, separators=(",", ":"))
    # "updated" is when the data last changed, so a run with no new games changes no file.
    if changed or "updated" not in old_meta:
        now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        with open(meta_path, "w") as f:
            json.dump({"updated": now, "source": "ESPN play-by-play", "games": games, "checks": checks}, f, indent=1)
    print("data changed" if changed else "no changes")
    print(f"{len(games)} games, {len(stints)} player-game rows, {len(shots)} shots")
    try:
        import team  # the team section: ratings, résumé, projections, matchups
        team.build()
        import home  # the home page: leaders and one-line game insights
        home.build()
    except Exception as e:  # keep the player data even if the team model fails
        print(f"team model failed: {e}", file=sys.stderr)
        raise


if __name__ == "__main__":
    main()
