// Project12 · progress photos. The browser saves photos in the member's own Google Drive and reads them from there; our
// server never gets the picture, only which file it is. What is saved is a fresh drawing of the photo, 1600 px at most, so
// the location and camera details stay on the device. The original is never sent anywhere.
(function () {
  'use strict';
  var FILES = 'https://www.googleapis.com/drive/v3/files/';
  var UPLOAD = 'https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=id';
  var LONGEST = 1600, SMALL = 360, SHORTEST = 100; // photos/forms.py PhotoForm

  var root = document.querySelector('[data-p12-drive]');
  if (!root) return;
  var access = null; // promise of a token, shared by everything on this page

  // An error whose message is for the member.
  function Told(message, refused) { this.message = message; this.refused = refused; }
  function told(message, refused) { return Promise.reject(new Told(message, refused)); }
  function words(e) { return e instanceof Told ? e.message : 'Google Drive can\'t be reached. Check your connection and try again.'; }

  function post(url, fields) {
    var data = new URLSearchParams(fields);
    data.set('csrfmiddlewaretoken', root.querySelector('input').value);
    return fetch(url, { method: 'POST', body: data, credentials: 'same-origin' }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        return r.ok ? d : told(d.error || 'That didn\'t work. Load the page again.', r.status < 500);
      });
    });
  }

  function token(fields) {
    var p = post(root.dataset.p12Drive, fields || {});
    access = p.then(function (d) { return d.token; });
    access.catch(function () { access = null; });
    return p;
  }

  // Calls Google; when the token has run out, once more with a new one.
  function google(url, options, again) {
    return (access || token().then(function (d) { return d.token; })).then(function (t) {
      var o = Object.assign({ cache: 'no-store', referrerPolicy: 'no-referrer' }, options);
      o.headers = Object.assign({ Authorization: 'Bearer ' + t }, o.headers);
      return fetch(url, o);
    }).then(function (r) {
      if (r.status !== 401 || again) return r;
      return token({ fresh: '1' }).then(function () { return google(url, options, true); });
    });
  }

  // A JPEG of at most `longest` pixels: only the pixels are copied.
  function draw(file, longest) {
    return createImageBitmap(file, { imageOrientation: 'from-image' }).then(function (bmp) {
      var scale = Math.min(1, longest / Math.max(bmp.width, bmp.height));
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
        c.toBlob(function (b) {
          if (b) resolve({ blob: b, width: c.width, height: c.height }); else reject(new Error('no blob'));
        }, 'image/jpeg', 0.87);
      });
    });
  }

  // ---- showing -------------------------------------------------------------------------------------------------------

  function show(img) {
    google(FILES + encodeURIComponent(img.dataset.p12PhotoId) + '?alt=media').then(function (r) {
      if (r.status === 404) return told('This photo is no longer in your Google Drive.');
      if (!r.ok) return told('Google Drive didn\'t send this photo. Try again later.');
      return r.blob();
    }).then(function (blob) {
      return 'small' in img.dataset ? draw(blob, SMALL).then(function (d) { return d.blob; }) : blob;
    }).then(function (blob) {
      img.src = URL.createObjectURL(blob);
    }).catch(function (e) {
      var p = document.createElement('p');
      p.textContent = words(e);
      img.replaceWith(p);
    });
  }

  var images = document.querySelectorAll('img[data-p12-photo-id]');
  if ('IntersectionObserver' in window) {
    var seen = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (e.isIntersecting) { seen.unobserve(e.target); show(e.target); }
      });
    }, { rootMargin: '400px' });
    images.forEach(function (img) { seen.observe(img); });
  } else images.forEach(show);

  // ---- adding --------------------------------------------------------------------------------------------------------

  function save(photo, name, folder) {
    var data = new FormData();
    var about = { name: name, parents: [folder], mimeType: 'image/jpeg' };
    data.append('metadata', new Blob([JSON.stringify(about)], { type: 'application/json' }));
    data.append('file', photo.blob);
    return google(UPLOAD, { method: 'POST', body: data }).then(function (r) {
      if (r.status === 403) return told('Google Drive didn\'t take the photo. Your Drive may be full.');
      if (!r.ok) return told('Google Drive didn\'t take the photo. Try again.');
      return r.json();
    }).then(function (d) { return d.id; });
  }

  document.querySelectorAll('form[data-p12-photo]').forEach(function (form) {
    var inputs = Array.from(form.querySelectorAll('input[type=file]'));
    var button = form.querySelector('button');
    var status = form.querySelector('[role=status]');
    var view = form.querySelector('[name=view]');
    var auto = button.hasAttribute('data-p12-auto');
    var file = null, sending = false;
    if (auto) button.hidden = true; // choosing the photo is enough

    function say(text) { status.textContent = text; status.hidden = !text; }

    function choose(from) {
      file = from ? from.files[0] : null;
      inputs.forEach(function (i) {
        if (i !== from) i.value = '';
        i.parentNode.classList.toggle('is-chosen', i === from && !!file);
      });
    }

    function send() {
      if (sending) return;
      if (!file) { say('Choose a photo first.'); return; }
      sending = true;
      button.disabled = true;
      say('Saving the photo…');
      var photo;
      draw(file, LONGEST).catch(function () {
        return told('That file isn\'t a photo we can read. Use a JPEG, PNG or WebP photo.');
      }).then(function (drawn) {
        photo = drawn;
        if (Math.min(photo.width, photo.height) < SHORTEST) return told('That photo is too small to compare. Use a larger one.');
        return token({ folder: '1' });
      }).then(function (d) {
        return save(photo, form.dataset.day + ' ' + view.value.trim() + '.jpg', d.folder);
      }).then(function (id) {
        return post(form.action, { view: view.value, drive_id: id, width: photo.width, height: photo.height }).catch(function (e) {
          // Refused, so it must not stay behind there. Without an answer it may be recorded: then the file has to stay.
          if (!e.refused) return told('We didn\'t get an answer. Load the page again to see whether the photo was added.');
          return google(FILES + encodeURIComponent(id), { method: 'DELETE' }).catch(function () {}).then(function () { throw e; });
        });
      }).then(function () {
        location.reload();
      }).catch(function (e) {
        sending = false;
        button.disabled = false;
        choose(null);
        inputs.forEach(function (i) { i.value = ''; });
        say(words(e));
      });
    }

    inputs.forEach(function (input) {
      function chosen() {
        choose(input);
        if (!file) say(''); else if (auto) send(); else say('Photo chosen. Name the view, then press Add.');
      }
      input.addEventListener('change', chosen);
      if (input.files.length) chosen(); // picked before this script had loaded
    });
    form.addEventListener('submit', function (e) { e.preventDefault(); send(); });
  });

  // Coming back with the browser's Back button must not show old photos or a form stuck on "Saving".
  window.addEventListener('pageshow', function (e) { if (e.persisted) location.reload(); });
})();
