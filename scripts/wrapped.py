"""Session Wrapped: a story-style recap of one play session, built from docs/battles.json
(our duo ranked games, with Battle Log grades) and data/elo.json (ranked points history).

When one is made (poll.py calls maybe_wrap after every run):
  - schedule: the latest sessions that ended 30+ minutes ago and haven't been wrapped.
  - workflow_dispatch (manual): the latest session right away, ended or not.
  - push or anything else: never.
A session is games with no gap over SESSION_GAP between them. Each Wrapped is keyed by the
session's first game, so a session is never wrapped twice: if more games join a session after
its Wrapped was made (a manual run mid-session), the next run rebuilds that same Wrapped.
Sessions need MIN_GAMES games.

Output: docs/wrapped/index.json (one entry per session: the Battle Log shows a banner above each
wrapped session) and docs/wrapped/<id>.json (the full story data, one per session).
Each file is a frozen snapshot, so later grade changes never rewrite an old recap.

Run by hand (demo / rebuild):  python3 scripts/wrapped.py --session 2026-12-02 [--trigger manual]
"""
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BATTLES = ROOT / "docs" / "battles.json"
ELO = ROOT / "data" / "elo.json"
NAMES = ROOT / "data" / "players.json"
CONFIG = ROOT / "config.json"
OUT_DIR = ROOT / "docs" / "wrapped"
INDEX = OUT_DIR / "index.json"

SESSION_GAP = timedelta(minutes=30)   # longer gap between games = a new session
WAIT_AFTER = timedelta(minutes=30)    # scheduled runs wait this long after the last game
LOOKBACK = timedelta(hours=24)        # scheduled runs check sessions that ended this recently
MIN_GAMES = 10
TURN_MIN_SIDE = 4                     # games needed on each side of a turning point
TURN_MIN_SWING = 0.25                 # win rate change needed to call it a turn
VERSION = 1


def log(msg):
    print("::notice::Wrapped: %s" % msg, flush=True)


def parse(t):
    return datetime.strptime(t, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_json(path, default):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, separators=(",", ":"), ensure_ascii=False)
    if not path.exists() or path.read_text() != text:
        path.write_text(text)
        return True
    return False


def sessions_of(games):
    """games sorted oldest first -> list of sessions (lists of games)."""
    out = []
    for g in games:
        if out and parse(g["time"]) - parse(out[-1][-1]["time"]) <= SESSION_GAP:
            out[-1].append(g)
        else:
            out.append([g])
    return out


def sid(session):
    return session[0]["time"].replace("-", "").replace(":", "")


# ---------- ranked points ----------

def elo_at(points, tag, when):
    """Last known ranked points for tag at or before `when` (points sorted by time)."""
    v = None
    for p in points:
        if parse(p["t"]) > when:
            break
        if p.get(tag) is not None:
            v = p[tag]
    return v


def elo_part(points, tags, s_start, s_end, profiles, now):
    """Points before the first game, after the last, and the readings taken in between."""
    if not points:
        return None
    # Start: the last reading before the first game ended (a game takes ~3 min, so readings in
    # the 4 minutes before the first game's end time could already include it: go before that).
    start_t = s_start - timedelta(minutes=4)
    out = {"players": {}}
    for tag in tags:
        a = elo_at(points, tag, start_t)
        after = [p for p in points if parse(p["t"]) >= s_end and p.get(tag) is not None]
        nxt = [p for p in points if parse(p["t"]) > s_start and p.get(tag) is not None]
        # End: the first reading after the last game; if none yet, the latest reading.
        b = after[0][tag] if after else (nxt[-1][tag] if nxt else None)
        if a is None or b is None:
            continue
        line = [{"t": iso(start_t), "v": a}] + [{"t": p["t"], "v": p[tag]} for p in points
                                               if s_start - timedelta(minutes=4) < parse(p["t"]) < s_end and p.get(tag) is not None]
        line.append({"t": after[0]["t"] if after else iso(s_end), "v": b})
        prof = profiles.get(tag) or {}
        rank = prof.get("rankedRankName") if prof.get("rankedElo") == b else None
        out["players"][tag] = {"start": a, "end": b, "delta": b - a, "line": line, "rank": rank,
                               "best": prof.get("highestAllTimeRankedElo")}
    if not out["players"]:
        return None
    vals = list(out["players"].values())
    out["shared"] = all(v["start"] == vals[0]["start"] and v["end"] == vals[0]["end"] for v in vals)
    return out


