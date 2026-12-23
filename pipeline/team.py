"""Team section data: a fan-made team rating, Nebraska's résumé, projections and matchups.

What it does, all from ESPN's public scoreboard and box scores:
1. Downloads every Division I result and scheduled game this season (one scoreboard
   call per day, cached).
2. Rates every team with the roster model (roster_model.py): points better than an average D-I team
   on a neutral floor.
3. Grades each Nebraska result by opponent strength and site, using the same
   quadrant cutoffs the NCAA uses, applied to this rating's ranks.
4. Simulates the rest of the regular season many times to project Nebraska's record,
   Big Ten finish, end-of-season rating rank, and from that an NCAA bid chance and seed line.
5. Builds four-factor matchups (shooting, turnovers, offensive rebounding, free throws)
   for Nebraska's next opponents from their box scores.

This is a fan-made model. It is not the NET, KenPom or ESPN's BPI.
"""
import datetime as dt
import json
import math
import os
import time
from collections import defaultdict

from update import API, CACHE, TEAM_ID, get_json

OUT_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "data", "team.json")
SB_CACHE = os.path.join(CACHE, "scoreboard")
CAP = 40.0           # margins beyond this don't move the simulated ratings further
CONF_NAMES = {"1": "America East", "2": "ACC", "3": "Atlantic 10", "4": "Big East", "5": "Big Sky", "6": "Big South", "7": "Big Ten",
              "8": "Big 12", "9": "Big West", "10": "CAA", "11": "Conference USA", "12": "Ivy League", "13": "MAAC", "14": "MAC",
              "16": "MEAC", "18": "Missouri Valley", "19": "NEC", "20": "Ohio Valley", "21": "Pac-12", "22": "Patriot League", "23": "SEC",
              "24": "SoCon", "25": "Southland", "26": "SWAC", "27": "Sun Belt", "29": "West Coast", "30": "WAC", "44": "Mountain West",
              "45": "Horizon League", "46": "ASUN", "49": "Summit League", "62": "American"}
NON_DI = "NONDI"
BUBBLE_RANK = 50     # roughly the last at-large spot in a 76-team field, in this rating


def cached(path, url, max_age_h=None):
    """Fetch url into path. max_age_h=None means never refetch once saved."""
    if os.path.exists(path):
        age_h = (time.time() - os.path.getmtime(path)) / 3600
        if max_age_h is None or age_h < max_age_h:
            with open(path) as f:
                return json.load(f)
    d = get_json(url)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(d, f)
    time.sleep(0.3)
    return d


# ---------------------------------------------------------------- data

def load_teams():
    d = cached(os.path.join(CACHE, "teams.json"), f"{API}/teams?groups=50&limit=500", max_age_h=24 * 7)
    teams = {}
    for t in d["sports"][0]["leagues"][0]["teams"]:
        t = t["team"]
        teams[t["id"]] = {"id": t["id"], "name": t.get("location") or t["displayName"], "full": t["displayName"],
                          "abbr": t.get("abbreviation", ""), "color": "#" + (t.get("color") or "8a919c")}
    g = cached(os.path.join(CACHE, "groups.json"), f"{API}/groups?groups=50", max_age_h=24 * 7)
    for conf in (g.get("groups") or [{}])[0].get("children", []):
        for t in conf.get("teams") or []:
            if t["id"] in teams:
                teams[t["id"]]["conf"] = conf.get("abbreviation") or conf.get("name")
    return teams


def season_dates():
    sched = get_json(f"{API}/teams/{TEAM_ID}/schedule")
    dates = sorted(dt.date.fromisoformat(e["date"][:10]) for e in sched.get("events", []))
    start, end = dates[0] - dt.timedelta(days=10), dates[-1]
    out, d = [], start
    while d <= end:
        out.append(d)
        d += dt.timedelta(days=1)
    return out


