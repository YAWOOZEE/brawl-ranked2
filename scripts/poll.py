#!/usr/bin/env python3
"""Fetch each player's battlelog, permanently store new ranked games, and rebuild docs/stats.json.

Players come from config.json ("players"). Each player's battles live in data/players/<TAG>/.

Safety rules:
- Stored battles are only ever added to, never removed or overwritten with less data.
- A failed or malformed fetch changes nothing except that player's error status;
  other players are still fetched and stored.
- Transient failures exit 0. Auth errors, and repeated failures, exit 1 so GitHub emails you.

Env vars:
  BS_API_KEY      API key (required unless BATTLELOG_DIR is set)
  BS_API_BASE     default https://bsproxy.royaleapi.dev/v1
  BATTLELOG_DIR   local testing: read battlelog-<TAG>.json files from this folder instead of
                  the API (a missing file behaves like a failed fetch for that player)
"""
import bisect
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config.json"
LEGACY_BATTLE_DIR = ROOT / "data" / "battles"   # single-player layout, migrated automatically
PLAYERS_DIR = ROOT / "data" / "players"
NAMES = ROOT / "data" / "players.json"
BRAWLERS = ROOT / "data" / "brawlers.json"
STATE = ROOT / "data" / "poll-state.json"
STATS = ROOT / "docs" / "stats.json"
CARDS = ROOT / "cards.json"
BATTLES = ROOT / "docs" / "battles.json"
META_DIR = ROOT / "data" / "meta"
META_STATE = META_DIR / "state.json"
META_OUT = ROOT / "docs" / "meta.json"
DRAFT_CONFIG = ROOT / "docs" / "draft-config.json"
ELO = ROOT / "data" / "elo.json"           # ranked points history (Session Wrapped)
SITE_SEASON, SITE_START = "51", "2026-11-29T03:27:49Z"  # the season running when the site went up
RANKED_OUT = ROOT / "docs" / "ranked.json"  # last rank seen in each ranked season (Brawl Pets season eggs)

API_BASE = os.environ.get("BS_API_BASE", "https://bsproxy.royaleapi.dev/v1").rstrip("/")
RANKED_TYPE = "soloRanked"
RESULTS = ("victory", "defeat", "draw")
HEARTBEAT = timedelta(hours=3)   # rewrite stats.json at least this often so "last checked" stays fresh
FAIL_ALERT_AT = 4                # consecutive failures (~1 hour) before failing the run
FAIL_ALERT_EVERY = 48            # then re-alert every ~12 hours, not every run


def log(level, msg):
    if os.environ.get("GITHUB_ACTIONS"):
        print("::%s::%s" % (level, msg), flush=True)
    else:
        print("[%s] %s" % (level, msg), flush=True)


def now_utc():
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_battle_time(s):
    # API format: 20261129T011254.000Z
    return datetime.strptime(s, "%Y%m%dT%H%M%S.%fZ").replace(tzinfo=timezone.utc)


def parse_iso(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def dumps(obj, compact=False):
    if compact:   # no indentation: much smaller to download
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n"
    return json.dumps(obj, indent=1, ensure_ascii=False, sort_keys=False) + "\n"


def write_if_changed(path, obj, compact=False):
    """Atomic write; returns True if the file content changed."""
    text = dumps(obj, compact)
    try:
        if path.read_text(encoding="utf-8") == text:
            return False
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    return True


def norm_name(name):
    return re.sub(r"[^A-Z0-9]", "", str(name).upper())


def norm_tag(tag):
    return "#" + str(tag).upper().lstrip("#").replace("O", "0")


# ---------- API ----------

class FetchError(Exception):
    def __init__(self, msg, auth=False):
        super().__init__(msg)
        self.auth = auth


def api_get(path, key, attempts=3):
    url = API_BASE + path
    last = None
    for i in range(attempts):
        req = urllib.request.Request(url, headers={
            "Authorization": "Bearer " + key,
            "Accept": "application/json",
            "User-Agent": "ranked-stats-poller",
        })
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:300]
            reason = ""
            try:
                reason = json.loads(body).get("reason", "")
            except Exception:
                pass
            msg = "HTTP %s %s %s" % (e.code, reason, body if not reason else "")
            if e.code in (401, 403):
                # accessDenied / accessDenied.invalidIp: key revoked or proxy IP changed. Retrying won't help.
                raise FetchError(msg.strip(), auth=True)
            if e.code == 404:
                raise FetchError(msg.strip() + " (check playerTag in config.json)", auth=True)
            last = msg.strip()
        except (urllib.error.URLError, TimeoutError, ValueError, OSError) as e:
            last = "%s: %s" % (type(e).__name__, e)
        if i < attempts - 1:
            time.sleep(5 * (i + 1) ** 2)
    raise FetchError(last or "unknown error")


def fetch_battlelog(tag, key):
    local_dir = os.environ.get("BATTLELOG_DIR")
    if local_dir:
        path = Path(local_dir) / ("battlelog-%s.json" % tag.lstrip("#"))
        if not path.exists():
            raise FetchError("local test: %s not found" % path.name)
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = api_get("/players/%s/battlelog" % urllib.parse.quote(tag, safe=""), key)
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise FetchError("Unexpected battlelog shape: %s" % str(data)[:200])
    return items


def refresh_brawlers(key):
    """Official brawler list (id + name) so starting totals for brawlers you haven't
    played since the cutoff still get an icon. Refreshed daily; failures keep the old list."""
    current = read_json(BRAWLERS, {})
    fetched = current.get("fetchedAt")
    if fetched and now_utc() - parse_iso(fetched) < timedelta(days=1):
        return current
    if not key:
        return current
    try:
        data = api_get("/brawlers", key, attempts=2)
        items = [{"id": b["id"], "name": b["name"]} for b in data.get("items", []) if "id" in b and "name" in b]
        if not items:
            raise FetchError("empty brawler list")
        new = {"fetchedAt": iso(now_utc()), "items": sorted(items, key=lambda b: b["id"])}
        write_if_changed(BRAWLERS, new)
        return new
    except FetchError as e:
        log("warning", "Brawler list refresh failed, keeping old list: %s" % e)
        return current


PROFILE_EVERY = timedelta(hours=3)
PROFILE_FIELDS = ("name", "nameColor", "trophies", "highestTrophies", "totalPrestigeLevel", "expLevel", "fameTierName",
                  "rankedRankName", "rankedElo", "highestAllTimeRankedRankName", "highestAllTimeRankedElo")


def profile_summary(prof):
    """The parts of a player's profile the site shows (cards, tab labels)."""
    out = {k: prof.get(k) for k in PROFILE_FIELDS if prof.get(k) is not None}
    icon = (prof.get("icon") or {}).get("id")
    if icon:
        out["icon"] = icon
    # Equipped skin per brawler id (names only; the API has no skin art).
    out["skins"] = {str(b["id"]): (b.get("skin") or {}).get("name") for b in prof.get("brawlers") or []
                    if b.get("id") and (b.get("skin") or {}).get("name")}
    return out


def refresh_names(tags, key):
    """Current in-game names and profile info (tab labels, player cards). Refreshed every few
    hours, or when a player is added; a failed lookup keeps the old data."""
    current = read_json(NAMES, {})
    names = dict(current.get("names") or {})
    profiles = dict(current.get("profiles") or {})
    fetched = current.get("fetchedAt")
    due = (not fetched or now_utc() - parse_iso(fetched) >= PROFILE_EVERY
           or any(t not in names or t not in profiles for t in tags))
    if not due or not key:
        return names, profiles
    ok = False
    for tag in tags:
        try:
            prof = api_get("/players/%s" % urllib.parse.quote(tag, safe=""), key, attempts=2)
            if prof.get("name"):
                names[tag] = prof["name"]
                profiles[tag] = profile_summary(prof)
                ok = True
        except FetchError as e:
            log("warning", "Profile lookup for %s failed, keeping old data: %s" % (tag, e))
    if ok:
        write_if_changed(NAMES, {"fetchedAt": iso(now_utc()), "names": names, "profiles": profiles})
    return names, profiles


def record_seasons(seen):
    """Keep the latest rank seen in each ranked season per player, so the last reading of a
    season is where it ended. Brawl Pets reads docs/ranked.json to give season-end eggs."""
    if not seen:
        return
    data = read_json(RANKED_OUT, {})
    seasons = data.setdefault("seasons", {})
    for tag, r in seen.items():
        seasons.setdefault(tag, {})[str(r["season"])] = {"rank": r["rank"], "elo": r["elo"]}
    data["_help"] = "Latest ranked rank seen in each season, per player. The last reading of a season is where it ended."
    data["current"] = {tag: r["season"] for tag, r in seen.items()}
    # When each season was first seen (games per day this season). Season 51 was already
    # running when the site went up, so it counts from then.
    started = data.setdefault("started", {SITE_SEASON: SITE_START})
    for r in seen.values():
        started.setdefault(str(r["season"]), iso(now_utc()))
    write_if_changed(RANKED_OUT, data)


def season_games(tag, battles):
    """This season's ranked games for a player and when the season started (as tracked).
    The page divides by days since then, so stats.json only changes when games do."""
    data = read_json(RANKED_OUT, {})
    season = (data.get("current") or {}).get(tag)
    since = (data.get("started") or {}).get(str(season)) if season is not None else None
    if not since:
        return None
    t0 = parse_iso(since)
    n = sum(1 for b in battles if parse_battle_time(b["battleTime"]) >= t0 and
            (b.get("battle") or {}).get("result") in RESULTS and find_me(b, tag))
    return {"id": season, "since": since, "games": n}