# ---------- building one Wrapped ----------

def _avg(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 1) if xs else None


def _wl(gs):
    w = sum(1 for g in gs if g["result"] == "victory")
    l = sum(1 for g in gs if g["result"] == "defeat")
    return w, l, len(gs) - w - l


def _p(g, who):
    return next((p for p in g["ours"] if p["who"] == who), None)


def _ovr(g, who):
    p = _p(g, who)
    return p["grade"]["ovr"] if p and p.get("grade") else None


def _rand(g):
    return next((p for p in g["ours"] if p["who"] == "randoms"), None)


def _brief(g, idx):
    """A game as the slides need it (full scoreboard, so a slide can show it without battles.json)."""
    keep = ("name", "who", "brawler", "kills", "deaths", "damage", "healing", "modeStat", "star", "grade")
    pl = lambda p: {k: p[k] for k in keep if k in p}
    return {"n": idx + 1, "time": g["time"], "result": g["result"], "mode": g["mode"], "modeId": g.get("modeId"),
            "map": g.get("map"), "duration": g.get("duration"), "short": g.get("short"),
            "ours": [pl(p) for p in g["ours"]], "enemies": [pl(p) for p in g["enemies"]],
            "badges": g.get("badges") or [], "records": g.get("records") or []}


def _usual(prior, who):
    """Average grade and per-stat ratings over all games before the session."""
    ovr, stats = [], defaultdict(list)
    for g in prior:
        p = _p(g, who) if who != "randoms" else _rand(g)
        if p and p.get("grade"):
            ovr.append(p["grade"]["ovr"])
            for k, r in (p["grade"].get("ratings") or {}).items():
                stats[k].append(r["rating"])
    return {"ovr": _avg(ovr), "stats": {k: _avg(v) for k, v in stats.items()}, "games": len(ovr)}


def _player_part(gs, prior, who, name):
    graded = [_p(g, who) for g in gs]
    graded = [p for p in graded if p and p.get("grade")]
    stats = defaultdict(list)
    for p in graded:
        for k, r in (p["grade"].get("ratings") or {}).items():
            stats[k].append(r["rating"])
    letters = Counter(p["grade"]["letter"] for p in graded)
    ps = [_p(g, who) for g in gs]
    ps = [p for p in ps if p]
    kills, deaths = sum(p["kills"] for p in ps), sum(p["deaths"] for p in ps)
    # brawlers: games, wins, avg grade
    br = defaultdict(lambda: {"g": 0, "w": 0, "ovr": []})
    for g in gs:
        p = _p(g, who)
        if not p:
            continue
        b = br[p["brawler"]["id"]]
        b["name"] = p["brawler"]["name"]
        b["g"] += 1
        b["w"] += g["result"] == "victory"
        if p.get("grade"):
            b["ovr"].append(p["grade"]["ovr"])
    brawlers = sorted(({"id": k, "name": v["name"], "games": v["g"], "wins": v["w"], "ovr": _avg(v["ovr"])} for k, v in br.items()),
                      key=lambda x: (-x["games"], -(x["ovr"] or 0)))
    usual = _usual(prior, who)
    return {"tag": who, "name": name, "ovr": _avg([p["grade"]["ovr"] for p in graded]), "graded": len(graded),
            "stats": {k: _avg(v) for k, v in stats.items()}, "letters": dict(letters), "usual": usual,
            "kills": kills, "deaths": deaths, "damage": sum(p.get("damage") or 0 for p in ps),
            "healing": sum(p.get("healing") or 0 for p in ps), "stars": sum(1 for p in ps if p.get("star")),
            "brawlers": brawlers}


