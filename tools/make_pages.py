"""Wraps page bodies in the site's shared header, nav and footer.

Edit a body in pages/, then run:  python tools/make_pages.py
"""
import hashlib, json, os, re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE_NAME = "Nebrasketball Analytics"
# The dock: every section, in the order the chapter arrows walk through the site.
SECTIONS = [
    ("index.html", "Home", "home"),
    ("team.html", "Team", "team"),
    ("road.html", "March", "road"),
    ("roster.html", "Players", "players"),
    ("onoff.html", "Lineups", "lineups"),
    ("shots.html", "Shots", "shots"),
    ("quality.html", "Quality", "quality"),
    ("winprob.html", "Win %", "win"),
]
ICONS = {
    "home": '<path d="M4 11.5 12 5l8 6.5V19a1 1 0 0 1-1 1h-4.5v-5h-5v5H5a1 1 0 0 1-1-1z"/>',
    "team": '<path d="M7 4h10v4a5 5 0 0 1-10 0z"/><path d="M7 6H4.5a2.5 2.5 0 0 0 2.6 3.6M17 6h2.5a2.5 2.5 0 0 1-2.6 3.6M12 13v4M8.5 20h7M10 17h4v3h-4z"/>',
    "lineups": '<circle cx="8" cy="8" r="2.6"/><circle cx="16" cy="8" r="2.6"/><path d="M3.5 19c.6-3 2.4-4.5 4.5-4.5s3.9 1.5 4.5 4.5M11.5 19c.6-3 2.4-4.5 4.5-4.5s3.9 1.5 4.5 4.5"/>',
    "shots": '<path d="M3 20h18"/><path d="M5 20a7 7 0 0 1 14 0"/><circle cx="12" cy="17.6" r="1.1"/><circle cx="7.5" cy="9" r="1.2"/><circle cx="16.5" cy="7.5" r="1.2"/><circle cx="12" cy="11" r="1.2"/>',
    "quality": '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="4.5"/><circle cx="12" cy="12" r="1.3"/>',
    "road": '<path d="M12 21s-6.5-5.6-6.5-11a6.5 6.5 0 0 1 13 0c0 5.4-6.5 11-6.5 11z"/><circle cx="12" cy="10" r="2.4"/>',
    "win": '<path d="M3 14h3.5l2-6 3.5 11 2.5-8 1.5 3H21"/>',
    "players": '<path d="M8 3.5 4.5 5v5.5L6 12v8.5h12V12l1.5-1.5V5L16 3.5a4 4 0 0 1-8 0z"/><path d="M10.5 11.5h2.2v5"/>',
    "method": '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5.5M12 7.6v.2"/>',
}