def record_elo(tags, key, profiles):
    """Ranked points for each player, read every run (one small profile call each). A reading is
    saved only when someone's points changed, so data/elo.json only changes after games.
    Session Wrapped uses it for points gained or lost. A failed lookup is skipped."""
    hist = read_json(ELO, {"points": []})
    points = hist.get("points") or []
    last = {}
    for p in points:
        for t in tags:
            if p.get(t) is not None:
                last[t] = p[t]
    now, seen = {}, {}
    for tag in tags:
        try:
            prof = api_get("/players/%s" % urllib.parse.quote(tag, safe=""), key, attempts=2)
            if isinstance(prof.get("rankedSeasonId"), int) and prof.get("rankedRankName"):
                seen[tag] = {"season": prof["rankedSeasonId"], "rank": prof["rankedRankName"], "elo": prof.get("rankedElo")}
            if isinstance(prof.get("rankedElo"), int):
                now[tag] = prof["rankedElo"]
                if tag in profiles:
                    for k in ("rankedElo", "rankedRankName", "highestAllTimeRankedElo", "highestAllTimeRankedRankName"):
                        if prof.get(k) is not None:
                            profiles[tag][k] = prof[k]
        except FetchError as e:
            log("warning", "Ranked points for %s: lookup failed: %s" % (tag, e))
    record_seasons(seen)
    if now and any(last.get(t) != v for t, v in now.items()):
        points.append(dict({"t": iso(now_utc())}, **now))
        write_if_changed(ELO, {"_help": "Ranked points readings, saved when they change (Session Wrapped).", "points": points})
        log("notice", "Ranked points: %s" % ", ".join("%s %s" % (t, v) for t, v in now.items()))


# ---------- storage ----------

def player_dir(tag):
    return PLAYERS_DIR / tag.lstrip("#")


def month_file(battle_time, tag):
    return player_dir(tag) / ("%s-%s.json" % (battle_time[0:4], battle_time[4:6]))


def load_all_battles(tag):
    battles = []
    d = player_dir(tag)
    if d.exists():
        for p in sorted(d.glob("*.json")):
            battles.extend(read_json(p, []))
    return battles


def migrate_legacy():
    """Move battles from the old single-player data/battles/ into data/players/<TAG>/,
    routed by each record's own "player" tag. Old files are deleted only after every
    record is confirmed present in the new location."""
    if not LEGACY_BATTLE_DIR.exists():
        return
    files = sorted(LEGACY_BATTLE_DIR.glob("*.json"))
    records = [r for p in files for r in read_json(p, [])]
    by_tag = {}
    for r in records:
        by_tag.setdefault(norm_tag(r.get("player", "")), []).append(r)
    for tag, recs in by_tag.items():
        stored = load_all_battles(tag)
        merge_ranked(recs, tag, stored, keep_record=True)
    missing = [r.get("battleTime") for r in records
               if battle_key(r) not in {battle_key(b) for b in load_all_battles(norm_tag(r.get("player", "")))}]
    if missing:
        log("error", "Migration incomplete, keeping data/battles/: %d record(s) not found after move" % len(missing))
        return
    for p in files:
        p.unlink()
    try:
        LEGACY_BATTLE_DIR.rmdir()
    except OSError:
        pass
    log("notice", "Migrated %d stored battles from data/battles/ to data/players/" % len(records))


def battle_key(b):
    return (norm_tag(b.get("player", "")), b.get("battleTime"))


def find_me(item, tag):
    battle = item.get("battle", {})
    for team in battle.get("teams") or []:
        for p in team:
            if norm_tag(p.get("tag", "")) == tag:
                return p
    for p in battle.get("players") or []:
        if norm_tag(p.get("tag", "")) == tag:
            return p
    return None


def enemy_brawlers(item, tag):
    """Brawlers on every team that does NOT contain my tag (each brawler once).
    Returns [] when my team can't be identified, so nothing is miscounted."""
    teams = (item.get("battle") or {}).get("teams") or []
    if not any(norm_tag(p.get("tag", "")) == tag for t in teams for p in t):
        return []
    seen, out = set(), []
    for team in teams:
        if any(norm_tag(p.get("tag", "")) == tag for p in team):
            continue  # my team: never counted
        for p in team:
            br = p.get("brawler") or {}
            key = br.get("id") or br.get("name")
            if key and key not in seen:
                seen.add(key)
                out.append(br)
    return out


def merge_ranked(items, tag, stored, source=None, keep_record=False):
    """Add new ranked games to this player's store. Returns the number added.
    source: tag of the other player whose stored log this came from (cross-fill).
    keep_record: store the record exactly as given (migration of already-stored records)."""
    known = {battle_key(b) for b in stored}
    by_month = {}
    added = 0
    for item in items:
        battle = item.get("battle") or {}
        bt = item.get("battleTime")
        if battle.get("type") != RANKED_TYPE or not bt:
            continue
        if find_me(item, tag) is None:
            log("warning", "Ranked battle %s has no player %s in it; skipped" % (bt, tag))
            continue
        try:
            parse_battle_time(bt)
        except ValueError:
            log("warning", "Unparseable battleTime %r; skipped" % bt)
            continue
        if keep_record:
            rec = dict(item)
        else:
            rec = {k: v for k, v in item.items() if k not in ("player", "backfilledFrom")}
            rec["player"] = tag
            if source:
                rec["backfilledFrom"] = source
        if battle_key(rec) in known:
            continue
        known.add(battle_key(rec))
        by_month.setdefault(month_file(bt, tag), []).append(rec)
        added += 1
    for path, new in by_month.items():
        existing = read_json(path, [])
        merged = existing + new
        merged.sort(key=lambda b: b["battleTime"], reverse=True)
        write_if_changed(path, merged)
        stored.extend(new)
    return added


# ---------- stats ----------

def parse_record(v):
    if isinstance(v, dict):
        return int(v.get("wins", 0)), int(v.get("losses", 0)), int(v.get("draws", 0))
    parts = [int(x) for x in re.findall(r"\d+", str(v))]
    if len(parts) not in (2, 3):
        raise ValueError("expected \"wins-losses\" or \"wins-losses-draws\", got %r" % v)
    return parts[0], parts[1], parts[2] if len(parts) == 3 else 0


def add_damage(row, st):
    """Damage per kill = damage / kills, both taken from the SAME tracked games
    (only games that report both), so pre-tracking kills never dilute it."""
    if isinstance(st.get("damageDealt"), int) and isinstance(st.get("kills"), int):
        row["damage"] += st["damageDealt"]
        row["dmgKills"] += st["kills"]
        row["dmgGames"] += 1


def build_stats(config, battles, brawler_list, tag):
    cutoff = parse_iso(config["cutoff"]) if config.get("cutoff") else None
    rows = {}        # key -> row
    name_index = {}  # normalized name -> key

    def row_for(bid, name):
        key = str(bid) if bid else "name:" + norm_name(name)
        if key not in rows:
            rows[key] = {"id": bid, "name": name, "wins": 0, "losses": 0, "draws": 0, "games": 0, "starPlayers": 0, "starGames": 0,
                         "kills": 0, "deaths": 0, "kdGames": 0,
                         "damage": 0, "dmgKills": 0, "dmgGames": 0}
            name_index[norm_name(name)] = key
        return rows[key]

    id_by_name = {norm_name(b["name"]): b["id"] for b in brawler_list}

    tracked = 0
    matchups = {}  # enemy brawler key -> {id, name, wins, losses, draws, games}; tracked games only
    maps = {}      # map key -> {id, map, mode, modeId, W/L/D/games, brawlers: {key -> my brawler row}}
    maps_skipped = 0
    newest = None
    for b in battles:
        bt = parse_battle_time(b["battleTime"])
        newest = max(newest, bt) if newest else bt
        if cutoff and bt < cutoff:
            continue
        me = find_me(b, tag)
        result = (b.get("battle") or {}).get("result")
        if not me or result not in RESULTS:
            continue
        br = me.get("brawler") or {}
        row = row_for(br.get("id"), br.get("name", "?"))
        id_by_name.setdefault(norm_name(row["name"]), row["id"])
        row[{"victory": "wins", "defeat": "losses", "draw": "draws"}[result]] += 1
        row["games"] += 1
        # Star Player is only set on the deciding game of a set; null otherwise.
        # starGames = games that awarded a Star Player to anyone: the denominator for Star %.
        star = (b.get("battle") or {}).get("starPlayer") or {}
        if star.get("tag"):
            row["starGames"] += 1
            if norm_tag(star["tag"]) == tag:
                row["starPlayers"] += 1
        st = me.get("stats") or {}
        if isinstance(st.get("kills"), int) and isinstance(st.get("deaths"), int):
            row["kills"] += st["kills"]
            row["deaths"] += st["deaths"]
            row["kdGames"] += 1
        add_damage(row, st)
        outcome = {"victory": "wins", "defeat": "losses", "draw": "draws"}[result]
        for eb in enemy_brawlers(b, tag):
            mkey = str(eb.get("id") or "name:" + norm_name(eb.get("name", "?")))
            m = matchups.setdefault(mkey, {"id": eb.get("id"), "name": eb.get("name", "?"),
                                           "wins": 0, "losses": 0, "draws": 0, "games": 0})
            m[outcome] += 1
            m["games"] += 1
        # Map: event.map / event.mode live on the battle entry itself, not inside "battle".
        ev = b.get("event") or {}
        map_name = ev.get("map")
        if map_name:
            mode = ev.get("mode") or (b.get("battle") or {}).get("mode") or "unknown"
            mp_key = str(ev.get("id") or "%s|%s" % (map_name, mode))
            mp = maps.setdefault(mp_key, {"id": ev.get("id"), "map": map_name, "mode": mode,
                                          "modeId": ev.get("modeId"), "wins": 0, "losses": 0,
                                          "draws": 0, "games": 0, "brawlers": {}})
            mp[outcome] += 1
            mp["games"] += 1
            bkey = str(br.get("id") or "name:" + norm_name(br.get("name", "?")))
            mb = mp["brawlers"].setdefault(bkey, {"id": br.get("id"), "name": br.get("name", "?"),
                                                  "wins": 0, "losses": 0, "draws": 0, "games": 0})
            mb[outcome] += 1
            mb["games"] += 1
        else:
            maps_skipped += 1
        tracked += 1

    def starting_row(raw_name, section):
        n = norm_name(raw_name)
        bid = id_by_name.get(n)
        canonical = raw_name
        if bid is None:
            # loose match, e.g. "Ruffs" -> "COLONEL RUFFS"
            cands = [k for k in id_by_name if n and (n in k or k in n)]
            if len(cands) == 1:
                bid = id_by_name[cands[0]]
                n = cands[0]
            else:
                log("warning", "%s: no brawler named %r found (no icon)" % (section, raw_name))
        for b in brawler_list:
            if b["id"] == bid:
                canonical = b["name"]
        key = name_index.get(n) or (str(bid) if bid else None)
        row = rows.get(key) if key else None
        if row is None:
            row = row_for(bid, canonical)
        return row

    starting = 0
    for raw_name, rec in (config.get("startingTotals") or {}).items():
        try:
            w, l, d = parse_record(rec)
        except ValueError as e:
            log("warning", "startingTotals[%r]: %s; ignored" % (raw_name, e))
            continue
        row = starting_row(raw_name, "startingTotals")
        row["wins"] += w
        row["losses"] += l
        row["draws"] += d
        row["games"] += w + l + d
        # Pre-tracking games have no per-game Star Player data. When Star Player counts are
        # given for them, every one of those games is treated as having awarded one
        # (they were mostly pre-Mythic, where each game awards a Star Player).
        if config.get("startingStarPlayers"):
            row["starGames"] += w + l + d
        starting += w + l + d

    starting_stars = 0
    for raw_name, n_stars in (config.get("startingStarPlayers") or {}).items():
        try:
            n_stars = int(n_stars)
        except (TypeError, ValueError):
            log("warning", "startingStarPlayers[%r]: expected a number, got %r; ignored" % (raw_name, n_stars))
            continue
        starting_row(raw_name, "startingStarPlayers")["starPlayers"] += n_stars
        starting_stars += n_stars

    # Starting kills/deaths cover the same pre-cutoff games as startingTotals,
    # so those games count toward kdGames for that brawler.
    starting_games_by_name = {}
    for raw_name, rec in (config.get("startingTotals") or {}).items():
        try:
            starting_games_by_name[norm_name(raw_name)] = sum(parse_record(rec))
        except ValueError:
            pass
    starting_kd_games = 0
    for raw_name, rec in (config.get("startingKD") or {}).items():
        parts = [int(x) for x in re.findall(r"\d+", str(rec))]
        if len(parts) != 2:
            log("warning", "startingKD[%r]: expected \"kills/deaths\", got %r; ignored" % (raw_name, rec))
            continue
        row = starting_row(raw_name, "startingKD")
        n_games = starting_games_by_name.get(norm_name(raw_name), 0)
        if not n_games:
            log("warning", "startingKD[%r]: no matching startingTotals entry" % raw_name)
        row["kills"] += parts[0]
        row["deaths"] += parts[1]
        row["kdGames"] += n_games
        starting_kd_games += n_games

    if maps_skipped:
        log("notice", "Maps: skipped %d ranked game(s) with no map name" % maps_skipped)
    map_rows = []
    for mp in sorted(maps.values(), key=lambda r: (-r["games"], r["map"])):
        mp = dict(mp)
        mp["brawlers"] = sorted(mp["brawlers"].values(), key=lambda r: (-r["games"], r["name"]))
        map_rows.append(mp)

    brawlers = sorted(rows.values(), key=lambda r: (-r["games"], r["name"]))
    totals = {k: sum(r[k] for r in brawlers) for k in ("wins", "losses", "draws", "games", "starPlayers", "starGames")}
    return {
        "player": tag,
        "cutoff": config.get("cutoff"),
        "trackedGames": tracked,
        "startingGames": starting,
        "startingStarPlayers": starting_stars,
        "startingKDGames": starting_kd_games,
        "newestBattle": iso(newest) if newest else None,
        "totals": totals,
        "brawlers": brawlers,
        "matchups": sorted(matchups.values(), key=lambda r: (-r["games"], r["name"])),
        "maps": map_rows,
        "mapsSkipped": maps_skipped,
    }


