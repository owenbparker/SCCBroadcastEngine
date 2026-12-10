// The sponsor box: covers the spectator's observer controls (camera mode and
// fog of war, bottom left) with the background loop, tinted in both teams'
// colours like the HUD's lines, and the sponsors' logos in turn on top.
// Set up in the control panel's Sponsors section (config "sponsor_box").
(function () {
  const box = document.createElement("div");
  box.id = "sponsor-box";
  const style = document.createElement("style");
  style.textContent = `
    #sponsor-box { position: absolute; overflow: hidden; display: none; isolation: isolate; background: #0b0d10; }
    #sponsor-box video, #sponsor-box .still { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }
    #sponsor-box .tint { position: absolute; inset: 0; mix-blend-mode: multiply; }
    #sponsor-box .logo { position: absolute; inset: 0; margin: auto; object-fit: contain; opacity: 0;
                         transition: opacity .6s ease; filter: drop-shadow(0 1px 3px rgba(0,0,0,.6)); }
    #sponsor-box .logo.on { opacity: 1; }
    #sponsor-box.outline { outline: 2px dashed #ffcf66; outline-offset: -2px; }`;
  document.head.appendChild(style);
  const video = document.createElement("video");
  video.muted = video.loop = video.autoplay = video.playsInline = true;
  const still = document.createElement("img");   // a static background instead of the loop
  still.className = "still";
  const tint = document.createElement("div");
  tint.className = "tint";
  const logos = [document.createElement("img"), document.createElement("img")];
  for (const l of logos) l.className = "logo";
  box.append(video, still, tint, ...logos);
  document.body.appendChild(box);

  const urlOf = p => "/" + String(p).split("/").map(encodeURIComponent).join("/");
  const lighten = (hex, amount) => {
    const n = parseInt((hex || "#888888").slice(1), 16);
    const ch = shift => Math.round(((n >> shift) & 255) + (255 - ((n >> shift) & 255)) * amount);
    return "#" + [16, 8, 0].map(sh => ch(sh).toString(16).padStart(2, "0")).join("");
  };
  let rotation = { key: "", i: 0, timer: null, front: 0 };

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

  // Logos shown in white, like the design's own (the GFX Engine's sponsors
  // say which); only in the bottom third's holder.
  let whiteOnes = new Set();

  function rotate(list, seconds) {
    const key = JSON.stringify([list, seconds, [...whiteOnes]]);
    if (key === rotation.key) return;
    rotation.key = key;
    clearInterval(rotation.timer);
    rotation.i = 0;
    for (const l of logos) l.classList.remove("on");
    if (!list.length) return;
    const show = () => {
      const img = logos[rotation.front = 1 - rotation.front];
      const p = list[rotation.i++ % list.length];
      paintWhite(img, urlOf(p), whiteOnes.has(p), whiteOnes.has(p) ? "drop-shadow(0 1px 3px rgba(0,0,0,.6))" : "");
      img.classList.add("on");
      logos[1 - rotation.front].classList.remove("on");
    };
    show();
    if (list.length > 1) rotation.timer = setInterval(show, Math.max(1, Number(seconds) || 5) * 1000);
  }

  window.renderSponsorBox = function (s) {
    const cfg = s.config, b = cfg.sponsor_box || {};
    const on = b.enabled !== false;
    box.style.display = on ? "block" : "none";
    if (!on) { video.pause(); return; }
    // With the bottom third's frame (overlay_scoreboard.js): just the logos,
    // in the design's sponsor holder; the design's own logo when none are set.
    const framed = window.BOTTOM_THIRD && window.BOTTOM_THIRD.sponsor;
    if (framed) {
      const [fx, fy, fw, fh] = framed;
      Object.assign(box.style, { left: fx + "px", top: fy + "px", width: fw + "px", height: fh + "px", background: "transparent" });
      box.classList.remove("outline");
      video.pause();
      video.style.display = still.style.display = tint.style.display = "none";
      for (const img of logos) Object.assign(img.style, { width: "100%", height: "100%" });
      whiteOnes = new Set(b.white || []);
      rotate((b.sponsors || []).length ? b.sponsors : [window.BOTTOM_THIRD.default_sponsor], b.seconds);
      return;
    }
    box.style.background = "";
    const [x, y, w, h] = b.rect || [0, 964, 304, 116];
    Object.assign(box.style, { left: x + "px", top: y + "px", width: w + "px", height: h + "px" });
    box.classList.toggle("outline", !!b.outline);
    // The background: the default loop, the HUD's video ("hud"), a still
    // image ("image", b.bg_image) or just the team colours ("colours").
    const DEFAULT = "profiles/scc-2026/bg_loop.mp4";
    const mode = ["hud", "image", "colours"].includes(b.bg_video) ? b.bg_video : "";
    const useImage = mode === "image" && b.bg_image, useVideo = mode === "" || mode === "hud";
    if (useVideo) {
      const url = urlOf(mode === "hud" ? cfg.bg_video || DEFAULT : DEFAULT);
      if (video.dataset.src !== url) { video.dataset.src = url; video.src = url; video.play().catch(() => {}); }
      else if (video.paused) video.play().catch(() => {});
      const rate = Math.min(4, Math.max(0.0625, Number(b.bg_speed) || 1));
      if (video.playbackRate !== rate) video.playbackRate = rate;
    } else if (!video.paused) video.pause();
    video.style.display = useVideo ? "" : "none";
    if (useImage && still.dataset.src !== b.bg_image) { still.dataset.src = b.bg_image; still.src = urlOf(b.bg_image); }
    still.style.display = useImage ? "" : "none";
    const tinted = b.bg_tint !== false, colours = mode === "colours" || (mode === "image" && !b.bg_image);
    const bright = Math.min(3, Math.max(0, Number(b.bg_brightness ?? 1)));
    const look = (tinted ? "grayscale(1) brightness(1.6) " : "") + (bright !== 1 ? `brightness(${bright})` : "");
    video.style.filter = still.style.filter = look;
    const l = lighten(cfg.left.color, .35), r = lighten(cfg.right.color, .35);
    if (colours) {
      // No picture: the team colours themselves, left to right.
      tint.style.display = "";
      tint.style.mixBlendMode = "normal";
      tint.style.filter = bright !== 1 ? `brightness(${bright})` : "";
      tint.style.background = `linear-gradient(to right, ${cfg.left.color} 0%, ${cfg.left.color} 25%, ${cfg.right.color} 75%, ${cfg.right.color} 100%)`;
    } else {
      tint.style.display = tinted ? "" : "none";
      tint.style.mixBlendMode = "multiply";
      tint.style.filter = "";
      tint.style.background = `linear-gradient(to right, ${l} 0%, ${l} 30%, ${r} 70%, ${r} 100%)`;
    }
    // Logos: a share of the box, centred.
    const size = Math.min(1, Math.max(0.2, Number(b.logo_size) || 0.75));
    for (const img of logos) Object.assign(img.style, { width: size * 100 + "%", height: size * 100 + "%" });
    whiteOnes = new Set();
    rotate(b.sponsors || [], b.seconds);
  };
})();
