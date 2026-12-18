/* Skillifly: turns the file the user picked into something every browser can stream.
 *
 * R2 stores files as they are (no transcoding), so this runs in the uploader's browser:
 *   - already a web-ready MP4 (H.264, up to 1080p, sane bitrate, index at the front): uploaded untouched
 *   - right video but wrong wrapper (.mov, index at the end): re-wrapped in seconds, no quality loss
 *   - anything else the browser can decode (4K, HEVC, huge bitrate...): re-encoded to 1080p H.264
 *   - anything bigger than the per-video limit: re-encoded at a bitrate that fits it
 *
 * Work is written to the browser's private disk space (OPFS), not memory, so long videos fit.
 * Uses Mediabunny (MPL-2.0), loaded only when a file is picked.
 */
(function () {
  'use strict';

  var MAX_SHORT = 1080, MAX_LONG = 1920;
  var KEEP_BITRATE = 12e6;      // at or under this an H.264 file is left alone
  var TARGET_BITRATE = 8e6;     // 1080p at up to 30 fps
  var TEMP_PREFIX = 'sf-upload-';

  function PrepareError(code) {
    this.code = code;
    this.message = code;
  }
  PrepareError.prototype = Object.create(Error.prototype);

  var scripts = {};
  function loadScript(src) {
    if (!scripts[src]) {
      scripts[src] = new Promise(function (resolve, reject) {
        var s = document.createElement('script');
        s.src = src;
        s.onload = resolve;
        s.onerror = function () { delete scripts[src]; s.remove(); reject(new PrepareError('network')); };
        document.head.appendChild(s);
      });
    }
    return scripts[src];
  }

  /* True when the MP4 index (moov) sits before the media data, so playback starts at once. */
  async function indexIsFirst(file) {
    var pos = 0;
    for (var i = 0; i < 64 && pos + 8 <= file.size; i++) {
      var head = new DataView(await file.slice(pos, pos + 16).arrayBuffer());
      var size = head.getUint32(0);
      var type = String.fromCharCode(head.getUint8(4), head.getUint8(5), head.getUint8(6), head.getUint8(7));
      if (type === 'moov') return true;
      if (type === 'mdat') return false;
      if (size === 1 && head.byteLength >= 16) size = head.getUint32(8) * 4294967296 + head.getUint32(12);
      if (size < 8) return false;
      pos += size;
    }
    return false;
  }

  function even(n) { return Math.max(2, Math.round(n / 2) * 2); }

  function fit1080(w, h) {
    var scale = Math.min(1, MAX_SHORT / Math.min(w, h), MAX_LONG / Math.max(w, h));
    return { width: even(w * scale), height: even(h * scale), scaled: scale < 1 };
  }

  /* Read the file and decide what it needs. Throws PrepareError('unreadable' | 'no_video').
   * limits.maxBytes: the largest file the server accepts; a bigger one is re-encoded to fit. */
  async function inspect(file, urls, limits) {
    var maxBytes = (limits && limits.maxBytes) || 0;
    await loadScript(urls.mediabunny);
    var MB = window.Mediabunny;
    var input = new MB.Input({ source: new MB.BlobSource(file), formats: MB.ALL_FORMATS });
    var info;
    try {
      var video = await input.getPrimaryVideoTrack();
      if (!video) throw new PrepareError('no_video');
      var audio = await input.getPrimaryAudioTrack();
      var w = await video.getDisplayWidth(), h = await video.getDisplayHeight();
      var duration = await input.computeDuration();
      var stats = await video.computePacketStats(400);
      var size = fit1080(w, h);
      var codec = await video.getCodec();
      var codecString = (await video.getCodecParameterString()) || '';
      var bitrate = duration ? Math.max(stats.averageBitrate || 0, (file.size * 8) / duration - 4e5) : 0;
      // Average over the whole file; a short sample of a varying file can mislead.
      if (duration) bitrate = Math.min(bitrate, (file.size * 8) / duration);
      info = {
        input: input, file: file, width: w, height: h, target: size, duration: duration,
        fps: stats.averagePacketRate || 30, bitrate: bitrate, codec: codec,
        audioCodec: audio ? await audio.getCodec() : null,
        audioChannels: audio ? await audio.getNumberOfChannels() : 0,
        hasAudio: !!audio, maxBytes: maxBytes
      };
      // Baseline, Main and High play everywhere; 10-bit and 4:2:2 H.264 do not.
      var webH264 = codec === 'avc' && /^avc[13]\.(42|4d|58|64)/i.test(codecString);
      var keepVideo = webH264 && !size.scaled && bitrate <= KEEP_BITRATE && !(maxBytes && file.size > maxBytes * 0.97);
      var keepAudio = !audio || info.audioCodec === 'aac' || info.audioCodec === 'mp3';
      var isMp4 = (await input.getFormat()) instanceof MB.Mp4InputFormat;
      info.mode = !keepVideo ? 'encode' : (isMp4 && keepAudio && await indexIsFirst(file)) ? 'keep' : 'wrap';
      info.estimate = info.mode === 'encode'
        ? (targetBitrate(info) + 16e4) * duration / 8 : file.size;
    } catch (err) {
      input.dispose();
      throw err instanceof PrepareError ? err : new PrepareError('unreadable');
    }
    return info;
  }

  function targetBitrate(info) {
    var pixels = info.target.width * info.target.height / (1920 * 1080);
    var rate = TARGET_BITRATE * Math.pow(pixels, 0.75) * (info.fps > 35 ? 1.4 : 1);
    if (info.bitrate) rate = Math.min(rate, info.bitrate);   // never grow the file
    rate = Math.max(rate, 1.2e6);
    if (info.maxBytes && info.duration) {
      // Leave 10% for the container and for the encoder overshooting its target.
      var cap = info.maxBytes * 0.9 * 8 / info.duration - (info.hasAudio ? 16e4 : 0);
      rate = Math.min(rate, cap);
    }
    return Math.round(Math.max(rate, 3e5));
  }

  // --- Where the converted file goes --------------------------------------
  async function tempFolder() {
    if (!(navigator.storage && navigator.storage.getDirectory)) return null;
    try { return await navigator.storage.getDirectory(); } catch (e) { return null; }
  }

  /* Delete leftovers of earlier visits. Names carry their start time: another tab may be using a recent one. */
  async function cleanTemp() {
    var dir = await tempFolder();
    if (!dir || !dir.keys) return;
    try {
      for await (var name of dir.keys()) {
        if (name.indexOf(TEMP_PREFIX) === 0 && Date.now() - parseInt(name.slice(TEMP_PREFIX.length), 10) > 864e5) {
          await dir.removeEntry(name).catch(function () {});
        }
      }
    } catch (e) { /* not important */ }
  }

  async function openOutput(MB) {
    var dir = await tempFolder();
    if (dir) {
      try {
        var name = TEMP_PREFIX + Date.now() + '.mp4';
        var handle = await dir.getFileHandle(name, { create: true });
        if (handle.createWritable) {
          var stream = await handle.createWritable();
          return {
            target: new MB.StreamTarget(stream, { chunked: true, chunkSize: 4 * 1024 * 1024 }),
            fastStart: 'reserve',
            blob: function () { return handle.getFile(); },
            discard: function () { return dir.removeEntry(name).catch(function () {}); }
          };
        }
        await dir.removeEntry(name).catch(function () {});
      } catch (e) { /* private window or old browser: use memory */ }
    }
    var buffer = new MB.BufferTarget();
    return {
      target: buffer, fastStart: 'in-memory',
      blob: async function () { return new Blob([buffer.buffer], { type: 'video/mp4' }); },
      discard: async function () {}
    };
  }

  /* Returns { blob, width, height, duration, discard }. `job.cancel` is set while it runs. */
  async function prepare(info, urls, job, onProgress) {
    var result = { width: info.width, height: info.height, duration: info.duration, discard: async function () {} };
    if (info.mode === 'keep') {
      info.input.dispose();
      result.blob = info.file;
      return result;
    }

    var MB = window.Mediabunny;
    if (info.hasAudio && info.audioCodec !== 'aac' && !(await MB.canEncodeAudio('aac'))) {
      await loadScript(urls.aacEncoder);
      window.MediabunnyAacEncoder.registerAacEncoder();
    }
    var out = await openOutput(MB);
    var conversion = null;
    try {
      var video = { codec: 'avc' };
      if (info.mode === 'encode') {
        result.width = info.target.width;
        result.height = info.target.height;
        video = {
          codec: 'avc', forceTranscode: true, width: info.target.width, height: info.target.height, fit: 'fill',
          quality: new MB.Quality({ bitrate: targetBitrate(info) }), keyFrameInterval: 2,
          allowTransformationMetadata: false
        };
        if (info.fps > 61) video.frameRate = 60;
      }
      conversion = await MB.Conversion.init({
        input: info.input, tracks: 'primary', showWarnings: false, video: video,
        audio: Object.assign({ codec: 'aac', quality: new MB.Quality({ bitrate: 16e4 }) },
                             info.audioChannels > 2 ? { numberOfChannels: 2 } : {}),
        output: new MB.Output({ format: new MB.Mp4OutputFormat({ fastStart: out.fastStart }), target: out.target }),
        tags: {}
      });
      // Losing the picture or the sound silently would be worse than stopping.
      if (!conversion.isValid || conversion.discardedTracks.length) throw new PrepareError('unreadable');
      job.cancel = function () { conversion.cancel(); };
      if (job.cancelled) throw new PrepareError('cancelled');
      conversion.onProgress = onProgress;
      await conversion.execute();
      result.blob = await out.blob();
      result.discard = out.discard;
      return result;
    } catch (err) {
      await out.discard();
      if (job.cancelled) throw new PrepareError('cancelled');
      if (err && err.name === 'QuotaExceededError') throw new PrepareError('disk');
      console.error('[video]', err);
      throw err instanceof PrepareError ? err : new PrepareError('unreadable');
    } finally {
      job.cancel = null;
      info.input.dispose();
    }
  }

  // --- Cover frame ----------------------------------------------------------
  function once(el, good, ms) {
    return new Promise(function (resolve, reject) {
      var timer = setTimeout(function () { reject(new Error('timeout')); }, ms);
      el.addEventListener(good, function () { clearTimeout(timer); resolve(); }, { once: true });
      el.addEventListener('error', function () { clearTimeout(timer); reject(new Error('media')); }, { once: true });
    });
  }

  function brightness(ctx, w, h) {
    var data = ctx.getImageData(0, 0, w, h).data, sum = 0, n = 0;
    for (var i = 0; i < data.length; i += 4 * 97) { sum += data[i] + data[i + 1] + data[i + 2]; n += 3; }
    return sum / n;
  }

  /* A JPEG of an early frame, skipping black intros. Null when the browser cannot play the file:
   * the second line of defence against publishing a video nobody can watch. */
  async function cover(blob, duration) {
    var url = URL.createObjectURL(blob);
    var video = document.createElement('video');
    video.muted = true;
    video.playsInline = true;
    video.preload = 'auto';
    try {
      var loaded = once(video, 'loadeddata', 20000);
      video.src = url;
      await loaded;
      var scale = Math.min(1, 1280 / Math.max(video.videoWidth, video.videoHeight));
      var canvas = document.createElement('canvas');
      canvas.width = Math.round(video.videoWidth * scale);
      canvas.height = Math.round(video.videoHeight * scale);
      var ctx = canvas.getContext('2d', { willReadFrequently: true });
      var points = [0.1, 0.25, 0.5, 0.75];
      for (var i = 0; i < points.length; i++) {
        var seeked = once(video, 'seeked', 15000);
        video.currentTime = Math.min(duration * points[i], Math.max(0, duration - 0.1));
        await seeked;
        ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
        if (brightness(ctx, canvas.width, canvas.height) > 22) break;
      }
      return await new Promise(function (resolve) { canvas.toBlob(resolve, 'image/jpeg', 0.86); });
    } catch (e) {
      return null;
    } finally {
      video.removeAttribute('src');
      video.load();
      URL.revokeObjectURL(url);
    }
  }

  window.SFVideoPrepare = { inspect: inspect, prepare: prepare, cover: cover, cleanTemp: cleanTemp };
})();