def load_games(dates):
    today = dt.datetime.now(dt.timezone.utc).date()
    games = {}
    for d in dates:
        tag = d.strftime("%Y%m%d")
        # Days more than two days back are settled; recent and future days are refreshed.
        age = None if d < today - dt.timedelta(days=2) else (3 if d <= today + dt.timedelta(days=1) else 24)
        sb = cached(os.path.join(SB_CACHE, f"{tag}.json"), f"{API}/scoreboard?dates={tag}&groups=50&limit=500", max_age_h=age)
        for e in sb.get("events", []):
            c = e["competitions"][0]
            side = {t["homeAway"]: t for t in c["competitors"]}
            if "home" not in side or "away" not in side:
                continue
            st = c["status"]["type"]
            g = {"id": e["id"], "date": e["date"], "neutral": bool(c.get("neutralSite")), "conf": bool(c.get("conferenceCompetition")),
                 "tourn": (c.get("type") or {}).get("abbreviation") == "TRNMNT",
                 "hconf": side["home"]["team"].get("conferenceId"), "aconf": side["away"]["team"].get("conferenceId"),
                 "hrank": (side["home"].get("curatedRank") or {}).get("current"), "arank": (side["away"].get("curatedRank") or {}).get("current"),
                 "home": side["home"]["team"]["id"], "away": side["away"]["team"]["id"],
                 "final": st.get("completed", False) and st.get("name") == "STATUS_FINAL",
                 "canceled": st.get("name") in ("STATUS_CANCELED", "STATUS_POSTPONED", "STATUS_FORFEIT")}
            if g["final"]:
                g["hs"], g["as"] = int(side["home"].get("score") or 0), int(side["away"].get("score") or 0)
            games[e["id"]] = g
    return [g for g in games.values() if not g["canceled"]]


# ---------------------------------------------------------------- rating

def win_prob(diff, sigma):
    return 0.5 * (1 + math.erf(diff / (sigma * math.sqrt(2))))


def quadrant(rank, site):
    """NCAA quadrant cutoffs (by site), applied to this rating's rank."""
    cut = {"Home": (30, 75, 160), "Neutral": (50, 100, 200), "Away": (75, 135, 240)}[site]
    if rank is None:
        return 4
    return 1 if rank <= cut[0] else 2 if rank <= cut[1] else 3 if rank <= cut[2] else 4


# ---------------------------------------------------------------- box scores and four factors

def four_factors(team_id, game_ids):
    """Season four factors for a team from its box scores: offense and defense."""
    tot = {s: defaultdict(float) for s in ("o", "d")}
    n = 0
    for gid in game_ids:
        d = cached(os.path.join(CACHE, f"{gid}.json"), f"{API}/summary?event={gid}")
        bt = {t["team"]["id"]: {s["name"]: s["displayValue"] for s in t["statistics"]} for t in d.get("boxscore", {}).get("teams", [])}
        if team_id not in bt or len(bt) != 2:
            continue
        opp = [k for k in bt if k != team_id][0]
        try:
            for side, tid, oid in (("o", team_id, opp), ("d", opp, team_id)):
                s, o = bt[tid], bt[oid]
                fgm, fga = map(int, s["fieldGoalsMade-fieldGoalsAttempted"].split("-"))
                tpm = int(s["threePointFieldGoalsMade-threePointFieldGoalsAttempted"].split("-")[0])
                ftm, fta = map(int, s["freeThrowsMade-freeThrowsAttempted"].split("-"))
                orb, drb_opp = int(s["offensiveRebounds"]), int(o["defensiveRebounds"])
                to = int(s.get("totalTurnovers", s.get("turnovers", 0)))
                pts = 2 * (fgm - tpm) + 3 * tpm + ftm
                T = tot[side]
                T["fgm"] += fgm; T["fga"] += fga; T["tpm"] += tpm; T["ftm"] += ftm; T["fta"] += fta
                T["orb"] += orb; T["drb_opp"] += drb_opp; T["to"] += to; T["pts"] += pts
        except (KeyError, ValueError):
            continue
        n += 1
    out = {"games": n}
    for side, T in tot.items():
        if not T["fga"]:
            continue
        poss = T["fga"] - T["orb"] + T["to"] + 0.475 * T["fta"]
        out[side] = {"eFG": round((T["fgm"] + 0.5 * T["tpm"]) / T["fga"], 4),
                     "TOV": round(T["to"] / poss, 4),
                     "ORB": round(T["orb"] / (T["orb"] + T["drb_opp"]), 4) if T["orb"] + T["drb_opp"] else None,
                     "FTR": round(T["ftm"] / T["fga"], 4),
                     "PPP": round(T["pts"] / poss, 4), "Pace": round(poss / n, 1) if n else None}
    return out


