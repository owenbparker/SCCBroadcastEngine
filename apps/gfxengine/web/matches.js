// Saved match stats ("Save stats and export data"): kept on this PC by the
// engine (matchstats.py) for Head to Head and Recent Results, and downloaded
// as a zip of matches.csv, players.csv and matches.json.
"use strict";

(function savedMatches() {
  let rev = -1;
  window.saveMatchStats = async () => {
    try {
      const r = await api("/api/matches/save", {});
      const m = r.saved;
      toast(`Saved ${m.team1 || "?"} ${m.score1}-${m.score2} ${m.team2 || "?"}${m.map > 1 ? ` (map ${m.map})` : ""}${m.players ? `, ${m.players} players' stats` : ""}`);
      location.href = `/api/matches/export?id=${encodeURIComponent(m.id)}`;
    } catch (e) { /* (api said why) */ }
  };
  const when = t => new Date(t * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  async function load() {
    const box = $("#ms-rows");
    if (!box) return;
    const r = await fetch("/api/matches").then(x => x.json()).catch(() => ({ matches: [] }));
    const list = r.matches || [];
    $("#ms-count").textContent = list.length ? `${list.length} saved` : "";
    $("#ms-export-all").hidden = !list.length;
    box.replaceChildren(...(list.length ? list.slice(0, 60).map(m => h("div", { class: "ms-row" },
      h("span", { class: "muted small" }, when(m.saved_at)),
      h("span", { class: "ms-game small" }, m.game_name || ""),
      h("b", {}, `${m.team1} ${m.score1}-${m.score2} ${m.team2}`),
      h("span", { class: "muted small" }, [m.stage, m.map > 1 || m.map_score ? `map ${m.map}${m.map_score ? ` ${m.map_score}` : ""}` : "", m.players ? `${m.players} players` : "no player stats"].filter(Boolean).join(" · ")),
      h("div", { class: "spacer" }),
      h("button", { class: "ghost small", title: "Download this one (CSV + JSON)", onclick: () => { location.href = `/api/matches/export?id=${encodeURIComponent(m.id)}`; } }, "Export"),
      h("button", { class: "ghost small", title: "Delete (a copy is kept: Put back deleted)", onclick: async () => {
        if (!confirm(`Delete the saved match ${m.team1} vs ${m.team2}? Head to Head and Recent Results stop counting it.`)) return;
        await api("/api/matches/delete", { id: m.id }); } }, "✕")))
      : [h("div", { class: "muted small" }, "No saved matches yet. After a map or a series, press Save stats and export data.")]),
      h("div", { class: "row-gap" }, h("button", { class: "ghost small", title: "Puts back every saved match deleted here", onclick: async () => {
        const x = await api("/api/matches/restore", {}); toast(x.restored ? `Put back ${x.restored} saved match${x.restored === 1 ? "" : "es"}` : "Nothing deleted to put back"); } }, "Put back deleted")));
  }
  $("#ms-save") && $("#ms-save").addEventListener("click", () => window.saveMatchStats());
  $("#ms-export-all") && $("#ms-export-all").addEventListener("click", () => { location.href = "/api/matches/export"; });
  App.on(s => {
    const m = (s.data && s.data.matches) || {};
    if (m.rev !== rev) { rev = m.rev; load(); }
  });
})();
