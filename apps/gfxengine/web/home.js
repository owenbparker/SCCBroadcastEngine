// The Home page (the workspaces: open one, make a new one with a name and a
// picture) and the Global page (the teams, the series and the event, which
// every graphic can use as {{Global!...}} and the game HUDs keep up to date).
"use strict";

const initials = name => (String(name || "").match(/\b[\p{L}\p{N}]/gu) || ["?"]).slice(0, 2).join("").toUpperCase();
function wsPicture(el, ws, bust) {
  if (ws.picture) { el.style.backgroundImage = `url("/api/workspace-picture/${encodeURIComponent(ws.id)}?v=${bust || ""}")`; el.textContent = ""; }
  else { el.style.backgroundImage = ""; el.textContent = initials(ws.name); }
}
async function postFile(path, file) {
  const r = await fetch(path + (path.includes("?") ? "&" : "?") + "name=" + encodeURIComponent(file.name),
    { method: "POST", headers: { "X-Filename": encodeURIComponent(file.name) }, body: file });
  const data = await r.json().catch(() => ({}));
  if (!r.ok || data.error) { toast(data.error || "Upload failed", true); throw new Error(data.error); }
  return data;
}
function ago(t) {
  const s = Date.now() / 1000 - t;
  if (s < 90) return "just now";
  if (s < 3600) return Math.round(s / 60) + " min ago";
  if (s < 86400 * 2) return Math.round(s / 3600) + " h ago";
  return new Date(t * 1000).toLocaleDateString();
}

// --- the header's workspace chip ---------------------------------------------------
let picBust = Date.now();
$("#brand").addEventListener("click", () => showTab("home"));
$("#ws-pic").addEventListener("click", () => showTab("home"));
App.on(s => {
  const w = s.workspace;
  const pic = $("#ws-pic");
  const sig = JSON.stringify([w.id, w.name, w.picture, picBust]);
  if (pic.dataset.sig !== sig) { pic.dataset.sig = sig; wsPicture(pic, w, picBust); }
});

