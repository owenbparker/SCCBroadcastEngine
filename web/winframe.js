// The app window has no Windows title bar (sccbe/winframe.py). This draws the
// window buttons (the glass capsule right of the top bar), drags the window by
// the top bar's empty space, double-click maximises, and the window's edges
// resize it. Only in the app window: in a web browser none of this shows.
(function () {
  // With "snap" (Windows), a drag is handed to Windows' own move / size loop,
  // so Windows Snap, Snap Layouts and Win+arrows work; otherwise the page
  // moves the window itself.
  let W = null, maxed = false, act = null, busy = false, want = null, snap = false, lastDown = 0, lastXY = [0, 0];
  const body = document.body;
  const NOT_DRAG = "a, button, input, select, textarea, .chip, .t, .menu, [data-menu], [data-go]";

  function setMax(on) {
    maxed = !!on;
    body.classList.toggle("maxed", maxed);
    const b = document.querySelector('#wincaps [data-w="max"]');
    if (b) b.title = maxed ? "Restore" : "Maximise";
  }
  async function toggleMax() {
    try { const st = await W.win_toggle_max(); setMax(st && st.maximized); } catch (e) { /* closing */ }
  }
  // Windows can maximise / restore the window itself (Snap, Win+arrows): follow it.
  let syncT = null;
  function syncState() {
    clearTimeout(syncT);
    syncT = setTimeout(async () => {
      try { const st = await W.win_state(); if (st) setMax(st.maximized); } catch (e) { /* closing */ }
    }, 120);
  }
  async function native(edge) {
    try { return !!(await W.win_begin(edge)); } catch (e) { return false; }
  }

  // One window call in flight at a time; mouse moves in between only keep the latest.
  function send(fn) {
    want = fn;
    if (busy) return;
    busy = true;
    const go = want; want = null;
    Promise.resolve(go()).catch(() => {}).finally(() => { busy = false; if (want) send(want); });
  }

  function end() {
    act = null;
    body.classList.remove("winmoving");
    window.removeEventListener("mousemove", onMove, true);
    window.removeEventListener("mouseup", end, true);
  }
  function begin(a) {
    act = a;
    body.classList.add("winmoving");
    window.addEventListener("mousemove", onMove, true);
    window.addEventListener("mouseup", end, true);
  }

  async function startDrag(ev) {
    if (snap && await native("caption")) return;
    const dpr = window.devicePixelRatio || 1;
    let r = null;
    if (maxed) {
      const ratio = ev.clientX / Math.max(1, window.innerWidth);
      r = await W.win_drag_out(ev.screenX * dpr, ev.screenY * dpr, ratio);
      setMax(false);
    } else {
      r = await W.win_rect();
    }
    if (!r) return begin({ kind: "drag", sx: ev.screenX, sy: ev.screenY, r: [window.screenX, window.screenY], dpr: 1 });   // not Windows: pywebview's own move
    begin({ kind: "drag", sx: ev.screenX, sy: ev.screenY, r, dpr });
  }

  async function startResize(ev, edge) {
    if (snap && await native(edge)) return;
    const r = await W.win_rect();
    if (!r) return;
    begin({ kind: "size", edge, sx: ev.screenX, sy: ev.screenY, r, dpr: window.devicePixelRatio || 1 });
  }

  function onMove(ev) {
    if (!act) return;
    if (!(ev.buttons & 1)) return end();
    const dx = (ev.screenX - act.sx) * act.dpr, dy = (ev.screenY - act.sy) * act.dpr;
    const [x, y, w, h] = act.r;
    if (act.kind === "drag") {
      const nx = Math.round(x + dx), ny = Math.round(y + dy);
      return send(() => W.win_move(nx, ny));
    }
    const minW = 1100 * act.dpr, minH = 680 * act.dpr, e = act.edge;
    let nx = x, ny = y, nw = w, nh = h;
    if (e.includes("e")) nw = Math.max(minW, w + dx);
    if (e.includes("s")) nh = Math.max(minH, h + dy);
    if (e.includes("w")) { nw = Math.max(minW, w - dx); nx = x + w - nw; }
    if (e.includes("n")) { nh = Math.max(minH, h - dy); ny = y + h - nh; }
    const rect = [nx, ny, nw, nh].map(Math.round);
    send(() => W.win_set_rect(rect[0], rect[1], rect[2], rect[3], act ? act.dpr : 1));
  }

  function dragArea(ev) {
    if (ev.button !== 0) return false;
    const t = ev.target;
    if (!t.closest("#bar, #wincaps")) return false;
    return !t.closest(NOT_DRAG);
  }

  function setup(api) {
    W = api;
    body.classList.add("frameless");
    document.getElementById("wincaps").hidden = false;
    document.getElementById("wedges").hidden = false;
    if (typeof fitBar === "function") fitBar();

    document.getElementById("wincaps").addEventListener("click", ev => {
      const b = ev.target.closest("[data-w]");
      if (!b) return;
      const w = b.dataset.w;
      if (w === "min") W.win_minimize();
      else if (w === "max") toggleMax();
      else if (w === "close") W.win_close();
    });
    document.addEventListener("mousedown", ev => {
      if (!dragArea(ev)) return;
      ev.preventDefault();
      // Double-click maximises / restores. Counted here, because when Windows
      // runs the drag the page never sees the first click's mouse-up.
      const now = Date.now(), near = Math.abs(ev.screenX - lastXY[0]) < 6 && Math.abs(ev.screenY - lastXY[1]) < 6;
      if (now - lastDown < 500 && near) {
        lastDown = 0;
        end();
        toggleMax();
        return;
      }
      lastDown = now; lastXY = [ev.screenX, ev.screenY];
      startDrag(ev);
    });
    window.addEventListener("resize", syncState);
    document.getElementById("wedges").addEventListener("mousedown", ev => {
      const e = ev.target.dataset && ev.target.dataset.e;
      if (!e || ev.button !== 0) return;
      ev.preventDefault();
      startResize(ev, e);
    });
  }

  async function init() {
    const api = window.pywebview && window.pywebview.api;
    if (!api || typeof api.win_state !== "function" || W) return;
    try {
      const st = await api.win_state();
      if (!st || !st.native) return;
      snap = !!st.snap && typeof api.win_begin === "function";
      setup(api);
      setMax(st.maximized);
    } catch (e) { /* an older window without the buttons */ }
  }
  if (window.top === window) {
    window.addEventListener("pywebviewready", init);
    init();
  }
})();

