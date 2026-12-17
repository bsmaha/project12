// Project12 · optional AI screens. Progressive enhancement only: every form works without this file.
(function () {
  'use strict';
  // Example prompts fill the question field (coach home).
  document.addEventListener('click', function (e) {
    var b = e.target.closest('[data-p12-fill]');
    if (b) {
      var t = document.getElementById(b.getAttribute('data-p12-fill'));
      if (!t) return;
      t.value = b.textContent.trim();
      document.querySelectorAll('[data-p12-fill]').forEach(function (x) { x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); });
      t.focus();
      return;
    }
    // Copy the connector address (MCP settings).
    var c = e.target.closest('[data-p12-copy]');
    if (c && navigator.clipboard) {
      var src = document.getElementById(c.getAttribute('data-p12-copy'));
      navigator.clipboard.writeText(src.textContent.trim()).then(function () {
        var old = c.textContent; c.textContent = 'Copied';
        setTimeout(function () { c.textContent = old; }, 2000);
      });
    }
  });
})();