// --- HOME ---------------------------------------------------------------------------
(function home() {
  let list = [], current = null;
  async function load() {
    const r = await fetch("/api/workspaces").then(r => r.json());
    list = r.workspaces; current = r.current;
    render();
  }
  function render() {
    const grid = $("#ws-grid");
    grid.replaceChildren(
      ...list.map(w => {
        const cover = h("div", { class: "cover" });
        wsPicture(cover, w, picBust);
        return h("div", { class: "ws-card" + (w.id === current ? " current" : ""), role: "button", tabindex: 0,
          onclick: () => open(w), onkeydown: e => { if (e.key === "Enter") open(w); } },
          cover,
          w.id === current ? h("span", { class: "badge" }, "OPEN") : null,
          h("button", { class: "menu small", title: "Rename, picture, delete", onclick: e => { e.stopPropagation(); edit(w); } }, "⋯"),
          h("div", { class: "info" }, h("div", { class: "name" }, w.name),
            h("div", { class: "sub" }, `${w.graphics} graphic${w.graphics === 1 ? "" : "s"} · ${ago(w.updated)}`)));
      }),
      h("button", { class: "ws-card add", onclick: () => create() }, h("span", { class: "plus" }, "+"), "New workspace"));
  }
  async function open(w) {
    if (w.id !== current) {
      await api("/api/workspaces/open", { id: w.id });
      toast(`Opened ${w.name}`);
    }
    showTab("control");
  }

  // The dialog: a new workspace, or changing one.
  const dlg = $("#dialog"), form = $("#dialog-form");
  let pending = null, editing = null;
  function dialog(w) {
    editing = w || null;
    pending = null;
    $("#dialog-title").textContent = w ? "Workspace" : "New workspace";
    $("#dlg-name").value = w ? w.name : "";
    $("#dlg-ok").textContent = w ? "Save" : "Create";
    $("#dlg-template-row").hidden = !!w;
    $("#dlg-delete").hidden = !w;
    $("#dlg-share").hidden = !w;
    if (w) listEngines();
    $("#dlg-delete").disabled = !!w && w.id === current;
    $("#dlg-delete").title = w && w.id === current ? "Open another workspace first" : "";
    $("#dlg-file").value = "";
    wsPicture($("#dlg-pic"), w || { name: "+" }, picBust);
    if (!w) $("#dlg-pic").textContent = "🖼";
    dlg.hidden = false;
    setTimeout(() => $("#dlg-name").focus(), 0);
  }
  const create = () => dialog(null);
  const edit = w => dialog(w);
  $("#dlg-file").addEventListener("change", e => {
    pending = e.target.files[0] || null;
    if (pending) { const p = $("#dlg-pic"); p.style.backgroundImage = `url("${URL.createObjectURL(pending)}")`; p.textContent = ""; }
  });
  $("#dlg-name").addEventListener("input", () => {
    const p = $("#dlg-pic");
    if (!pending && !(editing && editing.picture)) p.textContent = initials($("#dlg-name").value) || "🖼";
  });
  const close = () => { dlg.hidden = true; };
  $("#dlg-cancel").addEventListener("click", close);
  dlg.addEventListener("click", e => { if (e.target === dlg) close(); });
  addEventListener("keydown", e => { if (e.key === "Escape" && !dlg.hidden) close(); });
  form.addEventListener("submit", async e => {
    e.preventDefault();
    const name = $("#dlg-name").value.trim();
    if (!name) return;
    const btn = $("#dlg-ok");
    btn.disabled = true;
    try {
      let id;
      if (editing) {
        id = editing.id;
        if (name !== editing.name) await api("/api/workspaces/rename", { id, name });
      } else {
        const template = (form.querySelector("input[name=dlg-template]:checked") || {}).value || "scc";
        // Made (and opened) first, so the picture has somewhere to go.
        id = (await api("/api/workspaces/create", { name, template, open: false })).id;
      }
      if (pending) { await postFile(`/api/workspaces/picture?id=${encodeURIComponent(id)}`, pending); picBust = Date.now(); }
      close();
      if (!editing) { await api("/api/workspaces/open", { id }); toast(`Created ${name}`); showTab("control"); }
      await load();
    } finally { btn.disabled = false; }
  });
  $("#dlg-delete").addEventListener("click", async () => {
    if (!editing || !confirm(`Delete the workspace "${editing.name}"? Its graphics and files are moved to workspaces/.deleted.`)) return;
    await api("/api/workspaces/delete", { id: editing.id });
    close();
    load();
  });

  // --- a whole workspace to and from another PC (.sccws) ---
  async function listEngines() {
    const sel = $("#dlg-send-to");
    sel.replaceChildren(h("option", { value: "" }, "Looking for other PCs…"));
    const r = await fetch("/api/engines").then(r => r.json()).catch(() => ({ engines: [] }));
    const list = r.engines || [];
    sel.replaceChildren(...(list.length ? list.map(e => h("option", { value: e.url }, `${e.name} (${e.ip})`))
      : [h("option", { value: "" }, "No other PCs seen (they need Outputs > Network on)")]));
    sel.dataset.names = JSON.stringify(Object.fromEntries(list.map(e => [e.url, e.name])));
  }
  $("#dlg-export").addEventListener("click", () => {
    if (!editing) return;
    location.href = `/api/workspaces/export?id=${encodeURIComponent(editing.id)}`;
    toast(`Exporting ${editing.name}… (big workspaces take a moment)`);
  });
  const sentKeys = {};
  $("#dlg-send").addEventListener("click", async () => {
    const url = $("#dlg-send-to").value;
    if (!editing || !url) return toast("Pick a PC to send it to", true);
    const who = (JSON.parse($("#dlg-send-to").dataset.names || "{}"))[url] || url;
    const w = editing, btn = $("#dlg-send");
    btn.disabled = true;
    toast(`Sending ${w.name} to ${who}…`);
    const post = key => fetch("/api/workspaces/send", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: w.id, url, key }) }).then(r => r.json()).catch(() => ({ error: "Couldn't send" }));
    try {
      let r = await post(sentKeys[url] || "");
      for (let tries = 0; r.code === "key_needed" && tries < 3; tries++) {
        const code = await Pairing.ask(tries ? `That wasn't ${who}'s code.` : `${who} asks for its pairing code (on that PC: Outputs > Network).`);
        if (!code) return;
        sentKeys[url] = code;
        r = await post(code);
      }
      if (r.error) return toast(r.error, true);
      toast(`${who} has it now, as "${r.name}" (on its Home)`);
    } finally { btn.disabled = false; }
  });
  async function importFile(file) {
    if (!file) return;
    if (!/\.sccws$/i.test(file.name)) return toast("That isn't a workspace file (.sccws)", true);
    toast(`Importing ${file.name}…`);
    try {
      const r = await postFile("/api/workspaces/import", file);
      const extra = [r.teams.length ? `${r.teams.length} new team${r.teams.length === 1 ? "" : "s"}` : "",
        r.extras && r.extras.run_of_show && r.extras.run_of_show.added && r.extras.run_of_show.added.length
          ? `${r.extras.run_of_show.added.length} run of show template(s)` : ""].filter(Boolean).join(", ");
      toast(`Added "${r.name}" (${r.graphics} graphics${extra ? ", " + extra : ""}). Click it to open it.`);
      await load();
    } catch (e) { /* (postFile said why) */ }
  }
  $("#ws-import").addEventListener("change", e => { importFile(e.target.files[0]); e.target.value = ""; });
  const grid = $("#ws-grid");
  const hasFile = e => [...(e.dataTransfer && e.dataTransfer.types || [])].includes("Files");
  grid.addEventListener("dragover", e => { if (hasFile(e)) { e.preventDefault(); grid.classList.add("dropping"); } });
  grid.addEventListener("dragleave", e => { if (!grid.contains(e.relatedTarget)) grid.classList.remove("dropping"); });
  grid.addEventListener("drop", () => grid.classList.remove("dropping"));   // (pages.js's drop brings it in)
  window.importWorkspace = f => { showTab("home"); return importFile(f); };

  let lastSig = "";
  App.on(s => {
    const sig = s.workspace.id + "|" + s.workspace.name + "|" + s.workspace.picture + "|" + s.project.compositions.length;
    if (sig !== lastSig && App.tab === "home") { lastSig = sig; load(); }
  });
  pages.home = { shown() { lastSig = ""; load(); } };
})();