def _segment(gs, a, b):
    w, l, d = _wl(gs)
    rnd = [r["grade"]["ovr"] for r in (_rand(g) for g in gs) if r and r.get("grade")]
    seg = {"games": len(gs), "w": w, "l": l, "d": d, "rand": _avg(rnd),
           "mode": Counter(g["mode"] for g in gs).most_common(),
           "dur": _avg([g["duration"] for g in gs if g.get("duration")])}
    for who in (a, b):
        ps = [_p(g, who) for g in gs]
        ps = [p for p in ps if p]
        seg[who] = {"ovr": _avg([p["grade"]["ovr"] for p in ps if p.get("grade")]),
                    "kd": round(sum(p["kills"] for p in ps) / max(1, sum(p["deaths"] for p in ps)), 2),
                    "brawlers": [[k, n] for k, n in Counter(p["brawler"]["id"] for p in ps).most_common(3)],
                    "stats": {k: _avg([p["grade"]["ratings"][k]["rating"] for p in ps if p.get("grade") and k in p["grade"]["ratings"]])
                              for k in ("dmg", "kil", "sur", "obj", "sup")}}
    en = Counter(e["brawler"]["id"] for g in gs for e in g["enemies"])
    seg["enemies"] = [[k, n] for k, n in en.most_common(4)]
    return seg


def _turn(gs, a, b, names, bnames):
    """Where the session turned: the split with the biggest win rate swing (enough games each side)."""
    n = len(gs)
    best = None
    for k in range(TURN_MIN_SIDE, n - TURN_MIN_SIDE + 1):
        w1, l1, _ = _wl(gs[:k])
        w2, l2, _ = _wl(gs[k:])
        r1, r2 = w1 / k, w2 / (n - k)
        swing = r2 - r1
        score = abs(swing) * math.sqrt(min(k, n - k))
        if abs(swing) >= TURN_MIN_SWING and (not best or score > best["score"]):
            best = {"at": k, "swing": round(swing, 3), "score": score}
    if not best:
        return None
    k = best["at"]
    before, after = _segment(gs[:k], a, b), _segment(gs[k:], a, b)
    up = best["swing"] > 0
    # What changed, biggest first. Each line is a plain sentence the slide shows as-is.
    notes = []
    for who in (a, b):
        x, y = before[who]["ovr"], after[who]["ovr"]
        if x is not None and y is not None and abs(y - x) >= 4:
            notes.append((abs(y - x), "%s's grade %s from %d to %d" % (names[who], "rose" if y > x else "fell", round(x), round(y))))
        bx = before[who]["brawlers"][0][0] if before[who]["brawlers"] else None
        by = after[who]["brawlers"][0][0] if after[who]["brawlers"] else None
        if bx and by and bx != by:
            notes.append((6, "%s went from %s to %s" % (names[who], bnames.get(bx, "?"), bnames.get(by, "?"))))
        # the stat that moved most
        moves = [(after[who]["stats"][s] - before[who]["stats"][s], s) for s in before[who]["stats"]
                 if before[who]["stats"][s] is not None and after[who]["stats"].get(s) is not None]
        if moves:
            dv, s = max(moves, key=lambda m: abs(m[0]))
            if abs(dv) >= 8:
                lab = {"dmg": "damage", "kil": "kills", "sur": "survival", "obj": "objective", "sup": "support"}[s]
                notes.append((abs(dv) * .6, "%s's %s rating %s %d points" % (names[who], lab, "climbed" if dv > 0 else "dropped", abs(round(dv)))))
    if before["rand"] is not None and after["rand"] is not None and abs(after["rand"] - before["rand"]) >= 4:
        notes.append((abs(after["rand"] - before["rand"]), "Randoms went from a %d grade to %d" % (round(before["rand"]), round(after["rand"]))))
    mb, ma = before["mode"][0], after["mode"][0]
    if mb[0] != ma[0] and ma[1] / after["games"] >= .5:
        notes.append((5, "The games after were mostly %s (%d of %d)" % (_mode_name(ma[0]), ma[1], after["games"])))
    new_en = [e for e in after["enemies"] if e[1] >= 2 and e[0] not in [x[0] for x in before["enemies"]]]
    if new_en and not up:
        notes.append((4, "%s showed up against us %d times" % (bnames.get(new_en[0][0], "?"), new_en[0][1])))
    gone = [e for e in before["enemies"] if e[1] >= 3 and dict(after["enemies"]).get(e[0], 0) <= 1]
    if gone and up:
        notes.append((4.5, "%s (%d games against us before) mostly stopped showing up" % (" and ".join(bnames.get(e[0], "?") for e in gone[:2]), gone[0][1])))
    for who in (a, b):
        x, y = before[who]["kd"], after[who]["kd"]
        if abs(y - x) >= 0.5:
            notes.append((abs(y - x) * 8, "%s's K/D went from %.2f to %.2f" % (names[who], x, y)))
    notes.sort(key=lambda x: -x[0])
    return {"at": k, "up": up, "swing": best["swing"], "before": before, "after": after, "notes": [t for _, t in notes[:4]]}


