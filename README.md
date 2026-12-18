# Nebrasketball Analytics

Fan-made Nebraska men's basketball analytics, rebuilt from every play of the season and refreshed automatically after each game.

- **On/off ratings** (`onoff.html`): Nebraska's points per possession scored and allowed with each player on the floor, for one game or the season, with filters for games and players.
- **Shots & assists** (`shots.html`): a half-court shot map by zone, filterable by who's on or off the floor, shooter and assister; a passer-to-scorer assist network; and shot-mix comparisons.

## How it fits together

```
pipeline/update.py      downloads finished games from ESPN's feed and builds the data files
docs/data/*.json        the data the charts read (committed, so the site is static)
docs/*.html             the site, served by GitHub Pages from the docs/ folder
docs/assets/charts.js   small chart runtime the pages share (data loading, filters, redraws)
docs/assets/site.css    theme: colors, type, spacing
pages/*.html            page bodies; tools/make_pages.py wraps them in the shared header and footer
.github/workflows/      runs the pipeline every 3 hours and commits new data
```

## One-time setup

1. **Settings → Pages:** Source "Deploy from a branch", branch `main`, folder `/docs`. Save.
2. **Settings → Actions → General → Workflow permissions:** choose "Read and write permissions" so the update job can commit data.
3. **Actions → Update data → Run workflow** to run it once by hand.

The site will be at `https://<your-username>.github.io/nebrasketballanalytics/`.

## Working on it locally

```bash
python pipeline/update.py          # fetch new games and rebuild docs/data
python tools/make_pages.py         # after editing anything in pages/
python -m http.server -d docs 8000 # then open http://localhost:8000
```

Needs Python 3.9+ and nothing else.

## How the numbers are built

- **Lineups** start from each game's listed starters and follow every substitution in the play-by-play.
- **Possessions** are FGA − offensive rebounds + turnovers + 0.475 × FTA, counted while a player is on the floor.
- **Season figures** add points and possessions across games before dividing, rather than averaging each game.
- **Checks:** every game is compared with its box score (team shots, free throws, offensive rebounds, turnovers, and player minutes). Mismatches are listed in `docs/data/meta.json` and on the How it works page.

Data: ESPN's public college basketball feed. It isn't an official, documented API and can change without notice. If it breaks, the fetch step in `pipeline/update.py` is the only part to swap, for example for CollegeBasketballData.com.

An unofficial fan project, not affiliated with the University of Nebraska or ESPN.
