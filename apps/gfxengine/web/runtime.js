// The GFX Engine player: draws graphics (compositions of layers) and plays
// them in and out, and the transitions between Preview and Program.
//
// Used by the outputs (output.html), the control panel's thumbnails and
// Composer canvas, and exported HTML graphics.
(function () {
  "use strict";
  const GFX = (window.GFX = {});
  const W = 1920, H = 1080;
  GFX.W = W; GFX.H = H;
  GFX.base = "";          // where assets/ and fonts/ are (another engine, for ?live=)

  const url = p => (!p ? "" : /^(https?:|data:|blob:)/.test(p) ? p : GFX.base + (GFX.base && !p.startsWith("/") ? "/" : "") + p);
  GFX.url = url;

  // --- fonts ------------------------------------------------------------------
  // Fonts that come with the engine, and stand-ins for broadcast fonts that
  // can't (Gotham, Trade Gothic...) until their files are added to the assets.
  const BUILTIN = [
    ["Inter", "fonts/Inter.ttf", "100 900"],
    ["Bebas Neue", "fonts/BebasNeue.ttf", "400"],
    ["Anton", "fonts/Anton-Regular.ttf", "400"],
    // (stands in for Brick, the Smash scoreboard's names, at Brick's size)
    ["Permanent Marker", "fonts/PermanentMarker-Regular.ttf", "400", "size-adjust:80%"],
    ...[400, 500, 700, 800, 900].map(w => ["Montserrat", `fonts/Montserrat-${w}.woff2`, String(w)]),
    ...[400, 500, 600, 700].map(w => ["Barlow Condensed", `fonts/BarlowCondensed-${w}.woff2`, String(w)]),
    ...[700, 900].map(w => ["Vazirmatn", `fonts/Vazirmatn-${w}.woff2`, String(w)]),
    // (the SCC 2026 graphics' font: Footer, Caster, Head to Head...)
    ...[300, 700].map(w => ["Open Sauce One", `fonts/OpenSauceOne-${w}.woff2`, String(w)]),
  ];
  GFX.builtinFonts = ["Inter", "Montserrat", "Barlow Condensed", "Bebas Neue", "Anton", "Permanent Marker", "Vazirmatn", "Open Sauce One"];
  const STANDINS = [
    [/gotham.*(black|ultra)/i, "Montserrat", 900], [/gotham.*bold/i, "Montserrat", 700],
    [/gotham.*medium/i, "Montserrat", 500], [/gotham/i, "Montserrat", 400],
    [/(trade.?gothic|tradegothic).*(cond|cn|20)/i, "Barlow Condensed", 700], [/trade.?gothic/i, "Barlow Condensed", 600],
    [/vazirmatn.*black/i, "Vazirmatn", 900], [/vazirmatn/i, "Vazirmatn", 700],
    [/open.?sauce.*(light|thin|300)/i, "Open Sauce One", 300], [/open.?sauce/i, "Open Sauce One", 700],
    [/anton/i, "Anton", 400], [/brick/i, "Permanent Marker", 400],
    [/redzone|carbon|bebas|impact|oswald/i, "Bebas Neue", 400],
    [/barlow.?condensed.*(extra.?bold|black)/i, "Barlow Condensed", 700], [/barlow.?condensed.*semi/i, "Barlow Condensed", 600],
    [/barlow.?condensed.*bold/i, "Barlow Condensed", 700], [/barlow.?condensed.*medium/i, "Barlow Condensed", 500],
    [/barlow.?condensed/i, "Barlow Condensed", 400],
    // (Bio Sans, the new name plate's names: an Adobe font, where it isn't on the PC)
    [/bio.?sans.*(black|heavy|extra.?bold)/i, "Montserrat", 900], [/bio.?sans.*bold/i, "Montserrat", 800], [/bio.?sans/i, "Montserrat", 500],
    [/neographik/i, "Montserrat", 800], [/bourgeois/i, "Barlow Condensed", 700], [/dharma.?gothic/i, "Bebas Neue", 400],
    [/(helvetica|arial|roboto|sf.?pro|segoe).*(black|heavy)/i, "Inter", 900],
    [/(helvetica|arial|roboto|sf.?pro|segoe).*bold/i, "Inter", 700],
  ];
  let assetFonts = new Set();
  let fontStyle = null;
  GFX.loadFonts = function (fonts) {
    fonts = fonts || [];
    const key = JSON.stringify(fonts.map(f => f.path || [f.postscript, f.adobe, f.kit && f.kit.id])) + GFX.base;
    if (fontStyle && fontStyle.dataset.key === key) return;
    // Each font by its PostScript name, then by its other names (its file
    // name, full name...), which a design may know it by; the first claim wins.
    const named = new Map();
    const files = fonts.filter(f => f.path && !f.system);
    for (const f of files) if (f.postscript && !named.has(f.postscript.toLowerCase())) named.set(f.postscript.toLowerCase(), [f.postscript, f]);
    for (const f of files) for (const a of f.aliases || []) if (a && !named.has(a.toLowerCase())) named.set(a.toLowerCase(), [a, f]);
    // Fonts installed on this PC (Windows' Fonts folder...): by their family
    // ("Gotham", each weight its own face) and by every other name a design may
    // know them by ("Gotham-Bold", "Gotham Bold"). The browser finds them by
    // name (local()), else the engine serves the file (OBS on another PC).
    const installed = fonts.filter(f => f.system);
    const builtinLow = new Set(GFX.builtinFonts.map(x => x.toLowerCase()));
    systemFamilies = new Set();
    const familyCss = [];
    for (const f of installed) {
      const fam = (f.family || "").toLowerCase();
      if (!fam || builtinLow.has(fam) || named.has(fam)) continue;
      systemFamilies.add(fam);
      familyCss.push(`@font-face{font-family:"${cssq(f.family)}";src:${systemSrc(f)};font-weight:${f.weight || 400};` +
        `font-style:${f.italic ? "italic" : "normal"};font-display:block}`);
    }
    for (const f of installed) for (const a of [f.postscript, ...(f.aliases || [])]) {
      const low = String(a || "").toLowerCase();
      if (low && !named.has(low) && !systemFamilies.has(low) && !builtinLow.has(low)) named.set(low, [a, f]);
    }
    assetFonts = new Set([...named.keys()]);
    // Adobe Fonts (no files here): ones Creative Cloud installed on this PC,
    // found by name (local()), then the web project's (its CSS from Adobe).
    adobeFonts = new Map();
    const kits = new Set(), adobeCss = [];
    for (const f of fonts) {
      if (!f.adobe) continue;
      const fams = [];
      if (f.local && f.local.length) {
        const fam = "SCC Adobe " + f.postscript;
        adobeCss.push(`@font-face{font-family:"${cssq(fam)}";src:${f.local.map(n => `local("${cssq(n)}")`).join(",")};` +
          `font-weight:${f.weight || 400};font-style:${f.italic ? "italic" : "normal"};font-display:block}`);
        fams.push(fam);
      }
      if (f.kit && f.kit.family) { fams.push(f.kit.family); if (f.kit.id) kits.add(f.kit.id); }
      if (!fams.length) continue;
      const entry = { stack: fams.map(x => `"${cssq(x)}"`).join(", "), weight: (f.kit && f.kit.weight) || f.weight || 400, italic: !!f.italic };
      for (const a of [f.postscript, ...(f.aliases || [])]) if (a && !adobeFonts.has(fontKey(a))) adobeFonts.set(fontKey(a), entry);
    }
    const css = [...kits].map(id => `@import url("https://use.typekit.net/${encodeURIComponent(id)}.css");`).concat(adobeCss, BUILTIN.map(([fam, file, weight, extra]) =>
      `@font-face{font-family:"${fam}";src:url("${url(file)}");font-weight:${weight};font-display:block${extra ? ";" + extra : ""}}`));
    for (const [name, f] of named.values()) css.push(`@font-face{font-family:"${cssq(name)}";src:${f.system ? systemSrc(f) : `url("${url(encodeURI(f.path))}")`};font-display:block}`);
    css.push(...familyCss);
    if (!fontStyle) { fontStyle = document.createElement("style"); document.head.appendChild(fontStyle); }
    fontStyle.dataset.key = key;
    fontStyle.textContent = css.join("\n");
    if (document.fonts) document.fonts.ready.then(() => GFX.refit());
  };
  const cssq = s => String(s).replace(/["\\]/g, "");
  // An installed font: by its names on this PC, then its file from the engine.
  const systemSrc = f => (f.local || []).map(n => `local("${cssq(n)}")`)
    .concat(f.path ? [`url("${url(encodeURI(f.path))}")`] : []).join(",");
  let systemFamilies = new Set();
  const fontKey = s => String(s || "").toLowerCase().replace(/[^a-z0-9]/g, "");
  let adobeFonts = new Map();
  // [font-family stack, weight] for a text layer.
  GFX.fontFor = function (layer) {
    const name = layer.font || "Inter";
    if (assetFonts.has(name.toLowerCase())) return [`"${cssq(name)}", "Inter", sans-serif`, "normal"];
    const adobe = adobeFonts.get(fontKey(name));
    if (adobe) {
      // (where the font can't load, e.g. another PC without it: the usual stand-in)
      const st = STANDINS.find(([re]) => re.test(name));
      return [`${adobe.stack}, ${st ? `"${st[1]}", ` : ""}"Inter", sans-serif`, adobe.weight, adobe.italic];
    }
    if (GFX.builtinFonts.includes(name)) return [`"${name}", "Inter", sans-serif`, layer.weight || 400];
    for (const [re, fam, weight] of STANDINS) if (re.test(name)) return [`"${cssq(name)}", "${fam}", "Inter", sans-serif`, weight];
    return [`"${cssq(name)}", "Inter", sans-serif`, layer.weight || 400];
  };
  GFX.hasFont = name => assetFonts.has(String(name || "").toLowerCase()) || systemFamilies.has(String(name || "").toLowerCase()) ||
    adobeFonts.has(fontKey(name)) || GFX.builtinFonts.includes(name);

  // --- data and fields -----------------------------------------------------------
  const ctx = { tables: {} };
  GFX.setData = function (tables) { ctx.tables = tables || {}; GFX.retext(); tickRotators(); redrawBrackets(); redrawGameflows(); reshow(); };
  // The engine's clock (seconds), so every output changes sponsor at the same moment.
  let clockOffset = 0;
  GFX.setClock = function (engineNow) { if (engineNow) clockOffset = engineNow * 1000 - Date.now(); };
  GFX.now = () => Date.now() + clockOffset;

  const colIndex = s => [...s.toUpperCase()].reduce((n, ch) => n * 26 + ch.charCodeAt(0) - 64, 0) - 1;
  GFX.lookup = function (rows, ref) {
    ref = ref.trim();
    let m = /^([A-Za-z]{1,3})(\d{1,5})$/.exec(ref);
    if (m) { const r = rows[+m[2] - 1]; return (r && r[colIndex(m[1])]) || ""; }
    m = /^(.*)#\s*(\d+)$/.exec(ref);
    if (m && rows.length) {
      const c = rows[0].findIndex(h => h.trim().toLowerCase() === m[1].trim().toLowerCase());
      if (c >= 0) { const r = rows[+m[2]]; return (r && r[c]) || ""; }
    }
    const row = rows.find(r => r[0] && r[0].trim().toLowerCase() === ref.toLowerCase());
    return row ? row[1] || "" : "";
  };
  const pad = n => String(n).padStart(2, "0");
  function token(t) {
    const now = new Date();
    const low = t.toLowerCase();
    if (low === "time") { const h = now.getHours() % 12 || 12; return `${pad(h)}:${pad(now.getMinutes())} ${now.getHours() < 12 ? "AM" : "PM"}`; }
    if (low === "time24") return `${pad(now.getHours())}:${pad(now.getMinutes())}`;
    if (low === "date") return now.toLocaleDateString(undefined, { weekday: "short", month: "numeric", day: "numeric" }).toUpperCase();
    if (low === "clock") {
      // Global's clock: the time of day, or the countdown for Starting Soon / Be Right Back.
      const g = k => GFX.lookup(ctx.tables.Global || [], k);
      const mode = g("Clock mode"), until = g("Clock until");
      if (mode === "soon" || mode === "brb") return until ? token("countdown:" + until) : "00:00";
      return token("time") + (g("Clock zone") ? " " + g("Clock zone") : "");
    }
    if (low === "timer") return GFX.timerText();
    let m = /^countdown:\s*(\d{1,2}):(\d{2})$/i.exec(t);
    if (m) {
      // To a time of day (today, or tomorrow if it's gone).
      const target = new Date(now); target.setHours(+m[1], +m[2], 0, 0);
      let s = Math.max(0, Math.round((target - now) / 1000));
      if (target < now && now - target > 12 * 3600e3) { target.setDate(target.getDate() + 1); s = Math.round((target - now) / 1000); }
      const h = Math.floor(s / 3600);
      return (h ? `${h}:${pad(Math.floor(s / 60) % 60)}` : pad(Math.floor(s / 60))) + `:${pad(s % 60)}`;
    }
    m = /^countdown:\s*([^!]+![^!]+)$/i.exec(t);
    if (m) {
      // To a moment in the data ({{countdown:Run of show!Next map at}}): the
      // engine's time in seconds, or a time of day.
      const v = token(m[1].trim()).trim();
      if (/^\d{1,2}:\d{2}$/.test(v)) return token("countdown:" + v);
      const at = parseFloat(v);
      if (!isFinite(at) || at <= 0) return "00:00";
      const s = Math.max(0, Math.round(at - GFX.now() / 1000)), h = Math.floor(s / 3600);
      return (h ? `${h}:${pad(Math.floor(s / 60) % 60)}` : pad(Math.floor(s / 60))) + `:${pad(s % 60)}`;
    }
    m = /^([^!]+)!(.+)$/.exec(t);
    if (m) {
      const name = Object.keys(ctx.tables).find(k => k.toLowerCase() === m[1].trim().toLowerCase());
      if (!name) return "";
      // A team's colour in a graphic set to that team's secondary colour
      // (Control's Team colours: {{Global!Left color@<graphic id>}}, see teamColoured).
      const tc = /^\s*(left|right) colou?r@(.+)$/i.exec(m[2]);
      if (tc) {
        const side = tc[1].toLowerCase(), pick = (ctx.tables["Team colours"] || []).find(r => r[0] === tc[2].trim());
        const second = pick && pick[side === "left" ? 1 : 2] === "secondary";
        const S = side === "left" ? "Left" : "Right";
        return (second && GFX.lookup(ctx.tables[name], S + " secondary color")) || GFX.lookup(ctx.tables[name], S + " color");
      }
      return GFX.lookup(ctx.tables[name], m[2]);
    }
    return "{{" + t + "}}";
  }
  // Global's timer: started, paused, reset and set from Control (or Companion).
  GFX.timerSecs = function () {
    const g = k => GFX.lookup(ctx.tables.Global || [], k);
    const secs = +g("Timer secs") || 0, started = +g("Timer started") || 0, down = !!g("Timer down");
    if (!started) return secs;
    const run = GFX.now() / 1000 - started;
    return down ? Math.max(0, secs - run) : secs + run;
  };
  GFX.timerText = function () {
    // (counting down, 0:04.2 shows 00:05, so 00:00 is when it runs out)
    const v = GFX.timerSecs(), s = GFX.lookup(ctx.tables.Global || [], "Timer down") ? Math.ceil(v - 0.001) : Math.floor(v);
    const h = Math.floor(s / 3600);
    return (h ? `${h}:${pad(Math.floor(s / 60) % 60)}` : pad(Math.floor(s / 60))) + `:${pad(s % 60)}`;
  };
  GFX.resolve = s => String(s == null ? "" : s).replace(/\{\{\s*([^{}]+?)\s*\}\}/g, (_, t) => token(t));
  const hasTokens = s => /\{\{[^{}]+\}\}/.test(String(s || ""));
  const ticking = s => /\{\{\s*(time|time24|date|clock|timer|countdown:[^}]*)\s*\}\}/i.test(String(s || ""));

  // What a layer shows: its field's value if set, else its own.
  GFX.content = function (layer, values) {
    const v = layer.field && values && values[layer.field] != null && values[layer.field] !== "" ? values[layer.field] : null;
    if (layer.type === "text") return v != null ? String(v) : layer.text || "";
    // (a picture or colour can come from the data too: {{Global!Left logo}})
    const own = v != null ? String(v) : (layer.type === "rect" || layer.type === "path" ? layer.fill : layer.src) || "";
    if (SPONSORS.test(own)) return "{{Sponsors}}";
    // (every sponsor in a row: the list is part of the value, so a new list redraws it)
    if (STRIP.test(own)) return "{{Sponsors all}}" + GFX.sponsors().map(x => "|" + (x.white ? "w:" : "c:") + x.logo).join("");
    const out = hasTokens(own) ? GFX.resolve(own).trim() : own;
    // A picture linked to Global with nothing there yet shows the design's own.
    return !out && layer.placeholder ? layer.placeholder : out;
  };

  // --- the sponsors: one after another, each for its own seconds ---------------
  // A picture layer whose file is {{Sponsors}} shows Global's sponsors in turn.
  const SPONSORS = /^\s*\{\{\s*sponsors\s*\}\}\s*$/i;
  const STRIP = /^\s*\{\{\s*sponsors all\s*\}\}\s*$/i;
  GFX.sponsors = function () {
    return (ctx.tables.Sponsors || []).slice(1).filter(r => r[0])
      .map(r => ({ logo: r[0], secs: Math.max(1, +r[1] || 10), epoch: +r[2] || 0, white: r[3] == null || r[3] === "1" }));
  };
  // {index, left (s), secs, list} of the sponsor on now.
  GFX.sponsorNow = function (list) {
    list = list || GFX.sponsors();
    if (!list.length) return { index: -1, left: 0, secs: 0, list };
    const total = list.reduce((n, s) => n + s.secs, 0);
    let t = ((GFX.now() / 1000 - list[0].epoch) % total + total) % total;
    for (let i = 0; i < list.length; i++) {
      if (t < list[i].secs) return { index: i, left: list[i].secs - t, secs: list[i].secs, list };
      t -= list[i].secs;
    }
    return { index: list.length - 1, left: 0, secs: list[list.length - 1].secs, list };
  };
  const rotators = new Set();
  // A timer that only runs while the page is showing (OBS hides a browser
  // source that isn't on screen), and runs straight away when it shows again.
  // Only for what goes by the clock (sponsors, cycling pictures, timers):
  // it catches up by itself.
  function whileShown(fn, ms) {
    let t = 0;
    const run = () => { clearInterval(t); t = document.hidden ? 0 : setInterval(fn, ms); };
    document.addEventListener("visibilitychange", () => { if (!document.hidden) fn(); run(); });
    run();
  }
  // --- white logo --- (the same in gfxengine runtime.js, hudbuilder runtime.js,
  // VAL scc2027.js and LoL overlay_sponsor.js: tests/test_whitelogo.py)
  // A sponsor logo drawn all white. Most logos are a shape on nothing, so
  // CSS's brightness(0) invert(1) is enough; but a badge (a logo on its own
  // solid circle or box, or a picture with a plain background) would turn into
  // a white blob. For those the background colour is keyed out and only what's
  // drawn on it turns white. paintWhite(img, src) does either.
  const whiteCache = new Map();   // src -> blob: url of the keyed-out logo, or "" for plain
  const WHITE_FILTER = "brightness(0) invert(1)";
  function whiteBadge(src) {
    if (whiteCache.has(src)) return whiteCache.get(src);
    const job = new Promise(done => {
      const im = new Image();
      im.crossOrigin = "anonymous";
      im.onload = () => { try { done(keyBadge(im)); } catch (e) { done(""); } };
      im.onerror = () => done("");
      im.src = src;
    }).then(u => { whiteCache.set(src, u); return u; });
    whiteCache.set(src, job);
    return job;
  }
  // The white, keyed-out picture of a badge logo (a blob: url), or "" if it isn't one.
  function keyBadge(im) {
    const W0 = im.naturalWidth || im.width, H0 = im.naturalHeight || im.height;
    if (!W0 || !H0) return "";
    // (looked at small: quick, and enough to tell)
    const k = Math.min(1, 200 / Math.max(W0, H0)), w = Math.max(1, Math.round(W0 * k)), hh = Math.max(1, Math.round(H0 * k));
    const c = document.createElement("canvas");
    c.width = w; c.height = hh;
    const cx = c.getContext("2d", { willReadFrequently: true });
    cx.drawImage(im, 0, 0, w, hh);
    const d = cx.getImageData(0, 0, w, hh).data;
    const on = i => d[i * 4 + 3] >= 128;
    let n = 0, x0 = w, y0 = hh, x1 = -1, y1 = -1;
    for (let y = 0; y < hh; y++) for (let x = 0; x < w; x++) if (on(y * w + x)) {
      n++; if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
    }
    if (n < 16) return "";
    // A badge fills most of its outline (a circle is 79% of its box; words are far less).
    if (n / ((x1 - x0 + 1) * (y1 - y0 + 1)) < 0.6) return "";
    // The colour all round its edge is its background.
    const bins = new Map(), edge = [];
    for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++) {
      const i = y * w + x;
      if (!on(i)) continue;
      if (x === 0 || y === 0 || x === w - 1 || y === hh - 1 || !on(i - 1) || !on(i + 1) || !on(i - w) || !on(i + w)) {
        const key = (d[i * 4] >> 4) << 8 | (d[i * 4 + 1] >> 4) << 4 | d[i * 4 + 2] >> 4;
        bins.set(key, (bins.get(key) || 0) + 1);
        edge.push(i);
      }
    }
    let best = -1, top = 0;
    for (const [key, v] of bins) if (v > top) { top = v; best = key; }
    if (!edge.length || top / edge.length < 0.5) return "";
    let r = 0, g = 0, b = 0, m = 0;
    for (const i of edge) {
      if (((d[i * 4] >> 4) << 8 | (d[i * 4 + 1] >> 4) << 4 | d[i * 4 + 2] >> 4) !== best) continue;
      r += d[i * 4]; g += d[i * 4 + 1]; b += d[i * 4 + 2]; m++;
    }
    r /= m; g /= m; b /= m;
    const dist = (j, q = d) => Math.sqrt((q[j] - r) ** 2 + (q[j + 1] - g) ** 2 + (q[j + 2] - b) ** 2);
    // Something has to be drawn on it (a plain shape stays a plain white shape).
    let inside = 0;
    for (let i = 0; i < w * hh; i++) if (on(i) && dist(i * 4) > 70) inside++;
    if (inside / n < 0.03) return "";
    // What's drawn on it: if its main colour is itself a big solid fill (a disc
    // with a crest on it), what's on that fill is cut out of the white, the way
    // a one-colour badge is drawn; otherwise everything on the background is white.
    const fb = new Map();
    for (let i = 0; i < w * hh; i++) if (on(i) && dist(i * 4) > 70) {
      const key = (d[i * 4] >> 4) << 8 | (d[i * 4 + 1] >> 4) << 4 | d[i * 4 + 2] >> 4;
      fb.set(key, (fb.get(key) || 0) + 1);
    }
    let fkey = -1, ftop = 0;
    for (const [key, v] of fb) if (v > ftop) { ftop = v; fkey = key; }
    let fr = 0, fg = 0, fbl = 0, fm = 0, solid = 0;
    const isF = i => on(i) && ((d[i * 4] >> 4) << 8 | (d[i * 4 + 1] >> 4) << 4 | d[i * 4 + 2] >> 4) === fkey;
    for (let y = 1; y < hh - 1; y++) for (let x = 1; x < w - 1; x++) {
      const i = y * w + x;
      if (!isF(i)) continue;
      fr += d[i * 4]; fg += d[i * 4 + 1]; fbl += d[i * 4 + 2]; fm++;
      if (isF(i - 1) && isF(i + 1) && isF(i - w) && isF(i + w) && isF(i - 2 * w) && isF(i + 2 * w) && isF(i - 2) && isF(i + 2)) solid++;
    }
    const cutOut = fm > 0 && solid / fm > 0.4 && (inside - ftop) / n > 0.02;
    if (fm) { fr /= fm; fg /= fm; fbl /= fm; }
    const distF = (j, q) => Math.sqrt((q[j] - fr) ** 2 + (q[j + 1] - fg) ** 2 + (q[j + 2] - fbl) ** 2);
    // The whole picture (up to 1024 px), white where it differs from the background.
    const k2 = Math.min(1, 1024 / Math.max(W0, H0));
    c.width = Math.max(1, Math.round(W0 * k2)); c.height = Math.max(1, Math.round(H0 * k2));
    cx.clearRect(0, 0, c.width, c.height);
    cx.drawImage(im, 0, 0, c.width, c.height);
    const full = cx.getImageData(0, 0, c.width, c.height), p = full.data;
    for (let j = 0; j < p.length; j += 4) {
      let a = p[j + 3] * Math.min(1, Math.max(0, (dist(j, p) - 35) / 70));
      if (cutOut) a *= 1 - Math.min(1, Math.max(0, (distF(j, p) - 45) / 60));
      p[j] = p[j + 1] = p[j + 2] = 255;
      p[j + 3] = a;
    }
    cx.putImageData(full, 0, 0);
    return URL.createObjectURL(dataBlob(c.toDataURL("image/png")));
  }
  function dataBlob(u) {
    const bin = atob(u.split(",")[1]), a = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) a[i] = bin.charCodeAt(i);
    return new Blob([a], { type: "image/png" });
  }
  // Show src on img, all white if white is set (a badge keyed out, else the filter).
  // (extra: a filter it has anyway, a drop shadow say)
  function paintWhite(img, src, white, extra) {
    const put = u => { img.src = u || src; img.style.filter = ((white && !u ? WHITE_FILTER + " " : "") + (extra || "")).trim(); };
    if (!white || !src) return put("");
    const known = whiteCache.get(src);
    if (typeof known === "string") return put(known);
    // (hidden until it's known which, so a badge never flashes up as a blob)
    img.style.visibility = "hidden";
    whiteBadge(src).then(u => { put(u); img.style.visibility = ""; });
  }
  // --- end white logo ---
  GFX.keyBadge = keyBadge;
  // A picture layer whose file is {{Sponsors all}}: every sponsor side by side,
  // centred, as tall as the box; each white like the design's unless the sponsor
  // is set to keep its colours (or the layer's "mono" is off).
  function sponsorStrip(layer, logos) {
    const box = el("div", "gfx-media gfx-strip", { gap: Math.round(layer.h * 0.7) + "px" });
    for (const item of logos) {
      const white = item.startsWith("w:") && layer.mono !== false, logo = item.slice(2);
      const img = el("img", "", { height: "100%", maxWidth: Math.round(layer.h * 3.2) + "px", objectFit: "contain" });
      paintWhite(img, url(encodeURI(logo)), white);
      box.appendChild(img);
    }
    return box;
  }
  function sponsorBox(layer, opts) {
    const box = el("div", "gfx-media gfx-rot");
    box._layer = layer;
    box._opts = opts;
    if (layer.timer) box.appendChild(el("div", "gfx-rot-bar"));
    rotators.add(box);
    turn(box, true);
    return box;
  }
  function turn(box, first) {
    const layer = box._layer, now = GFX.sponsorNow();
    const logo = now.index >= 0 ? now.list[now.index].logo : layer.placeholder || "";
    const key = now.index + "|" + logo;
    const bar = box.querySelector(".gfx-rot-bar");
    if (bar) bar.style.transform = `scaleX(${now.secs ? Math.max(0, now.left / now.secs) : 0})`;
    if (box._key === key) return;
    box._key = key;
    // (layer.mono: each sponsor white unless it's set to keep its colours)
    const white = layer.mono && now.index >= 0 && now.list[now.index].white;
    const img = el("img", "gfx-rot-img", { objectFit: fitOf(layer.fit) });
    img.draggable = false;
    if (logo) paintWhite(img, url(encodeURI(logo)), white);
    const old = [...box.querySelectorAll(".gfx-rot-img")];
    box.insertBefore(img, bar || null);
    if (first || box._opts.still || !old.length) { old.forEach(o => o.remove()); return; }
    if (layer.swap === "fade") {
      // The old one fades out, then the new one fades in.
      for (const o of old) o.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 500, easing: "ease", fill: "forwards" })
        .finished.then(() => o.remove(), () => o.remove());
      img.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 700, delay: 500, easing: "ease", fill: "backwards" });
      return;
    }
    // The old one lifts away, the new one rises into place.
    for (const o of old) o.animate([{ opacity: 1, transform: "none" }, { opacity: 0, transform: "translateY(-35%) scale(.92)", filter: "blur(4px)" }],
      { duration: 450, easing: EASE_OUT, fill: "forwards" }).finished.then(() => o.remove(), () => o.remove());
    img.animate([{ opacity: 0, transform: "translateY(35%) scale(.92)", filter: "blur(4px)" }, { opacity: 1, transform: "none", filter: "blur(0)" }],
      { duration: 650, delay: 200, easing: EASE, fill: "backwards" });
  }
  // A picture field holding several pictures ("cycle:5:ops/ash.png|ops/thermite.png",
  // the R6 HUD's operators each player played): they take turns, a crossfade
  // every few seconds, in step with the clock (so every copy shows the same one).
  function cycleBox(layer, value, opts) {
    const m = /^cycle:(\d+(?:\.\d+)?):(.*)$/.exec(value) || [];
    const box = el("div", "gfx-media gfx-rot");
    box._layer = layer;
    box._opts = opts;
    box._cycle = { secs: Math.max(1, Number(m[1]) || 5), list: String(m[2] || "").split("|").filter(Boolean) };
    box._turn = cycleTurn;
    rotators.add(box);
    cycleTurn(box, true);
    return box;
  }
  function cycleTurn(box, first) {
    const c = box._cycle, n = c.list.length;
    const i = n ? Math.floor(Date.now() / (c.secs * 1000)) % n : -1;
    if (box._key === i) return;
    box._key = i;
    const img = el("img", "gfx-rot-img", { objectFit: fitOf(box._layer.fit) });
    img.draggable = false;
    if (i >= 0) img.src = url(encodeURI(c.list[i]));
    const old = [...box.querySelectorAll(".gfx-rot-img")];
    box.appendChild(img);
    if (first || box._opts.still || !old.length) { old.forEach(o => o.remove()); return; }
    for (const o of old) o.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 600, easing: "ease", fill: "forwards" })
      .finished.then(() => o.remove(), () => o.remove());
    img.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 600, easing: "ease", fill: "backwards" });
  }
  function tickRotators() { for (const b of rotators) { if (!b.isConnected && b._seen) rotators.delete(b); else { if (b.isConnected) b._seen = true; (b._turn || turn)(b); } } }
  whileShown(tickRotators, 100);

  // --- building graphics -----------------------------------------------------------
  const live = new Set();   // text elements that change with time or data

  function el(tag, cls, style) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (style) Object.assign(e.style, style);
    return e;
  }

  function buildContent(layer, value, opts) {
    const t = layer.type;
    const accent = layer.accent !== false ? GFX.accent() : "";
    if (accent && t !== "image" && t !== "video" && t !== "web") {
      layer = accentLayer(layer, accent);
      if ((t === "rect" || t === "path") && hexRgb(value)) value = GFX.accentHex(value, accent);
    }
    if (accent && accentPic(layer, value)) { const img = accentImage(layer, value, accent); if (img) return img; }
    if (t === "image" && value === "{{Sponsors}}") return sponsorBox(layer, opts);
    if (t === "image" && value.startsWith("cycle:")) return cycleBox(layer, value, opts);
    if (t === "image" && value.startsWith("{{Sponsors all}}")) return sponsorStrip(layer, value.split("|").slice(1));
    if (t === "video" && layer.tint) return tintedVideo(layer, value, opts);
    if (t === "bracket") return bracketBox(layer);
    if (t === "gameflow") return gameflowBox(layer, opts);
    if (t === "image" && layer.recolor && value) {
      // A one-colour shape in another colour (from Global): the picture as a mask.
      const m = el("div", "gfx-media gfx-recolor");
      const src = `url("${url(encodeURI(value))}")`, size = { fill: "100% 100%", cover: "cover" }[layer.fit] || "contain";
      Object.assign(m.style, { webkitMaskImage: src, maskImage: src, webkitMaskSize: size, maskSize: size,
        webkitMaskRepeat: "no-repeat", maskRepeat: "no-repeat", webkitMaskPosition: "center", maskPosition: "center" });
      return m;
    }
    if (t === "image" && layer.topThird && value) {
      // Only the top third of the picture (a headshot's face), across the box.
      return el("div", "gfx-media", { backgroundImage: `url("${url(encodeURI(value))}")`, backgroundSize: "auto 300%",
        backgroundPosition: "center top", backgroundRepeat: "no-repeat" });
    }
    // A page of a game HUD (its agent select, its overlay...), live.
    if (t === "web") {
      if (!value) return opts.showHidden ? el("div", "gfx-media", { background: "repeating-linear-gradient(45deg,#2b2f36 0 12px,#22252b 12px 24px)", outline: "2px dashed #5b6270", outlineOffset: "-2px" }) : el("div");
      if (opts.still) {
        // A thumbnail: a still card, not the live page. Each live HUD page
        // runs its own scripts and asks its HUD for the match several times
        // a second, so a page per thumbnail (in Control and the Composer,
        // on every PC that has them open) slowed the whole engine down.
        const card = el("div", "gfx-media", { background: "linear-gradient(135deg,#1f2733,#10141b)", outline: "6px solid #3a4556",
          outlineOffset: "-6px", display: "flex", alignItems: "center", justifyContent: "center", flexDirection: "column",
          gap: "24px", color: "#c9d3e0", fontFamily: "Inter, sans-serif", textAlign: "center", overflow: "hidden" });
        const label = el("div", "", { fontSize: "150px", fontWeight: "700", letterSpacing: "4px" });
        label.textContent = "LIVE PAGE";
        const name = el("div", "", { fontSize: "90px", opacity: "0.75", padding: "0 80px" });
        name.textContent = layer.name || "";
        card.append(label, name);
        return card;
      }
      const f = el("iframe", "gfx-media", { border: "0", background: "transparent", pointerEvents: "none" });
      f.setAttribute("allowtransparency", "true");
      f.setAttribute("scrolling", "no");
      f.src = url(value);
      return f;
    }
    if (t === "image" && layer.tint && value) return tintedImage(layer, value);
    if (t === "image") {
      if (!value) return el("div");
      const img = el("img", "gfx-media", { objectFit: fitOf(layer.fit), objectPosition: POSITIONS[layer.position] || "" });
      img.draggable = false;
      const done = smoothed.get(smoothKey(value, layer));
      img.src = done || url(encodeURI(value));
      if (!done && layer.fit !== "fill" && !/\.(gif|svg)(\?|$)/i.test(value)) img.addEventListener("load", () => smooth(img, layer, value), { once: true });
      return img;
    }
    if (t === "video") {
      if (!value) return el("div");
      const v = el("video", "gfx-media", { objectFit: fitOf(layer.fit) });
      v.src = url(encodeURI(value));
      v.muted = opts.muted || !layer.audio;
      v.loop = layer.loop !== false;
      v.playsInline = true;
      v.preload = "auto";
      if (opts.still) v.addEventListener("loadeddata", () => { try { v.currentTime = Math.min(1, (v.duration || 2) / 2); } catch (e) { /* not seekable */ } }, { once: true });
      else { v.autoplay = true; v.play().catch(() => { v.muted = true; v.play().catch(() => {}); }); }
      return v;
    }
    return buildOther(layer, value, opts);
  }

  // A video in one colour (the background loop): the video in grey, the colour
  // multiplied over it; the layer's blend (screen) lets the board show through
  // its dark parts. Colour, brightness and speed can come from Global.
  function tintedVideo(layer, value, opts) {
    const box = el("div", "gfx-media gfx-tint");
    if (!value) return box;
    const speed = Math.max(0.1, Math.min(4, +GFX.resolve(layer.speed ?? 1) || 1));
    // (playing: the copy the engine made in this colour, when it's there - see colouredLoop)
    const made = opts.still ? null : colouredLoop(layer, value);
    if (made) {
      const v = el("video", "gfx-media", { objectFit: "cover" });
      v.src = url(made);
      v.muted = true; v.loop = true; v.playsInline = true; v.preload = "auto"; v.autoplay = true;
      v.addEventListener("loadedmetadata", () => { v.playbackRate = speed; });
      v.addEventListener("error", () => { coloured.set(loopKey(layer, value), ""); });
      v.play().catch(() => {});
      box.appendChild(v);
      return box;
    }
    const v = el("video", "gfx-media", { objectFit: "cover",
      filter: `grayscale(1) brightness(${+GFX.resolve(layer.brightness ?? 1.6) || 1.6})` });
    v.src = url(encodeURI(value));
    v.muted = true; v.loop = true; v.playsInline = true; v.preload = "auto";
    v.addEventListener("loadedmetadata", () => { v.playbackRate = speed; });
    // (the copy comes while it's on air: swapped in at the same point, once it can play there)
    if (!opts.still) waitLoop(loopKey(layer, value), made => {
      if (!box.isConnected || v.parentNode !== box) return;
      const c = el("video", "gfx-media", { objectFit: "cover" });
      c.muted = true; c.loop = true; c.playsInline = true; c.preload = "auto";
      c.src = url(made);
      c.addEventListener("loadedmetadata", () => { c.playbackRate = speed; c.currentTime = (v.currentTime + 0.25) % (c.duration || 1); }, { once: true });
      c.addEventListener("seeked", () => {
        if (!box.isConnected || v.parentNode !== box) return;
        c.play().then(() => { box.replaceChildren(c); v.removeAttribute("src"); v.load(); }).catch(() => {});
      }, { once: true });
    });
    if (opts.still) v.addEventListener("loadeddata", () => { try { v.currentTime = 2; } catch (e) { /* */ } }, { once: true });
    else { v.autoplay = true; v.play().catch(() => {}); }
    // (the colour only once there's a picture to colour: on its own it would fill the box)
    const tint = el("div", "gfx-media", { background: GFX.resolve(layer.tint) || "#ffffff", mixBlendMode: "multiply", visibility: "hidden" });
    v.addEventListener("loadeddata", () => { tint.style.visibility = ""; });
    v.addEventListener("error", () => { v.remove(); tint.remove(); });
    box.append(v, tint);
    return box;
  }

  // Coloured live, the loop costs the output a CSS filter and a blend over a
  // 1080p video every frame: a board with it drew at under 20 frames a second
  // and a stinger over it dropped most of its frames. The engine makes a copy
  // in the colour once (/api/coloured-loop); until it's there (or with no
  // engine: exported graphics) the loop is coloured live.
  const coloured = new Map();   // key -> address of the copy | "" (none) | a promise (asked)
  const loopKey = (layer, value) => [value, (GFX.resolve(layer.tint) || "#ffffff").trim().toLowerCase(),
    +GFX.resolve(layer.brightness ?? 1.6) || 1.6].join("|");
  function colouredLoop(layer, value) {
    if (!value || /\{\{/.test(value) || /^(https?:|data:|blob:)/.test(value) || window.GFX_EXPORT) return null;
    const key = loopKey(layer, value), have = coloured.get(key);
    if (typeof have === "string") return have || null;
    if (!have) askLoop(key, 0);
    return null;
  }
  // fn(address) once the copy for key is there (not at all if there won't be one).
  function waitLoop(key, fn, tries = 0) {
    const have = coloured.get(key);
    if (typeof have === "string") { if (have) fn(have); return; }
    if (have && tries < 200) setTimeout(() => waitLoop(key, fn, tries + 1), 1000);
  }
  function askLoop(key, tries) {
    const [src, color, brightness] = key.split("|");
    const q = new URLSearchParams({ src, color, brightness });
    coloured.set(key, fetch(url("api/coloured-loop?" + q)).then(r => r.json()).then(j => {
      if (j.url) coloured.set(key, j.url);
      else if (j.pending && tries < 60) setTimeout(() => askLoop(key, tries + 1), 3000);
      else coloured.set(key, "");
    }).catch(() => coloured.set(key, "")));
  }

  // A picture in another colour (the backdrop under the background loop, in
  // the loop's colour): each pixel keeps its light and dark and its alpha, and
  // takes the colour's hue (a grey colour makes it grey). Done once per
  // picture and colour, then kept.
  const tinted = new Map();   // "address|#colour" -> blob address (or a promise of it)
  const lastTint = new Map(); // address -> its last one made (shown while a new colour is made)
  function hexRgb(c) {
    const m = /^#?([0-9a-f]{6})$/i.exec(String(c || "").trim());
    if (!m) return null;
    const n = parseInt(m[1], 16);
    return [n >> 16 & 255, n >> 8 & 255, n & 255];
  }
  function rgbHsl(r, g, b) {
    r /= 255; g /= 255; b /= 255;
    const mx = Math.max(r, g, b), mn = Math.min(r, g, b), l = (mx + mn) / 2, d = mx - mn;
    if (!d) return [0, 0, l];
    const s = d / (1 - Math.abs(2 * l - 1));
    const h = mx === r ? ((g - b) / d + 6) % 6 : mx === g ? (b - r) / d + 2 : (r - g) / d + 4;
    return [h * 60, s, l];
  }
  function hslRgb(h, s, l) {
    const c = (1 - Math.abs(2 * l - 1)) * s, x = c * (1 - Math.abs((h / 60) % 2 - 1)), m = l - c / 2;
    const [r, g, b] = h < 60 ? [c, x, 0] : h < 120 ? [x, c, 0] : h < 180 ? [0, c, x] : h < 240 ? [0, x, c] : h < 300 ? [x, 0, c] : [c, 0, x];
    return [(r + m) * 255, (g + m) * 255, (b + m) * 255];
  }
  GFX.tintPixels = function (px, colour) {
    const rgb = hexRgb(colour);
    if (!rgb) return px;
    const [th, ts] = rgbHsl(...rgb);
    // (a strong colour keeps the picture's own richness; a greyish one greys it)
    const k = Math.min(1, ts * 2);
    for (let i = 0; i < px.length; i += 4) {
      if (!px[i + 3]) continue;
      const [, s, l] = rgbHsl(px[i], px[i + 1], px[i + 2]);
      const out = hslRgb(th, Math.max(s, ts) * k, l);
      px[i] = out[0]; px[i + 1] = out[1]; px[i + 2] = out[2];
    }
    return px;
  };
  function tintSrc(value, colour) {
    const key = value + "|" + colour;
    if (tinted.has(key)) return tinted.get(key);
    const p = new Promise(done => {
      const img = new Image();
      img.onload = () => {
        try {
          const c = document.createElement("canvas");
          c.width = img.naturalWidth; c.height = img.naturalHeight;
          const ctx = c.getContext("2d");
          ctx.drawImage(img, 0, 0);
          const data = ctx.getImageData(0, 0, c.width, c.height);
          GFX.tintPixels(data.data, colour);
          ctx.putImageData(data, 0, 0);
          c.toBlob(b => {
            const u = b ? URL.createObjectURL(b) : url(encodeURI(value));
            if (tinted.size > 60) { for (const [k2, old] of tinted) if (typeof old === "string" && old.startsWith("blob:")) URL.revokeObjectURL(old); tinted.clear(); lastTint.clear(); }
            tinted.set(key, u);
            lastTint.set(value, u);
            done(u);
          }, "image/png");
        } catch (e) { done(url(encodeURI(value))); }   // (can't be read: as it is)
      };
      img.onerror = () => done(url(encodeURI(value)));
      img.src = url(encodeURI(value));
    });
    tinted.set(key, p);
    return p;
  }
  // --- the graphics' primary and secondary colours (Global's) ---------------
  // The gold highlights the SCC graphics were made with (bars, underlines,
  // dividers, frames) are drawn in the primary colour instead, and their dark
  // green panels and boxes (behind the text, the ticker, the sponsor box...)
  // in the secondary: each pixel or colour that's the design's gold (or dark
  // green; a lighter or darker one too) takes the colour's hue, with its light
  // and dark kept in step; everything else stays as it is. The same sums as
  // globalcfg.accent_colour. A layer with accent: false keeps the design's.
  const ACCENT_GOLD = "#ffc52a", GOLD_HSL = rgbHsl(255, 197, 42);
  const PANEL_GREEN = "#000b05", PANEL_HSL = rgbHsl(0, 11, 5);
  // -> "primary,secondary" (each "" when it's the design's), or "" for neither
  GFX.accent = function () {
    const g = k => String(GFX.lookup((ctx.tables && ctx.tables.Global) || [], k) || "").trim().toLowerCase();
    const p = g("Primary colour"), s = g("Secondary colour");
    const a = hexRgb(p) && p !== ACCENT_GOLD ? p : "", b = hexRgb(s) && s !== PANEL_GREEN ? s : "";
    return a || b ? a + "," + b : "";
  };
  const fade = (v, full, zero) => full === zero ? (v <= full ? 1 : 0) : Math.max(0, Math.min(1, (v - zero) / (full - zero)));
  function goldWeight(h, s, l) {
    const dh = Math.abs(h - 44);
    const wh = dh <= 9 ? 1 : Math.max(0, 1 - (dh - 9) / 8);
    const ws = s >= 0.6 ? 1 : Math.max(0, (s - 0.4) / 0.2);
    const wl = l >= 0.2 && l <= 0.85 ? 1 : Math.max(0, l < 0.2 ? 1 - (0.2 - l) / 0.1 : 1 - (l - 0.85) / 0.1);
    return wh * ws * wl;
  }
  function panelWeight(h, s, l, r, g, b) {
    if (g - r < 3 || g < b) return 0;   // (a black or grey isn't green)
    const dh = Math.abs(h - 152);
    return (dh <= 30 ? 1 : Math.max(0, 1 - (dh - 30) / 15)) * fade(s, 0.35, 0.2) * fade(l, 0.2, 0.28);
  }
  function oneMaker(colour, ref, weight) {
    const rgb = hexRgb(colour);
    if (!rgb) return null;
    const [th, ts, tl] = rgbHsl(...rgb), [, gs, gl] = ref;
    return (r, g, b) => {
      const [h, s0, l] = rgbHsl(r, g, b), s = Math.min(1, s0), w = weight(h, s, l, r, g, b);
      if (!w) return null;
      const nl = l <= gl ? l * tl / gl : tl + (l - gl) * (1 - tl) / (1 - gl);
      const out = hslRgb(th, ts * Math.min(1, s / gs), nl);
      return [r * (1 - w) + out[0] * w, g * (1 - w) + out[1] * w, b * (1 - w) + out[2] * w];
    };
  }
  const makers = new Map();
  function accentMaker(spec) {
    if (makers.has(spec)) return makers.get(spec);
    // (a lone colour is the primary)
    const [p, sc] = String(spec || "").split(",");
    const fs = [hexRgb(p) && oneMaker(p, GOLD_HSL, goldWeight), hexRgb(sc || "") && oneMaker(sc, PANEL_HSL, panelWeight)].filter(Boolean);
    // -> the new [r, g, b], or null for a colour that's neither
    const f = fs.length ? (r, g, b) => { for (const one of fs) { const out = one(r, g, b); if (out) return out; } return null; } : null;
    makers.set(spec, f);
    return f;
  }
  // A colour ("#rrggbb", else as it is) with its gold the primary colour's.
  GFX.accentHex = function (c, accent) {
    accent = accent === undefined ? GFX.accent() : accent;
    const rgb = accent && hexRgb(c), f = rgb && accentMaker(accent);
    const out = f && f(...rgb);
    return out ? "#" + out.map(v => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, "0")).join("") : c;
  };
  // A picture's pixels (RGBA): returns how many changed.
  GFX.accentPixels = function (px, accent) {
    const f = accentMaker(accent);
    let n = 0;
    if (!f) return 0;
    const seen = new Map();   // (most of a picture is a few colours)
    for (let i = 0; i < px.length; i += 4) {
      if (!px[i + 3]) continue;
      const key = (px[i] << 16) | (px[i + 1] << 8) | px[i + 2];
      let out = seen.get(key);
      if (out === undefined) { out = f(px[i], px[i + 1], px[i + 2]); if (seen.size < 50000) seen.set(key, out); }
      if (!out) continue;
      px[i] = out[0]; px[i + 1] = out[1]; px[i + 2] = out[2];
      n++;
    }
    return n;
  };
  // A layer that follows it: a picture of the design's own, showing (not one
  // from the data: a logo, a headshot, or a placeholder for one). A picture
  // named as a logo ("Logo", its field "Caster 2 logo"; not "Logo box" or
  // "logo-holder") is a placeholder too: it keeps its own colours, like the
  // logo that will replace it. Ticking "Follows the graphics colours" on one
  // (accent: true) recolours it anyway.
  const LOGO_NAME = /logo/i, NOT_LOGO = /box|holder|plate|frame|back|bg|border|bar|panel|line|shape|rect|container/i;
  GFX.logoLayer = layer => layer.type === "image"
    && [layer.name, layer.field].some(n => LOGO_NAME.test(n || "") && !NOT_LOGO.test(n || ""));
  GFX.followsAccent = layer => layer.accent === true || (layer.accent !== false && !GFX.logoLayer(layer));
  const accentPic = (layer, value) => layer.type === "image" && GFX.followsAccent(layer) && !layer.tint && !layer.recolor
    && !!value && value === layer.src && !hasTokens(value);
  // The layer's own colours in it (a copy; the layer itself isn't changed).
  const ACCENT_KEYS = ["color", "fill", "fill2", "stroke", "divider", "gold", "line", "champ", "dark"];
  function accentLayer(layer, accent) {
    const out = Object.assign({}, layer);
    for (const k of ACCENT_KEYS) if (typeof out[k] === "string" && hexRgb(out[k])) out[k] = GFX.accentHex(out[k], accent);
    return out;
  }
  const accented = new Map();   // "address|#colour" -> blob address, the address itself (no gold), or a promise
  const lastAccent = new Map(); // address -> its last one made
  function accentSrc(value, colour) {
    const key = value + "|" + colour;
    if (accented.has(key)) return accented.get(key);
    const plain = url(encodeURI(value));
    const p = new Promise(done => {
      const img = new Image();
      img.onload = () => {
        try {
          const c = document.createElement("canvas");
          c.width = img.naturalWidth; c.height = img.naturalHeight;
          const cx = c.getContext("2d", { willReadFrequently: true });
          cx.drawImage(img, 0, 0);
          const data = cx.getImageData(0, 0, c.width, c.height);
          if (!GFX.accentPixels(data.data, colour)) { accented.set(key, plain); return done(plain); }
          cx.putImageData(data, 0, 0);
          c.toBlob(b => {
            const u = b ? URL.createObjectURL(b) : plain;
            if (accented.size > 400) { for (const [, old] of accented) if (typeof old === "string" && old.startsWith("blob:")) URL.revokeObjectURL(old); accented.clear(); lastAccent.clear(); }
            accented.set(key, u);
            lastAccent.set(value, u);
            done(u);
          }, "image/png");
        } catch (e) { accented.set(key, plain); done(plain); }   // (can't be read: as it is)
      };
      img.onerror = () => { accented.set(key, plain); done(plain); };
      img.src = plain;
    });
    accented.set(key, p);
    return p;
  }
  function accentImage(layer, value, accent) {
    const ready = accentSrc(value, accent), plain = url(encodeURI(value));
    // (no gold in it: the usual picture, smoothed when it's drawn smaller)
    if (ready === plain) return null;
    const img = el("img", "gfx-media", { objectFit: fitOf(layer.fit), objectPosition: POSITIONS[layer.position] || "" });
    img.draggable = false;
    if (typeof ready === "string") img.src = ready;
    else {
      // (until it's in its colour: the colour it had, else as designed)
      img.src = lastAccent.get(value) || plain;
      ready.then(u => { img.src = u; });
    }
    return img;
  }

  function tintedImage(layer, value) {
    const colour = GFX.resolve(layer.tint);
    const img = el("img", "gfx-media", { objectFit: fitOf(layer.fit), objectPosition: POSITIONS[layer.position] || "" });
    img.draggable = false;
    if (!hexRgb(colour)) { img.src = url(encodeURI(value)); return img; }
    const ready = tintSrc(value, colour);
    if (typeof ready === "string") img.src = ready;
    else {
      // (until it's in its colour: the colour it had, or hidden; never a frame in the design's own)
      const before = lastTint.get(value);
      if (before && before.startsWith("blob:")) img.src = before; else img.style.visibility = "hidden";
      ready.then(u => { img.src = u; img.style.visibility = ""; });
    }
    return img;
  }

  // --- the knockout bracket: drawn from the "Tournament" data, for 8 or 16
  // teams ({{Tournament!Top teams}}), in the layer's box. The first round's
  // slots are gold, the later ones dark, the champion's outlined; a slot shows
  // the team's logo, name and score, and the team that lost is dimmed.
  const brackets = new Set();
  function bracketBox(layer) {
    const box = el("div", "gfx-media gfx-bracket");
    box._layer = layer;
    brackets.add(box);
    drawBracket(box);
    return box;
  }
  function redrawBrackets() {
    for (const b of brackets) { if (!b.isConnected && b._seen) brackets.delete(b); else { if (b.isConnected) b._seen = true; drawBracket(b); } }
  }
  function drawBracket(box) {
    const layer = box._layer;
    const rows = (ctx.tables.Tournament || []).filter(r => /^Top /.test(r[0] || ""));
    // ("Top size": the bracket's 8 or 16; older tables only had "Top teams")
    const size = +(GFX.lookup(rows, "Top size") || GFX.lookup(rows, "Top teams")) === 16 ? 16 : 8;
    const key = JSON.stringify([rows, layer.w, layer.h, layer.font, layer.color, layer.gold, layer.line]);
    if (box._key === key) return;
    box._key = key;
    box.textContent = "";
    const get = k => GFX.lookup(rows, k);
    const Wd = layer.w, Ht = layer.h, rounds = Math.log2(size);
    const gold = layer.gold || "#b28a1d", dark = layer.dark || "#000b05", line = layer.line || gold;
    const [family, weight] = GFX.fontFor(layer);
    const svgNS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("width", Wd); svg.setAttribute("height", Ht);
    Object.assign(svg.style, { position: "absolute", left: 0, top: 0, overflow: "visible" });
    box.appendChild(svg);
    let sh = 0, g = 0;
    const path = d => { const p = document.createElementNS(svgNS, "path"); p.setAttribute("d", d); p.setAttribute("fill", "none");
      p.setAttribute("stroke", line); p.setAttribute("stroke-width", Math.max(2, sh / 18)); svg.appendChild(p); };
    function slot(x, y, w, hgt, team, score, fill, lost, big) {
      const s = el("div", "gfx-bk-slot", { left: x + "px", top: y + "px", width: w + "px", height: hgt + "px", background: fill,
        opacity: lost ? 0.5 : 1, fontFamily: family, fontWeight: weight, color: layer.color || "#ffffff" });
      // (Short names: the team list's short name, when it has one)
      const name = (get("Top short names") === "on" && get(team + " short")) || get(team), logo = get(team + " logo");
      const sq = big ? 0 : hgt * 0.67;
      if (logo) {
        const img = el("img", "gfx-bk-logo", { width: hgt * 0.8 + "px", height: hgt * 0.8 + "px", left: hgt * 0.12 + "px", top: hgt * 0.1 + "px" });
        img.src = url(encodeURI(logo));
        s.appendChild(img);
      }
      const left = logo ? hgt * 1.05 : hgt * 0.25;
      const nameBox = el("div", "gfx-bk-name", { left: left + "px", right: sq + hgt * 0.2 + "px", fontSize: hgt * (big ? 0.42 : 0.6) + "px",
        justifyContent: big ? "center" : "flex-start" });
      nameBox.textContent = name;
      s.appendChild(nameBox);
      if (!big) {
        const sc = el("div", "gfx-bk-score", { width: sq + "px", fontSize: hgt * 0.6 + "px" });
        sc.textContent = get(score);
        s.appendChild(sc);
      }
      box.appendChild(s);
      // (too long: narrower)
      requestAnimationFrame(() => { const k = nameBox.clientWidth / (nameBox.scrollWidth || 1); if (k < 1) nameBox.style.fontSize = parseFloat(nameBox.style.fontSize) * Math.max(0.5, k) + "px"; });
    }
    // A match: two slots, the team that lost dimmed.
    const match = (key, x, cy, w, fill, unneeded) => {
      const winner = get(`Top ${key} winner`);
      for (let t = 0; t < 2; t++) {
        const team = `Top ${key} team ${t + 1}`;
        const lost = unneeded || (!!winner && !!get(team) && get(team) !== winner);
        slot(x, t ? cy + g / 2 : cy - g / 2 - sh, w, sh, team, team + " score", fill, lost);
      }
    };
    // (a line from a match on to a slot of a later one)
    const into = (x, w, gap, cy, tx, ncy, side) => {
      const ty = side ? ncy + g / 2 + sh / 2 : ncy - g / 2 - sh / 2;
      const x1 = x + w + 4, x2 = tx - 4, xm = x2 - gap / 2 + 4;
      path(`M${x1} ${cy}H${xm}V${ty}H${x2}`);
    };

    // Which matches are on the graphic. A match with nobody against one of
    // its teams (a bye: 12 teams in the 16 bracket) is left out, and its team
    // waits in the next round's slot; a match with nobody either side, and a
    // round with no match left, aren't there at all. Each match's place: the
    // middle of the two it comes from, a waiting team taking half a match's
    // room, so the rest close up.
    const kinds = {};
    for (const r of rows) { const m = /^Top (\S+ M\d+) kind$/.exec(r[0]); if (m) kinds[m[1]] = r[1]; }
    const played = !Object.keys(kinds).length || Object.values(kinds).includes("match");
    const kindOf = key => played && (kinds[key] === "bye" || kinds[key] === "none") ? kinds[key] : "match";
    function tree(keyOf, sidesOf, alloc, byeRoom) {
      // -> null (nobody), {cy} (a team waiting in a slot) or {key, cy} (a match on the graphic)
      const drawn = [];
      function place(...at) {
        const key = keyOf(...at), kind = kindOf(key);
        if (kind === "none") return null;
        const sides = sidesOf(...at);
        if (kind === "bye" && sides.every(s => s.leaf)) return alloc(byeRoom);   // (the one team, in the next round's slot)
        const kids = sides.map(s => s.leaf ? alloc(s.weight) : place(...s.at));
        if (kind === "bye") {
          const real = kids.filter(k => k && k.cy !== undefined);
          if (real.length < 2) return real[0] || alloc(0.5);
        }
        const fixed = kids.map(k => k || alloc(0.5));
        const ys = fixed.map(k => k.cy).filter(y => y !== undefined);
        const cy = ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : alloc(1).cy;
        const node = { key, at, cy, kids: fixed };
        drawn.push(node);
        return node;
      }
      return { place, drawn };
    }
    const counter = () => { const c = { u: 0 }; c.alloc = w => { if (!w) return { cy: undefined }; const cy = c.u + w / 2; c.u += w; return { cy }; }; return c; };
    const upKey = (r, m) => `R${r + 1} M${m + 1}`;
    const upSides = (r, m) => r === 0 ? [{ leaf: true, weight: 0.5 }, { leaf: true, weight: 0.5 }] : [{ at: [r - 1, 2 * m] }, { at: [r - 1, 2 * m + 1] }];
    const uc = counter(), up = tree(upKey, upSides, uc.alloc, 0.5);
    const upRoot = up.place(rounds - 1, 0);

    if (get("Top format") === "double") return drawDouble();
    // Single elimination: the rounds in columns, then the champion.
    const cols = [...new Set(up.drawn.map(n => n.at[0]))].sort((a, b) => a - b);
    const colOf = r => cols.indexOf(r), ncol = Math.max(1, cols.length);
    const [swk, cwk] = { 1: [0.4, 0.35], 2: [0.25, 0.3], 3: [0.196, 0.278] }[ncol] || [0.17, 0.25];
    const sw = Wd * swk, cw = Wd * cwk;
    const gap = (Wd - ncol * sw - cw) / ncol;
    const unit = Ht / Math.max(uc.u, 1);
    sh = Math.min(Ht * 0.08, unit * 0.34); g = sh / 6;
    const X = r => colOf(r) * (sw + gap);
    for (const n of up.drawn) {
      const x = X(n.at[0]);
      match(n.key, x, n.cy * unit, sw, colOf(n.at[0]) === 0 ? gold : dark);
      n.kids.forEach((k, s) => { if (k.key) into(X(k.at[0]), sw, gap, k.cy * unit, x, n.cy * unit, s); });
    }
    // The champion.
    const cx = ncol * (sw + gap), ch = sh * 2.4, cy = (upRoot && upRoot.cy !== undefined ? upRoot.cy : 0.5) * unit;
    if (upRoot && upRoot.key) path(`M${X(upRoot.at[0]) + sw + 4} ${cy}H${cx - 4}`);   // (on to the champion)
    const frame = el("div", "gfx-bk-champ", { left: cx + "px", top: cy - ch / 2 + "px", width: cw + "px", height: ch + "px",
      borderColor: layer.champ || "#ffc52a", borderWidth: Math.max(2, sh / 14) + "px" });
    box.appendChild(frame);
    const pad = ch * 0.1;
    slot(cx + pad, cy - ch / 2 + pad, cw - 2 * pad, ch - 2 * pad, "Top champion", "", dark, false, true);

    // Double elimination: the upper bracket on top, the lower bracket under
    // it (its rounds in columns, the upper rounds lined up with the lower
    // rounds they drop teams into), then the grand final, its reset and the
    // champion. The same slots, lines and champion frame as the single one.
    function drawDouble() {
      const k = rounds, L = 2 * k - 2, reset = get("Top reset") !== "off";
      // The lower bracket: its first round is the upper first round's losers;
      // then each odd round, its winners against the upper bracket's losers
      // dropping in (they wait in their slot, no line); then it halves.
      const lc = counter();
      const lowKey = (r, m) => `L${r + 1} M${m + 1}`;
      const lowSides = (r, m) => r === 0 ? [{ leaf: true, weight: 0.5 }, { leaf: true, weight: 0.5 }]
        : r % 2 ? [{ at: [r - 1, m] }, { leaf: true, weight: 0 }] : [{ at: [r - 1, 2 * m] }, { at: [r - 1, 2 * m + 1] }];
      // (a first round bye's team plays the dropping team next: a whole match's room)
      const low = tree(lowKey, lowSides, lc.alloc, 1);
      const lowRoot = low.place(L - 1, 0);
      // The columns: upper round r with the lower round it drops into; a column with nothing in it goes.
      const upCol = r => r === 0 ? 0 : 2 * r - 1;
      const used = [...new Set([...up.drawn.map(n => upCol(n.at[0])), ...low.drawn.map(n => n.at[0])])].sort((a, b) => a - b);
      const nb = used.length, ncols = nb + 1 + (reset ? 1 : 0);
      const sw = Wd / (ncols * 1.22 + 1.15), gap = sw * 0.22, cw = sw * 1.15;
      const lh = Math.max(14, Ht * 0.045), sepH = Ht * 0.03;
      const unit = (Ht - 2 * lh - sepH) / Math.max(uc.u + lc.u, 1);
      sh = Math.min(Ht * 0.08, unit * (size === 16 ? 0.36 : 0.42)); g = sh / 6;
      const uTop = lh, lTop = lh + unit * uc.u + sepH + lh;
      const colX = c => c * (sw + gap);
      const ux = r => colX(used.indexOf(upCol(r))), lx = r => colX(used.indexOf(r));
      const label = (text, x, y, w, align) => {
        const t = el("div", "gfx-bk-label", { left: x + "px", top: y + "px", width: w + "px", height: lh + "px", fontSize: lh * 0.8 + "px",
          fontFamily: family, fontWeight: weight, color: line, justifyContent: align || "flex-start" });
        t.textContent = text;
        box.appendChild(t);
      };
      label("Upper bracket", 0, 0, Wd * 0.5);
      label("Lower bracket", 0, lTop - lh, Wd * 0.5);
      const uy = n => uTop + n.cy * unit, ly = n => lTop + n.cy * unit;
      // The upper bracket.
      for (const n of up.drawn) {
        match(n.key, ux(n.at[0]), uy(n), sw, upCol(n.at[0]) === used[0] ? gold : dark);
        n.kids.forEach((kid, s) => { if (kid.key) into(ux(kid.at[0]), sw, gap, uy(kid), ux(n.at[0]), uy(n), s); });
      }
      // The lower bracket.
      for (const n of low.drawn) {
        match(n.key, lx(n.at[0]), ly(n), sw, dark);
        n.kids.forEach((kid, s) => { if (kid.key) into(lx(kid.at[0]), sw, gap, ly(kid), lx(n.at[0]), ly(n), s); });
      }
      // The grand final (the upper bracket's winner against the lower's), its reset, the champion.
      const gx = colX(nb);
      const ucy = upRoot && upRoot.cy !== undefined ? uy(upRoot) : uTop;
      const lcy = lowRoot && lowRoot.cy !== undefined ? ly(lowRoot) : ucy;
      const gy = (ucy + lcy) / 2;
      if (upRoot && upRoot.key) into(ux(upRoot.at[0]), sw, gap, ucy, gx, gy, 0);
      if (lowRoot && lowRoot.key) into(lx(lowRoot.at[0]), sw, gap, lcy, gx, gy, 1);
      label("Grand final", gx, gy - g / 2 - sh - lh * 1.15, sw, "center");
      match("GF", gx, gy, sw, dark);
      let last = gx;
      if (reset) {
        const rx = colX(nb + 1);
        label("Reset", rx, gy - g / 2 - sh - lh * 1.15, sw, "center");
        path(`M${gx + sw + 4} ${gy}H${rx - 4}`);
        // (dimmed when the upper bracket's team won the grand final: no reset)
        const gfw = get("Top GF winner");
        match("GF2", rx, gy, sw, dark, !!gfw && gfw === get("Top GF team 1"));
        last = rx;
      }
      const cx = colX(ncols), ch = sh * 2.4;
      path(`M${last + sw + 4} ${gy}H${cx - 4}`);
      const frame = el("div", "gfx-bk-champ", { left: cx + "px", top: gy - ch / 2 + "px", width: cw + "px", height: ch + "px",
        borderColor: layer.champ || "#ffc52a", borderWidth: Math.max(2, sh / 14) + "px" });
      box.appendChild(frame);
      const pad = ch * 0.1;
      slot(cx + pad, gy - ch / 2 + pad, cw - 2 * pad, ch - 2 * pad, "Top champion", "", dark, false, true);
    }
  }

  // --- Game flow (Call of Duty Hardpoint / Hijack, from the CoD HUD): the
  // "Game flow" data's score over time. part "chart": the score line (each
  // hill's end in Hardpoint; every score, as it happened, in Hijack's two
  // halves) with the logos at the ends of the lines; part "panel": the points
  // per hill (or per half, with throws, dunks, runoff and the average score)
  // as split bars in the teams' colours (Global).
  const gameflows = new Set();
  function gameflowBox(layer, opts) {
    const box = el("div", "gfx-media gfx-gameflow");
    box._layer = layer;
    box._sample = !!(opts && opts.showHidden);   // (Composer: the example until a game has been read)
    gameflows.add(box);
    drawGameflow(box);
    return box;
  }
  function redrawGameflows() {
    for (const b of gameflows) { if (!b.isConnected && b._seen) gameflows.delete(b); else { if (b.isConnected) b._seen = true; drawGameflow(b); } }
  }
  // (what Composer shows before a game has been read: the broadcast team's example)
  const GF_SAMPLE = { mode: "hardpoint", map: "Reactor U92", map_no: 1, state: "final", score: [153, 250], hills: 5,
    marks: [[0, 0], [29, 8], [49, 32], [88, 44], [119, 63], [124, 96], [135, 131], [142, 152], [152, 179], [152, 220], [153, 250]],
    labels: ["P1", "P2", "P3", "P4", "P5", "P1", "P2", "P3", "P4", "P5"], per_hill: [[40, 43], [27, 45], [49, 39], [31, 60], [6, 63]] };
  function gfColour(v, fallback) { const c = GFX.resolve(v || "").trim(); return hexRgb(c) ? c : fallback; }
  function gfTextOn(hex) {
    const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})/i.exec(hex || "");
    if (!m) return "#ffffff";
    const [r, g, b] = m.slice(1).map(x => parseInt(x, 16));
    return 0.299 * r + 0.587 * g + 0.114 * b > 150 ? "#111111" : "#ffffff";
  }
  function gfLegible(hex) {
    // (a dark team colour is lightened just enough to read as text on a dark background)
    const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})/i.exec(hex || "");
    if (!m) return hex;
    const rgb = m.slice(1).map(x => parseInt(x, 16));
    const lum = c => (0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]) / 255;
    let mix = 0;
    while (lum(rgb.map(v => v + (255 - v) * mix)) < 0.42 && mix < 0.7) mix += 0.05;
    return "#" + rgb.map(v => Math.round(v + (255 - v) * mix).toString(16).padStart(2, "0")).join("");
  }
  function drawGameflow(box) {
    const layer = box._layer;
    const rows = ctx.tables["Game flow"] || [];
    let data = null;
    try { data = JSON.parse(GFX.lookup(rows, "Data") || "null"); } catch (e) { data = null; }
    if (!data && box._sample) data = GF_SAMPLE;
    const g = k => GFX.lookup(ctx.tables.Global || [], k) || "";
    const look = [layer.w, layer.h, layer.part, layer.font, layer.color, layer.gold, layer.dark, layer.line, layer.leftColor, layer.rightColor,
      layer.logos, layer.numbers];
    const cl = gfColour(layer.leftColor || "{{Global!Left color}}", "#0b6b3a"), cr = gfColour(layer.rightColor || "{{Global!Right color}}", "#b8191c");
    const key = JSON.stringify([data, look, cl, cr, g("Left name"), g("Right name"), g("Left logo"), g("Right logo"), GFX.resolve(layer.color || "")]);
    if (box._key === key) return;
    box._key = key;
    box.textContent = "";
    if (!data || !data.mode) return;
    const W = layer.w, H = layer.h;
    const [family, weight] = GFX.fontFor(layer);
    const fg = gfColour(layer.color, "#ffffff"), gold = gfColour(layer.gold, "#ffc52a"), dark = gfColour(layer.dark, "#000b05");
    const grid = gfColour(layer.line, "rgba(255,255,255,.18)");
    const NS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("width", W); svg.setAttribute("height", H); svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    Object.assign(svg.style, { position: "absolute", left: 0, top: 0, overflow: "visible", fontFamily: family, fontWeight: weight });
    box.appendChild(svg);
    const add = (tag, attrs, text) => {
      const n = document.createElementNS(NS, tag);
      for (const [k, v] of Object.entries(attrs)) if (v != null) n.setAttribute(k, v);
      if (text != null) n.textContent = text;
      svg.appendChild(n);
      return n;
    };
    const text = (x, y, s, size, fill, anchor, extra) => add("text", Object.assign({ x, y, "font-size": size, fill, "text-anchor": anchor || "middle",
      "dominant-baseline": "central" }, extra || {}), s);
    const halo = { stroke: dark, "stroke-width": 6, "paint-order": "stroke", "stroke-linejoin": "round" };
    const cols = [cl, cr], tcols = [gfLegible(cl), gfLegible(cr)];
    const names = [g("Left name") || "LEFT", g("Right name") || "RIGHT"];
    if (layer.part === "panel") return gfPanel();
    return gfChart();

    // ---- the split bars (points per hill / per half) -----------------------------------------------
    function gfPanel() {
      const hp = data.mode === "hardpoint";
      const lab = W * 0.1, x0 = lab, x1 = W, bw = x1 - x0;
      const head = H * 0.07;
      text(x0, head / 2, names[0].toUpperCase(), head * 0.55, tcols[0], "start");
      text(x1, head / 2, names[1].toUpperCase(), head * 0.55, tcols[1], "end");
      let bars = [];
      if (hp) bars = (data.per_hill || []).map((p, i) => ["P" + (i + 1), p]);
      else bars = [["1ST HALF", (data.halves || [])[0]], ["2ND HALF", (data.halves || [])[1]]];
      const statsRows = hp ? [] : [["THROWS (+15)", "throws"], ["DUNKS (+30)", "dunks"], ["RUNOFF POINTS", "runoff"], ["AVG POINTS / SCORE", "avg"]];
      const slots = bars.length + statsRows.length * 0.8;
      const gap = H * 0.025, top = head + gap;
      const bh = Math.min(H * 0.16, (H - top - gap * (bars.length + statsRows.length)) / Math.max(1, slots));
      let y = top;
      for (const [label, p] of bars) {
        const two = label.includes(" ");
        if (two) {
          const [a, b] = label.split(" ");
          text(lab * 0.45, y + bh * 0.32, a, bh * 0.24, fg, "middle", { opacity: 0.85 });
          text(lab * 0.45, y + bh * 0.66, b, bh * 0.24, fg, "middle", { opacity: 0.85 });
        } else text(lab * 0.45, y + bh / 2, label, bh * 0.36, fg, "middle", { opacity: 0.85 });
        if (!p) {
          add("rect", { x: x0, y, width: bw, height: bh, fill: "rgba(255,255,255,.08)" });
          text(x0 + bw / 2, y + bh / 2, "–", bh * 0.4, "rgba(255,255,255,.5)");
        } else {
          const tot = (+p[0] || 0) + (+p[1] || 0), f = tot > 0 ? p[0] / tot : 0.5, wl = bw * f;
          add("rect", { x: x0, y, width: wl, height: bh, fill: cols[0] });
          add("rect", { x: x0 + wl, y, width: bw - wl, height: bh, fill: cols[1] });
          const fs = bh * 0.44, pad = bh * 0.14;
          text(x0 + pad, y + bh / 2, String(p[0]), fs, gfTextOn(cols[0]), "start");
          text(x1 - pad, y + bh / 2, String(p[1]), fs, gfTextOn(cols[1]), "end");
        }
        y += bh + gap;
      }
      if (statsRows.length) {
        y += gap;
        const rh = bh * 0.72;
        for (const [label, k] of statsRows) {
          add("rect", { x: x0, y, width: bw, height: rh, fill: "rgba(0,0,0,.45)" });
          text(x0 + bw / 2, y + rh / 2, label, rh * 0.32, fg, "middle", { opacity: 0.8 });
          ((data.stats || [])).forEach((st, s) => {
            const v = st && st[k] != null ? (k === "avg" ? Number(st[k]).toFixed(1) : String(st[k])) : "–";
            text(s ? x1 - rh * 0.25 : x0 + rh * 0.25, y + rh / 2, v, rh * 0.5, tcols[s], s ? "end" : "start");
          });
          y += rh + gap * 0.7;
        }
      }
    }

    // ---- the score line ----------------------------------------------------------------------------
    function gfChart() {
      const hp = data.mode === "hardpoint";
      const fs = Math.max(14, Math.min(W, H * 2) * 0.022);
      const L = fs * 3.2, B = fs * 2.6, R = W * 0.14, T = fs * 1.2;     // margins (the logos sit on the right)
      const pw = W - L - R, ph = H - T - B;
      let top, pts, xmax, xticks = [];
      if (hp) {
        const marks = data.marks || [[0, 0]];
        top = Math.max(250, ...marks.flat());
        xmax = Math.max(1, marks.length - 1, (data.labels || []).length);
        pts = [0, 1].map(s => marks.map((m, i) => [i, m[s]]));
        xticks = [[0, "HILLS"]].concat((data.labels || []).map((l, i) => [i + 1, l]));
      } else {
        const HALF = 240, GAP = 30, line = data.line || [];
        const xpos = (t, h) => h === 1 ? Math.min(t, HALF) : Math.min(Math.max(t, HALF), 2 * HALF) + GAP;
        top = Math.max(300, ...line.map(p => Math.max(p[1], p[2])));
        xmax = 2 * HALF + GAP;
        pts = [1, 2].map(c => line.map(p => [xpos(p[0], p[3]), p[c], p[3]]));
        for (const h of [1, 2]) for (let k = 0; k <= 4; k++) xticks.push([(h === 1 ? 0 : HALF + GAP) + k * 60, `${4 - k}:00`]);
        data._xpos = xpos;
      }
      const ytop = top * 1.12, ybot = -top * 0.06;
      const X = x => L + pw * x / xmax, Y = v => T + ph * (1 - (v - ybot) / (ytop - ybot));
      // grid, axes
      for (let v = 0; v <= top; v += 50) {
        add("line", { x1: L, x2: L + pw, y1: Y(v), y2: Y(v), stroke: grid, "stroke-width": 1 });
        text(L - fs * 0.6, Y(v), String(v), fs, fg, "end", { opacity: 0.8 });
      }
      add("line", { x1: L, x2: L, y1: T, y2: T + ph, stroke: fg, "stroke-width": 2, opacity: 0.6 });
      add("line", { x1: L, x2: L + pw, y1: T + ph, y2: T + ph, stroke: fg, "stroke-width": 2, opacity: 0.6 });
      for (const [x, s] of xticks) {
        add("line", { x1: X(x), x2: X(x), y1: T, y2: T + ph, stroke: grid, "stroke-width": 1, opacity: 0.6 });
        text(X(x), T + ph + fs * 1.1, s, fs * (s === "HILLS" ? 0.9 : 1), fg, "middle", { opacity: 0.85 });
      }
      const lw = Math.max(3, fs * 0.22);
      if (!hp) {
        // halftime, and each half's target
        const xd = X(240 + 15);
        add("line", { x1: X(0), x2: X(240), y1: Y(150), y2: Y(150), stroke: fg, "stroke-width": 1.5, "stroke-dasharray": "8 6", opacity: 0.4 });
        add("line", { x1: X(270), x2: X(510), y1: Y(300), y2: Y(300), stroke: fg, "stroke-width": 1.5, "stroke-dasharray": "8 6", opacity: 0.4 });
        add("line", { x1: xd, x2: xd, y1: T, y2: T + ph, stroke: gold, "stroke-width": lw });
        text(xd - fs * 0.5, T + fs * 0.4, "1ST HALF", fs * 1.05, gold, "end");
        text(xd - fs * 0.5, T + fs * 1.5, "FIRST TO 150", fs * 0.75, fg, "end", { opacity: 0.6 });
        text(xd + fs * 0.5, T + fs * 0.4, "2ND HALF", fs * 1.05, gold, "start");
        text(xd + fs * 0.5, T + fs * 1.5, "FIRST TO 300", fs * 0.75, fg, "start", { opacity: 0.6 });
        text(L + pw / 2, T + ph + fs * 2.2, "TIME REMAINING", fs * 0.85, fg, "middle", { opacity: 0.7 });
      }
      // the lines (Hijack: each half on its own, the halftime carry-over in grey)
      const final = data.state === "final";
      const pathOf = p => p.map((q, i) => `${i ? "L" : "M"}${X(q[0]).toFixed(1)} ${Y(q[1]).toFixed(1)}`).join("");
      const ends = [];
      [0, 1].forEach(s => {
        let p = pts[s];
        if (!p.length) return;
        if (hp) add("path", { d: pathOf(p), fill: "none", stroke: cols[s], "stroke-width": lw, "stroke-linejoin": "round", "stroke-linecap": "round" });
        else {
          const h1 = p.filter(q => q[2] === 1), h2 = p.filter(q => q[2] === 2);
          const h1over = h2.length || data.state === "halftime" || final;
          if (h1.length) add("path", { d: pathOf(h1.concat(h1over ? [[240, h1[h1.length - 1][1]]] : [])), fill: "none", stroke: cols[s], "stroke-width": lw, "stroke-linejoin": "round" });
          if (h1.length && !h2.length && h1over) p = p.concat([[240, h1[h1.length - 1][1]]]);
          if (h1.length && h2.length) add("path", { d: pathOf([[240, h1[h1.length - 1][1]], [h2[0][0], h2[0][1]]]), fill: "none", stroke: "#8a8a8a", "stroke-width": lw });
          if (h2.length) add("path", { d: pathOf(h2.concat(final ? [[xmax, h2[h2.length - 1][1]]] : [])), fill: "none", stroke: cols[s], "stroke-width": lw, "stroke-linejoin": "round" });
          if (final && h2.length) p = p.concat([[xmax, h2[h2.length - 1][1]]]);
        }
        const last = p[p.length - 1];
        ends.push({ s, x: X(last[0]), y: Y(last[1]), v: last[1] });
      });
      // the numbers: Hardpoint, each team's score at every hill's end (the leader's above its line, the other's below);
      // Hijack, a +N box on each score and the total after it
      // (a number that would cover another, or a +N box, moves clear of it, or is left out)
      const placed = [];
      const hits = r => placed.some(o => r[0] < o[2] && r[2] > o[0] && r[1] < o[3] && r[3] > o[1]);
      const label = (x, y, str, size, fill, dir) => {
        const w = size * 0.52 * str.length + 4, hh = size * 0.9;
        for (let k = 0; k < 3; k++) {
          const yy = y + dir * k * hh * 0.9, r = [x - w / 2, yy - hh / 2, x + w / 2, yy + hh / 2];
          if (!hits(r)) { placed.push(r); text(x, yy, str, size, fill, "middle", halo); return; }
        }
      };
      if (layer.numbers !== false) {
        if (hp) {
          const marks = data.marks || [];
          marks.forEach((m, i) => {
            if (!i) return;
            [0, 1].forEach(s => {
              const above = m[s] > m[1 - s] || (m[s] === m[1 - s] && s === 0);
              if (i === marks.length - 1) return;     // (the last one is by the logo)
              label(X(i), Math.min(Y(m[s]) + (above ? -fs * 1.05 : fs * 1.05), Y(0) - fs * 0.7), String(m[s]), fs * 1.05, tcols[s], above ? -1 : 1);
            });
          });
        } else {
          const drives = data.drives || [];
          for (const dv of drives) {
            const x = X(data._xpos(dv.t, dv.half)), ym = (Y(dv.y0) + Y(dv.y1)) / 2, s = dv.team;
            const plus = "+" + dv.total, bsz = Math.max(fs * 0.6, Math.min(fs * 0.85, Math.abs(Y(dv.y0) - Y(dv.y1)) * 0.6));
            const bwid = bsz * (0.62 * plus.length + 0.5);
            add("rect", { x: x - bwid / 2, y: ym - bsz * 0.62, width: bwid, height: bsz * 1.24, rx: bsz * 0.18, fill: cols[s] });
            text(x, ym, plus, bsz, gfTextOn(cols[s]));
            placed.push([x - bwid / 2, ym - bsz * 0.62, x + bwid / 2, ym + bsz * 0.62]);
          }
          // (each team's total after a score; the last one is by the logo once the game is over)
          for (const dv of drives) {
            const lastOfTeam = dv === drives.filter(d => d.team === dv.team).pop();
            if ((final || data.state === "halftime") && lastOfTeam) continue;
            label(X(data._xpos(dv.t, dv.half)), Y(dv.y1) - fs * 0.85, String(dv.y1), fs * 0.95, tcols[dv.team], -1);
          }
        }
      }
      // the logos (or names) at the end of each line, the score on them
      ends.sort((a, b) => a.y - b.y);
      const size = Math.min(R * 0.95, ph * 0.3);
      let prevBottom = -1e9;
      ends.forEach((e, k) => {
        let cy = e.y + (k === 0 ? -0.15 : 0.15) * size;
        cy = Math.max(cy, prevBottom + size / 2 + 4);
        cy = Math.min(Math.max(cy, T + size / 2), T + ph - size / 2 + B * 0.5);
        prevBottom = cy + size / 2;
        const logo = g(e.s ? "Right logo" : "Left logo");
        const lx = e.x + size * 0.1;
        if (logo && layer.logos !== false) {
          const im = add("image", { x: lx, y: cy - size / 2, width: size, height: size, preserveAspectRatio: "xMidYMid meet", opacity: 0.85 });
          im.setAttributeNS("http://www.w3.org/1999/xlink", "href", url(encodeURI(logo)));
          im.setAttribute("href", url(encodeURI(logo)));
          text(lx + size / 2, cy, String(e.v), fs * 1.5, "#ffffff", "middle", halo);
        } else {
          text(lx, e.y, `${(g(e.s ? "Right short" : "Left short") || names[e.s]).toUpperCase()} ${e.v}`, fs * 1.2, tcols[e.s], "start", halo);
        }
      });
    }
  }

  function buildOther(layer, value, opts) {
    const t = layer.type;
    if (t === "lottie") {
      const box = el("div", "gfx-media");
      if (value && window.lottie) {
        const anim = window.lottie.loadAnimation({ container: box, renderer: "svg", loop: layer.loop !== false,
          autoplay: !opts.still, path: url(encodeURI(value)), rendererSettings: { preserveAspectRatio: layer.fit === "fill" ? "none" : layer.fit === "cover" ? "xMidYMid slice" : "xMidYMid meet" } });
        box._lottie = anim;
        if (opts.still) anim.addEventListener("DOMLoaded", () => anim.goToAndStop(Math.floor(anim.totalFrames / 2), true));
      }
      return box;
    }
    if (t === "path") return pathBox(layer, value);
    if (t === "rect" && (layer.shape || layer.fill2 || Array.isArray(layer.radii))) return shapeBox(layer, value);
    if (t === "rect") {
      return el("div", "gfx-rect", {
        background: value || "transparent", borderRadius: (layer.radius || 0) + "px",
        border: layer.strokeWidth ? `${layer.strokeWidth}px solid ${layer.stroke || "#fff"}` : "none",
      });
    }
    if (t === "text") {
      const box = el("div", "gfx-text");
      const [family, weight, italic] = GFX.fontFor(layer);
      Object.assign(box.style, {
        fontFamily: family, fontWeight: weight, fontStyle: layer.italic || italic ? "italic" : "normal",
        fontSize: layer.size + "px", color: layer.color,
        lineHeight: layer.lineHeight || 1.15, letterSpacing: ((layer.tracking || 0) / 1000) + "em",
        textTransform: layer.caps ? "uppercase" : "none", textAlign: layer.align || "left",
        justifyContent: { left: "flex-start", center: "center", right: "flex-end" }[layer.align || "left"],
        alignItems: { top: "flex-start", middle: "center", bottom: "flex-end" }[layer.valign || "top"],
        textShadow: layer.shadow ? "0 2px 8px rgba(0,0,0,.6)" : "none",
        fontVariant: layer.smallCaps ? "small-caps" : "normal",
      });
      // Outlined letters (Figma's text outline): drawn under the fill.
      const ol = layer.outline;
      if (ol && +ol.width > 0) Object.assign(box.style, { webkitTextStroke: `${+ol.width}px ${ol.color || "#ffffff"}`, paintOrder: "stroke fill" });
      const span = el("span", "gfx-t");
      box.appendChild(span);
      textLayout(box, span, layer);
      box._layer = layer;
      box._raw = value;
      setText(box, opts);
      if (!opts.still && (hasTokens(value))) live.add(box);
      // Fitted (and put on its baseline) once it's on the page with its real
      // size, and again whenever it's shown after being hidden.
      if (sized) sized.observe(box);
      return box;
    }
    return el("div");
  }
  const fitOf = f => ({ fill: "fill", contain: "contain", cover: "cover" }[f] || "contain");
  // Where a picture sits in its box when it doesn't fill it (a headshot stands on the bottom).
  const POSITIONS = { top: "50% 0%", bottom: "50% 100%", left: "0% 50%", right: "100% 50%" };

  // A big picture in a small box (a team's logo, say) is scaled down by the
  // browser in one step, which looks jagged: it's resampled once, smoothly, to
  // twice the size it's shown at.
  // (each picture is resampled once, then kept: the next take has it at once)
  const smoothed = new Map();
  const smoothKey = (value, layer) => [value, layer.w, layer.h, layer.fit].join("|");
  function smooth(img, layer, value) {
    const nw = img.naturalWidth, nh = img.naturalHeight;
    const k = layer.fit === "cover" ? Math.max(layer.w / nw, layer.h / nh) : Math.min(layer.w / nw, layer.h / nh);
    if (!nw || !nh || k * 2 >= 0.75 || !window.createImageBitmap) return;
    const w = Math.max(1, Math.round(nw * k * 2)), h = Math.max(1, Math.round(nh * k * 2));
    const key = smoothKey(value, layer);
    createImageBitmap(img, { resizeWidth: w, resizeHeight: h, resizeQuality: "high" }).then(bmp => {
      const c = document.createElement("canvas");
      c.width = w; c.height = h;
      c.getContext("2d").drawImage(bmp, 0, 0);
      bmp.close && bmp.close();
      c.toBlob(b => {
        if (!b) return;
        const u = URL.createObjectURL(b);
        // (swapped in once it's decoded: no blank frame)
        const next = new Image();
        next.src = u;
        (next.decode ? next.decode() : Promise.resolve()).catch(() => {}).then(() => {
          if (smoothed.size > 400) { for (const old of smoothed.values()) URL.revokeObjectURL(old); smoothed.clear(); }
          smoothed.set(key, u);
          warm.set(u, next);
          if (img.isConnected || !img.complete) img.src = u;
        });
      }, "image/png");
    }).catch(() => {});
  }

  // --- pictures kept ready ----------------------------------------------------------
  // Every picture the graphics show is loaded and decoded ahead, and kept in
  // memory, so a graphic taken to air has all of them on its first frame.
  const warm = new Map();      // address -> decoded <img>
  const warmVideos = new Map(); // address -> <video> kept loading
  GFX.warm = function (comps, valuesOf) {
    const want = new Set(), videos = new Set();
    const add = v => { if (v && !/\{\{/.test(v)) want.add(url(encodeURI(v))); };
    for (const s of GFX.sponsors()) add(s.logo);
    for (const comp of comps || []) {
      const values = valuesOf(comp.id) || {};
      for (const layer of comp.layers || []) {
        if (layer.visible === false) continue;
        if (layer.type !== "image" && layer.type !== "video") continue;
        const v = GFX.content(layer, values);
        if (layer.type === "video") {
          if (!v || /\{\{/.test(v)) continue;
          const made = layer.tint ? colouredLoop(layer, v) : null;
          videos.add(made ? url(made) : url(encodeURI(v)));
          continue;
        }
        if (v.startsWith("{{Sponsors")) continue;
        if (v.startsWith("cycle:")) { v.replace(/^cycle:[\d.]+:/, "").split("|").forEach(add); continue; }
        if (layer.tint && v && !/\{\{/.test(v) && hexRgb(GFX.resolve(layer.tint))) tintSrc(v, GFX.resolve(layer.tint));
        if (GFX.accent() && accentPic(layer, v)) { const a = accentSrc(v, GFX.accent()); if (typeof a === "string") want.add(a); }
        add(v);
        const done = smoothed.get(smoothKey(v, layer));
        if (done) want.add(done);
      }
    }
    for (const u of want) {
      if (warm.has(u)) continue;
      const img = new Image();
      img.decoding = "async";
      img.src = u;
      img._ready = (img.decode ? img.decode() : new Promise(r => { img.onload = img.onerror = r; })).catch(() => {});
      warm.set(u, img);
    }
    for (const u of [...warm.keys()]) if (!want.has(u)) warm.delete(u);
    // (the few videos, the background loop say, are kept loaded too)
    for (const u of [...videos].slice(0, 8)) {
      if (warmVideos.has(u)) continue;
      const v = document.createElement("video");
      v.muted = true; v.preload = "auto"; v.src = u;
      warmVideos.set(u, v);
    }
    for (const [u, v] of [...warmVideos]) if (!videos.has(u)) { v.removeAttribute("src"); v.load(); warmVideos.delete(u); }
  };
  // Resolves once a graphic's pictures are ready to show (or after `ms`, whatever comes first).
  GFX.ready = function (root, ms) {
    const waits = [];
    root.querySelectorAll("img").forEach(img => {
      if (!img.src) return;
      const kept = warm.get(img.src);
      if (kept) waits.push(kept._ready);
      else if (!img.complete) waits.push(new Promise(r => { img.addEventListener("load", r, { once: true }); img.addEventListener("error", r, { once: true }); }));
      else if (img.decode) waits.push(img.decode().catch(() => {}));
    });
    // (a game HUD's page: loaded before it's shown, a little longer allowed)
    const pages = root.querySelectorAll("iframe");
    pages.forEach(f => waits.push(new Promise(r => { f.addEventListener("load", r, { once: true }); f.addEventListener("error", r, { once: true }); })));
    if (!waits.length) return Promise.resolve();
    return Promise.race([Promise.all(waits), new Promise(r => setTimeout(r, pages.length ? 1500 : ms || 400))]);
  };

  function setText(box, opts) {
    const layer = box._layer;
    const text = GFX.resolve(box._raw);
    // A picture before the text (a player's flag), sized to the letters.
    const icon = layer.icon ? GFX.resolve(layer.icon).trim() : "";
    if (box._shown === text + "\u0000" + icon && !opts) return;
    box._shown = text + "\u0000" + icon;
    const span = box.firstChild;
    if (layer.scroll > 0) {
      // A ticker: the text over and over in a row, sliding along forever.
      // Enough copies that the bar is always full: a short text in a wide
      // bar needs more than two, or the end of the last copy slides into
      // view and leaves the rest of the bar blank until it starts over.
      box.classList.add("gfx-scroll");
      span.textContent = "";
      const a = tickerRun(layer, text);
      span.append(a, tickerRun(layer, text));
      requestAnimationFrame(() => {
        const w = a.offsetWidth || 1;
        const need = Math.min(50, Math.ceil((box.clientWidth || W) / w) + 1);
        for (let n = span.childElementCount; n < need; n++) span.append(tickerRun(layer, text));
        span.getAnimations().forEach(x => x.cancel());
        span.animate([{ transform: "translateX(0)" }, { transform: `translateX(${-w}px)` }],
          { duration: (w / layer.scroll) * 1000, iterations: Infinity });
      });
      return;
    }
    span.textContent = text;
    if (icon && text) {
      const img = el("img", "gfx-icon");
      img.src = url(encodeURI(icon));
      img.onload = () => fit(box);
      span.insertBefore(img, span.firstChild);
    }
    fit(box);
  }

  // One run of a ticker's text. With a divider, the "|" between its lines is
  // drawn as a bar in the divider's colour.
  function tickerRun(layer, text) {
    const run = el("span", "gfx-tick");
    if (!layer.divider) { run.textContent = text; return run; }
    const w = layer.dividerWidth || 6, gap = layer.dividerGap ?? Math.round(layer.size * 1.4);
    text.split(/\s*\|\s*/).forEach((part, i, all) => {
      if (part) run.appendChild(document.createTextNode(part));
      if (i < all.length - 1) run.appendChild(el("i", "gfx-div", { width: w + "px", background: layer.divider, margin: `0 ${gap}px` }));
    });
    return run;
  }

  // A layer shown only while its "show" value has something in it (and isn't 0):
  // the Schedule's matches beyond how many it shows, say.
  const showing = layer => { const v = GFX.resolve(layer.show).trim(); return !!v && v !== "0" && v.toLowerCase() !== "false"; };
  function reshow() {
    document.querySelectorAll(".gfx-L").forEach(L => {
      if (L._layer && L._layer.show) L.style.display = showing(L._layer) ? "" : "none";
      if (L._layer) restyle(L);
      if (L._layer && L._layer.when && !L._edit) toggle(L);
    });
  }

  // --- live data rules: "Show when" and "Fill by" ----------------------------
  // layer.when: [{value: "{{Rocket League HUD!target_has_cam}}", op, to}], all
  // true for the layer to show. When that changes on air the layer plays its
  // own Out animation and hides (a cam box sliding down), or its In animation.
  const truthy = v => { v = String(v == null ? "" : v).trim().toLowerCase(); return !!v && v !== "0" && v !== "false"; };
  const num = v => { const n = parseFloat(String(v).replace(/[^0-9.+-]/g, "")); return isFinite(n) ? n : 0; };
  GFX.test = function (rule) {
    const v = GFX.resolve(rule.value).trim(), to = GFX.resolve(rule.to == null ? "" : rule.to).trim();
    switch (rule.op || "has") {
      case "has": return truthy(v);
      case "empty": return !truthy(v);
      case "is": return v.toLowerCase() === to.toLowerCase();
      case "not": return v.toLowerCase() !== to.toLowerCase();
      case ">=": return num(v) >= num(to);
      case "<=": return num(v) <= num(to);
      case ">": return num(v) > num(to);
      case "<": return num(v) < num(to);
      default: return true;
    }
  };
  GFX.wanted = layer => (Array.isArray(layer.when) ? layer.when : [layer.when]).filter(r => r && r.value).every(GFX.test);
  GFX.RULE_OPS = [["has", "has something"], ["empty", "is empty"], ["is", "is"], ["not", "isn't"],
    [">=", "is at least"], ["<=", "is at most"], [">", "is more than"], ["<", "is less than"]];
  function toggle(L, first) {
    const want = GFX.wanted(L._layer);
    if (L._on === want) return;
    const was = L._on;
    L._on = want;
    // Faded rather than hidden (an empty series box): just the opacity.
    if (L._layer.otherwise === "dim") {
      L.style.visibility = "";
      const to = want ? (L._layer.opacity == null ? 1 : L._layer.opacity) : 0.25;
      if (first || was == null) L.style.opacity = to;
      else L.animate([{ opacity: getComputedStyle(L).opacity }, { opacity: to }], { duration: 250, fill: "forwards" })
        .finished.then(a => { L.style.opacity = to; }, () => {});
      return;
    }
    const inner = L.firstChild;
    if (L._anim) { L._anim.cancel(); L._anim = null; }
    if (first || was == null || !inner) { L.style.visibility = want ? "" : "hidden"; return; }
    const a = (L._layer.anim && L._layer.anim[want ? "in" : "out"]) || { type: "fade", dur: 300 };
    const f = frames(a.type === "none" ? "fade" : a.type, L._layer);
    L.style.visibility = "";
    const run = inner.animate(want ? f : f.slice().reverse(), { duration: Math.max(1, +a.dur || 300),
      easing: want ? EASE : EASE_OUT, fill: want ? "none" : "forwards" });
    L._anim = run;
    run.finished.then(() => { if (L._anim === run) { L._anim = null; if (!want) { L.style.visibility = "hidden"; run.cancel(); } } }, () => {});
  }

  // layer.meter: {value, max, dir: right|left|up|down|ring, start, sweep}:
  // the layer is cut to how full the value is (a boost bar; the boost dial's
  // ring, swept from "start" degrees round by "sweep").
  function meter(L) {
    const m = L._layer.meter, box = L.firstChild && L.firstChild.firstChild;
    if (!m || !m.value || !box) return;
    const raw = GFX.resolve(m.value).trim();
    const max = num(GFX.resolve(m.max == null || m.max === "" ? "100" : m.max)) || 100;
    const k = raw === "" ? (L._edit ? 1 : 0) : Math.max(0, Math.min(1, num(raw) / max));
    const shape = [m.dir, m.start, m.sweep].join("|");
    if (box._k == null || box._shape !== shape) { box._shape = shape; cut(box, m, box._k = k); return; }
    if (Math.abs((box._to != null ? box._to : box._k) - k) < 0.0005) return;
    // (eases from one value to the next, as the game's numbers come in)
    const from = box._k, at = performance.now();
    box._to = k;
    cancelAnimationFrame(box._raf);
    const step = now => {
      const t = Math.min(1, (now - at) / 180);
      cut(box, m, box._k = from + (k - from) * t);
      if (t < 1) box._raf = requestAnimationFrame(step); else box._to = null;
    };
    box._raf = requestAnimationFrame(step);
  }
  function cut(box, m, k) {
    const p = ((1 - k) * 100).toFixed(2) + "%";
    if (m.dir === "ring") {
      const mask = `conic-gradient(from ${+m.start || 0}deg, #000 ${(k * (+m.sweep || 360)).toFixed(2)}deg, transparent 0)`;
      box.style.webkitMaskImage = box.style.maskImage = mask;
    } else {
      box.style.clipPath = { left: `inset(0 0 0 ${p})`, up: `inset(${p} 0 0 0)`, down: `inset(0 0 ${p} 0)` }[m.dir] || `inset(0 ${p} 0 0)`;
    }
  }

  // What a layer's look takes from the data as it changes: its colour
  // ({{Global!Caster primary}}) and where it's moved to ("dx dy scale", around
  // layer.origin on the canvas: the caster boxes, spaced out by how many there are).
  function restyle(L) {
    const layer = L._layer;
    if (layer.move) {
      const [dx, dy, sc] = GFX.resolve(layer.move).trim().split(/\s+/).map(Number);
      const o = layer.origin || [layer.x, layer.y];
      L.style.transformOrigin = `${o[0] - layer.x}px ${o[1] - layer.y}px`;
      L.style.transform = `translate(${dx || 0}px, ${dy || 0}px) scale(${sc || 1})` + (layer.rotation ? ` rotate(${layer.rotation}deg)` : "");
    }
    if (layer.recolor) { const m = L.querySelector(".gfx-recolor"); if (m) m.style.background = GFX.resolve(layer.recolor) || "#ffffff"; }
    if (layer.type === "text" && hasTokens(layer.color)) { const b = L.querySelector(".gfx-text"); if (b) b.style.color = GFX.resolve(layer.color); }
    if (layer.meter) meter(L);
  }

  // Text from a Photoshop file sits on its baseline where Photoshop put it,
  // whatever the font's own spacing above the letters.
  function baseline(box) {
    const layer = box._layer, span = box.firstChild;
    if (!layer || !span || layer.baseline == null || layer.scroll > 0 || (layer.valign || "top") !== "top") return;
    span.style.marginTop = "";
    let mark = span.querySelector(":scope > .gfx-bl");
    if (!mark) { mark = el("i", "gfx-bl"); }
    span.insertBefore(mark, span.firstChild);
    if (!box.isConnected || !box.offsetHeight) return;
    span.style.marginTop = (layer.baseline - mark.offsetTop) + "px";
  }

  // Text that doesn't fit its box: made smaller ("shrink") or narrower ("squeeze").
  function fit(box) {
    fitSize(box);
    baseline(box);
    sizeToText(box);
  }
  // --- text sizing: Figma's Auto width / Auto height / Fixed size, Truncate and Max lines ---
  // (layer.sizing "autoW" | "autoH" | unset = fixed, as before; layer.fit "truncate" + layer.maxLines.
  //  A layer without them draws exactly as it always did.)
  function textLayout(box, span, layer) {
    if (layer.scroll > 0) return;
    const sizing = layer.sizing === "autoW" || layer.sizing === "autoH" ? layer.sizing : "";
    const lines = Math.max(0, Math.round(+layer.maxLines || 0));
    const cut = layer.fit === "truncate" && sizing !== "autoW";
    const wrap = sizing === "autoH" || (cut && lines > 1);
    if (wrap) Object.assign(box.style, { whiteSpace: "pre-wrap", overflowWrap: "break-word" });
    if (wrap || cut) Object.assign(span.style, { maxWidth: "100%", minWidth: "0" });
    if (cut && wrap && lines > 0) {
      Object.assign(span.style, { display: "-webkit-box", webkitBoxOrient: "vertical", webkitLineClamp: String(lines), overflow: "hidden" });
    } else if (cut && !wrap) {
      Object.assign(span.style, { overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "pre" });
    }
  }
  // Auto width / height: the layer's box follows its text, on air too (a longer
  // name grows the box instead of shrinking). Auto width keeps the side it's
  // aligned to (the middle when centred); both keep the top.
  function sizeToText(box) {
    const layer = box._layer, span = box.firstChild;
    if (!layer || !span || layer.scroll > 0 || (layer.sizing !== "autoW" && layer.sizing !== "autoH")) return;
    const L = box.closest(".gfx-L");
    if (!L || !box.getClientRects().length) return;
    const h = Math.max(0, span.offsetTop) + span.offsetHeight;
    if (layer.sizing === "autoW") {
      const w = span.offsetWidth;
      const dx = { center: (layer.w - w) / 2, right: layer.w - w }[layer.align || "left"] || 0;
      L.style.width = w + "px";
      L.style.left = (layer.x + dx) + "px";
    }
    L.style.height = h + "px";
  }
  // Where a text layer's text is on the canvas (the editors use it to fit a box to its text).
  GFX.textFrame = (root, layer) => {
    const L = root && [...root.children].find(c => c.dataset.id === layer.id);
    const box = L && L.querySelector(".gfx-text"), span = box && box.firstChild;
    if (!span || !box.getClientRects().length) return null;
    fit(box);   // (sized now, not when the page next lays out)
    let x = 0, y = 0, w = span.offsetWidth, h = span.offsetHeight, n = span;
    while (n && n !== L) { x += n.offsetLeft; y += n.offsetTop; n = n.offsetParent; }
    if (n !== L) return null;
    // (to a fraction of a pixel, from where it's drawn, when it isn't turned)
    const lr = L.getBoundingClientRect(), sr = span.getBoundingClientRect(), k = lr.width / (L.offsetWidth || 1);
    if (!layer.rotation && L.offsetWidth && k > 0 && isFinite(k) && !span.style.transform) {
      x = (sr.left - lr.left) / k; y = (sr.top - lr.top) / k; w = sr.width / k; h = sr.height / k;
    }
    return { x: (parseFloat(L.style.left) || 0) + x, y: (parseFloat(L.style.top) || 0) + y, w, h,
      box: { x: parseFloat(L.style.left) || 0, y: parseFloat(L.style.top) || 0, w: parseFloat(L.style.width) || 0, h: parseFloat(L.style.height) || 0 } };
  };
  // --- end text sizing ---

  function fitSize(box) {
    const layer = box._layer, span = box.firstChild;
    if (!layer || !span || layer.scroll > 0) return;
    span.style.transform = "";
    box.style.fontSize = layer.size + "px";
    if (!layer.fit || layer.fit === "none" || layer.fit === "truncate" || layer.sizing === "autoW" || layer.sizing === "autoH") return;
    const bw = box.clientWidth, bh = box.clientHeight;
    const sw = span.scrollWidth, sh = span.scrollHeight;
    if (!bw || !sw) return;
    if (layer.fit === "squeeze") {
      if (sw > bw) {
        span.style.transform = `scaleX(${bw / sw})`;
        span.style.transformOrigin = { left: "0 50%", center: "50% 50%", right: "100% 50%" }[layer.align || "left"];
      }
      return;
    }
    const k = Math.min(1, bw / sw, sh > bh * 1.05 ? bh / sh : 1);
    if (k < 1) box.style.fontSize = Math.max(layer.size * 0.25, layer.size * k * 0.99) + "px";
  }
  GFX.refit = () => document.querySelectorAll(".gfx-text").forEach(fit);
  const sized = window.ResizeObserver ? new ResizeObserver(entries => {
    for (const e of entries) if (e.contentRect.width && e.target.isConnected) fit(e.target);
  }) : null;
  // A font that finishes loading after the text was fitted: fitted again.
  if (document.fonts && document.fonts.addEventListener) document.fonts.addEventListener("loadingdone", () => GFX.refit());
  GFX.retext = () => document.querySelectorAll(".gfx-text").forEach(b => { if (hasTokens(b._raw) || hasTokens(b._layer && b._layer.icon)) setText(b); });
  whileShown(() => { for (const b of live) { if (!b.isConnected) live.delete(b); else if (ticking(b._raw)) setText(b); } }, 250);   // (often enough that the timer changes on the second)

  // What else a layer's look takes from the data (a tinted loop's colour...).
  const extraOf = layer => [...(layer.tint ? [layer.tint, layer.brightness, layer.speed] : []), layer.zoom].map(v => GFX.resolve(v ?? "")).join("|")
    // (and the primary colour, for the layers that take it)
    + (layer.accent !== false && !["video", "web"].includes(layer.type) ? "|" + GFX.accent() : "");

  // Turning round and round for as long as it's on (a vMix title's RotateContinuous):
  // layer.spin = turns a second, minus = anticlockwise. Uses the separate
  // "rotate" property so it adds to the layer's own transform and its In/Out.
  function spin(content, layer, opts) {
    const turns = +layer.spin || 0;
    if (!turns || opts.still || !content.animate) return;
    content.style.transformOrigin = content.style.transformOrigin || "50% 50%";
    content.animate([{ rotate: "0deg" }, { rotate: (turns > 0 ? 360 : -360) + "deg" }],
      { duration: Math.max(100, 1000 / Math.abs(turns)), iterations: Infinity, easing: "linear" });
  }

  // Shapes (HUD Builder's): an ellipse, an angled bar, a gradient, own corners.
  let gradN = 0;
  const colourOf = v => (hasTokens(v) ? GFX.resolve(v).trim() : String(v || "")) || "transparent";
  function paintOf(layer, value) {
    const a = value || "transparent";
    if (!layer.fill2) return a;
    return `linear-gradient(${+layer.gradAngle || 90}deg, ${a}, ${colourOf(layer.fill2)})`;
  }
  function shapeBox(layer, value) {
    const shape = layer.shape || "rect";
    const sw = +layer.strokeWidth || 0, stroke = colourOf(layer.stroke || "#ffffff");
    if (shape === "angled") {
      const NS = "http://www.w3.org/2000/svg", w = layer.w, h = layer.h, k = +layer.skew || 0;
      const svg = document.createElementNS(NS, "svg");
      svg.setAttribute("width", w); svg.setAttribute("height", h);
      svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
      Object.assign(svg.style, { position: "absolute", left: 0, top: 0, width: "100%", height: "100%", overflow: "visible" });
      const pts = k >= 0 ? [[k, 0], [w, 0], [w - k, h], [0, h]] : [[0, 0], [w + k, 0], [w, h], [-k, h]];
      const poly = document.createElementNS(NS, "polygon");
      poly.setAttribute("points", pts.map(p => p.join(",")).join(" "));
      let fill = value || "transparent";
      if (layer.fill2) {
        const id = "gfxg" + (++gradN), g = document.createElementNS(NS, "linearGradient"), rad = ((+layer.gradAngle || 90) - 90) * Math.PI / 180;
        g.setAttribute("id", id);
        g.setAttribute("x1", 0.5 - Math.cos(rad) / 2); g.setAttribute("y1", 0.5 - Math.sin(rad) / 2);
        g.setAttribute("x2", 0.5 + Math.cos(rad) / 2); g.setAttribute("y2", 0.5 + Math.sin(rad) / 2);
        for (const [off, c] of [[0, fill], [1, colourOf(layer.fill2)]]) {
          const st = document.createElementNS(NS, "stop");
          st.setAttribute("offset", off); st.setAttribute("stop-color", c);
          g.appendChild(st);
        }
        const defs = document.createElementNS(NS, "defs");
        defs.appendChild(g); svg.appendChild(defs);
        fill = `url(#${id})`;
      }
      poly.setAttribute("fill", fill);
      if (sw) { poly.setAttribute("stroke", stroke); poly.setAttribute("stroke-width", sw); poly.setAttribute("stroke-linejoin", "round"); }
      svg.appendChild(poly);
      const box = el("div", "gfx-rect");
      box.appendChild(svg);
      return box;
    }
    const r = Array.isArray(layer.radii) ? layer.radii.map(n => (+n || 0) + "px").join(" ") : (layer.radius || 0) + "px";
    return el("div", "gfx-rect", {
      background: paintOf(layer, value), borderRadius: shape === "ellipse" ? "50%" : r,
      border: sw ? `${sw}px solid ${stroke}` : "none", boxSizing: "border-box",
    });
  }
  // --- design tools: vector paths, flips, effects and masks -------------------------
  // (the same block is in the GFX Engine's and HUD Builder's runtime.js)
  // As in Figma and Photoshop: a pen-tool path (layer.type "path"), flipped
  // layers (flipX / flipY), effects (layer.fx: drop shadow, inner glow, layer
  // blur, background blur), a layer mask (the picture layer.mask, inverted
  // with maskInvert; a fade, layer.fade) and clipping masks (layer.clipBelow:
  // shown only inside the shape of the layer under it, Photoshop's Alt-click;
  // that layer's maskOnly: it isn't drawn itself, Figma's "Use as mask").
  // All of it plain CSS and SVG, so OBS's browser source draws it.
  const SVGNS = "http://www.w3.org/2000/svg";
  const paintIn = v => (hasTokens(v) ? GFX.resolve(v).trim() : String(v || "")) || "";
  // A path's points: {x, y, ix, iy, ox, oy} (the handles in and out, where
  // there are any), in a box of layer.vw x layer.vh (stretched to the layer's).
  GFX.pathD = function (pts, closed) {
    if (!Array.isArray(pts) || !pts.length) return "";
    const n = v => Math.round(v * 100) / 100;
    const seg = (a, b) => (a.ox == null && b.ix == null) ? ` L${n(b.x)} ${n(b.y)}`
      : ` C${n(a.ox ?? a.x)} ${n(a.oy ?? a.y)} ${n(b.ix ?? b.x)} ${n(b.iy ?? b.y)} ${n(b.x)} ${n(b.y)}`;
    let d = `M${n(pts[0].x)} ${n(pts[0].y)}`;
    for (let i = 1; i < pts.length; i++) d += seg(pts[i - 1], pts[i]);
    if (closed && pts.length > 2) d += seg(pts[pts.length - 1], pts[0]) + " Z";
    return d;
  };
  let svgN = 0;
  function gradientDef(svg, layer, first) {
    const id = "gfxp" + (++svgN), g = document.createElementNS(SVGNS, "linearGradient"), rad = ((+layer.gradAngle || 90) - 90) * Math.PI / 180;
    g.setAttribute("id", id);
    g.setAttribute("x1", 0.5 - Math.cos(rad) / 2); g.setAttribute("y1", 0.5 - Math.sin(rad) / 2);
    g.setAttribute("x2", 0.5 + Math.cos(rad) / 2); g.setAttribute("y2", 0.5 + Math.sin(rad) / 2);
    for (const [off, c] of [[0, first], [1, paintIn(layer.fill2) || "transparent"]]) {
      const st = document.createElementNS(SVGNS, "stop");
      st.setAttribute("offset", off); st.setAttribute("stop-color", c);
      g.appendChild(st);
    }
    const defs = document.createElementNS(SVGNS, "defs");
    defs.appendChild(g); svg.appendChild(defs);
    return `url(#${id})`;
  }
  function pathBox(layer, value) {
    const box = el("div", "gfx-rect");
    const vw = +layer.vw || layer.w || 1, vh = +layer.vh || layer.h || 1;
    const svg = document.createElementNS(SVGNS, "svg");
    svg.setAttribute("viewBox", `0 0 ${vw} ${vh}`);
    svg.setAttribute("preserveAspectRatio", "none");
    Object.assign(svg.style, { position: "absolute", left: 0, top: 0, width: "100%", height: "100%", overflow: "visible" });
    const p = document.createElementNS(SVGNS, "path");
    p.setAttribute("d", GFX.pathD(layer.points, layer.closed));
    let fill = value || "none";
    if (fill !== "none" && layer.fill2) fill = gradientDef(svg, layer, fill);
    p.setAttribute("fill", fill);
    p.setAttribute("fill-rule", layer.evenodd ? "evenodd" : "nonzero");
    const sw = +layer.strokeWidth || 0;
    if (sw) {
      p.setAttribute("stroke", paintIn(layer.stroke) || "#ffffff");
      p.setAttribute("stroke-width", sw);
      p.setAttribute("vector-effect", "non-scaling-stroke");
      p.setAttribute("stroke-linejoin", layer.join || "round");
      p.setAttribute("stroke-linecap", layer.cap || "round");
    }
    svg.appendChild(p);
    box.appendChild(svg);
    return box;
  }
  GFX.blendModes = ["normal", "multiply", "screen", "overlay", "darken", "lighten", "color-dodge", "color-burn",
    "hard-light", "soft-light", "difference", "exclusion", "hue", "saturation", "color", "luminosity", "plus-lighter"];
  // Flips, effects and the layer's own mask, on its content and inner box.
  function design(layer, inner, content) {
    if (layer.flipX || layer.flipY) content.style.scale = `${layer.flipX ? -1 : 1} ${layer.flipY ? -1 : 1}`;
    const filters = [], shadows = [];
    for (const f of Array.isArray(layer.fx) ? layer.fx : []) {
      if (!f || f.off) continue;
      const c = paintIn(f.color) || "rgba(0,0,0,.5)";
      if (f.type === "shadow") filters.push(`drop-shadow(${+f.x || 0}px ${+f.y || 0}px ${Math.max(0, +f.blur || 0)}px ${c})`);
      else if (f.type === "glow") filters.push(`drop-shadow(0 0 ${Math.max(0, +f.blur || 0)}px ${c})`);
      else if (f.type === "blur" && +f.blur > 0) filters.push(`blur(${+f.blur}px)`);
      else if (f.type === "bgblur" && +f.blur > 0) content.style.backdropFilter = content.style.webkitBackdropFilter = `blur(${+f.blur}px)`;
      else if (f.type === "inner") shadows.push(`inset ${+f.x || 0}px ${+f.y || 0}px ${Math.max(0, +f.blur || 0)}px ${+f.spread || 0}px ${c}`);
    }
    if (filters.length) content.style.filter = [content.style.filter, ...filters].filter(Boolean).join(" ");
    if (shadows.length) content.style.boxShadow = shadows.join(", ");
    // The layer mask: the picture (white / opaque shows), turned inside out, and a fade.
    const fade = layer.fade && typeof layer.fade === "object"
      ? `linear-gradient(${+layer.fade.angle || 0}deg, #000 ${+layer.fade.start || 0}%, transparent ${layer.fade.end == null ? 100 : +layer.fade.end}%)` : "";
    if (!fade && !layer.maskInvert) {
      if (layer.mask && !inner.style.webkitMaskImage && !inner.style.maskImage) {
        const m = `url("${url(encodeURI(layer.mask))}")`;
        Object.assign(inner.style, { webkitMaskImage: m, maskImage: m, webkitMaskSize: "100% 100%", maskSize: "100% 100%",
          webkitMaskRepeat: "no-repeat", maskRepeat: "no-repeat" });
      }
      return;
    }
    const imgs = [], sizes = [], webkitOps = [], ops = [];
    if (fade) { imgs.push(fade); sizes.push("100% 100%"); webkitOps.push("source-in"); ops.push("intersect"); }
    if (layer.mask) {
      const m = `url("${url(encodeURI(layer.mask))}")`;
      if (layer.maskInvert) { imgs.push("linear-gradient(#000,#000)"); sizes.push("100% 100%"); webkitOps.push("xor"); ops.push("exclude"); }
      imgs.push(m); sizes.push("100% 100%"); webkitOps.push("source-over"); ops.push("add");
    } else webkitOps[webkitOps.length - 1] = "source-over";
    Object.assign(inner.style, { webkitMaskImage: imgs.join(", "), maskImage: imgs.join(", "), webkitMaskSize: sizes.join(", "), maskSize: sizes.join(", "),
      webkitMaskRepeat: "no-repeat", maskRepeat: "no-repeat", webkitMaskComposite: webkitOps.join(", "), maskComposite: ops.join(", ") });
  }
  // Clipping masks: each layer with clipBelow shows only inside the layer
  // under it that isn't clipped itself (its "base"): a path's, shape's or
  // picture's own shape, else its box. The mask sits on the layer's outer box,
  // so its own In and Out play inside the base (text sliding out from behind a bar).
  const natural = new Map();   // picture address -> [w, h] (or a promise)
  function sizeOf(src, done) {
    const got = natural.get(src);
    if (Array.isArray(got)) return got;
    if (!got) {
      const img = new Image();
      natural.set(src, img);
      img.onload = () => { natural.set(src, [img.naturalWidth, img.naturalHeight]); done(); };
      img.onerror = () => natural.set(src, [0, 0]);
      img.src = src;
    }
    return null;
  }
  function baseShape(B) {
    // The base's shape in the graphic's pixels, as SVG.
    const cx = B.x + B.w / 2, cy = B.y + B.h / 2;
    const t = B.rotation || B.flipX || B.flipY ? ` transform="${B.rotation ? `rotate(${+B.rotation} ${cx} ${cy}) ` : ""}` +
      (B.flipX || B.flipY ? `translate(${cx} ${cy}) scale(${B.flipX ? -1 : 1} ${B.flipY ? -1 : 1}) translate(${-cx} ${-cy})` : "") + `"` : "";
    if (B.type === "path" && Array.isArray(B.points) && B.points.length > 1) {
      const sx = B.w / (+B.vw || B.w || 1), sy = B.h / (+B.vh || B.h || 1), sw = +B.strokeWidth || 0;
      const stroke = sw ? ` stroke="#000" stroke-width="${sw}" vector-effect="non-scaling-stroke" stroke-linejoin="round"` : "";
      const fill = B.closed || paintIn(B.fill) ? "#000" : "none";
      return `<g${t}><path transform="translate(${B.x} ${B.y}) scale(${sx} ${sy})" d="${GFX.pathD(B.points, B.closed)}" fill="${fill}"${stroke}/></g>`;
    }
    if (B.type === "rect" && B.shape === "ellipse") return `<ellipse${t} cx="${B.x + B.w / 2}" cy="${B.y + B.h / 2}" rx="${B.w / 2}" ry="${B.h / 2}"/>`;
    if (B.type === "rect" && B.shape === "angled") {
      const k = +B.skew || 0, pts = k >= 0 ? [[k, 0], [B.w, 0], [B.w - k, B.h], [0, B.h]] : [[0, 0], [B.w + k, 0], [B.w, B.h], [-k, B.h]];
      return `<polygon${t} points="${pts.map(p => (B.x + p[0]) + "," + (B.y + p[1])).join(" ")}"/>`;
    }
    const r = B.type === "rect" ? (Array.isArray(B.radii) ? Math.max(...B.radii.map(n => +n || 0)) : +B.radius || 0) : 0;
    return `<rect${t} x="${B.x}" y="${B.y}" width="${B.w}" height="${B.h}" rx="${Math.min(r, B.w / 2, B.h / 2)}"/>`;
  }
  const MASK_KEYS = ["webkitMaskImage", "maskImage", "webkitMaskSize", "maskSize", "webkitMaskPosition", "maskPosition", "webkitMaskRepeat", "maskRepeat", "webkitMaskComposite", "maskComposite"];
  function setMask(L, m) {
    const sig = JSON.stringify(m || null);
    if (L._clipSig === sig) return;
    L._clipSig = sig;
    for (const k of MASK_KEYS) L.style[k] = "";
    if (!m) return;
    Object.assign(L.style, { webkitMaskImage: m.image, maskImage: m.image, webkitMaskSize: m.size, maskSize: m.size,
      webkitMaskPosition: m.pos, maskPosition: m.pos, webkitMaskRepeat: "no-repeat", maskRepeat: "no-repeat" });
    if (m.comp) { L.style.webkitMaskComposite = m.comp[0]; L.style.maskComposite = m.comp[1]; }
  }
  function clipMasks(root) {
    let base = null, baseEl = null;
    for (const L of root.children) {
      const C = L._layer;
      if (!C) continue;
      if (C.maskOnly) L.style.opacity = 0;
      if (!C.clipBelow) { base = C; baseEl = L; setMask(L, null); continue; }
      if (!base) { setMask(L, null); continue; }
      // (a hidden base hides what's clipped to it, as in Photoshop)
      if (baseEl.style.display === "none" || (base.visible === false && !(root._opts || {}).showHidden)) { setMask(L, { image: "linear-gradient(transparent,transparent)", size: "100% 100%", pos: "0 0" }); continue; }
      const B = base, src = B.type === "image" && baseEl._value && !/^\{\{/.test(baseEl._value) ? url(encodeURI(baseEl._value)) : "";
      if (src && !B.rotation && !C.rotation && !B.flipX && !B.flipY) {
        // A picture: its own alpha, where it's drawn in its box.
        let r = [B.x, B.y, B.w, B.h];
        if (B.fit !== "fill") {
          const n = sizeOf(src, () => clipMasks(root));
          if (!n) { setMask(L, { image: "linear-gradient(transparent,transparent)", size: "100% 100%", pos: "0 0" }); continue; }
          if (n[0] && n[1]) {
            const k = (B.fit === "cover" ? Math.max : Math.min)(B.w / n[0], B.h / n[1]), w = n[0] * k, h = n[1] * k;
            const ax = B.position === "left" ? 0 : B.position === "right" ? 1 : 0.5, ay = B.position === "top" ? 0 : B.position === "bottom" ? 1 : 0.5;
            r = [B.x + (B.w - w) * ax, B.y + (B.h - h) * ay, w, h];
            if (B.fit === "cover") {
              // (cropped to its box: the box's part of the picture)
              const svg = `<svg xmlns="${SVGNS}" viewBox="${C.x} ${C.y} ${C.w} ${C.h}" preserveAspectRatio="none"><rect x="${B.x}" y="${B.y}" width="${B.w}" height="${B.h}"/></svg>`;
              setMask(L, { image: `url("${src}"), url("data:image/svg+xml,${encodeURIComponent(svg)}")`, size: `${w}px ${h}px, 100% 100%`,
                pos: `${r[0] - C.x}px ${r[1] - C.y}px, 0 0`, comp: ["source-in", "intersect"] });
              continue;
            }
          }
        }
        setMask(L, { image: `url("${src}")`, size: `${r[2]}px ${r[3]}px`, pos: `${r[0] - C.x}px ${r[1] - C.y}px` });
        continue;
      }
      // Anything else: its shape (a path, an ellipse...) or its box, drawn in
      // the clipped layer's own box (turned back if that box is turned).
      const t = C.rotation ? ` transform="rotate(${-C.rotation} ${C.x + C.w / 2} ${C.y + C.h / 2})"` : "";
      const svg = `<svg xmlns="${SVGNS}" viewBox="${C.x} ${C.y} ${Math.max(1, C.w)} ${Math.max(1, C.h)}" preserveAspectRatio="none"><g${t}>${baseShape(B)}</g></svg>`;
      setMask(L, { image: `url("data:image/svg+xml,${encodeURIComponent(svg)}")`, size: "100% 100%", pos: "0 0" });
    }
  }
  GFX.clipMasks = clipMasks;

  function buildLayer(layer, values, opts) {
    const value = GFX.content(layer, values);
    const outer = el("div", "gfx-L", {
      left: layer.x + "px", top: layer.y + "px", width: layer.w + "px", height: layer.h + "px",
      opacity: layer.opacity == null ? 1 : layer.opacity,
      transform: layer.rotation ? `rotate(${layer.rotation}deg)` : "",
      mixBlendMode: layer.blend && layer.blend !== "normal" ? layer.blend : "",
    });
    outer.dataset.id = layer.id;
    if (layer.show && !opts.showHidden && !showing(layer)) outer.style.display = "none";
    const inner = el("div", "gfx-A");
    if (layer.mask) {
      // Shown only where a picture is (its alpha, stretched over the layer's box):
      // the background loop in the shape of a bug's boxes.
      const m = `url("${url(encodeURI(layer.mask))}")`;
      Object.assign(inner.style, { webkitMaskImage: m, maskImage: m, webkitMaskSize: "100% 100%", maskSize: "100% 100%",
        webkitMaskRepeat: "no-repeat", maskRepeat: "no-repeat" });
    }
    const content = buildContent(layer, value, opts);
    // Zoomed in (a number, or from the data: {{Global!Bug loop zoom}}), around the middle, kept in the layer's box.
    const zoom = layer.zoom == null ? 1 : +GFX.resolve(String(layer.zoom)) || 1;
    if (zoom !== 1) { inner.style.overflow = "hidden"; content.style.transform = `scale(${zoom})`; content.style.transformOrigin = "50% 50%"; }
    design(layer, inner, content);
    inner.appendChild(content);
    outer.appendChild(inner);
    spin(content, layer, opts);
    outer._value = value;
    outer._extra = extraOf(layer);
    outer._layer = layer;
    outer._sig = JSON.stringify(layer);
    outer._edit = !!opts.showHidden;
    if (layer.move || layer.recolor || layer.meter || hasTokens(layer.color)) restyle(outer);
    if (layer.when && !opts.showHidden) toggle(outer, true);
    return outer;
  }

  // Each team's colour in a graphic ({{Global!Left color}}, {{Desk!Right color}})
  // is its primary or its secondary colour, as picked for that graphic in
  // Control (Global's "Team colours" table, by graphic id): the graphic's
  // layers ask for {{Global!Left color@<id>}}, which token() looks up. Not in
  // Composer (the design as it is).
  const TEAM_COLOUR = /\{\{\s*(Global|Desk)\s*!\s*(Left|Right) colou?r\s*\}\}/gi;
  const teamColouredCache = new WeakMap();
  GFX.teamColoured = function (comp) {
    if (!comp || !comp.id || !Array.isArray(comp.layers)) return comp;
    const hit = teamColouredCache.get(comp);
    if (hit) return hit;
    const id = String(comp.id);
    const swap = v => typeof v === "string" ? v.replace(TEAM_COLOUR, (_, src, side) => `{{${src}!${side} color@${id}}}`)
      : Array.isArray(v) ? v.map(swap) : v && typeof v === "object" ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, swap(x)])) : v;
    let out = comp;
    const text = JSON.stringify(comp.layers);
    TEAM_COLOUR.lastIndex = 0;
    if (TEAM_COLOUR.test(text) || comp.layers.some(l => l.type === "gameflow")) {
      TEAM_COLOUR.lastIndex = 0;
      out = Object.assign({}, comp, { layers: comp.layers.map(l => {
        const n = swap(l);
        // (Game flow's own default colours are the teams')
        if (l.type === "gameflow") { n.leftColor = n.leftColor || `{{Global!Left color@${id}}}`; n.rightColor = n.rightColor || `{{Global!Right color@${id}}}`; }
        return n;
      }) });
    }
    TEAM_COLOUR.lastIndex = 0;
    teamColouredCache.set(comp, out);
    return out;
  };

  // A graphic's element. opts: {still: no playing media (thumbnails),
  // muted, showHidden: include hidden layers (Composer)}.
  GFX.buildComp = function (comp, values, opts) {
    opts = opts || {};
    if (!opts.showHidden) comp = GFX.teamColoured(comp);
    const root = el("div", "gfx-comp");
    root.dataset.comp = comp.id;
    root.style.zIndex = 10 + (comp.layer || 0);
    for (const layer of comp.layers || []) {
      if (layer.visible === false && !opts.showHidden) continue;
      const L = buildLayer(layer, values, opts);
      if (layer.visible === false) L.style.visibility = "hidden";
      root.appendChild(L);
    }
    root._comp = comp;
    root._values = values;
    root._opts = opts;
    clipMasks(root);
    return root;
  };

  // New values (or an edited graphic) for a graphic already showing:
  // only the layers that change are rebuilt.
  GFX.updateComp = function (root, comp, values) {
    const opts = root._opts || {};
    if (!opts.showHidden) comp = GFX.teamColoured(comp);
    const existing = new Map([...root.children].map(c => [c.dataset.id, c]));
    const wanted = (comp.layers || []).filter(l => l.visible !== false || opts.showHidden);
    let prev = null;
    for (const layer of wanted) {
      let L = existing.get(layer.id);
      const value = GFX.content(layer, values);
      if (!L || L._sig !== JSON.stringify(layer) || L._value !== value || L._extra !== extraOf(layer)) {
        const fresh = buildLayer(layer, values, opts);
        if (layer.visible === false) fresh.style.visibility = "hidden";
        // (a rule's layer rebuilt with new data: it carries on from where it was)
        if (L && layer.when && !opts.showHidden && L._on !== fresh._on) { fresh._on = L._on; fresh.style.visibility = L.style.visibility; fresh.style.opacity = L.style.opacity; toggle(fresh); }
        if (L) { destroy(L); L.replaceWith(fresh); } else root.insertBefore(fresh, prev ? prev.nextSibling : root.firstChild);
        L = fresh;
      } else if (L.previousSibling !== prev && prev !== L) {
        root.insertBefore(L, prev ? prev.nextSibling : root.firstChild);
      }
      existing.delete(layer.id);
      prev = L;
    }
    for (const L of existing.values()) { destroy(L); L.remove(); }
    clipMasks(root);
    root._comp = comp;
    root._values = values;
    root.style.zIndex = 10 + (comp.layer || 0);
  };

  function destroy(node) {
    node.querySelectorAll(".gfx-media").forEach(m => {
      if (m._lottie) m._lottie.destroy();
      if (m.tagName === "VIDEO") { m.pause(); m.removeAttribute("src"); m.load(); }
    });
  }
  GFX.destroy = destroy;

  // --- animation -----------------------------------------------------------
  const EASE = "cubic-bezier(.2,.8,.2,1)";
  const EASE_OUT = "cubic-bezier(.6,0,.8,.3)";
  // Keyframes for an animation coming in (reversed for going out).
  function frames(type, layer) {
    const d = Math.max(40, Math.min(240, (layer.w || 300) * 0.15));
    const dv = Math.max(30, Math.min(160, (layer.h || 100) * 0.5));
    switch (type) {
      case "fade": return [{ opacity: 0 }, { opacity: 1 }];
      case "slide-left": return [{ opacity: 0, transform: `translateX(${d}px)` }, { opacity: 1, transform: "none" }];
      case "slide-right": return [{ opacity: 0, transform: `translateX(${-d}px)` }, { opacity: 1, transform: "none" }];
      case "slide-up": return [{ opacity: 0, transform: `translateY(${dv}px)` }, { opacity: 1, transform: "none" }];
      case "slide-down": return [{ opacity: 0, transform: `translateY(${-dv}px)` }, { opacity: 1, transform: "none" }];
      case "wipe-right": return [{ clipPath: "inset(0 100% 0 0)" }, { clipPath: "inset(0 0 0 0)" }];
      case "wipe-left": return [{ clipPath: "inset(0 0 0 100%)" }, { clipPath: "inset(0 0 0 0)" }];
      case "wipe-down": return [{ clipPath: "inset(0 0 100% 0)" }, { clipPath: "inset(0 0 0 0)" }];
      case "wipe-up": return [{ clipPath: "inset(100% 0 0 0)" }, { clipPath: "inset(0 0 0 0)" }];
      case "grow-x": return [{ transform: "scaleX(0)", transformOrigin: "0 50%" }, { transform: "scaleX(1)", transformOrigin: "0 50%" }];
      case "grow-y": return [{ transform: "scaleY(0)", transformOrigin: "50% 100%" }, { transform: "scaleY(1)", transformOrigin: "50% 100%" }];
      case "scale": return [{ opacity: 0, transform: "scale(.85)" }, { opacity: 1, transform: "none" }];
      case "pop": return [{ opacity: 0, transform: "scale(.6)" }, { opacity: 1, transform: "scale(1.06)", offset: .7 }, { opacity: 1, transform: "none" }];
      case "blur": return [{ opacity: 0, filter: "blur(20px)" }, { opacity: 1, filter: "blur(0)" }];
      // From off the screen (a whole screen away, so every layer of a group
      // travels together and lands where it was put).
      case "fly-up": return [{ transform: `translateY(${GFX.H}px)` }, { transform: "none" }];
      case "fly-down": return [{ transform: `translateY(${-GFX.H}px)` }, { transform: "none" }];
      case "fly-left": return [{ transform: `translateX(${GFX.W}px)` }, { transform: "none" }];
      case "fly-right": return [{ transform: `translateX(${-GFX.W}px)` }, { transform: "none" }];
      default: return null;
    }
  }
  GFX.animTypes = ["none", "fade", "slide-left", "slide-right", "slide-up", "slide-down", "wipe-right", "wipe-left",
    "wipe-down", "wipe-up", "grow-x", "grow-y", "scale", "pop", "blur", "fly-up", "fly-down", "fly-left", "fly-right"];

  // Plays a graphic's layers in (or out), `wait` ms from now. Resolves when done.
  GFX.play = function (root, dir, wait) {
    const runs = [];
    for (const L of root.children) {
      const layer = L._layer;
      const a = (layer && layer.anim && layer.anim[dir]) || { type: "fade", dur: 300, delay: 0 };
      const f = frames(a.type, layer || {});
      const inner = L.firstChild;
      if (!f || !inner) { if (dir === "out") inner && (inner.style.opacity = 0); continue; }
      const anim = inner.animate(dir === "in" ? f : f.slice().reverse(), {
        duration: Math.max(1, +a.dur || 300), delay: Math.max(0, +a.delay || 0) + Math.max(0, wait || 0),
        easing: a.ease || (dir === "in" ? EASE : EASE_OUT), fill: "both" });
      runs.push(anim.finished.catch(() => {}));
    }
    return Promise.all(runs);
  };
  GFX.finish = root => root.querySelectorAll(".gfx-A").forEach(a => a.getAnimations().forEach(x => { try { x.finish(); } catch (e) { x.cancel(); } }));

  // --- a bus: the graphics on Program or Preview, kept in step with the engine --
  //
  // opts: {bus: "program" | "preview", comp: one graphic only, monitor: muted,
  //        stingers: play stinger videos (default: yes, except one-graphic outputs)}
  const KIND_RANK = { board: 0, overlay: 1, "lower third": 2 };
  GFX.Bus = class Bus {
    constructor(stage, opts) {
      this.stage = stage;
      this.opts = Object.assign({ bus: "program" }, opts || {});
      this.scene = el("div", "gfx-scene");
      stage.appendChild(this.scene);
      this.shown = new Map();     // comp id -> element
      this.leaving = new Set();
      this.seen = null;            // {rev, take, seq}
      this.stingers = new Map();   // src -> <video>, ready to go
      this.cleanup = [];
    }

    // A graphic's own output that's switched on (Outputs) always shows it,
    // with what it shows on Program (or else on Preview); switched off, nothing.
    always(state) {
      return !!this.opts.comp && ((state.global || {}).outputs_on || []).includes(this.opts.comp);
    }

    wanted(state) {
      const bus = state.live[this.opts.bus] || { on: [], values: {} };
      let on = bus.on || [];
      const comps = new Map(state.project.compositions.map(c => [c.id, c]));
      if (this.opts.comp) {
        const id = this.opts.comp, pg = state.live.program || {}, pv = state.live.preview || {};
        const values = (pg.values || {})[id] || (pv.values || {})[id] || {};
        return { ids: this.always(state) && comps.has(id) ? [id] : [], comps, values: { [id]: values } };
      }
      return { ids: on.filter(id => comps.has(id)), comps, values: bus.values || {} };
    }

    apply(state) {
      // (nothing it shows changed: nothing to do)
      const sig = [state.project, state.live, state.global, state.data, state.fonts];
      if (this.sig && sig.every((v, i) => v === this.sig[i])) return;
      this.sig = sig;
      GFX.loadFonts(state.fonts);
      this.preload(state.project.transitions || []);
      this.warmUp(state);
      const want = this.wanted(state);
      const bus = state.live[this.opts.bus] || {};
      const take = (state.live.take || {}).seq || 0;
      const first = !this.seen;
      const tookNow = !first && this.opts.bus === "program" && take !== this.seen.take;
      const t = (state.live.take || {}).transition || { type: "cut" };
      this.seen = { rev: state.rev, take, seq: bus.seq };
      if (tookNow) {
        // (one graphic's own output doesn't follow takes: it's on while switched on)
        if (!this.opts.comp) return this.transition(want, t, state);
      }
      return this.sync(want, first ? "cut" : this.opts.bus === "preview" ? "cut" : "update");
    }

    // Shows exactly `want`: new graphics in (with mode's effect), gone ones out,
    // the rest updated in place.
    sync(want, mode, t) {
      t = t || {};
      const ids = new Set(want.ids);
      for (const [id, root] of this.shown) {
        if (!ids.has(id)) {
          this.shown.delete(id);
          // (under a stinger: gone at once, it's covered)
          this.out(root, t.animAt ? "cut" : mode, t);
        } else {
          GFX.updateComp(root, want.comps.get(id), want.values[id] || {});
        }
      }
      for (const id of want.ids) {
        if (this.shown.has(id)) continue;
        const root = GFX.buildComp(want.comps.get(id), want.values[id] || {}, { muted: this.opts.monitor });
        this.scene.appendChild(root);
        this.shown.set(id, root);
        // Played in once its pictures are decoded, so it never comes in half drawn.
        root.style.visibility = "hidden";
        GFX.ready(root, 400).then(() => {
          if (this.shown.get(id) !== root) return;
          root.style.visibility = "";
          this.in(root, mode, t);
        });
      }
      // Stacking: the graphic's "layer" setting, then its kind (full-page
      // boards at the back, overlays over them, lower thirds in front), then
      // its place in the list.
      want.ids.forEach((id, i) => {
        const root = this.shown.get(id), comp = want.comps.get(id);
        if (root) root.style.zIndex = 10 + (comp.layer || 0) * 1000 + (KIND_RANK[comp.kind] ?? 1) * 300 + i;
      });
    }

    in(root, mode, t) {
      if (mode === "animate") GFX.play(root, "in", t.animAt ? t.animAt - performance.now() : 0);
      else if (mode === "fade") root.animate([{ opacity: 0 }, { opacity: 1 }], { duration: t.dur || 500, easing: "linear" });
      else if (mode === "wipe") root.animate(wipe(t.direction, true), { duration: t.dur || 600, easing: EASE });
      requestAnimationFrame(() => root.querySelectorAll(".gfx-text").forEach(fit));
    }

    out(root, mode, t) {
      let done;
      this.leaving.add(root);
      if (mode === "animate") done = GFX.play(root, "out");
      else if (mode === "fade") done = root.animate([{ opacity: 1 }, { opacity: 0 }], { duration: t.dur || 500, easing: "linear", fill: "forwards" }).finished;
      else if (mode === "wipe") done = root.animate(wipe(t.direction, false), { duration: t.dur || 600, easing: EASE, fill: "forwards" }).finished;
      else done = Promise.resolve();
      done.catch(() => {}).then(() => { this.leaving.delete(root); destroy(root); root.remove(); });
    }

    // Ends whatever transition is still playing, at once.
    hurry() {
      for (const fn of this.cleanup.splice(0)) fn();
      for (const root of this.leaving) { destroy(root); root.remove(); }
      this.leaving.clear();
      for (const root of this.shown.values()) { root.getAnimations().forEach(a => a.finish()); GFX.finish(root); }
    }

    transition(want, t, state) {
      this.hurry();
      switch (t.type) {
        case "cut": return this.sync(want, "cut");
        case "fade": return this.sync(want, "fade", t);
        case "wipe": return this.sync(want, "wipe", t);
        case "animate": return this.sync(want, "animate", t);
        case "dip": {
          const cover = el("div", "gfx-cover", { background: t.color || "#000", opacity: 0 });
          this.stage.appendChild(cover);
          const half = (t.dur || 800) / 2;
          const a = cover.animate([{ opacity: 0 }, { opacity: 1 }], { duration: half, fill: "forwards" });
          const end = () => { cover.remove(); };
          this.cleanup.push(() => { this.sync(want, "cut"); end(); });
          a.finished.then(() => {
            this.cleanup = this.cleanup.filter(f => f !== end);
            this.sync(want, "cut");
            cover.animate([{ opacity: 1 }, { opacity: 0 }], { duration: half, fill: "forwards" }).finished.then(end, end);
          }, () => {});
          return;
        }
        case "stinger": return this.stinger(want, t, +state.project.stinger_anim_delay || 0);
        case "delay": {
          const timer = setTimeout(() => this.sync(want, "cut"), t.ms || 0);
          this.cleanup.push(() => { clearTimeout(timer); this.sync(want, "cut"); });
          return;
        }
        default: return this.sync(want, "cut");
      }
    }

    // animDelay: the new graphics come in under the stinger and play their
    // intro animations this long (ms) after the TAKE, once it has cleared
    // (0: they just cut in).
    stinger(want, t, animDelay) {
      if (!t.src) return this.sync(want, "cut");
      const animAt = performance.now() + animDelay;
      const v = this.stingerVideo(t.src);
      v.muted = !!this.opts.monitor || t.audio === false;
      v.volume = t.volume == null ? 1 : +t.volume;
      // (it was put back to the start when it last ended: no seek on the button)
      if (v.currentTime) v.currentTime = 0;
      v.style.visibility = "visible";
      let swapped = false;
      const q0 = v.getVideoPlaybackQuality ? v.getVideoPlaybackQuality() : null;
      const report = () => {
        // (how smoothly it played, in the engine's log: Program outputs, not the control panel's monitors)
        if (!q0 || this.opts.monitor || this.opts.comp || window.GFX_EXPORT) return;
        const q = v.getVideoPlaybackQuality();
        const total = q.totalVideoFrames - q0.totalVideoFrames, dropped = q.droppedVideoFrames - q0.droppedVideoFrames;
        if (total > 0) fetch(url("api/stinger-played"), { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name: t.name || t.src, total, dropped }) }).catch(() => {});
      };
      const swap = () => { if (!swapped) { swapped = true; animDelay > 0 ? this.sync(want, "animate", { animAt }) : this.sync(want, "cut"); } };
      const cutAt = Math.max(0, +t.cut || 0) / 1000;
      const hide = () => {
        v.pause(); v.style.visibility = "hidden"; v.removeEventListener("timeupdate", tick);
        // (back to the start now, ready for the next take)
        v.currentTime = 0;
      };
      const tick = () => { if (v.currentTime >= cutAt) swap(); };
      // timeupdate fires only ~4 times a second: a timer catches the cut on time.
      const timer = setTimeout(swap, cutAt * 1000 + 30);
      v.addEventListener("timeupdate", tick);
      v.onended = () => { swap(); report(); hide(); };
      this.cleanup.push(() => { clearTimeout(timer); swap(); hide(); });
      const started = v.play();
      if (started) started.catch(() => { v.muted = true; v.play().catch(() => { clearTimeout(timer); swap(); hide(); }); });
    }

    stingerVideo(src) {
      let v = this.stingers.get(src);
      if (!v) {
        v = el("video", "gfx-stinger");
        v.src = url(encodeURI(src));
        v.preload = "auto";
        v.playsInline = true;
        v.muted = true;
        this.stage.appendChild(v);
        this.stingers.set(src, v);
      }
      return v;
    }

    // The pictures of every graphic that could go on air, ready before the take
    // (on Program; a graphic's own output: its pictures).
    warmUp(state) {
      if (this.opts.bus !== "program" || this.warmed === state.project && this.warmedData === state.data && this.warmedLive === state.live) return;
      this.warmed = state.project; this.warmedData = state.data; this.warmedLive = state.live;
      const live = state.live || {}, pg = live.program || {}, pv = live.preview || {};
      const comps = state.project.compositions.filter(c => !this.opts.comp || c.id === this.opts.comp);
      const go = () => { this.warmTimer = null; this.warmAt = performance.now(); GFX.warm(comps, id => Object.assign({}, (pv.values || {})[id], (pg.values || {})[id])); };
      // (the game's data changes many times a second: looked at again every few seconds at most)
      if (this.warmTimer) clearTimeout(this.warmTimer);
      const wait = this.warmAt == null ? 0 : Math.max(250, 3000 - (performance.now() - this.warmAt));
      this.warmTimer = setTimeout(() => (window.requestIdleCallback || setTimeout)(go, { timeout: 1000 }), wait);
    }

    // Stinger videos load before they're needed, so they start on the button.
    preload(transitions) {
      if (this.opts.bus !== "program" || (this.opts.comp && !this.opts.stingers)) return;
      for (const t of transitions) if (t.type === "stinger" && t.src && t.enabled !== false) this.stingerVideo(t.src);
    }
  };

  function wipe(direction, entering) {
    const from = { left: "inset(0 0 0 100%)", right: "inset(0 100% 0 0)", up: "inset(100% 0 0 0)", down: "inset(0 0 100% 0)" }[direction || "left"];
    const to = { left: "inset(0 100% 0 0)", right: "inset(0 0 0 100%)", up: "inset(0 0 100% 0)", down: "inset(100% 0 0 0)" }[direction || "left"];
    return entering ? [{ clipPath: from }, { clipPath: "inset(0 0 0 0)" }] : [{ clipPath: "inset(0 0 0 0)" }, { clipPath: to }];
  }

  // --- styles ---------------------------------------------------------------
  const css = document.createElement("style");
  css.textContent = `
    .gfx-stage{position:relative;width:${W}px;height:${H}px;overflow:hidden}
    .gfx-scene,.gfx-comp{position:absolute;inset:0;pointer-events:none}
    .gfx-L{position:absolute;box-sizing:border-box}
    .gfx-A{position:absolute;inset:0}
    .gfx-media{position:absolute;inset:0;width:100%;height:100%;display:block}
    .gfx-rect{position:absolute;inset:0;box-sizing:border-box}
    .gfx-text{position:absolute;inset:0;display:flex;white-space:pre;overflow:visible}
    .gfx-t{display:inline-block;max-width:none}
    .gfx-scroll{overflow:hidden}
    .gfx-scroll .gfx-t{display:flex;white-space:pre}
    .gfx-tick{display:inline-flex;align-items:center}
    .gfx-media.gfx-strip{display:flex;align-items:center;justify-content:center}
    .gfx-strip img{min-width:0;flex:0 1 auto}
    .gfx-icon{display:inline-block;height:.72em;width:auto;margin-right:.32em;vertical-align:baseline;border-radius:.06em}
    .gfx-div{display:inline-block;height:1.05em;flex:0 0 auto}
    .gfx-tick{padding-right:1.5em}
    .gfx-bl{display:inline-block;width:0;height:0;vertical-align:baseline}
    .gfx-rot{overflow:visible}
    .gfx-rot-img{position:absolute;inset:0;width:100%;height:100%;display:block}
    .gfx-rot-bar{position:absolute;left:0;right:0;bottom:-8px;height:3px;background:currentColor;color:#f5c518;transform-origin:0 50%;opacity:.85}
    .gfx-bracket{overflow:visible}
    .gfx-gameflow{overflow:visible}
    .gfx-bk-slot{position:absolute;box-sizing:border-box;overflow:hidden;transition:opacity .4s}
    .gfx-bk-logo{position:absolute;object-fit:contain}
    .gfx-bk-name{position:absolute;top:0;bottom:0;display:flex;align-items:center;white-space:nowrap;text-transform:uppercase;letter-spacing:-.01em;overflow:hidden}
    .gfx-bk-score{position:absolute;right:0;top:0;bottom:0;background:#000;display:flex;align-items:center;justify-content:center}
    .gfx-bk-label{position:absolute;display:flex;align-items:center;white-space:nowrap;text-transform:uppercase;letter-spacing:.04em}
    .gfx-bk-champ{position:absolute;box-sizing:border-box;border-style:solid}
    .gfx-cover{position:absolute;inset:0;z-index:9000}
    .gfx-stinger{position:absolute;inset:0;width:100%;height:100%;z-index:9500;visibility:hidden;object-fit:cover;pointer-events:none}
  `;
  document.head.appendChild(css);
})();