def _mode_name(m):
    out = ""
    for ch in m or "":
        out += (" " + ch) if ch.isupper() else ch
    return out.title()


def build(session, all_games, tags, names, elo_points, profiles, trigger, now, rec_data=None):
    a, b = tags[0], tags[1]
    gs = session
    start, end = parse(gs[0]["time"]), parse(gs[-1]["time"])
    prior = [g for g in all_games if parse(g["time"]) < start]
    bnames = {}
    for g in all_games:
        for p in g["ours"] + g["enemies"]:
            bnames[p["brawler"]["id"]] = (p["brawler"]["name"] or "").title()
    w, l, d = _wl(gs)
    pw, pl, _ = _wl(prior)
    # flow: running score and streaks
    flow, net, streak, best_w, best_l = [], 0, 0, 0, 0
    for i, g in enumerate(gs):
        r = g["result"]
        net += 1 if r == "victory" else -1 if r == "defeat" else 0
        if r == "victory":
            streak = streak + 1 if streak > 0 else 1
        elif r == "defeat":
            streak = streak - 1 if streak < 0 else -1
        else:
            streak = 0
        best_w, best_l = max(best_w, streak), max(best_l, -streak)
        flow.append({"n": i + 1, "r": {"victory": "v", "defeat": "l"}.get(r, "d"), "net": net, "map": g.get("map"), "mode": g["mode"], "modeId": g.get("modeId"),
                     "me": _ovr(g, a), "co": _ovr(g, b), "b": [(_p(g, x) or {}).get("brawler", {}).get("id") for x in (a, b)]})
    peak = max(f["net"] for f in flow)
    low = min(f["net"] for f in flow)
    players = [_player_part(gs, prior, a, names[a]), _player_part(gs, prior, b, names[b])]
    # MVP: higher average grade this session (ties: more above their usual)
    def mvp_key(p):
        return ((p["ovr"] or 0), (p["ovr"] or 0) - (p["usual"]["ovr"] or 0))
    mvp = max(players, key=mvp_key)["tag"] if all(p["ovr"] is not None for p in players) else None
    # best / worst game: our two grades combined
    graded = [(i, g) for i, g in enumerate(gs) if _ovr(g, a) is not None and _ovr(g, b) is not None]
    wins = [x for x in graded if x[1]["result"] == "victory"] or graded
    losses = [x for x in graded if x[1]["result"] == "defeat"] or graded
    best = max(wins, key=lambda x: _ovr(x[1], a) + _ovr(x[1], b)) if wins else None
    worst = min(losses, key=lambda x: _ovr(x[1], a) + _ovr(x[1], b)) if losses else None
    # maps
    mp = defaultdict(lambda: [0, 0, 0, None])
    for g in gs:
        m = mp[g.get("map") or "?"]
        m[0] += g["result"] == "victory"
        m[1] += g["result"] == "defeat"
        m[2] = g["mode"]
        m[3] = g.get("modeId")
    maps = sorted(({"map": k, "w": v[0], "l": v[1], "mode": v[2], "modeId": v[3]} for k, v in mp.items()),
                  key=lambda x: (-(x["w"] + x["l"]), -x["w"]))
    modes = Counter()
    for g in gs:
        modes[(g["mode"], g.get("modeId"), g["result"])] += 1
    mode_rows = defaultdict(lambda: {"w": 0, "l": 0})
    for (m, mid, r), n in modes.items():
        mode_rows[(m, mid)]["w" if r == "victory" else "l" if r == "defeat" else "d"] = mode_rows[(m, mid)].get("w" if r == "victory" else "l" if r == "defeat" else "d", 0) + n
    mode_list = sorted(({"mode": m, "modeId": mid, "w": v.get("w", 0), "l": v.get("l", 0)} for (m, mid), v in mode_rows.items()),
                       key=lambda x: -(x["w"] + x["l"]))
    # enemy brawlers that beat us: faced 2+ times, most losses
    en = defaultdict(lambda: [0, 0])
    for g in gs:
        for e in {e["brawler"]["id"] for e in g["enemies"]}:
            en[e][0] += 1
            en[e][1] += g["result"] == "defeat"
    threats = sorted(({"id": k, "name": bnames.get(k), "faced": v[0], "lost": v[1]} for k, v in en.items() if v[0] >= 2 and v[1] >= 2),
                     key=lambda x: (-x["lost"], -x["lost"] / x["faced"], -x["faced"]))[:4]
    # randoms
    rnds = [(i, g, _rand(g)) for i, g in enumerate(gs)]
    rnds = [(i, g, r) for i, g, r in rnds if r and r.get("grade")]
    rb = max(rnds, key=lambda x: x[2]["grade"]["ovr"]) if rnds else None
    rw = min(rnds, key=lambda x: x[2]["grade"]["ovr"]) if rnds else None
    def rnd_entry(x):
        i, g, r = x
        return {"n": i + 1, "time": g["time"], "result": g["result"], "map": g.get("map"), "name": r.get("name"),
                "brawler": r["brawler"], "kills": r["kills"], "deaths": r["deaths"], "damage": r.get("damage"), "grade": r["grade"]}
    randoms = {"ovr": _avg([r["grade"]["ovr"] for _, _, r in rnds]), "usual": _usual(prior, "randoms")["ovr"],
               "best": rnd_entry(rb) if rb else None, "worst": rnd_entry(rw) if rw and rw is not rb else None}
    # badges and records from this session's games
    badges, records = [], []
    for i, g in enumerate(gs):
        for e in g.get("badges") or []:
            p = _p(g, e["who"]) if e["who"] in (a, b) else (_rand(g) if e["who"] == "randoms" else None)
            badges.append({"badge": e["badge"], "who": e["who"], "n": i + 1, "time": g["time"], "map": g.get("map"),
                           "name": (p or {}).get("name"), "brawler": (p or {}).get("brawler")})
        for r in g.get("records") or []:
            p = _p(g, r.get("who")) if r.get("who") in (a, b) else (_rand(g) if r.get("who") == "randoms" else None)
            top = ((rec_data or {}).get(r["record"]) or {}).get("top") or []
            ent = top[r["rank"] - 1] if len(top) >= r["rank"] else None
            ent = ent if ent and ent.get("time") == g["time"] else None
            records.append({"record": r["record"], "rank": r["rank"], "who": r.get("who"), "n": i + 1, "time": g["time"],
                            "map": g.get("map"), "name": (p or {}).get("name"), "brawler": (p or {}).get("brawler"),
                            "value": ent.get("value") if ent else None, "grade": ent.get("grade") if ent else None})
    records.sort(key=lambda r: (r["rank"], r["n"]))
    # numbers
    durs = [g["duration"] for g in gs if g.get("duration")]
    win_durs = [(g["duration"], i) for i, g in enumerate(gs) if g.get("duration") and g["result"] == "victory" and not g.get("short")]
    long_i = max(range(len(gs)), key=lambda i: gs[i].get("duration") or 0)
    numbers = {"kills": sum(p["kills"] for p in players), "deaths": sum(p["deaths"] for p in players),
               "damage": sum(p["damage"] for p in players), "healing": sum(p["healing"] for p in players),
               "stars": sum(p["stars"] for p in players), "playSeconds": sum(durs),
               "longest": {"n": long_i + 1, "s": gs[long_i].get("duration"), "map": gs[long_i].get("map"), "result": gs[long_i]["result"]},
               "fastestWin": ({"n": min(win_durs)[1] + 1, "s": min(win_durs)[0], "map": gs[min(win_durs)[1]].get("map")} if win_durs else None),
               "teamKills": sum(p["kills"] for g in gs for p in g["ours"]),
               "enemyKills": sum(p["kills"] for g in gs for p in g["enemies"])}
    return {
        "v": VERSION, "id": sid(gs), "created": iso(now), "trigger": trigger,
        "start": gs[0]["time"], "end": gs[-1]["time"], "minutes": round((end - start).total_seconds() / 60) + 3,
        "games": len(gs), "w": w, "l": l, "d": d,
        "usualWr": round(pw / (pw + pl), 3) if pw + pl else None,
        "names": {a: names[a], b: names[b]}, "tags": [a, b],
        "elo": elo_part(elo_points, tags, start, end, profiles, now),
        "flow": flow, "peak": peak, "low": low, "streaks": {"win": best_w, "loss": best_l},
        "turn": _turn(gs, a, b, names, bnames),
        "players": players, "mvp": mvp,
        "best": _brief(best[1], best[0]) if best else None,
        "worst": _brief(worst[1], worst[0]) if worst and (not best or worst[0] != best[0]) else None,
        "maps": maps, "modes": mode_list, "threats": threats, "randoms": randoms,
        "badges": badges, "records": records, "numbers": numbers,
        "bnames": {str(k): v for k, v in bnames.items() if any(k == f for fl in flow for f in fl["b"]) or any(k == t["id"] for t in threats)},
    }


