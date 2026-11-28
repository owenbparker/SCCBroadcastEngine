// Player webcams on the R6 overlay: VDO.Ninja view links (or any page showing
// just a player's cam), typed on the Webcams page beside each player's
// in-game name. The cam of the player being spectated (read off Siege's
// spectator HUD) shows bottom middle, or the one picked by hand on the
// Webcams page. Switching between players with cams is a straight cut.
//
// Every link is kept loaded (and playing, unseen) all the time, and a cam
// only goes on air once its picture is actually playing (camlinks.js): never
// an empty, grey or "waiting" box on air. A cam can be hidden on the Webcams
// page (when it isn't working): that player then shows no cam.
(function () {
  var box = document.getElementById("cam"), videos = box.querySelector(".videos"), dummy = box.querySelector(".dummy");
  var label = box.querySelector(".cam-name span");

  // Called by the overlay every frame; show: the top bar is up and cams are on.
  window.renderCam = function (s, look, show) {
    var on = look.cams !== false, frames = {};
    if (on) (s.links || []).forEach(function (l) {
      if (l.link && !l.hidden && !frames[l.riot_id]) frames[l.riot_id] = window.SccCamLinks.frame("cam", videos, l.link);
    });
    window.SccCamLinks.sweep();
    var who = s.live || "", link = who ? frames[who] || null : null;
    var ready = !!link && window.SccCamLinks.ready(link);
    // The demo: a stand-in cam (so its place can be seen without real ones).
    var fake = !!s.demo && !ready && !!s.spec_name;
    var up = show && (ready || fake);
    // Only switched while showing: going off, the box fades out with the last
    // cam still in it.
    if (up) {
      Array.prototype.forEach.call(videos.querySelectorAll("iframe"), function (f) { f.classList.toggle("on", f === link && ready); });
      dummy.classList.toggle("on", fake);
      var name = ready ? who : s.spec_name || "";
      if (fake) dummy.querySelector("b").textContent = name;
      if (label.textContent !== name) label.textContent = name;
    }
    box.classList.toggle("on", up);
  };
})();