# ---------- duo ----------

def team_with(item, *tags):
    """The team list containing ALL the given tags, or None if they weren't teammates."""
    for team in (item.get("battle") or {}).get("teams") or []:
        team_tags = {norm_tag(p.get("tag", "")) for p in team}
        if all(t in team_tags for t in tags):
            return team
    return None


def build_duo(a, b, stores):
    """Ranked games where a and b were on the same team, merged from both players'
    stores and counted once per game (key: battleTime + both tags)."""
    seen = set()
    totals = {"wins": 0, "losses": 0, "draws": 0, "games": 0}
    pairs, thirds = {}, {}
    # Per-game averages for each of us and the random third, over these same duo games.
    # "team" is all three of us together: kills/deaths/damage summed over player-games (so
    # per-game values are per player), Star % = games where one of us got Star Player.
    per_game = {k: {"games": 0, "kills": 0, "deaths": 0, "damage": 0, "starPlayers": 0, "starGames": 0}
                for k in (a, b, "third", "team")}
    newest = None
    for item in stores.get(a, []) + stores.get(b, []):
        bt = item.get("battleTime")
        result = (item.get("battle") or {}).get("result")
        team = team_with(item, a, b)
        if not bt or team is None or result not in RESULTS:
            continue
        key = (bt, a, b)
        if key in seen:
            continue
        seen.add(key)
        newest = max(newest, bt) if newest else bt
        outcome = {"victory": "wins", "defeat": "losses", "draw": "draws"}[result]
        totals[outcome] += 1
        totals["games"] += 1
        by_tag = {norm_tag(p.get("tag", "")): p for p in team}
        ba = (by_tag[a].get("brawler") or {})
        bb = (by_tag[b].get("brawler") or {})
        pk = "%s+%s" % (ba.get("id") or ba.get("name"), bb.get("id") or bb.get("name"))
        pr = pairs.setdefault(pk, {"id": ba.get("id"), "name": ba.get("name", "?"),
                                   "id2": bb.get("id"), "name2": bb.get("name", "?"),
                                   "wins": 0, "losses": 0, "draws": 0, "games": 0})
        pr[outcome] += 1
        pr["games"] += 1
        for t, p in by_tag.items():
            st = p.get("stats") or {}
            if all(isinstance(st.get(k), int) for k in ("kills", "deaths", "damageDealt")):
                pg = per_game[t if t in (a, b) else "third"]
                pg["games"] += 1
                pg["kills"] += st["kills"]
                pg["deaths"] += st["deaths"]
                pg["damage"] += st["damageDealt"]
                for k, v in (("games", 1), ("kills", st["kills"]), ("deaths", st["deaths"]),
                             ("damage", st["damageDealt"])):
                    per_game["team"][k] += v
        star_raw = ((item.get("battle") or {}).get("starPlayer") or {}).get("tag")
        if star_raw:
            star_tag = norm_tag(star_raw)
            for t in by_tag:
                pg = per_game[t if t in (a, b) else "third"]
                pg["starGames"] += 1
                pg["starPlayers"] += star_tag == t
            per_game["team"]["starGames"] += 1
            per_game["team"]["starPlayers"] += star_tag in by_tag
        for t, p in by_tag.items():
            if t in (a, b):
                continue  # the random third: whoever else was on our team
            br = p.get("brawler") or {}
            tk = str(br.get("id") or "name:" + norm_name(br.get("name", "?")))
            th = thirds.setdefault(tk, {"id": br.get("id"), "name": br.get("name", "?"),
                                        "wins": 0, "losses": 0, "draws": 0, "games": 0,
                                        "kills": 0, "deaths": 0, "kdGames": 0,
                                        "starPlayers": 0, "starGames": 0,
                                        "damage": 0, "dmgKills": 0, "dmgGames": 0})
            th[outcome] += 1
            th["games"] += 1
            # The third's own kills/deaths in that game (K/D column).
            st = p.get("stats") or {}
            if isinstance(st.get("kills"), int) and isinstance(st.get("deaths"), int):
                th["kills"] += st["kills"]
                th["deaths"] += st["deaths"]
                th["kdGames"] += 1
            add_damage(th, st)
            # Star %: the third's Star Players out of games that awarded one (same rule as ours).
            star_tag = ((item.get("battle") or {}).get("starPlayer") or {}).get("tag")
            if star_tag:
                th["starGames"] += 1
                if norm_tag(star_tag) == t:
                    th["starPlayers"] += 1
    order = lambda r: (-r["games"], r["name"], r.get("name2", ""))
    return {
        "players": [a, b],
        "newestBattle": iso(parse_battle_time(newest)) if newest else None,
        "totals": totals,
        "pairs": sorted(pairs.values(), key=order),
        "thirds": sorted(thirds.values(), key=order),
        "perGame": [dict(per_game[a], who=a), dict(per_game[b], who=b), dict(per_game["third"], who="third"),
                    dict(per_game["team"], who="team", duoGames=totals["games"])],
    }


# ---------- badges ----------
# Each rule looks at one game. Team rules see our duo team; individual rules see one player
# and their team. Rules only fire when every stat they need is present (never estimated).
# Thresholds are mirrored in the badge text on the page (docs/index.html, BADGES).

TEAM_BADGES = ("flawless", "graveyard", "speedrun", "weass", "deathrow", "superteam", "dday")
SOLO_BADGES = ("liability", "onemanarmy", "dmgdealer", "grim", "charity", "alien", "vulture",
               "bark", "sga", "healer", "afk", "heistking", "squatter", "smooth", "tourist")
RECENT_BADGES = 12


def _stat(p, k):
    v = (p.get("stats") or {}).get(k)
    return v if isinstance(v, int) else None


def _mode_stat(p, kind):
    m = (p.get("stats") or {}).get("modeStat") or {}
    return m.get("value") if m.get("type") == kind and isinstance(m.get("value"), int) else None


def _team_sum(team, k):
    vals = [_stat(p, k) for p in team]
    return None if any(v is None for v in vals) else sum(vals)


def team_badges(item, team):
    b = item.get("battle") or {}
    result, dur = b.get("result"), b.get("duration")
    kills, deaths = _team_sum(team, "kills"), _team_sum(team, "deaths")
    out = []
    if result == "victory" and deaths == 0:
        out.append("flawless")
    if kills == 0:
        out.append("graveyard")
    if isinstance(dur, int) and dur < 60:
        out.append("speedrun" if result == "victory" else "weass" if result == "defeat" else None)
    if kills is not None and kills > 20:
        out.append("deathrow")
    return [x for x in out if x]


