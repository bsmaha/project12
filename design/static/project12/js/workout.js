/* Project12 workout enhancements. Progressive: every form still posts without JS.
   No framework. Hooks are data-p12-* attributes; see docs/DESIGN-HANDOFF.md. */
(function () {
  "use strict";

  // Rep counter: +/- update the number input, the primary button label and the delta line.
  document.querySelectorAll("[data-p12-counter]").forEach(function (root) {
    var input = root.querySelector("input[type=number]");
    var target = parseInt(root.dataset.target, 10);
    var unit = root.dataset.unit || "reps";
    var form = input.form;
    var submit = form && form.querySelector("[data-p12-primary]");
    var delta = root.querySelector("[data-p12-delta]");
    function render() {
      var n = Math.max(0, parseInt(input.value, 10) || 0);
      input.value = n;
      var partial = n < target;
      if (submit) submit.textContent = n === target ? "Done · " + n + " " + unit : "Log " + n + " of " + target + (partial ? " · partial" : "");
      if (delta) {
        delta.textContent = n === target ? "Matches target" : (partial ? "Partial · " : "Extra · ") + n + " of " + target;
        delta.classList.toggle("is-partial", partial);
      }
    }
    root.querySelectorAll("[data-step]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        input.value = (parseInt(input.value, 10) || 0) + parseInt(btn.dataset.step, 10);
        render();
      });
    });
    input.addEventListener("input", render);
    render();
  });

  // Timers count from server timestamps, so a locked phone or background tab stays correct.
  // data-ends-at: ISO end time (countdown). data-started-at: ISO start (count-up hold).
  function fmt(s) { s = Math.max(0, Math.round(s)); return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"); }
  document.querySelectorAll("[data-p12-timer]").forEach(function (root) {
    var out = root.querySelector("[data-p12-time]");
    var fill = root.querySelector("[data-p12-fill]");
    var label = root.querySelector("[data-p12-label]");
    var total = parseFloat(root.dataset.total || "0");
    var endsAt = root.dataset.endsAt ? Date.parse(root.dataset.endsAt) : null;
    var startedAt = root.dataset.startedAt ? Date.parse(root.dataset.startedAt) : null;
    var pausedLeft = null;
    function left() { return pausedLeft !== null ? pausedLeft : (endsAt - Date.now()) / 1000; }
    function tick() {
      var s;
      if (endsAt) {
        s = left();
        if (label) label.textContent = s <= 0 ? "Rest done · ready when you are" : (pausedLeft !== null ? "Rest paused" : "Rest");
      } else if (startedAt) {
        s = (Date.now() - startedAt) / 1000;
      } else return;
      out.textContent = fmt(s);
      if (fill && total) fill.style.width = Math.min(100, Math.max(0, endsAt ? (1 - s / total) * 100 : (s / total) * 100)) + "%";
    }
    root.addEventListener("click", function (e) {
      var b = e.target.closest("[data-p12-timer-action]");
      if (!b || !endsAt) return;
      var a = b.dataset.p12TimerAction;
      if (a === "pause") {
        if (pausedLeft === null) { pausedLeft = left(); b.textContent = "Resume"; }
        else { endsAt = Date.now() + pausedLeft * 1000; pausedLeft = null; b.textContent = "Pause"; }
      }
      if (a === "less" || a === "more") {
        var d = a === "less" ? -15 : 15;
        if (pausedLeft !== null) pausedLeft = Math.max(0, pausedLeft + d); else endsAt += d * 1000;
        total = Math.max(total, left());
      }
      tick();
    });
    tick();
    setInterval(tick, 500);
    document.addEventListener("visibilitychange", tick);
  });

  // Video: nothing loads until tapped; that one tap loads the approved embed and plays it.
  document.querySelectorAll("[data-p12-video]").forEach(function (root) {
    var btn = root.querySelector("[data-p12-video-play]");
    var close = root.querySelector("[data-p12-video-close]");
    var slot = root.querySelector("[data-p12-video-slot]");
    if (!btn || !slot) return;
    btn.addEventListener("click", function () {
      var f = document.createElement("iframe");
      f.className = "p12-video__frame";
      f.title = root.dataset.title || "Exercise demonstration";
      f.allow = "autoplay; encrypted-media; picture-in-picture";
      f.allowFullscreen = true;
      f.src = "https://www.youtube-nocookie.com/embed/" + encodeURIComponent(root.dataset.videoId) + "?autoplay=1&cc_load_policy=1&rel=0&playsinline=1" + (root.dataset.start ? "&start=" + parseInt(root.dataset.start, 10) : "");
      slot.replaceChildren(f);
      root.classList.add("is-open");
      btn.hidden = true; if (close) close.hidden = false;
    });
    if (close) close.addEventListener("click", function () {
      slot.replaceChildren(); root.classList.remove("is-open");
      btn.hidden = false; close.hidden = true; btn.focus();
    });
  });

  // Sheets: <button data-p12-open="id"> opens <dialog id="id">.
  document.addEventListener("click", function (e) {
    var o = e.target.closest("[data-p12-open]");
    if (o) { var d = document.getElementById(o.dataset.p12Open); if (d && d.showModal) d.showModal(); }
    var c = e.target.closest("[data-p12-close]");
    if (c) { var dlg = c.closest("dialog"); if (dlg) dlg.close(); }
  });
})();
