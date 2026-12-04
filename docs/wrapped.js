/* Session Wrapped: the archive (Wrapped tab) and the tap-through story for one session.
   Data: wrapped/index.json and wrapped/<id>.json, written by scripts/wrapped.py.
   Uses the page's own helpers through window.SiteKit (badge medals, brawler icons, grade badges). */
(function () {
  "use strict";
  var CDN = "https://cdn.brawlify.com/";
  var root = null, K = null, IDX = null, loading = false, cache = {};
  var ST = null; // story state
  var LET = null; // grade letter cutoffs (from the archive index)

  var CROWN = '<svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor"><path d="M3 8l4.5 4L12 5l4.5 7L21 8l-2 11H5z"/></svg>';
  var PAUSE = '<svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor"><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/></svg>', PLAY = '<svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>';
  function rankName(r) { return title(r).replace(/\b(Iii|Ii|Iv|I)\b/g, function (x) { return x.toUpperCase(); }); }
  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function title(s) { return String(s || "").toLowerCase().replace(/(^|[\s\-.&])([a-z])/g, function (m, a, b) { return a + b.toUpperCase(); }); }
  function modeName(m) { return m ? title(String(m).replace(/([a-z])([A-Z])/g, "$1 $2")) : ""; }
  function getJSON(url) { return fetch(url + "?t=" + Date.now(), { cache: "no-store" }).then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); }); }
  function img(id, cls) { return id ? '<img class="' + (cls || "wbi") + '" src="' + CDN + "brawlers/borderless/" + id + '.png" alt="" onerror="this.style.visibility=\'hidden\'">' : ""; }
  function modeImg(mid, cls) { return mid == null ? "" : '<img class="' + (cls || "wmi") + '" src="' + CDN + "game-modes/regular/" + (48000000 + mid) + '.png" alt="" onerror="this.remove()">'; }
  function kText(v) { return v >= 1e6 ? (v / 1e6).toFixed(2) + "M" : v >= 1000 ? (v / 1000).toFixed(1) + "k" : String(Math.round(v || 0)); }
  function secs(v) { return Math.floor(v / 60) + ":" + ("0" + (v % 60)).slice(-2); }
  function sign(n) { return (n > 0 ? "+" : n < 0 ? "−" : "±") + Math.abs(n); }
  function d0(t) { return new Date(t); }
  function dayLabel(t) { return d0(t).toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" }); }
  function shortDay(t) { return d0(t).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" }); }
  function clock(t) { return d0(t).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" }); }
  function letterOf(ovr) {
    var L = (ST && ST.W.letters) || LET || { S: 85, A: 76, B: 67, C: 58 };
    return ovr >= L.S ? "S" : ovr >= L.A ? "A" : ovr >= L.B ? "B" : ovr >= L.C ? "C" : "D";
  }
  function grade(ovr, big) {
    if (ovr == null) return '<span class="gr none"><b>–</b></span>';
    var L = letterOf(ovr);
    return '<span class="gr g' + L + (big ? " wgbig" : "") + '"><b>' + L + "</b><small>" + Math.round(ovr) + "</small></span>";
  }
  function rec(w, l, d) { return w + "–" + l + (d ? "–" + d : ""); }
  function bn(W, id) { return (W.bnames && W.bnames[id]) || "?"; }
  function wa(d, inner, cls) { return '<div class="wa' + (cls ? " " + cls : "") + '" style="--d:' + d + 'ms">' + inner + "</div>"; }
  function count(n, fmt) { return '<span class="wcount" data-to="' + n + '"' + (fmt ? ' data-fmt="' + fmt + '"' : "") + ">0</span>"; }

  // ---------- archive ----------
  function load() {
    if (IDX || loading) return;
    loading = true;
    root.innerHTML = '<div class="wh"><p class="wempty">Loading…</p></div>';
    getJSON("wrapped/index.json").then(function (d) { IDX = d.wrapped || []; LET = d.letters || null; })
      .catch(function () { IDX = []; })
      .then(function () { loading = false; renderArchive(); openFromHash(); });
  }
  function renderArchive() {
    var names = K.names();
    var h = '<div class="wh"><div class="wh-hero"><div class="wh-logo">W</div><div><b>SESSION WRAPPED</b><small>A story recap of every session we play together</small></div></div>';
    if (!IDX.length) {
      h += '<p class="wempty">No Wrapped yet. One is made automatically 30 minutes after a session of 10+ games ends, or right away when the workflow is run by hand.</p></div>';
      root.innerHTML = h; return;
    }
    IDX.forEach(function (e, i) {
      var won = e.w > e.l, elo = e.elo;
      h += '<button type="button" class="wcard' + (i === 0 ? " latest" : "") + (won ? " up" : e.w < e.l ? " dn" : "") + '" data-id="' + esc(e.id) + '">' +
        (i === 0 ? '<span class="wlatest">Latest session</span>' : "") +
        '<span class="wc-top"><span class="wc-day"><b>' + esc(shortDay(e.start)) + "</b><small>" + esc(clock(e.start)) + " – " + esc(clock(e.end)) + " · " + e.games + " games</small></span>" +
        '<span class="wc-rec">' + rec(e.w, e.l, e.d) + "</span></span>" +
        '<span class="wc-bot">' + (elo ? '<span class="wpts ' + (elo.delta >= 0 ? "up" : "dn") + '">' + sign(elo.delta) + " pts</span>" : '<span class="wpts na">Points not tracked</span>') +
        Object.keys(e.grades || {}).map(function (t) { return '<span class="wc-g">' + grade(e.grades[t]) + "<small>" + esc(names[t] || "") + (e.mvp === t ? " ★" : "") + "</small></span>"; }).join("") +
        '<span class="wc-br">' + (e.top || []).map(function (id) { return img(id, "wcbi"); }).join("") + '</span><span class="wplay">▶</span></span></button>';
    });
    h += '<p class="wfoot">Made automatically 30 minutes after a session of 10+ games (games less than 30 minutes apart), or right away when the workflow is run by hand. Tap one to watch it.</p></div>';
    root.innerHTML = h;
  }
  function openFromHash() {
    var m = /^#wrapped\/(.+)$/.exec(location.hash);
    if (m && IDX && IDX.some(function (e) { return e.id === m[1]; })) openStory(m[1]);
  }

  // ---------- story ----------
  function openStory(id) {
    var go = function (W) { startStory(W); };
    if (cache[id]) return go(cache[id]);
    getJSON("wrapped/" + id + ".json").then(function (W) { cache[id] = W; go(W); })
      .catch(function (e) { alert("Could not load this Wrapped (" + e.message + ")"); });
  }

  function slides(W) {
    var names = W.names, A = W.tags[0], B = W.tags[1], out = [];
    var won = W.w > W.l, even = W.w === W.l;
    // 1. intro
    out.push({ k: "intro", bg: "intro", html:
      wa(0, '<div class="wkick">Session Wrapped</div>') +
      wa(150, '<h1 class="wbig">' + esc(dayLabel(W.start)) + "</h1>") +
      wa(350, '<p class="wsub">' + esc(clock(W.start)) + " – " + esc(clock(W.end)) + " · " + W.minutes + " min</p>") +
      wa(600, '<div class="wmega">' + count(W.games) + "<small>games together</small></div>") +
      wa(900, '<div class="wduo">' + W.players.map(function (p) { return '<span>' + img(p.brawlers[0] && p.brawlers[0].id, "wbi lg") + "<b>" + esc(p.name) + "</b></span>"; }).join('<i>+</i>') + "</div>") });

    // 2. result + ranked points
    var wr = W.games ? W.w / Math.max(1, W.w + W.l) : 0, elo = W.elo, ep = elo && elo.players[A] || (elo && elo.players[B]);
    var eloHtml = "";
    if (ep) {
      var both = !elo.shared ? Object.keys(elo.players).map(function (t) { var p = elo.players[t]; return "<div>" + esc(names[t]) + ": " + p.start + " → " + p.end + " (" + sign(p.delta) + ")</div>"; }).join("") : "";
      eloHtml = wa(900, '<div class="wpts-big ' + (ep.delta >= 0 ? "up" : "dn") + '"><span class="wcount" data-to="' + ep.delta + '" data-fmt="sign">0</span><small>ranked points</small></div>') +
        wa(1100, '<p class="wsub">' + ep.start + " → " + ep.end + (ep.rank ? " · " + esc(rankName(ep.rank)) : "") + "</p>" + (both ? '<div class="wsmall">' + both + "</div>" : "") + spark(ep.line));
    } else eloHtml = wa(900, '<p class="wsub dim">Ranked points weren\'t being tracked yet for this session.</p>');
    out.push({ k: "result", bg: won ? "win" : even ? "even" : "loss", html:
      wa(0, '<div class="wkick">The result</div>') +
      wa(200, '<div class="wscore' + (String(W.w).length + String(W.l).length + (W.d ? 1 + String(W.d).length : 0) > 4 ? " long" : "") + '"><span class="w">' + count(W.w) + '</span><i>–</i><span class="l">' + count(W.l) + "</span>" + (W.d ? '<i>–</i><span class="d">' + W.d + "</span>" : "") + "</div>") +
      wa(500, '<p class="wsub">' + Math.round(wr * 100) + "% win rate" + (W.usualWr != null ? " · usually " + Math.round(W.usualWr * 100) + "%" : "") + "</p>") +
      wa(650, wrBar(wr, W.usualWr)) + eloHtml });

    // 3. flow
    out.push({ k: "flow", bg: "flow", dur: 10000, html:
      wa(0, '<div class="wkick">How it went</div>') +
      wa(150, '<h2 class="wh2">Game by game</h2>') +
      '<div class="wchips">' + W.flow.map(function (f, i) { return '<span class="wchip ' + f.r + '" style="--d:' + (300 + i * 45) + 'ms">' + (f.r === "v" ? "W" : f.r === "d" ? "D" : "L") + "</span>"; }).join("") + "</div>" +
      wa(400 + W.flow.length * 45, flowChart(W, null)) +
      wa(700 + W.flow.length * 45, '<div class="wstreaks"><div><b>' + W.streaks.win + "</b><small>longest win streak</small></div><div><b>" + W.streaks.loss +
        "</b><small>longest losing streak</small></div><div><b>" + sign(W.flow[W.flow.length - 1].net) + "</b><small>net wins</small></div></div>") });

    // 4. turning point
    var T = W.turn;
    if (T) {
      var b = T.before, a = T.after, head = rec(b.w, b.l, b.d) + " through game " + T.at + ", then " + rec(a.w, a.l, a.d);
      out.push({ k: "turn", bg: T.up ? "turnup" : "turndn", dur: 13000, html:
        wa(0, '<div class="wkick">Where it turned</div>') +
        wa(200, '<h2 class="wh2 xl">' + esc(head) + "</h2>") +
        wa(500, flowChart(W, T.at)) +
        wa(800, '<div class="wtbl"><div class="r h"><span></span><span>Games 1–' + T.at + "</span><span>" + (T.at + 1) + "–" + W.games + "</span></div>" +
          [A, B].map(function (t) { return '<div class="r"><span>' + esc(names[t]) + "</span><span>" + grade(b[t].ovr) + " <small>" + b[t].kd + " K/D</small></span><span>" + grade(a[t].ovr) + " <small>" + a[t].kd + " K/D</small></span></div>"; }).join("") +
          '<div class="r"><span>Randoms</span><span>' + grade(b.rand) + "</span><span>" + grade(a.rand) + "</span></div></div>") +
        (T.notes.length ? wa(1100, '<div class="wnotes"><h4>What changed</h4>' + T.notes.map(function (n, i) { return '<p style="--d:' + (1200 + i * 220) + 'ms">' + esc(n) + "</p>"; }).join("") + "</div>") : "") });
    } else {
      var half = Math.floor(W.flow.length / 2), f1 = W.flow.slice(0, half), f2 = W.flow.slice(half);
      var c = function (fs, r) { return fs.filter(function (f) { return f.r === r; }).length; };
      out.push({ k: "turn", bg: "flow", html:
        wa(0, '<div class="wkick">Where it turned</div>') +
        wa(200, '<h2 class="wh2 xl">It didn\'t. Steady all session.</h2>') +
        wa(500, '<p class="wsub">First half ' + rec(c(f1, "v"), c(f1, "l"), c(f1, "d")) + ", second half " + rec(c(f2, "v"), c(f2, "l"), c(f2, "d")) + ".</p>") +
        wa(700, flowChart(W, null)) });
    }

    // 5. who played best
    var mvp = W.mvp;
    out.push({ k: "mvp", bg: "mvp", dur: 10000, html:
      wa(0, '<div class="wkick">Who played best</div>') +
      '<div class="wmvp">' + W.players.map(function (p, i) {
        var du = p.ovr != null && p.usual.ovr != null ? Math.round(p.ovr - p.usual.ovr) : null;
        var stats = [["dmg", "DMG"], ["kil", "KIL"], ["sur", "SUR"], ["obj", "OBJ"], ["sup", "SUP"]];
        return wa(200 + i * 250, '<div class="wpl' + (p.tag === mvp ? " crown" : "") + '">' + (p.tag === mvp ? '<span class="wcrown">' + CROWN + 'MVP</span>' : "") +
          '<div class="wpl-h">' + grade(p.ovr, true) + "<div><b>" + esc(p.name) + "</b><small>" + (du == null ? "" : (du >= 0 ? "+" : "−") + Math.abs(du) + " vs usual " + Math.round(p.usual.ovr)) + "</small>" +
          "<small>" + p.kills + "/" + p.deaths + " K/D " + (p.kills / Math.max(1, p.deaths)).toFixed(2) + " · " + p.stars + " ★</small></div></div>" +
          '<div class="wbars">' + stats.map(function (s) {
            var v = p.stats[s[0]], u = p.usual.stats[s[0]];
            if (v == null) return "";
            var pos = function (x) { return Math.max(0, Math.min(100, (x - 40) / 59 * 100)); };
            return '<div class="wbr"><span>' + s[1] + '</span><span class="wtrack"><i style="--w:' + pos(v) + '%"></i>' + (u != null ? '<em style="left:' + pos(u) + '%"></em>' : "") +
              "</span><b>" + Math.round(v) + '</b><small class="' + (u != null && v - u >= 3 ? "up" : u != null && v - u <= -3 ? "dn" : "") + '">' + (u != null ? (v - u >= 0 ? "+" : "−") + Math.abs(Math.round(v - u)) : "") + "</small></div>";
          }).join("") + "</div>" +
          '<div class="wlets">' + "SABCD".split("").map(function (L) { var n = p.letters[L] || 0; return n ? '<span class="gr g' + L + '"><b>' + L + "</b><small>×" + n + "</small></span>" : ""; }).join("") + "</div></div>");
      }).join("") + "</div>" +
      wa(800, '<p class="wfine">Bars: this session. Tick: your usual. Grades rate how you played (40–99), not the result.</p>') });

    // 6/7. best and worst game
    if (W.best) out.push(gameSlide(W, W.best, "Best game", "best"));
    if (W.worst) out.push(gameSlide(W, W.worst, "Worst game", "worst"));

    // 8. brawlers
    out.push({ k: "brawlers", bg: "brawlers", html:
      wa(0, '<div class="wkick">Brawlers</div>') +
      W.players.map(function (p, i) {
        var top = p.brawlers.slice(0, 3);
        var star = p.brawlers.filter(function (x) { return x.games >= 2 && x.ovr != null; }).sort(function (x, y) { return y.ovr - x.ovr; })[0];
        return wa(200 + i * 300, '<div class="wbrw"><h4>' + esc(p.name) + "</h4>" + top.map(function (x, j) {
          return '<div class="wbrr' + (star && x.id === star.id ? " star" : "") + '">' + img(x.id, "wbi md") + "<span><b>" + esc(title(x.name)) + "</b><small>" + x.games + " games · " + x.wins + "–" + (x.games - x.wins) +
            (star && x.id === star.id ? " · best performer" : "") + "</small></span>" + grade(x.ovr) + "</div>";
        }).join("") + (star && top.indexOf(star) < 0 ? '<div class="wbrr star">' + img(star.id, "wbi md") + "<span><b>" + esc(title(star.name)) + "</b><small>" + star.games + " games · best performer</small></span>" + grade(star.ovr) + "</div>" : "") + "</div>");
      }).join("") });

    // 9. maps and modes
    var maps = W.maps.filter(function (m) { return m.w + m.l >= 2; });
    var bestMap = maps.slice().sort(function (x, y) { return (y.w - y.l) - (x.w - x.l) || y.w - x.w; })[0];
    var worstMap = maps.slice().sort(function (x, y) { return (x.w - x.l) - (y.w - y.l) || y.l - x.l; })[0];
    out.push({ k: "maps", bg: "maps", html:
      wa(0, '<div class="wkick">Maps and modes</div>') +
      (bestMap ? wa(200, '<div class="wcall up">' + modeImg(bestMap.modeId) + "<span><small>Best map</small><b>" + esc(bestMap.map) + "</b></span><em>" + bestMap.w + "–" + bestMap.l + "</em></div>") : "") +
      (worstMap && worstMap !== bestMap ? wa(400, '<div class="wcall dn">' + modeImg(worstMap.modeId) + "<span><small>Worst map</small><b>" + esc(worstMap.map) + "</b></span><em>" + worstMap.w + "–" + worstMap.l + "</em></div>") : "") +
      wa(600, '<div class="wmodes">' + W.modes.map(function (m) {
        var n = m.w + m.l;
        return '<div class="wmode">' + modeImg(m.modeId) + "<span><b>" + esc(modeName(m.mode)) + '</b><span class="wwl"><i style="flex:' + m.w + '"></i><u style="flex:' + m.l + '"></u></span></span><em>' + m.w + "–" + m.l + "</em></div>";
      }).join("") + "</div>") });

    // 10. what beat us
    if (W.threats.length) out.push({ k: "threats", bg: "threats", html:
      wa(0, '<div class="wkick">What beat us</div>') +
      wa(150, '<h2 class="wh2">The brawlers we couldn\'t handle</h2>') +
      '<div class="wthreats">' + W.threats.map(function (t, i) {
        return wa(350 + i * 200, '<div class="wthr">' + img(t.id, "wbi xl") + "<b>" + esc(t.name) + "</b><small>Lost " + t.lost + " of " + t.faced + "</small></div>");
      }).join("") + "</div>" });

    // 11. randoms
    var R = W.randoms;
    if (R.best) out.push({ k: "randoms", bg: "randoms", html:
      wa(0, '<div class="wkick">Our randoms</div>') +
      wa(150, '<p class="wsub">Average random this session ' + (R.ovr != null ? Math.round(R.ovr) : "–") + (R.usual != null ? " · usually " + Math.round(R.usual) : "") + "</p>") +
      wa(350, randCard(R.best, "Best random", "up")) + (R.worst ? wa(600, randCard(R.worst, "Worst random", "dn")) : "") });

    // 12. badges and records
    if (W.badges.length || W.records.length) out.push({ k: "loot", bg: "loot", dur: 9000, html:
      wa(0, '<div class="wkick">Badges and records</div>') + lootHtml(W) });

    // 13. numbers
    var N = W.numbers;
    out.push({ k: "numbers", bg: "numbers", html:
      wa(0, '<div class="wkick">By the numbers</div>') +
      '<div class="wnums">' +
      [[count(N.kills), "kills (us two)", N.deaths + " deaths"], [count(N.damage, "k"), "damage dealt", kText(N.healing) + " healed"],
       [count(N.stars), "Star Players", "you two"], [secs(N.playSeconds), "in battle", W.games + " games"],
       [secs(N.longest.s), "longest game", "Game " + N.longest.n + (N.longest.map ? " · " + esc(N.longest.map) : "")],
       N.fastestWin ? [secs(N.fastestWin.s), "fastest win", "Game " + N.fastestWin.n + (N.fastestWin.map ? " · " + esc(N.fastestWin.map) : "")] : null,
       [count(N.teamKills), "team kills", "vs " + N.enemyKills + " against us"]
      ].filter(Boolean).map(function (x, i) { return wa(150 + i * 120, '<div class="wnum"><b>' + x[0] + "</b><span>" + x[1] + "</span><small>" + x[2] + "</small></div>"); }).join("") + "</div>" });

    // 14. summary card
    out.push({ k: "summary", bg: "summary", dur: 0, html:
      wa(0, '<div class="wkick">Your session</div>') +
      wa(150, '<div class="wsumimg"><canvas width="1080" height="1350" aria-label="Summary card"></canvas></div>') +
      wa(400, '<div class="wact"><button type="button" class="wbtn pri" data-w="save">Save image</button>' +
        (navigator.share ? '<button type="button" class="wbtn" data-w="share">Share</button>' : "") +
        '<button type="button" class="wbtn" data-w="replay">Replay</button></div>') });
    return out;
  }

  function wrBar(wr, usual) {
    return '<div class="wwr"><i style="--w:' + Math.round(wr * 100) + '%"></i>' + (usual != null ? '<em style="left:' + Math.round(usual * 100) + '%"><small>usual</small></em>' : "") + "</div>";
  }
  function spark(line) {
    if (!line || line.length < 2) return "";
    var vs = line.map(function (p) { return p.v; }), lo = Math.min.apply(null, vs), hi = Math.max.apply(null, vs), W = 280, H = 60;
    if (hi === lo) hi = lo + 1;
    var pts = line.map(function (p, i) { return [i / (line.length - 1) * W, H - 6 - (p.v - lo) / (hi - lo) * (H - 12)]; });
    var d = pts.map(function (p, i) { return (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1); }).join("");
    return '<svg class="wspark" viewBox="-4 0 ' + (W + 8) + " " + H + '"><path d="' + d + '" pathLength="1"/>' + pts.map(function (p) { return '<circle cx="' + p[0] + '" cy="' + p[1] + '" r="3.5"/>'; }).join("") + "</svg>";
  }
  function flowChart(W, at) {
    var f = W.flow, n = f.length, w = 320, h = 120, pad = 8;
    var lo = Math.min(0, W.low), hi = Math.max(0, W.peak), span = Math.max(1, hi - lo);
    var x = function (i) { return pad + i / n * (w - 2 * pad); }, y = function (v) { return pad + (hi - v) / span * (h - 2 * pad); };
    var pts = [[x(0), y(0)]].concat(f.map(function (g, i) { return [x(i + 1), y(g.net)]; }));
    var d = pts.map(function (p, i) { return (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1); }).join("");
    var area = d + "L" + pts[pts.length - 1][0].toFixed(1) + " " + y(0).toFixed(1) + "L" + pts[0][0].toFixed(1) + " " + y(0).toFixed(1) + "Z";
    var mark = at != null ? '<line class="wturn" x1="' + x(at) + '" x2="' + x(at) + '" y1="2" y2="' + (h - 2) + '"/><text x="' + (x(at) + 4) + '" y="12">game ' + at + "</text>" : "";
    var dots = f.map(function (g, i) { return '<circle class="' + g.r + '" cx="' + x(i + 1).toFixed(1) + '" cy="' + y(g.net).toFixed(1) + '" r="2.6"/>'; }).join("");
    return '<svg class="wflow" viewBox="0 0 ' + w + " " + h + '"><line class="wzero" x1="0" x2="' + w + '" y1="' + y(0) + '" y2="' + y(0) + '"/>' +
      '<path class="warea" d="' + area + '"/><path class="wline" d="' + d + '" pathLength="1"/>' + dots + mark + "</svg>";
  }
  function gameSlide(W, g, label, cls) {
    var res = g.result === "victory" ? "WIN" : g.result === "defeat" ? "LOSS" : "DRAW";
    var row = function (p) {
      var nm = p.who === "randoms" ? (p.name || "Random") : W.names[p.who] || p.name;
      return '<div class="wgr">' + img(p.brawler.id, "wbi md") + "<span><b>" + esc(nm) + (p.star ? " ★" : "") + "</b><small>" + esc(title(p.brawler.name)) + " · " + p.kills + "/" + p.deaths + " · " + kText(p.damage) + " dmg</small></span>" + grade(p.grade && p.grade.ovr) + "</div>";
    };
    return { k: cls, bg: cls, html:
      wa(0, '<div class="wkick">' + label + "</div>") +
      wa(200, '<div class="wgame-h">' + modeImg(g.modeId, "wmi lg") + "<span><b>" + esc(g.map || modeName(g.mode)) + "</b><small>Game " + g.n + " · " + esc(modeName(g.mode)) + " · " + (g.duration ? secs(g.duration) : "?") + '</small></span><span class="wres ' + g.result + '">' + res + "</span></div>") +
      wa(450, '<div class="wgame">' + g.ours.map(row).join("") + '<div class="wvs"><small>VS</small>' + g.enemies.map(function (e) { return img(e.brawler.id, "wbi"); }).join("") + "</div></div>") +
      wa(750, '<button type="button" class="wbtn" data-w="battle" data-t="' + esc(g.time) + '">View in Battle Log →</button>') };
  }
  function randCard(r, label, cls) {
    return '<div class="wrand ' + cls + '">' + img(r.brawler.id, "wbi lg") + "<span><small>" + label + "</small><b>" + esc(r.name || "Random") + "</b><small>" + esc(title(r.brawler.name)) +
      " · " + r.kills + "/" + r.deaths + " · Game " + r.n + (r.map ? " · " + esc(r.map) : "") + "</small></span>" + grade(r.grade.ovr, true) + "</div>";
  }
  function whoName(W, who, name) { return who === "team" ? "Team" : who === "randoms" ? (name || "Random") + " (random)" : W.names[who] || who; }
  function lootHtml(W) {
    var BADGES = K.badges(), RECS = K.records(), bById = {}, rById = {};
    BADGES.forEach(function (b) { bById[b.id] = b; });
    RECS.forEach(function (r) { rById[r.id] = r; });
    var h = "";
    // Same badge earned more than once by the same player (or team) shows once with a count.
    var groups = [], gk = {};
    W.badges.forEach(function (e) {
      if (!bById[e.badge]) return;
      var k = e.badge + "|" + e.who + "|" + (e.who === "randoms" ? "" : "");
      if (!gk[k]) { gk[k] = { e: e, n: 0, games: [] }; groups.push(gk[k]); }
      gk[k].n++; gk[k].games.push(e.n);
    });
    groups.sort(function (x, y) { return y.n - x.n; });
    var total = groups.reduce(function (t, g) { return t + g.n; }, 0), shownB = groups.slice(0, 6);
    if (groups.length) h += wa(150, '<h4 class="wh4">' + total + " badge" + (total === 1 ? "" : "s") + " earned</h4>") + '<div class="wbadges">' + shownB.map(function (g, i) {
      var b = bById[g.e.badge], who = g.e.who === "randoms" ? (g.n > 1 ? "Randoms" : whoName(W, "randoms", g.e.name)) : whoName(W, g.e.who);
      return wa(250 + i * 110, '<div class="wbadge r-' + b.rarity + '">' + K.medal(b, 46) + "<span><b>" + esc(b.name) + (g.n > 1 ? '<span class="wx2">×' + g.n + "</span>" : "") + "</b><small>" + esc(who) +
        " · game" + (g.games.length > 1 ? "s " : " ") + g.games.join(", ") + "</small></span></div>");
    }).join("") + "</div>" + (groups.length > 6 ? '<p class="wfine">+' + (groups.length - 6) + " more</p>" : "");
    var bs = shownB;
    var rs = W.records.filter(function (r) { return rById[r.record]; });
    if (rs.length) h += wa(300 + Math.min(9, bs.length) * 110, '<h4 class="wh4">Records set</h4>') + '<div class="wrecs">' + rs.slice(0, 4).map(function (r, i) {
      var R = rById[r.record], v = r.value != null ? R.fmt(r.value, { grade: r.grade }) : null;
      return wa(400 + Math.min(9, bs.length) * 110 + i * 120, '<div class="wrec p' + r.rank + '"><span class="rk">' + r.rank + "</span><span><b>" + esc(R.title) + "</b><small>" + esc(whoName(W, r.who, r.name)) +
        (r.brawler ? " · " + esc(title(r.brawler.name)) : "") + " · game " + r.n + "</small></span>" + (v ? "<em>" + esc(String(v[0])) + "<small>" + esc(v[1]) + "</small></em>" : "") + "</div>");
    }).join("") + "</div>";
    return h;
  }

  // ---------- player ----------
  function startStory(W) {
    closeStory(true);
    var S = slides(W);
    var el = document.createElement("div");
    el.className = "wstory";
    el.innerHTML = '<div class="wframe"><div class="wprog">' + S.map(function () { return "<span><i></i></span>"; }).join("") + "</div>" +
      '<div class="whdr"><span><b>SESSION WRAPPED</b><small>' + esc(shortDay(W.start)) + '</small></span><button type="button" class="wpause" data-w="pause" aria-label="Pause">' + PAUSE + '</button><button type="button" class="wx" data-w="close" aria-label="Close">✕</button></div>' +
      S.map(function (s, i) { return '<section class="wslide bg-' + s.bg + '" data-i="' + i + '"><div class="win">' + s.html + "</div></section>"; }).join("") +
      '<button type="button" class="wnav prev" data-w="prev" aria-label="Previous"></button><button type="button" class="wnav next" data-w="next" aria-label="Next"></button></div>';
    document.body.appendChild(el);
    document.documentElement.classList.add("wlock");
    ST = { W: W, S: S, el: el, i: -1, timer: null, paused: false, left: 0, started: 0 };
    try { history.replaceState(null, "", "#wrapped/" + W.id); } catch (e) {}
    el.addEventListener("click", onStoryClick);
    el.addEventListener("pointerdown", onDown);
    el.addEventListener("pointerup", onUp);
    el.addEventListener("pointercancel", onUp);
    el.addEventListener("touchstart", onTouchStart, { passive: true });
    el.addEventListener("touchend", onTouchEnd, { passive: true });
    go(0);
  }
  function closeStory(silent) {
    if (!ST) return;
    clearTimeout(ST.timer);
    ST.el.remove();
    ST = null;
    document.documentElement.classList.remove("wlock");
    if (!silent) try { history.replaceState(null, "", "#wrapped"); } catch (e) {}
  }
  function go(i) {
    if (!ST) return;
    if (i < 0) i = 0;
    if (i >= ST.S.length) { closeStory(); return; }
    clearTimeout(ST.timer);
    ST.i = i;
    var secs = ST.el.querySelectorAll(".wslide"), bars = ST.el.querySelectorAll(".wprog span");
    secs.forEach(function (s, k) { s.classList.toggle("on", k === i); s.classList.toggle("past", k < i); });
    bars.forEach(function (b, k) { b.className = k < i ? "done" : ""; b.firstChild.style.animation = "none"; });
    var cur = secs[i];
    // restart animations
    cur.querySelectorAll(".wa, .wchip, .wnotes p").forEach(function (x) { x.style.animation = "none"; x.offsetHeight; x.style.animation = ""; });
    countUp(cur);
    if (ST.S[i].k === "summary") drawSummary(cur.querySelector("canvas"), ST.W);
    var dur = ST.S[i].dur === 0 ? 0 : ST.S[i].dur || 7500;
    ST.dur = dur; ST.left = dur;
    var bar = bars[i].firstChild;
    bar.offsetHeight;
    if (dur) { bar.style.animation = "wfill " + dur + "ms linear forwards"; run(); }
    else bars[i].className = "done";
    setPaused(false);
  }
  function run() { ST.started = Date.now(); clearTimeout(ST.timer); if (ST.left > 0) ST.timer = setTimeout(function () { go(ST.i + 1); }, ST.left); }
  function setPaused(p) {
    if (!ST) return;
    ST.paused = p;
    var bar = ST.el.querySelectorAll(".wprog span")[ST.i].firstChild;
    ST.el.classList.toggle("paused", p);
    ST.el.querySelector(".wpause").innerHTML = p ? PLAY : PAUSE;
    if (!ST.dur) return;
    if (p) { clearTimeout(ST.timer); ST.left -= Date.now() - ST.started; bar.style.animationPlayState = "paused"; }
    else { bar.style.animationPlayState = "running"; run(); }
  }
  var downAt = 0, held = false;
  function onDown(e) {
    if (e.target.closest(".wbtn, .wx, .wpause")) return;
    downAt = Date.now(); held = false;
    ST.holdT = setTimeout(function () { held = true; if (!ST.paused) { setPaused(true); ST.holdPause = true; } }, 260);
  }
  function onUp() { if (!ST) return; clearTimeout(ST.holdT); if (ST.holdPause) { ST.holdPause = false; setPaused(false); } }
  var ty = 0, tx = 0;
  function onTouchStart(e) { ty = e.touches[0].clientY; tx = e.touches[0].clientX; }
  function onTouchEnd(e) {
    var t = e.changedTouches[0], dy = t.clientY - ty, dx = t.clientX - tx;
    if (dy > 110 && Math.abs(dx) < 80) closeStory();
  }
  function onStoryClick(e) {
    var b = e.target.closest("[data-w]");
    if (!b || held) { held = false; return; }
    var a = b.dataset.w;
    if (a === "close") closeStory();
    else if (a === "pause") setPaused(!ST.paused);
    else if (a === "next") go(ST.i + 1);
    else if (a === "prev") go(ST.i - 1);
    else if (a === "replay") go(0);
    else if (a === "battle") { var t = b.dataset.t; closeStory(true); K.openBattle(t); }
    else if (a === "save") saveImage(false);
    else if (a === "share") saveImage(true);
  }
  document.addEventListener("keydown", function (e) {
    if (!ST) return;
    if (e.key === "Escape") closeStory();
    else if (e.key === "ArrowRight") go(ST.i + 1);
    else if (e.key === "ArrowLeft") go(ST.i - 1);
    else if (e.key === " ") { e.preventDefault(); setPaused(!ST.paused); }
  });

  function countUp(scope) {
    scope.querySelectorAll(".wcount").forEach(function (el) {
      var to = +el.dataset.to, fmt = el.dataset.fmt, t0 = null, D = 1100;
      var delay = (parseFloat((el.closest(".wa") || {}).style ? el.closest(".wa").style.getPropertyValue("--d") : 0) || 0);
      var show = function (v) { el.textContent = fmt === "k" ? kText(v) : fmt === "sign" ? sign(Math.round(v)) : Math.round(v).toLocaleString(); };
      show(0);
      setTimeout(function () {
        requestAnimationFrame(function step(ts) {
          if (!t0) t0 = ts;
          var p = Math.min(1, (ts - t0) / D), e = 1 - Math.pow(1 - p, 3);
          show(to * e);
          if (p < 1 && document.body.contains(el)) requestAnimationFrame(step);
        });
      }, delay);
    });
  }

  // ---------- summary image ----------
  var imgCache = {};
  function loadImg(src) {
    if (imgCache[src]) return imgCache[src];
    return imgCache[src] = new Promise(function (res) {
      var im = new Image(); im.crossOrigin = "anonymous";
      im.onload = function () { res(im); }; im.onerror = function () { res(null); };
      im.src = src;
    });
  }
  function drawSummary(cv, W) {
    if (!cv || cv.dataset.done === W.id) return;
    cv.dataset.done = W.id;
    var ctx = cv.getContext("2d"), A = W.tags[0], B = W.tags[1];
    var ids = W.players.map(function (p) { return p.brawlers.slice(0, 3).map(function (b) { return b.id; }); });
    var fonts = document.fonts ? Promise.all([document.fonts.load('800 80px "Barlow Condensed"'), document.fonts.load('700 40px "Barlow Condensed"')]).catch(function () {}) : Promise.resolve();
    var imgs = Promise.all([].concat(ids[0], ids[1]).map(function (id) { return loadImg(CDN + "brawlers/borderless/" + id + ".png"); }));
    Promise.all([fonts, imgs]).then(function (r) {
      var ims = r[1], X = 1080, Y = 1350, won = W.w > W.l;
      var g = ctx.createLinearGradient(0, 0, X, Y);
      g.addColorStop(0, won ? "#0f6b4a" : W.w === W.l ? "#3b3f8f" : "#7a1f3d"); g.addColorStop(.55, "#1b1446"); g.addColorStop(1, "#0b0b1a");
      ctx.fillStyle = g; ctx.fillRect(0, 0, X, Y);
      // glow
      var rg = ctx.createRadialGradient(880, 160, 10, 880, 160, 520);
      rg.addColorStop(0, "rgba(255,201,60,.35)"); rg.addColorStop(1, "rgba(255,201,60,0)");
      ctx.fillStyle = rg; ctx.fillRect(0, 0, X, Y);
      var F = function (w, s) { return w + " " + s + 'px "Barlow Condensed", system-ui, sans-serif'; };
      ctx.fillStyle = "#ffc93c"; ctx.font = F(800, 44); ctx.textBaseline = "alphabetic";
      if (ctx.letterSpacing !== undefined) ctx.letterSpacing = "6px";
      ctx.fillText("SESSION WRAPPED", 80, 120);
      if (ctx.letterSpacing !== undefined) ctx.letterSpacing = "0px";
      ctx.fillStyle = "#fff"; ctx.font = F(700, 56); ctx.fillText(dayLabel(W.start), 80, 190);
      ctx.fillStyle = "rgba(255,255,255,.7)"; ctx.font = F(600, 36);
      ctx.fillText(clock(W.start) + " – " + clock(W.end) + "  ·  " + W.games + " games  ·  " + W.minutes + " min", 80, 240);
      // score
      ctx.font = F(800, 230); ctx.fillStyle = "#4fe3a0"; var sw = ctx.measureText(String(W.w)).width;
      ctx.fillText(String(W.w), 80, 480);
      ctx.fillStyle = "rgba(255,255,255,.6)"; ctx.fillText("–", 80 + sw + 10, 480);
      var dw = ctx.measureText("–").width;
      ctx.fillStyle = "#ff6b7a"; ctx.fillText(String(W.l) + (W.d ? "–" + W.d : ""), 80 + sw + dw + 20, 480);
      var ep = W.elo && (W.elo.players[A] || W.elo.players[B]);
      if (ep) {
        ctx.font = F(800, 96); ctx.fillStyle = ep.delta >= 0 ? "#4fe3a0" : "#ff6b7a"; ctx.textAlign = "right";
        ctx.fillText(sign(ep.delta), X - 80, 410);
        ctx.font = F(600, 34); ctx.fillStyle = "rgba(255,255,255,.75)"; ctx.fillText("ranked points", X - 80, 455);
        ctx.fillText(ep.start + " → " + ep.end, X - 80, 495); ctx.textAlign = "left";
      }
      // players
      var LC = { S: ["#ffe27a", "#ff9e2c"], A: ["#c99bff", "#7a2fd6"], B: ["#6fe3a0", "#1f9a57"], C: ["#7fb2ff", "#2f5fc9"], D: ["#8a909b", "#4c525c"] };
      W.players.forEach(function (p, i) {
        var y0 = 570 + i * 250;
        ctx.fillStyle = "rgba(255,255,255,.07)"; rr(ctx, 60, y0, X - 120, 220, 28); ctx.fill();
        if (p.ovr != null) {
          var L = letterOf(p.ovr), gg = ctx.createLinearGradient(90, y0 + 30, 250, y0 + 190);
          gg.addColorStop(0, LC[L][0]); gg.addColorStop(1, LC[L][1]);
          ctx.fillStyle = gg; rr(ctx, 90, y0 + 30, 160, 160, 26); ctx.fill();
          ctx.fillStyle = L === "S" ? "#3a2500" : "#fff"; ctx.textAlign = "center"; ctx.font = F(800, 100); ctx.fillText(L, 170, y0 + 135);
          ctx.font = F(700, 34); ctx.fillText(String(Math.round(p.ovr)), 170, y0 + 175); ctx.textAlign = "left";
        }
        var TW = X - 110 - ids[i].length * 100 - 300;   // text stops before the brawler icons
        ctx.fillStyle = "#fff"; ctx.font = F(800, 60); ctx.fillText(p.name, 285, y0 + 88, TW);
        if (W.mvp === p.tag) { ctx.fillStyle = "#ffc93c"; ctx.font = F(800, 30); ctx.fillText("★ MVP", 285, y0 + 128); }
        var du = p.usual.ovr != null && p.ovr != null ? Math.round(p.ovr - p.usual.ovr) : null;
        ctx.fillStyle = "rgba(255,255,255,.75)"; ctx.font = F(600, 30);
        ctx.fillText(p.kills + "/" + p.deaths + " K/D · " + p.stars + "★" + (du == null ? "" : du === 0 ? " · usual form" : " · " + (du > 0 ? "+" : "−") + Math.abs(du) + " vs usual"), 285, y0 + (W.mvp === p.tag ? 172 : 140), TW);
        ids[i].forEach(function (id, j) {
          var im = ims[(i ? ids[0].length : 0) + j];
          var bx = X - 90 - (ids[i].length - j) * 100, by = y0 + 64;
          ctx.fillStyle = "rgba(255,255,255,.1)"; rr(ctx, bx, by, 88, 88, 18); ctx.fill();
          if (im) ctx.drawImage(im, bx + 4, by + 4, 80, 80);
        });
      });
      // turning point + best game
      var lines = [];
      if (W.turn) { var b = W.turn.before, a = W.turn.after; lines.push(["Turning point", rec(b.w, b.l, b.d) + " through game " + W.turn.at + ", then " + rec(a.w, a.l, a.d)]); }
      if (W.best) lines.push(["Best game", "Game " + W.best.n + " · " + (W.best.map || "") + " · " + (W.best.result === "victory" ? "Win" : W.best.result === "defeat" ? "Loss" : "Draw")]);
      if (W.threats[0]) lines.push(["Problem brawler", W.threats[0].name + " (lost " + W.threats[0].lost + " of " + W.threats[0].faced + ")"]);
      lines.forEach(function (ln, k) {
        var y = 1110 + k * 62;
        ctx.fillStyle = "#ffc93c"; ctx.font = F(800, 30); ctx.fillText(ln[0].toUpperCase(), 80, y);
        ctx.fillStyle = "#fff"; ctx.font = F(700, 38); ctx.fillText(ln[1], 360, y);
      });
      ctx.fillStyle = "rgba(255,255,255,.4)"; ctx.font = F(600, 26); ctx.textAlign = "right"; ctx.fillText(W.names[A] + " + " + W.names[B], X - 60, Y - 40); ctx.textAlign = "left";
    });
  }
  function rr(c, x, y, w, h, r) { c.beginPath(); c.moveTo(x + r, y); c.arcTo(x + w, y, x + w, y + h, r); c.arcTo(x + w, y + h, x, y + h, r); c.arcTo(x, y + h, x, y, r); c.arcTo(x, y, x + w, y, r); c.closePath(); }
  function saveImage(share) {
    var cv = ST && ST.el.querySelector(".wslide.on canvas");
    if (!cv) return;
    var name = "session-wrapped-" + ST.W.id.slice(0, 8) + ".png";
    cv.toBlob(function (blob) {
      if (!blob) return;
      if (share && navigator.canShare && navigator.canShare({ files: [new File([blob], name, { type: "image/png" })] })) {
        navigator.share({ files: [new File([blob], name, { type: "image/png" })], title: "Session Wrapped" }).catch(function () {});
        return;
      }
      var a = document.createElement("a");
      a.href = URL.createObjectURL(blob); a.download = name;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(function () { URL.revokeObjectURL(a.href); }, 4000);
    }, "image/png");
  }

  // ---------- wiring ----------
  window.SessionWrapped = {
    open: function () {
      K = window.SiteKit;
      if (!K) return;
      if (!root) {
        root = document.getElementById("view-wrapped");
        root.addEventListener("click", function (e) { var c = e.target.closest(".wcard"); if (c) openStory(c.dataset.id); });
      }
      if (!IDX) load(); else { renderArchive(); openFromHash(); }
    },
    close: function () { closeStory(true); }
  };
  var v = document.getElementById("view-wrapped");
  if (v && !v.hidden && window.SiteKit && window.SiteKit.ready()) window.SessionWrapped.open();
})();
