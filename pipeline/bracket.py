"""Season and bracket simulator.

Each simulation:
1. Draws every team's true strength around its current rating (more uncertain with fewer games).
2. Plays every remaining regular-season game in date order. After each game both teams'
   ratings move the way a rating system reacts to a result, so an upset loss lowers a team's
   numbers for the rest of that simulated season.
3. Plays every conference tournament; the champion takes the automatic bid.
4. Rebuilds each team's résumé on the final numbers: a predictive rank, wins above bubble
   (WAB) and strength of record (SOR).
5. Selects the 76-team field (32 automatic bids, 44 at-large), builds the seed list and
   places it with the committee's bracketing principles: the top four seed lines go to the
   closest regional and first-weekend sites in seed-list order, the first four teams from a
   conference on the top four lines go to different regions, and same-conference teams are
   kept out of the same first-weekend pod.
6. Plays the tournament.

Nebraska's results across all simulations become its seed, site and advancement odds.
This is a fan model. It approximates the committee with fixed weights; it can't know about
injuries, eye tests or how the committee will treat a given résumé.
"""
import math
from collections import Counter, defaultdict

import numpy as np

SIMS = 8000
MISMATCH_POINTS, MISMATCH_FLOOR = 12.0, 1.0   # 1.0 = no discount for lopsided games, like the rating itself
FIELD, AUTOS = 76, 32
BUBBLE_RANK = 50          # roughly the last at-large team in a 76-team field
TOP25 = 25
# Selection and seeding score: a blend of ranks, lower is better. The committee leans on
# both predictive metrics (NET, KenPom, Torvik, BPI) and résumé metrics (WAB, SOR, quadrants).
W_PRED, W_WAB, W_SOR = 0.4, 0.3, 0.3

# Programs still moving up to Division I, so not yet eligible for the NCAA tournament.
INELIGIBLE = {"2330", "2698", "2385", "2441"}  # Le Moyne, West Georgia, Mercyhurst, New Haven

FIRST_WEEKEND = {
    "Fort Worth": (32.75, -97.33), "Omaha": (41.26, -95.94), "Pittsburgh": (40.44, -79.99), "Spokane": (47.66, -117.43),
    "Charlotte": (35.23, -80.84), "Louisville": (38.25, -85.76), "Minneapolis": (44.98, -93.27), "Sacramento": (38.58, -121.49),
}
REGIONS = {"East": ("New York", (40.75, -73.99)), "Midwest": ("Kansas City", (39.10, -94.58)),
           "South": ("San Antonio", (29.42, -98.49)), "West": ("Los Angeles", (34.05, -118.24))}
HOME_COURT_BAN = {"Omaha": {"156"}, "Louisville": {"97"}}  # Creighton and Louisville play home games in these arenas
# Seed pairs in a region, in bracket order; each pod is two of these games.
FIRST_ROUND = [(1, 16), (8, 9), (5, 12), (4, 13), (6, 11), (3, 14), (7, 10), (2, 15)]
POD_OF_LINE = {1: 1, 16: 1, 8: 1, 9: 1, 4: 4, 13: 4, 5: 4, 12: 4, 3: 3, 14: 3, 6: 3, 11: 3, 2: 2, 15: 2, 7: 2, 10: 2}


def phi(x):
    """Standard normal CDF (Abramowitz and Stegun 7.1.26, error under 2e-7)."""
    z = np.abs(x) / math.sqrt(2)
    t = 1 / (1 + 0.3275911 * z)
    y = 1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * np.exp(-z * z)
    return 0.5 * (1 + np.sign(x) * y)


def miles(a, b):
    (la1, lo1), (la2, lo2) = a, b
    p1, p2 = math.radians(la1), math.radians(la2)
    d = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lo2 - lo1) / 2) ** 2
    return 3959 * 2 * math.asin(math.sqrt(d))


def place_line(group, tids, confs, conf_regions, dist_reg):
    """Regions for one of the top four seed lines: the first four teams from a conference go to
    different regions; within that, each team in seed-list order gets the closest region it can."""
    from itertools import permutations
    regs = list(REGIONS)
    def ok(perm):
        seen = defaultdict(list)
        for c, rg in zip(confs, perm):
            if not c:
                continue
            prior = conf_regions[c] + seen[c]
            if len(prior) < 4 and rg in prior:
                return False
            seen[c].append(rg)
        return True
    perms = [p for p in permutations(regs) if ok(p)] or list(permutations(regs))
    best = min(perms, key=lambda p: tuple(dist_reg[rg][t] for t, rg in zip(tids, p)))
    return dict(zip(group, best))


