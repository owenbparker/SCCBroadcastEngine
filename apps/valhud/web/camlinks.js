// Cam links on the overlay (a VDO.Ninja view link, or any page showing just
// a player's cam), kept loaded and shown only once their picture is playing:
// never an empty, grey or "waiting" box on air.
//
// A VDO.Ninja link is loaded see-through (&transparent), filling the frame,
// with no on-screen controls and no sound, and tells this page what it's
// doing (its iframe API, window.postMessage): the cam counts as ready from
// a moment after its video arrives ("new-video-track-added", the moment
// covering the first frame being decoded) until it disconnects
// ("view-connection" false) or its camera is turned off
// ("remote-video-mute-state" true). Any other page counts as ready a few
// seconds after it has loaded.
//
// (The same file is in the VALORANT and CoD HUDs' web folders.)
(function () {
  var FIRST_FRAME_MS = 1200, OTHER_PAGE_MS = 3000;
  var frames = {}, used = {};

  function isVdo(link) {
    try { return /(^|\.)vdo\.ninja$|(^|\.)obs\.ninja$/.test(new URL(link).hostname); } catch (e) { return false; }
  }

  function url(link) {
    try {
      var u = new URL(link);
      if (isVdo(link)) {
        ["cover", "cleanoutput", "noaudio", "transparent"].forEach(function (p) { if (!u.searchParams.has(p)) u.searchParams.set(p, ""); });
        return u.toString().replace(/=(&|$)/g, "$1");
      }
      return u.toString();
    } catch (e) { return ""; }
  }

  function reset(f) { f._scc = { track: 0, muted: false, loaded: 0 }; }

  addEventListener("message", function (e) {
    var d = e.data;
    if (!d || typeof d !== "object" || !d.action) return;
    Object.keys(frames).forEach(function (k) {
      var f = frames[k];
      if (f.contentWindow !== e.source) return;
      var st = f._scc;
      if (d.action === "new-video-track-added" && d.value !== false) {
        if (!st.track) st.track = Date.now();
      } else if ((d.action === "view-connection" && d.value === false) || d.action === "end-view-connection" ||
                 d.action === "hungup" || d.action === "reloading" || d.action === "reload") {
        st.track = 0; st.muted = false;
      } else if (d.action === "remote-video-mute-state") {
        st.muted = !!d.value;
      }
    });
  });

  // The frame for a link at one place (key), made (and loaded) the first time;
  // a frame reloads when moved, so each place keeps its own.
  function frame(key, parent, link, before) {
    var src = url(link);
    if (!src) return null;
    var id = key + "|" + src, f = frames[id];
    if (!f) {
      f = frames[id] = document.createElement("iframe");
      f.allow = "autoplay; fullscreen";
      f.setAttribute("allowtransparency", "true");
      f.style.background = "transparent";
      f._vdo = isVdo(src);
      reset(f);
      f.addEventListener("load", function () { f._scc.loaded = Date.now(); });
      f.src = src;
      parent.insertBefore(f, before || null);
    }
    used[id] = true;
    return f;
  }

  // Is the frame's cam playing (so it can go on air)?
  function ready(f) {
    if (!f) return false;
    var st = f._scc, now = Date.now();
    if (f._vdo) return !!st.track && !st.muted && now - st.track >= FIRST_FRAME_MS;
    return !!st.loaded && now - st.loaded >= OTHER_PAGE_MS;
  }

  // Frames not asked for since the last sweep are closed.
  function sweep() {
    Object.keys(frames).forEach(function (k) {
      if (!used[k]) { frames[k].remove(); delete frames[k]; }
    });
    used = {};
  }

  window.SccCamLinks = { url: url, frame: frame, ready: ready, sweep: sweep };
})();