def solo_badges(item, team, p):
    b = item.get("battle") or {}
    result, mode = b.get("result"), ((item.get("event") or {}).get("mode") or b.get("mode"))
    win = result == "victory"
    k, d, dmg, heal = _stat(p, "kills"), _stat(p, "deaths"), _stat(p, "damageDealt"), _stat(p, "healing")
    tk, td = _team_sum(team, "kills"), _team_sum(team, "deaths")
    out = []
    if td is not None and td >= 3 and d == td:
        out.append("liability")
    if tk is not None and tk >= 3 and k == tk:
        out.append("onemanarmy")
    if dmg is not None and dmg > 100000:
        out.append("dmgdealer")
    if k is not None and d is not None:
        kd = k / max(d, 1)   # same K/D rule as the rest of the site
        if k >= 10 and kd > 2:
            out.append("grim")
        if d >= 8 and kd < 0.5:
            out.append("charity")
    # Alien compares against all players in the game (both teams), not just teammates.
    others = [q for t in (b.get("teams") or []) for q in t if q is not p]
    if win and None not in (k, d, dmg) and others and all(
            None not in (_stat(q, "kills"), _stat(q, "deaths"), _stat(q, "damageDealt")) for q in others):
        if all(dmg > _stat(q, "damageDealt") and k > _stat(q, "kills") and d < _stat(q, "deaths") for q in others):
            out.append("alien")
    if k is not None and d is not None and dmg is not None and k >= 3 and k / max(d, 1) >= 1 and dmg / k < 3000:
        out.append("vulture")
    if k is not None and d is not None and dmg is not None and k >= 2 and k / max(d, 1) >= 1 and dmg / k > 35000:
        out.append("bark")
    star = ((b.get("starPlayer") or {}).get("tag"))
    if result == "defeat" and star and norm_tag(star) == norm_tag(p.get("tag", "")):
        out.append("sga")
    if heal is not None and heal >= 90000:
        out.append("healer")
    if dmg is not None and dmg < 5000:
        out.append("afk")
    safe = _mode_stat(p, "safeDamage")
    if mode == "heist" and safe is not None and safe > 60000:
        out.append("heistking")
    zone = _mode_stat(p, "hotZoneTime")
    if mode == "hotZone" and zone is not None and zone >= 55:
        out.append("squatter")
    if mode == "hotZone" and win and zone is not None and zone <= 5:
        out.append("tourist")
    stars = _mode_stat(p, "bountyStars")
    if mode == "bounty" and win and stars is not None and stars >= 15:
        out.append("smooth")
    return out


def build_badges(tags, stores):
    """Badge counts for each tracked player (all their ranked games), plus 'randoms' and
    'team' over duo games (first two players on the same team, each game once)."""
    groups = list(tags[:2]) + (["randoms", "team"] if len(tags) >= 2 else [])
    counts = {bid: {g: 0 for g in groups if (g == "team") == (bid in TEAM_BADGES)}
              for bid in TEAM_BADGES + SOLO_BADGES}
    events = []

    def earn(bid, who, item, p_or_team, name=None):
        counts[bid][who] += 1
        ev = item.get("event") or {}
        brs = p_or_team if isinstance(p_or_team, list) else [p_or_team]
        events.append({"badge": bid, "who": who, "time": iso(parse_battle_time(item["battleTime"])),
                       "map": ev.get("map"), "mode": ev.get("mode") or (item.get("battle") or {}).get("mode"),
                       "brawlers": [{"id": (q.get("brawler") or {}).get("id"), "name": (q.get("brawler") or {}).get("name")}
                                    for q in brs],
                       "name": name})

    ok = lambda it: (it.get("battle") or {}).get("result") in RESULTS and it.get("battleTime")
    all_games = set()   # every ranked game on the site, each once (the base for badge rarity)
    # Individual badges: each tracked player in their own ranked games (their own records,
    # so "result" is from their side).
    for tag in tags[:2]:
        seen = set()
        for item in stores.get(tag, []):
            if not ok(item) or item["battleTime"] in seen:
                continue
            seen.add(item["battleTime"])
            team = team_with(item, tag)
            if not team:
                continue
            all_games.add(item["battleTime"])
            me = next(q for q in team if norm_tag(q.get("tag", "")) == tag)
            for bid in solo_badges(item, team, me):
                earn(bid, tag, item, me)
    # Duo games: team badges and the random third's individual badges.
    if len(tags) >= 2:
        a, b = tags[0], tags[1]
        # Super Team and D-Day use the Battle Log grades (same pool and cutoffs).
        gcfg = grade_config()
        gpool, _ = _card_rows(tags, stores)
        gpool_by = _pool_by(gpool)
        seen = set()
        for item in stores.get(a, []) + stores.get(b, []):
            if not ok(item) or item["battleTime"] in seen:
                continue
            team = team_with(item, a, b)
            if not team:
                continue
            seen.add(item["battleTime"])
            for bid in team_badges(item, team):
                earn(bid, "team", item, team)
            bat = item.get("battle") or {}
            dur = bat.get("duration")
            if isinstance(dur, int) and dur >= gcfg["shortGameSeconds"] and dur > 0:
                mode = (item.get("event") or {}).get("mode") or bat.get("mode")
                grades = [_game_grade(q, mode, dur / 60.0, gpool_by, gcfg) for q in team]
                if len(grades) == 3 and all(g and g["letter"] == "S" for g in grades):
                    earn("superteam", "team", item, team)
                if len(grades) == 3 and all(g and g["letter"] == "D" for g in grades):
                    earn("dday", "team", item, team)
            for q in team:
                if norm_tag(q.get("tag", "")) not in (a, b):
                    for bid in solo_badges(item, team, q):
                        earn(bid, "randoms", item, q, name=q.get("name"))
    order = {bid: i for i, bid in enumerate(TEAM_BADGES + SOLO_BADGES)}
    events.sort(key=lambda e: (e["time"], -order[e["badge"]]), reverse=True)
    last = {}
    for e in events:
        last.setdefault(e["badge"], e)
    return {"counts": counts, "last": last, "recent": events[:RECENT_BADGES], "games": len(all_games), "_events": events}


# ---------- records ----------
# Top 3 for each record. Single-game records: each tracked player in all their ranked games
# plus the random third in duo games. Team records: duo games, each once. Streak, career and
# brawler records: tracked players only (career/brawler include starting totals, like the
# Brawlers tab). Ties: whoever set it first ranks higher. K/D treats 0 deaths as 1.

NEW_WINDOW = timedelta(days=7)
BRAWLER_MIN_GAMES = 10


def _game_entry(item, team, p, who):
    st = p.get("stats") or {}
    ms = st.get("modeStat") or {}
    ev = item.get("event") or {}
    b = item.get("battle") or {}
    star = (b.get("starPlayer") or {}).get("tag")
    br = p.get("brawler") or {}
    return {"who": who, "name": p.get("name") if who == "randoms" else None,
            "time": iso(parse_battle_time(item["battleTime"])), "map": ev.get("map"),
            "mode": ev.get("mode") or b.get("mode"), "result": b.get("result"), "duration": b.get("duration"),
            "brawler": {"id": br.get("id"), "name": br.get("name")},
            "kills": _stat(p, "kills"), "deaths": _stat(p, "deaths"), "damage": _stat(p, "damageDealt"),
            "healing": _stat(p, "healing"),
            "modeStat": {"type": ms.get("type"), "value": ms.get("value")} if ms.get("type") else None,
            "star": bool(star) and norm_tag(star) == norm_tag(p.get("tag", ""))}


def _kd(k, d):
    return k / max(d, 1)


def _ms(e, kind):
    m = e.get("modeStat") or {}
    return m.get("value") if m.get("type") == kind and isinstance(m.get("value"), int) else None


def _num(*vals):
    return all(isinstance(v, int) for v in vals)


# Single-game records: (id, value function or None if the game doesn't qualify, highest first?)
SINGLE_RECORDS = (
    ("zone", lambda e: _ms(e, "hotZoneTime") if e["mode"] == "hotZone" else None, True),
    ("stars", lambda e: _ms(e, "bountyStars") if e["mode"] == "bounty" else None, True),
    ("kills", lambda e: e["kills"], True),
    ("deaths", lambda e: e["deaths"], True),
    ("damage", lambda e: e["damage"], True),
    # Short games (under 40s, same cutoff as Battle Log grades) can't count, or they'd always win.
    ("damageLow", lambda e: e["damage"] if _num(e["damage"]) and isinstance(e["duration"], int) and e["duration"] >= 40 else None, False),
    ("noDeathKills", lambda e: e["kills"] if _num(e["kills"], e["deaths"]) and e["deaths"] == 0 and e["kills"] > 0 else None, True),
    ("dpkHigh", lambda e: round(e["damage"] / e["kills"], 1) if _num(e["kills"], e["deaths"], e["damage"]) and e["kills"] >= 2
     and _kd(e["kills"], e["deaths"]) >= 1 else None, True),
    ("dpkLow", lambda e: round(e["damage"] / e["kills"], 1) if _num(e["kills"], e["deaths"], e["damage"]) and e["kills"] >= 3
     and _kd(e["kills"], e["deaths"]) >= 1 else None, False),
    ("healing", lambda e: e["healing"], True),
    # Battle Log grade score (40-99). Short games have no grade, so they never count.
    ("perfBest", lambda e: (e.get("grade") or {}).get("ovr"), True),
    ("perfWorst", lambda e: (e.get("grade") or {}).get("ovr"), False),
    ("safe", lambda e: _ms(e, "safeDamage") if e["mode"] == "heist" else None, True),
    ("killsLoss", lambda e: e["kills"] if e["result"] == "defeat" else None, True),
    ("deathsWin", lambda e: e["deaths"] if e["result"] == "victory" else None, True),
)
TEAM_RECORDS = (
    ("fastWin", lambda e: e["duration"] if e["result"] == "victory" and isinstance(e["duration"], int) else None, False),
    ("fastLoss", lambda e: e["duration"] if e["result"] == "defeat" and isinstance(e["duration"], int) else None, False),
    ("teamKills", lambda e: e["kills"], True),
)


def _top3(entries, fn, high):
    rows = []
    for e in entries:
        v = fn(e)
        if v is not None:
            rows.append(dict(e, value=v))
    # Ties: earlier first. Sort by time, then (stable) by value.
    rows.sort(key=lambda r: r.get("time") or r.get("start") or "")
    rows.sort(key=lambda r: r["value"], reverse=high)
    return rows[:3]