PAGES = {
    "index.html": dict(title=SITE_NAME, desc="Fan-made Nebraska men's basketball analytics: the season at a glance, wins above bubble, NCAA tournament odds, every shot, and player leaders.",
                       data={"shots": "data/shots.json", "meta": "data/meta.json", "team": "data/team.json", "home": "data/home.json",
                             "usmap": "data/usmap.json", "bracket": "data/bracket.json", "articles": "data/articles.json"}, params={"wab": ""}),
    "onoff.html": dict(title="On/off ratings", desc="Nebraska's points per possession scored and allowed with each player on the floor, by game or for the season.",
                       data={"stints": "data/stints.json"}, params={"view": "season", "games": [], "gamesSet": False, "players": [], "playersSet": False}),
    "shots.html": dict(title="Shots & assists", desc="Where Nebraska's shots come from by lineup, how efficient each zone is, and who assists whom.",
                       data={"shots": "data/shots.json"}, params={"side": "Nebraska", "shooter": "", "assister": "", "games": [], "gamesSet": False, "onc": [], "offc": []}),
    "quality.html": dict(title="Shot quality", desc="Which Husker shots were the best looks, who takes them, and who makes more than expected.",
                         data={"shots": "data/shots.json"}, params={"player": "", "minFga": 20}),
    "winprob.html": dict(title="Win probability", desc="How Nebraska's win probability moved in every game, and which Huskers moved it most while on the floor.",
                         data={"wp": "data/winprob.json"}, params={"game": "", "player": "", "per40": False}),
    "team.html": dict(title="Team", desc="Nebraska's résumé, quality of wins, projected record, NCAA tournament odds and seed line, and upcoming matchups.",
                      data={"team": "data/team.json", "wab": "data/wab.json"}, params={"game": "", "picks": ""}, scripts=["assets/season.js"]),
    "road.html": dict(title="Road to Detroit", desc="Where Nebraska could play in the NCAA tournament, from thousands of simulated seasons: city odds, who's in the way, a rooting guide and likely opponents.",
                      data={"road": "data/road.json", "bracket": "data/bracket.json", "usmap": "data/usmap.json"}, params={"city": "", "out": "home", "view": "site", "place": ""}),
    "wab.html": dict(title="Wins above bubble", desc="Nebraska's projected wins above bubble through Selection Sunday, with seed lines, and a game picker that updates the tournament projection.",
                     data={"wab": "data/wab.json"}, params={"picks": ""}, scripts=["assets/season.js"]),
    "roster.html": dict(title="Players", desc="Nebraska's roster with season stats: box score, shooting and advanced numbers, with a full profile for every Husker.",
                        data={"profiles": "data/profiles.json"}, params={}),
    "player.html": dict(title="Player profile", desc="A Husker's season: box-score stats, national percentiles, shot chart, on/off, passing connections and game log.",
                        data={"profiles": "data/profiles.json"}, params={}),
    "players.html": dict(title="Player WAB", desc="Nebraska's wins above bubble split among its players: what each Husker has been worth, why, and how he ranks nationally.",
                         data={"players": "data/players.json"}, params={"p": "", "list": "nation"}),
    "bracket.html": dict(title="Projected bracket", desc="The projected NCAA tournament bracket, from thousands of simulated seasons: every region, pod and site, the bubble, and each team's seed and Final Four odds.",
                         data={"proj": "data/projected.json"}, params={"region": ""}),
    "rankings.html": dict(title="Rankings", desc="Every Division I team in our rating, wins above bubble and strength of record, with NCAA tournament odds.",
                          data={"rank": "data/rankings.json"}, params={"sort": "rating", "conf": ""}),
    "articles.html": dict(title="Articles", desc="Columns and analysis on Nebraska men's basketball, built on the site's numbers.",
                          data={"articles": "data/articles.json"}, params={}),
    "write.html": dict(title="Writer", desc="Write and publish articles for Nebrasketball Analytics.", data={}, params={},
                       head_extra='<meta name="robots" content="noindex">\n', scripts=["assets/article.js"]),
    "about.html": dict(title="Method", desc="How the Nebrasketball Analytics numbers are built.", data={"meta": "data/meta.json"}, params={}),
}

TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{full_title}</title>
<meta name="description" content="{desc}">
<meta property="og:title" content="{full_title}">
<meta property="og:description" content="{desc}">
{head_extra}<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'%3E%3Ccircle cx='50' cy='50' r='46' fill='%23d00000'/%3E%3Cpath d='M50 4v92M4 50h92M18 18c18 18 18 46 0 64M82 18c-18 18-18 46 0 64' stroke='%23fff' stroke-width='5' fill='none'/%3E%3C/svg%3E">
<link rel="preload" href="assets/fonts/archivo-latin-wdth-normal.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="assets/site.css?v={v_css}">
<script src="https://cdn.jsdelivr.net/npm/d3@7"></script>
<script>window.SITE = {site};</script>
<script>window.SECTIONS = {sections};</script>
<script src="assets/charts.js?v={v_js}"></script>
{scripts}</head>
<body>
<header class="site-header">
  <div class="site-header-inner">
    <a class="site-brand" href="index.html" aria-label="Nebrasketball Analytics, home">
      <svg class="site-brand-mark" viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="8.6" fill="none" stroke="#d00000" stroke-width="1.8"/><path d="M10 1.4v17.2M1.4 10h17.2M4 4.2c3.3 3.2 3.3 8.4 0 11.6M16 4.2c-3.3 3.2-3.3 8.4 0 11.6" fill="none" stroke="#d00000" stroke-width="1.3"/></svg>
      <span class="site-brand-name">Nebrasketball <span>Analytics</span></span>
    </a>
    <span class="site-stamp" data-updated="data/meta.json"></span>
  </div>
