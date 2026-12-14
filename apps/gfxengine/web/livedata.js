// Live data for Composer: what a layer can show, fill by or be shown by - the
// Global configuration, and what each game HUD sends (the Rocket League HUD's
// fields are listed even before it connects, so a graphic can be linked up
// ahead of the match).
"use strict";

window.LiveData = (function () {
  const RL = "Rocket League HUD";
  const STATS = [["goals", "goals"], ["shots", "shots"], ["assists", "assists"], ["saves", "saves"], ["demos", "demos"],
    ["score", "score"], ["touches", "touches"]];
  function rocketLeague() {
    const g = [];
    g.push(["Match", [
      ["clock", "Clock (5:00, +0:42)"], ["clock_seconds", "Clock in seconds"], ["overtime", "Overtime (1 in overtime)"],
      ["live", "In play (1 while the ball is live)"], ["replay", "Goal replay (1 during a replay)"],
      ["phase", "Phase (countdown, live, goal, replay, ended, podium)"], ["team_size", "Players a side (1, 2, 3)"],
      ["left_goals", "Left (blue) goals"], ["right_goals", "Right (orange) goals"],
      ["left_series", "Left games won (the HUD's)"], ["right_series", "Right games won (the HUD's)"],
      ["best_of", "Best of"], ["event", "Event"], ["stage", "Stage"], ["arena", "Arena"], ["ball_speed", "Ball speed (km/h)"]]]);
    const SP = "Spectated player's";
    g.push(["Spectated player", [
      ["target", SP + " name"], ["target_side", SP + " side (left / right)"], ["target_boost", SP + " boost (0-100)"],
      ...STATS.map(([k, t]) => ["target_" + k, `${SP} ${t}`]),
      ["target_speed", SP + " speed (km/h)"], ["target_logo", SP + " team logo"], ["target_color", SP + " team colour"],
      ["target_has_cam", SP + " cam is on (1)"], ["target_cam", SP + " cam (a web page layer)"]]]);
    for (const side of ["left", "right"]) {
      for (let n = 1; n <= 3; n++) {
        const k = `${side}_p${n}`, S = `${side === "left" ? "Left" : "Right"} player ${n}`;
        g.push([S, [[k + "_name", S + " name"], [k + "_boost", S + " boost (0-100)"],
          ...STATS.map(([s, t]) => [`${k}_${s}`, `${S} ${t}`]),
          [k + "_spectated", S + " is spectated (1)"], [k + "_demolished", S + " is demolished (1)"],
          [k + "_here", S + " is in the match (1)"]]]);
      }
    }
    g.push(["Goal (for 8 seconds after one)", [["goal_scorer", "Goal: scorer"], ["goal_assister", "Goal: assist by"],
      ["goal_speed", "Goal: speed (km/h)"], ["goal_side", "Goal: team side (left / right)"]]]);
    return g.map(([group, items]) => [`${RL}: ${group}`, items.map(([k, t]) => [`{{${RL}!${k}}}`, t])]);
  }
  function global() {
    const items = [["Event", "Event"], ["Stage", "Stage"], ["Best of", "Best of"], ["Game", "Game number"]];
    for (const S of ["Left", "Right"]) {
      items.push([`${S} name`, `${S} team name`], [`${S} short`, `${S} short name`], [`${S} logo`, `${S} team logo`],
        [`${S} color`, `${S} team colour`], [`${S} score`, `${S} series score (games won)`]);
      for (let n = 1; n <= 4; n++) items.push([`${S} won ${n}`, `${S} has won ${n} game${n > 1 ? "s" : ""} (series box ${n}, from the outside)`]);
    }
    for (let n = 1; n <= 4; n++) items.push([`Game box ${n}`, `Series box ${n} is used (from the best of)`]);
    items.push(["Tournament logo", "Tournament logo (1:1)"], ["Tournament logo wide", "Tournament logo (wide)"], ["Sponsor logo", "First sponsor's logo"]);
    return [["Global", items.map(([k, t]) => [`{{Global!${k}}}`, t])]];
  }
  // Every group: [label, [[token, text, what it is now]]]: Global, then every
  // table the engine has (Roster, Opponent, Stats, Standings, Teams...), then
  // the Rocket League HUD's fields (listed even before it connects).
  const WIDE_ROWS = 64;   // (a table with columns: its first rows, by column)
  function groups() {
    const data = (window.App && App.state && App.state.data) || {};
    const tables = data.tables || {};
    const out = global();
    const known = new Set(out.flatMap(([, items]) => items.map(([v]) => v.toLowerCase())));
    const now = (name, key) => { const rows = tables[name] || [];
      const r = rows.find((x, i) => i && x[0] && String(x[0]).trim().toLowerCase() === String(key).toLowerCase()); return r ? r[1] || "" : ""; };
    out[0][1] = out[0][1].map(([v, t]) => [v, t, now("Global", v.slice(9, -2))]);
    const rl = rocketLeague();
    const rlKnown = new Set(rl.flatMap(([, items]) => items.map(([v]) => v.toLowerCase())));
    const order = ["Global", "Roster", "Opponent", "Stats", "Head to head", "Spotlight", "Desk", "Standings", "Tournament", "Schedule", "Results", "Teams", "Sponsors"];
    const names = Object.keys(tables).sort((a, b) => ((order.indexOf(a) + 1) || 99) - ((order.indexOf(b) + 1) || 99) || a.localeCompare(b));
    for (const name of names) {
      const rows = tables[name];
      if (!Array.isArray(rows) || rows.length < 2) continue;
      const head = (rows[0] || []).map(x => String(x || "").trim());
      const items = [];
      if (head.length <= 2) {
        for (const r of rows.slice(1)) {
          const key = r && r[0] != null ? String(r[0]).trim() : "";
          if (!key || /[{}!]/.test(key)) continue;
          const v = `{{${name}!${key}}}`;
          if (known.has(v.toLowerCase()) || rlKnown.has(v.toLowerCase())) continue;
          known.add(v.toLowerCase());
          items.push([v, name === "Global" ? key : `${name}: ${key}`, r[1] || ""]);
        }
      } else {
        // ({{Teams!Logo#3}}: the Logo column of the third row)
        rows.slice(1, WIDE_ROWS + 1).forEach((r, i) => head.forEach((col, c) => {
          if (!col || /[{}!#]/.test(col)) return;
          const v = `{{${name}!${col}#${i + 1}}}`;
          if (known.has(v.toLowerCase())) return;
          known.add(v.toLowerCase());
          items.push([v, `${name}: ${col} ${i + 1}`, (r && r[c]) || ""]);
        }));
      }
      if (!items.length) continue;
      const g = out.find(([label]) => label === name);
      if (g) g[1].push(...items); else out.push([name, items]);
    }
    out.push(...rl.map(([label, items]) => [label, items.map(([v, t]) => [v, t, now(RL, v.slice(RL.length + 3, -2))])]));
    return out;
  }
  const isToken = v => /^\s*\{\{[^{}]+\}\}\s*$/.test(String(v || ""));
  const label = v => { for (const [, items] of groups()) for (const [t, text] of items) if (t === v) return text; return v; };
  // A picture? (by its name, or by what it is now)
  const PIC_NAME = /logo|picture|photo|headshot|flag|icon|image|avatar|bust|portrait|banner|crest|badge|thumb|\bpic\b|\bcam\b/i;
  const PIC_VALUE = /^data:image\/|\.(png|jpe?g|webp|gif|svg|avif|bmp)(\?.*)?$/i;
  const isPicture = ([v, text, now]) => PIC_NAME.test(text || v) || PIC_VALUE.test(String(now || "").trim());

  // A box to type in, with a list to pick from that narrows as you type, and
  // x to clear it. groups: [[label, [[value, text, now]]]] (or a function giving
  // them), shown when it opens; more: more groups, searched only while typing.
  // Whatever is typed is kept as it is ({{Roster!Player 1 headshot}}, a file);
  // typing an item's name picks that item.
  const MAX_SHOWN = 300;
  let openPop = null;
  function combo(opts) {
    const value = opts.value || "";
    const get = typeof opts.groups === "function" ? opts.groups : () => opts.groups || [];
    const getMore = typeof opts.more === "function" ? opts.more : () => opts.more || [];
    let cache = null;
    const all = () => cache || (cache = { main: get(), more: getMore() });
    const find = v => { const a = all(); for (const [, items] of [...a.main, ...a.more]) for (const it of items) if (it[0] === v) return it; return null; };
    const byText = t => { t = t.trim().toLowerCase(); if (!t) return null;
      const a = all(); for (const [, items] of [...a.main, ...a.more]) for (const it of items) if (String(it[1]).toLowerCase() === t || it[0].toLowerCase() === t) return it; return null; };
    const cur = value ? find(value) : null;
    const shown = cur ? cur[1] : value;
    const input = h("input", { value: shown, placeholder: opts.placeholder || "(none)", spellcheck: false, autocomplete: "off",
      title: value ? (cur && cur[1] !== value ? `${cur[1]}\n${value}` : value) + "\nType to search, or type any value" : "Type to search, or type any value",
      class: value && !cur && !isToken(value) && opts.files ? "missing" : "" });
    const clear = h("button", { type: "button", class: "combo-x", title: "Clear", tabindex: -1, hidden: !value,
      onmousedown: e => e.preventDefault(), onclick: e => { e.preventDefault(); e.stopPropagation(); close(); input.value = ""; commit(""); } });
    const caret = h("button", { type: "button", class: "combo-v", title: "Show the list", tabindex: -1,
      onmousedown: e => e.preventDefault(), onclick: e => { e.preventDefault(); e.stopPropagation(); if (pop) close(); else { input.focus(); open(""); } } });
    const box = h("div", { class: "combo" }, input, clear, caret);
    let pop = null, list = [], active = -1, done = false, typed = false;
    function commit(v) { if (done || v === value) return; done = true; opts.onChange(v); }
    function close() { if (pop) { pop.remove(); pop = null; if (openPop === close) { openPop = null; placeOpen = null; } } }
    function place() {
      if (!pop) return;
      if (!input.isConnected) return close();
      const r = box.getBoundingClientRect(), below = innerHeight - r.bottom - 8, above = r.top - 8;
      const up = below < 220 && above > below;
      Object.assign(pop.style, { minWidth: r.width + "px",
        maxHeight: Math.max(120, Math.min(360, up ? above : below)) + "px", top: up ? "" : r.bottom + 2 + "px", bottom: up ? innerHeight - r.top + 2 + "px" : "" });
      pop.style.left = Math.max(4, Math.min(r.left, innerWidth - pop.offsetWidth - 4)) + "px";
    }
    function open(q) {
      if (openPop && openPop !== close) openPop();
      if (!pop) { pop = h("div", { class: "combo-pop", onmousedown: e => e.preventDefault() }); document.body.append(pop); openPop = close; placeOpen = place; }
      const words = q.trim().toLowerCase().split(/\s+/).filter(Boolean);
      // (each word starts a word of the name or the value: "layer 1" isn't "Player 1")
      const starts = (str, w) => { str = String(str).toLowerCase(); let i = str.indexOf(w);
        while (i >= 0) { if (!i || !/[a-z0-9]/.test(str[i - 1])) return true; i = str.indexOf(w, i + 1); } return false; };
      const hit = it => words.every(w => starts(it[1], w) || starts(it[0], w));
      const a = all(), gs = words.length ? [...a.main, ...a.more] : a.main;
      const seen = new Set();
      list = []; active = -1;
      const kids = [];
      let n = 0, cut = false;
      for (const [label, items] of gs) {
        const its = items.filter(it => !seen.has(it[0]) && (!words.length || hit(it)));
        if (!its.length) continue;
        if (n >= MAX_SHOWN) { cut = true; break; }
        kids.push(h("div", { class: "combo-g" }, label));
        for (const it of its) {
          if (n++ >= MAX_SHOWN) { cut = true; break; }
          seen.add(it[0]);
          const i = list.length;
          const now = String(it[2] == null ? "" : it[2]).trim();
          const row = h("div", { class: "combo-i" + (it[0] === value ? " on" : ""), title: it[0],
            onmouseenter: () => mark(i), onclick: () => { close(); input.value = it[1]; commit(it[0]); } },
            h("span", {}, it[1]), now && now !== it[1] ? h("span", { class: "combo-now" }, now.length > 40 ? "…" + now.slice(-38) : now) : null);
          list.push([it, row]);
          kids.push(row);
        }
      }
      if (!list.length) kids.push(h("div", { class: "combo-none" }, q.trim() ? `Nothing called that: Enter keeps "${q.trim()}" as typed` : "Nothing to pick"));
      if (cut) kids.push(h("div", { class: "combo-none" }, "More: type to narrow it down"));
      pop.replaceChildren(...kids);
      place();
      if (words.length && list.length) mark(0);
      else { const at = list.findIndex(([it]) => it[0] === value); if (at >= 0) { mark(at); pop.scrollTop = list[at][1].offsetTop - pop.clientHeight / 2; } }
    }
    function mark(i) {
      if (list[active]) list[active][1].classList.remove("act");
      active = i;
      if (list[i]) list[i][1].classList.add("act");
    }
    input.addEventListener("focus", () => { typed = false; input.select(); open(""); });
    input.addEventListener("input", () => { typed = true; clear.hidden = !input.value; open(input.value); });
    input.addEventListener("keydown", e => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (!pop) open("");
        if (!list.length) return;
        mark((active + (e.key === "ArrowDown" ? 1 : -1) + list.length) % list.length);
        const el = list[active][1];
        if (el.offsetTop < pop.scrollTop + 24) pop.scrollTop = el.offsetTop - 24;
        else if (el.offsetTop + el.offsetHeight > pop.scrollTop + pop.clientHeight) pop.scrollTop = el.offsetTop + el.offsetHeight - pop.clientHeight;
      } else if (e.key === "Enter") {
        e.preventDefault();
        if (pop && active >= 0 && list[active] && typed) { const it = list[active][0]; close(); input.value = it[1]; commit(it[0]); }
        else if (pop && active >= 0 && list[active] && !typed) { const it = list[active][0]; close(); commit(it[0]); }
        else input.blur();
      } else if (e.key === "Escape") {
        e.preventDefault(); e.stopPropagation();
        input.value = shown; typed = false; close(); input.blur();
      } else if (e.key === "Tab") close();
      e.stopPropagation();   // (Composer's shortcuts: Delete, arrows... are for the canvas)
    });
    input.addEventListener("blur", () => {
      close();
      if (!typed) { input.value = shown; return; }
      const t = input.value.trim();
      if (!t) return commit("");
      const it = byText(t);
      commit(it ? it[0] : t);
    });
    return box;
  }
  // A dropdown of the live data; "first" is the option for nothing.
  function select(value, onChange, first) {
    return combo({ value, onChange, placeholder: first || "(none)", groups: groups });
  }
  // (the list follows its box when the panel scrolls or the window resizes)
  let placeOpen = null;
  const follow = e => { if (placeOpen && !(e.target && e.target.closest && e.target.closest(".combo-pop"))) placeOpen(); };
  addEventListener("resize", follow);
  document.addEventListener("scroll", follow, true);
  return { groups, select, combo, isToken, isPicture, label, RL };
})();