def _streaks(games, ok, who):
    """Runs of consecutive games (in time order) where ok(game) is true."""
    runs, cur = [], None
    for g in sorted(games, key=lambda g: g["time"]):
        if ok(g):
            if cur is None:
                cur = {"who": who, "value": 0, "start": g["time"], "games": []}
                runs.append(cur)
            cur["value"] += 1
            cur["end"] = g["time"]
        else:
            cur = None
    if runs and games and runs[-1]["end"] == max(g["time"] for g in games):
        runs[-1]["ongoing"] = True
    for r in runs:
        r.pop("games", None)
    return runs


def _record_sets(pcfgs, tags, stores, brawler_list):
    """All records from these stores (a dict of record id -> top-3 list)."""
    duo = len(tags) >= 2
    a, b = (tags[0], tags[1]) if duo else (tags[0], None)
    singles, team_games, solo_games = [], [], {t: [] for t in tags[:2]}
    ok = lambda it: (it.get("battle") or {}).get("result") in RESULTS and it.get("battleTime")
    # Grades for Best/Worst Performance: same pool and cutoffs as the Battle Log.
    gcfg = grade_config()
    gpool_by = _pool_by(_card_rows(tags, stores)[0])

    def graded(e, item, p):
        bt = item.get("battle") or {}
        dur = bt.get("duration")
        g = None
        if isinstance(dur, int) and dur >= gcfg["shortGameSeconds"] and dur > 0:
            mode = (item.get("event") or {}).get("mode") or bt.get("mode")
            g = _game_grade(p, mode, dur / 60.0, gpool_by, gcfg)
        e["grade"] = {"ovr": g["ovr"], "letter": g["letter"], "ratings": g["ratings"]} if g else None
        return e

    for tag in tags[:2]:
        seen = set()
        for item in stores.get(tag, []):
            if not ok(item) or item["battleTime"] in seen:
                continue
            seen.add(item["battleTime"])
            team = team_with(item, tag)
            if not team:
                continue
            me = next(q for q in team if norm_tag(q.get("tag", "")) == tag)
            e = graded(_game_entry(item, team, me, tag), item, me)
            singles.append(e)
            solo_games[tag].append(e)
    if duo:
        seen = set()
        for item in stores.get(a, []) + stores.get(b, []):
            if not ok(item) or item["battleTime"] in seen:
                continue
            team = team_with(item, a, b)
            if not team:
                continue
            seen.add(item["battleTime"])
            players = [_game_entry(item, team, q, q.get("tag")) for q in team]
            for q in team:
                if norm_tag(q.get("tag", "")) not in (a, b):
                    singles.append(graded(_game_entry(item, team, q, "randoms"), item, q))
            ev = item.get("event") or {}
            bt = item.get("battle") or {}
            kills = _team_sum(team, "kills")
            team_games.append({"who": "team", "time": iso(parse_battle_time(item["battleTime"])),
                               "map": ev.get("map"), "mode": ev.get("mode") or bt.get("mode"),
                               "result": bt.get("result"), "duration": bt.get("duration"),
                               "kills": kills, "deaths": _team_sum(team, "deaths"),
                               "players": [{"tag": norm_tag(q.get("tag", "")), "name": q.get("name"),
                                            "brawler": pe["brawler"], "kills": pe["kills"], "deaths": pe["deaths"],
                                            "damage": pe["damage"]} for q, pe in zip(team, players)]})
    out = {}
    for rid, fn, high in SINGLE_RECORDS:
        out[rid] = _top3(singles, fn, high)
    if duo:
        for rid, fn, high in TEAM_RECORDS:
            out[rid] = _top3(team_games, fn, high)
        runs = _streaks(team_games, lambda g: g["result"] == "victory", "team")
        out["winStreak"] = _top3(runs, lambda r: r["value"], True)
    runs = []
    for tag in tags[:2]:
        runs += _streaks(solo_games[tag], lambda g: isinstance(g["deaths"], int) and g["deaths"] <= 1, tag)
    out["noDeath"] = _top3(runs, lambda r: r["value"], True)
    # Career and brawler records come from the same per-brawler rows as the Brawlers tab.
    career, brs = [], []
    for pcfg, tag in zip(pcfgs[:2], tags[:2]):
        ps = build_stats(pcfg, stores.get(tag, []), brawler_list, tag)
        t = ps["totals"]
        career.append({"who": tag, "value": t.get("starPlayers", 0), "starGames": t.get("starGames", 0),
                       "games": t.get("games", 0), "startingGames": ps.get("startingGames", 0),
                       "startingStarPlayers": ps.get("startingStarPlayers", 0)})
        for r in ps["brawlers"]:
            brs.append({"who": tag, "brawler": {"id": r.get("id"), "name": r.get("name")},
                        **{k: r.get(k, 0) for k in ("games", "wins", "losses", "draws", "kills", "deaths",
                                                    "kdGames", "damage", "dmgKills", "starPlayers", "starGames")}})
    out["careerStars"] = _top3(career, lambda r: r["value"] if r["value"] > 0 else None, True)
    many = lambda r: r["games"] >= BRAWLER_MIN_GAMES
    out["bKD"] = _top3(brs, lambda r: round(_kd(r["kills"], r["deaths"]), 4) if many(r) and r["kdGames"] else None, True)
    out["bStars"] = _top3(brs, lambda r: r["starPlayers"] if r["starPlayers"] > 0 else None, True)
    out["bWin"] = _top3(brs, lambda r: round(r["wins"] / (r["wins"] + r["losses"]), 4)
                        if many(r) and r["wins"] + r["losses"] else None, True)
    out["bDpk"] = _top3(brs, lambda r: round(r["damage"] / r["dmgKills"], 1)
                        if many(r) and r["kdGames"] and r["dmgKills"] and _kd(r["kills"], r["deaths"]) >= 1 else None, True)
    return out


def _record_key(e):
    """What makes a #1 'the same record' when comparing with a week ago."""
    if not e:
        return None
    return (e.get("who"), e.get("time") or e.get("start"), (e.get("brawler") or {}).get("name"), e.get("value"))


def build_records(pcfgs, tags, stores, brawler_list, now):
    recs = _record_sets(pcfgs, tags, stores, brawler_list)
    cut = now - NEW_WINDOW
    old_stores = {t: [b for b in v if b.get("battleTime") and parse_battle_time(b["battleTime"]) < cut]
                  for t, v in stores.items()}
    old = _record_sets(pcfgs, tags, old_stores, brawler_list)
    return {rid: {"top": top, "new": bool(top) and _record_key(top[0]) != _record_key((old.get(rid) or [None])[0])}
            for rid, top in recs.items()}


# ---------- player cards ----------
# Ratings: every stat per minute of game time, compared with a pool of every player-game in
# every tracked game (both teams). rating = 40 + 59 x percentile, where percentile is the share
# of pool games the player's average beats (a tie counts as half).

CARD_WEIGHTS = {"dmg": .20, "kil": .20, "sur": .20, "obj": .15, "sup": .15, "clu": .10}
# Objective stat per mode: (stat, per minute?). Stars and gems are what you hold at the end of
# the game, so they stay raw; the rest build up over the game. Knockout has no mode stat in the
# API; its objective is eliminating without being eliminated, so it uses net kills
# (kills - deaths) per minute.
CARD_OBJ = {"hotZone": ("hotZoneTime", True), "bounty": ("bountyStars", False), "heist": ("safeDamage", True),
            "brawlBall": ("goals", True), "gemGrab": ("gemsHeld", False), "knockout": ("netKills", True)}


def obj_value(p, mode, mins):
    """This player's objective stat for one game (None if the mode has none or it's missing)."""
    if mode not in CARD_OBJ or not mins:
        return None
    kind, per_min = CARD_OBJ[mode]
    if kind == "netKills":
        k, d = _stat(p, "kills"), _stat(p, "deaths")
        v = None if k is None or d is None else k - d
    else:
        v = _mode_stat(p, kind)
    if v is None:
        return None
    return v / mins if per_min else float(v)
CARD_TREND = timedelta(days=7)
CARD_TREND_MIN = 5   # need at least this many recent games to show trend arrows


def _rating(q):
    return int(round(40 + 59 * q))


def _beats(v, vals):
    if not vals:
        return None
    lt = sum(1 for x in vals if x < v)
    eq = sum(1 for x in vals if x == v)
    return (lt + 0.5 * eq) / len(vals)


def _card_rows(tags, stores):
    """(pool rows, rows per group). Group: each tracked tag, plus 'randoms' (third in duo games)."""
    games = {}
    for t in tags:
        for item in stores.get(t, []):
            b = item.get("battle") or {}
            if b.get("type") == RANKED_TYPE and b.get("result") in RESULTS and item.get("battleTime"):
                games.setdefault(item["battleTime"], item)
    a, b2 = (tags[0], tags[1]) if len(tags) >= 2 else (tags[0], None)
    pool, groups = [], {t: [] for t in tags[:2]}
    if b2:
        groups["randoms"] = []
    for bt, item in games.items():
        b = item.get("battle") or {}
        dur = b.get("duration")
        if not isinstance(dur, int) or dur <= 0:
            continue
        mins = dur / 60.0
        mode = (item.get("event") or {}).get("mode") or b.get("mode")
        star = (b.get("starPlayer") or {}).get("tag")
        when = parse_battle_time(bt)
        owner = norm_tag(item.get("player", ""))   # whose battlelog this came from: result is from their side
        flip = {"victory": "defeat", "defeat": "victory", "draw": "draw"}
        for team in b.get("teams") or []:
            tags_here = {norm_tag(p.get("tag", "")) for p in team}
            duo = b2 is not None and a in tags_here and b2 in tags_here
            result = b.get("result") if owner in tags_here else flip.get(b.get("result"))
            for p in team:
                k, d, dmg, heal = (_stat(p, x) for x in ("kills", "deaths", "damageDealt", "healing"))
                if None in (k, d, dmg, heal):
                    continue
                obj = obj_value(p, mode, mins)
                tag = norm_tag(p.get("tag", ""))
                row = {"mode": mode, "dmg": dmg / mins, "kil": k / mins, "dth": d / mins, "sup": heal / mins,
                       "obj": obj, "starGame": bool(star), "star": bool(star) and norm_tag(star) == tag,
                       "when": when, "brawler": p.get("brawler") or {}, "result": result,
                       "map": (item.get("event") or {}).get("map")}
                pool.append(row)
                if tag in groups:
                    groups[tag].append(row)
                elif duo:
                    groups["randoms"].append(row)
    return pool, groups


