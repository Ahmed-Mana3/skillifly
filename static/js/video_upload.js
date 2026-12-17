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

    function setState(name) {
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

    function progress(label, fraction, detail, hint) {
      var pct = Math.max(0, Math.min(1, fraction)) * 100;
      if ($('vu-progress-label').textContent !== label) {
        $('vu-progress-label').textContent = label;
        $('sr-live').textContent = label;
      }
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

    // --- Pick a file -----------------------------------------------------------
    function reset() {
      if (selected) { try { selected.info.input.dispose(); } catch (e) { /* already closed */ } }
      selected = null;
      if ($('vu-file-input')) $('vu-file-input').value = '';
      clearError();
      setState('idle');
    }

    async function pick(file) {
      reset();
      if (!file) return;
      if (!file.size) return showError(t.errEmpty);
      setState('checking');
      try {
        var info = await Prepare.inspect(file, urls);
        if (info.duration > parseInt(d.maxSeconds, 10)) throw Object.assign(new Error(t.errLong), { shown: true });
        // The estimate is rough, so only stop what clearly cannot fit; the server checks the real size.
        if (info.estimate > parseInt(d.freeBytes, 10) * 1.25) throw Object.assign(new Error(t.errQuota), { shown: true });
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
      setState('selected');
    }

    var zone = $('vu-dropzone');
    if (!zone) return listActions();   // no uploader on the page (plan ended): only the list works
    ['dragenter', 'dragover'].forEach(function (type) {
      zone.addEventListener(type, function (e) { e.preventDefault(); zone.classList.add('is-dragover'); });
    });
    ['dragleave', 'dragend', 'drop'].forEach(function (type) {
      zone.addEventListener(type, function (e) { e.preventDefault(); zone.classList.remove('is-dragover'); });
    });
    zone.addEventListener('drop', function (e) { pick(e.dataTransfer && e.dataTransfer.files[0]); });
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
        setState('idle');
        $('vu-file-input').value = '';
        showError(cancelled ? t.cancelled : messageFor(err));
      } finally {
        if (made) made.discard();
        $('vu-cancel').disabled = false;
        keepAwake(false);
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
      video.style.aspectRatio = made.width + ' / ' + made.height;
      $('vu-player').replaceChildren(video);
      $('vu-ready-text').textContent = result.project
        ? t.readyProject.replace('{project}', result.project) : t.readyLibrary;
      setState('ready');
      $('sr-live').textContent = $('vu-ready-text').textContent;
    }

    // --- Cancel and leaving the page --------------------------------------------------
    /* The server row holds space against the user's 10 GB until it is released. */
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
    function listError(message) { $('vu-list-error-text').textContent = message; $('vu-list-error').hidden = false; }
    function clearListError() { $('vu-list-error').hidden = true; }
  });
})();
