/* Meta tab: a letter-graded tier list for every map (and every mode), from meta.json only
   (ranked games of Diamond+ players sampled from our lobbies). Nothing from our own games.
   Score and cutoffs: "tiers" in draft-config.json. */
(function () {
  "use strict";
  var CDN = "https://cdn.brawlify.com/";
  var LS_MAP = "tierMap";
  var TIERS = ["S", "A", "B", "C", "D", "F"];
  var OBJ_STAT = { heist: "safe damage per minute", hotZone: "zone time per minute", gemGrab: "gems held",
                   bounty: "stars held", brawlBall: "goals per minute", knockout: "net kills per minute" };
  var root = null, stats = null, M = null, CFG = null, loading = false;
  var ui = { key: null, card: null, pinned: false, q: "" };
  var hoverable = window.matchMedia && window.matchMedia("(hover: hover) and (pointer: fine)").matches;

  function lsGet(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function lsSet(k, v) { try { if (v == null) localStorage.removeItem(k); else localStorage.setItem(k, v); } catch (e) {} }
  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function title(s) { return String(s || "").toLowerCase().replace(/(^|[\s\-.&])([a-z])/g, function (m, a, b) { return a + b.toUpperCase(); }); }
  function modeName(m) { return m ? title(String(m).replace(/([a-z])([A-Z])/g, "$1 $2")) : ""; }
  function pct(x, d) { return (x * 100).toFixed(d || 0) + "%"; }
  function adj(w, n, p, k) { return (w + k * p) / (n + k); }
  function sgn(x) { return (x >= 0 ? "+" : "−") + Math.abs(x).toFixed(1); }
  function getJSON(url) {
    return fetch(url + "?t=" + Date.now(), { cache: "no-store" }).then(function (r) { if (!r.ok) throw new Error(url + ": HTTP " + r.status); return r.json(); });
  }
  function icon(id, cls, eager) {
    return '<img class="' + (cls || "ti") + '" src="' + CDN + "brawlers/borderless/" + id + '.png" alt=""' + (eager ? "" : ' loading="lazy"') + ' onerror="this.style.visibility=\'hidden\'">';
  }
  function modeIcon(modeId, cls) {
    return modeId == null ? "" : '<img class="' + (cls || "tmi") + '" src="' + CDN + "game-modes/regular/" + (48000000 + modeId) + '.png" alt="" onerror="this.remove()">';
  }
  function ago(iso) {
    var m = Math.round((Date.now() - Date.parse(iso)) / 60000);
    return m < 60 ? m + " min ago" : m < 2880 ? Math.round(m / 60) + " h ago" : Math.round(m / 1440) + " days ago";
  }

  // ---------- data ----------
  function load() {
    if (M || loading) return;
    loading = true;
    root.innerHTML = '<div class="dh th"><div class="dh-load">Loading the meta…</div></div>';
    Promise.all([getJSON("meta.json"), getJSON("draft-config.json")])
      .then(function (r) { build(r[0], r[1]); render(); })
      .catch(function (e) { root.innerHTML = '<div class="dh th"><div class="dh-load">Could not load the meta (' + esc(e.message) + ").</div></div>"; })
      .then(function () { loading = false; });
  }

  function build(meta, cfg) {
    CFG = Object.assign({ winGames: 20, modeGames: 40, objGames: 30, win: 300, pop: 8, popClip: [-2, 2], obj: 0.5,
                          cuts: { S: 77, A: 58, B: 45, C: 34, D: 22 }, fewGames: 5, pairMinGames: 8 }, cfg.tiers || {});
    M = { meta: meta, names: {}, ids: [], lists: {}, modeIds: {} };
    (stats.roster || []).forEach(function (b) { M.names[b.id] = b.name; M.ids.push(String(b.id)); });
    Object.keys(meta.maps || {}).forEach(function (mp) { var d = meta.maps[mp]; M.modeIds[d.mode] = d.modeId; });
  }
  function nm(id) { return M.names[id] ? title(M.names[id]) : "#" + id; }

  // Scores every brawler in the game for one map ("map:Name") or one mode ("mode:heist").
  //   Win:        win rate here, pulled toward the brawler's mode win rate (itself pulled toward 50%) when games are few
  //   Popularity: picks + bans here vs the average brawler (log2, clipped), since Diamond+ players pick and ban what works
  //   Objective:  meta objective rating (40-99) in the mode, pulled toward 69.5
  function list(key) {
    if (M.lists[key]) return M.lists[key];
    var kind = key.split(":")[0], name = key.slice(kind.length + 1), meta = M.meta;
    var all = kind === "all";
    var d = all ? meta.all : kind === "map" ? meta.maps[name] : meta.modes[name];
    if (!d || !d.b) return null;
    // Overall: no single mode, so the win rate is pulled toward 50% and the objective is the brawler's
    // rating across every mode (each rating is already a percentile within its own mode).
    var mode = all ? null : kind === "map" ? d.mode : name, md = all ? d : meta.modes[mode] || { b: {} }, ob = {};
    if (all) Object.keys(meta.obj || {}).forEach(function (m) {
      var b = meta.obj[m].b || {};
      Object.keys(b).forEach(function (i) { var o = ob[i] = ob[i] || [0, 0]; o[0] += b[i][0]; o[1] += b[i][1]; });
    });
    else ob = (meta.obj && meta.obj[mode] && meta.obj[mode].b) || {};
    var G = d.games || 0, tot = 0;
    M.ids.forEach(function (i) { var r = d.b[i]; if (r) tot += r[1] + r[2]; });
    var avg = tot / M.ids.length;
    var rows = M.ids.map(function (i) {
      var r = d.b[i] || [0, 0, 0], mr = md.b[i] || [0, 0, 0], o = ob[i] || [0, 0];
      var modeWr = adj(mr[0], mr[1], 0.5, CFG.modeGames);
      var wr = kind === "map" ? adj(r[0], r[1], modeWr, CFG.winGames) : modeWr;
      var pres = Math.log((r[1] + r[2] + 2) / (avg + 2)) / Math.LN2;
      var objv = (o[0] + CFG.objGames * 69.5) / (o[1] + CFG.objGames);
      var parts = { win: CFG.win * (wr - 0.5), pop: CFG.pop * Math.max(CFG.popClip[0], Math.min(CFG.popClip[1], pres)), obj: CFG.obj * (objv - 69.5) };
      var score = 50 + parts.win + parts.pop + parts.obj;
      return { id: i, w: r[0], g: r[1], bans: r[2], mw: mr[0], mg: mr[1], wr: wr, modeWr: modeWr, pres: pres, obj: objv, objN: o[1],
               parts: parts, score: score, tier: tierOf(score), few: r[1] < CFG.fewGames };
    });
    // Not proven on this map yet: a brawler with few games here tops out at A.
    rows.forEach(function (r) { if (kind === "map" && r.few && r.tier === "S") { r.tier = "A"; r.capped = true; }
    });
    rows.sort(function (a, b) { return b.score - a.score; });
    rows.forEach(function (r, k) { r.rank = k + 1; });
    var L = { key: key, kind: kind, name: name, mode: mode, modeId: all ? null : kind === "map" ? d.modeId : M.modeIds[name], games: G, rows: rows, by: {} };
    rows.forEach(function (r) { L.by[r.id] = r; });
    M.lists[key] = L;
    return L;
  }
  function tierOf(s) { for (var k = 0; k < 5; k++) if (s >= CFG.cuts[TIERS[k]]) return TIERS[k]; return "F"; }

  function pairs(id, which) {
    var src = M.meta[which] || {}, out = [];
    Object.keys(src).forEach(function (k) {
      var p = k.split("|"), v = src[k];
      if (v[1] < CFG.pairMinGames) return;
      if (which === "vs") { if (p[0] === id) out.push({ id: p[1], w: v[0], g: v[1] }); }
      else if (p[0] === id || p[1] === id) out.push({ id: p[0] === id ? p[1] : p[0], w: v[0], g: v[1] });
    });
    out.forEach(function (o) { o.e = adj(o.w, o.g, 0.5, 10); });
    out.sort(function (a, b) { return b.e - a.e; });
    return out;
  }

  // ---------- render ----------
  function render() {
    if (!M) return;
    var key = ui.key || lsGet(LS_MAP);
    if (key && !list(key)) key = null;
    ui.key = key;
    closeCard();
    root.innerHTML = '<div class="dh th">' + (key ? tierView(list(key)) : mapsView()) + "</div>";
  }

  function head(sub) {
    return '<div class="dh-top"><div class="dh-brand"><div class="dh-logo">★</div><div><b>META</b><small>' + sub + "</small></div></div></div>";
  }

  function mapsView() {
    var meta = M.meta, byMode = {};
    Object.keys(meta.maps || {}).forEach(function (mp) { var d = meta.maps[mp]; (byMode[d.mode] = byMode[d.mode] || []).push(mp); });
    var modes = Object.keys(byMode).sort(function (a, b) { return modeName(a) < modeName(b) ? -1 : 1; });
    var h = head(meta.games.toLocaleString() + " Diamond+ ranked games · last " + meta.days + " days");
    h += '<input class="dsearch tsearch" type="search" placeholder="Search maps" data-act="msearch" autocomplete="off" value="' + esc(ui.q) + '">';
    if (!modes.length) return h + '<div class="dh-empty">No meta games collected yet.</div>';
    if (meta.all && meta.all.games) h += '<section class="tmode"><h4><span class="tmh tall">★</span>Overall</h4>' + tile("all:", "All ranked maps", meta.all.games, true) + "</section>";
    modes.forEach(function (mode) {
      var maps = byMode[mode].sort();
      h += '<section class="tmode"><h4>' + modeIcon(M.modeIds[mode], "tmh") + esc(modeName(mode)) + "</h4>";
      h += tile("mode:" + mode, "All " + modeName(mode) + " maps", meta.modes[mode].games, true);
      maps.forEach(function (mp) { h += tile("map:" + mp, mp, meta.maps[mp].games, false); });
      h += "</section>";
    });
    h += '<p class="tfoot">Updated ' + esc(ago(meta.updated)) + ". Tiers use meta games only, not our own.</p>";
    return h;
  }
  function tile(key, label, games, isMode) {
    var L = list(key), top = L.rows.slice(0, 3);
    var hide = ui.q && label.toLowerCase().indexOf(ui.q.toLowerCase()) < 0;
    return '<button class="tmap' + (isMode ? " all" : "") + '" data-act="open" data-key="' + esc(key) + '" data-n="' + esc(label.toLowerCase()) + '"' + (hide ? " hidden" : "") + ">" +
      "<span><b>" + esc(label) + "</b><small>" + games + " games</small></span>" +
      '<span class="ttop">' + top.map(function (r) { return icon(r.id, "tti"); }).join("") + "</span><em>›</em></button>";
  }

  function tierView(L) {
    var sub = (L.kind === "map" ? modeName(L.mode) + " · " : L.kind === "all" ? "Every mode · " : "All maps · ") + L.games + " games";
    var h = '<div class="dh-top"><button class="tback" data-act="back">‹ Maps</button><div class="tttl">' + modeIcon(L.modeId) +
      "<span><b>" + esc(listName(L)) + "</b><small>" + esc(sub) + "</small></span></div></div>";
    h += '<div class="tcuts">' + TIERS.map(function (t, k) {
      return '<span class="tcut t-' + t + '"><b>' + t + "</b>" + (k < 5 ? "≥ " + CFG.cuts[t] : "< " + CFG.cuts.D) + "</span>";
    }).join("") + "</div>";
    h += '<div class="tlist">';
    TIERS.forEach(function (t) {
      var rs = L.rows.filter(function (r) { return r.tier === t; });
      h += '<div class="trow"><div class="tlab t-' + t + '"><b>' + t + "</b><small>" + rs.length + "</small></div><div class=\"tcells\">" +
        (rs.length ? rs.map(function (r) {
          return '<button class="tb' + (r.few ? " few" : "") + '" data-act="b" data-id="' + r.id + '" aria-label="' + esc(nm(r.id)) + '">' + icon(r.id) +
            "<small>" + esc(nm(r.id)) + "</small><i>" + (r.g ? pct(r.w / r.g) : "–") + "</i></button>";
        }).join("") : '<span class="tnone">None</span>') + "</div></div>";
    });
    h += "</div>";
    h += '<p class="tfoot"><b>How the grade works.</b> Score = 50 + win (win rate ' + (L.kind === "map" ? "on this map, pulled toward the brawler's mode win rate when it has few games here" : L.kind === "all" ? "across every ranked map, pulled toward 50% when games are few" : "in this mode, pulled toward 50% when games are few") +
      ") + popularity (how often Diamond+ players pick or ban it here vs the average brawler) + objective (" + (L.kind === "all" ? "its objective rating averaged over every mode" : esc(OBJ_STAT[L.mode] || "objective rating")) + ", as a 40–99 rating). " +
      "Each tile shows its raw win rate here; faded tiles have under " + CFG.fewGames + " games here, so they lean on the mode and top out at A. Tap or hover a brawler for its stats.</p>";
    return h;
  }

  function cardHtml(L, r) {
    var winHere = r.g ? pct(r.w / r.g, 1) + " <small>(" + r.w + "–" + (r.g - r.w) + ")</small>" : "<small>no games</small>";
    var modeWin = r.mg ? pct(r.mw / r.mg, 1) + " <small>(" + r.mw + "–" + (r.mg - r.mw) + ")</small>" : "<small>no games</small>";
    var vs = pairs(r.id, "vs"), syn = pairs(r.id, "syn");
    function plist(arr, fmt) {
      return arr.length ? arr.map(function (p) { return '<span class="tpp">' + icon(p.id, "tpi", true) + esc(nm(p.id)) + " <small>" + pct(p.w / p.g) + " · " + p.g + "</small></span>"; }).join("") : '<span class="tnone">Not enough games</span>';
    }
    var h = '<div class="tch">' + icon(r.id, "tci", true) + "<span><b>" + esc(nm(r.id)) + "</b><small>#" + r.rank + " of " + L.rows.length + " · " +
      esc(listName(L)) + '</small></span><span class="tgrade t-' + r.tier + '"><b>' + r.tier + "</b>" + Math.round(r.score) + "</span>" +
      '<button class="tx" data-act="close" aria-label="Close">✕</button></div>';
    h += '<div class="tstats">' +
      (L.kind === "map" ? stat("Win rate here", winHere) : "") +
      stat(L.kind === "all" ? "Win rate" : "Win rate in " + modeName(L.mode), modeWin) +
      stat("Pick rate", L.games ? pct(r.g / L.games, 1) + " <small>" + r.g + " games</small>" : "–") +
      stat("Ban rate", L.games ? pct(r.bans / L.games, 1) + " <small>" + r.bans + " bans</small>" : "–") +
      stat(L.kind === "all" ? "Objective (all modes)" : "Objective", Math.round(r.obj) + " <small>" + (r.objN ? r.objN + " games" : "no games") + "</small>") +
      stat("Adjusted win", pct(r.wr, 1)) + "</div>";
    h += '<div class="tparts"><span>Score ' + Math.round(r.score) + " = 50</span>" +
      part("win", r.parts.win) + part("popularity", r.parts.pop) + part("objective", r.parts.obj) + "</div>";
    if (r.few && L.kind === "map") h += '<p class="twarn">Only ' + r.g + " game" + (r.g === 1 ? "" : "s") + " here, so the grade leans on its " + esc(modeName(L.mode)) + " numbers" + (r.capped ? " and is held at A until it's proven here" : "") + ".</p>";
    h += '<div class="tpl"><h5>Beats <small>all modes</small></h5>' + plist(vs.slice(0, 3)) + "</div>";
    h += '<div class="tpl"><h5>Struggles vs <small>all modes</small></h5>' + plist(vs.slice(-3).reverse()) + "</div>";
    h += '<div class="tpl"><h5>Best with <small>all modes</small></h5>' + plist(syn.slice(0, 3)) + "</div>";
    return h;
  }
  function listName(L) { return L.kind === "map" ? L.name : L.kind === "all" ? "All ranked maps" : "All " + modeName(L.name) + " maps"; }
  function stat(l, v) { return "<div><small>" + esc(l) + "</small><b>" + v + "</b></div>"; }
  function part(l, v) { return '<span class="' + (v >= 0.05 ? "up" : v <= -0.05 ? "dn" : "") + '">' + sgn(v) + " " + l + "</span>"; }

  // ---------- brawler card (hover on desktop, tap anywhere) ----------
  function showCard(btn, pin) {
    var L = list(ui.key), r = L && L.by[btn.dataset.id];
    if (!r) return;
    var c = ui.card;
    if (!c) {
      c = ui.card = document.createElement("div");
      c.className = "tcard";
      c.addEventListener("click", function (e) { if (e.target.closest("[data-act=close]")) closeCard(); });
      document.body.appendChild(c);
    }
    c.innerHTML = cardHtml(L, r);
    c.dataset.id = r.id;
    ui.pinned = !!pin;
    c.classList.toggle("pinned", ui.pinned);
    var sheet = !hoverable || window.innerWidth < 640;
    c.classList.toggle("sheet", sheet);
    c.hidden = false;
    if (sheet) { c.style.left = c.style.top = ""; backdrop(true); return; }
    backdrop(false);
    var b = btn.getBoundingClientRect(), cw = c.offsetWidth, ch = c.offsetHeight, m = 10;
    var W = window.innerWidth, H = window.innerHeight, x, y;
    if (b.bottom + 8 + ch <= H - m) { y = b.bottom + 8; x = b.left + b.width / 2 - cw / 2; }        // below
    else if (b.top - 8 - ch >= m) { y = b.top - 8 - ch; x = b.left + b.width / 2 - cw / 2; }       // above
    else {                                                                                       // beside, never over the tile
      x = b.right + 10 + cw <= W - m ? b.right + 10 : b.left - 10 - cw;
      y = b.top + b.height / 2 - ch / 2;
    }
    c.style.left = Math.min(W - cw - m, Math.max(m, x)) + "px";
    c.style.top = Math.min(H - ch - m, Math.max(m, y)) + "px";
  }
  var bd = null;
  function backdrop(on) {
    if (!bd) { bd = document.createElement("div"); bd.className = "tbd"; bd.addEventListener("click", closeCard); document.body.appendChild(bd); }
    bd.hidden = !on;
  }
  function closeCard() { if (ui.card) ui.card.hidden = true; ui.pinned = false; if (bd) bd.hidden = true; }

  // ---------- events ----------
  function onClick(e) {
    var el = e.target.closest("[data-act]");
    if (!el || !root.contains(el)) return;
    var a = el.dataset.act;
    if (a === "open") { ui.key = el.dataset.key; lsSet(LS_MAP, ui.key); render(); window.scrollTo(0, root.getBoundingClientRect().top + window.scrollY - 70); }
    else if (a === "back") { ui.key = null; lsSet(LS_MAP, null); render(); }
    else if (a === "b") {
      if (ui.card && !ui.card.hidden && ui.pinned && ui.card.dataset.id === el.dataset.id) closeCard();
      else showCard(el, true);
    }
  }
  function onOver(e) {
    if (!hoverable || ui.pinned) return;
    var el = e.target.closest(".tb");
    if (el) showCard(el, false);
  }
  function onOut(e) {
    if (!hoverable || ui.pinned) return;
    var el = e.target.closest(".tb");
    if (el && !(e.relatedTarget && el.contains(e.relatedTarget))) closeCard();
  }
  function onInput(e) {
    if (e.target.dataset.act !== "msearch") return;
    ui.q = e.target.value.trim();
    var q = ui.q.toLowerCase();
    root.querySelectorAll(".tmap").forEach(function (b) { b.hidden = !!q && b.dataset.n.indexOf(q) < 0; });
    root.querySelectorAll(".tmode").forEach(function (s) { s.hidden = !s.querySelector(".tmap:not([hidden])"); });
  }
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") closeCard(); });
  document.addEventListener("click", function (e) {
    if (ui.card && !ui.card.hidden && !ui.card.contains(e.target) && !e.target.closest(".tb")) closeCard();
  });
  window.addEventListener("scroll", function () { if (ui.card && !ui.card.hidden && !ui.card.classList.contains("sheet")) closeCard(); }, { passive: true });

  window.MetaTiers = {
    open: function (statsData) {
      stats = statsData;
      if (!root) {
        root = document.getElementById("view-meta");
        root.addEventListener("click", onClick);
        root.addEventListener("mouseover", onOver);
        root.addEventListener("mouseout", onOut);
        root.addEventListener("input", onInput);
      }
      if (!M) load(); else render();
    },
    close: closeCard
  };
  var v = document.getElementById("view-meta");
  if (v && !v.hidden && window.__draftStats) window.MetaTiers.open(window.__draftStats);
})();