def build_bracket(field, autos, order_key, ids, conf_ix, dist_reg, dist_site, fixed=None):
    """One bracket from a seed-ordered field (best first): Opening Round pairs, seed lines, regions and
    first-weekend sites for the top four lines, then lines 5-16 by S-curve with conference separation in pods.
    Returns slots (64, in seed-list order), bracket {region: {line: slot}}, site_of {(region, pod line): site},
    region_of, line_of and the regions in order of strength."""
    aq_low = [i for i in field if i in autos][-12:]
    al_low = [i for i in field if i not in autos][-12:]
    partner = {}
    for grp in (aq_low, al_low):
        grp = sorted(grp, key=order_key)
        for k in range(0, len(grp) - 1, 2):
            partner[grp[k]] = grp[k + 1]; partner[grp[k + 1]] = grp[k]
    slots, seen = [], set()
    for i in field:
        if i in seen:
            continue
        if i in partner:
            slots.append((i, partner[i])); seen.update((i, partner[i]))
        else:
            slots.append((i,)); seen.add(i)
    assert len(slots) == 64, len(slots)
    line_of = {}
    for k, sl in enumerate(slots):
        for i in sl:
            line_of[i] = k // 4 + 1

    # Top four lines: closest regional site, then closest first-weekend site, in seed-list order.
    region_of, site_of = {}, {}
    filled = {rg: set() for rg in REGIONS}
    conf_regions = defaultdict(list)
    site_load = Counter()
    placed = {}
    for line in range(1, 5):
        group = [slots[k][0] for k in range((line - 1) * 4, line * 4)]
        if fixed:
            # The projected bracket: regions and sites already chosen as the most likely joint placement
            for i in group:
                rg = fixed["region"][i]; region_of[i] = rg; filled[rg].add(line)
                site_of[(rg, line)] = fixed["site"][i]
            continue
        rg_of = place_line(group, [ids[i] for i in group], [conf_ix[i] for i in group], conf_regions, dist_reg)
        for i in group:
            rg = rg_of[i]; region_of[i] = rg; filled[rg].add(line); conf_regions[conf_ix[i]].append(rg)
        for i in group:
            t = ids[i]; rg = region_of[i]
            so = sorted((st for st in FIRST_WEEKEND if site_load[st] < 2 and t not in HOME_COURT_BAN.get(st, ())), key=lambda st: dist_site[st][t])
            if so:
                st = so[0]
            else:
                # Only this team's home arena is left: trade sites with an earlier team that can play there.
                free = next(x for x in FIRST_WEEKEND if site_load[x] < 2)
                swap = next(k for k, v in placed.items() if v != free and ids[k[2]] not in HOME_COURT_BAN.get(free, ()))
                st = site_of[swap[:2]]
                site_of[swap[:2]] = free; placed[swap] = free
            site_of[(rg, line)] = st; site_load[st] += 1; placed[(rg, line, i)] = st
    # Region strength: by the seed-list spot of each region's 1 seed.
    strong = sorted(REGIONS, key=lambda rg: next(k for k in range(4) if region_of[slots[k][0]] == rg))
    bracket = {rg: {} for rg in REGIONS}
    for k in range(16):
        bracket[region_of[slots[k][0]]][k // 4 + 1] = slots[k]
    for line in range(5, 17):
        group = slots[(line - 1) * 4: line * 4]
        order = strong if line % 2 else strong[::-1]
        assign = dict(zip(order, group))
        # Keep conference mates out of the same pod where a swap on the line fixes it.
        def clash(rg, sl):
            pod = POD_OF_LINE[line]
            mates = [bracket[rg].get(l) for l in POD_OF_LINE if POD_OF_LINE[l] == pod and l != line]
            cs = {conf_ix[j] for m in mates if m for j in m}
            return any(conf_ix[j] in cs and conf_ix[j] for j in sl)
        for rg in order:
            if clash(rg, assign[rg]):
                for other in order:
                    if other != rg and not clash(rg, assign[other]) and not clash(other, assign[rg]):
                        assign[rg], assign[other] = assign[other], assign[rg]
                        break
        for rg, sl in assign.items():
            bracket[rg][line] = sl

    return slots, bracket, site_of, region_of, line_of, strong


def likely_regions(lines, p_reg, conf_ix):
    """Regions for the top four seed lines that make the placement most likely given the simulations:
    maximizes the summed log share of simulations in which each team played in that region. Each line uses each
    region once, and a conference's teams on these lines go to different regions (up to four)."""
    from itertools import permutations
    perms = list(permutations(list(REGIONS)))
    best = [None, -1e18]
    width = 12
    def score(i, rg):
        return math.log(p_reg.get(i, {}).get(rg, 0.0) + 1e-3)
    def go(k, used_conf, acc, total):
        if k == len(lines):
            if total > best[1]:
                best[0], best[1] = dict(acc), total
            return
        opts = []
        for pm in perms:
            ok = True
            for i, rg in zip(lines[k], pm):
                c = conf_ix[i]
                if c and rg in used_conf.get(c, ()) and len(used_conf.get(c, ())) < 4:
                    ok = False; break
            if ok:
                opts.append((sum(score(i, rg) for i, rg in zip(lines[k], pm)), pm))
        opts.sort(key=lambda x: -x[0])
        for sc, pm in opts[:width]:
            uc = {c: list(v) for c, v in used_conf.items()}
            for i, rg in zip(lines[k], pm):
                if conf_ix[i]:
                    uc.setdefault(conf_ix[i], []).append(rg)
                acc[i] = rg
            go(k + 1, uc, acc, total + sc)
    # Try the best dozen orderings per line first (fast), then all of them; None if the rules can't be met.
    for width in (12, 24):
        go(0, {}, {}, 0.0)
        if best[0] is not None:
            break
    return best[0]


def likely_sites(teams16, p_site, ids):
    """First-weekend sites for the top four seed lines (two teams per site, no home arenas) that maximize the summed
    log share of simulations in which each team played there. Solved exactly as an assignment problem."""
    slots = [st for st in FIRST_WEEKEND for _ in range(2)]
    n = len(teams16)
    C = [[(1e6 if ids[i] in HOME_COURT_BAN.get(st, ()) else -math.log(p_site.get(i, {}).get(st, 0.0) + 1e-3)) for st in slots] for i in teams16]
    # Hungarian algorithm (square n x n)
    INF = float("inf"); u = [0.0] * (n + 1); v = [0.0] * (n + 1); p = [0] * (n + 1); way = [0] * (n + 1)
    for i in range(1, n + 1):
        p[0] = i; j0 = 0; minv = [INF] * (n + 1); used = [False] * (n + 1)
        while True:
            used[j0] = True; i0 = p[j0]; delta = INF; j1 = 0
            for j in range(1, n + 1):
                if not used[j]:
                    cur = C[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j] = cur; way[j] = j0
                    if minv[j] < delta:
                        delta = minv[j]; j1 = j
            for j in range(n + 1):
                if used[j]:
                    u[p[j]] += delta; v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]; p[j0] = p[j1]; j0 = j1
            if j0 == 0:
                break
    return {teams16[p[j] - 1]: slots[j - 1] for j in range(1, n + 1)}


