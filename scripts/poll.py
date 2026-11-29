#!/usr/bin/env python3
"""Fetch the battlelog, permanently store new ranked games, and rebuild docs/stats.json.

Safety rules:
- Stored battles are only ever added to, never removed or overwritten with less data.
- A failed or malformed fetch changes nothing except the error status.
- Transient failures exit 0. Auth errors, and repeated failures, exit 1 so GitHub emails you.

Env vars:
  BS_API_KEY      API key (required unless BATTLELOG_FILE is set)
  BS_API_BASE     default https://bsproxy.royaleapi.dev/v1
  BATTLELOG_FILE  local testing: read the battlelog from this file instead of the API
"""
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
BATTLE_DIR = ROOT / "data" / "battles"
BRAWLERS = ROOT / "data" / "brawlers.json"
STATE = ROOT / "data" / "poll-state.json"
STATS = ROOT / "docs" / "stats.json"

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


def dumps(obj):
    return json.dumps(obj, indent=1, ensure_ascii=False, sort_keys=False) + "\n"


def write_if_changed(path, obj):
    """Atomic write; returns True if the file content changed."""
    text = dumps(obj)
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
    local = os.environ.get("BATTLELOG_FILE")
    if local:
        with open(local, encoding="utf-8") as f:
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


# ---------- storage ----------

def month_file(battle_time):
    return BATTLE_DIR / ("%s-%s.json" % (battle_time[0:4], battle_time[4:6]))


def load_all_battles():
    battles = []
    if BATTLE_DIR.exists():
        for p in sorted(BATTLE_DIR.glob("*.json")):
            battles.extend(read_json(p, []))
    return battles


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


def merge_ranked(items, tag, stored):
    """Add new ranked games. Returns the number added."""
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
        rec = dict(item)
        rec["player"] = tag
        if battle_key(rec) in known:
            continue
        known.add(battle_key(rec))
        by_month.setdefault(month_file(bt), []).append(rec)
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


def build_stats(config, battles, brawler_list, tag):
    cutoff = parse_iso(config["cutoff"]) if config.get("cutoff") else None
    rows = {}        # key -> row
    name_index = {}  # normalized name -> key

    def row_for(bid, name):
        key = str(bid) if bid else "name:" + norm_name(name)
        if key not in rows:
            rows[key] = {"id": bid, "name": name, "wins": 0, "losses": 0, "draws": 0, "games": 0, "starPlayers": 0,
                         "kills": 0, "deaths": 0, "kdGames": 0}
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
        star = (b.get("battle") or {}).get("starPlayer") or {}
        if star.get("tag") and norm_tag(star["tag"]) == tag:
            row["starPlayers"] += 1
        st = me.get("stats") or {}
        if isinstance(st.get("kills"), int) and isinstance(st.get("deaths"), int):
            row["kills"] += st["kills"]
            row["deaths"] += st["deaths"]
            row["kdGames"] += 1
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
    totals = {k: sum(r[k] for r in brawlers) for k in ("wins", "losses", "draws", "games", "starPlayers")}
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


# ---------- main ----------

def main():
    config = read_json(CONFIG, None)
    if not config or not config.get("playerTag"):
        log("error", "config.json missing or has no playerTag")
        return 1
    tag = norm_tag(config["playerTag"])
    key = os.environ.get("BS_API_KEY", "").strip()
    if not key and not os.environ.get("BATTLELOG_FILE"):
        log("error", "BS_API_KEY is not set. Add it under Settings > Secrets and variables > Actions.")
        return 1

    state = read_json(STATE, {"consecutiveFailures": 0, "lastError": None, "lastSuccess": None, "gaps": []})
    stored = load_all_battles()
    newest_before = max((b["battleTime"] for b in stored), default=None)
    started = now_utc()

    exit_code = 0
    try:
        items = fetch_battlelog(tag, key)
    except FetchError as e:
        state["consecutiveFailures"] = state.get("consecutiveFailures", 0) + 1
        state["lastError"] = "%s: %s" % (iso(started), e)
        n = state["consecutiveFailures"]
        log("error" if e.auth else "warning", "Fetch failed (%d in a row): %s" % (n, e))
        write_if_changed(STATE, state)
        alert = (e.auth and n == 1) or n == FAIL_ALERT_AT or (n > FAIL_ALERT_AT and n % FAIL_ALERT_EVERY == 0)
        items = None
        exit_code = 1 if alert else 0

    if items is not None:
        # Gap check: a full log whose oldest entry is newer than our newest stored game
        # means games may have been played and rotated out between polls.
        times = sorted(i["battleTime"] for i in items if i.get("battleTime"))
        if newest_before and len(items) >= 25 and times and times[0] > newest_before:
            gap = "%s..%s" % (newest_before, times[0])
            log("warning", "Possible missed games between %s" % gap)
            state.setdefault("gaps", []).append(gap)
        added = merge_ranked(items, tag, stored)
        log("notice", "Fetched %d battles, %d new ranked games stored (total %d)" % (len(items), added, len(stored)))
        state["consecutiveFailures"] = 0
        state["lastError"] = None
        state["lastSuccess"] = iso(started)
        # poll-state.json is written below, only alongside a stats rewrite or a real
        # state change, so a quiet run with no new games doesn't create a commit.

    brawler_list = refresh_brawlers(key).get("items", [])
    stats = build_stats(config, stored, brawler_list, tag)
    stats["lastChecked"] = state.get("lastSuccess")
    stats["lastError"] = state.get("lastError")
    stats["possibleGaps"] = len(state.get("gaps", []))

    old = read_json(STATS, {})
    same_except_time = {k: v for k, v in old.items() if k != "lastChecked"} == \
                       {k: v for k, v in stats.items() if k != "lastChecked"}
    old_checked = old.get("lastChecked")
    fresh = old_checked and stats["lastChecked"] and \
        parse_iso(stats["lastChecked"]) - parse_iso(old_checked) < HEARTBEAT
    if same_except_time and fresh:
        log("notice", "No changes; skipping stats rewrite (heartbeat every %s)" % HEARTBEAT)
        old_state = read_json(STATE, {})
        if {k: v for k, v in old_state.items() if k != "lastSuccess"} != \
           {k: v for k, v in state.items() if k != "lastSuccess"}:
            write_if_changed(STATE, state)
    else:
        write_if_changed(STATS, stats)
        write_if_changed(STATE, state)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
