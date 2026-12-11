// The scoreboard and bottom third (design/lol-hud-SCC27.psd): the artwork
// along the bottom (scoreboard, webcam spaces, sponsor holder, minimap
// frame) and, for each player, champion, ultimate, items, trinket, summoner
// spells (with their cooldowns and the ult's, off the spectator side bars;
// cooldowns.py), keystone, role, level / health / mana bars, name, CS, KDA and
// vision score, with the gold difference between the laners in the middle.
// Positions come from the PSD (tools/scoreboard_from_psd.py ->
// assets/scoreboard/layout.json). Drawn under the webcams.
//
// The lined frames round the champion info and the minimap play the HUD's
// background loop in their shape, tinted in that side's colour; the static
// lines stand in until there is one (overlay.html's setVideo drives them).
//
// Riot's live game data has no health, mana or other players' gold: health
// and mana come off the spectator side bars on the GFX PC's screen when they
// can be read (p.hp / p.mana, 0-1; sidebar.py), otherwise the bars are full
// and empty while a player is dead. The level bar fills to level 18, and gold
// is the HUD's estimate.
(function () {
  const BASE = "assets/scoreboard/";
  const layer = document.createElement("div");
  layer.id = "scoreboard";
  document.body.appendChild(layer);
  const style = document.createElement("style");
  style.textContent = `
    @font-face { font-family: "SCC Franklin Cond"; src: local("Franklin Gothic Medium Cond"), local("FranklinGothic-MediumCond"),
                 url("draft/saira-condensed.woff2") format("woff2"); font-weight: 100 900; }
    #scoreboard { position: absolute; left: 0; top: 0; width: 1920px; height: 1080px; pointer-events: none;
                  opacity: 0; transition: opacity .5s ease; font-family: "SCC Franklin Cond", "Saira Condensed", "Arial Narrow", sans-serif;
                  font-weight: 500; color: #fff; }
    #scoreboard.on { opacity: 1; }
    #scoreboard .frame { position: absolute; left: 0; width: 1920px; }
    #scoreboard .abs { position: absolute; overflow: hidden; }
    #scoreboard img.slot { position: absolute; object-fit: cover; display: block; }
    #scoreboard img.slot[src=""], #scoreboard img.slot:not([src]), #scoreboard img.slot.broken { display: none; }
    #scoreboard .champ.dead img { filter: grayscale(1) brightness(.45); }
    #scoreboard .champ .respawn { position: absolute; inset: 0; display: none; align-items: center; justify-content: center;
                                  font-size: 24px; font-weight: 700; text-shadow: 0 1px 3px #000; }
    #scoreboard .champ.dead .respawn { display: flex; }
    #scoreboard .champ .lvl { position: absolute; bottom: 0; min-width: 17px; height: 15px; padding: 0 2px; background: rgba(0,0,0,.8);
                              font-size: 12px; line-height: 15px; text-align: center; }
    #scoreboard .champ.left .lvl { right: 0; } #scoreboard .champ.right .lvl { left: 0; }
    #scoreboard img.ult { border-radius: 50%; }
    #scoreboard img.ult.locked { filter: grayscale(1) brightness(.5); }
    /* A cooldown: dark over the part still to come back, uncovered clockwise
       from 12 o'clock like the game's own, with the seconds left. */
    #scoreboard .cd { position: absolute; display: none; align-items: center; justify-content: center; overflow: hidden;
                      font-weight: 700; text-shadow: 0 1px 2px #000, 0 0 3px #000; line-height: 1; }
    #scoreboard .cd.on { display: flex; }
    #scoreboard .cd.ult { border-radius: 50%; }
    /* Health / mana / level bars: a dim track in the bar's colour shows the
       part that's gone, the fill has a slight top-to-bottom shade. */
    #scoreboard .track { position: absolute; border-radius: 1px; overflow: hidden; }
    #scoreboard .track .fill { position: absolute; top: 0; bottom: 0; width: 0; transition: width .6s ease;
                               background-image: linear-gradient(rgba(255,255,255,.28), rgba(255,255,255,0) 55%, rgba(0,0,0,.22)); }
    #scoreboard .track.left .fill { left: 0; } #scoreboard .track.right .fill { right: 0; }
    #scoreboard .t { position: absolute; white-space: nowrap; line-height: 1; }
    #scoreboard .t.name { font-weight: 600; }
    #scoreboard .t.cs, #scoreboard .t.kda { font-weight: 700; }
    #scoreboard .row.dead .t.name { opacity: .55; }
    /* The gold lead: the number centred in the middle, the arrow beside it. */
    #scoreboard .diff { position: absolute; display: flex; align-items: center; justify-content: center; font-weight: 700; line-height: 1; }
    #scoreboard .diff .arr { position: absolute; top: 50%; transform: translateY(-50%); font-size: .7em; }
    #scoreboard .diff .arr.left { right: calc(50% + var(--half) + 3px); }
    #scoreboard .diff .arr.right { left: calc(50% + var(--half) + 3px); }
    /* Vision score, on the middle of the ward. */
    #scoreboard .vision { position: absolute; display: flex; align-items: center; justify-content: center; font-weight: 700;
                          line-height: 1; -webkit-text-stroke: 3px rgba(0,0,0,.85); paint-order: stroke fill;
                          text-shadow: 0 0 3px #000; }
    /* Baron buff: a purple glow behind that player's row. */
    #scoreboard .baron { position: absolute; opacity: 0; transition: opacity .6s ease; mix-blend-mode: screen; }
    #scoreboard .baron.on { opacity: 1; }
    #scoreboard .baron.left { background: linear-gradient(to left, rgba(150,70,225,.4), rgba(150,70,225,.12) 60%, rgba(150,70,225,0)); }
    #scoreboard .baron.right { background: linear-gradient(to right, rgba(150,70,225,.4), rgba(150,70,225,.12) 60%, rgba(150,70,225,0)); }
    #scoreboard .loop { position: absolute; }
    #scoreboard .loop img, #scoreboard .loop .wrap { position: absolute; inset: 0; width: 100%; height: 100%; }
    #scoreboard .loop .wrap { display: none; isolation: isolate; mask-size: 100% 100%; -webkit-mask-size: 100% 100%; }
    #scoreboard .loop video { display: block; width: 100%; height: 100%; object-fit: cover; }
    #scoreboard .loop .tint { position: absolute; inset: 0; mix-blend-mode: multiply; }`;
  document.head.appendChild(style);

  let layout = null, built = false;
  const rows = [], diffs = [];
  fetch(BASE + "layout.json", { cache: "no-store" }).then(r => r.json()).then(l => { layout = l; }).catch(() => {});

  const el = (tag, cls, parent) => { const n = document.createElement(tag); if (cls) n.className = cls; parent.appendChild(n); return n; };
  function place(n, r) {
    const top = layout.top;
    Object.assign(n.style, { left: r[0] + "px", top: top + r[1] + "px", width: r[2] + "px", height: r[3] + "px" });
    return n;
  }
  // A picture that doesn't load is hidden (the empty slot shows) rather
  // than drawn as a broken image.
  function slot(r, cls) {
    const img = place(el("img", "slot " + (cls || ""), layer), r);
    img.addEventListener("error", () => img.classList.add("broken"));
    img.addEventListener("load", () => img.classList.remove("broken"));
    return img;
  }
  // The frame's dividers: each row runs from TOPS[i] to ENDS[i] (the next
  // divider), so nothing in a row covers them.
  const TOPS = [33, 86, 136, 188, 239], ENDS = [85, 135, 187, 238, 292];
  function inRow(r, i, inset = 0) {
    const t = Math.max(r[1] + inset, TOPS[i]), b = Math.min(r[1] + r[3] - inset, ENDS[i]);
    return [r[0] + inset, t, r[2] - 2 * inset, b - t];
  }
  function text(t, cls, parent) {
    // t: {x, y (baseline), size, anchor}
    const n = el("div", "t " + (cls || ""), parent || layer);
    const shift = { start: "0", middle: "-50%", end: "-100%" }[t.anchor || "start"];
    Object.assign(n.style, { left: t.x + "px", top: layout.top + t.y - t.size * 0.8 + "px", fontSize: t.size + "px",
                             transform: `translateX(${shift})` });
    return n;
  }
  function cdBox(r, cls) {
    const n = place(el("div", "cd " + (cls || ""), layer), r);
    n.style.fontSize = Math.max(10, Math.round(r[3] * 0.5)) + "px";
    return n;
  }
  // cd: {left: 0-1, secs} or null (up).
  function setCd(n, cd, show) {
    const on = !!(show && cd && cd.left > 0);
    n.classList.toggle("on", on);
    if (!on) return;
    const done = ((1 - cd.left) * 100).toFixed(1);
    const bg = `conic-gradient(from 0deg, rgba(0,0,0,0) 0 ${done}%, rgba(0,0,0,.68) ${done}% 100%)`;
    if (n.dataset.bg !== bg) { n.dataset.bg = bg; n.style.background = bg; }
    setText(n, cd.secs ? cd.secs : "");
  }
  const setSrc = (img, src) => {
    if ((img.getAttribute("src") || "") === (src || "")) return;
    img.classList.remove("broken");
    img.setAttribute("src", src || "");
  };
  const setText = (n, v) => { v = v == null ? "" : String(v); if (n.textContent !== v) n.textContent = v; };

  // The background loop areas, for overlay.html: [{video, tint, still, side}].
  window.SCOREBOARD_LOOPS = [];

  function build() {
    for (const a of layout.loop_areas || []) {
      const box = place(el("div", "loop", layer), a.rect);
      const still = el("img", "", box);
      still.src = BASE + a.src;
      const wrap = el("div", "wrap", box);
      const m = `url("${BASE}${a.src}")`;
      Object.assign(wrap.style, { maskImage: m, webkitMaskImage: m });
      const video = el("video", "", wrap);
      video.muted = video.loop = video.autoplay = video.playsInline = true;
      const tint = el("div", "tint", wrap);
      window.SCOREBOARD_LOOPS.push({ video, tint, still, side: a.side });
    }
    const frame = el("img", "frame", layer);
    frame.src = BASE + "frame.png";
    frame.style.top = layout.top + "px";
    layout.players.forEach((p, i) => {
      const side = i < 5 ? "left" : "right", k = i % 5;
      const row = { side };
      const T = TOPS[k], E = ENDS[k];
      // Baron buff glow over the row's background (from the ward to the middle).
      row.baron = place(el("div", "baron " + side, layer),
                        side === "left" ? [466, T, 462, E - T] : [993, T, 462, E - T]);
      const champ = place(el("div", "abs champ " + side, layer), inRow(p.champ, k));
      row.champBox = champ;
      row.champ = el("img", "slot", champ);
      Object.assign(row.champ.style, { left: 0, top: 0, width: "100%", height: "100%" });
      row.respawn = el("div", "respawn", champ);
      row.lvl = el("div", "lvl", champ);
      // The ultimate inside its ring, clear of the dividers.
      const ult = inRow(p.ult, k, 2);
      row.ult = slot(ult, "ult");
      row.ultCd = cdBox(ult, "ult");
      // Items 1 px in from each side: a small gap between them like the empty slots'.
      row.items = p.items.map(r => slot(inRow(r, k, 1)));
      row.trinket = slot(p.ward);
      row.spells = p.spells.map(r => slot(inRow(r, k)));
      row.spellCds = p.spells.map(r => cdBox(inRow(r, k)));
      row.keystone = slot(p.keystone);
      row.role = slot(p.role);
      row.role.style.objectFit = "contain";
      // Level, health and mana bars, stacked with a 2 px gap.
      row.bars = {};
      const bx = (p.bars.hp || p.bars.xp)[0], bw = 71;
      for (const [kind, dy, h] of [["xp", 29, 3], ["hp", 34, 6], ["mana", 42, 4]]) {
        const tr = place(el("div", "track " + side, layer), [bx, T + dy, bw, h]);
        tr.style.background = BAR_COLOURS[kind] + "38";
        const fill = el("div", "fill", tr);
        fill.style.backgroundColor = BAR_COLOURS[kind];
        row.bars[kind] = fill;
      }
      // Name and CS on the row's first line, K/D/A on its second, clear of the divider.
      row.name = text({ ...p.name, y: T + 21 }, "name");
      row.cs = text({ ...p.cs, y: T + 21 }, "cs");
      row.kda = text({ ...p.kda, y: E - 8 }, "kda");
      row.vision = place(el("div", "vision", layer), inRow(p.ward, k));
      row.vision.style.fontSize = "15px";
      rows.push(row);
    });
    for (const [k, g] of layout.gold_diff.entries()) {
      const box = place(el("div", "diff", layer), [g.x - 30, TOPS[k], 60, ENDS[k] - TOPS[k]]);
      box.style.fontSize = g.size + "px";
      const num = el("span", "num", box), arr = el("span", "arr", box);
      diffs.push({ box, num, arr });
    }
    built = true;
  }

  function lighten(hex, amount) {
    const n = parseInt((hex || "#888888").slice(1), 16);
    const ch = shift => Math.round(((n >> shift) & 255) + (255 - ((n >> shift) & 255)) * amount);
    return "#" + [16, 8, 0].map(sh => ch(sh).toString(16).padStart(2, "0")).join("");
  }
  const BAR_COLOURS = { xp: "#c933fa", hp: "#22a06f", mana: "#42ccff" };
  const bar = (b, share) => { if (b) b.style.width = (Math.max(0, Math.min(1, share)) * 100).toFixed(1) + "%"; };

  window.BOTTOM_THIRD = null;
  window.renderScoreboard = function (s, on) {
    if (!layout) { window.BOTTOM_THIRD = null; return; }
    if (!built) build();
    layer.classList.toggle("on", !!on);
    const sp = layout.sponsor_logo;
    window.BOTTOM_THIRD = on && sp ? { sponsor: [sp[0], layout.top + sp[1], sp[2], sp[3]], default_sponsor: BASE + "sponsor.png" } : null;
    if (!on) return;
    const sb = (s.detail || {}).scoreboard || { players: [], gold_diff: [] };
    rows.forEach((row, i) => {
      const p = sb.players[i] || {};
      const here = !!p.present;
      setSrc(row.champ, p.icon);
      row.champBox.classList.toggle("dead", !!p.dead);
      setText(row.respawn, p.dead && p.respawn ? p.respawn : "");
      setText(row.lvl, here ? p.level : "");
      row.lvl.style.display = here ? "" : "none";
      setSrc(row.ult, p.ult);
      row.ult.classList.toggle("locked", (p.level || 0) < 6);
      (p.items || []).forEach((src, k) => setSrc(row.items[k], src));
      if (!p.items) row.items.forEach(img => setSrc(img, ""));
      setSrc(row.trinket, p.trinket);
      (p.spells || ["", ""]).forEach((src, k) => setSrc(row.spells[k], src));
      const cds = p.cooldowns || {};
      row.spellCds.forEach((n, k) => setCd(n, (cds.spells || [])[k], here && (p.spells || [])[k]));
      setCd(row.ultCd, cds.ult, here && p.ult && (p.level || 0) >= 6);
      setSrc(row.keystone, p.keystone);
      setSrc(row.role, here ? `draft/scc27/role_${p.role}.png` : "");
      bar(row.bars.xp, here ? (p.level || 0) / 18 : 0);
      const alive = here && !p.dead;
      bar(row.bars.hp, alive ? (p.hp ?? 1) : 0);
      bar(row.bars.mana, alive ? (p.mana ?? 1) : 0);
      setText(row.name, p.name);
      setText(row.cs, here ? p.cs : "");
      setText(row.kda, p.kda);
      setText(row.vision, here ? p.vision : "");
      row.baron.classList.toggle("on", here && !!p.baron && !p.dead);
    });
    const cfg = s.config || {};
    for (const l of window.SCOREBOARD_LOOPS) {
      const c = lighten((cfg[l.side] || {}).color, .35);
      if (l.tint.dataset.c !== c) { l.tint.dataset.c = c; l.tint.style.background = c; }
    }
    diffs.forEach((n, i) => {
      const d = sb.gold_diff[i] || 0;
      const lead = Math.abs(d) >= 100 ? (d > 0 ? "left" : "right") : "";
      setText(n.num, (Math.abs(d) / 1000).toFixed(1) + "K");
      setText(n.arr, lead === "left" ? "◀" : lead === "right" ? "▶" : "");
      n.arr.className = "arr " + lead;
      n.box.style.setProperty("--half", n.num.offsetWidth / 2 + "px");
      n.box.style.color = lead ? lighten((cfg[lead] || {}).color, .45) : "#fff";
    });
  };
})();
