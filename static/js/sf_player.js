/* Skillifly video player for files uploaded to R2 (see core/video_access.py).
 *
 * Markup comes from portfolios/common/r2_player.html:
 *   <div class="sfp" data-sfp="film|reel" data-src="..." data-poster="..." data-w data-h data-title>
 *
 * Loading rules, so a portfolio full of videos stays light:
 *   film: cover image only, plus the first bytes (length, size). The rest loads on play.
 *   reel: nothing until its slide is on screen; then the next one starts loading once the current
 *         one is comfortable. Reels further away give their memory back.
 */
(function () {
  'use strict';

  if (window.SFPlayerLoaded) return;   // the include adds this script once per video
  window.SFPlayerLoaded = true;

  var ICON = {
    play: 'M8 5v14l11-7z', pause: 'M6 5h4v14H6zM14 5h4v14h-4z',
    sound: 'M3 9v6h4l5 5V4L7 9H3zm13.5 3A4.5 4.5 0 0 0 14 7.97v8.05A4.5 4.5 0 0 0 16.5 12zM14 3.23v2.06a7 7 0 0 1 0 13.42v2.06a9 9 0 0 0 0-17.54z',
    muted: 'M3 9v6h4l5 5V4L7 9H3zm18.5.9L20.1 8.5 18 10.6l-2.1-2.1-1.4 1.4 2.1 2.1-2.1 2.1 1.4 1.4 2.1-2.1 2.1 2.1 1.4-1.4-2.1-2.1z',
    full: 'M7 14H5v5h5v-2H7zM5 10h2V7h3V5H5zm12 7h-3v2h5v-5h-2zM14 5v2h3v3h2V5z',
    unfull: 'M5 16h3v3h2v-5H5zm3-8H5v2h5V5H8zm6 11h2v-3h3v-2h-5zm2-11V5h-2v5h5V8z'
  };
  function icon(name) { return '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="' + ICON[name] + '"/></svg>'; }

  function el(tag, className, html) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (html) node.innerHTML = html;
    return node;
  }
  function button(className, name, label) {
    var b = el('button', className, icon(name));
    b.type = 'button';
    b.setAttribute('aria-label', label);
    return b;
  }
  function set(b, name, label) { b.innerHTML = icon(name); b.setAttribute('aria-label', label); }
  function range(className, label, max) {
    var r = el('input', className);
    r.type = 'range'; r.min = 0; r.max = max; r.step = 'any'; r.value = 0;
    r.setAttribute('aria-label', label);
    return r;
  }
  function clock(s) {
    s = Math.max(0, Math.floor(s || 0));
    var h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, sec = ('0' + s % 60).slice(-2);
    return h ? h + ':' + ('0' + m).slice(-2) + ':' + sec : m + ':' + sec;
  }

  /* The <video>, spinner and error handling shared by both players. */
  function base(box) {
    var video = el('video');
    video.playsInline = true;
    video.setAttribute('playsinline', '');
    video.preload = 'none';
    video.disablePictureInPicture = box.dataset.sfp === 'reel';
    if (box.dataset.poster) video.poster = box.dataset.poster;
    if (box.dataset.title) video.setAttribute('aria-label', box.dataset.title);
    box.appendChild(video);
    box.appendChild(el('div', 'sfp__spin'));

    var player = { box: box, video: video, wanted: false, tries: 0 };
    var waiting = function (on) { box.classList.toggle('is-waiting', on); };
    video.addEventListener('waiting', function () { waiting(true); });
    ['playing', 'canplay', 'pause', 'seeked'].forEach(function (type) {
      video.addEventListener(type, function () { waiting(false); });
    });
    video.addEventListener('playing', function () { player.tries = 0; });

    player.load = function (preload) {
      video.preload = preload;
      if (!video.getAttribute('src')) video.src = box.dataset.src;
    };
    player.unload = function () {
      if (!video.getAttribute('src')) return;
      video.pause();
      video.removeAttribute('src');
      video.load();
    };
    player.play = function () {
      player.wanted = true;
      player.load('auto');
      if (video.readyState < 3) waiting(true);
      return video.play();
    };
    player.pause = function () { player.wanted = false; video.pause(); };

    /* A dropped connection shows up as an error: reload and carry on from the same second. */
    video.addEventListener('error', function () {
      if (!video.getAttribute('src')) return;
      waiting(false);
      if (player.tries++ < 2) {
        var at = video.currentTime;
        setTimeout(function () {
          if (!video.getAttribute('src')) return;
          video.load();
          if (at) video.addEventListener('loadedmetadata', function () { video.currentTime = at; }, { once: true });
          if (player.wanted) video.play().catch(function () {});
        }, 900 * player.tries);
        return;
      }
      if (box.querySelector('.sfp__note')) return;
      var note = el('div', 'sfp__note', '<span>This video could not load.</span>');
      var retry = el('button', 'sfp__retry', 'Try again');
      retry.type = 'button';
      // Links to the file expire after some hours; a page left open that long needs a fresh one.
      retry.addEventListener('click', function () { window.location.reload(); });
      note.appendChild(retry);
      box.appendChild(note);
    });
    return player;
  }

  /* Coloured part = watched, lighter part = loaded. */
  function paint(seek, video) {
    var total = video.duration || 0, now = total ? video.currentTime / total * 100 : 0, loaded = now;
    for (var i = 0; i < video.buffered.length; i++) {
      if (video.buffered.start(i) <= video.currentTime + 0.5) loaded = Math.max(loaded, video.buffered.end(i) / (total || 1) * 100);
    }
    seek.style.setProperty('--track', 'linear-gradient(to right, var(--sfp-accent) ' + now + '%, rgba(255,255,255,.5) ' + now +
      '% ' + loaded + '%, rgba(255,255,255,.22) ' + loaded + '%)');
  }
  function bindSeek(seek, player) {
    var video = player.video, dragging = false;
    seek.addEventListener('input', function () {
      dragging = true;
      if (video.duration) video.currentTime = seek.value / 1000 * video.duration;
      paint(seek, video);
    });
    seek.addEventListener('change', function () { dragging = false; });
    var update = function () {
      if (!dragging && video.duration) seek.value = video.currentTime / video.duration * 1000;
      paint(seek, video);
    };
    ['timeupdate', 'progress', 'loadedmetadata', 'seeked'].forEach(function (type) { video.addEventListener(type, update); });
  }

  // --- Film: one long video with full controls --------------------------------
  var playing = null;

  function film(box) {
    var player = base(box), video = player.video;
    box.classList.add('sfp--film');
    box.tabIndex = 0;
    box.setAttribute('role', 'group');
    box.setAttribute('aria-label', box.dataset.title || 'Video');

    var big = button('sfp__big', 'play', 'Play');
    var seek = range('sfp__seek', 'Seek', 1000);
    var play = button('sfp__btn', 'play', 'Play');
    var mute = button('sfp__btn', 'sound', 'Mute');
    var volume = range('sfp__vol', 'Volume', 1);
    volume.value = 1;
    var time = el('span', 'sfp__time', '0:00 / 0:00');
    var rate = el('button', 'sfp__btn sfp__rate', '1×');
    rate.type = 'button';
    rate.setAttribute('aria-label', 'Playback speed');
    var full = button('sfp__btn', 'full', 'Full screen');
    var row = el('div', 'sfp__row');
    row.append(play, mute, volume, time, el('span', 'sfp__gap'), rate, full);
    var bar = el('div', 'sfp__bar');
    bar.append(seek, row);
    box.append(big, bar);
    bindSeek(seek, player);
    player.load('metadata');

    var idle;
    function awake() {
      box.classList.remove('is-idle');
      clearTimeout(idle);
      if (!video.paused) idle = setTimeout(function () { box.classList.add('is-idle'); }, 2600);
    }
    function toggle() {
      if (video.paused) player.play().catch(function () {}); else player.pause();
    }
    function mutedIcon() {
      var off = video.muted || !video.volume;
      set(mute, off ? 'muted' : 'sound', off ? 'Unmute' : 'Mute');
      var level = off ? 0 : video.volume;
      volume.value = level;
      volume.style.setProperty('--track', 'linear-gradient(to right,#fff ' + level * 100 + '%,rgba(255,255,255,.3) ' + level * 100 + '%)');
    }
    function isFull() { return document.fullscreenElement === box || document.webkitFullscreenElement === box; }
    function toggleFull() {
      if (isFull()) return (document.exitFullscreen || document.webkitExitFullscreen).call(document);
      if (box.requestFullscreen) return box.requestFullscreen().catch(function () {});
      if (box.webkitRequestFullscreen) return box.webkitRequestFullscreen();
      if (video.webkitEnterFullscreen) video.webkitEnterFullscreen();   // iPhone
    }

    big.addEventListener('click', toggle);
    play.addEventListener('click', toggle);
    mute.addEventListener('click', function () {
      if (!video.volume) video.volume = 1;
      video.muted = !video.muted;
    });
    volume.addEventListener('input', function () { video.volume = volume.value; video.muted = false; });
    rate.addEventListener('click', function () {
      var steps = [1, 1.25, 1.5, 2];
      video.playbackRate = steps[(steps.indexOf(video.playbackRate) + 1) % steps.length];
    });
    video.addEventListener('ratechange', function () { rate.textContent = video.playbackRate + '×'; });
    full.addEventListener('click', toggleFull);
    ['fullscreenchange', 'webkitfullscreenchange'].forEach(function (type) {
      document.addEventListener(type, function () { set(full, isFull() ? 'unfull' : 'full', isFull() ? 'Exit full screen' : 'Full screen'); });
    });

    // Touch: the first tap only brings the controls back. Mouse: a click pauses.
    video.addEventListener('click', function (e) {
      var hidden = box.classList.contains('is-idle');
      awake();
      if (e.pointerType === 'touch' && (hidden || !video.paused)) return;
      toggle();
    });
    video.addEventListener('dblclick', toggleFull);
    ['pointermove', 'pointerdown', 'focusin'].forEach(function (type) { box.addEventListener(type, awake); });
    box.addEventListener('mouseleave', function () { if (!video.paused) box.classList.add('is-idle'); });

    video.addEventListener('play', function () {
      if (playing && playing !== player) playing.pause();   // a page of cards: one at a time
      playing = player;
      box.classList.add('is-started');
      set(play, 'pause', 'Pause');
      awake();
    });
    video.addEventListener('pause', function () { set(play, 'play', 'Play'); awake(); });
    video.addEventListener('ended', function () { box.classList.remove('is-started'); });
    video.addEventListener('volumechange', mutedIcon);
    ['timeupdate', 'loadedmetadata', 'seeked'].forEach(function (type) {
      video.addEventListener(type, function () { time.textContent = clock(video.currentTime) + ' / ' + clock(video.duration); });
    });
    mutedIcon();

    box.addEventListener('keydown', function (e) {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      var onButton = e.target.tagName === 'BUTTON', onRange = e.target.tagName === 'INPUT';
      var key = e.key.toLowerCase();
      if ((key === ' ' && !onButton) || key === 'k') toggle();
      else if (key === 'arrowright' && !onRange) video.currentTime = Math.min(video.duration || 0, video.currentTime + 5);
      else if (key === 'arrowleft' && !onRange) video.currentTime = Math.max(0, video.currentTime - 5);
      else if (key === 'm') mute.click();
      else if (key === 'f') toggleFull();
      else return;
      e.preventDefault();
      awake();
    });
    return player;
  }

  // --- Reels: one plays, the next is ready --------------------------------------
  var soundOn = false;   // turning the sound on once keeps it on for the following reels

  function reel(box) {
    var player = base(box), video = player.video;
    box.classList.add('sfp--reel');
    // Tall videos fill the screen; square and wide ones are shown whole.
    if (box.dataset.h / box.dataset.w >= 1.6) box.classList.add('is-cover');
    video.loop = true;
    video.muted = true;

    var tap = el('div', 'sfp__tap');
    var mark = el('div', 'sfp__pausemark', icon('play'));
    var sound = button('sfp__sound', 'muted', 'Turn sound on');
    var seek = range('sfp__seek', 'Seek', 1000);
    box.append(tap, mark, sound, seek);
    bindSeek(seek, player);

    function soundIcon() {
      set(sound, video.muted ? 'muted' : 'sound', video.muted ? 'Turn sound on' : 'Turn sound off');
      if (video.muted && !soundOn) sound.append(el('span', '', 'Tap for sound'));
    }
    video.addEventListener('volumechange', soundIcon);
    soundIcon();
    sound.addEventListener('click', function () {
      soundOn = video.muted;
      video.muted = !soundOn;
      soundIcon();
    });
    tap.addEventListener('click', function () {
      if (video.paused) player.start(); else { player.pause(); box.classList.add('is-paused'); }
    });
    video.addEventListener('playing', function () { box.classList.remove('is-paused'); });

    player.start = function () {
      video.muted = !soundOn;
      return player.play().catch(function (err) {
        if (err.name !== 'NotAllowedError') return;
        // The browser wants a tap before sound (or before any playback, in battery saver).
        video.muted = true;
        return video.play().catch(function () { box.classList.remove('is-waiting'); box.classList.add('is-paused'); });
      });
    };
    player.stop = function () { player.pause(); box.classList.remove('is-paused', 'is-waiting'); };
    return player;
  }

  function reels(boxes) {
    var players = new Map();   // slide -> player
    var current = null, visible = new Map();
    boxes.forEach(function (box) { players.set(box.closest('[data-project-id]') || box, reel(box)); });

    /* Slides can be reordered by the theme (a clicked reel comes first), so read the order each time. */
    function inOrder() {
      return Array.from(players.keys()).sort(function (a, b) {
        return a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1;
      });
    }
    function prepareNext(slide) {
      var order = inOrder(), i = order.indexOf(slide);
      order.forEach(function (other, n) {
        var p = players.get(other);
        if (n === i + 1) p.load('auto');
        else if (Math.abs(n - i) > 2) p.unload();
      });
    }
    function activate(slide) {
      if (current === slide) return;
      if (current) players.get(current).stop();
      current = slide;
      if (!slide) return;
      var p = players.get(slide);
      p.start();
      var go = function () { if (current === slide) prepareNext(slide); };
      if (p.video.readyState >= 4) go();
      else p.video.addEventListener('canplaythrough', go, { once: true });
    }

    var watcher = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) { visible.set(e.target, e.intersectionRatio); });
      var best = null, most = 0.55;
      visible.forEach(function (ratio, slide) { if (ratio >= most) { most = ratio; best = slide; } });
      activate(best);
    }, { threshold: [0, 0.3, 0.55, 0.8] });
    players.forEach(function (p, slide) { watcher.observe(slide); });

    document.addEventListener('visibilitychange', function () {
      if (!current) return;
      var p = players.get(current);
      if (document.hidden) { p.resume = !p.video.paused; p.video.pause(); }
      else if (p.resume) p.start();
    });
  }

  function init() {
    document.querySelectorAll('[data-sfp="film"]').forEach(film);
    var list = Array.from(document.querySelectorAll('[data-sfp="reel"]'));
    if (list.length) reels(list);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