# ---------------------------------------------------------------- main

def build():
    teams = load_teams()
    dates = season_dates()
    games = load_games(dates)
    finals = [g for g in games if g["final"] and (g["home"] in teams or g["away"] in teams)]
    now = dt.datetime.now(dt.timezone.utc)
    future = [g for g in games if not g["final"] and g["date"] > now.isoformat()[:16]
              and (g["home"] in teams or g["away"] in teams)]
    # The rating: the roster model (roster_model.py). Rosters and last season's player stats set each team's starting point;
    # every finished game's score, box score, shot locations, scoring timeline and lineups move it from there.
    import roster_model as RM
    start_year = dates[0].year if dates[0].month >= 8 else dates[0].year - 1

    def finished_season(year):
        """Every game of the season that ended in `year`, for building its history file once."""
        d, end, days = dt.date(year - 1, 11, 1), dt.date(year, 4, 10), []
        while d <= end:
            days.append(d); d += dt.timedelta(days=1)
        return RM.season_records(API, [g for g in load_games(days) if g["final"]], teams, str(year))
    records = RM.season_records(API, finals, teams, str(start_year + 1))
    model = RM.RosterModel(records, teams, NON_DI, start_year, finished_season)
    h = model.set_home([g for g in future if g["home"] in teams and g["away"] in teams] or finals)
    ratings, sigma, noise = model.ratings(), model.spread, RM.GAME_NOISE
    n_played = {t: float(model.n_played.get(t, 0)) for t in list(teams) + [NON_DI]}
    pw = model.prior_games
    ranked = sorted([t for t in ratings if t != NON_DI], key=lambda t: -ratings[t])
    rank = {t: i + 1 for i, t in enumerate(ranked)}
    rec = defaultdict(lambda: [0, 0])
    conf_rec = defaultdict(lambda: [0, 0])
    for g in finals:
        hw = g["hs"] > g["as"]
        for t, w in ((g["home"], hw), (g["away"], not hw)):
            rec[t][0 if w else 1] += 1
            if g["conf"]:
                conf_rec[t][0 if w else 1] += 1
    name = lambda t: teams[t]["name"] if t in teams else "Non-D-I"
    # Wins above bubble (WAB) and strength of record (SOR), both from this rating.
    # WAB: wins minus the wins a bubble team (our #50) would expect against the same schedule.
    # SOR here: the same sum against a top-25 team (our #25), ranked. Higher is a better résumé.
    bubble = ratings[ranked[BUBBLE_RANK - 1]] if len(ranked) >= BUBBLE_RANK else 0.0
    top25 = ratings[ranked[24]] if len(ranked) >= 25 else 0.0
    def site_adj(g, home):
        return 0 if g["neutral"] else (h if home else -h)
    def opp_rating(t):
        return ratings.get(t if t in teams else NON_DI, 0)
    wab, sor = defaultdict(float), defaultdict(float)
    for g in finals:
        hw = g["hs"] > g["as"]
        for t, o, home, w in ((g["home"], g["away"], True, hw), (g["away"], g["home"], False, not hw)):
            if t not in teams:
                continue
            adj = site_adj(g, home)
            wab[t] += (1 if w else 0) - win_prob(bubble - opp_rating(o) + adj, sigma)
            sor[t] += (1 if w else 0) - win_prob(top25 - opp_rating(o) + adj, sigma)
    wab_rank = {t: i + 1 for i, t in enumerate(sorted(wab, key=lambda t: -wab[t]))}
    sor_rank = {t: i + 1 for i, t in enumerate(sorted(sor, key=lambda t: -sor[t]))}
    big_ten = [t for t, v in teams.items() if v.get("conf") == "big10"]

    # Résumé
    resume = []
    for g in sorted(finals, key=lambda g: g["date"]):
        if TEAM_ID not in (g["home"], g["away"]):
            continue
        home = g["home"] == TEAM_ID
        opp = g["away"] if home else g["home"]
        site = "Neutral" if g["neutral"] else ("Home" if home else "Away")
        us, them = (g["hs"], g["as"]) if home else (g["as"], g["hs"])
        e_home, _ = model.predict(g["home"], g["away"], g["neutral"], lineups=False, conf=g["conf"])
        exp = e_home if home else -e_home
        resume.append({"date": g["date"], "opp": name(opp), "oppId": opp, "site": site, "us": us, "them": them,
                       "margin": us - them, "won": us > them, "oppRank": rank.get(opp), "oppRating": round(ratings.get(opp if opp in teams else NON_DI, 0), 2),
                       "quad": quadrant(rank.get(opp), site), "expected": round(exp, 1), "conf": g["conf"],
                       "wab": round((1 if us > them else 0) - win_prob(bubble - opp_rating(opp) + site_adj(g, home), sigma), 3)})

    # Full-season and bracket simulation (see bracket.py)
    import bracket
    conf_of = {}
    for g in sorted(games, key=lambda g: g["date"]):
        for t, c in ((g["home"], g.get("hconf")), (g["away"], g.get("aconf"))):
            if t in teams and c:
                conf_of[t] = c

    def prior_w_at(date):          # the roster-based starting point counts the same all season
        return pw
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "geo.json")) as f:
        geo = {t: tuple(v) for t, v in json.load(f)["teams"].items()}
    yale = next((t for t, v in teams.items() if v["name"] == "Yale"), None)
    sims = bracket.run(teams=teams, ids=list(teams) + [NON_DI], nondi=NON_DI, ratings=ratings, n_played=n_played, h=h, sigma=noise,  # game noise only: the sims draw each team's true strength too
                       cap=CAP, finals=finals, future=future, conf_of=conf_of, conf_now=conf_rec, prior_w_at=prior_w_at,
                       team_id=TEAM_ID, big_ten=big_ten, geo=geo, ivy=conf_of.get(yale), wins_now=rec[TEAM_ID][0])
    neb_future = [g for g in future if TEAM_ID in (g["home"], g["away"]) and not g.get("tourn")]
    upcoming = []
    for g in sorted(neb_future, key=lambda g: g["date"]):
        home = g["home"] == TEAM_ID
        opp = g["away"] if home else g["home"]
        site = "Neutral" if g["neutral"] else ("Home" if home else "Away")
        e_home, poss = model.predict(g["home"], g["away"], g["neutral"], conf=g["conf"])
        diff = e_home if home else -e_home
        upcoming.append({"date": g["date"], "opp": name(opp), "oppId": opp, "site": site, "conf": g["conf"],
                         "oppRank": rank.get(opp), "oppRecord": rec.get(opp, [0, 0]), "margin": round(diff, 1),
                         "winProb": round(win_prob(diff, sigma), 3), "quad": quadrant(rank.get(opp), site),
                         "color": teams.get(opp, {}).get("color", "#8a919c"),
                         "bubbleWin": round(win_prob(bubble - opp_rating(opp) + site_adj(g, home), sigma), 3)})

    # Four-factor matchups for the next few opponents
    played_by = defaultdict(list)
    for g in finals:
        played_by[g["home"]].append(g["id"]); played_by[g["away"]].append(g["id"])
    neb_ff = four_factors(TEAM_ID, played_by[TEAM_ID])
    matchups = []
    for u in upcoming[:4]:
        if u["oppId"] not in teams:
            continue
        matchups.append({"opp": u["opp"], "oppId": u["oppId"], "date": u["date"], "site": u["site"],
                         "factors": four_factors(u["oppId"], played_by[u["oppId"]])})

    n = sims["sims"]
    wins_now = rec[TEAM_ID][0]
    b10 = []
    for t in big_ten:
        b10.append({"team": name(t), "id": t, "rating": round(ratings.get(t, 0), 2), "rank": rank.get(t),
                    "confRecord": conf_rec.get(t, [0, 0]),
                    "projConfWins": round(conf_rec.get(t, [0, 0])[0] + sims["b10"][t]["w"], 1),
                    "titleProb": round(sims["b10"][t]["title"], 3), "color": teams[t]["color"]})
    b10.sort(key=lambda x: -x["projConfWins"])
    for u in upcoming:
        u["wabWin"] = round(1 - u["bubbleWin"], 3)
        u["wabLoss"] = round(-u["bubbleWin"], 3)
        u["wab"] = round(u["winProb"] - u["bubbleWin"], 3)
    ranks = sims["predRank"]
    out = {
        "updated": now.isoformat(timespec="seconds"),
        "model": {"name": "roster", "homeCourt": round(h, 2), "preseasonWeight": round(pw, 2), "sigma": round(sigma, 2), "games": len(finals),
                  "modelGames": model.S["n"], "sims": n},
        "nebraska": {"rating": round(ratings[TEAM_ID], 2), "rank": rank[TEAM_ID], "of": len(ranked), "record": rec[TEAM_ID],
                     "confRecord": conf_rec[TEAM_ID], "fourFactors": neb_ff,
                     "wab": round(wab[TEAM_ID], 2), "wabRank": wab_rank.get(TEAM_ID), "sor": round(sor[TEAM_ID], 2), "sorRank": sor_rank.get(TEAM_ID),
                     "wabProjected": round(wab[TEAM_ID] + sum(u["wab"] for u in upcoming), 2),
                     "quadRecord": {q: [sum(1 for r in resume if r["quad"] == q and r["won"]), sum(1 for r in resume if r["quad"] == q and not r["won"])] for q in (1, 2, 3, 4)}},
        "projection": {
            "winsDist": {str(wins_now + k): round(v / n, 4) for k, v in sorted(sims["wins"].items())},
            "confWinsDist": {str(conf_rec[TEAM_ID][0] + k): round(v / n, 4) for k, v in sorted(sims["confWins"].items())},
            "games": len(neb_future), "confGames": sum(1 for g in neb_future if g["conf"]),
            "bidProb": round(sims["bid"], 3), "titleProb": round(sims["title"], 3), "autoBid": round(sims["auto"], 3),
            "seedDist": {**{k: round(v, 4) for k, v in sims["seeds"].items()}, "out": round(1 - sims["bid"], 4)},
            "openingRound": round(sims["opening"], 3),
            "sites": {k: round(v, 4) for k, v in sims["sites"].items()},
            "regions": {k: round(v, 4) for k, v in sims["regions"].items()},
            "reach": {k: round(v, 4) for k, v in sims["reach"].items()},
            "field": [{"team": name(x["id"]), "id": x["id"], "bid": round(x["bid"], 3), "seed": round(x["seed"], 2)} for x in sims["field"][:80]],
            "rankRange": [ranks[int(0.1 * n)], ranks[n // 2], ranks[int(0.9 * n)]],
        },
        "resume": resume, "upcoming": upcoming, "matchups": matchups, "bigTen": b10,
        "top": [{"team": name(t), "id": t, "rank": rank[t], "rating": round(ratings[t], 2), "record": rec.get(t, [0, 0]),
                 "conf": teams[t].get("conf", "")} for t in ranked[:40]],
    }
    # The WAB page: what's banked, what's left, and how final WAB turns into seeds
    wm = sims["road"].pop("wabmap")
    # The simulator scores only the games left; add what's already banked to get season totals.
    base = wab[TEAM_ID]
    wm["table"] = [{**r, "wab": round(r["wab"] + base, 2)} for r in wm["table"]]
    wm["lines"] = {k: round(v + base, 2) for k, v in wm["lines"].items()}
    wp = {"updated": now.isoformat(timespec="seconds"), "sims": n, "sigma": round(noise, 2),
          "ratingSE": round(noise / math.sqrt(n_played.get(TEAM_ID, 0) + pw), 2),
          "banked": round(wab[TEAM_ID], 3), "wabRank": wab_rank.get(TEAM_ID),
          "played": [{"date": r["date"], "opp": r["opp"], "oppId": r["oppId"], "site": r["site"], "us": r["us"], "them": r["them"],
                      "won": r["won"], "wab": r["wab"]} for r in resume],
          "future": [{"date": u["date"], "opp": u["opp"], "oppId": u["oppId"], "site": u["site"], "conf": u["conf"], "winProb": u["winProb"],
                      "margin": u["margin"], "wabWin": u["wabWin"], "wabLoss": u["wabLoss"], "oppRank": u["oppRank"], "color": u["color"],
                      "quad": quadrant(u["oppRank"], u["site"])} for u in upcoming],
          "map": wm, "homeSite": sims["road"]["homeSite"]}
    with open(os.path.join(os.path.dirname(OUT_FILE), "wab.json"), "w") as f:
        json.dump(wp, f, separators=(",", ":"))

    # Every team, for the rankings page
    field = {x["id"]: x for x in sims["field"]}
    rows = []
    I = model.I
    order = lambda vals, rev: {t: k + 1 for k, t in enumerate(sorted(ranked, key=lambda t: (-1 if rev else 1) * vals[I(t)]))}
    off_rank, def_rank, pace_rank = order(model.off, True), order(model.dfn, False), order(model.pace, True)
    for t in ranked:
        f = field.get(t, {})
        rows.append({"id": t, "team": name(t), "conf": CONF_NAMES.get(conf_of.get(t), ""), "record": rec.get(t, [0, 0]),
                     "confRecord": conf_rec.get(t, [0, 0]), "rating": round(ratings[t], 2), "rank": rank[t],
                     "wab": round(wab.get(t, 0), 2), "wabRank": wab_rank.get(t), "sor": round(sor.get(t, 0), 2), "sorRank": sor_rank.get(t),
                     "bid": round(f.get("bid", 0), 3), "seed": round(f["seed"], 1) if f.get("bid", 0) >= 0.01 else None,
                     "off": round(float(model.off[I(t)]), 1), "offRank": off_rank[t], "def": round(float(model.dfn[I(t)]), 1), "defRank": def_rank[t],
                     "pace": round(float(model.pace[I(t)]), 1), "paceRank": pace_rank[t],
                     "shotO": round(float(model.shot_o[I(t)]), 1), "shotD": round(float(model.shot_d[I(t)]), 1),
                     "lineup": round(model.lineup.get(t, 0.0), 1),
                     "color": teams[t]["color"], "abbr": teams[t].get("abbr", "")})
    with open(os.path.join(os.path.dirname(OUT_FILE), "rankings.json"), "w") as f:
        json.dump({"updated": now.isoformat(timespec="seconds"), "sims": n, "avgPace": round(float(model.avg_pace), 1),
                   "avgEff": round(float(sum(model.f[k][2] for k in RM.COMPS)), 1), "teams": rows}, f, separators=(",", ":"))

    # Player WAB: the team's wins above bubble, player by player
    import player_wab
    pw, pw_all = player_wab.build(records, teams, ratings, wab, bubble, ranked[BUBBLE_RANK - 11:BUBBLE_RANK + 10], sigma, h, NON_DI, TEAM_ID,
                     lambda t: CONF_NAMES.get(conf_of.get(t), ""), now.isoformat(timespec="seconds"), float(model.avg_pace))

    # Player profiles: box-score stats with national percentiles, joined with the play-by-play pages
    import profiles
    roster = get_json(f"{API}/teams/{TEAM_ID}/roster")["athletes"]
    profiles.build(records, teams, roster, pw, dict(zip(pw_all["ks"], map(float, pw_all["above"]))), TEAM_ID, now.isoformat(timespec="seconds"))

    # The projected bracket page
    pj = sims["projected"]
    def dress(r):
        t = r["id"]
        return {**r, "team": name(t), "abbr": teams.get(t, {}).get("abbr", ""), "color": teams.get(t, {}).get("color", "#8a919c"),
                "conf": CONF_NAMES.get(conf_of.get(t), ""), "record": rec.get(t, [0, 0]), "rank": rank.get(t)}
    def walk(x):
        if isinstance(x, dict):
            if "id" in x and ("bid" in x or "p" in x):
                x = dress(x)
            return {k: walk(v) for k, v in x.items()}
        if isinstance(x, list):
            return [walk(v) for v in x]
        return x
    proj = {"updated": now.isoformat(timespec="seconds"), "sims": n, **walk(pj)}
    with open(os.path.join(os.path.dirname(OUT_FILE), "projected.json"), "w") as f:
        json.dump(proj, f, separators=(",", ":"))

    # The map's odds: where Nebraska plays in March.
    br = {"sample": False, "sims": n,
          "note": f"From {n:,} simulated seasons and brackets",
          "firstWeekend": {"dates": "March 18 to 21", "sites": [[k, round(v, 3)] for k, v in sims["sites"].items() if v >= 0.005]},
          "regionals": {"dates": "March 25 to 28", "sites": [[bracket.REGIONS[k][0], round(v, 3), k] for k, v in sims["regions"].items() if v >= 0.005]},
          "finalFour": {"city": "Detroit", "p": round(sims["reach"]["Final Four"], 3), "dates": "April 3 and 5"},
          "openingRound": round(sims["opening"], 3), "reach": {k: round(v, 3) for k, v in sims["reach"].items()}}
    road = {"updated": now.isoformat(timespec="seconds"), "sims": n, **sims["road"],
            "seedDist": {**{k: round(v, 4) for k, v in sims["seeds"].items()}, "out": round(1 - sims["bid"], 4)}}
    rpath = os.path.join(os.path.dirname(OUT_FILE), "road.json")
    with open(rpath, "w") as f:
        json.dump(road, f, separators=(",", ":"))
    bpath = os.path.join(os.path.dirname(OUT_FILE), "bracket.json")
    try:
        with open(bpath) as f:
            same = json.load(f) == br
    except (OSError, ValueError):
        same = False
    if not same:
        with open(bpath, "w") as f:
            json.dump(br, f, indent=1)
    try:
        with open(OUT_FILE) as f:
            old = json.load(f)
    except (OSError, ValueError):
        old = None
    if old and {k: v for k, v in old.items() if k != "updated"} == {k: v for k, v in json.loads(json.dumps(out)).items() if k != "updated"}:
        print("team: no changes")
    else:
        with open(OUT_FILE, "w") as f:
            json.dump(out, f, separators=(",", ":"))
    p = out["projection"]
    print(f"team: rating {out['nebraska']['rating']:+.1f} (#{out['nebraska']['rank']}), {len(finals)} games, "
          f"home {h:.1f}, sigma {sigma:.1f}; bid {p['bidProb']:.0%}, B1G title {p['titleProb']:.0%}")


if __name__ == "__main__":
    build()
