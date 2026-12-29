// Project12 · progress photos and meal photos. The browser saves photos in the member's own Google Drive and reads them from there; our
// server only keeps which file it is, never the picture. What is saved is a fresh drawing of the photo, 1600 px at most, so
// the location and camera details stay on the device. The original is never sent anywhere.
(function () {
  'use strict';
  var FILES = 'https://www.googleapis.com/drive/v3/files/';
  var NEW_ID = FILES + 'generateIds?count=1&space=drive&type=files&fields=ids';
  var UPLOAD = 'https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=id';
  var LONGEST = 1600, SMALL = 360, SHORTEST = 100; // photos/forms.py PhotoForm

  var root = document.querySelector('[data-p12-drive]');
  if (!root) return;
  var access = null; // promise of a token, shared by everything on this page

  // An error whose message is for the member. `refused`: our server says for certain that the photo wasn't recorded.
  // `leftover`: and that its file may still be in their Drive.
  function Told(message, answer) {
    this.message = message;
    this.refused = !!answer && answer.refused === true;
    this.leftover = this.refused && answer.leftover === true;
  }
  function told(message, answer) { return Promise.reject(new Told(message, answer)); }
  function words(e) { return e instanceof Told ? e.message : 'Google Drive can\'t be reached. Check your connection and try again.'; }

  // Asks our server. Only its own {ok: true} counts as yes: a page, such as the one to sign in, is no answer.
  function post(url, fields) {
    var data = new URLSearchParams(fields);
    data.set('csrfmiddlewaretoken', root.querySelector('input').value);
    return fetch(url, { method: 'POST', body: data, credentials: 'same-origin' }).catch(function () {
      return told('We can\'t be reached. Check your connection and try again.');
    }).then(function (r) {
      if (r.redirected) return told('You may be signed out. Load the page again and sign in.');
      return r.json().catch(function () { return null; }).then(function (d) {
        if (r.ok && d && d.ok === true) return d;
        return told((d && d.error) || 'That didn\'t work. Load the page again.', d);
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
      if (r.status === 404) return told('Google can\'t find this photo. It may have been deleted, or this app may no longer have access to it.');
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

  // A photo on its way: Google gives its file id before it is sent, and it is remembered in this tab until our server says
  // that it is recorded, or that it isn't. So sending it again never makes a second file, and none is lost without a word.
  // One is {id, view, width, height, key}, by id, for each check-in.

  function waiting(url) {
    try { return JSON.parse(sessionStorage.getItem('p12-photos ' + url)) || {}; } catch (e) { return {}; }
  }

  function remember(url, id, photo) {
    var all = waiting(url);
    if (photo) all[id] = photo; else delete all[id];
    try { sessionStorage.setItem('p12-photos ' + url, JSON.stringify(all)); } catch (e) { /* then only until the page closes */ }
  }

  function newId() {
    return google(NEW_ID).then(function (r) {
      return r.ok ? r.json() : told('Google Drive didn\'t answer. Try again.');
    }).then(function (d) { return d.ids[0]; });
  }

  // Google's multipart/related: first what the file is, then the file.
  function upload(id, name, folder, blob) {
    var boundary = 'p12-' + id;
    var type = 'multipart/related; boundary=' + boundary;
    var about = { id: id, name: name, parents: [folder], mimeType: 'image/jpeg' };
    var body = new Blob(['--' + boundary + '\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n' + JSON.stringify(about) +
      '\r\n--' + boundary + '\r\nContent-Type: image/jpeg\r\n\r\n', blob, '\r\n--' + boundary + '--\r\n'], { type: type });
    return google(UPLOAD, { method: 'POST', body: body, headers: { 'Content-Type': type } });
  }

  var busy = false; // one photo at a time: a saved one loads the page again

  var forms = Array.from(document.querySelectorAll('form[data-p12-photo]')).map(function (form) {
    var inputs = Array.from(form.querySelectorAll('input[type=file]'));
    var button = form.querySelector('button');
    var label = Array.from(button.childNodes);
    var status = form.querySelector('[role=status]');
    var view = form.querySelector('[name=view]');
    var auto = button.hasAttribute('data-p12-auto');
    var preview = form.querySelector('img[data-p12-preview]'); // then the photo is shown before it is saved
    var file = null;
    var kept = null, send = null; // the photo on its way, and what to upload unless that is done

    function say(text) { status.textContent = text; status.hidden = !text; }

    function choose(from) {
      file = from ? from.files[0] : null;
      inputs.forEach(function (i) {
        if (i !== from) i.value = '';
        i.parentNode.classList.toggle('is-chosen', i === from && !!file);
      });
    }

    function look() {
      if (!preview) return;
      if (preview.src) URL.revokeObjectURL(preview.src);
      preview.hidden = !file;
      if (file) preview.src = URL.createObjectURL(file); else preview.removeAttribute('src');
      redraw();
    }

    // While a photo is on its way the form can only try that one again.
    function redraw() {
      inputs.forEach(function (i) { i.disabled = !!kept; i.parentNode.hidden = !!kept; });
      if (!auto) view.readOnly = !!kept;
      button.hidden = !kept && (auto || (!!preview && !file)); // auto: choosing the photo is enough
      if (kept) button.textContent = 'Try again'; else button.replaceChildren.apply(button, label);
    }

    function nameOf(photo) { return form.dataset.day + ' ' + photo.view.trim() + '.jpg'; }

    function keep(photo) { kept = photo; remember(form.action, photo.id, photo); }
    function drop() { remember(form.action, kept.id, null); kept = send = null; }

    function prepare() {
      if (!file) return told('Choose a photo first.');
      var photo, folder;
      return draw(file, LONGEST).catch(function () {
        return told('That file isn\'t a photo we can read. Use a JPEG, PNG or WebP photo.');
      }).then(function (drawn) {
        photo = drawn;
        if (Math.min(photo.width, photo.height) < SHORTEST) return told('That photo is too small. Use a larger one.');
        return token({ folder: root.dataset.folder });
      }).then(function (d) {
        folder = d.folder;
        return newId().then(function (id) {
          keep({ id: id, view: view.value, width: photo.width, height: photo.height, key: d.key });
          send = function () { return upload(id, nameOf(kept), folder, photo.blob); };
        });
      });
    }

    function deliver() {
      if (!send) return null;
      return send().catch(function (e) {
        return told(words(e) + ' We don\'t know yet whether the photo arrived.');
      }).then(function (r) {
        if (r.ok || r.status === 409) { send = null; return null; } // 409: an earlier try did arrive
        if (r.status >= 500 || r.status === 429) return told('Google Drive didn\'t confirm the photo. Try again.');
        drop();
        return told(r.status === 403 ? 'Google Drive didn\'t take the photo. Your Drive may be full.' : 'Google Drive didn\'t take the photo. Try again.');
      });
    }

    function record() {
      return post(form.action, { view: kept.view, drive_id: kept.id, key: kept.key, width: kept.width, height: kept.height }).catch(function (e) {
        if (!e.refused) return told(e.message + ' We don\'t know yet whether the photo was added. Its file may be in your Google Drive.');
        // Never deleted from here: another tab may just be recording this very file, or the Drive may be another one by now.
        var name = nameOf(kept);
        drop();
        if (!e.leftover) throw e;
        return told(e.message + ' Its file, "' + name + '", may still be in the photo folder in your Google Drive. If the photo isn\'t shown here after you load the page again, you can delete the file there.');
      });
    }

    function go() {
      if (busy) { choose(null); say('Wait until the other photo is saved.'); return; }
      busy = true;
      button.disabled = true;
      say('Saving the photo…');
      (kept ? Promise.resolve() : prepare()).then(deliver).then(record).then(function () {
        drop();
        location.reload();
      }).catch(function (e) {
        busy = false;
        button.disabled = false;
        choose(null);
        inputs.forEach(function (i) { i.value = ''; });
        redraw();
        look();
        say(words(e));
      });
    }

    inputs.forEach(function (input) {
      function chosen() {
        choose(input);
        if (!file) say(''); else if (auto) go(); else say(preview ? 'Save this photo, or take another one.' : 'Photo chosen. Name the view, then press Add.');
        look();
      }
      input.addEventListener('change', chosen);
      if (input.files.length) setTimeout(chosen); // picked before this script had loaded
    });
    form.addEventListener('submit', function (e) { e.preventDefault(); go(); });
    redraw();

    return {
      url: form.action,
      fits: function (photo) { return !kept && (!auto || view.value === photo.view); },
      resume: function (photo) {
        kept = photo;
        if (!auto) view.value = photo.view;
        choose(null);
        redraw();
        say('We don\'t know yet whether this photo was added. Its file may be in your Google Drive. Press Try again to finish.');
      }
    };
  });

  // What an earlier load of this page left unfinished: added after all, or still to do. The last form takes any view.
  if (forms.length) {
    var left = waiting(forms[0].url);
    Object.keys(left).forEach(function (id) {
      if (document.querySelector('img[data-p12-photo-id="' + CSS.escape(id) + '"]')) { remember(forms[0].url, id, null); return; }
      var form = forms.find(function (f) { return f.fits(left[id]); });
      if (form) form.resume(left[id]);
    });
  }

  // Coming back with the browser's Back button must not show old photos or a form stuck on "Saving".
  window.addEventListener('pageshow', function (e) { if (e.persisted) location.reload(); });
})();