def index_entry(w):
    return {"id": w["id"], "start": w["start"], "end": w["end"], "games": w["games"], "w": w["w"], "l": w["l"], "d": w["d"],
            "elo": ({"delta": next(iter(w["elo"]["players"].values()))["delta"], "end": next(iter(w["elo"]["players"].values()))["end"],
                     "shared": w["elo"]["shared"], "players": {t: p["delta"] for t, p in w["elo"]["players"].items()}} if w.get("elo") else None),
            "grades": {p["tag"]: p["ovr"] for p in w["players"]}, "mvp": w["mvp"], "trigger": w["trigger"], "created": w["created"],
            "top": [p["brawlers"][0]["id"] for p in w["players"] if p["brawlers"]]}


def save(w, letters=None):
    write_json(OUT_DIR / ("%s.json" % w["id"]), w)
    idx = read_json(INDEX, {"wrapped": []})
    items = [e for e in idx.get("wrapped", []) if e["id"] != w["id"]]
    items.append(index_entry(w))
    items.sort(key=lambda e: e["start"], reverse=True)
    write_json(INDEX, {"letters": letters or idx.get("letters"), "wrapped": items})


def _context():
    cfg = read_json(CONFIG, {})
    players = cfg.get("players") or []
    tags = ["#" + p["tag"].upper().lstrip("#").replace("O", "0") for p in players][:2]
    nm = read_json(NAMES, {})
    names = {t: (nm.get("names") or {}).get(t) or t for t in tags}
    profiles = nm.get("profiles") or {}
    points = sorted(read_json(ELO, {}).get("points") or [], key=lambda p: p["t"])
    return tags, names, profiles, points