// The eyedropper for the parts' pages (Composer, HUD Builder ...). They're in
// frames from other ports, where pywebview's api isn't, and WebView2's own
// eyedropper doesn't pick anything. A page asks with postMessage
// {sccbeEyedrop: "ask", id}; the app (sccbe/eyedrop.py) takes the next click
// anywhere on the screen and the answer goes back as
// {sccbeEyedrop: "result", id, color}. {sccbeEyedrop: "hello"} asks whether
// the app can do it ({sccbeEyedrop: "ready", native}).
(function () {
  if (window.top !== window) return;
  const api = () => { const a = window.pywebview && window.pywebview.api; return a && typeof a.win_eyedrop === "function" ? a : null; };
  let hint = null, peekT = null, busy = false;
  function showHint(on) {
    if (!on) { if (hint) hint.remove(); hint = null; clearInterval(peekT); return; }
    hint = document.createElement("div");
    hint.className = "eyedrop-hint";
    hint.innerHTML = '<div class="eyedrop-cover"></div><div class="eyedrop-bar"><i></i><b>Click anywhere on the screen to take its colour</b><span>Esc or right-click cancels</span><code></code></div>';
    document.body.appendChild(hint);
    const sw = hint.querySelector("i"), code = hint.querySelector("code");
    peekT = setInterval(async () => {
      const a = api(); if (!a || typeof a.win_eyedrop_peek !== "function") return;
      try { const p = await a.win_eyedrop_peek(); if (p && p.color && hint) { sw.style.background = p.color; code.textContent = p.color; } } catch (e) { /* closing */ }
    }, 80);
  }
  async function pick() {
    const a = api();
    if (!a || busy) return null;
    busy = true;
    showHint(true);
    try { const r = await a.win_eyedrop(); return r && r.color || null; }
    catch (e) { return null; }
    finally { busy = false; showHint(false); }
  }
  window.sccbeEyedrop = pick;
  window.addEventListener("keydown", e => {
    if (e.key === "Escape" && busy) { const a = api(); if (a && a.win_eyedrop_cancel) a.win_eyedrop_cancel(); }
  }, true);
  window.addEventListener("message", async e => {
    const d = e.data;
    if (!d || typeof d !== "object" || !d.sccbeEyedrop || !e.source) return;
    // (any page in this window: this PC's parts, or a GFX Engine on another PC; the answer is only a colour)
    if (!/^https?:/.test(e.origin)) return;
    if (d.sccbeEyedrop === "hello") {
      e.source.postMessage({ sccbeEyedrop: "ready", native: !!api() }, e.origin);
    } else if (d.sccbeEyedrop === "ask") {
      if (api() && !busy) e.source.postMessage({ sccbeEyedrop: "started", id: d.id }, e.origin);
      const color = api() ? await pick() : null;
      e.source.postMessage({ sccbeEyedrop: "result", id: d.id, color, native: !!api() }, e.origin);
    }
  });
})();