</header>
<main class="site-main" id="dash-root">
{body}
</main>
<nav class="dock" aria-label="Sections">
  <div class="dock-sections">{dock}
    <span class="dock-ball" aria-hidden="true"><svg viewBox="0 0 40 40"><circle class="dock-clock" cx="20" cy="20" r="18.5"/><circle class="dock-clock-fill" cx="20" cy="20" r="18.5"/><g class="dock-ball-body"><circle cx="20" cy="20" r="11" fill="#e2591c"/><path d="M20 9v22M9 20h22M12.4 12.4c4.4 4.4 4.4 10.8 0 15.2M27.6 12.4c-4.4 4.4-4.4 10.8 0 15.2" fill="none" stroke="#3a1606" stroke-width="1.1"/></g></svg></span>
  </div>
</nav>
<footer class="site-footer">
  <div class="site-footer-inner">
    <span>Data: ESPN play-by-play and scoreboards</span>
    <span>An unofficial fan project, not affiliated with the University of Nebraska. <a href="about.html">Method</a></span>
  </div>
</footer>
</body>
</html>
"""

def version(rel):
    """Short content hash, so browsers fetch a file again whenever it changes."""
    with open(os.path.join(ROOT, "docs", rel), "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()[:10]


V_CSS, V_JS = version("assets/site.css"), version("assets/charts.js")
V_ART = version("assets/article.js")


def script_tags(paths):
    return "".join(f'<script src="{p}?v={version(p)}"></script>\n' for p in paths)


def dock_html(current):
    return "".join(
        f'\n    <a class="dock-link" href="{href}" data-section="{key}"' + (' aria-current="page"' if href == current or (key == "players" and current == "player.html") else "") +
        f'><svg viewBox="0 0 24 24" aria-hidden="true">{ICONS[key]}</svg><span>{label}</span></a>'
        for href, label, key in SECTIONS)

for name, p in PAGES.items():
    body = open(os.path.join(ROOT, "pages", name)).read()
    body = re.sub(r'<meta name="dash-[^"]+"[^>]*>\s*', "", body)
    dock = dock_html(name)
    sections = json.dumps([{"href": h, "label": l, "key": k} for h, l, k in SECTIONS])
    full_title = SITE_NAME if p["title"] == SITE_NAME else f"{p['title']} · {SITE_NAME}"
    html = TEMPLATE.format(full_title=full_title.replace("&", "&amp;"), desc=p["desc"], dock=dock, sections=sections, body=body.strip(),
                           site=json.dumps({"data": p["data"], "params": p["params"]}), v_css=V_CSS, v_js=V_JS,
                           head_extra=p.get("head_extra", ""), scripts=script_tags(p.get("scripts", [])))
    with open(os.path.join(ROOT, "docs", name), "w") as f:
        f.write(html)
    print("wrote docs/" + name)


# ---------------------------------------------------------------- articles
# Each file in articles/ is one article: a block of settings between --- lines, then the text in Markdown.
# Published articles become docs/articles/<file name>.html and are listed in docs/data/articles.json.
# Drafts (draft: true) are skipped. The writer page (write.html) edits these files through GitHub.
import datetime as _dt, html as _html, sys as _sys

SITE_URL = "https://alexzlatic.github.io/nebrasketballanalytics/"
ART_SRC = os.path.join(ROOT, "articles")
ART_OUT = os.path.join(ROOT, "docs", "articles")
DRAFTS = "--drafts" in _sys.argv   # build drafts too, to look at them locally


def front_matter(text):
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta, m.group(2)


def nice_date(iso):
    try:
        d = _dt.date.fromisoformat(iso[:10])
        return d.strftime("%b %-d, %Y")
    except ValueError:
        return iso


ARTICLE_BODY = """<article class="ar-page">
  <header class="ar-head">
    <a class="ar-back" href="articles.html">All articles</a>
    <h1 class="ar-title">{title}</h1>
    {dek}<div class="ar-meta">{by}<span>{date}</span><span>{minutes} min read</span></div>
  </header>
  {hero}<div class="ar-body" id="ar-body"></div>
  <aside class="ar-more" id="ar-more" hidden><h2>More articles</h2></aside>
