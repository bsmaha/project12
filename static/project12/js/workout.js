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
    var min = parseInt(input.min || "0", 10) || 0;
    function render() {
      var n = Math.max(min, parseInt(input.value, 10) || 0);
      input.value = n;
      if (isNaN(target)) return; // plain stepper (onboarding, goals): no target labels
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


  // Offline: a set logged while offline is kept on this phone (localStorage) and sent when the connection
  // returns. It is never shown as saved until the server accepts it. This is recovery, not full offline mode.
  // Isolation: one queue per signed-in user (data-p12-user), cleared on sign-out. No user id, no queue.
  var owner = document.querySelector("[data-p12-user]");
  var KEY = owner && owner.dataset.p12User ? "p12:pending:" + owner.dataset.p12User : null;
  function loadQ() { if (!KEY) return []; try { return JSON.parse(localStorage.getItem(KEY) || "[]"); } catch (e) { return []; } }
  // Returns false when the phone refused to store (private mode, quota): the caller must say so, never pretend.
  function storeQ(q) { if (!KEY) return false; try { if (q.length) localStorage.setItem(KEY, JSON.stringify(q)); else localStorage.removeItem(KEY); return true; } catch (e) { return false; } }
  function showError(text) {
    var save = document.getElementById("p12-save");
    if (save) { save.className = "p12-save is-error"; save.textContent = text; }
  }
  function newId() { return (window.crypto && crypto.randomUUID) ? crypto.randomUUID() : Date.now().toString(36) + Math.random().toString(36).slice(2); }
  var banner = document.querySelector("[data-p12-offline]");
  var recover = document.querySelector("[data-p12-recover]");
  function refresh() {
    var q = loadQ();
    document.querySelectorAll("[data-p12-pending-count]").forEach(function (el) { el.textContent = q.length; });
    if (banner) banner.hidden = navigator.onLine;
    if (recover) {
      recover.hidden = !(navigator.onLine && q.length);
      var list = recover.querySelector("[data-p12-recover-list]");
      if (list) list.replaceChildren.apply(list, q.map(function (item) {
        var li = document.createElement("li");
        li.textContent = (item.label || "A set") + (item.fields.actual ? " · " + item.fields.actual + " reps" : "") + " · " + new Date(item.at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
        return li;
      }));
    }
    var save = document.getElementById("p12-save");
    if (save && q.length) { save.className = "p12-save"; save.textContent = q.length + " waiting to save"; }
  }
  function flush() {
    var q = loadQ();
    if (!q.length || !navigator.onLine) return Promise.resolve();
    var item = q[0];
    // Use the current page's CSRF token: one stored with the entry goes stale after signing in again.
    var tokenEl = document.querySelector("input[name=csrfmiddlewaretoken]");
    var token = tokenEl ? tokenEl.value : "";
    var fields = Object.assign({}, item.fields, { csrfmiddlewaretoken: token });
    var body = new URLSearchParams(fields);
    // Confirmation: the entry leaves the queue only when the server answers {"saved": true, "client_id": <same id>}.
    // A retry of the same client_id must return that same answer without logging the set twice.
    return fetch(item.url, { method: "POST", body: body, credentials: "same-origin", headers: { "X-CSRFToken": token, "Accept": "application/json" } })
      .then(function (r) { if (!r.ok) throw new Error("save failed"); return r.json(); })
      .then(function (ack) {
        if (!ack || ack.saved !== true || ack.client_id !== item.fields.client_id) throw new Error("not confirmed");
        storeQ(loadQ().filter(function (x) { return x.fields.client_id !== item.fields.client_id; }));
        return flush();
      });
  }
  document.querySelectorAll("form[data-p12-queue]").forEach(function (form) {
    form.addEventListener("submit", function (e) {
      if (navigator.onLine || !KEY) return;
      e.preventDefault();
      var fields = {};
      new FormData(form, e.submitter || undefined).forEach(function (v, k) { fields[k] = v; });
      var url = (e.submitter && e.submitter.getAttribute("formaction")) || form.action;
      fields.client_id = newId();
      var q = loadQ(); q.push({ url: url, fields: fields, label: form.dataset.p12Label, at: Date.now() });
      if (!storeQ(q)) {
        showError("Not saved · offline");
        alert("You're offline and this phone won't let us keep the set. It is NOT saved. Note it down and log it when you're back online.");
        return;
      }
      refresh();
    }, true);
  });
  window.addEventListener("offline", refresh);
  window.addEventListener("online", function () {
    refresh();
    var had = loadQ().length;
    flush().then(function () { if (had && document.querySelector("form[data-p12-queue]")) location.reload(); else refresh(); }).catch(refresh);
  });
  // Signing out clears this user's queue, but never silently: unsaved sets need an explicit choice.
  document.querySelectorAll('form[action*="logout"]').forEach(function (f) {
    f.addEventListener("submit", function (e) {
      var n = loadQ().length;
      if (n && !confirm(n + " set(s) on this phone are not saved yet. Sign out and discard them?")) { e.preventDefault(); return; }
      if (KEY) { try { localStorage.removeItem(KEY); } catch (err) {} }
    });
  });
  if (recover) {
    recover.querySelector("[data-p12-recover-save]").addEventListener("click", function () {
      flush().then(function () { location.reload(); }).catch(function () { refresh(); alert("Still couldn't save. Your sets are kept on this phone."); });
    });
    recover.querySelector("[data-p12-recover-discard]").addEventListener("click", function () {
      if (confirm("Discard the sets that weren't saved? This can't be undone.")) { storeQ([]); refresh(); }
    });
  }
  refresh();

  // Onboarding: record the phone's timezone so reminders and "today" follow local time.
  document.querySelectorAll("[data-p12-tz]").forEach(function (el) {
    try { el.value = Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch (e) {}
  });

  // Sheets: <button data-p12-open="id"> opens <dialog id="id">.
  document.addEventListener("click", function (e) {
    var o = e.target.closest("[data-p12-open]");
    if (o) { var d = document.getElementById(o.dataset.p12Open); if (d && d.showModal) d.showModal(); }
    var c = e.target.closest("[data-p12-close]");
    if (c) { var dlg = c.closest("dialog"); if (dlg) dlg.close(); }
  });
})();
