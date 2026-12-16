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

  // Video: nothing loads until tapped; that tap loads and plays. "Different video" steps through the approved queue.
  document.querySelectorAll("[data-p12-video]").forEach(function (root) {
    var queue = (root.dataset.queue || "").split("|").filter(Boolean).map(function (q) {
      var p = q.split(":"); return { id: p[0], start: parseInt(p[1], 10) || 0, channel: p.slice(2).join(":") };
    });
    var i = 0;
    var play = root.querySelector("[data-p12-video-play]");
    var slot = root.querySelector("[data-p12-video-slot]");
    var controls = root.querySelector("[data-p12-video-controls]");
    var next = root.querySelector("[data-p12-video-next]");
    var pos = root.querySelector("[data-p12-video-pos]");
    var channel = root.querySelector("[data-p12-video-channel]");
    if (!play || !slot || !queue.length) return;
    function load() {
      var v = queue[i], f = document.createElement("iframe");
      f.className = "p12-video__frame";
      f.title = (root.dataset.title || "Exercise demonstration") + " · " + v.channel;
      f.allow = "autoplay; encrypted-media; picture-in-picture";
      f.allowFullscreen = true;
      f.src = "https://www.youtube-nocookie.com/embed/" + encodeURIComponent(v.id) + "?autoplay=1&cc_load_policy=1&rel=0&playsinline=1" + (v.start ? "&start=" + v.start : "");
      slot.replaceChildren(f);
      if (pos) pos.textContent = (i + 1) + " of " + queue.length;
      if (channel) channel.textContent = v.channel;
    }
    play.addEventListener("click", function () { load(); play.hidden = true; controls.hidden = false; });
    if (next) next.addEventListener("click", function () {
      var skipped = queue[i].id;
      i = (i + 1) % queue.length;
      load();
      var token = root.querySelector("input[name=csrfmiddlewaretoken]");
      if (root.dataset.skipUrl && token) {
        var body = new FormData(); body.append("skipped", skipped); body.append("chosen", queue[i].id);
        fetch(root.dataset.skipUrl, { method: "POST", body: body, headers: { "X-CSRFToken": token.value }, credentials: "same-origin" }).catch(function () {});
      }
    });
    root.querySelector("[data-p12-video-close]").addEventListener("click", function () {
      slot.replaceChildren(); controls.hidden = true; play.hidden = false; play.focus();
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