def _card_ratings(rows, pool, pool_by, min_obj=1):
    """Ratings for a set of player-games. Returns {stat: {rating, value, beats, games}} and overall.
    OBJ needs at least min_obj games in modes with an objective stat; otherwise it's left out."""
    if not rows:
        return None, None
    out = {}
    n = len(rows)
    for key, src in (("dmg", "dmg"), ("kil", "kil"), ("sup", "sup"), ("sur", "dth")):
        avg = sum(r[src] for r in rows) / n
        q = _beats(avg, pool_by[src])
        if key == "sur":
            q = 1 - q   # fewer deaths per minute is better
        out[key] = {"rating": _rating(q), "value": round(avg, 3), "beats": round(q, 4), "games": n}
    by_mode = {}
    for r in rows:
        if r["obj"] is not None:
            by_mode.setdefault(r["mode"], []).append(r["obj"])
    if by_mode and sum(len(v) for v in by_mode.values()) >= min_obj:
        w = sum(len(v) for v in by_mode.values())
        q = sum(_beats(sum(v) / len(v), pool_by["obj:" + m]) * len(v) for m, v in by_mode.items()) / w
        out["obj"] = {"rating": _rating(q), "beats": round(q, 4), "games": w,
                      "modes": {m: {"value": round(sum(v) / len(v), 3), "games": len(v),
                                    "beats": round(_beats(sum(v) / len(v), pool_by["obj:" + m]), 4)}
                                for m, v in sorted(by_mode.items())}}
    sg = sum(1 for r in rows if r["starGame"])
    if sg:
        sp = sum(1 for r in rows if r["star"])
        rate = sp / sg
        out["clu"] = {"rating": int(round(40 + 59 * min(rate / 0.40, 1))), "value": round(rate, 4),
                      "stars": sp, "games": sg}
    have = [k for k in CARD_WEIGHTS if k in out]
    total_w = sum(CARD_WEIGHTS[k] for k in have)
    ovr = int(round(sum(out[k]["rating"] * CARD_WEIGHTS[k] for k in have) / total_w)) if total_w else None
    return out, ovr


def _norm_brawler(name, brawler_list):
    n = norm_name(name or "")
    for b in brawler_list:
        if norm_name(b.get("name", "")) == n:
            return {"id": b["id"], "name": b["name"]}
    return None


def build_cards(tags, stores, brawler_list, profiles, now):
    cfg = (read_json(CARDS, {}) or {}).get("players") or {}
    cfg = {norm_tag(k): v for k, v in cfg.items() if isinstance(v, dict)}
    pool, groups = _card_rows(tags, stores)
    pool_by = _pool_by(pool)
    cut = now - CARD_TREND
    cards = []
    for who, rows in groups.items():
        ratings, ovr = _card_ratings(rows, pool, pool_by)
        if ratings is None:
            continue
        counts = {}
        for r in rows:
            br = r["brawler"]
            key = br.get("id") or br.get("name")
            c = counts.setdefault(key, {"id": br.get("id"), "name": br.get("name"), "games": 0})
            c["games"] += 1
        top = sorted(counts.values(), key=lambda c: (-c["games"], c["name"] or ""))
        card = {"who": who, "games": len(rows), "ratings": ratings, "ovr": ovr, "top": top[:3],
                "showcase": {"id": top[0]["id"], "name": top[0]["name"]} if top else None}
        # Trend: last 7 days vs all-time, only once there is older data to compare against.
        recent = [r for r in rows if r["when"] >= cut]
        if who != "randoms" and len(recent) >= CARD_TREND_MIN and len(recent) < len(rows):
            rr, rovr = _card_ratings(recent, pool, pool_by)
            card["trend"] = dict({k: v["rating"] - ratings[k]["rating"] for k, v in rr.items() if k in ratings},
                                 ovr=rovr - ovr, games=len(recent))
        if who != "randoms":
            c = cfg.get(who, {})
            pick = _norm_brawler(c.get("brawler"), brawler_list) if c.get("brawler") else None
            if pick:
                card["showcase"] = pick
            pins = []
            for pin in (c.get("pins") or [])[:2]:
                if not isinstance(pin, str) or not pin.strip():
                    continue
                if "/" in pin or "." in pin:
                    pins.append({"src": pin.strip()})
                else:
                    br = _norm_brawler(pin, brawler_list)
                    if br:
                        pins.append({"brawler": br})
            card.update(title=c.get("title") or "", art=(c.get("art") or "").strip() or None, pins=pins,
                        profile=profiles.get(who))
            prof = profiles.get(who) or {}
            if card["showcase"] and (prof.get("skins") or {}).get(str(card["showcase"]["id"])):
                card["skin"] = prof["skins"][str(card["showcase"]["id"])]
            if card.get("profile"):
                card["profile"] = {k: v for k, v in card["profile"].items() if k != "skins"}
        cards.append(card)
    return {"cards": cards, "pool": len(pool), "brawlers": _brawler_cards(groups, pool, pool_by),
            "brawlerMin": BRAWLER_CARD_MIN}


BRAWLER_CARD_MIN = 10      # games on a brawler to unlock its mini card
BRAWLER_CARD_MIN_OBJ = 3   # objective games needed for an OBJ rating on a mini card
BEST_MAP_MIN = 5           # games on a map to count as the brawler's best map


def _brawler_cards(groups, pool, pool_by):
    """Mini cards: the same ratings as the player cards, from one player's games on one brawler."""
    out = {}
    for who, rows in groups.items():
        by_br = {}
        for r in rows:
            br = r["brawler"]
            key = str(br.get("id") or "name:" + norm_name(br.get("name", "?")))
            by_br.setdefault(key, []).append(r)
        cards = {}
        for key, rs in by_br.items():
            if len(rs) < BRAWLER_CARD_MIN:
                continue
            ratings, ovr = _card_ratings(rs, pool, pool_by, min_obj=BRAWLER_CARD_MIN_OBJ)
            if ratings is None:
                continue
            res = {"victory": 0, "defeat": 0, "draw": 0}
            maps = {}
            for r in rs:
                res[r["result"]] = res.get(r["result"], 0) + 1
                if r.get("map"):
                    m = maps.setdefault(r["map"], {"map": r["map"], "mode": r["mode"], "wins": 0, "losses": 0, "draws": 0, "games": 0})
                    m["games"] += 1
                    m[{"victory": "wins", "defeat": "losses"}.get(r["result"], "draws")] += 1
            best = None
            for m in maps.values():
                wl = m["wins"] + m["losses"]
                if m["games"] < BEST_MAP_MIN or not wl:
                    continue
                rate = m["wins"] / wl
                if best is None or (rate, m["games"]) > (best["rate"], best["games"]) or \
                        ((rate, m["games"]) == (best["rate"], best["games"]) and m["map"] < best["map"]):
                    best = dict(m, rate=round(rate, 4))
            br = rs[0]["brawler"]
            cards[key] = {"id": br.get("id"), "name": br.get("name"), "games": len(rs), "ratings": ratings, "ovr": ovr,
                          "wins": res["victory"], "losses": res["defeat"], "draws": res["draw"],
                          "stars": sum(1 for r in rs if r["star"]), "bestMap": best}
        out[who] = cards
    return out


def _pool_by(pool):
    out = {k: [r[k] for r in pool] for k in ("dmg", "kil", "sup", "dth")}
    for m in CARD_OBJ:
        out["obj:" + m] = [r["obj"] for r in pool if r["mode"] == m and r["obj"] is not None]
    return out


# ---------- battle log ----------
# Every duo game, newest first, with a per-game grade for each of our three players. The grade
# uses the card ratings for that one game (same pool, same 40-99 scale); Star Player is shown
# separately, so CLU is left out. Weights, letter cutoffs and the short-game limit live in
# cards.json under "grades".

GRADE_DEFAULTS = {"weights": {"dmg": .20, "kil": .20, "sur": .20, "obj": .15, "sup": .15},
                  "letters": {"S": 88, "A": 80, "B": 68, "C": 58}, "shortGameSeconds": 40}


def grade_config():
    g = (read_json(CARDS, {}) or {}).get("grades") or {}
    out = {"weights": dict(GRADE_DEFAULTS["weights"]), "letters": dict(GRADE_DEFAULTS["letters"]),
           "shortGameSeconds": GRADE_DEFAULTS["shortGameSeconds"]}
    for k, v in (g.get("weights") or {}).items():
        if k in out["weights"] and isinstance(v, (int, float)):
            out["weights"][k] = float(v)
    for k, v in (g.get("letters") or {}).items():
        if k in out["letters"] and isinstance(v, (int, float)):
            out["letters"][k] = v
    if isinstance(g.get("shortGameSeconds"), (int, float)):
        out["shortGameSeconds"] = g["shortGameSeconds"]
    return out


def _player_line(p, mode, mins):
    st = p.get("stats") or {}
    ms = st.get("modeStat") or {}
    br = p.get("brawler") or {}
    return {"tag": norm_tag(p.get("tag", "")), "name": p.get("name"),
            "brawler": {"id": br.get("id"), "name": br.get("name")},
            "kills": _stat(p, "kills"), "deaths": _stat(p, "deaths"), "damage": _stat(p, "damageDealt"),
            "healing": _stat(p, "healing"),
            "modeStat": {"type": ms.get("type"), "value": ms.get("value")} if ms.get("type") else None}


def _game_grade(p, mode, mins, pool_by, cfg):
    k, d, dmg, heal = (_stat(p, x) for x in ("kills", "deaths", "damageDealt", "healing"))
    if None in (k, d, dmg, heal):
        return None
    vals = {"dmg": dmg / mins, "kil": k / mins, "sup": heal / mins, "sur": d / mins}
    out = {}
    for key, v in vals.items():
        q = _beats(v, pool_by["dth" if key == "sur" else key])
        if key == "sur":
            q = 1 - q
        out[key] = {"rating": _rating(q), "value": round(v, 3)}
    ov = obj_value(p, mode, mins)
    vals_pool = pool_by.get("obj:" + mode)
    if ov is not None and vals_pool:
        out["obj"] = {"rating": _rating(_beats(ov, vals_pool)), "value": round(ov, 3)}
    w = cfg["weights"]
    have = [x for x in w if x in out]
    tw = sum(w[x] for x in have)
    if not tw:
        return None
    ovr = int(round(sum(out[x]["rating"] * w[x] for x in have) / tw))
    letter = "D"
    for L in ("S", "A", "B", "C"):
        if ovr >= cfg["letters"][L]:
            letter = L
            break
    return {"ovr": ovr, "letter": letter, "ratings": out}