// --- GLOBAL ---------------------------------------------------------------------------
(function globalPage() {
  let g = null;                  // as edited here
  let queued = {};               // changes not sent yet
  const flush = debounce(() => { const send = queued; queued = {}; api("/api/global", { global: send }); }, 250);
  function change(changes) {
    for (const [k, v] of Object.entries(changes)) {
      if ((k === "left" || k === "right") && typeof v === "object") queued[k] = Object.assign(queued[k] || {}, v);
      else queued[k] = v;
    }
    flush();
  }

  // A team: logo, name, short name, colour.
  function teamCard(side) {
    const card = document.querySelector(`.team-card[data-side=${side}]`);
    const fileIn = h("input", { type: "file", accept: "image/*", hidden: true,
      onchange: async e => { const f = e.target.files[0]; if (f) await uploadLogo(side, f); e.target.value = ""; } });
    const drop = h("div", { class: "logo-drop", title: "Click or drop a logo", onclick: () => fileIn.click(),
      ondragover: e => { e.preventDefault(); drop.classList.add("over"); },
      ondragleave: () => drop.classList.remove("over"),
      ondrop: e => { e.preventDefault(); drop.classList.remove("over"); const f = e.dataTransfer.files[0]; if (f) uploadLogo(side, f); } },
      "Click or drop the logo");
    const input = (key, attrs) => h("input", Object.assign({ "data-k": key,
      oninput: e => { g[side][key] = e.target.value; change({ [side]: { [key]: e.target.value } }); renderScore(); } }, attrs));
    card.replaceChildren(
      h("div", { class: "panel-head" }, h("h3", {}, side === "left" ? "Left team" : "Right team"),
        h("span", { class: "side-tag", "data-k": "tag" }, side === "left" ? "LEFT" : "RIGHT")),
      h("div", { class: "pad" },
        drop, fileIn,
        h("div", { class: "row-gap", style: { justifyContent: "center" } },
          h("button", { class: "ghost small", "data-k": "logo-clear", onclick: () => { g[side].logo = ""; change({ [side]: { logo: "" } }); render(true); } }, "Remove logo")),
        h("label", {}, "From the team list", h("select", { class: "t-pick", "data-k": "pick", onchange: e => pickTeam(side, e.target.value) })),
        h("label", {}, "Name", input("name", { placeholder: side === "left" ? "e.g. St. Clair Saints" : "e.g. George Mason", list: "team-names" })),
        // (the team list's overlay name and secondary colour, set on the Teams tab)
        h("div", { class: "muted small", "data-k": "overlay-note" }),
        h("div", { class: "colour-row" },
          h("label", { style: { flex: 1 } }, "Short name", input("short", { placeholder: "e.g. SCC", maxlength: 8 })),
          h("label", {}, "Colour", input("color", { type: "color" }))),
        h("div", { class: "row-gap", style: { justifyContent: "flex-end", marginTop: "8px" } },
          h("button", { class: "ghost small", title: "Add this team (or its changes) to the list every workspace shares", onclick: () => saveToList(side) }, "Save to the team list"))));
    return card;
  }
  // A team from the shared list fills this side in.
  // (a team is its name and its game: one school can have a team in several)
  const teamKey = t => t.name + "\u0001" + (t.game || "");
  function pickTeam(side, k) {
    const tm = (App.state.teams || []).find(x => teamKey(x) === k);
    if (!tm) return;
    const changes = { name: tm.name, short: tm.short || g[side].short, logo: tm.logo || "", game: tm.game || "" };
    if (tm.color) changes.color = tm.color;
    Object.assign(g[side], changes);
    change({ [side]: changes });
    render(true);
  }
  async function saveToList(side) {
    const t = g[side];
    if (!t.name.trim()) return toast("Give the team a name first", true);
    const list = (App.state.teams || []).map(x => Object.assign({}, x));
    const i = list.findIndex(x => x.name.toLowerCase() === t.name.trim().toLowerCase() && (x.game || "").toLowerCase() === (t.game || "").toLowerCase());
    const entry = { name: t.name.trim(), short: t.short || "", logo: t.logo || "", color: t.color || "", game: t.game || "",
                    players: i >= 0 ? list[i].players || [] : [] };
    if (i >= 0) list[i] = entry; else list.push(entry);
    await api("/api/teams", { teams: list });
    toast(i >= 0 ? `${entry.name} updated in the team list` : `${entry.name} added to the team list`);
  }
  function renderPickers() {
    const list = window.stClairFirst((App.state.teams || []).filter(x => x.name));
    for (const side of ["left", "right"]) {
      const sel = cards[side].querySelector("[data-k=pick]");
      const sig = JSON.stringify([list.map(teamKey), g[side].name, g[side].game]);
      if (sel.dataset.sig === sig) continue;
      sel.dataset.sig = sig;
      const now = teamKey({ name: g[side].name, game: g[side].game });
      sel.replaceChildren(h("option", { value: "" }, list.length ? "Pick a team…" : "(the team list is empty)"),
        ...list.map(t => h("option", { value: teamKey(t), selected: teamKey(t) === now }, t.name + (t.game ? ` · ${t.game}` : ""))));
    }
  }
  async function uploadLogo(side, file) {
    const r = await postFile(`/api/global/logo?side=${side}`, file);
    g = r.global;
    render(true);
    toast("Logo saved");
  }
  const cards = { left: teamCard("left"), right: teamCard("right") };

  // The series.
  function bump(side, by) {
    const n = Math.max(0, (Number(g[side].score) || 0) + by);
    g[side].score = n;
    change({ [side]: { score: n } });
    renderScore();
  }
  function renderScore() {
    const box = $("#g-score");
    const need = Math.floor(g.best_of / 2) + 1;
    const ls = Number(g.left.score) || 0, rs = Number(g.right.score) || 0;
    const game = g.game || String(ls + rs + 1);
    const over = ls >= need || rs >= need;
    const side = s => h("div", { class: "side" },
      h("div", { class: "short", style: { color: g[s].color } }, g[s].short || (s === "left" ? "LEFT" : "RIGHT")),
      h("div", { class: "num" }, String(g[s].score)),
      h("div", { class: "pm" }, h("button", { onclick: () => bump(s, -1) }, "−"), h("button", { onclick: () => bump(s, 1) }, "+")));
    box.replaceChildren(side("left"),
      h("div", { class: "mid" }, h("b", {}, over ? "Final" : `Game ${game}`), `Best of ${g.best_of}`, h("br"), `First to ${need}`),
      side("right"));
  }
  const bind = (sel, key, num) => {
    const el = $(sel);
    el.addEventListener(el.tagName === "SELECT" ? "change" : "input", () => {
      const v = num ? Number(el.value) : el.value;
      g[key] = v; change({ [key]: v }); renderScore(); renderTokens();
    });
  };
  bind("#g-bestof", "best_of", true);
  bind("#g-game", "game");
  bind("#g-event", "event");
  bind("#g-stage", "stage");
  $("#g-reset").addEventListener("click", () => {
    g.left.score = g.right.score = 0;
    change({ left: { score: 0 }, right: { score: 0 }, game: "" });
    g.game = "";
    render(true);
  });
  $("#g-swap").addEventListener("click", () => {
    const l = g.left; g.left = g.right; g.right = l;
    api("/api/global", { global: { left: g.left, right: g.right } });
    render(true);
  });

  // More fields.
  function renderCustom() {
    $("#g-custom").replaceChildren(...(g.custom.length ? g.custom.map((row, i) => h("div", { class: "custom-row" },
      h("input", { value: row[0], placeholder: "Label", oninput: e => { g.custom[i][0] = e.target.value; saveCustom(); } }),
      h("input", { value: row[1], placeholder: "Value", oninput: e => { g.custom[i][1] = e.target.value; saveCustom(); } }),
      h("button", { class: "ghost small", title: "Remove", onclick: () => { g.custom.splice(i, 1); saveCustom(); renderCustom(); } }, "✕")))
      : [h("div", { class: "muted small" }, "Anything else every graphic should know: a caster's name, the hashtag, the next match…")]));
  }
  const saveCustom = debounce(() => { api("/api/global", { global: { custom: g.custom.filter(r => r[0].trim()) } }); renderTokens(); }, 300);
  $("#g-custom-add").addEventListener("click", () => { g.custom.push(["", ""]); renderCustom(); const ins = $("#g-custom").querySelectorAll("input"); ins[ins.length - 2].focus(); });

  // A drop target: click to pick files, or drop them.
  function dropZone(el, accept, multiple, onFiles) {
    const input = h("input", { type: "file", accept, multiple, hidden: true,
      onchange: e => { const fs = [...e.target.files]; e.target.value = ""; if (fs.length) onFiles(fs); } });
    el.after(input);
    el.addEventListener("click", () => input.click());
    el.addEventListener("dragover", e => { e.preventDefault(); e.stopPropagation(); el.classList.add("over"); });
    el.addEventListener("dragleave", () => el.classList.remove("over"));
    el.addEventListener("drop", e => {
      e.preventDefault(); e.stopPropagation(); el.classList.remove("over");
      const fs = [...e.dataTransfer.files]; if (fs.length) onFiles(fs);
    });
  }
  const pic = p => !p ? "" : /^https?:/.test(p) ? p : "/" + encodeURI(p);

  // The tournament's logo.
  // (the 1:1 one and the wide one: each graphic picks which it shows)
  for (const [id, side, key, what] of [["#g-tourney", "tournament", "tournament_logo", "1:1"], ["#g-tourney-wide", "tournament_wide", "tournament_logo_wide", "Wide"]]) {
    dropZone($(id), "image/*", false, async ([f]) => {
      g = (await postFile(`/api/global/logo?side=${side}`, f)).global; render(true); toast(`${what} tournament logo saved`);
    });
    $(id + "-clear").addEventListener("click", () => { g[key] = ""; api("/api/global", { global: { [key]: "" } }); render(true); });
  }
  // The game's logo: one set here, else the game being played's (shown faded).
  dropZone($("#g-gamelogo"), "image/*", false, async ([f]) => {
    g = (await postFile("/api/global/logo?side=game", f)).global; render(true); toast("Game logo saved");
  });
  $("#g-gamelogo-clear").addEventListener("click", () => { g.game_logo = ""; api("/api/global", { global: { game_logo: "" } }); render(true); });
  function renderBrand(s) {
    for (const [id, key] of [["#g-tourney", "tournament_logo"], ["#g-tourney-wide", "tournament_logo_wide"]]) {
      const d = $(id), logo = pic(g[key]);
      d.classList.toggle("has", !!logo);
      d.style.backgroundImage = logo ? `url("${logo}")` : "";
      $(id + "-clear").hidden = !logo;
    }
    const row = ((s && s.data && s.data.tables.Global) || []).find(r => r[0] === "Game logo");
    const own = pic(g.game_logo), auto = !own && row && row[1] ? pic(row[1]) : "";
    const gd = $("#g-gamelogo");
    gd.classList.toggle("has", !!(own || auto));
    gd.style.backgroundImage = own || auto ? `url("${own || auto}")` : "";
    gd.style.opacity = auto ? ".75" : "";
    $("#g-gamelogo-clear").hidden = !own;
    $("#g-gamelogo-note").textContent = own ? "Every game logo spot in the graphics shows it."
      : auto ? "The logo of the game being played (the connected game HUD's, else the teams' game). Drop a picture to use your own."
      : "Left empty, the graphics show the logo of the game being played (the connected game HUD's, else the teams' game).";
  }

  // The sponsors, in order, each for its own seconds.
  dropZone($("#g-sponsor-add"), "image/*", true, async fs => {
    for (const f of fs) g = (await postFile("/api/global/logo?side=sponsor", f)).global;
    render(true); toast(fs.length > 1 ? `${fs.length} sponsors added` : "Sponsor added");
  });
  const saveSponsors = debounce(() => api("/api/global", { global: { sponsors: g.sponsors } }), 400);
  function moveSponsor(i, by) {
    const j = i + by;
    if (j < 0 || j >= g.sponsors.length) return;
    [g.sponsors[i], g.sponsors[j]] = [g.sponsors[j], g.sponsors[i]];
    api("/api/global", { global: { sponsors: g.sponsors } });
    renderSponsors(true);
  }
  // One switch for every footer row of logos: white (as designed) or own colours.
  $("#g-footer-white").addEventListener("change", async e => {
    g.footer_white = e.target.checked;
    renderSponsors(true);
    g = (await api("/api/global", { global: { footer_white: g.footer_white } })).global || g;
    toast(g.footer_white ? "Footer logos white" : "Footer logos in their own colours");
  });
  function renderSponsors(force) {
    const list = $("#g-sponsor-list");
    $("#g-footer-white").checked = g.footer_white !== false;
    const sig = JSON.stringify([g.footer_white !== false, g.sponsors.map(x => x.logo)]);
    if (force || list.dataset.sig !== sig) {
      list.dataset.sig = sig;
      list.replaceChildren(...(g.sponsors.length ? g.sponsors.map((sp, i) => h("div", { class: "sponsor", "data-i": i },
        h("div", { class: "thumb", style: { backgroundImage: `url("${pic(sp.logo)}")` }, title: sp.logo }),
        h("div", {},
          h("div", { class: "secs" }, "On for", h("input", { type: "number", min: 1, max: 600, value: sp.secs,
            onchange: e => { sp.secs = Math.max(1, +e.target.value || 10); saveSponsors(); } }), "seconds"),
          h("label", { class: "white", title: g.footer_white === false ? "Footer logos are all in their own colours (White logos in footers is off)"
              : "In the rows of sponsor logos at the foot of a graphic: all white like the design's, or in its own colours" },
            h("input", { type: "checkbox", checked: sp.white !== false, disabled: g.footer_white === false, onchange: e => { sp.white = e.target.checked; saveSponsors(); } }), "White in footer rows"),
          h("div", { class: "now" })),
        h("div", { class: "acts" },
          h("button", { class: "ghost small", title: "Earlier", onclick: () => moveSponsor(i, -1) }, "↑"),
          h("button", { class: "ghost small", title: "Later", onclick: () => moveSponsor(i, 1) }, "↓"),
          h("button", { class: "ghost small", title: "Remove", onclick: () => {
            g.sponsors.splice(i, 1); api("/api/global", { global: { sponsors: g.sponsors } }); renderSponsors(true);
          } }, "✕")),
        h("div", { class: "bar" })))
        : [h("div", { class: "muted small" }, "No sponsors yet: the sponsor spots show the design's own picture.")]));
    }
    tickSponsors();
  }
  // Which one is on now, and how long it has left.
  function tickSponsors() {
    const now = GFX.sponsorNow();
    $("#g-sponsor-list").querySelectorAll(".sponsor").forEach((row, i) => {
      const on = i === now.index;
      row.classList.toggle("on", on);
      row.querySelector(".now").textContent = on ? `On air now · ${Math.ceil(now.left)} s left` : "";
      row.querySelector(".bar").style.transform = `scaleX(${on && now.secs ? now.left / now.secs : 0})`;
    });
  }
  setInterval(() => { if (App.tab === "global") tickSponsors(); }, 250);

  // The background loop.
  const loopSrc = () => g.bgloop.src || "loops/scc-bg-loop.webm";
  function renderLoop() {
    const L = g.bgloop, v = $("#g-loop-video");
    $("#g-loop-on").checked = L.on;
    $("#g-loop-preview").classList.toggle("off", !L.on);
    if (document.activeElement !== $("#g-loop-color")) $("#g-loop-color").value = /^#[0-9a-f]{6}$/i.test(L.color) ? L.color : "#2fa85a";
    if (document.activeElement !== $("#g-loop-bright")) $("#g-loop-bright").value = L.brightness;
    if (document.activeElement !== $("#g-loop-speed")) $("#g-loop-speed").value = L.speed;
    $("#g-loop-bright-v").textContent = Number(L.brightness).toFixed(1);
    $("#g-loop-speed-v").textContent = Number(L.speed).toFixed(1) + "×";
    const src = pic(loopSrc());
    if (v.dataset.src !== src) { v.dataset.src = src; v.src = src; v.play().catch(() => {}); }
    v.playbackRate = L.speed;
    v.style.filter = `grayscale(1) brightness(${L.brightness})`;
    $("#g-loop-tint").style.background = L.color;
    $("#g-loop-default").hidden = !g.bgloop.src;
  }
  // The graphics' primary colour (the gold highlights) and secondary (the dark panels).
  const GOLD = "#ffc52a", GREEN = "#000b05";
  const ACCENTS = {
    accent: { el: "g-accent", design: GOLD, swatches: [GOLD, "#ffffff", "#e0181b", "#ff6a13", "#2fa85a", "#00c2ff", "#2a5bff", "#7a3cff", "#ff3d9a"] },
    accent2: { el: "g-accent2", design: GREEN, swatches: [GREEN, "#000000", "#0b0d12", "#020a1f", "#06142e", "#1a0406", "#2a0508", "#120624", "#1c1c1c"] },
  };
  function renderAccent() {
    for (const [key, A] of Object.entries(ACCENTS)) {
      const c = /^#[0-9a-f]{6}$/i.test(g[key] || "") ? g[key].toLowerCase() : A.design;
      if (document.activeElement !== $(`#${A.el}-pick`)) $(`#${A.el}-pick`).value = c;
      if (document.activeElement !== $(`#${A.el}-hex`)) $(`#${A.el}-hex`).value = c;
      $(`#${A.el}-reset`).hidden = c === A.design;
      $("#g-accent-preview").style.setProperty(key === "accent" ? "--accent-c" : "--accent2-c", c);
      const sw = $(`#${A.el}-swatches`);
      if (!sw.childElementCount) sw.replaceChildren(...A.swatches.map(x => h("span", { class: "sw", role: "button", tabindex: 0, "data-c": x,
        onkeydown: e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); accentChange(key, x); } },
        title: x === A.design ? "As designed" : x, style: { background: x }, onclick: () => accentChange(key, x) })));
      sw.querySelectorAll(".sw").forEach(b => b.classList.toggle("on", b.dataset.c === c));
    }
  }
  // (sent at most every 0.25 s while the picker is dragged; each graphic's
  // pictures are redrawn in the new colour)
  const accentChange = (key, c) => { if (!/^#[0-9a-f]{6}$/i.test(c)) return; g[key] = c.toLowerCase(); change({ [key]: g[key] }); renderAccent(); };
  for (const [key, A] of Object.entries(ACCENTS)) {
    $(`#${A.el}-pick`).addEventListener("input", e => accentChange(key, e.target.value));
    $(`#${A.el}-hex`).addEventListener("input", e => { let v = e.target.value.trim(); if (/^[0-9a-f]{6}$/i.test(v)) v = "#" + v; accentChange(key, v); });
    $(`#${A.el}-hex`).addEventListener("blur", () => renderAccent());
    $(`#${A.el}-reset`).addEventListener("click", () => accentChange(key, A.design));
  }

  const loopChange = changes => { Object.assign(g.bgloop, changes); change({ bgloop: changes }); renderLoop(); };
  $("#g-loop-on").addEventListener("change", e => loopChange({ on: e.target.checked }));
  $("#g-loop-color").addEventListener("input", e => loopChange({ color: e.target.value }));
  $("#g-loop-bright").addEventListener("input", e => loopChange({ brightness: +e.target.value }));
  $("#g-loop-speed").addEventListener("input", e => loopChange({ speed: +e.target.value }));
  $("#g-loop-default").addEventListener("click", () => loopChange({ src: "" }));
  $("#g-loop-file").addEventListener("click", () => $("#g-loop-input").click());
  $("#g-loop-input").addEventListener("change", async e => {
    const f = e.target.files[0]; e.target.value = "";
    if (!f) return;
    toast(`Adding ${f.name}…`);
    g = (await postFile("/api/global/logo?side=bgloop", f)).global; render(true);
    toast(g.job ? `Converting ${f.name} for the outputs… it's used as the loop once it's ready` : "Background loop saved");
  });

  // The game's stats (kept after the game).
  function renderStats(s) {
    const st = s.data.stats || {}, rows = s.data.tables.Stats || [];
    const val = k => (rows.find(r => r[0] === k) || [])[1] || "";
    $("#g-stats").replaceChildren(...(!st.kept ? ["No game stats yet."] :
      [h("b", {}, st.live ? "Stats live" : "Final stats kept"), ` from ${st.from || "a HUD"} · ${val("Game")}` +
        (st.live ? "" : ` · ${new Date(st.at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`)]));
    $("#g-stats-clear").hidden = !st.kept;
  }
  $("#g-stats-clear").addEventListener("click", () => { if (confirm("Forget the last game's stats? The stats graphics go blank until a HUD sends new ones.")) api("/api/stats/clear", {}); });

  // The tokens, and the HUDs' data.
  function renderTokens() {
    const rows = (App.state.data.tables.Global || []).slice(1);
    const list = $("#g-token-list");
    const sig = JSON.stringify(rows.map(r => r[0]));
    if (list.dataset.sig === sig) return;
    list.dataset.sig = sig;
    list.replaceChildren(...rows.map(r => {
      const t = `{{Global!${r[0]}}}`;
      return h("code", { title: "Copy", onclick: () => copy(t) }, t);
    }));
  }
  function renderFeeds(s) {
    const feeds = s.data.feeds || {};
    const box = $("#g-feeds");
    const names = Object.keys(feeds);
    if (!names.length) {
      box.replaceChildren(h("div", { class: "muted small" },
        "No game HUD is connected. In the League, VALORANT, CoD, Rocket League or Smash HUD, open GFX Engine, pick this engine and connect: its stats come in here as a data table, and its series score updates the one above."));
      return;
    }
    box.replaceChildren(...names.map(n => {
      const f = feeds[n], rows = (s.data.tables[n] || []).slice(1);
      const stale = f.age > 10;
      return h("div", { class: "feed" + (stale ? " stale" : "") },
        h("div", { class: "feed-head" }, h("span", { class: "dot" }), h("b", {}, n),
          h("span", { class: "muted small" }, `${f.game ? f.game + " · " : ""}${f.from} · ${stale ? "last heard " + Math.round(f.age) + " s ago" : "live"}`),
          f.other_version ? h("span", { class: "small", style: "color:#e0a030", title: "That PC runs a different SCC Broadcast Engine version: update both PCs to the same one" }, "⚠ different version") : null),
        h("table", {}, h("tbody", {}, ...rows.slice(0, 60).map(r => h("tr", {},
          h("td", { title: `Copy {{${n}!${r[0]}}}`, onclick: () => copy(`{{${n}!${r[0]}}}`) }, r[0]), h("td", { title: r[1] }, r[1]))))),
        rows.length > 60 ? h("div", { class: "muted small" }, `…and ${rows.length - 60} more (Data tab)`) : null);
    }));
  }

  function render(force) {
    const s = App.state;
    if (!g || force) g = JSON.parse(JSON.stringify(g || s.global));
    renderPickers();
    for (const side of ["left", "right"]) {
      const card = cards[side], t = g[side];
      for (const input of card.querySelectorAll("input[data-k]")) {
        if (document.activeElement !== input && input.value !== String(t[input.dataset.k] ?? "")) input.value = t[input.dataset.k] || (input.type === "color" ? "#000000" : "");
      }
      card.querySelector("[data-k=tag]").style.background = t.color;
      const tm = (s.teams || []).find(x => x.name && x.name.toLowerCase() === (t.name || "").trim().toLowerCase() && (!t.game || (x.game || "").toLowerCase() === t.game.toLowerCase()))
        || (s.teams || []).find(x => x.name && x.name.toLowerCase() === (t.name || "").trim().toLowerCase());
      const note = card.querySelector("[data-k=overlay-note]");
      const bits = [];
      if (tm && tm.overlay) bits.push(`On the overlays: ${tm.overlay}`);
      if (tm && tm.color2) bits.push("secondary colour " + tm.color2);
      note.textContent = bits.length ? bits.join(" · ") + " (Teams tab)" : "";
      note.hidden = !bits.length;
      const drop = card.querySelector(".logo-drop");
      const logo = t.logo ? (/^https?:/.test(t.logo) ? t.logo : "/" + encodeURI(t.logo)) : "";
      drop.classList.toggle("has", !!logo);
      drop.style.backgroundImage = logo ? `url("${logo}")` : "";
      card.querySelector("[data-k=logo-clear]").hidden = !logo;
    }
    for (const [sel, key] of [["#g-bestof", "best_of"], ["#g-game", "game"], ["#g-event", "event"], ["#g-stage", "stage"]]) {
      const el = $(sel);
      if (document.activeElement !== el) el.value = String(g[key] ?? "");
    }
    renderScore();
    if (force || !document.activeElement || !$("#g-custom").contains(document.activeElement)) renderCustom();
    renderTokens();
    renderFeeds(s);
    renderBrand(s);
    renderSponsors(force);
    renderLoop();
    renderAccent();
    renderStats(s);
  }

  // Changes from elsewhere (a HUD's score, another control panel) come in when not being edited here.
  let lastGlobal = "";
  App.on(s => {
    const sig = JSON.stringify(s.global);
    if (sig !== lastGlobal) {
      lastGlobal = sig;
      if (!Object.keys(queued).length) g = JSON.parse(JSON.stringify(s.global));
      if (App.tab === "global") render();
    } else if (App.tab === "global") { renderFeeds(s); renderStats(s); renderPickers(); }
  });
  pages.global = { shown() { if (App.state) { g = JSON.parse(JSON.stringify(App.state.global)); render(true); } } };
})();

// Outputs > Workspace: the SCC graphics this workspace doesn't have yet.
$("#ws-pack").addEventListener("click", async () => {
  const r = await api("/api/pack/import", {});
  toast(r.added.length ? `Added ${r.added.length}: ${r.added.join(", ")}` : "It has every SCC graphic already");
});
