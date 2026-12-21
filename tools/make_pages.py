"""Wraps page bodies in the site's shared header, nav and footer.

Edit a body in pages/, then run:  python tools/make_pages.py
"""
import hashlib, json, os, re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE_NAME = "Nebrasketball Analytics"
NAV = [("onoff.html", "Ratings"), ("shots.html", "Shots"), ("quality.html", "Shot quality"), ("winprob.html", "Win probability"), ("about.html", "Method")]

PAGES = {
    "index.html": dict(title=SITE_NAME, desc="Fan-made Nebraska men's basketball analytics: lineup on/off ratings, shot maps and assist networks, updated after every game.",
                       data={"stints": "data/stints.json", "shots": "data/shots.json", "meta": "data/meta.json"}, params={}),
    "onoff.html": dict(title="On/off ratings", desc="Nebraska's points per possession scored and allowed with each player on the floor, by game or for the season.",
                       data={"stints": "data/stints.json"}, params={"view": "season", "games": [], "gamesSet": False, "players": [], "playersSet": False}),
    "shots.html": dict(title="Shots & assists", desc="Where Nebraska's shots come from by lineup, how efficient each zone is, and who assists whom.",
                       data={"shots": "data/shots.json"}, params={"side": "Nebraska", "shooter": "", "assister": "", "games": [], "gamesSet": False, "onc": [], "offc": []}),
    "quality.html": dict(title="Shot quality", desc="Which Husker shots were the best looks, who takes them, and who makes more than expected.",
                         data={"shots": "data/shots.json"}, params={"player": "", "minFga": 20}),
    "winprob.html": dict(title="Win probability", desc="How Nebraska's win probability moved in every game, and which Huskers moved it most while on the floor.",
                         data={"wp": "data/winprob.json"}, params={"game": "", "player": "", "per40": False}),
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
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'%3E%3Ccircle cx='50' cy='50' r='46' fill='%23d00000'/%3E%3Cpath d='M50 4v92M4 50h92M18 18c18 18 18 46 0 64M82 18c-18 18-18 46 0 64' stroke='%23fff' stroke-width='5' fill='none'/%3E%3C/svg%3E">
<link rel="preload" href="assets/fonts/archivo-latin-wdth-normal.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="assets/site.css?v={v_css}">
<script src="https://cdn.jsdelivr.net/npm/d3@7"></script>
<script>window.SITE = {site};</script>
<script src="assets/charts.js?v={v_js}"></script>
</head>
<body>
<header class="site-header">
  <div class="site-header-inner">
    <a class="site-brand" href="index.html" aria-label="Nebrasketball Analytics, home">
      <svg class="site-brand-mark" viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="8.6" fill="none" stroke="#d00000" stroke-width="1.8"/><path d="M10 1.4v17.2M1.4 10h17.2M4 4.2c3.3 3.2 3.3 8.4 0 11.6M16 4.2c-3.3 3.2-3.3 8.4 0 11.6" fill="none" stroke="#d00000" stroke-width="1.3"/></svg>
      <span class="site-brand-name">Nebrasketball <span>Analytics</span></span>
    </a>
    <nav class="site-nav" aria-label="Main">{nav}<span class="site-nav-bar" aria-hidden="true"></span></nav>
  </div>
</header>
<main class="site-main" id="dash-root">
{body}
</main>
<footer class="site-footer">
  <div class="site-footer-inner">
    <span data-updated="data/meta.json">Data source: ESPN play-by-play</span>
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

for name, p in PAGES.items():
    body = open(os.path.join(ROOT, "pages", name)).read()
    body = re.sub(r'<meta name="dash-[^"]+"[^>]*>\s*', "", body)
    nav = "".join(f'<a href="{href}"' + (' aria-current="page"' if href == name else "") + f">{label}</a>" for href, label in NAV)
    full_title = SITE_NAME if p["title"] == SITE_NAME else f"{p['title']} · {SITE_NAME}"
    html = TEMPLATE.format(full_title=full_title.replace("&", "&amp;"), desc=p["desc"], nav=nav, body=body.strip(),
                           site=json.dumps({"data": p["data"], "params": p["params"]}), v_css=V_CSS, v_js=V_JS)
    with open(os.path.join(ROOT, "docs", name), "w") as f:
        f.write(html)
    print("wrote docs/" + name)
