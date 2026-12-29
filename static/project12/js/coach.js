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
    if (c) {
      var src = document.getElementById(c.getAttribute('data-p12-copy'));
      var old = c.getAttribute('data-p12-label') || c.textContent;
      c.setAttribute('data-p12-label', old);
      var say = function (text) { c.textContent = text; setTimeout(function () { c.textContent = old; }, 3000); };
      // Some browsers refuse the clipboard: then the text is shown and selected, ready to copy by hand.
      var select = function () {
        var box = src.closest('details'); if (box) box.open = true;
        window.getSelection().selectAllChildren(src);
        say('Selected. Copy it now');
      };
      if (navigator.clipboard) navigator.clipboard.writeText(src.textContent.trim()).then(function () { say('Copied'); }, select);
      else select();
    }
  });
})();