def build_battles(tags, stores, badge_events, records):
    if len(tags) < 2:
        return None
    a, b2 = tags[0], tags[1]
    cfg = grade_config()
    pool, _ = _card_rows(tags, stores)
    pool_by = _pool_by(pool)
    # Badges and records that belong to each game (records: games still holding a top-3 spot).
    by_time = {}
    for e in badge_events:
        by_time.setdefault(e["time"], []).append({"badge": e["badge"], "who": e["who"]})
    rec_by_time = {}
    for rid, r in (records or {}).items():
        for i, e in enumerate(r.get("top") or []):
            if e.get("time"):
                rec_by_time.setdefault(e["time"], []).append({"record": rid, "rank": i + 1, "who": e.get("who")})
    seen, games = set(), []
    dist = {w: {L: 0 for L in "SABCD"} for w in (a, b2, "randoms")}
    for item in stores.get(a, []) + stores.get(b2, []):
        bt = item.get("battleTime")
        bat = item.get("battle") or {}
        if not bt or bt in seen or bat.get("type") != RANKED_TYPE or bat.get("result") not in RESULTS:
            continue
        team = team_with(item, a, b2)
        if not team:
            continue
        seen.add(bt)
        ev = item.get("event") or {}
        mode = ev.get("mode") or bat.get("mode")
        dur = bat.get("duration")
        mins = dur / 60.0 if isinstance(dur, int) and dur > 0 else None
        short = not mins or dur < cfg["shortGameSeconds"]
        star = norm_tag((bat.get("starPlayer") or {}).get("tag") or "") if (bat.get("starPlayer") or {}).get("tag") else None
        time = iso(parse_battle_time(bt))
        ours = []
        order = {a: 0, b2: 1}
        for p in sorted(team, key=lambda q: order.get(norm_tag(q.get("tag", "")), 2)):
            line = _player_line(p, mode, mins)
            line["who"] = line["tag"] if line["tag"] in (a, b2) else "randoms"
            line["star"] = star == line["tag"]
            if not short:
                g = _game_grade(p, mode, mins, pool_by, cfg)
                if g:
                    line["grade"] = g
                    dist[line["who"]][g["letter"]] += 1
            ours.append(line)
        enemies = []
        for t in bat.get("teams") or []:
            if t is not team:
                for p in t:
                    line = _player_line(p, mode, mins)
                    line["star"] = star == line["tag"]
                    enemies.append(line)
        games.append({"time": time, "result": bat.get("result"), "mode": mode, "modeId": ev.get("modeId"),
                      "map": ev.get("map"), "duration": dur, "short": short, "starGiven": bool(star),
                      "ours": ours, "enemies": enemies,
                      "badges": by_time.get(time, []), "records": rec_by_time.get(time, [])})
    games.sort(key=lambda g: g["time"], reverse=True)
    return {"games": games, "grades": dist, "config": cfg}


# ---------- main ----------

# ---------- meta (Draft Helper) ----------
# Ranked games from players in our lobbies (and theirs), sampled a few dozen battle logs per
# run, kept for a rolling window. Aggregated into docs/meta.json: brawler win/pick/ban rates
# per map and mode, brawler-vs-brawler (counters) and same-team pairs (synergy).
# Settings live in docs/draft-config.json under "meta". Never fails the run.

META_DEFAULTS = {"days": 14, "perRun": 40, "secondsPerRun": 45, "refetchHours": 24, "minTier": 10, "pairMinGames": 3}


def meta_config():
    m = (read_json(DRAFT_CONFIG, {}) or {}).get("meta") or {}
    out = dict(META_DEFAULTS)
    for k, v in m.items():
        if k in out and isinstance(v, (int, float)):
            out[k] = v
    return out


def _meta_game(item):
    """Compact record of one ranked 3v3 game, or None. Team 'a' holds the player whose log it came from."""
    b = item.get("battle") or {}
    ev = item.get("event") or {}
    teams = b.get("teams") or []
    owner = norm_tag(item.get("player", "")) if item.get("player") else None
    if b.get("type") != RANKED_TYPE or b.get("result") not in ("victory", "defeat") or len(teams) != 2 \
            or any(len(t) != 3 for t in teams) or not ev.get("map") or not item.get("battleTime"):
        return None
    if owner is None:
        return None
    mine = [i for i, t in enumerate(teams) if any(norm_tag(p.get("tag", "")) == owner for p in t)]
    if not mine:
        return None
    a, o = teams[mine[0]], teams[1 - mine[0]]
    ids = lambda t: [(p.get("brawler") or {}).get("id") for p in t]
    if None in ids(a) + ids(o):
        return None
    tiers = [(p.get("brawler") or {}).get("trophies") for t in teams for p in t]
    tiers = [x for x in tiers if isinstance(x, int)]
    tags = sorted(norm_tag(p.get("tag", "")) for t in teams for p in t)
    return {"k": item["battleTime"] + "|" + ",".join(tags), "t": item["battleTime"],
            "map": ev.get("map"), "mode": ev.get("mode") or b.get("mode"), "mid": ev.get("modeId"),
            "a": ids(a), "b": ids(o), "w": 1 if b.get("result") == "victory" else 0,
            "ban": [(p.get("bannedBrawler") or {}).get("id") for t in teams for p in t if p.get("bannedBrawler")],
            "tier": round(sum(tiers) / len(tiers), 1) if tiers else None,
            "p": [norm_tag(p.get("tag", "")) for t in (a, o) for p in t],
            # Each player's stats (team a then b): kills, deaths, damage, healing, mode stat.
            "d": b.get("duration") if isinstance(b.get("duration"), int) else None,
            "s": [_meta_stats(p) for t in (a, o) for p in t]}


def _meta_stats(p):
    st = p.get("stats") or {}
    ms = st.get("modeStat") or {}
    vals = [st.get("kills"), st.get("deaths"), st.get("damageDealt"), st.get("healing"), ms.get("value")]
    return [v if isinstance(v, int) else None for v in vals]


def _meta_files():
    return sorted(META_DIR.glob("games-*.json")) if META_DIR.exists() else []


def crawl_meta(key, tags, stores, now):
    """Fetch a few battle logs of players we've met; store new ranked games. Returns all kept games."""
    cfg = meta_config()
    cutoff = now - timedelta(days=cfg["days"])
    games, keys = [], set()
    for f in _meta_files():
        day = f.stem[len("games-"):]
        if day < cutoff.strftime("%Y%m%d"):
            f.unlink()
            continue
        for g in read_json(f, []):
            if g["k"] not in keys:
                keys.add(g["k"]); games.append(g)
    added, upgraded = [], set()
    by_key = {g["k"]: g for g in games}

    def add(item, owner):
        g = _meta_game(dict(item, player=owner))
        if not g or parse_battle_time(g["t"]) < cutoff:
            return
        old = by_key.get(g["k"])
        if old is None:
            keys.add(g["k"]); by_key[g["k"]] = g; games.append(g); added.append(g)
        elif "s" not in old and g["k"].split("|")[0] == old["t"]:
            # Games saved before stats were kept: fill in the stats (same game, same order of teams?).
            if sorted(old["a"]) == sorted(g["a"]):
                old["s"], old["d"] = g["s"], g["d"]
            else:
                old["s"], old["d"] = g["s"][3:] + g["s"][:3], g["d"]
            upgraded.add(old["t"][:8])

    # Our own games are part of the meta too.
    for t in tags:
        for item in stores.get(t, []):
            add(item, t)

    state = read_json(META_STATE, {}) or {}
    fetched = {t: v for t, v in (state.get("fetched") or {}).items() if parse_iso(v) >= cutoff}
    if key and not os.environ.get("BATTLELOG_DIR"):
        # Candidates: players seen in the last 3 days, most recent first; never-fetched before stale.
        seen = {}
        recent = now - timedelta(days=3)
        for g in games:
            if parse_battle_time(g["t"]) >= recent:
                for p in g.get("p") or []:
                    if p not in tags and g["t"] > seen.get(p, ""):
                        seen[p] = g["t"]
        fresh = now - timedelta(hours=cfg["refetchHours"])
        cands = [p for p in seen if p not in fetched or parse_iso(fetched[p]) < fresh]
        cands.sort(key=lambda p: seen[p], reverse=True)                  # most recently seen first,
        cands.sort(key=lambda p: (p in fetched, fetched.get(p, "")))    # never-fetched, then stalest
        start, n_ok, n_fail = time.time(), 0, 0
        for p in cands[:int(cfg["perRun"])]:
            if time.time() - start > cfg["secondsPerRun"]:
                break
            try:
                data = api_get("/players/%s/battlelog" % urllib.parse.quote(p, safe=""), key, attempts=1)
                for item in data.get("items") or []:
                    add(item, p)
                n_ok += 1
            except FetchError as e:
                n_fail += 1
                if "invalidIp" in str(e) or "accessDenied" in str(e):
                    log("warning", "meta: stopping, key refused: %s" % e)
                    break
            fetched[p] = iso(now)
            time.sleep(0.15)
        log("notice", "meta: fetched %d logs (%d failed), %d new games, %d kept" % (n_ok, n_fail, len(added), len(games)))
    if added or upgraded:
        # Rewrite each touched day's file from the full list (keeps upgraded games' stats too).
        days = {g["t"][:8] for g in added} | upgraded
        META_DIR.mkdir(parents=True, exist_ok=True)
        for day in days:
            write_if_changed(META_DIR / ("games-%s.json" % day), [g for g in games if g["t"][:8] == day], compact=True)
    write_if_changed(META_STATE, {"fetched": dict(sorted(fetched.items()))})
    return games, len(fetched), bool(added or upgraded)


