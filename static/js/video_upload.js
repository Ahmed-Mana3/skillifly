/* Skillifly: the "Upload a video" page (English and Arabic).
 *
 * pick a file -> video_prepare.js makes it a 1080p web MP4 -> the parts go straight from the browser
 * to R2 with signed links -> Django joins them. A dropped connection only repeats the part it hit.
 * All user-facing text comes from the JSON block #vu-text, so this file is shared by both languages.
 */
(function () {
  'use strict';

  var PARALLEL = 3;
  var MAX_TRIES = 8;

  function ready(fn) {
    if (document.readyState !== 'loading') fn();
    else document.addEventListener('DOMContentLoaded', fn);
  }

  ready(function () {
    var root = document.querySelector('[data-vu]');
    if (!root) return;
    var t = JSON.parse(document.getElementById('vu-text').textContent);
    var d = root.dataset;
    var $ = function (id) { return document.getElementById(id); };
    var Prepare = window.SFVideoPrepare;
    var urls = { mediabunny: d.mediabunny, aacEncoder: d.aacEncoder };

    var selected = null;   // { file, info }
    var job = null;        // the running upload
    var wakeLock = null;

    // --- Small helpers -------------------------------------------------------
    function urlFor(template, id) { return template.replace('/0/', '/' + id + '/'); }

    function bytes(n) {
      var units = ['B', 'KB', 'MB', 'GB'], i = 0;
      while (n >= 1024 && i < 3) { n /= 1024; i++; }
      return (i ? n.toFixed(1) : n) + ' ' + units[i];
    }

    function clock(s) {
      s = Math.round(s);
      var m = Math.floor(s / 60), sec = ('0' + (s % 60)).slice(-2);
      return m >= 60 ? Math.floor(m / 60) + ':' + ('0' + (m % 60)).slice(-2) + ':' + sec : m + ':' + sec;
    }

    /* The stylesheet lays the stage out from data-state on the root. */
    function setState(name) {
      root.setAttribute('data-state', name);
      root.querySelectorAll('[data-vu-state]').forEach(function (pane) {
        pane.hidden = pane.getAttribute('data-vu-state') !== name;
      });
    }

    function showError(message) {
      $('vu-error-text').textContent = message;
      $('vu-error').hidden = false;
      $('vu-error').scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }
    function clearError() { $('vu-error').hidden = true; }

    var pageTitle = document.title;
    function progress(label, fraction, detail, hint) {
      var pct = Math.max(0, Math.min(1, fraction)) * 100;
      if ($('vu-progress-label').textContent !== label) {
        $('vu-progress-label').textContent = label;
        $('sr-live').textContent = label;
        // Which of the three steps is lit: prepare, upload, publish.
        $('vu-uploading').setAttribute('data-stage',
          label === t.preparing ? 'prepare' : label === t.finishing ? 'finish' : 'upload');
      }
      root.style.setProperty('--vu-p', pct.toFixed(1) + '%');
      document.title = Math.round(pct) + '% · ' + label;   // readable from another tab
      $('vu-progress-fill').style.width = pct.toFixed(1) + '%';
      $('vu-progress-bar').setAttribute('aria-valuenow', Math.round(pct));
      $('vu-progress-pct').textContent = Math.round(pct) + '%';
      $('vu-progress-detail').textContent = detail || '';
      $('vu-progress-hint').textContent = hint || '';
    }

    function post(url, body, json) {
      return fetch(url, {
        method: 'POST', credentials: 'same-origin',
        headers: Object.assign({ 'X-CSRFToken': d.csrf, 'X-Requested-With': 'XMLHttpRequest' },
                               json ? { 'Content-Type': 'application/json' } : {}),
        body: json ? JSON.stringify(body) : body
      }).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (data) {
          if (!r.ok) {
            var err = new Error(data.error || t.errGeneric);
            err.shown = true;
            throw err;
          }
          return data;
        });
      }, function () {
        var err = new Error(t.errNetwork);
        err.shown = err.network = true;
        throw err;
      });
    }

    var PREPARE_ERRORS = {
      unreadable: t.errCodec, no_video: t.errType, network: t.errNetwork, disk: t.errDisk
    };
    function messageFor(err) {
      return PREPARE_ERRORS[err && err.code] || (err && err.shown && err.message) || t.errGeneric;
    }

    // --- The monitor: a frame of the chosen file ---------------------------------
    var monitor = $('vu-monitor'), preview = $('vu-preview'), previewUrl = null;

    function showPreview(file, info) {
      clearPreview();
      monitor.classList.toggle('is-portrait', info.height > info.width);
      $('vu-badge-res').textContent = info.width + '×' + info.height;
      $('vu-badge-dur').textContent = clock(info.duration);
      // The browser may not be able to play the original (ProRes, HEVC...): the monitor then stays blank.
      previewUrl = URL.createObjectURL(file);
      preview.onloadedmetadata = function () {
        try { preview.currentTime = Math.min(1, (preview.duration || 1) * 0.1); } catch (e) { /* stays on the first frame */ }
      };
      preview.onseeked = preview.onloadeddata = function () {
        if (preview.videoWidth) monitor.classList.add('has-frame');
      };
      preview.onerror = function () { monitor.classList.remove('has-frame'); };
      preview.src = previewUrl;
    }

    function clearPreview() {
      if (!previewUrl) return;
      preview.onloadedmetadata = preview.onseeked = preview.onloadeddata = preview.onerror = null;
      preview.removeAttribute('src');
      preview.load();
      URL.revokeObjectURL(previewUrl);
      previewUrl = null;
      monitor.classList.remove('has-frame');
    }

    // --- Pick a file -----------------------------------------------------------
    function reset() {
      if (selected) { try { selected.info.input.dispose(); } catch (e) { /* already closed */ } }
      selected = null;
      clearPreview();
      if ($('vu-file-input')) $('vu-file-input').value = '';
      clearError();
      setState('idle');
    }

    async function pick(file) {
      reset();
      if (!file) return;
      if (!file.size) return showError(t.errEmpty);
      if (parseInt(d.videosLeft, 10) < 1) { $('vu-file-input').value = ''; return showError(t.errQuota); }
      setState('checking');
      try {
        var info = await Prepare.inspect(file, urls, { maxBytes: parseInt(d.maxBytes, 10) });
        if (info.duration > parseInt(d.maxSeconds, 10)) throw Object.assign(new Error(t.errLong), { shown: true });
        selected = { file: file, info: info };
      } catch (err) {
        setState('idle');
        $('vu-file-input').value = '';
        return showError(messageFor(err));
      }
      $('vu-file-name').textContent = file.name;
      $('vu-file-meta').textContent = [
        bytes(file.size), info.width + '×' + info.height, clock(info.duration)].join(' · ');
      $('vu-plan').textContent = info.mode === 'encode'
        ? t.planEncode.replace('{size}', bytes(info.estimate)) : t.planKeep;
      $('vu-title').value = file.name.replace(/\.[^.]+$/, '').replace(/[_]+/g, ' ').trim().slice(0, 200);
      showPreview(file, info);
      setState('selected');
    }

    var zone = $('vu-dropzone');
    if (!zone) return listActions();   // no uploader on the page (plan ended): only the list works
    // A file can be dropped anywhere on the page; the drop area shows it is listening.
    var dragDepth = 0;
    function hasFiles(e) {
      var types = e.dataTransfer && e.dataTransfer.types;
      return !!types && Array.prototype.indexOf.call(types, 'Files') !== -1;
    }
    function waiting() { return root.getAttribute('data-state') === 'idle' && !job; }
    window.addEventListener('dragenter', function (e) {
      if (!hasFiles(e)) return;
      e.preventDefault();
      dragDepth++;
      if (waiting()) zone.classList.add('is-dragover');
    });
    window.addEventListener('dragover', function (e) { if (hasFiles(e)) e.preventDefault(); });
    window.addEventListener('dragleave', function (e) {
      if (!hasFiles(e)) return;
      dragDepth = Math.max(0, dragDepth - 1);
      if (!dragDepth) zone.classList.remove('is-dragover');
    });
    window.addEventListener('drop', function (e) {
      if (!hasFiles(e)) return;
      e.preventDefault();   // never let the browser navigate to the dropped file
      dragDepth = 0;
      zone.classList.remove('is-dragover');
      if (waiting()) pick(e.dataTransfer.files[0]);
    });
    $('vu-file-input').addEventListener('change', function () { if (this.files[0]) pick(this.files[0]); });
    $('vu-clear').addEventListener('click', reset);
    $('vu-start').addEventListener('click', start);
    $('vu-another').addEventListener('click', function () { window.location.reload(); });

    // --- Send one part -----------------------------------------------------------
    /* Wait at least `ms`, and longer while offline. Cancelling ends it early. */
    async function pause(work, ms) {
      var until = Date.now() + ms;
      while (!work.cancelled && (Date.now() < until || navigator.onLine === false)) {
        await new Promise(function (r) { setTimeout(r, 250); });
      }
    }

    function putOnce(work, url, blob, onBytes) {
      return new Promise(function (resolve, reject) {
        var xhr = new XMLHttpRequest();
        var lastMove = Date.now();
        // A dead connection often never reports an error; give up on silence and retry.
        var watch = setInterval(function () { if (Date.now() - lastMove > 60000) xhr.abort(); }, 5000);
        var end = function (fn, value) { clearInterval(watch); work.requests.delete(xhr); fn(value); };
        work.requests.add(xhr);
        xhr.open('PUT', url);
        xhr.upload.onprogress = function (e) { lastMove = Date.now(); onBytes(e.loaded); };
        xhr.onload = function () {
          var etag = xhr.getResponseHeader('ETag');
          if (xhr.status === 200 && etag) return end(resolve, etag);
          end(reject, { fatal: xhr.status === 200 || xhr.status === 403 || xhr.status === 404 });
        };
        xhr.onerror = xhr.onabort = function () { end(reject, {}); };
        xhr.send(blob);
      });
    }

    async function putPart(work, url, blob, onBytes) {
      for (var attempt = 1; ; attempt++) {
        if (work.cancelled) throw { code: 'cancelled' };
        try {
          return await putOnce(work, url, blob, onBytes);
        } catch (err) {
          onBytes(0);
          if (work.cancelled) throw { code: 'cancelled' };
          if (err.fatal || attempt >= MAX_TRIES) throw Object.assign(new Error(t.errNetwork), { shown: true });
          work.reconnecting = true;
          work.render();
          await pause(work, Math.min(20000, 1000 * Math.pow(2, attempt - 1)));
          work.reconnecting = false;
        }
      }
    }

    async function sendParts(work, blob, partSize, links) {
      var sent = links.map(function () { return 0; }), etags = [], next = 0;
      var began = Date.now();
      work.render = function () {
        var done = sent.reduce(function (a, b) { return a + b; }, 0);
        var seconds = (Date.now() - began) / 1000, left = '';
        if (seconds > 8 && done) {
          var remaining = (blob.size - done) / (done / seconds);
          left = ' · ' + t.timeLeft.replace('{time}', clock(remaining));
        }
        progress(work.reconnecting ? t.reconnecting : t.uploading, done / blob.size,
                 bytes(done) + ' / ' + bytes(blob.size) + left, t.uploadHint);
      };
      async function worker() {
        while (next < links.length) {
          var i = next++;
          etags[i] = await putPart(work, links[i], blob.slice(i * partSize, (i + 1) * partSize), function (i, n) {
            sent[i] = n;
            work.render();
          }.bind(null, i));
          sent[i] = Math.min(partSize, blob.size - i * partSize);
          work.render();
        }
      }
      work.render();
      await Promise.all(Array.from({ length: Math.min(PARALLEL, links.length) }, worker));
      return etags;
    }

    // --- The whole run -------------------------------------------------------------
    async function start() {
      if (!selected || job) return;
      var work = job = { cancelled: false, requests: new Set(), videoId: null, render: function () {} };
      var source = selected, made = null;
      var target = $('vu-project').value, title = $('vu-title').value.trim();
      selected = null;
      clearError();
      setState('uploading');
      keepAwake(true);
      try {
        progress(t.preparing, 0, '', source.info.mode === 'encode' ? t.prepareHint : '');
        made = await Prepare.prepare(source.info, urls, work, function (p) {
          progress(t.preparing, p, '', t.prepareHint);
        });
        if (work.cancelled) throw { code: 'cancelled' };
        var poster = await Prepare.cover(made.blob, made.duration);
        if (work.cancelled) throw { code: 'cancelled' };
        if (!poster) throw { code: 'unreadable' };

        var slot = await post(d.createUrl, {
          filename: title || source.file.name, filesize: made.blob.size,
          width: made.width, height: made.height, duration: made.duration
        }, true);
        work.videoId = slot.videoId;
        if (work.cancelled) throw { code: 'cancelled' };
        var etags = await sendParts(work, made.blob, slot.partSize, slot.urls);

        progress(t.finishing, 1);
        $('vu-cancel').disabled = true;
        var form = new FormData();
        form.append('etags', JSON.stringify(etags));
        form.append('project', target);
        form.append('title', title);
        form.append('poster', poster, 'cover.jpg');
        var result = await finish(urlFor(d.finishUrl, slot.videoId), form);
        work.videoId = null;
        showReady(result, made);
      } catch (err) {
        work.requests.forEach(function (xhr) { xhr.abort(); });
        release(work);
        var cancelled = work.cancelled || (err && err.code === 'cancelled');
        work.cancelled = true;   // stops the other parts from retrying
        clearPreview();
        setState('idle');
        $('vu-file-input').value = '';
        showError(cancelled ? t.cancelled : messageFor(err));
      } finally {
        if (made) made.discard();
        $('vu-cancel').disabled = false;
        keepAwake(false);
        document.title = pageTitle;
        job = null;
      }
    }

    async function finish(url, form) {
      for (var attempt = 1; ; attempt++) {
        try { return await post(url, form); } catch (err) {
          if (!err.network || attempt >= 5) throw err;
          await pause(job, 1500 * attempt);
        }
      }
    }

    function showReady(result, made) {
      var video = document.createElement('video');
      video.controls = true;
      video.playsInline = true;
      video.preload = 'metadata';
      if (result.poster) video.poster = result.poster;
      video.src = result.src;
      monitor.classList.toggle('is-portrait', made.height > made.width);
      clearPreview();
      $('vu-player').replaceChildren(video);
      $('vu-ready-text').textContent = result.project
        ? t.readyProject.replace('{project}', result.project) : t.readyLibrary;
      // The counter under the stage moves with it; the list itself comes with the next page load.
      [['vu-used', 1], ['vu-left', -1]].forEach(function (pair) {
        var el = $(pair[0]);
        if (el) el.textContent = Math.max(0, parseInt(el.textContent, 10) + pair[1]);
      });
      setState('ready');
      $('sr-live').textContent = $('vu-ready-text').textContent;
    }

    // --- Cancel and leaving the page --------------------------------------------------
    /* The server row counts against the user's videos until it is released. */
    function release(work) {
      if (work.videoId === null) return;
      var id = work.videoId;
      work.videoId = null;
      fetch(urlFor(d.cancelUrl, id), {
        method: 'POST', keepalive: true, credentials: 'same-origin',
        headers: { 'X-CSRFToken': d.csrf, 'X-Requested-With': 'XMLHttpRequest' }
      }).catch(function () { /* the daily cleanup releases it */ });
    }

    $('vu-cancel').addEventListener('click', function () {
      if (!job) return;
      job.cancelled = true;
      if (job.cancel) job.cancel();
      job.requests.forEach(function (xhr) { xhr.abort(); });
    });
    window.addEventListener('beforeunload', function (e) { if (job) { e.preventDefault(); e.returnValue = ''; } });
    window.addEventListener('pagehide', function () { if (job) release(job); });

    /* Phones would otherwise sleep half way through. */
    function keepAwake(on) {
      if (!on) { if (wakeLock) wakeLock.release().catch(function () {}); wakeLock = null; return; }
      if (navigator.wakeLock) navigator.wakeLock.request('screen').then(function (l) { wakeLock = l; }, function () {});
    }

    Prepare.cleanTemp();
    listActions();

    // --- "Your videos" list -------------------------------------------------------------
    function listActions() {
      document.querySelectorAll('[data-vu-video]').forEach(function (row) {
        var id = row.getAttribute('data-vu-video');
        var select = row.querySelector('[data-vu-attach]');
        var remove = row.querySelector('[data-vu-delete]');
        if (select) {
          var before = select.value;
          select.addEventListener('change', function () {
            var form = new FormData();
            form.append('project', select.value);
            select.disabled = true;
            clearListError();
            post(urlFor(d.attachUrl, id), form).then(function () {
              before = select.value;
              // A project holds one upload: clear it from the row that had it.
              document.querySelectorAll('[data-vu-attach]').forEach(function (other) {
                if (other !== select && before && other.value === before) other.value = '';
              });
            }, function (err) { select.value = before; listError(messageFor(err)); })
              .then(function () { select.disabled = false; });
          });
        }
        if (remove) {
          remove.addEventListener('click', function () {
            // Two clicks instead of a dialog: the first one asks.
            if (!remove.classList.contains('is-asking')) {
              remove.classList.add('is-asking');
              remove.textContent = t.deleteSure;
              setTimeout(function () {
                if (!remove.disabled) { remove.classList.remove('is-asking'); remove.textContent = t.deleteLabel; }
              }, 5000);
              return;
            }
            remove.disabled = true;
            clearListError();
            post(urlFor(d.deleteUrl, id), new FormData()).then(function () { window.location.reload(); }, function (err) {
              remove.disabled = false;
              remove.classList.remove('is-asking');
              remove.textContent = t.deleteLabel;
              listError(messageFor(err));
            });
          });
        }
      });
    }
    // --- Watching an upload from the list --------------------------------------------------
    var box = $('vu-lightbox');
    if (box && box.showModal) {
      var closeBox = function () { if (box.open) box.close(); };
      document.querySelectorAll('[data-vu-play]').forEach(function (button) {
        button.addEventListener('click', function () {
          var video = document.createElement('video');
          video.controls = video.autoplay = video.playsInline = true;
          if (button.dataset.poster) video.poster = button.dataset.poster;
          if (button.dataset.ratio) video.style.aspectRatio = button.dataset.ratio;
          video.src = button.getAttribute('data-vu-play');
          $('vu-lightbox-frame').replaceChildren(video);
          $('vu-lightbox-title').textContent = button.dataset.title || '';
          box.showModal();
        });
      });
      $('vu-lightbox-close').addEventListener('click', closeBox);
      box.addEventListener('click', function (e) { if (e.target === box) closeBox(); });   // the backdrop
      box.addEventListener('close', function () { $('vu-lightbox-frame').replaceChildren(); });   // stops playback
    }

    function listError(message) { $('vu-list-error-text').textContent = message; $('vu-list-error').hidden = false; }
    function clearListError() { $('vu-list-error').hidden = true; }
  });
})();
