// Project12 · progress photos. Progressive enhancement only: the server accepts, checks and cleans the original too.
// Shrinks the photo on the phone first, so a slow connection sends about 0.5 MB and the location never leaves the phone.
(function () {
  'use strict';
  var LONGEST = 1600; // photos/images.py FULL

  function shrink(file) {
    return createImageBitmap(file, { imageOrientation: 'from-image' }).then(function (bmp) {
      var scale = Math.min(1, LONGEST / Math.max(bmp.width, bmp.height));
      var c = document.createElement('canvas');
      c.width = Math.max(1, Math.round(bmp.width * scale));
      c.height = Math.max(1, Math.round(bmp.height * scale));
      var g = c.getContext('2d');
      g.fillStyle = '#fff';
      g.fillRect(0, 0, c.width, c.height);
      g.imageSmoothingQuality = 'high';
      g.drawImage(bmp, 0, 0, c.width, c.height);
      bmp.close();
      return new Promise(function (resolve, reject) {
        c.toBlob(function (b) { b ? resolve(new File([b], 'photo.jpg', { type: 'image/jpeg' })) : reject(new Error('no blob')); }, 'image/jpeg', 0.9);
      });
    });
  }

  document.querySelectorAll('form[data-p12-photo]').forEach(function (form) {
    var inputs = Array.from(form.querySelectorAll('input[type=file]'));
    var button = form.querySelector('button');
    var status = form.querySelector('[role=status]');
    var ready = Promise.resolve();
    var sending = false;
    var auto = button.hasAttribute('data-p12-auto');
    if (auto) button.hidden = true; // choosing the photo is enough

    function say(text) { status.textContent = text; status.hidden = !text; }

    function send() {
      if (sending) return;
      sending = true;
      say('Saving the photo…');
      button.disabled = true;
      ready.then(function () { form.submit(); });
    }

    inputs.forEach(function (input) {
      function chosen() {
        var file = input.files[0];
        inputs.forEach(function (i) {
          if (i !== input) i.value = '';
          i.parentNode.classList.toggle('is-chosen', i === input && !!file);
        });
        if (!file) { say(''); return; }
        ready = shrink(file).then(function (small) {
          if (input.files[0] !== file) return; // another one was chosen meanwhile
          var t = new DataTransfer();
          t.items.add(small);
          input.files = t.files;
        }).catch(function () { /* send the original; the server answers if it can't be used */ });
        if (auto) send(); else say('Photo chosen. Name the view, then press Add.');
      }
      input.addEventListener('change', chosen);
      if (input.files.length) chosen(); // picked before this script had loaded
    });
    form.addEventListener('submit', function (e) { e.preventDefault(); send(); });
  });

  // Coming back with the browser's Back button must not show a form stuck on "Saving".
  window.addEventListener('pageshow', function (e) { if (e.persisted) location.reload(); });
})();