def tourney_order(p):
    """Seed order of a standard single-elimination bracket with p (a power of two) slots."""
    order = [1]
    while len(order) < p:
        n = len(order) * 2
        order = [x for s in order for x in (s, n + 1 - s)]
    return order


def run(*, teams, ids, nondi, ratings, n_played, h, sigma, cap, finals, future, conf_of, conf_now,
        prior_w_at, team_id, big_ten, geo, ivy=None, wins_now=0, sims=SIMS, seed=20261221):
    rng = np.random.default_rng(seed)
    T = len(ids)
    ix = {t: i for i, t in enumerate(ids)}
    key = lambda t: ix.get(t, ix[nondi])
    di = np.array([t != nondi for t in ids])
    elig = np.array([t != nondi and t not in INELIGIBLE for t in ids])
    S = sims

    r0 = np.array([ratings.get(t, 0.0) for t in ids])
    n0 = np.array([n_played.get(t, 0) for t in ids], dtype=float)
    w_now = prior_w_at(None)
    se = sigma / np.sqrt(n0 + w_now)
    true = r0[None, :] + rng.standard_normal((S, T)) * se[None, :]
    R = np.tile(r0, (S, 1))
    N = np.tile(n0, (S, 1))
    wins = np.zeros((S, T), dtype=np.int16)
    losses = np.zeros((S, T), dtype=np.int16)
    cwin = np.zeros((S, T), dtype=np.int16)
    played = []  # (a, b, home edge for a, win-for-a array) for the résumé, simulated games only

    # ---- regular season, in date order
    fut = sorted((g for g in future if not g.get("tourn")), key=lambda g: g["date"])
    for g in fut:
        a, b = key(g["home"]), key(g["away"])
        ha = 0.0 if g["neutral"] else h
        m = true[:, a] - true[:, b] + ha + rng.standard_normal(S) * sigma
        win = m > 0
        mc = np.clip(m, -cap, cap)
        exp = R[:, a] - R[:, b] + ha
        d = mc - exp
        # Same weighting as the rating fit: an expected mismatch moves the ratings less.
        gw = np.where(m * exp < 0, 1.0, MISMATCH_FLOOR + (1 - MISMATCH_FLOOR) / (1 + (np.abs(exp) / MISMATCH_POINTS) ** 2))
        w = prior_w_at(g["date"])
        R[:, a] += gw * d / (N[:, a] + w + gw)
        R[:, b] -= gw * d / (N[:, b] + w + gw)
        N[:, a] += gw; N[:, b] += gw
        wins[:, a] += win; losses[:, a] += ~win
        wins[:, b] += ~win; losses[:, b] += win
        if g["conf"]:
            cwin[:, a] += win; cwin[:, b] += ~win
        played.append((a, b, ha, win, g))

    reg_wins, reg_losses = wins.copy(), losses.copy()

    # ---- conference tournaments
    confs = defaultdict(list)
    for t, c in conf_of.items():
        if t in ix and c and t not in INELIGIBLE:
            confs[c].append(ix[t])
    conf_wins_now = np.array([conf_now.get(t, [0, 0])[0] for t in ids])
    auto = {}
    ar = np.arange(S)
    tourney_games = []  # (a array, b array, valid mask, win-for-a array)
    for c, members in confs.items():
        members = np.array(members)
        F = 4 if c == ivy else (len(members) if len(members) <= 16 else 15)
        standing = (conf_wins_now[members][None, :] + cwin[:, members]) + R[:, members] * 1e-3
        order = members[np.argsort(-standing, axis=1)][:, :F]          # S x F, seed 1 first
        P = 1 << (F - 1).bit_length()
        slots = np.full((S, P), -1)
        for pos, sd in enumerate(tourney_order(P)):
            if sd <= F:
                slots[:, pos] = order[:, sd - 1]
        runner = np.full(S, -1)
        while slots.shape[1] > 1:
            x, y = slots[:, 0::2], slots[:, 1::2]
            nxt = np.where(x < 0, y, np.where(y < 0, x, -1))
            both = (x >= 0) & (y >= 0)
            for k in range(x.shape[1]):
                mask = both[:, k]
                if not mask.any():
                    continue
                a, b = np.where(mask, x[:, k], 0), np.where(mask, y[:, k], 0)
                m = true[ar, a] - true[ar, b] + rng.standard_normal(S) * sigma
                win = m > 0
                mc = np.clip(m, -cap, cap)
                d = (mc - (R[ar, a] - R[ar, b])) * mask
                w = prior_w_at("2027-03-10")
                R[ar, a] += d / (N[ar, a] + w + 1)
                R[ar, b] -= d / (N[ar, b] + w + 1)
                N[ar, a] += mask; N[ar, b] += mask
                wins[ar, a] += win & mask; losses[ar, a] += ~win & mask
                wins[ar, b] += ~win & mask; losses[ar, b] += win & mask
                nxt[:, k] = np.where(mask, np.where(win, a, b), nxt[:, k])
                if x.shape[1] == 1:
                    runner = np.where(mask, np.where(win, b, a), runner)
                tourney_games.append((a, b, mask, win))
            slots = nxt
        auto[c] = (slots[:, 0], runner)

    # ---- résumé on final numbers
    Rd = np.where(di[None, :], R, -np.inf)
    srt = -np.sort(-Rd, axis=1)
    bub = srt[:, BUBBLE_RANK - 1]
    top = srt[:, TOP25 - 1]
    wab = np.zeros((S, T)); sor = np.zeros((S, T))

    def add(a, b, ha, win, mask=None):
        mk = 1.0 if mask is None else mask
        ra = R[ar, a] if np.ndim(a) else R[:, a]
        rb = R[ar, b] if np.ndim(b) else R[:, b]
        pa_b, pa_t = phi((bub - rb + ha) / sigma), phi((top - rb + ha) / sigma)
        pb_b, pb_t = phi((bub - ra - ha) / sigma), phi((top - ra - ha) / sigma)
        wa = win.astype(float) if hasattr(win, "astype") else float(win)
        if np.ndim(a):
            np.add.at(wab, (ar, a), (wa - pa_b) * mk); np.add.at(sor, (ar, a), (wa - pa_t) * mk)
            np.add.at(wab, (ar, b), ((1 - wa) - pb_b) * mk); np.add.at(sor, (ar, b), ((1 - wa) - pb_t) * mk)
        else:
            wab[:, a] += wa - pa_b; sor[:, a] += wa - pa_t
            wab[:, b] += (1 - wa) - pb_b; sor[:, b] += (1 - wa) - pb_t

    for g in finals:
        a, b = key(g["home"]), key(g["away"])
        add(a, b, 0.0 if g["neutral"] else h, g["hs"] > g["as"])
    for a, b, ha, win, _ in played:
        add(a, b, ha, win)
    for a, b, mask, win in tourney_games:
        add(a, b, 0.0, win, mask.astype(float))

    def rank(M):
        M = np.where(elig[None, :], M, -np.inf)
        o = np.argsort(-M, axis=1)
        rk = np.empty_like(o)
        rk[ar[:, None], o] = np.arange(T)[None, :] + 1
        return rk
    pred_rank = rank(R)
    score = W_PRED * pred_rank + W_WAB * rank(wab) + W_SOR * rank(sor)

    # ---- per simulation: field, bracket, tournament
    me = ix[team_id]
    dist_reg = {rg: {t: miles(geo[t], ll) if t in geo else 1500 for t in ids if t != nondi} for rg, (_, ll) in REGIONS.items()}
    dist_site = {st: {t: miles(geo[t], ll) if t in geo else 1500 for t in ids if t != nondi} for st, ll in FIRST_WEEKEND.items()}
    conf_ix = np.array([conf_of.get(t) or "" for t in ids], dtype=object)
    out = Counter()
    seeds, sites, regions, reach = Counter(), Counter(), Counter(), Counter()
    field_count, avg_seed = Counter(), defaultdict(float)
    line_count = defaultdict(Counter); team_reach = defaultdict(Counter); auto_count = Counter()  # for the projected bracket
    neb_line = np.zeros(S, dtype=int); neb_best = np.full(S, -1); neb_pos = np.zeros(S, dtype=int)
    neb_site = np.full(S, "", dtype=object); neb_region = np.full(S, "", dtype=object)
    top16 = np.zeros((S, T), dtype=bool)
    site_occ = {st: [()] * S for st in FIRST_WEEKEND}
    reg_occ = {rg: [()] * S for rg in REGIONS}
    opp = defaultdict(Counter); region_one = Counter()
    rounds = ["Field", "First Round", "Second Round", "Sweet 16", "Elite Eight", "Final Four", "Title game", "Champion"]

    for s in range(S):
        sc = score[s]
        autos = set()
        for c, (champ, runner) in auto.items():
            t = champ[s]
            if t < 0:
                continue
            autos.add(int(t)); auto_count[(c, int(t))] += 1
        pool = [i for i in np.argsort(sc) if elig[i] and i not in autos]
        at_large = pool[:FIELD - len(autos)]
        field = sorted(list(autos) + at_large, key=lambda i: sc[i])
        slots, bracket, site_of, region_of, line_of, strong = build_bracket(field, autos, lambda i: sc[i], ids, conf_ix, dist_reg, dist_site)
        for k, sl in enumerate(slots):
            for i in sl:
                field_count[ids[i]] += 1; avg_seed[ids[i]] += k // 4 + 1; line_count[ids[i]][k // 4 + 1] += 1
        for k in range(16):
            top16[s, slots[k][0]] = True
        occ = defaultdict(list)
        for (rg, line), st in site_of.items():
            occ[st].append(bracket[rg][line][0])
        for st in FIRST_WEEKEND:
            site_occ[st][s] = tuple(occ[st])
        for rg in REGIONS:
            reg_occ[rg][s] = tuple(bracket[rg][l][0] for l in range(1, 5))

        # Nebraska's placement
        if me in line_of:
            line = line_of[me]
            rg = next(r for r in REGIONS if me in bracket[r].get(line, ()))
            neb_line[s] = line; neb_region[s] = rg; neb_site[s] = site_of[(rg, POD_OF_LINE[line])]
            neb_pos[s] = field.index(me) + 1
            region_one[bracket[rg][1][0]] += 1
            seeds[line] += 1
            regions[rg] += 1
            sites[site_of[(rg, POD_OF_LINE[line])]] += 1
            if any(me in sl and len(sl) == 2 for sl in slots):
                out["opening"] += 1

        # Tournament
        def play(a, b, rnd):
            m = true[s, a] - true[s, b] + rng.standard_normal() * sigma
            if a == me or b == me:
                opp[rnd][b if a == me else a] += 1
            return a if m > 0 else b
        champs = {}
        best = None
        for rg in REGIONS:
            teams_in = []
            for x, y in FIRST_ROUND:
                for line in (x, y):
                    sl = bracket[rg][line]
                    t = play(sl[0], sl[1], 0) if len(sl) == 2 else sl[0]
                    if len(sl) == 2 and me in sl:
                        best = 0 if t != me else 1
                    teams_in.append(t)
            if me in teams_in and best is None:
                best = 1
            for t in teams_in:
                team_reach[t][1] += 1
            rnd = 1
            while len(teams_in) > 1:
                nxt = [play(teams_in[j], teams_in[j + 1], rnd) for j in range(0, len(teams_in), 2)]
                rnd += 1
                if me in nxt:
                    best = rnd
                for t in nxt:
                    team_reach[t][rnd] += 1
                teams_in = nxt
            champs[rg] = teams_in[0]
        ones = sorted(REGIONS, key=lambda rg: strong.index(rg))
        semi = [play(champs[ones[0]], champs[ones[3]], 5), play(champs[ones[1]], champs[ones[2]], 5)]
        if me in semi:
            best = 6
        winner = play(semi[0], semi[1], 6)
        for t in semi:
            team_reach[t][6] += 1
        team_reach[winner][7] += 1
        if winner == me:
            best = 7
        if best is not None:
            neb_best[s] = best
            for k in range(best + 1):
                reach[rounds[k]] += 1

        out["bid"] += me in line_of
        c = conf_ix[me]
        out["auto"] += (c in auto and auto[c][0][s] == me)

    # ---- the projected bracket: one bracket that sums up the simulations
    mean_score = score.mean(axis=0)
    aq = {}
    for (c, i), k in auto_count.items():
        if c not in aq or k > auto_count[(c, aq[c])]:
            aq[c] = i
    aq_set = set(aq.values())
    pool = sorted((i for i in range(T) if elig[i] and i not in aq_set), key=lambda i: (-field_count[ids[i]], mean_score[i]))
    proj_field = sorted(list(aq_set) + pool[:FIELD - len(aq_set)], key=lambda i: mean_score[i])
    p_slots = build_bracket(proj_field, aq_set, lambda i: mean_score[i], ids, conf_ix, dist_reg, dist_site)[0]
    # Top four lines: place each team where it played most often in the simulations (jointly, within the rules)
    p_reg, p_st = defaultdict(Counter), defaultdict(Counter)
    for rg in REGIONS:
        for occ in reg_occ[rg]:
            for i in occ:
                p_reg[i][rg] += 1 / S
    for st in FIRST_WEEKEND:
        for occ in site_occ[st]:
            for i in occ:
                p_st[i][st] += 1 / S
    top_lines = [[p_slots[k][0] for k in range(l * 4, l * 4 + 4)] for l in range(4)]
    regions_pick = likely_regions(top_lines, p_reg, conf_ix)
    fixed = {"region": regions_pick, "site": likely_sites([i for g in top_lines for i in g], p_st, ids)} if regions_pick else None
    # If no placement meets the rules, fall back to the committee procedure used in each simulation.
    p_slots, p_bracket, p_site, p_region, p_line, p_strong = build_bracket(proj_field, aq_set, lambda i: mean_score[i], ids, conf_ix, dist_reg, dist_site, fixed=fixed)
    if fixed is None:
        fixed = {"region": {i: p_region[i] for g in top_lines for i in g}, "site": {i: p_site[(p_region[i], p_line[i])] for g in top_lines for i in g}}
    site_share = {ids[i]: round(p_st[i].get(st, 0.0), 3) for i, st in fixed["site"].items()}
    region_share = {ids[i]: round(p_reg[i].get(rg, 0.0), 3) for i, rg in fixed["region"].items()}
    p_ones = sorted(REGIONS, key=lambda rg: p_strong.index(rg))
    out_list = [i for i in pool[FIELD - len(aq_set):FIELD - len(aq_set) + 8]]
    at_large_in = [i for i in proj_field if i not in aq_set]
    def team_row(i):
        t = ids[i]; fc = field_count[t]
        return {"id": t, "bid": round(fc / S, 3), "avgSeed": round(avg_seed[t] / fc, 2) if fc else None,
                "auto": i in aq_set, "autoProb": round(max((k for (c, j), k in auto_count.items() if j == i), default=0) / S, 3),
                "lines": {str(l): round(v / S, 3) for l, v in sorted(line_count[t].items()) if v / S >= 0.01},
                "reach": {r: round(team_reach[i][k] / S, 3) for k, r in enumerate(rounds) if k >= 3},
                "score": round(float(mean_score[i]), 1)}
    projected = {
        "siteShare": site_share, "regionShare": region_share,
        "regions": [{"name": rg, "city": REGIONS[rg][0], "strength": p_strong.index(rg) + 1,
                     "pods": [{"site": p_site[(rg, pod_line)], "games": [[{"line": l, "teams": [team_row(i) for i in p_bracket[rg][l]]} for l in (x, y)]
                                                                                   for x, y in FIRST_ROUND if POD_OF_LINE[x] == pod_line]}
                              for pod_line in (1, 4, 3, 2)]}
                    for rg in REGIONS],
        "semis": [[p_ones[0], p_ones[3]], [p_ones[1], p_ones[2]]],
        "openingRound": [{"line": p_line[sl[0]], "region": next(rg for rg in REGIONS if sl in p_bracket[rg].values()),
                          "teams": [team_row(i) for i in sl]} for sl in p_slots if len(sl) == 2],
        "seedList": [team_row(i) for i in proj_field],
        "lastIn": [team_row(i) for i in at_large_in[-4:]][::-1],
        "lastByes": [team_row(i) for i in at_large_in[-16:-12]][::-1],  # the last 12 at-large teams all play in the Opening Round
        "firstOut": [team_row(i) for i in out_list[:4]],
        "nextOut": [team_row(i) for i in out_list[4:8]],
        "title": sorted(({"id": ids[i], "p": round(team_reach[i][7] / S, 3), "f4": round(team_reach[i][5] / S, 3)} for i in range(T) if team_reach[i][7] / S >= 0.005),
                        key=lambda x: -x["p"]),
    }

    # ---- regular season and conference race outputs (Nebraska and the Big Ten)
    b10 = [ix[t] for t in big_ten if t in ix]
    b10_final = conf_wins_now[b10][None, :] + cwin[:, b10]
    top_w = b10_final.max(axis=1, keepdims=True)
    title = (b10_final == top_w)
    res = {
        "sims": S,
        "wins": Counter(reg_wins[:, me].tolist()), "confWins": Counter(cwin[:, me].tolist()),
        "predRank": np.sort(pred_rank[:, me]).tolist(),
        "title": float(title[:, b10.index(me)].mean()) if me in b10 else 0.0,
        "b10": {ids[i]: {"w": float(cwin[:, i].mean()), "title": float(title[:, j].mean())} for j, i in enumerate(b10)},
        "bid": out["bid"] / S, "auto": out["auto"] / S, "opening": out["opening"] / S,
        "seeds": {str(k): v / S for k, v in sorted(seeds.items())},
        "sites": {k: v / S for k, v in sites.most_common()},
        "regions": {k: v / S for k, v in regions.most_common()},
        "reach": {k: reach[k] / S for k in rounds},
        "field": sorted(({"id": t, "bid": field_count[t] / S, "seed": avg_seed[t] / field_count[t]} for t in field_count),
                        key=lambda x: (-x["bid"], x["seed"])),
        "wab": float(np.mean(wab[:, me])), "sor": float(np.mean(sor[:, me])),
        "projected": projected,
    }
    res["road"] = road_summary(ids=ids, teams=teams, me=me, team_id=team_id, geo=geo, played=played, reg_wins=reg_wins[:, me] + wins_now, all_wins=reg_wins,
                               neb_line=neb_line, neb_site=neb_site, neb_region=neb_region, neb_best=neb_best, neb_pos=neb_pos,
                               neb_opps={key(g["away"] if g["home"] == team_id else g["home"]) for g in list(finals) + list(future) if team_id in (g["home"], g["away"])},
                               top16=top16, site_occ=site_occ, reg_occ=reg_occ, opp=opp, region_one=region_one, di=di, conf_ix=conf_ix,
                               r0=r0, h=h, sigma=sigma)
    return res


