/* Draft Helper: Quick Mode (Diamond, blind picks) and Mythic Mode (ordered draft).
   Everything is computed here in the browser from battles.json (our games), meta.json
   (ranked games sampled from players in our lobbies), draft-config.json and brawler-classes.json.
   Scoring rules and weights: see draft-config.json. */
(function () {
  "use strict";
  var CDN = "https://cdn.brawlify.com/";
  var LS_USER = "draftUser", LS_LOG = "draftLog", LS_UNTESTED = "draftUntested", LS_MODE = "draftMode";
  var S = null;           // loaded data + indexes
  var root = null;        // #view-draft
  var stats = null;       // stats.json (names, roster)
  var loading = false;
  var ui = { mode: lsGet(LS_MODE) || "quick", user: lsGet(LS_USER) || "me", untested: lsGet(LS_UNTESTED) === "1",
             map: null, quickBans: [], qpicks: { me: null, co: null, rnd: null }, sheet: null, sheetQuery: "", draft: null, history: [], logId: null };

  // ---------- small helpers ----------
  function lsGet(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function lsSet(k, v) { try { localStorage.setItem(k, v); } catch (e) {} }
  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function title(s) { return String(s || "").toLowerCase().replace(/(^|[\s\-.&])([a-z])/g, function (m, a, b) { return a + b.toUpperCase(); }); }
  function modeName(m) { return m ? title(String(m).replace(/([a-z])([A-Z])/g, "$1 $2")) : ""; }
  function pct(x) { return Math.round(x * 100) + "%"; }
  function wl(w, n) { return w + "–" + (n - w); }
  function adj(w, n, k) { return (w + k * 0.5) / (n + k); }
  function nm(id) { return S.names[id] ? title(S.names[id]) : "#" + id; }
  function icon(id, cls) {
    return '<img class="' + (cls || "di") + '" src="' + CDN + "brawlers/borderless/" + id + '.png" alt="" loading="lazy" onerror="this.style.visibility=\'hidden\'">';
  }
  function modeIcon(map) {
    var mid = S.mapInfo[map] && S.mapInfo[map].modeId;
    return mid == null ? "" : '<img class="dmi" src="' + CDN + "game-modes/regular/" + (48000000 + mid) + '.png" alt="" onerror="this.remove()">';
  }
  function plural(c) { return c === "Marksman" ? "Marksmen" : c === "Artillery" ? "Artillery" : c + "s"; }
  function playerName(pl) { return pl === "me" ? S.pname.me : pl === "co" ? S.pname.co : "Random"; }
  function other(pl) { return pl === "me" ? "co" : "me"; }
  function getJSON(url) {
    return fetch(url + "?t=" + Date.now(), { cache: "no-store" }).then(function (r) { if (!r.ok) throw new Error(url + ": HTTP " + r.status); return r.json(); });
  }

  // ---------- loading + indexes ----------
  function load() {
    if (S || loading) return;
    loading = true;
    root.innerHTML = '<div class="dh"><div class="dh-load">Loading draft data…</div></div>';
    Promise.all([getJSON("battles.json"), getJSON("draft-config.json"),
                 getJSON("meta.json").catch(function () { return null; }),
                 getJSON("brawler-classes.json").catch(function () { return null; })])
      .then(function (r) { build(r[0], r[1], r[2], r[3]); render(); })
      .catch(function (e) { root.innerHTML = '<div class="dh"><div class="dh-load">Could not load the Draft Helper (' + esc(e.message) + ").</div></div>"; })
      .then(function () { loading = false; });
  }

  function build(battles, cfg, meta, classes) {
    var me = stats.players[0].player, co = stats.players[1].player;
    S = { cfg: cfg, meta: meta || { games: 0, all: { games: 0, b: {} }, modes: {}, maps: {}, vs: {}, syn: {} },
          names: {}, games: [], by: { me: {}, co: {} }, mapInfo: {}, mapGames: {}, cls: {}, classVs: {},
          pname: { me: stats.players[0].name, co: stats.players[1].name } };
    (stats.roster || []).forEach(function (b) { S.names[b.id] = b.name; });
    var cmap = (classes && classes.classes) || {};
    (stats.roster || []).forEach(function (b) { var c = cmap[b.name]; if (c && c !== "Unknown") S.cls[b.id] = c; });
    (battles.games || []).forEach(function (g) {
      if (g.result !== "victory" && g.result !== "defeat") return;
      var o = { t: Date.parse(g.time), map: g.map, mode: g.mode, win: g.result === "victory", me: null, co: null, rnd: null, en: [] };
      g.ours.forEach(function (p) {
        S.names[p.brawler.id] = S.names[p.brawler.id] || p.brawler.name;
        var gr = p.grade ? { ovr: p.grade.ovr, obj: p.grade.ratings && p.grade.ratings.obj ? p.grade.ratings.obj.rating : null } : null;
        if (p.tag === me) { o.me = p.brawler.id; o.meG = gr; } else if (p.tag === co) { o.co = p.brawler.id; o.coG = gr; } else o.rnd = p.brawler.id;
      });
      g.enemies.forEach(function (p) { S.names[p.brawler.id] = S.names[p.brawler.id] || p.brawler.name; o.en.push(p.brawler.id); });
      if (!o.me || !o.co) return;
      S.games.push(o);
      if (!S.mapInfo[g.map]) S.mapInfo[g.map] = { mode: g.mode, modeId: g.modeId };
      S.mapGames[g.map] = (S.mapGames[g.map] || 0) + 1;
    });
    S.games.sort(function (a, b) { return a.t - b.t; });
    S.games.forEach(function (g) {
      ["me", "co"].forEach(function (pl) { (S.by[pl][g[pl]] = S.by[pl][g[pl]] || []).push(g); });
    });
    // Card overall (Cards tab mini cards: brawlers with 10+ games), per player.
    var cb = (stats.cards && stats.cards.brawlers) || {};
    S.card = { me: cb[me] || {}, co: cb[co] || {} };
    // Each player's average game rating (the baseline their brawler ratings are compared with).
    S.avg = {};
    ["me", "co"].forEach(function (pl) {
      var r = S.games.map(function (g) { return g[pl + "G"]; }).filter(Boolean);
      S.avg[pl] = r.length ? r.reduce(function (a, x) { return a + x.ovr; }, 0) / r.length : 69.5;
    });
    Object.keys(S.meta.maps || {}).forEach(function (m) {
      if (!S.mapInfo[m]) S.mapInfo[m] = { mode: S.meta.maps[m].mode, modeId: S.meta.maps[m].modeId };
    });
    // Class vs class from meta counters (fallback for brawler pairs with little data).
    Object.keys(S.meta.vs || {}).forEach(function (k) {
      var p = k.split("|"), a = S.cls[p[0]], b = S.cls[p[1]], v = S.meta.vs[k];
      if (!a || !b) return;
      var r = S.classVs[a + "|" + b] = S.classVs[a + "|" + b] || [0, 0];
      r[0] += v[0]; r[1] += v[1];
    });
    // Class strength per map (open/closed labels).
    S.mapClass = {};
    Object.keys(S.meta.maps || {}).forEach(function (m) {
      var by = {}, tot = [0, 0];
      var bb = S.meta.maps[m].b;
      Object.keys(bb).forEach(function (id) {
        var c = S.cls[id]; if (!c) return;
        var r = by[c] = by[c] || [0, 0]; r[0] += bb[id][0]; r[1] += bb[id][1]; tot[0] += bb[id][0]; tot[1] += bb[id][1];
      });
      S.mapClass[m] = { by: by, games: S.meta.maps[m].games };
    });
  }

  // ---------- our stats ----------
  function rec(list, f) { var w = 0, n = 0; list.forEach(function (g) { if (!f || f(g)) { n++; if (g.win) w++; } }); return [w, n]; }
  function K() { return S.cfg.adjustGames; }
  function KM() { return S.cfg.metaAdjustGames; }
  function edgeOf(r, k) { return r[1] ? adj(r[0], r[1], k) - 0.5 : 0; }
  function pool(pl) {
    var out = [];
    Object.keys(S.by[pl]).forEach(function (id) { if (S.by[pl][id].length >= S.cfg.minGames) out.push(+id); });
    return out;
  }
  function ourMap(pl, b, ctx) {
    var list = S.by[pl][b] || [];
    var r = rec(list, function (g) { return g.map === ctx.map; });
    if (r[1] >= S.cfg.mapMinGames) return { r: r, where: "on " + ctx.map, n: r[1] };
    var r2 = rec(list, function (g) { return g.mode === ctx.mode; });
    return { r: r2, where: "in " + modeName(ctx.mode), n: r2[1] };
  }
  function ourForm(pl, b) {
    var list = S.by[pl][b] || [];
    if (list.length <= S.cfg.formGames) return null;
    return rec(list.slice(-S.cfg.formGames));
  }

  // ---------- meta ----------
  function metaRow(d, id) { return d && d.b && d.b[id] ? d.b[id] : [0, 0, 0]; }
  // Meta win rate on THIS MAP only (the mode is covered by the objective part). Few games on the
  // map are pulled toward 50% by metaAdjustGames, so thin data stays near neutral.
  function metaMap(b, ctx) {
    var r = metaRow(S.meta.maps && S.meta.maps[ctx.map], b);
    return { e: r[1] ? adj(r[0], r[1], KM()) - 0.5 : 0, r: r, where: "on " + ctx.map };
  }
  function metaVs(b, e) {
    var v = S.meta.vs && S.meta.vs[b + "|" + e];
    if (v && v[1] >= S.cfg.metaPairMinGames) return { r: v, cls: false };
    var a = S.cls[b], c = S.cls[e], cv = a && c && S.classVs[a + "|" + c];
    if (cv && cv[1] >= 50) return { r: cv, cls: true, a: a, c: c };
    return { r: v || [0, 0], cls: false };
  }
  function metaSyn(a, b) {
    var lo = Math.min(a, b), hi = Math.max(a, b), v = S.meta.syn && S.meta.syn[lo + "|" + hi];
    return v || [0, 0];
  }
  function mapLabel(map) {
    var mc = S.mapClass && S.mapClass[map];
    if (!mc || mc.games < 60) return null;
    var best = null;
    Object.keys(mc.by).forEach(function (c) {
      var r = mc.by[c]; if (r[1] < 40) return;
      var e = adj(r[0], r[1], KM()) - 0.5;
      if (!best || e > best.e) best = { c: c, e: e };
    });
    if (!best || best.e < 0.02) return null;
    var open = { Marksman: 1, Artillery: 1 }, closed = { Tank: 1, Assassin: 1 };
    var kind = open[best.c] ? "Open map" : closed[best.c] ? "Close-range map" : "Map";
    return kind + ": favors " + plural(best.c) + " (+" + Math.round(best.e * 100) + "%)";
  }

  // ---------- scoring ----------
  // parts: {key: {e: edge, w: weight}}; dropped parts are absent. Returns weighted mean edge.
  function combine(parts) {
    var s = 0, w = 0;
    Object.keys(parts).forEach(function (k) { s += parts[k].e * parts[k].w; w += parts[k].w; });
    return w ? s / w : 0;
  }
  function confidence(ourN, metaN) {
    var c = S.cfg.confidence;
    if (ourN >= c.high || (ourN >= c.med && metaN >= c.metaGames)) return "high";
    if (ourN >= c.med || metaN >= c.metaGames) return "med";
    return "low";
  }
  // ctx: {map, mode, enemies:[ids], partner:id|null, rnd:id|null, team:[ids already on our team]}
  function scorePick(pl, b, ctx, kind) {
    var W = S.cfg.weights[kind], chip = S.cfg.chips, parts = {}, why = [], warn = [];
    var CE = chip.chipEdge;
    // Mode first: everything here is about THIS map/mode. Nothing carries over from other modes
    // except a little experience credit (see the experience factor at the end).
    var allg = S.by[pl][b] || [], mg = allg.filter(function (g) { return g.mode === ctx.mode; });
    var om = ourMap(pl, b, ctx), ov = rec(allg), of = ourForm(pl, b);
    var mm = metaMap(b, ctx), MN = modeName(ctx.mode), OC = S.cfg.objective, avg = S.avg[pl];
    var sumOf = function (a) { return a.reduce(function (s, x) { return s + x; }, 0); };
    if (W.ourMap) parts.ourMap = { e: edgeOf(om.r, K()), w: W.ourMap };
    if (W.ourForm) parts.ourForm = { e: of ? edgeOf(of, K()) : 0, w: W.ourForm };
    if (W.metaMap) parts.metaMap = { e: mm.e, w: W.metaMap };
    // Our game rating (40-99) on this brawler in this mode, vs our own average.
    var rs = mg.map(function (g) { return g[pl + "G"]; }).filter(Boolean), rk = S.cfg.ratingAdjustGames;
    var rating = (sumOf(rs.map(function (x) { return x.ovr; })) + rk * avg) / (rs.length + rk);
    if (W.ourRating) parts.ourRating = { e: (rating - avg) / 100, w: W.ourRating };
    // Card overall (40-99, all modes) for brawlers with a card; no card counts as neutral.
    var card = S.card[pl] && S.card[pl][b];
    if (W.ourCard) parts.ourCard = { e: card && card.ovr ? (card.ovr - S.cfg.cardBaseline) / 100 : 0, w: W.ourCard };
    if (card && card.ovr >= S.cfg.cardBaseline + 6) why.push("Card " + card.ovr + " OVR");
    else if (card && card.ovr <= S.cfg.cardBaseline - 6) warn.push("Card " + card.ovr + " OVR");
    if (rs.length >= 3) {
      var ra = sumOf(rs.map(function (x) { return x.ovr; })) / rs.length;
      if (ra >= avg + 5) why.push("Rating " + Math.round(ra) + " in " + MN);
      else if (ra <= avg - 7) warn.push("Rating " + Math.round(ra) + " in " + MN);
    }
    // Objective: the brawler's objective rating in this mode across the meta, blended with ours.
    // Meta objective for the whole MODE (the map is covered by the map-only meta win rate),
    // pulled toward 69.5 by metaAdjustGames.
    var mo = (S.meta.obj && S.meta.obj[ctx.mode] && S.meta.obj[ctx.mode].b[b]) || [0, 0];
    var metaObj = (mo[0] + OC.metaAdjustGames * 69.5) / (mo[1] + OC.metaAdjustGames);
    var ob = rs.map(function (x) { return x.obj; }).filter(function (x) { return x != null; });
    var ourObj = (sumOf(ob) + OC.adjustGames * 69.5) / (ob.length + OC.adjustGames);
    var objR = OC.metaShare * metaObj + (1 - OC.metaShare) * ourObj, ow = OC.weights[ctx.mode] != null ? OC.weights[ctx.mode] : OC.weights.other;
    if (ow) parts.objective = { e: (objR - 69.5) / 100, w: ow };
    if (mo[1] >= OC.chipGames) {
      var mavg = mo[0] / mo[1];
      if (mavg >= 75) why.push("OBJ " + Math.round(mavg) + " in " + MN + " (meta)");
      else if (mavg <= 60) warn.push("Low OBJ in " + MN + " (" + Math.round(mavg) + ")");
    }
    if (ob.length >= 3 && sumOf(ob) / ob.length >= 80) why.push("Your OBJ " + Math.round(sumOf(ob) / ob.length) + " in " + MN);
    // Off-meta: Diamond+ players rarely pick it in this mode.
    var OM = S.cfg.offMeta, md = S.meta.modes && S.meta.modes[ctx.mode], penalty = 0;
    if (md && md.games >= OM.minModeGames) {
      var share = metaRow(md, b)[1] / (md.games * 6);
      if (share < OM.rare) { penalty = OM.rarePenalty; warn.unshift("Off-meta in " + MN + " (" + (share * 100).toFixed(1) + "% of picks)"); }
      else if (share < OM.low) penalty = OM.lowPenalty;
    }
    if (!mg.length && allg.length) warn.push("New in " + MN);
    // chips: our record, form, meta
    if (om.r[1]) (parts.ourMap.e <= -CE ? warn : why).push(wl(om.r[0], om.r[1]) + " " + om.where);
    if (of) {
      var fr = of[0] / of[1];
      if (fr >= chip.hot) why.push("Hot: " + wl(of[0], of[1]) + " last " + of[1]);
      else if (fr <= chip.cold) warn.push("Cold: " + wl(of[0], of[1]) + " last " + of[1]);
    }
    if (mm.r[1] >= S.cfg.mapChipGames) {
      var me = adj(mm.r[0], mm.r[1], KM()) - 0.5;
      if (me >= CE) why.push("Meta " + pct(mm.r[0] / mm.r[1]) + " " + mm.where);
      else if (me <= -CE) warn.push("Meta " + pct(mm.r[0] / mm.r[1]) + " " + mm.where);
    }
    if (kind === "mythic") {
      var en = ctx.enemies || [];
      if (en.length && W.ourMatchups) {
        var sum = 0;
        en.forEach(function (e) {
          var r = rec(S.by[pl][b] || [], function (g) { return g.en.indexOf(e) >= 0; });
          var ed = edgeOf(r, K()); sum += ed;
          if (r[1] >= 2) (ed <= -CE ? warn : ed >= CE ? why : []).push(wl(r[0], r[1]) + " vs " + nm(e));
        });
        parts.ourMatchups = { e: sum / en.length, w: W.ourMatchups };
      }
      if (en.length && W.metaCounters) {
        var s2 = 0;
        en.forEach(function (e) {
          var v = metaVs(b, e), ed = edgeOf(v.r, KM()); s2 += ed;
          if (v.r[1] >= S.cfg.metaPairMinGames && !v.cls) {
            if (ed >= CE) why.push("Counters " + nm(e) + " (" + pct(v.r[0] / v.r[1]) + ")");
            else if (ed <= -CE) warn.push("Countered by " + nm(e) + " (" + pct(v.r[0] / v.r[1]) + ")");
          } else if (v.cls && Math.abs(ed) >= CE) {
            (ed > 0 ? why : warn).push((ed > 0 ? "Good vs " : "Weak vs ") + plural(v.c));
          }
        });
        parts.metaCounters = { e: s2 / en.length, w: W.metaCounters };
      }
      if (ctx.partner && W.ourPair) {
        var o2 = other(pl), pr = rec(S.by[pl][b] || [], function (g) { return g[o2] === ctx.partner; });
        parts.ourPair = { e: edgeOf(pr, K()), w: W.ourPair };
        if (pr[1]) (parts.ourPair.e <= -CE ? warn : why).push("Pair " + wl(pr[0], pr[1]) + " with " + nm(ctx.partner));
      }
      if (ctx.rnd && W.ourRandomFit) {
        var rr = rec(S.by[pl][b] || [], function (g) { return g.rnd === ctx.rnd; });
        parts.ourRandomFit = { e: edgeOf(rr, K()), w: W.ourRandomFit };
        if (rr[1] >= 2) (parts.ourRandomFit.e <= -CE ? warn : why).push(wl(rr[0], rr[1]) + " with random " + nm(ctx.rnd));
      }
      var team = (ctx.team || []);
      if (team.length && W.metaSynergy) {
        var s3 = 0;
        team.forEach(function (t) {
          var v = metaSyn(b, t), ed = edgeOf(v, KM()); s3 += ed;
          if (v[1] >= S.cfg.metaPairMinGames && ed >= CE) why.push("Meta pair " + pct(v[0] / v[1]) + " with " + nm(t));
        });
        parts.metaSynergy = { e: s3 / team.length, w: W.metaSynergy };
      }
    }
    if (!ov[1]) warn.unshift("Untested");
    // Most useful chips first: objective, this map/mode, rating, pair, matchups, meta, form.
    var prio = function (c) { return /^Off-meta/.test(c) ? -1 : /OBJ/.test(c) ? 0 : /^Card/.test(c) ? 0.5 : /^\d+–\d+ (on|in) /.test(c) ? 1 : /^Rating|^New in/.test(c) ? 2 : /^Pair|with random/.test(c) ? 3 : / vs |^Counter/.test(c) ? 4 : /^Meta/.test(c) ? 5 : 6; };
    var byPrio = function (a, b) { return prio(a) - prio(b); };
    why.sort(byPrio); warn.sort(byPrio);
    var score = combine(parts);
    // Experience: a good score only counts fully with games behind it in this mode
    // (games in other modes give partial credit). Then the off-meta penalty.
    var EX = S.cfg.experience, eff = mg.length + EX.otherModeCredit * (allg.length - mg.length), fam = eff / (eff + EX.games);
    score = fam * score + (1 - fam) * EX.unfamiliar;
    // Off-meta only matters for brawlers you haven't played much IN THIS MODE; your own games here outweigh it.
    score -= penalty * (EX.games / (mg.length + EX.games));
    return { id: b, pl: pl, score: score, parts: parts, why: why.slice(0, 4), warn: warn.slice(0, 2),
             conf: confidence(om.n, Math.max(mm.r[1], mo[1])), line: om.r[1] ? nm(b) + " · " + wl(om.r[0], om.r[1]) + " " + om.where
             : ov[1] ? nm(b) + " · new in " + MN + " (" + ov[1] + " games elsewhere)" : nm(b) + " · untested" };
  }
  function topPicks(pl, ctx, kind, taken, n) {
    var cand = pool(pl);
    if (ui.untested) Object.keys(S.names).forEach(function (id) { id = +id; if (cand.indexOf(id) < 0 && (S.meta.all.b || {})[id]) cand.push(id); });
    var out = cand.filter(function (b) { return taken.indexOf(b) < 0; }).map(function (b) { return scorePick(pl, b, ctx, kind); });
    out.sort(function (a, b) { return b.score - a.score; });
    return n ? out.slice(0, n) : out;
  }

  // Bans: enemy brawlers that hurt us most, here.
  function banList(ctx, taken, protect) {
    var B = S.cfg.ban, total = S.games.length || 1;
    var mm = S.meta.maps && S.meta.maps[ctx.map];
    var md = mm && mm.games >= S.cfg.metaMapMinGames ? mm : (S.meta.modes && S.meta.modes[ctx.mode]);
    var mGames = md ? md.games : 0;
    var ourTop = protect || [];
    var ids = {};
    S.games.forEach(function (g) { g.en.forEach(function (e) { ids[e] = 1; }); });
    if (md) Object.keys(md.b).forEach(function (id) { ids[id] = 1; });
    var out = [];
    Object.keys(ids).forEach(function (id) {
      id = +id;
      if (taken.indexOf(id) >= 0 || ourTop.indexOf(id) >= 0) return;
      var faced = S.games.filter(function (g) { return g.en.indexOf(id) >= 0; });
      var r = rec(faced), rm = rec(faced, function (g) { return g.mode === ctx.mode; });
      var ours = (0.5 - adj(r[0], r[1], K())) * (r[1] / total);
      if (rm[1]) ours *= 1 + B.modeBoost * Math.max(0, 0.5 - adj(rm[0], rm[1], K()));
      var row = metaRow(md, id), pick = mGames ? row[1] / mGames : 0, banRate = mGames ? row[2] / mGames : 0;
      var threat = (adj(row[0], row[1], KM()) - 0.5) * pick + B.metaBanRate * banRate;
      var ctr = 0;
      if (ourTop.length) {
        ourTop.forEach(function (p) { ctr += adj((metaVs(id, p).r)[0], (metaVs(id, p).r)[1], KM()) - 0.5; });
        ctr = (ctr / ourTop.length) * pick;
      }
      var score = B.ours * ours + B.metaThreat * threat + B.counters * ctr;
      var why = [];
      if (r[1]) why.push("We're " + wl(r[0], r[1]) + " vs");
      if (rm[1] >= 2 && rm[0] / rm[1] < 0.45) why.push(wl(rm[0], rm[1]) + " in " + modeName(ctx.mode));
      if (row[1] >= 20) why.push("Meta " + pct(row[0] / row[1]));
      if (banRate >= 0.15) why.push("Banned " + pct(banRate));
      out.push({ id: id, score: score, why: why.slice(0, 3), n: r[1] + row[1] });
    });
    out.sort(function (a, b) { return b.score - a.score; });
    return out;
  }

  function bestPairs(ctx, taken, n) {
    var P = S.cfg.pairs;
    var A = topPicks("me", ctx, "quick", taken, 8), Bp = topPicks("co", ctx, "quick", taken, 8);
    var out = [];
    A.forEach(function (a) {
      Bp.forEach(function (b) {
        if (a.id === b.id) return;
        var both = S.games.filter(function (g) { return g.me === a.id && g.co === b.id; });
        var r = rec(both, function (g) { return g.map === ctx.map; }), where = "on " + ctx.map;
        if (r[1] < S.cfg.mapMinGames) { r = rec(both, function (g) { return g.mode === ctx.mode; }); where = "in " + modeName(ctx.mode); }
        if (!r[1]) { r = rec(both); where = "together"; }
        var syn = metaSyn(a.id, b.id);
        var score = (P.ourPair * edgeOf(r, K()) + P.metaSynergy * edgeOf(syn, KM()) + P.each * (a.score + b.score)) / (P.ourPair + P.metaSynergy + 2 * P.each);
        out.push({ a: a.id, b: b.id, score: score, line: r[1] ? wl(r[0], r[1]) + " " + where : "Never paired yet",
                   meta: syn[1] >= S.cfg.metaPairMinGames ? "Meta " + pct(syn[0] / syn[1]) : "", conf: confidence(r[1], syn[1]) });
      });
    });
    out.sort(function (x, y) { return y.score - x.score; });
    return out.slice(0, n);
  }

  // ---------- win chance ----------
  // Features of a finished draft, from our side. `g` (a past game) is left out of every count it is
  // part of, so the backtest never sees its own result.
  // `them`: the enemy picks, or for blind picks (Diamond) a weighted list [{id, w}] of likely enemies.
  function winParts(map, mode, us, them, me, co, g) {
    var ctx = { map: map, mode: mode };
    var blind = them.length && typeof them[0] === "object";
    var en = blind ? them : them.map(function (id) { return { id: id, w: 1 / them.length }; });
    var sub = function (r, won) { return g && r[1] ? [r[0] - (won ? 1 : 0), r[1] - 1] : r; };
    var mmap = function (b, ourSide) {
      var won = g ? (ourSide === g.win) : false;
      var r = sub(metaRow(S.meta.maps && S.meta.maps[map], b).slice(0, 2), won);
      return adj(r[0], r[1], KM());
    };
    var avg = function (a) { return a.reduce(function (s, x) { return s + x; }, 0) / (a.length || 1); };
    var wavg = function (f) { return en.reduce(function (s, e) { return s + e.w * f(e.id); }, 0); };
    var f1 = avg(us.map(function (b) { return mmap(b, true); })) - wavg(function (b) { return blind ? adj.apply(null, metaRow(S.meta.maps && S.meta.maps[map], b).slice(0, 2).concat([KM()])) : mmap(b, false); });
    var cs = [];
    us.forEach(function (a) {
      cs.push(wavg(function (e) {
        var v = (S.meta.vs && S.meta.vs[a + "|" + e]) || [0, 0];
        v = blind ? v : sub(v, g ? g.win : false); return adj(v[0], v[1], KM()) - 0.5;
      }));
    });
    var syn = function (team, won) {
      var s = [];
      for (var i = 0; i < team.length; i++) for (var j = i + 1; j < team.length; j++) { var v = sub(metaSyn(team[i], team[j]), won); s.push(adj(v[0], v[1], KM())); }
      return avg(s);
    };
    var f3 = syn(us, g ? g.win : false) - (blind ? 0.5 : syn(them, g ? !g.win : false));
    var ourEdge = function (pl, b) {
      if (!b) return 0;
      var list = (S.by[pl][b] || []).filter(function (x) { return x !== g; });
      var r = rec(list, function (x) { return x.map === map; });
      if (r[1] < S.cfg.mapMinGames) r = rec(list, function (x) { return x.mode === mode; });
      return edgeOf(r, K());
    };
    var f4 = (ourEdge("me", me) + ourEdge("co", co)) / 2;
    return { metaMap: f1, counters: avg(cs), synergy: f3, ours: f4 };
  }
  function winScore(parts) {
    var w = S.cfg.winModel.weights, s = 0;
    Object.keys(w).forEach(function (k) { s += w[k] * (parts[k] || 0); });
    return s;
  }
  function logit(b0, k, s) { return 1 / (1 + Math.exp(-(b0 + k * s))); }
  function fitLogistic(xs, ys, lam) {
    var b0 = 0, k = 0;
    for (var it = 0; it < 50; it++) {
      var g0 = 0, gk = 0, h00 = 0, h0k = 0, hkk = 0;
      for (var i = 0; i < xs.length; i++) {
        var p = logit(b0, k, xs[i]), d = p - ys[i], w = p * (1 - p);
        g0 += d; gk += d * xs[i]; h00 += w; h0k += w * xs[i]; hkk += w * xs[i] * xs[i];
      }
      gk += lam * k; hkk += lam;
      var det = h00 * hkk - h0k * h0k;
      if (!det) break;
      b0 -= (hkk * g0 - h0k * gk) / det; k -= (h00 * gk - h0k * g0) / det;
    }
    return { b0: b0, k: k };
  }
  // Fitted once per page load on our past games; also a 5-fold backtest for the "how good is this" line.
  // Likely enemy brawlers for blind picks: how often Diamond+ players pick each brawler on this map
  // (the mode when the map has few games), minus banned brawlers and our own picks.
  function likelyEnemies(map, mode, exclude) {
    var mm = S.meta.maps && S.meta.maps[map], md = S.meta.modes && S.meta.modes[mode];
    var src = mm && mm.games >= S.cfg.winModel.blindMapGames ? mm : md;
    if (!src) return [];
    var out = [], tot = 0;
    Object.keys(src.b).forEach(function (id) {
      if (exclude.indexOf(+id) >= 0) return;
      var n = src.b[id][1]; if (!n) return;
      out.push({ id: +id, w: n }); tot += n;
    });
    out.forEach(function (e) { e.w /= tot; });
    return out;
  }
  function winModel(kind) {
    kind = kind || "full";
    S.winM = S.winM || {};
    if (S.winM[kind]) return S.winM[kind];
    var xs = [], ys = [];
    S.games.forEach(function (g) {
      var us = [g.me, g.co, g.rnd].filter(Boolean);
      var them = kind === "blind" ? likelyEnemies(g.map, g.mode, us) : g.en;
      xs.push(winScore(winParts(g.map, g.mode, us, them, g.me, g.co, g)));
      ys.push(g.win ? 1 : 0);
    });
    var lam = S.cfg.winModel.lambda, n = xs.length, right = 0, base = 0, brier = 0, baseBrier = 0;
    for (var f = 0; f < 5; f++) {
      var tx = [], ty = [], wins = 0;
      for (var i = 0; i < n; i++) if (i % 5 !== f) { tx.push(xs[i]); ty.push(ys[i]); wins += ys[i]; }
      var m = fitLogistic(tx, ty, lam), rate = wins / (ty.length || 1);
      for (var j = f; j < n; j += 5) {
        var p = logit(m.b0, m.k, xs[j]);
        right += (p >= 0.5) === (ys[j] === 1) ? 1 : 0;
        base += (rate >= 0.5) === (ys[j] === 1) ? 1 : 0;
        brier += (p - ys[j]) * (p - ys[j]); baseBrier += (rate - ys[j]) * (rate - ys[j]);
      }
    }
    var full = fitLogistic(xs, ys, lam);
    S.winM[kind] = { b0: full.b0, k: full.k, n: n, base: ys.reduce(function (a, b) { return a + b; }, 0) / (n || 1),
              acc: right / (n || 1), baseAcc: base / (n || 1), brier: brier / (n || 1), baseBrier: baseBrier / (n || 1) };
    return S.winM[kind];
  }
  function winChance(map, mode, us, them, me, co, kind) {
    var m = winModel(kind), parts = winParts(map, mode, us, them, me, co, null), c = S.cfg.winModel.clamp;
    var clampP = function (p) { return Math.min(c[1], Math.max(c[0], p)); };
    var s = winScore(parts), p = clampP(logit(m.b0, m.k, s));
    // Each part's effect: the chance with that part vs with it set to neutral.
    var effects = {};
    Object.keys(S.cfg.winModel.weights).forEach(function (key) {
      var q = {}; Object.keys(parts).forEach(function (x) { q[x] = parts[x]; }); q[key] = 0;
      effects[key] = p - clampP(logit(m.b0, m.k, winScore(q)));
    });
    return { p: p, base: m.base, effects: effects, model: m };
  }
  function winHtml(d) {
    var us = d.slots.filter(function (s) { return s.us; }), them = d.slots.filter(function (s) { return !s.us; });
    var who = function (pl) { return (us.filter(function (s) { return s.who === pl; })[0] || {}).b || null; };
    return winRing(winChance(ui.map, S.mapInfo[ui.map].mode, us.map(function (s) { return s.b; }), them.map(function (s) { return s.b; }), who("me"), who("co"), "full"), false);
  }
  function winRing(w, blind) {
    var P = Math.round(w.p * 100), diff = P - Math.round(w.base * 100);
    var col = P >= 55 ? "var(--d-ok)" : P <= 40 ? "var(--d-bad)" : "var(--d-gold)";
    var lab = { metaMap: blind ? "Our picks vs likely picks (meta, map)" : "Picks on this map (meta)", counters: blind ? "Matchups vs likely enemies" : "Matchups (meta counters)",
                synergy: "Team synergy (meta)", ours: "Our record on these picks" };
    var rows = Object.keys(lab).map(function (k) {
      var e = Math.round(w.effects[k] * 100), wdt = Math.min(50, Math.abs(e) * 2.5);
      return '<div class="dwr"><span>' + lab[k] + '</span><span class="dwb"><i class="' + (e >= 0 ? "up" : "dn") + '" style="width:' + wdt + '%"></i></span><b class="' + (e > 0 ? "ok" : e < 0 ? "bad" : "") + '">' + (e > 0 ? "+" : "") + e + "</b></div>";
    }).join("");
    var m = w.model;
    return '<div class="dwin"><div class="dwin-ring" style="--p:' + P + ";--c:" + col + '"><div><b>' + P + "%</b><small>WIN CHANCE</small></div></div>" +
      '<p class="dwin-vs">' + (diff >= 0 ? "+" : "") + diff + " vs our usual " + Math.round(w.base * 100) + "%</p>" + rows +
      '<p class="dwin-note">' + (blind ? "Blind estimate: enemy picks aren't known, so our picks are compared with the brawlers Diamond+ players usually pick here (minus bans). Less accurate than Mythic. " :
      "Estimate from the draft only (not skill on the day). ") + "Tested on our " + m.n + " past games: right " + Math.round(m.acc * 100) +
      "% of the time vs " + Math.round(m.baseAcc * 100) + "% for always guessing our usual result.</p></div>";
  }

  // ---------- tracker (this device) ----------
  function logGet() { try { return JSON.parse(lsGet(LS_LOG) || "[]"); } catch (e) { return []; } }
  function logSave(entry) {
    var L = logGet().filter(function (x) { return x.id !== entry.id; });
    L.push(entry);
    lsSet(LS_LOG, JSON.stringify(L.slice(-200)));
  }
  function trackerStats() {
    var L = logGet(), mins = S.cfg.trackerMinutes * 60000, f = [0, 0], d = [0, 0];
    // Each battle counts once, against the latest draft on that map made before it.
    S.games.forEach(function (g) {
      var x = null;
      L.forEach(function (e) { if (e.map === g.map && e.t >= g.t - mins && e.t <= g.t + 5 * 60000 && (!x || e.t > x.t)) x = e; });
      if (!x) return;
      ["me", "co"].forEach(function (pl) {
        var top = x.top && x.top[pl];
        if (!top) return;
        var r = g[pl] === top ? f : d;
        r[1]++; if (g.win) r[0]++;
      });
    });
    return { f: f, d: d, n: L.length };
  }

  // ---------- rendering ----------
  function bar(score) {
    var w = Math.max(4, Math.min(100, 50 + score * 300));
    return '<span class="dbar"><i style="width:' + w + '%"></i></span>';
  }
  function dot(c) { return '<span class="dconf ' + c + '" title="Confidence: ' + c + '"></span>'; }
  function header() {
    var u = ui.user;
    return '<div class="dh-top"><div class="dh-brand"><span class="dh-logo">⚔</span><div><b>DRAFT HELPER</b><small>' +
      (S.meta.games ? S.meta.games.toLocaleString() + " meta games" : "collecting meta…") + "</small></div></div>" +
      '<div class="dseg" data-act="user"><button data-v="me" class="' + (u === "me" ? "on" : "") + '">' + esc(S.pname.me) + '</button><button data-v="co" class="' + (u === "co" ? "on" : "") + '">' + esc(S.pname.co) + "</button></div></div>" +
      '<div class="dh-row"><div class="dseg big" data-act="mode"><button data-v="quick" class="' + (ui.mode === "quick" ? "on" : "") + '">Quick<small>Diamond · blind</small></button>' +
      '<button data-v="mythic" class="' + (ui.mode === "mythic" ? "on" : "") + '">Mythic<small>full draft</small></button></div></div>' +
      '<button class="dmap" data-act="pickmap">' + (ui.map ? modeIcon(ui.map) + "<span><b>" + esc(ui.map) + "</b><small>" + esc(modeName(S.mapInfo[ui.map].mode)) +
        (mapLabel(ui.map) ? " · " + esc(mapLabel(ui.map)) : "") + "</small></span>" : '<span><b>Choose map</b><small>Tap to search</small></span>') + '<em>▾</em></button>';
  }
  function ctxFor(map) { return { map: map, mode: S.mapInfo[map].mode }; }

  function renderQuick() {
    if (!ui.map) return '<div class="dh-empty">Pick the map to get bans, picks and pairs.</div>';
    var ctx = ctxFor(ui.map), taken = ui.quickBans.slice();
    var mine = { me: topPicks("me", ctx, "quick", taken, S.cfg.quickTop), co: topPicks("co", ctx, "quick", taken, S.cfg.quickTop) };
    // Bans never target our own top 3 picks for this map.
    var protect = mine.me.slice(0, 3).map(function (x) { return x.id; }).concat(mine.co.slice(0, 3).map(function (x) { return x.id; }));
    var bans = banList(ctx, taken, protect).slice(0, 2);
    var pairs = bestPairs(ctx, taken, 3);
    // tracker snapshot
    if (!ui.logId) ui.logId = "q" + Date.now();
    logSave({ id: ui.logId, t: Date.now(), map: ui.map, kind: "quick", top: { me: mine.me[0] && mine.me[0].id, co: mine.co[0] && mine.co[0].id } });
    var order = ui.user === "me" ? ["me", "co"] : ["co", "me"];
    var h = '<div class="dq">';
    h += '<div class="dsec"><h4>Bans</h4><div class="dbans">' + bans.map(function (b, i) {
      var pl = order[i];
      return '<div class="dban' + (pl === ui.user ? " you" : "") + '">' + icon(b.id) + "<span><small>" + esc(playerName(pl)) + " bans</small><b>" + esc(nm(b.id)) +
        "</b><em>" + esc(b.why.join(" · ")) + "</em></span></div>";
    }).join("") + "</div>";
    h += '<div class="dbanned"><span>In this game:</span>' + ui.quickBans.map(function (id) {
      return '<button class="dchip x" data-act="unban" data-id="' + id + '">' + icon(id, "dci") + esc(nm(id)) + " ✕</button>";
    }).join("") + '<button class="dchip add" data-act="addban">+ Mark banned</button></div></div>';
    h += '<div class="dsec"><h4>Picks</h4><div class="dcols">' + order.map(function (pl) {
      return '<div class="dcol' + (pl === ui.user ? " you" : "") + '"><h5>' + esc(playerName(pl)) + (pl === ui.user ? " <i>you</i>" : "") + "</h5>" +
        mine[pl].map(function (s, i) {
          return '<div class="dpick' + (i === 0 ? " top" : "") + '">' + icon(s.id) + '<span class="dpm"><b>' + esc(nm(s.id)) + dot(s.conf) + "</b>" +
            "<small>" + esc(s.line.replace(nm(s.id) + " · ", "")) + "</small>" + bar(s.score) + "</span></div>";
        }).join("") + "</div>";
    }).join("") + "</div></div>";
    var pairsHtml = '<div class="dsec"><h4>Best pair</h4>' + pairs.map(function (p, i) {
      return '<div class="dpair' + (i === 0 ? " top" : "") + '">' + icon(p.a) + icon(p.b) + "<span><b>" + esc(nm(p.a)) + " + " + esc(nm(p.b)) + dot(p.conf) + "</b><small>" +
        esc(p.line + (p.meta ? " · " + p.meta : "")) + "</small></span>" + bar(p.score) + "</div>";
    }).join("") + "</div>";
    h += pairsHtml;
    // Blind win chance: our 3 picks + the game's bans.
    var qp = ui.qpicks, slot = function (pl) {
      var id = qp[pl];
      return '<button class="dqs' + (id ? " f" : "") + '" data-act="qpick" data-v="' + pl + '">' + (id ? icon(id) : '<span class="dqs-plus">+</span>') +
        "<small>" + esc(playerName(pl)) + "</small><b>" + (id ? esc(nm(id)) : "Tap") + "</b></button>";
    };
    h += '<div class="dsec"><h4>Win chance</h4><p class="dhint">Once picks lock in: tap our 3 brawlers' + (ui.quickBans.length ? "" : ", and mark the bans above") + ".</p>" +
      '<div class="dqs-row">' + ["me", "co", "rnd"].map(slot).join("") + "</div>";
    if (qp.me && qp.co && qp.rnd) {
      var us = [qp.me, qp.co, qp.rnd];
      var them = likelyEnemies(ui.map, ctx.mode, us.concat(ui.quickBans));
      h += winRing(winChance(ui.map, ctx.mode, us, them, qp.me, qp.co, "blind"), true) +
        '<button class="dbtn sm" data-act="qclear">Clear picks</button>';
    }
    h += "</div>";
    return h + "</div>";
  }

  // ----- Mythic -----
  function newDraft(weFirst) {
    var order = S.cfg.draft.pickOrder, us = weFirst ? "A" : "B";
    return { weFirst: weFirst, phase: "bans", bans: { us: [], them: [] },
             slots: order.map(function (t) { return { us: t === us, who: null, b: null }; }), top: {} };
  }
  function snapshot() { ui.history.push(JSON.stringify(ui.draft)); if (ui.history.length > 60) ui.history.shift(); }
  function draftTaken(d) {
    return d.bans.us.concat(d.bans.them).concat(d.slots.filter(function (s) { return s.b; }).map(function (s) { return s.b; }));
  }
  function curSlot(d) { for (var i = 0; i < d.slots.length; i++) if (!d.slots[i].b) return i; return -1; }
  function usedPickers(d) { return d.slots.filter(function (s) { return s.us && s.b; }).map(function (s) { return s.who; }); }
  function defaultPicker(d) {
    var used = usedPickers(d);
    if (d.picker && used.indexOf(d.picker) < 0) return d.picker;
    if (used.indexOf(ui.user) < 0) return ui.user;
    if (used.indexOf(other(ui.user)) < 0) return other(ui.user);
    return "rnd";
  }
  function timeline(d) {
    var cur = d.phase === "picks" ? curSlot(d) : -1;
    var banRow = function (list, us) {
      var n = S.cfg.draft.bansPerPlayer * S.cfg.draft.teamSize, out = "";
      for (var i = 0; i < n; i++) out += '<span class="dtb ' + (us ? "us" : "them") + (list[i] ? " f" : "") + '">' + (list[i] ? icon(list[i]) : "") + "</span>";
      return out;
    };
    var h = '<div class="dtl"><div class="dtl-bans"><span class="lab us">Our bans</span>' + banRow(d.bans.us, true) +
      '<span class="lab them">Their bans</span>' + banRow(d.bans.them, false) + "</div><div class=\"dtl-picks\">";
    d.slots.forEach(function (s, i) {
      h += '<div class="dts ' + (s.us ? "us" : "them") + (i === cur ? " cur" : "") + (s.b ? " f" : "") + '"><span class="n">' + (i + 1) + "</span>" +
        (s.b ? icon(s.b) : "") + "<small>" + (s.b ? esc(s.us ? (s.who === "rnd" ? "Random" : playerName(s.who)) : nm(s.b)) : s.us ? "Us" : "Them") + "</small></div>";
    });
    return h + "</div></div>";
  }
  function renderMythic() {
    if (!ui.map) return '<div class="dh-empty">Pick the map, then set who picks first.</div>';
    var d = ui.draft;
    if (!d) {
      return '<div class="dside"><h4>Who picks first?</h4><button class="dbtn us" data-act="first" data-v="1">We pick first</button>' +
        '<button class="dbtn them" data-act="first" data-v="0">They pick first</button></div>';
    }
    var ctx = ctxFor(ui.map), taken = draftTaken(d);
    var h = timeline(d) + '<div class="dctl"><button class="dbtn sm" data-act="undo"' + (ui.history.length ? "" : " disabled") + '>↶ Undo</button>' +
      '<button class="dbtn sm" data-act="reset">New draft</button></div>';
    if (d.phase === "bans") {
      var protect = topPicks("me", ctx, "quick", taken, 3).concat(topPicks("co", ctx, "quick", taken, 3)).map(function (x) { return x.id; });
      var bans = banList(ctx, taken, protect).slice(0, 3);
      h += '<div class="dsec"><h4>Suggested bans <small>(tap to use as our ban)</small></h4><div class="dbans three">' + bans.map(function (b, i) {
        return '<button class="dban' + (i === 0 ? " you" : "") + '" data-act="banpick" data-id="' + b.id + '">' + icon(b.id) + "<span><small>" +
          ["Best ban", "2nd ban", "3rd ban"][i] + "</small><b>" + esc(nm(b.id)) + "</b><em>" + esc(b.why.join(" · ")) + "</em></span></button>";
      }).join("") + "</div></div>";
      h += '<div class="dsec"><h4>Tap every ban</h4><div class="dduo"><button class="dbtn us" data-act="addban2" data-v="us">+ Our ban</button>' +
        '<button class="dbtn them" data-act="addban2" data-v="them">+ Their ban</button></div>' +
        '<button class="dbtn go" data-act="tobans">Bans done → picks</button></div>';
      return h;
    }
    var i = curSlot(d);
    if (i < 0) {
      var ts = trackerStats();
      return h + '<div class="dsec done"><h4>Draft complete</h4>' + winHtml(d) + '<p>Good luck. This draft is saved on this phone; once the game shows up in the Battle Log it counts toward the stat below.</p></div>';
    }
    var s = d.slots[i];
    if (!s.us) {
      h += '<div class="dsec"><h4>Enemy pick ' + (i + 1) + "</h4><p class=\"dhint\">Tap the brawler they picked.</p>" + grid("enemy", ctx, taken) + "</div>";
      return h;
    }
    var used = usedPickers(d), picker = defaultPicker(d);
    d.picker = picker;
    h += '<div class="dsec"><h4>Our pick ' + (i + 1) + ' · who\'s picking?</h4><div class="dseg wide" data-act="picker">' + ["me", "co", "rnd"].map(function (p) {
      var dis = used.indexOf(p) >= 0;
      return '<button data-v="' + p + '" class="' + (p === picker ? "on" : "") + '"' + (dis ? " disabled" : "") + ">" + esc(playerName(p)) + "</button>";
    }).join("") + "</div>";
    if (picker === "rnd") {
      h += '<p class="dhint">Tap what our random picked.</p>' + grid("ours", ctx, taken) + "</div>";
      return h;
    }
    var mctx = { map: ctx.map, mode: ctx.mode, enemies: d.slots.filter(function (x) { return !x.us && x.b; }).map(function (x) { return x.b; }),
                 partner: (d.slots.filter(function (x) { return x.us && x.b && x.who === other(picker); })[0] || {}).b || null,
                 rnd: (d.slots.filter(function (x) { return x.us && x.b && x.who === "rnd"; })[0] || {}).b || null,
                 team: d.slots.filter(function (x) { return x.us && x.b; }).map(function (x) { return x.b; }) };
    var top = topPicks(picker, mctx, "mythic", taken, S.cfg.mythicTop);
    d.top[picker] = top[0] && top[0].id;
    h += '<div class="dsugs">' + top.map(function (t, k) {
      return '<button class="dsug' + (k === 0 ? " top" : "") + (picker === ui.user ? " you" : "") + '" data-act="lockpick" data-id="' + t.id + '"><span class="rk">' + (k + 1) + "</span>" + icon(t.id) +
        '<span class="dsm"><b>' + esc(nm(t.id)) + dot(t.conf) + "</b>" + bar(t.score) + '<span class="chips">' +
        t.why.map(function (c) { return '<i class="ok">' + esc(c) + "</i>"; }).join("") + t.warn.map(function (c) { return '<i class="bad">' + esc(c) + "</i>"; }).join("") +
        "</span></span></button>";
    }).join("") + "</div><p class=\"dhint\">Tap a suggestion to lock it in, or pick another brawler:</p>" + grid("ours", ctx, taken, picker) + "</div>";
    return h;
  }

  // Brawler grid with search. Enemy grids put the map's most-picked brawlers first; ours put the picker's pool first.
  function gridOrder(kind, ctx, pl) {
    var ids = Object.keys(S.names).map(Number);
    var mm = S.meta.maps && S.meta.maps[ctx.map], md = S.meta.modes && S.meta.modes[ctx.mode];
    var pop = function (id) { return (metaRow(mm, id)[1] || 0) * 3 + (metaRow(md, id)[1] || 0); };
    if (pl === "me" || pl === "co") {
      var p = S.by[pl];
      return ids.sort(function (a, b) { return ((p[b] || []).length - (p[a] || []).length) || (pop(b) - pop(a)); });
    }
    return ids.sort(function (a, b) { return pop(b) - pop(a) || (nm(a) < nm(b) ? -1 : 1); });
  }
  function grid(kind, ctx, taken, pl) {
    var ids = gridOrder(kind, ctx, pl);
    return '<div class="dgrid-wrap"><input class="dsearch" type="search" placeholder="Search brawlers" data-act="gsearch" autocomplete="off">' +
      '<div class="dgrid" data-kind="' + kind + '">' + ids.map(function (id) {
        var t = taken.indexOf(id) >= 0;
        return '<button class="dg' + (t ? " t" : "") + '" data-act="gpick" data-id="' + id + '" data-n="' + esc(nm(id).toLowerCase()) + '"' + (t ? " disabled" : "") + ">" + icon(id) + "<small>" + esc(nm(id)) + "</small></button>";
      }).join("") + "</div></div>";
  }

  function trackerLine() {
    var ts = trackerStats();
    if (!ts.f[1] && !ts.d[1]) return '<p class="dtrack">Followed the helper: no matched games yet (drafts on this phone are matched to the Battle Log by map and time).</p>';
    return '<p class="dtrack">Followed the helper: <b>' + wl(ts.f[0], ts.f[1]) + "</b> · Didn't: <b>" + wl(ts.d[0], ts.d[1]) + "</b> <small>(each of us counted per game, this phone)</small></p>";
  }

  function sheet() {
    if (!ui.sheet) return "";
    if (ui.sheet === "map") {
      var maps = Object.keys(S.mapInfo);
      var metaG = function (m) { return (S.meta.maps && S.meta.maps[m] && S.meta.maps[m].games) || 0; };
      maps.sort(function (a, b) { return (S.mapGames[b] || 0) - (S.mapGames[a] || 0) || metaG(b) - metaG(a) || (a < b ? -1 : 1); });
      return '<div class="dsheet"><div class="dsheet-in"><div class="dsheet-hd"><input class="dsearch" type="search" placeholder="Search maps" data-act="msearch" autocomplete="off"><button class="dx" data-act="close">✕</button></div>' +
        '<div class="dmaps">' + maps.map(function (m) {
          var ours = S.games.filter(function (g) { return g.map === m; }), r = rec(ours);
          return '<button class="dmrow" data-act="setmap" data-v="' + esc(m) + '" data-n="' + esc((m + " " + modeName(S.mapInfo[m].mode)).toLowerCase()) + '">' + modeIcon(m) +
            "<span><b>" + esc(m) + "</b><small>" + esc(modeName(S.mapInfo[m].mode)) + (r[1] ? " · we're " + wl(r[0], r[1]) : " · not played yet") +
            (metaG(m) ? " · meta " + metaG(m) + " games" : "") + "</small></span></button>";
        }).join("") + "</div></div></div>";
    }
    // ban sheet (quick bans / mythic bans) or one of our Quick Mode picks
    var ctx = ctxFor(ui.map), taken = ui.mode === "quick" ? ui.quickBans : draftTaken(ui.draft);
    var qpl = ui.sheet.indexOf("qpick-") === 0 ? ui.sheet.slice(6) : null;
    var t = qpl ? playerName(qpl) + "'s pick" : ui.sheet === "ban-them" ? "Their ban" : ui.sheet === "ban-us" ? "Our ban" : "Banned brawler";
    return '<div class="dsheet"><div class="dsheet-in"><div class="dsheet-hd"><b class="dsheet-t">' + esc(t) +
      '</b><button class="dx" data-act="close">✕</button></div>' + grid(qpl ? "ours" : "ban", ctx, taken, qpl) + "</div></div>";
  }

  function render() {
    if (!S) return;
    var y = window.scrollY;
    root.innerHTML = '<div class="dh mode-' + ui.mode + '">' + header() + (ui.mode === "quick" ? renderQuick() : renderMythic()) + trackerLine() +
      '<label class="dtog"><input type="checkbox" data-act="untested"' + (ui.untested ? " checked" : "") + "> Show untested picks (meta only)</label>" +
      '<p class="dfoot">Scores mix our games with the meta (' + (S.meta.games || 0).toLocaleString() + " ranked games from players in our lobbies, last " + (S.meta.days || 14) +
      " days, Diamond+). Small samples are pulled toward 50%. Dots: confidence from how many games back it up. Settings: draft-config.json.</p></div>" + sheet();
    if (ui.sheet) {
      var inp = root.querySelector(".dsheet .dsearch");
      if (inp && !("ontouchstart" in window)) inp.focus({ preventScroll: true });
    } else window.scrollTo(0, y);
  }

  // ---------- events ----------
  function filterList(input, sel) {
    var q = input.value.trim().toLowerCase();
    input.closest(".dgrid-wrap, .dsheet-in").querySelectorAll(sel).forEach(function (el) {
      el.hidden = q && el.dataset.n.indexOf(q) < 0;
    });
  }
  function onClick(e) {
    var el = e.target.closest("[data-act]");
    if (!el || !root.contains(el)) return;
    var act = el.dataset.act;
    if (act === "user" || act === "mode" || act === "picker") {
      var b = e.target.closest("button"); if (!b || b.disabled) return;
      if (act === "user") { ui.user = b.dataset.v; lsSet(LS_USER, ui.user); }
      if (act === "mode") { ui.mode = b.dataset.v; lsSet(LS_MODE, ui.mode); }
      if (act === "picker") ui.draft.picker = b.dataset.v;
      render(); return;
    }
    switch (act) {
      case "pickmap": ui.sheet = "map"; render(); break;
      case "close": ui.sheet = null; render(); break;
      case "setmap":
        ui.map = el.dataset.v; ui.sheet = null; ui.quickBans = []; ui.qpicks = { me: null, co: null, rnd: null }; ui.draft = null; ui.history = []; ui.logId = null; render(); window.scrollTo(0, root.offsetTop - 8); break;
      case "addban": ui.sheet = "ban"; render(); break;
      case "qpick": ui.sheet = "qpick-" + el.dataset.v; render(); break;
      case "qclear": ui.qpicks = { me: null, co: null, rnd: null }; render(); break;
      case "unban": ui.quickBans = ui.quickBans.filter(function (x) { return x !== +el.dataset.id; }); render(); break;
      case "untested": ui.untested = el.checked; lsSet(LS_UNTESTED, ui.untested ? "1" : "0"); render(); break;
      case "first": ui.draft = newDraft(el.dataset.v === "1"); ui.history = []; ui.logId = "m" + Date.now(); render(); break;
      case "undo": if (ui.history.length) { ui.draft = JSON.parse(ui.history.pop()); render(); } break;
      case "reset": ui.draft = null; ui.history = []; render(); break;
      case "addban2": ui.sheet = el.dataset.v === "us" ? "ban-us" : "ban-them"; render(); break;
      case "banpick": addBan("us", +el.dataset.id); break;
      case "tobans": snapshot(); ui.draft.phase = "picks"; render(); break;
      case "lockpick": lockPick(+el.dataset.id); break;
      case "gpick":
        var id = +el.dataset.id;
        if (ui.sheet === "ban") { if (ui.quickBans.length < 6) ui.quickBans.push(id); ui.sheet = null; render(); }
        else if (ui.sheet && ui.sheet.indexOf("qpick-") === 0) {
          var pl = ui.sheet.slice(6); ["me", "co", "rnd"].forEach(function (k) { if (ui.qpicks[k] === id) ui.qpicks[k] = null; });
          ui.qpicks[pl] = id; ui.sheet = null; render();
        }
        else if (ui.sheet === "ban-us" || ui.sheet === "ban-them") { var side = ui.sheet === "ban-us" ? "us" : "them"; ui.sheet = null; addBan(side, id); }
        else lockPick(id);
        break;
    }
  }
  function addBan(side, id) {
    var d = ui.draft, n = S.cfg.draft.bansPerPlayer * S.cfg.draft.teamSize;
    if (d.bans[side].length >= n || draftTaken(d).indexOf(id) >= 0) { render(); return; }
    snapshot(); d.bans[side].push(id); render();
  }
  function lockPick(id) {
    var d = ui.draft, i = curSlot(d);
    if (i < 0 || draftTaken(d).indexOf(id) >= 0) return;
    snapshot();
    var s = d.slots[i];
    s.b = id;
    if (s.us) { s.who = d.picker || defaultPicker(d); d.picker = null; }
    // save for the tracker: each of our #1 suggestions at their own turn
    var top = {};
    if (d.top.me) top.me = d.top.me;
    if (d.top.co) top.co = d.top.co;
    logSave({ id: ui.logId, t: Date.now(), map: ui.map, kind: "mythic", top: top });
    render();
  }
  function onInput(e) {
    var el = e.target;
    if (el.dataset.act === "gsearch") filterList(el, ".dg");
    if (el.dataset.act === "msearch") filterList(el, ".dmrow");
  }

  window.DraftHelper = {
    open: function (statsData) {
      stats = statsData;
      if (!root) {
        root = document.getElementById("view-draft");
        root.addEventListener("click", onClick);
        root.addEventListener("input", onInput);
      }
      if (!S) load(); else render();
    }
  };
  // draft.js loads after the page; if the Draft tab is already showing, open it now.
  var v = document.getElementById("view-draft");
  if (v && !v.hidden && window.__draftStats) window.DraftHelper.open(window.__draftStats);
})();
