/* Project12 analytics loader. The server includes this file only on anonymous public pages, and only after the
   visitor chose "Allow". It sends origin + path (never the query string or fragment) and a few named clicks. */
(function () {
  "use strict";
  var meta = document.querySelector('meta[name="p12-analytics"]');
  if (!meta) return;
  var kind = meta.getAttribute("data-kind"), id = meta.getAttribute("data-id");
  if (!/^(GTM-[A-Z0-9]{4,12}|G-[A-Z0-9]{4,15})$/.test(id || "")) return;

  function clean(u) {
    try {
      var x = new URL(u, location.href);
      return x.origin === location.origin ? x.origin + x.pathname : x.origin + "/";
    } catch (e) { return ""; }
  }
  var page = location.origin + location.pathname;
  var ref = document.referrer ? clean(document.referrer) : "";
  window.dataLayer = window.dataLayer || [];
  function gtag() { window.dataLayer.push(arguments); }
  var src;
  if (kind === "gtm") {
    window.dataLayer.push({ "p12_page_location": page, "p12_page_referrer": ref });
    window.dataLayer.push({ "gtm.start": new Date().getTime(), event: "gtm.js" });
    src = "https://www.googletagmanager.com/gtm.js?id=" + encodeURIComponent(id);
  } else {
    gtag("js", new Date());
    gtag("config", id, { page_location: page, page_referrer: ref, allow_google_signals: false,
                         allow_ad_personalization_signals: false });
    src = "https://www.googletagmanager.com/gtag/js?id=" + encodeURIComponent(id);
  }
  var s = document.createElement("script");
  s.async = true;
  s.src = src;
  document.head.appendChild(s);

  document.addEventListener("click", function (ev) {
    var a = ev.target.closest && ev.target.closest("[data-p12-event]");
    if (!a) return;
    var name = a.getAttribute("data-p12-event");
    if (!/^[a-z_]{3,40}$/.test(name)) return;
    if (kind === "gtm") window.dataLayer.push({ event: name, p12_page_location: page });
    else gtag("event", name, { page_location: page });
  });
})();
