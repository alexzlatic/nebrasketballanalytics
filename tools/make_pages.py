"""Wraps page bodies in the site's shared header, nav and footer.

Edit a body in pages/, then run:  python tools/make_pages.py
"""
import json, os, re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE_NAME = "Nebrasketball Analytics"
NAV = [("index.html", "Home"), ("onoff.html", "On/off ratings"), ("shots.html", "Shots &amp; assists"), ("about.html", "How it works")]

PAGES = {
    "index.html": dict(title=SITE_NAME, desc="Fan-made Nebraska men's basketball analytics: lineup on/off ratings, shot maps and assist networks, updated after every game.",
                       data={"stints": "data/stints.json", "meta": "data/meta.json"}, params={}),
    "onoff.html": dict(title="On/off ratings", desc="Nebraska's points per possession scored and allowed with each player on the floor, by game or for the season.",
                       data={"stints": "data/stints.json"}, params={"view": "season", "games": [], "gamesSet": False, "players": [], "playersSet": False}),
    "shots.html": dict(title="Shots & assists", desc="Where Nebraska's shots come from by lineup, how efficient each zone is, and who assists whom.",
                       data={"shots": "data/shots.json"}, params={"side": "Nebraska", "shooter": "", "assister": "", "games": [], "gamesSet": False, "onc": [], "offc": []}),
    "about.html": dict(title="How it works", desc="How the Nebrasketball Analytics numbers are built.", data={"meta": "data/meta.json"}, params={}),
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
<link rel="stylesheet" href="assets/site.css">
<script src="https://cdn.jsdelivr.net/npm/d3@7"></script>
<script>window.SITE = {site};</script>
<script src="assets/charts.js"></script>
</head>
<body>
<header class="site-header">
  <div class="site-header-inner">
    <a class="site-brand" href="index.html"><b>Nebrasketball</b> Analytics</a>
    <nav class="site-nav" aria-label="Main">{nav}</nav>
  </div>
</header>
<main class="site-main" id="dash-root">
{body}
</main>
<footer class="site-footer">
  <div class="site-footer-inner">
    <span data-updated="data/meta.json">Data source: ESPN play-by-play</span>
    <span>An unofficial fan project, not affiliated with the University of Nebraska. <a href="about.html">How it works</a></span>
  </div>
</footer>
</body>
</html>
"""

for name, p in PAGES.items():
    body = open(os.path.join(ROOT, "pages", name)).read()
    body = re.sub(r'<meta name="dash-[^"]+"[^>]*>\s*', "", body)
    nav = "".join(f'<a href="{href}"' + (' aria-current="page"' if href == name else "") + f">{label}</a>" for href, label in NAV)
    full_title = SITE_NAME if p["title"] == SITE_NAME else f"{p['title']} · {SITE_NAME}"
    html = TEMPLATE.format(full_title=full_title.replace("&", "&amp;"), desc=p["desc"], nav=nav, body=body.strip(),
                           site=json.dumps({"data": p["data"], "params": p["params"]}))
    with open(os.path.join(ROOT, "docs", name), "w") as f:
        f.write(html)
    print("wrote docs/" + name)
