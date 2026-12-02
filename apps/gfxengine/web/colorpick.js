// SCC Broadcast Engine: the colour popup and the eyedropper.
// (One file, the same in apps/gfxengine/web and apps/hudbuilder/web:
// tests/test_colorpick.py checks the copies match.)
//
// The app window is WebView2, where the browser's own colour popup has an
// eyedropper that doesn't pick anything (and window.EyeDropper doesn't
// either). So:
//  - SCCColour.eyedrop() asks the app, which takes the next click anywhere on
//    the screen and reads that pixel off the screen (sccbe/eyedrop.py, via the
//    window at the top: web/winframe.js). In a web browser (no app) it uses
//    the browser's own EyeDropper where there is one.
//  - Every <input type="color"> on the page opens this popup instead of the
//    browser's: colour square, hue, hex, R G B, recent colours and a working
//    eyedropper. The input gets "input" events while the colour changes and
//    one "change" when the popup closes, like the browser's own.
(function () {
  "use strict";
  if (window.SCCColour) return;

  // --- colour maths -----------------------------------------------------------
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  function parseHex(s) {
    s = String(s || "").trim().replace(/^#/, "");
    if (/^[0-9a-f]{3}$/i.test(s)) s = s.split("").map(c => c + c).join("");
    if (!/^[0-9a-f]{6}$/i.test(s)) {
      const m = /^rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)/i.exec("" + arguments[0]);
      return m ? [+m[1], +m[2], +m[3]].map(v => clamp(v, 0, 255)) : null;
    }
    return [0, 2, 4].map(i => parseInt(s.slice(i, i + 2), 16));
  }
  const toHex = rgb => "#" + rgb.map(v => clamp(Math.round(v), 0, 255).toString(16).padStart(2, "0")).join("");
  function rgbToHsv([r, g, b]) {
    r /= 255; g /= 255; b /= 255;
    const mx = Math.max(r, g, b), mn = Math.min(r, g, b), d = mx - mn;
    let h = 0;
    if (d) h = mx === r ? ((g - b) / d) % 6 : mx === g ? (b - r) / d + 2 : (r - g) / d + 4;
    return [(h * 60 + 360) % 360, mx ? d / mx : 0, mx];
  }
  function hsvToRgb([h, s, v]) {
    const f = n => { const k = (n + h / 60) % 6; return v - v * s * Math.max(0, Math.min(k, 4 - k, 1)); };
    return [f(5) * 255, f(3) * 255, f(1) * 255];
  }

  // --- a short note at the bottom of the page ----------------------------------
  function note(text) {
    const n = document.createElement("div");
    n.className = "sccc-note";
    n.textContent = text;
    document.body.appendChild(n);
    setTimeout(() => n.remove(), 4000);
  }

  // --- the eyedropper -----------------------------------------------------------
  let seq = 0;
  function askTop() {
    // The app window at the top (web/winframe.js): null = it can't (not the app).
    return new Promise(resolve => {
      const id = "e" + Date.now() + "-" + (++seq);
      let started = false;
      const done = v => { window.removeEventListener("message", on); clearTimeout(t); resolve(v); };
      const on = e => {
        const d = e.data;
        if (!d || typeof d !== "object" || d.id !== id || e.source !== window.top) return;
        if (d.sccbeEyedrop === "started") { started = true; clearTimeout(t); }
        else if (d.sccbeEyedrop === "result") done(d.native === false ? null : { color: d.color || null });
      };
      window.addEventListener("message", on);
      const t = setTimeout(() => { if (!started) done(null); }, 900);
      try { window.top.postMessage({ sccbeEyedrop: "ask", id }, "*"); } catch (e) { done(null); }
    });
  }
  async function browserDropper() {
    if (!window.EyeDropper) return undefined;
    try {
      const r = await new window.EyeDropper().open();
      const rgb = parseHex(r && r.sRGBHex);
      return rgb ? toHex(rgb) : null;
    } catch (e) { return null; }   // (Esc)
  }
  let dropping = false;
  async function eyedrop() {
    if (dropping) return null;
    dropping = true;
    try {
      // The app: this page at the top of the window, or in a frame under it.
      const api = window.pywebview && window.pywebview.api;
      if (window.top === window && typeof window.sccbeEyedrop === "function") return await window.sccbeEyedrop();
      if (window.top === window && api && typeof api.win_eyedrop === "function") {
        try { const r = await api.win_eyedrop(); return r && r.color || null; } catch (e) { return null; }
      }
      if (window.top !== window) {
        const r = await askTop();
        if (r) return r.color ? toHex(parseHex(r.color)) : null;
      }
      const c = await browserDropper();
      if (c === undefined) { note("No eyedropper in this browser: use the app, Chrome or Edge"); return null; }
      return c;
    } finally { dropping = false; }
  }

  // --- recent colours -------------------------------------------------------------
  const RKEY = "sccbe-recent-colours";
  function recent() { try { return (JSON.parse(localStorage.getItem(RKEY)) || []).filter(c => parseHex(c)).slice(0, 10); } catch (e) { return []; } }
  function remember(c) {
    const list = [c].concat(recent().filter(x => x !== c)).slice(0, 10);
    try { localStorage.setItem(RKEY, JSON.stringify(list)); } catch (e) { /* private window */ }
  }

  // --- the popup ------------------------------------------------------------------
  let pop = null;
  function close(commit) {
    if (!pop) return;
    const p = pop;
    pop = null;
    p.el.remove();
    document.removeEventListener("mousedown", p.outside, true);
    document.removeEventListener("keydown", p.keys, true);
    window.removeEventListener("resize", p.reposition);
    if (!commit && p.input.value !== p.start) {
      p.input.value = p.start;
      p.input.dispatchEvent(new Event("input", { bubbles: true }));
    }
    if (p.input.value !== p.start) {
      remember(p.input.value);
      p.input.dispatchEvent(new Event("change", { bubbles: true }));
    }
  }

  function open(input) {
    close(true);
    const start = (parseHex(input.value) ? toHex(parseHex(input.value)) : "#000000");
    let hsv = rgbToHsv(parseHex(start));
    const el = document.createElement("div");
    el.className = "sccc-pop";
    el.innerHTML =
      '<div class="sccc-sv"><div class="sccc-sv-w"></div><div class="sccc-sv-b"></div><i class="sccc-sv-k"></i></div>' +
      '<div class="sccc-row"><button type="button" class="sccc-drop" title="Eyedropper: click anywhere on the screen to take its colour (Esc cancels)">' +
      '<svg viewBox="0 0 24 24" width="16" height="16"><path fill="currentColor" d="M20.7 5.6 18.4 3.3a1 1 0 0 0-1.4 0l-3.1 3.1-1.3-1.3-1.4 1.4 1.4 1.4L4 16.5V20h3.5l8.6-8.6 1.4 1.4 1.4-1.4-1.3-1.3 3.1-3.1a1 1 0 0 0 0-1.4ZM6.7 18H6v-.7l8.6-8.6.7.7Z"/></svg></button>' +
      '<span class="sccc-sw"><i class="sccc-old"></i><i class="sccc-new"></i></span>' +
      '<div class="sccc-hue"><i class="sccc-hue-k"></i></div></div>' +
      '<div class="sccc-fields"><label class="sccc-hex">HEX<input maxlength="7" spellcheck="false"></label>' +
      '<label>R<input type="number" min="0" max="255" data-c="0"></label><label>G<input type="number" min="0" max="255" data-c="1"></label><label>B<input type="number" min="0" max="255" data-c="2"></label></div>' +
      '<div class="sccc-recent"></div>';
    document.body.appendChild(el);
    const $ = s => el.querySelector(s);
    const sv = $(".sccc-sv"), svK = $(".sccc-sv-k"), hue = $(".sccc-hue"), hueK = $(".sccc-hue-k");
    const hex = $(".sccc-hex input"), chans = [...el.querySelectorAll("[data-c]")], neu = $(".sccc-new");
    $(".sccc-old").style.background = start;
    $(".sccc-old").title = "Back to " + start;
    $(".sccc-old").onclick = () => setColour(start);

    function paint(skip) {
      const rgb = hsvToRgb(hsv), c = toHex(rgb);
      sv.style.background = `hsl(${hsv[0]}, 100%, 50%)`;
      svK.style.left = (hsv[1] * 100) + "%";
      svK.style.top = ((1 - hsv[2]) * 100) + "%";
      svK.style.background = c;
      hueK.style.left = (hsv[0] / 360 * 100) + "%";
      neu.style.background = c;
      if (skip !== "hex") hex.value = c;
      if (skip !== "rgb") chans.forEach((n, i) => { n.value = Math.round(rgb[i]); });
      return c;
    }
    function emit(skip) {
      const c = paint(skip);
      if (input.value !== c) {
        input.value = c;
        input.dispatchEvent(new Event("input", { bubbles: true }));
      }
    }
    function setColour(c, skip) {
      const rgb = parseHex(c);
      if (!rgb) return;
      const h = rgbToHsv(rgb);
      // (grey / black keep the hue they had, so the square doesn't jump to red)
      if (h[1] === 0 || h[2] === 0) h[0] = hsv[0];
      hsv = h;
      emit(skip);
    }
    function drag(target, fn) {
      target.addEventListener("pointerdown", e => {
        if (e.button !== 0) return;
        e.preventDefault();
        target.setPointerCapture(e.pointerId);
        const move = ev => { const r = target.getBoundingClientRect(); fn(clamp((ev.clientX - r.left) / r.width, 0, 1), clamp((ev.clientY - r.top) / r.height, 0, 1)); };
        const up = () => { target.removeEventListener("pointermove", move); target.removeEventListener("pointerup", up); target.removeEventListener("pointercancel", up); };
        target.addEventListener("pointermove", move);
        target.addEventListener("pointerup", up);
        target.addEventListener("pointercancel", up);
        move(e);
      });
    }
    drag(sv, (x, y) => { hsv = [hsv[0], x, 1 - y]; emit(); });
    drag(hue, x => { hsv = [Math.min(x * 360, 359.9), hsv[1], hsv[2]]; emit(); });
    hex.addEventListener("input", () => { if (parseHex(hex.value) && /^#?([0-9a-f]{3}|[0-9a-f]{6})$/i.test(hex.value.trim())) setColour(hex.value, "hex"); });
    hex.addEventListener("blur", () => paint());
    chans.forEach(n => n.addEventListener("input", () => {
      const rgb = chans.map(x => clamp(+x.value || 0, 0, 255));
      setColour(toHex(rgb), "rgb");
    }));
    $(".sccc-drop").addEventListener("click", async e => {
      e.preventDefault();
      el.classList.add("sccc-picking");
      const c = await eyedrop();
      if (pop && pop.el === el) {
        el.classList.remove("sccc-picking");
        if (c) setColour(c);
      }
    });
    const rec = $(".sccc-recent");
    for (const c of recent()) {
      const b = document.createElement("button");
      b.type = "button"; b.title = c; b.style.background = c;
      b.onclick = () => setColour(c);
      rec.appendChild(b);
    }
    rec.hidden = !rec.children.length;

    function reposition() {
      const r = input.getBoundingClientRect(), w = el.offsetWidth, h = el.offsetHeight;
      let x = r.left, y = r.bottom + 6;
      if (x + w > innerWidth - 8) x = innerWidth - w - 8;
      if (y + h > innerHeight - 8) y = Math.max(8, r.top - h - 6);
      el.style.left = Math.max(8, x) + "px";
      el.style.top = y + "px";
    }
    const outside = e => {
      if (el.contains(e.target) || e.target === input) return;
      close(true);
    };
    const keys = e => {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(false); }
      else if (e.key === "Enter" && el.contains(e.target)) { e.preventDefault(); close(true); }
    };
    pop = { el, input, start: input.value, outside, keys, reposition };
    paint();
    reposition();
    document.addEventListener("mousedown", outside, true);
    document.addEventListener("keydown", keys, true);
    window.addEventListener("resize", reposition);
  }

  // Every colour input on the page opens this popup, not the browser's.
  document.addEventListener("click", e => {
    const t = e.target;
    if (!(t instanceof HTMLInputElement) || t.type !== "color" || t.disabled || t.dataset.nativePicker != null) return;
    e.preventDefault();
    if (pop && pop.input === t) return close(true);
    open(t);
  }, true);

  const css = `
.sccc-pop { position: fixed; z-index: 100000; width: 244px; padding: 10px; border-radius: 10px; background: var(--panel, #1c1c21); color: var(--text, #e8e8ee);
  border: 1px solid var(--line, rgba(255,255,255,.12)); box-shadow: 0 14px 40px rgba(0,0,0,.5); font: 12px/1.2 system-ui, "Segoe UI", sans-serif; user-select: none; }
.sccc-pop.sccc-picking { visibility: hidden; }
.sccc-sv { position: relative; height: 150px; border-radius: 6px; cursor: crosshair; touch-action: none; }
.sccc-sv-w, .sccc-sv-b { position: absolute; inset: 0; border-radius: 6px; }
.sccc-sv-w { background: linear-gradient(to right, #fff, rgba(255,255,255,0)); }
.sccc-sv-b { background: linear-gradient(to top, #000, rgba(0,0,0,0)); }
.sccc-sv-k { position: absolute; width: 12px; height: 12px; margin: -7px 0 0 -7px; border: 2px solid #fff; border-radius: 50%; box-shadow: 0 0 0 1px rgba(0,0,0,.5); pointer-events: none; }
.sccc-row { display: flex; align-items: center; gap: 8px; margin-top: 10px; }
.sccc-drop { flex: none; width: 30px; height: 30px; padding: 0; display: grid; place-items: center; border-radius: 7px; border: 1px solid var(--line, rgba(255,255,255,.14));
  background: var(--panel2, rgba(255,255,255,.06)); color: inherit; cursor: pointer; }
.sccc-drop:hover { border-color: var(--accent, #4c8dff); color: var(--accent, #4c8dff); }
.sccc-sw { flex: none; display: flex; width: 34px; height: 22px; border-radius: 5px; overflow: hidden; border: 1px solid rgba(255,255,255,.25);
  background: repeating-conic-gradient(#888 0 25%, #ccc 0 50%) 0 0 / 8px 8px; }
.sccc-sw i { flex: 1; }
.sccc-old { cursor: pointer; }
.sccc-hue { position: relative; flex: 1; height: 12px; border-radius: 6px; cursor: pointer; touch-action: none;
  background: linear-gradient(to right, #f00, #ff0 17%, #0f0 33%, #0ff 50%, #00f 67%, #f0f 83%, #f00); }
.sccc-hue-k { position: absolute; top: 50%; width: 14px; height: 14px; margin: -7px 0 0 -7px; border: 2px solid #fff; border-radius: 50%; box-shadow: 0 0 0 1px rgba(0,0,0,.5); pointer-events: none; }
.sccc-fields { display: grid; grid-template-columns: 1.7fr 1fr 1fr 1fr; gap: 6px; margin-top: 10px; }
.sccc-fields label { display: flex; flex-direction: column-reverse; align-items: center; gap: 3px; margin: 0; font-size: 10px; letter-spacing: .04em; color: var(--muted, #9a9aa6); }
.sccc-fields input { width: 100%; box-sizing: border-box; min-width: 0; height: 26px; padding: 0 4px; text-align: center; border-radius: 5px; font: 12px ui-monospace, Consolas, monospace;
  border: 1px solid var(--line, rgba(255,255,255,.14)); background: var(--bg, #111114); color: inherit; -moz-appearance: textfield; }
.sccc-fields input::-webkit-inner-spin-button { -webkit-appearance: none; margin: 0; }
.sccc-recent { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 10px; padding-top: 8px; border-top: 1px solid var(--line, rgba(255,255,255,.1)); }
.sccc-recent[hidden] { display: none; }
.sccc-recent button { width: 18px; height: 18px; padding: 0; border-radius: 4px; border: 1px solid rgba(255,255,255,.3); cursor: pointer; }
.sccc-note { position: fixed; z-index: 100001; left: 50%; bottom: 20px; transform: translateX(-50%); padding: 8px 14px; border-radius: 8px;
  background: rgba(20,20,24,.95); color: #f2f2f5; font: 13px system-ui, "Segoe UI", sans-serif; box-shadow: 0 8px 24px rgba(0,0,0,.4); }
`;
  const style = document.createElement("style");
  style.textContent = css;
  (document.head || document.documentElement).appendChild(style);

  window.SCCColour = { eyedrop, open, close, parseHex, toHex };
})();