def road_summary(*, ids, teams, me, team_id, geo, played, reg_wins, all_wins, neb_line, neb_site, neb_region, neb_best, neb_pos,
                 top16, site_occ, reg_occ, opp, region_one, di, conf_ix=None, neb_opps=(), r0=None, h=3.3, sigma=10.5, window_days=14):
    """What the simulations say about how Nebraska gets to each city, and which results help."""
    import datetime as dt
    S = len(neb_line)
    here = geo.get(team_id)
    home_site = min(FIRST_WEEKEND, key=lambda st: miles(here, FIRST_WEEKEND[st])) if here else "Omaha"
    home_region = min(REGIONS, key=lambda rg: miles(here, REGIONS[rg][1])) if here else "Midwest"
    protected = (neb_line >= 1) & (neb_line <= 4)
    Y = {"home": (neb_site == home_site).astype(float), "top4": protected.astype(float),
         "seed": np.where(neb_line > 0, neb_line, 17).astype(float)}
    used = set()
    def tid(i):
        used.add(ids[i]); return ids[i]

    def cond(mask):
        n = int(mask.sum())
        if n < 50:
            return None
        return {"n": n, "seeds": {str(l): round(float(((neb_line == l) & mask).sum() / n), 3) for l in range(1, 17) if ((neb_line == l) & mask).any()},
                "wins": float(np.median(reg_wins[mask]))}

    cities = {}
    for st in FIRST_WEEKEND:
        m = neb_site == st
        c = cond(m) or {}
        # Who holds this site's top-four-seed spots when Nebraska is a top-four seed sent somewhere else
        other = protected & ~m
        blk = Counter()
        for s in np.flatnonzero(other):
            for i in site_occ[st][s]:
                blk[i] += 1
        n_other = max(1, int(other.sum()))
        cities[st] = {"kind": "site", "p": round(float(m.mean()), 4), **c,
                      "blockers": [{"id": tid(i), "share": round(v / n_other, 3)} for i, v in blk.most_common(6) if i != me]}
    for rg, (city, _) in REGIONS.items():
        m = neb_region == rg
        c = cond(m) or {}
        other = protected & ~m
        blk = Counter()
        for s in np.flatnonzero(other):
            for i in reg_occ[rg][s]:
                blk[i] += 1
        n_other = max(1, int(other.sum()))
        cities[city] = {"kind": "region", "region": rg, "p": round(float(m.mean()), 4), **c,
                        "sweet16": round(float((m & (neb_best >= 3)).mean()), 4),
                        "blockers": [{"id": tid(i), "share": round(v / n_other, 3)} for i, v in blk.most_common(6) if i != me]}
    # Who else is headed where: each place's most likely top-four seeds, over every simulation
    places = {**{st: (site_occ[st], neb_site == st, FIRST_WEEKEND[st]) for st in FIRST_WEEKEND},
              **{city: (reg_occ[rg], neb_region == rg, ll) for rg, (city, ll) in REGIONS.items()}}
    holds = {}
    for name, (occ, _, _) in places.items():
        H = holds[name] = np.zeros((S, len(ids)), dtype=bool)
        for s in range(S):
            H[s, list(occ[s])] = True
        p = H.mean(axis=0)
        cities[name]["field"] = [{"id": tid(i), "p": round(float(p[i]), 4)} for i in np.argsort(-p)[:7] if i != me and p[i] >= 0.03][:5]

    # The teams in the way: how often Nebraska, as a top-four seed, gets a place with each other team in it and
    # without. A team counts when it is there often enough to measure and costs Nebraska at least 5 points, 1 point once its odds of being there are counted.
    BLOCK = 0.05
    def nearest(i):
        t = ids[i]
        return min((st for st in FIRST_WEEKEND if t not in HOME_COURT_BAN.get(st, ())), key=lambda st: miles(geo[t], FIRST_WEEKEND[st])) if t in geo else None
    rivals = {}
    n_top = int(protected.sum())
    for name, (_, here_mask, ll) in places.items():
        H = holds[name]
        rows = []
        if n_top >= 400:
            share = H[protected].mean(axis=0); overall = H.mean(axis=0)
            for i in np.flatnonzero(share >= 0.05):
                w, wo = protected & H[:, i], protected & ~H[:, i]
                if i == me or w.sum() < 100 or wo.sum() < 100:
                    continue
                a, b = float(here_mask[w].mean()), float(here_mask[wo].mean())
                if b - a >= BLOCK and (b - a) * share[i] >= 0.01:
                    rows.append({"id": tid(i), "p": round(float(overall[i]), 4), "with": round(a, 4), "without": round(b, 4), "cost": float((b - a) * share[i]),
                                 "mate": bool(conf_ix is not None and conf_ix[i] == conf_ix[me]), "nearest": nearest(i)})
        rows.sort(key=lambda r: -r.pop("cost"))
        flagged = {r["id"] for r in rows}
        for f in cities[name]["field"]:
            f["block"] = f["id"] in flagged
        if name in (home_site, REGIONS[home_region][0]):
            rivals[name] = {"teams": rows[:4], "split": {"top": round(float((here_mask & protected).mean()), 4), "low": round(float((here_mask & ~protected).mean()), 4),
                                                         "crowded": round(float((protected & ~here_mask).mean()), 4), "other": round(float((~protected & ~here_mask).mean()), 4)}}
    cities["Detroit"] = {"kind": "final", "p": round(float((neb_best >= 5).mean()), 4)}

    # What one more win for each team does to Nebraska's odds, holding Nebraska's own results fixed.
    # Pooling a team's games this way is far steadier than splitting the simulations game by game.
    keys = ["home", "top4", "seed"]
    T = len(ids)
    vs_neb = np.zeros((S, T))
    neb_games = []
    for a, b, ha, w, g in played:
        if me in (a, b):
            o = b if a == me else a
            vs_neb[:, o] += (~w if a == me else w)
    X = all_wins.astype(float) - vs_neb            # wins that weren't against Nebraska
    Z = np.stack([np.ones(S), reg_wins.astype(float)], axis=1)
    def resid(M):
        coef, *_ = np.linalg.lstsq(Z, M, rcond=None)
        return M - Z @ coef
    Xr = resid(X)
    beta, beta_se = {}, {}
    for k in keys:
        yr = resid(Y[k])
        sxx = (Xr * Xr).sum(axis=0)
        bk = np.where(sxx > 1e-9, (Xr * yr[:, None]).sum(axis=0) / np.maximum(sxx, 1e-9), 0.0)
        res_var = ((yr[:, None] - Xr * bk[None, :]) ** 2).sum(axis=0) / max(1, S - 3)
        beta[k] = bk; beta_se[k] = np.sqrt(res_var / np.maximum(sxx, 1e-9))
    today = dt.datetime.now(dt.timezone.utc).date()
    end = today + dt.timedelta(days=window_days)
    contender = top16.mean(axis=0) >= 0.02
    relevant = {ids[i]: bool(contender[i] or i in neb_opps) for i in range(len(ids))}
    rows_soon, rows_all = [], []
    for j, (a, b, ha, w, g) in enumerate(played):
        if me in (a, b):
            mine_home = a == me
            won = w if mine_home else ~w
            n1 = int(won.sum())
            tid(b if mine_home else a)
            row = {"date": g["date"], "opp": ids[b if mine_home else a], "site": "Neutral" if g["neutral"] else ("Home" if mine_home else "Away"),
                   "pWin": round(n1 / S, 3)}
            for lab, m in (("win", won), ("loss", ~won)):
                row[lab] = {k: (round(float(Y[k][m].mean()), 4) if m.sum() >= 30 else None) for k in keys}
            neb_games.append(row)
            continue
        if not (di[a] and di[b]):
            continue
        imp = {k: float(beta[k][a] - beta[k][b]) for k in keys}
        z = {k: abs(imp[k]) / max(1e-9, math.hypot(beta_se[k][a], beta_se[k][b])) for k in keys}
        row = {"date": g["date"], "home": ids[a], "away": ids[b], "neutral": g["neutral"], "pHome": round(float(w.mean()), 3),
               "impact": {k: round(v, 4) for k, v in imp.items()}, "z": {k: round(v, 1) for k, v in z.items()}}
        rows_all.append(row)
        if dt.date.fromisoformat(g["date"][:10]) <= end:
            rows_soon.append(row)
    def top(rows, k, n):
        # Rank by how much the result moves Nebraska's odds, favouring games that could go either way.
        stakes = lambda r: abs(r["impact"][k]) * math.sqrt(4 * r["pHome"] * (1 - r["pHome"]))
        # Both results plausible, clearly above simulation noise, and a contender or Nebraska opponent involved.
        live = (r for r in rows if r["z"][k] >= 3.5 and 0.1 <= r["pHome"] <= 0.9 and (relevant[r["home"]] or relevant[r["away"]]))
        return sorted(live, key=lambda r: -stakes(r))[:n]
    rooting = {k: top(rows_soon, k, 10) for k in keys}
    season = {k: top(rows_all, k, 10) for k in keys}
    for rows in list(rooting.values()) + list(season.values()):
        for r in rows:
            used.update((r["home"], r["away"]))

    # Teams to watch: whose wins cost Nebraska the most, per win, with how many games they have left.
    left = Counter()
    for a, b, *_ in played:
        left[a] += 1; left[b] += 1
    watch = []
    for i in range(T):
        if i == me or not di[i] or left[i] == 0 or not contender[i]:  # testing 360+ teams turns up flukes; only contenders can take a spot
            continue
        z = abs(beta["home"][i]) / max(beta_se["home"][i], 1e-9)
        if beta["home"][i] < 0 and z >= 2.5:
            watch.append({"id": ids[i], "home": round(float(beta["home"][i]), 4), "top4": round(float(beta["top4"][i]), 4),
                          "seed": round(float(beta["seed"][i]), 4), "pTop16": round(float(top16[:, i].mean()), 3), "left": int(left[i])})
    watch.sort(key=lambda r: r["home"])
    watch = watch[:8]
    used.update(r["id"] for r in watch)

    # Final regular-season wins against seed line
    ws = sorted(set(reg_wins.tolist()))
    rows = []
    for w in ws:
        m = reg_wins == w
        n = int(m.sum())
        if n < S * 0.005:
            continue
        rows.append({"wins": int(w), "share": round(n / S, 4), "home": round(float(Y["home"][m].mean()), 3),
                     "top4": round(float(Y["top4"][m].mean()), 3), "seed": round(float(Y["seed"][m].mean()), 2),
                     "lines": {str(l): round(float((neb_line[m] == l).mean()), 3) for l in range(1, 13) if (neb_line[m] == l).any()}})

    # Final regular-season WAB, scored the way the site shows it (each game at today's bubble odds),
    # against what each simulated season brought. The WAB page uses this to turn picked results into odds.
    srt = np.sort(r0[di])[::-1]
    bub = srt[BUBBLE_RANK - 1]
    fw = np.zeros(S)
    for a, b, ha, w, g in played:
        if me not in (a, b):
            continue
        mine_home = a == me
        o = b if mine_home else a
        adj = ha if mine_home else -ha
        bw = float(phi(np.array([(bub - r0[o] + adj) / sigma]))[0])
        fw += (w if mine_home else ~w).astype(float) - bw
    step = 0.25
    keys_out = {"seed1_4": protected, "home": neb_site == home_site, "s16": neb_best >= 3, "e8": neb_best >= 4, "f4": neb_best >= 5,
                "champ": neb_best >= 7, "bid": neb_line > 0}
    bins = np.round(fw / step).astype(int)
    table = []
    for k in range(bins.min(), bins.max() + 1):
        m = bins == k
        # Borrow from neighbouring bins until there are enough simulations to say something.
        spread = 0
        while m.sum() < 150 and spread < 12:
            spread += 1
            m = np.abs(bins - k) <= spread
        n = int(m.sum())
        table.append({"wab": round(k * step, 2), "n": n,
                      "seeds": {str(l): round(float((neb_line[m] == l).mean()), 3) for l in range(1, 17) if (neb_line[m] == l).any()},
                      **{key: round(float(v[m].mean()), 3) for key, v in keys_out.items()}})
    lines = {}
    for l in range(1, 11):
        m = neb_line == l
        if m.sum() >= 40:
            lines[str(l)] = round(float(np.mean(fw[m])), 2)
    wabmap = {"step": step, "table": table, "lines": lines, "bubble": round(float(bub), 2)}

    names = ["Opening Round", "First Round", "Second Round", "Sweet 16", "Elite Eight", "Final Four", "Title game"]
    opponents = {}
    for rnd, cnt in sorted(opp.items()):
        opponents[names[rnd]] = [{"id": tid(i), "p": round(v / S, 4)} for i, v in cnt.most_common(5)]
    ones = [{"id": tid(i), "p": round(v / S, 4)} for i, v in region_one.most_common(6) if i != me]
    pos = Counter(neb_pos[neb_pos > 0].tolist())
    info = {t: {"name": teams[t]["name"], "abbr": teams[t].get("abbr", ""), "color": teams[t].get("color", "#8a919c")} for t in used if t in teams}
    return {"homeSite": home_site, "homeRegion": home_region, "homeRegionCity": REGIONS[home_region][0],
            "outcomes": {"home": round(float(Y["home"].mean()), 4), "top4": round(float(Y["top4"].mean()), 4), "seed": round(float(Y["seed"].mean()), 2)},
            "cities": cities, "rivals": rivals, "rooting": {"through": end.isoformat(), **rooting}, "season": season, "nebGames": neb_games,
            "watch": watch, "winsSeed": rows, "opponents": opponents, "regionOne": ones,
            "position": {str(k): round(v / S, 4) for k, v in sorted(pos.items())}, "teams": info, "wabmap": wabmap}

