// The teams' colours on the HUD: the Colour boxes on Players & Teams (the
// left / blue team and the right / orange team). Each design calls
// RLColours.apply(config, ["#blue", "#orange"]) with its own blue and orange,
// used while a box is empty or on a side's colour (see SIDE below). It sets, on the page:
//   --blue / --orange          the team colour (fills: name bars, scores, edges)
//   --blue-ink / --orange-ink  text on that colour (white, or dark on a light colour)
//   --blue-hi / --orange-hi    the colour lifted so it shows on the dark panels
// and returns { left: {c, ink, hi}, right: {...} } for things drawn in script.
(function () {
  "use strict";
  // A box on one of these hasn't been given the team's own colour: the sides'
  // colours (Blue #1BA9F5, Orange #F26522) and the HUD's first defaults. The
  // side's own colour (the design's) shows, whichever side the team is on.
  const SIDE = ["#1ba9f5", "#f26522", "#1d5fd6", "#d1892b"];
  const DARK = "#0a0e14";

  function rgb(hex) {
    const m = /^#?([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(String(hex || "").trim());
    if (!m) return null;
    let h = m[1];
    if (h.length === 3) h = h.replace(/./g, c => c + c);
    return [0, 2, 4].map(i => parseInt(h.substr(i, 2), 16));
  }
  const hex = c => "#" + c.map(v => Math.round(Math.max(0, Math.min(255, v))).toString(16).padStart(2, "0")).join("");
  function lum(c) {   // (relative luminance, as in WCAG)
    const [r, g, b] = c.map(v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  }
  const contrast = (a, b) => (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
  const mix = (c, to, t) => c.map((v, i) => v + (to[i] - v) * t);

  function one(value, fallback) {
    let c = rgb(value);
    if (!c || SIDE.includes(hex(c))) c = rgb(fallback);
    const L = lum(c);
    // Text on the colour: white, as the design has it, unless the colour is so
    // light (yellow, white, light grey...) that white won't read on it.
    const ink = contrast(L, 1) >= 2.2 ? "#ffffff" : DARK;
    // On the dark panels: a very dark colour is lifted toward white until it shows.
    let hi = c, t = 0;
    while (contrast(lum(hi), lum(rgb(DARK))) < 3 && t < 0.9) { t += 0.05; hi = mix(c, [255, 255, 255], t); }
    return { c: hex(c), ink, hi: hex(hi) };
  }

  let last = "";
  function apply(cfg, defaults) {
    cfg = cfg || {};
    const left = one((cfg.left || {}).color, defaults[0]);
    const right = one((cfg.right || {}).color, defaults[1]);
    const key = JSON.stringify([left, right]);
    if (key !== last) {
      last = key;
      const s = document.documentElement.style;
      for (const [name, t] of [["blue", left], ["orange", right]]) {
        s.setProperty("--" + name, t.c);
        s.setProperty("--" + name + "-ink", t.ink);
        s.setProperty("--" + name + "-hi", t.hi);
      }
    }
    return { left, right };
  }

  window.RLColours = { apply, one };
})();
