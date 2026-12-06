// The HUD's state for an overlay page, and its frame meter.
//
// SCCState(onState): calls onState(state) with the app's state: pushed by
// the app whenever it changes (/api/state/stream, server-sent events), or,
// when that can't be had (an older app, the stream cut off while the app
// restarts), asked for every 250 ms as before (/api/state) until the stream
// is back. While the page is hidden (OBS: a source that isn't showing) a new
// state is used at most once a second (as the browser held the asking back
// before), and the latest at once when it shows again.
//
// SCCPerf: while SCC Broadcast Engine's Settings > Performance is open (the
// state says app.perf_watch), the page counts its frames and the ones longer
// than 50 ms and sends a summary to /api/perf/frame every 5 s. Otherwise it
// does nothing at all.
(function () {
  var LONG_MS = 50, REPORT_MS = 5000;

  window.SCCPerf = (function () {
    var on = false, raf = 0, timer = 0, frames = 0, long = 0, worst = 0, last = 0, since = 0;
    var page = location.pathname + (location.search.indexOf("design=") >= 0 ? location.search : "");
    function tick(t) {
      if (last) {
        var d = t - last;
        if (d > LONG_MS) long++;
        if (d > worst) worst = d;
      }
      last = t;
      frames++;
      raf = requestAnimationFrame(tick);
    }
    function send() {
      var now = performance.now(), secs = Math.max(0.001, (now - since) / 1000);
      var body = { page: page, fps: frames / secs, long_frames: long, worst_ms: worst, seconds: secs,
        hidden: document.hidden, width: innerWidth, height: innerHeight };
      frames = 0; long = 0; worst = 0; since = now;
      fetch("/api/perf/frame", { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "text/plain" } })
        .then(function (r) { return r.json(); })
        .then(function (r) { if (r && r.watch === false) stop(); })
        .catch(function () {});
    }
    function start() {
      if (on) return;
      on = true; frames = 0; long = 0; worst = 0; last = 0; since = performance.now();
      raf = requestAnimationFrame(tick);
      timer = setInterval(send, REPORT_MS);
    }
    function stop() {
      if (!on) return;
      on = false;
      cancelAnimationFrame(raf);
      clearInterval(timer);
    }
    // (no frames while hidden: the gap isn't a long frame)
    document.addEventListener("visibilitychange", function () { last = 0; });
    return { watch: function (want) { if (want) start(); }, stop: stop };
  })();

  window.SCCState = function (onState, every) {
    every = every || 250;
    var es = null, polling = false, pollTimer = 0, latest = null, usedAt = 0, hiddenTimer = 0;

    function flush() {
      hiddenTimer = 0;
      if (!latest) return;
      var s = latest;
      latest = null;
      usedAt = Date.now();
      try { onState(s); } catch (e) { if (window.console) console.warn(e); }
      if (s.app && s.app.perf_watch) SCCPerf.watch(true);
    }
    function use(s) {
      latest = s;
      if (!document.hidden) return flush();
      if (!hiddenTimer) hiddenTimer = setTimeout(flush, Math.max(0, 1000 - (Date.now() - usedAt)));
    }
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden && latest) { clearTimeout(hiddenTimer); flush(); }
    });

    function poll() {
      pollTimer = 0;
      if (!polling) return;
      fetch("/api/state", { cache: "no-store" })
        .then(function (r) { return r.json(); })
        .then(function (s) { if (polling) use(s); })
        .catch(function (e) { if (window.console) console.warn(e); })
        .then(function () { if (polling && !pollTimer) pollTimer = setTimeout(poll, every); });
    }
    function startPolling() {
      if (polling) return;
      polling = true;
      poll();
    }
    function stopPolling() {
      polling = false;
      clearTimeout(pollTimer);
      pollTimer = 0;
    }
    function stream() {
      if (!window.EventSource) return startPolling();
      var got = false;
      es = new EventSource("/api/state/stream");
      es.onmessage = function (e) {
        var s;
        try { s = JSON.parse(e.data); } catch (err) { return; }
        got = true;
        stopPolling();
        use(s);
      };
      es.onerror = function () {
        // (the app restarting, or no stream in it: asked for meanwhile,
        // and the stream tried again)
        if (es) es.close();
        es = null;
        startPolling();
        setTimeout(stream, got ? 1000 : 10000);
      };
    }
    stream();
  };
})();
