# Ranked Stats

Brawl Stars ranked stats for two duo partners. GitHub Actions polls both players' battlelogs on a schedule, stores every ranked game permanently, and publishes a static page on GitHub Pages with a tab per player plus a Duo tab.

## How it works

- `.github/workflows/poll.yml` runs `scripts/poll.py` on a schedule.
- Players are listed in `config.json` (`players`). For each one the script fetches `/players/{tag}/battlelog` through RoyaleAPI's proxy (`bsproxy.royaleapi.dev`), keeps games where `battle.type == "soloRanked"`, and appends new ones to `data/players/<TAG>/YYYY-MM.json` (full battle objects, deduplicated by player tag + `battleTime`). One player's fetch failing never stops the other's.
- Cross-fill: a ranked game in one player's store that includes the other player is copied into the other's store too (marked `backfilledFrom`), so duo games are kept even while one fetch is failing.
- Duo games are ranked games where both players were on the same team, merged from both stores and counted once (key: `battleTime` + both tags).
- It then rebuilds `docs/stats.json`, which `docs/index.html` reads.
- Each game in a ranked set is its own battlelog entry, so it counts once.
- Win = `victory`. A draw counts as a game played but not toward win %: win % = wins / (wins + losses).

## Starting totals

Each player in `config.json` can have ranked totals from before tracking started. They cover every game before `cutoff`, and tracked games count only from `cutoff` onward, so nothing is double counted. Edit and push. The site rebuilds on its own.

## What keeps it running

- **60-day inactivity rule:** each run calls the GitHub API to re-enable its own workflow.
- **Heartbeat:** `stats.json` is rewritten at least every 3 hours so "Updated" stays honest. If the page says "Not updated since…" in red, polling has stopped.
- **Failures:** a failed fetch never touches stored battles. Network or server errors are logged and retried next run. After 4 failures in a row (~1 hour), or right away on an auth error (key revoked, proxy IP changed), the run fails and GitHub emails you.
- **Missed games:** the battlelog only holds 25 battles (~1 hour of ranked). If the oldest one fetched is newer than the newest stored, the gap is logged in `data/poll-state.json` and counted on the page.

## If the key stops working

The page shows "last fetch failed" and GitHub emails you. Usually RoyaleAPI's proxy IP changed: create a new key at developer.brawlstars.com with the new IP (see RoyaleAPI's docs or Discord), then update the `BS_API_KEY` secret.

## Local test

```bash
BATTLELOG_DIR=. python3 scripts/poll.py   # reads battlelog-<TAG>.json files
python3 -m http.server 8765 --directory docs
```