def maybe_wrap(trigger, now=None, battles=None, profiles=None, records=None):
    """Called by poll.py at the end of every run. Never raises."""
    try:
        now = now or datetime.now(timezone.utc)
        if trigger not in ("schedule", "workflow_dispatch"):
            log("not created on %s runs (only scheduled and manual runs make one)" % trigger)
            return
        battles = battles or read_json(BATTLES, {})
        games = sorted(battles.get("games") or [], key=lambda g: g["time"])
        tags, names, file_profiles, points = _context()
        profiles = profiles or file_profiles
        if len(tags) < 2 or not games:
            log("needs two players and some duo games")
            return
        sessions = sessions_of(games)
        done = {e["id"]: e for e in read_json(INDEX, {"wrapped": []}).get("wrapped", [])}
        if trigger == "workflow_dispatch":
            todo = [sessions[-1]]
        else:
            todo = [s for s in sessions if now - parse(s[-1]["time"]) <= LOOKBACK]
            if not todo:
                log("no session in the last %d hours" % (LOOKBACK.total_seconds() // 3600))
                return
        for s in todo:
            label = "Session of %s (%d games)" % (s[0]["time"], len(s))
            ended = now - parse(s[-1]["time"]) >= WAIT_AFTER
            prev = done.get(sid(s))
            if trigger == "schedule" and not ended:
                log("%s: last game %d min ago, waiting until 30 min" % (label, (now - parse(s[-1]["time"])).total_seconds() // 60))
                continue
            if prev and prev["games"] >= len(s):
                log("%s: already wrapped, skipping" % label)
                continue
            if len(s) < MIN_GAMES:
                log("%s: only %d games, need at least %d, so no Wrapped" % (label, len(s), MIN_GAMES))
                continue
            w = build(s, games, tags, names, points, profiles, "manual" if trigger == "workflow_dispatch" else "auto", now, records)
            w["letters"] = (battles.get("config") or {}).get("letters")
            save(w, w["letters"])
            log("%s: %s Wrapped %s (%d-%d)" % (label, "rebuilt" if prev else "created", w["id"], w["w"], w["l"]))
    except Exception as e:  # noqa: BLE001
        print("::warning::Wrapped: skipped: %s: %s" % (type(e).__name__, e), flush=True)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", help="date (YYYY-MM-DD, local PT) or session id; default: latest")
    ap.add_argument("--trigger", default="manual")
    args = ap.parse_args()
    battles = read_json(BATTLES, {})
    games = sorted(battles.get("games") or [], key=lambda g: g["time"])
    tags, names, profiles, points = _context()
    ss = sessions_of(games)
    pick = ss[-1]
    if args.session:
        pt = timezone(timedelta(hours=-8))
        m = [s for s in ss if sid(s) == args.session or parse(s[0]["time"]).astimezone(pt).strftime("%Y-%m-%d") == args.session]
        if not m:
            sys.exit("no session matches %s" % args.session)
        pick = max(m, key=len)
    if len(pick) < MIN_GAMES:
        sys.exit("only %d games in that session (need %d)" % (len(pick), MIN_GAMES))
    rec = read_json(ROOT / "docs" / "stats.json", {}).get("records")
    w = build(pick, games, tags, names, points, profiles, args.trigger, datetime.now(timezone.utc), rec)
    w["letters"] = (battles.get("config") or {}).get("letters")
    save(w, w["letters"])
    print("wrote", w["id"], "%d-%d" % (w["w"], w["l"]), "elo", w["elo"] and {t: p["delta"] for t, p in w["elo"]["players"].items()},
          "turn", w["turn"] and (w["turn"]["at"], w["turn"]["notes"]))