</article>
<script>window.ARTICLE = {data};</script>
<script>
  Article.render(window.ARTICLE.md, document.getElementById('ar-body'), {{ chapters: true }});
  fetch('data/articles.json', {{ cache: 'no-cache' }}).then((r) => r.json()).then((list) => {{
    const others = list.filter((a) => a.slug !== window.ARTICLE.slug).slice(0, 3);
    if (!others.length) return;
    const box = document.getElementById('ar-more');
    others.forEach((a) => {{
      const l = document.createElement('a'); l.href = a.url;
      const b = document.createElement('b'); b.textContent = a.title; l.appendChild(b);
      const s = document.createElement('span'); s.textContent = a.dateText; l.appendChild(s);
      box.appendChild(l);
    }});
    box.hidden = false;
  }}).catch(() => {{}});
</script>"""


def build_articles():
    os.makedirs(ART_OUT, exist_ok=True)
    listing, built = [], set()
    for fn in sorted(os.listdir(ART_SRC)) if os.path.isdir(ART_SRC) else []:
        if not fn.endswith(".md") or fn.startswith("_"):
            continue
        slug = fn[:-3]
        meta, body = front_matter(open(os.path.join(ART_SRC, fn), encoding="utf-8").read())
        if meta.get("draft", "").lower() == "true" and not DRAFTS:
            continue
        title = meta.get("title") or slug.replace("-", " ").capitalize()
        dek, author, date = meta.get("dek", ""), meta.get("author", ""), meta.get("date", "")[:10]
        image, cap = meta.get("image", ""), meta.get("imageCaption", "")
        words = len([w for w in re.sub(r"```.*?```|\[\[.*?\]\]", " ", body, flags=re.S).split() if re.search(r"\w", w)])
        minutes = max(1, round(words / 230))
        e = _html.escape
        hero = ""
        if image:
            hero = (f'<figure class="ar-hero"><img src="{e(image)}" alt="{e(meta.get("imageAlt", cap))}" fetchpriority="high">'
                    + (f"<figcaption>{e(cap)}</figcaption>" if cap else "") + "</figure>\n  ")
        page_body = ARTICLE_BODY.format(
            title=e(title), dek=f'<p class="ar-dek">{e(dek)}</p>\n    ' if dek else "",
            by=f"<span>By <b>{e(author)}</b></span>" if author else "", date=e(nice_date(date)), minutes=minutes, hero=hero,
            data=json.dumps({"slug": slug, "md": body}).replace("</", "<\\/"))
        url = f"articles/{slug}.html"
        rev = hashlib.sha1(open(os.path.join(ART_SRC, fn), "rb").read()).hexdigest()[:12]
        head = (f'<base href="../">\n<link rel="canonical" href="{SITE_URL}{url}">\n<meta property="og:type" content="article">\n'
                f'<meta property="og:url" content="{SITE_URL}{url}">\n<meta name="article-rev" content="{rev}">\n'
                + (f'<meta property="og:image" content="{SITE_URL}{e(image)}">\n<meta name="twitter:card" content="summary_large_image">\n' if image else ""))
        out = TEMPLATE.format(full_title=e(title) + " · " + SITE_NAME, desc=e(dek or title), dock=dock_html(None),
                              sections=json.dumps([{"href": h, "label": l, "key": k} for h, l, k in SECTIONS]), body=page_body,
                              site=json.dumps({"data": {}, "params": {}}), v_css=V_CSS, v_js=V_JS, head_extra=head,
                              scripts=script_tags(["assets/article.js"]))
        with open(os.path.join(ART_OUT, slug + ".html"), "w", encoding="utf-8") as f:
            f.write(out)
        built.add(slug + ".html")
        listing.append({"slug": slug, "url": url, "title": title, "dek": dek, "author": author, "date": date,
                        "dateText": nice_date(date), "image": image, "imageAlt": meta.get("imageAlt", cap), "minutes": minutes})
        print("wrote docs/" + url)
    # An article that was deleted or turned back into a draft comes off the site.
    for fn in os.listdir(ART_OUT):
        if fn.endswith(".html") and fn not in built:
            os.remove(os.path.join(ART_OUT, fn))
            print("removed docs/articles/" + fn)
    listing.sort(key=lambda a: (a["date"], a["slug"]), reverse=True)
    with open(os.path.join(ROOT, "docs", "data", "articles.json"), "w") as f:
        json.dump(listing, f, indent=1)
    print(f"{len(listing)} published article(s)")


build_articles()