def build_meta(games, players_fetched, now):
    cfg = meta_config()
    games = [g for g in games if g.get("tier") is None or g["tier"] >= cfg["minTier"]]
    def bump(d, k, w, ban=False):
        r = d.setdefault(k, [0, 0, 0])
        if ban:
            r[2] += 1
        else:
            r[0] += w; r[1] += 1
    maps, modes, allb, vs, syn = {}, {}, {"games": 0, "b": {}}, {}, {}
    for g in games:
        m = maps.setdefault(g["map"], {"mode": g["mode"], "modeId": g.get("mid"), "games": 0, "b": {}})
        md = modes.setdefault(g["mode"], {"games": 0, "b": {}})
        for d in (m, md, allb):
            d["games"] += 1
        for team, win, opp in ((g["a"], g["w"], g["b"]), (g["b"], 1 - g["w"], g["a"])):
            for x in team:
                for d in (m, md, allb):
                    bump(d["b"], str(x), win)
                for y in opp:
                    r = vs.setdefault("%s|%s" % (x, y), [0, 0]); r[0] += win; r[1] += 1
            for i, x in enumerate(team):
                for y in team[i + 1:]:
                    lo, hi = sorted((x, y))
                    r = syn.setdefault("%s|%s" % (lo, hi), [0, 0]); r[0] += win; r[1] += 1
        for x in set(g.get("ban") or []):
            for d in (m, md, allb):
                bump(d["b"], str(x), 0, ban=True)
    # Objective rating per brawler in each mode: each player-game's objective value (same rules as
    # the cards' OBJ: per minute or raw, Knockout = net kills/min) as a 40-99 percentile among every
    # player-game in that mode, then summed per brawler: obj[mode][id] = [rating sum, games].
    vals = {}
    for g in games:
        s, dur = g.get("s"), g.get("d")
        if not s or not dur or dur < 40:
            continue
        mode = g["mode"]
        if mode not in CARD_OBJ:
            continue
        kind, per_min = CARD_OBJ[mode]
        for bid, st in zip(g["a"] + g["b"], s):
            if not st:
                continue
            v = (st[0] - st[1]) if kind == "netKills" and None not in st[:2] else st[4] if kind != "netKills" else None
            if v is None:
                continue
            vals.setdefault(mode, []).append((bid, v / (dur / 60.0) if per_min else float(v), g["map"]))
    # Ratings are percentiles within the MODE; summed per brawler for the whole mode.
    obj = {}
    for mode, rows in vals.items():
        allv = sorted(v for _, v, _ in rows)
        n = len(allv)
        out = obj.setdefault(mode, {"games": n, "b": {}})
        for bid, v, mp in rows:
            lo, hi = bisect.bisect_left(allv, v), bisect.bisect_right(allv, v)
            rating = 40 + 59 * (lo + (hi - lo) / 2.0) / n
            r = out["b"].setdefault(str(bid), [0, 0])
            r[0] += rating; r[1] += 1
    for d in obj.values():
        for r in d["b"].values():
            r[0] = round(r[0], 1)
    keep = cfg["pairMinGames"]
    return {"updated": iso(now), "days": cfg["days"], "minTier": cfg["minTier"], "games": len(games),
            "playersSampled": players_fetched, "all": allb, "modes": modes, "maps": maps, "obj": obj,
            "vs": {k: v for k, v in vs.items() if v[1] >= keep}, "syn": {k: v for k, v in syn.items() if v[1] >= keep}}


def player_configs(config):
    """New layout: config["players"] list. Old layout: top-level playerTag + starting totals."""
    if config.get("players"):
        return config["players"]
    if config.get("playerTag"):
        legacy = {k: v for k, v in config.items() if k != "playerTag"}
        legacy["tag"] = config["playerTag"]
        return [legacy]
    return []


def load_state(tags):
    raw = read_json(STATE, {})
    if "players" not in raw:  # old single-player state belongs to the first player
        raw = {"players": {tags[0]: raw}} if raw else {"players": {}}
    for t in tags:
        raw["players"].setdefault(t, {})
        for k, v in (("consecutiveFailures", 0), ("lastError", None), ("lastSuccess", None), ("gaps", [])):
            raw["players"][t].setdefault(k, v)
    return raw


def fallback_name(tag, battles):
    for b in sorted(battles, key=lambda x: x.get("battleTime", ""), reverse=True):
        p = find_me(b, tag)
        if p and p.get("name"):
            return p["name"]
    return tag


def strip_times(stats):
    """Stats without 'last checked' times, to tell a real change from a quiet run."""
    s = {k: v for k, v in stats.items() if k != "lastChecked"}
    s["players"] = [{k: v for k, v in p.items() if k != "lastChecked"} for p in stats.get("players", [])]
    return s


def main():
    config = read_json(CONFIG, None)
    pcfgs = player_configs(config or {})
    if not pcfgs or not all(p.get("tag") for p in pcfgs):
        log("error", "config.json missing or has no players")
        return 1
    tags = [norm_tag(p["tag"]) for p in pcfgs]
    key = os.environ.get("BS_API_KEY", "").strip()
    if not key and not os.environ.get("BATTLELOG_DIR"):
        log("error", "BS_API_KEY is not set. Add it under Settings > Secrets and variables > Actions.")
        return 1

    migrate_legacy()
    state = load_state(tags)
    stores = {t: load_all_battles(t) for t in tags}
    started = now_utc()
    exit_code = 0

    # Each player is fetched on its own: one failing never stops the others.
    for tag in tags:
        st = state["players"][tag]
        stored = stores[tag]
        newest_before = max((b["battleTime"] for b in stored), default=None)
        try:
            items = fetch_battlelog(tag, key)
        except FetchError as e:
            st["consecutiveFailures"] += 1
            st["lastError"] = "%s: %s" % (iso(started), e)
            n = st["consecutiveFailures"]
            log("error" if e.auth else "warning", "%s: fetch failed (%d in a row): %s" % (tag, n, e))
            if (e.auth and n == 1) or n == FAIL_ALERT_AT or (n > FAIL_ALERT_AT and n % FAIL_ALERT_EVERY == 0):
                exit_code = 1
            continue
        # Gap check: a full log whose oldest entry is newer than our newest stored game
        # means games may have been played and rotated out between polls.
        times = sorted(i["battleTime"] for i in items if i.get("battleTime"))
        if newest_before and len(items) >= 25 and times and times[0] > newest_before:
            gap = "%s..%s" % (newest_before, times[0])
            log("warning", "%s: possible missed games between %s" % (tag, gap))
            st["gaps"].append(gap)
        added = merge_ranked(items, tag, stored)
        log("notice", "%s: fetched %d battles, %d new ranked games stored (total %d)" % (tag, len(items), added, len(stored)))
        st["consecutiveFailures"] = 0
        st["lastError"] = None
        st["lastSuccess"] = iso(started)
        if len(tags) > 1:
            time.sleep(1)  # be gentle with the shared proxy between players

    # Cross-fill: a ranked game in one player's store that includes another tracked player
    # is that player's game too. Keeps duo games even while one player's fetch is failing.
    for tag in tags:
        for other in tags:
            if other != tag:
                n = merge_ranked([b for b in stores[other] if find_me(b, tag)], tag, stores[tag], source=other)
                if n:
                    log("notice", "%s: %d ranked game(s) filled in from %s's log" % (tag, n, other))

    brawler_list = refresh_brawlers(key).get("items", [])
    names, profiles = refresh_names(tags, key)
    if key:
        record_elo(tags, key, profiles)
    # Meta for the Draft Helper: its own try so a problem here never stops the stats.
    try:
        meta_games, n_sampled, meta_new = crawl_meta(key, tags, stores, started)
        if meta_new or not META_OUT.exists():   # only rewrite when there are new games
            write_if_changed(META_OUT, build_meta(meta_games, n_sampled, started), compact=True)
    except Exception as e:  # noqa: BLE001
        log("warning", "meta: skipped this run: %s: %s" % (type(e).__name__, e))
    players = []
    for pcfg, tag in zip(pcfgs, tags):
        st = state["players"][tag]
        ps = build_stats(pcfg, stores[tag], brawler_list, tag)
        ps["name"] = names.get(tag) or fallback_name(tag, stores[tag])
        ps["lastChecked"] = st.get("lastSuccess")
        ps["lastError"] = st.get("lastError")
        ps["possibleGaps"] = len(st.get("gaps", []))
        ps["season"] = season_games(tag, stores[tag])
        players.append(ps)
    stats = {"players": players, "roster": [{"id": b["id"], "name": b["name"]} for b in brawler_list]}
    if len(tags) >= 2:
        stats["duo"] = build_duo(tags[0], tags[1], stores)
    stats["badges"] = build_badges(tags, stores)
    badge_events = stats["badges"].pop("_events")
    stats["records"] = build_records(pcfgs, tags, stores, brawler_list, started)
    stats["cards"] = build_cards(tags, stores, brawler_list, profiles, started)
    battles = build_battles(tags, stores, badge_events, stats.get("records"))
    if battles:
        write_if_changed(BATTLES, battles, compact=True)
        stats["battleLog"] = {"games": len(battles["games"]), "grades": battles["grades"]}
    # Session Wrapped: made on scheduled runs (30+ min after a session) and manual runs.
    import wrapped
    wrapped.maybe_wrap(os.environ.get("WRAPPED_TRIGGER", "local"), battles=battles, profiles=profiles, records=stats.get("records"))

    old = read_json(STATS, {})
    olds = old.get("players") or []
    fresh = len(olds) == len(players) and all(
        o.get("lastChecked") and p.get("lastChecked") and
        parse_iso(p["lastChecked"]) - parse_iso(o["lastChecked"]) < HEARTBEAT
        for o, p in zip(olds, players))
    if "players" in old and strip_times(old) == strip_times(stats) and fresh:
        log("notice", "No changes; skipping stats rewrite (heartbeat every %s)" % HEARTBEAT)
        # poll-state.json only changes on a quiet run if something besides lastSuccess changed.
        old_state = read_json(STATE, {})
        drop = lambda s: {t: {k: v for k, v in p.items() if k != "lastSuccess"} for t, p in (s.get("players") or {}).items()}
        if drop(old_state) != drop(state):
            write_if_changed(STATE, state)
    else:
        write_if_changed(STATS, stats)
        write_if_changed(STATE, state)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
