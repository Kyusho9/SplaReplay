(function (global) {
  'use strict';

  const DWELL_MS = 150;
  const MAX_DATA_URL_LEN = 8 * 1024 * 1024;
  const DATA_URL_RE = /^data:image\/(?:jpeg|png|webp);base64,[A-Za-z0-9+/]+={0,2}$/i;

  let sharedToken = 0;

  function isNonEmptyString(value) {
    return typeof value === 'string' && value.trim().length > 0;
  }

  function isValidMatchId(value) {
    return isNonEmptyString(value) || (typeof value === 'number' && Number.isFinite(value));
  }

  function isNonNegInt(value) {
    return typeof value === 'number' && Number.isInteger(value) && value >= 0;
  }

  function isNonNegFinite(value) {
    return typeof value === 'number' && Number.isFinite(value) && value >= 0;
  }

  function isAllowedDataUrl(value) {
    return typeof value === 'string' && value.length <= MAX_DATA_URL_LEN && DATA_URL_RE.test(value);
  }

  function readRect(el) {
    if (!el || typeof el.getBoundingClientRect !== 'function') return null;
    const r = el.getBoundingClientRect();
    if (!r) return null;
    const x = Number.isFinite(r.left) ? r.left : Number.isFinite(r.x) ? r.x : 0;
    const y = Number.isFinite(r.top) ? r.top : Number.isFinite(r.y) ? r.y : 0;
    const width = Number.isFinite(r.width) && r.width > 0 ? r.width : 0;
    const height = Number.isFinite(r.height) && r.height > 0 ? r.height : 0;
    return { x, y, width, height };
  }

  function releaseImage(img) {
    if (!img) return;
    try {
      img.onload = null;
      img.onerror = null;
      if (typeof img.removeAttribute === 'function') {
        img.removeAttribute('src');
      } else {
        img.src = '';
      }
    } catch (_) {}
  }

  function create(options) {
    const opts = options || {};
    const surface = opts.surface || null;
    const readSession = opts.readSession;
    const allowMotion = opts.allowMotion;
    const emit = opts.emit;
    const dockClock = opts.dockClock;
    const doc = (surface && surface.ownerDocument) || global.document || null;

    let destroyed = false;
    let armed = null;
    let inFlight = null;
    let pendingFrame = null;
    let decodeEpoch = 0;
    let drawnOffsetMs = -1;
    let ctx = null;

    const canvas = doc.createElement('canvas');
    canvas.className = 'event-float__motion';
    canvas.setAttribute('aria-hidden', 'true');
    canvas.hidden = true;
    surface.appendChild(canvas);

    function safeReadSession() {
      const s = readSession();
      if (!s || !isValidMatchId(s.matchId) || !/^\d+$/.test(String(s.generation))) return null;
      return {matchId: s.matchId, generation: s.generation};
    }

    function sessionMatches(entry) {
      if (!entry) return false;
      const s = safeReadSession();
      return Boolean(s && s.matchId === entry.matchId && s.generation === entry.generation);
    }

    function isSurfaceVisible() {
      if (!surface.isConnected || doc.hidden || surface.closest('[hidden]')) return false;
      const r = surface.getBoundingClientRect();
      return r.width > 0 && r.height > 0 && r.right > 0 && r.bottom > 0 &&
        r.left < global.innerWidth && r.top < global.innerHeight;
    }

    function clearTimer(entry) {
      if (entry && entry.timerId) {
        global.clearTimeout(entry.timerId);
        entry.timerId = 0;
      }
    }

    function resetCanvas() {
      if (!canvas) return;
      canvas.hidden = true;
      if (canvas.width !== 0) canvas.width = 0;
      if (canvas.height !== 0) canvas.height = 0;
    }

    function showCanvas() {
      if (!canvas) return;
      canvas.hidden = false;
    }

    function abortDecodes() {
      decodeEpoch += 1;
      if (pendingFrame) {
        pendingFrame.dataUrl = '';
        pendingFrame = null;
      }
      if (inFlight) {
        inFlight.aborted = true;
        releaseImage(inFlight.img);
        inFlight.img = null;
        inFlight.dataUrl = '';
        inFlight = null;
      }
    }

    function cancel() {
      const prev = armed;
      if (prev) clearTimer(prev);
      armed = null;
      abortDecodes();
      drawnOffsetMs = -1;
      resetCanvas();
      if (prev && prev.started) {
        (prev.sourceIndex === -1 ? dockClock : emit)({
          ...(prev.sourceIndex === -1 ? lastClock : {}),
          matchId: prev.matchId,
          generation: prev.generation,
          sourceIndex: prev.sourceIndex,
          token: prev.token,
          active: false,
        });
      }
    }

    function paintDecoded(job, img) {
      if (
        destroyed ||
        !canvas ||
        !armed ||
        (!armed.started && armed.requestedOffsetMs === null) ||
        job.epoch !== decodeEpoch ||
        job.token !== armed.token ||
        job.sourceIndex !== armed.sourceIndex ||
        !sessionMatches(armed) ||
        !isSurfaceVisible()
      ) {
        return;
      }

      const nw = img.naturalWidth || img.width || 0;
      const nh = img.naturalHeight || img.height || 0;
      if (nw <= 0 || nh <= 0) return;

      if (!ctx) {
        try {
          ctx = canvas.getContext('2d');
        } catch (_) {
          ctx = null;
        }
      }
      if (!ctx || (typeof ctx.isContextLost === 'function' && ctx.isContextLost())) return;

      const resized = canvas.width !== nw || canvas.height !== nh;
      if (resized) {
        canvas.width = nw;
        canvas.height = nh;
      }
      try {
        ctx.drawImage(img, 0, 0, nw, nh);
      } catch (_) {
        if (resized) {
          resetCanvas();
          drawnOffsetMs = -1;
        }
        return;
      }

      drawnOffsetMs = job.offsetMs;
      showCanvas();
    }

    function pumpPending() {
      if (destroyed || inFlight || !pendingFrame) return;
      const next = pendingFrame;
      pendingFrame = null;
      if (
        !armed ||
        (!armed.started && armed.requestedOffsetMs === null) ||
        next.epoch !== decodeEpoch ||
        next.token !== armed.token ||
        next.sourceIndex !== armed.sourceIndex ||
        !sessionMatches(armed)
      ) {
        next.dataUrl = '';
        return;
      }
      startDecode(next);
    }

    function startDecode(job) {
      const ImgCtor = global.Image;
      if (typeof ImgCtor !== 'function') {
        job.dataUrl = '';
        return;
      }
      inFlight = job;
      const img = new ImgCtor();
      job.img = img;
      try {
        img.decoding = 'async';
      } catch (_) {}

      let settled = false;
      function finish(ok) {
        if (settled) return;
        settled = true;
        const stale = job.aborted || job.epoch !== decodeEpoch || inFlight !== job;
        if (stale) {
          releaseImage(img);
          job.img = null;
          job.dataUrl = '';
          return;
        }
        inFlight = null;
        if (ok) paintDecoded(job, img);
        releaseImage(img);
        job.img = null;
        job.dataUrl = '';
        pumpPending();
      }

      img.onload = function () {
        if (job.aborted || job.epoch !== decodeEpoch || inFlight !== job) {
          releaseImage(img);
          job.img = null;
          job.dataUrl = '';
          return;
        }
        if (typeof img.decode === 'function') {
          try {
            const p = img.decode();
            if (p && typeof p.then === 'function') {
              p.then(
                function () { finish(true); },
                function () { finish(false); }
              );
              return;
            }
          } catch (_) {
            finish(false);
            return;
          }
        }
        finish(true);
      };

      img.onerror = function () {
        finish(false);
      };

      try {
        img.src = job.dataUrl;
      } catch (_) {
        finish(false);
      }
    }

    function arm(event, initialOffsetMs) {
      if (destroyed) return;
      const offsetArg = initialOffsetMs === undefined ? -1 : initialOffsetMs;
      const session = safeReadSession();
      const validEvent = Boolean(
        event &&
        typeof event === 'object' &&
        isNonEmptyString(event.mediaId) &&
        isNonNegInt(event.sourceIndex)
      );

      if (!validEvent || !session || !isSurfaceVisible()) {
        cancel();
        return;
      }

      if (
        armed &&
        armed.matchId === session.matchId &&
        armed.generation === session.generation &&
        armed.mediaId === event.mediaId &&
        armed.sourceIndex === event.sourceIndex
      ) {
        return;
      }

      cancel();
      if (!allowMotion() && !isNonNegFinite(offsetArg)) return;

      const requestedOffsetMs = isNonNegFinite(offsetArg) ? Math.round(offsetArg) : null;
      const entry = {
        matchId: session.matchId,
        generation: session.generation,
        mediaId: event.mediaId,
        sourceIndex: event.sourceIndex,
        requestedOffsetMs,
        token: ++sharedToken,
        started: false,
        timerId: 0,
      };
      armed = entry;

      if (!allowMotion()) return; // The return may seed a still even with reduced motion.
      entry.timerId = global.setTimeout(function () {
        if (destroyed || armed !== entry) return;
        entry.timerId = 0;
        if (!allowMotion() || !isSurfaceVisible() || !sessionMatches(entry)) {
          cancel();
          return;
        }
        const token = entry.token;
        entry.started = true;
        const payload = {
          matchId: entry.matchId,
          generation: entry.generation,
          sourceIndex: entry.sourceIndex,
          token,
          active: true,
        };
        if (entry.requestedOffsetMs !== null) {
          payload.requestedOffsetMs = entry.requestedOffsetMs;
        }
        emit(payload);
      }, DWELL_MS);
    }

    let lastDockTick = -Infinity;
    let lastClock = null;
    function syncDock(clock, force) {
      const session = safeReadSession();
      if (!session || !isSurfaceVisible()) { cancel(); return; }
      if (armed?.sourceIndex !== -1 || !sessionMatches(armed)) {
        cancel();
        armed = {...session, sourceIndex:-1, token:++sharedToken, started:true};
        force = true;
      }
      const now = performance.now();
      if (!force && lastClock && lastClock.playing === clock.playing && lastClock.volume === clock.volume) {
        if (clock.playing && now - lastDockTick < 110) return;
        if (!clock.playing && clock.positionMs === lastClock.positionMs) return;
      }
      lastClock = clock;
      lastDockTick = now;
      dockClock({...session, token:armed.token, active:true, ...clock});
    }

    function setFrame(token, sourceIndex, dataUrl, offsetMs) {
      if (
        destroyed ||
        !armed ||
        (!armed.started && armed.requestedOffsetMs === null) ||
        !isNonNegInt(token) ||
        token <= 0 ||
        token !== armed.token ||
        sourceIndex !== armed.sourceIndex ||
        !sessionMatches(armed) ||
        !isNonNegFinite(offsetMs) ||
        !isAllowedDataUrl(dataUrl)
      ) {
        return false;
      }

      const job = {
        token,
        sourceIndex,
        dataUrl,
        offsetMs: Math.round(offsetMs),
        epoch: decodeEpoch,
        aborted: false,
        img: null,
      };

      if (inFlight) {
        if (pendingFrame) pendingFrame.dataUrl = '';
        pendingFrame = job;
      } else {
        startDecode(job);
      }
      return true;
    }

    function getToken() {
      return !destroyed && armed && sessionMatches(armed) ? armed.token : -1;
    }

    function snapshot() {
      const rect = readRect(surface) || { x: 0, y: 0, width: 0, height: 0 };
      const previewToken = getToken();
      return {
        previewToken,
        offsetMs: previewToken > 0 ? drawnOffsetMs : -1,
        rect,
      };
    }

    function cancelPendingHover() {
      if (armed && !armed.started && armed.requestedOffsetMs === null) cancel();
    }

    function destroy() {
      if (destroyed) return;
      cancel();
      destroyed = true;
      canvas.remove();
      ctx = null;
    }

    return { arm, syncDock, cancel, cancelPendingHover, setFrame, snapshot, getToken, destroy };
  }

  function findReturnEvent(events, mediaId, positionMs, isEligible, preferredSourceIndex, isWholeMatch = false) {
    if (!Array.isArray(events) || events.length === 0) return null;
    if (!isNonEmptyString(mediaId) || !isNonNegFinite(positionMs)) return null;

    const pref = preferredSourceIndex === undefined ? -1 : preferredSourceIndex;
    const hasPreferred = isNonNegInt(pref);
    const checkEligible = typeof isEligible === 'function' ? isEligible : null;

    let best = null;
    let bestExact = false;
    let bestPreferred = false;
    let bestDist = Infinity;

    for (let i = 0; i < events.length; i += 1) {
      const ev = events[i];
      if (!ev || typeof ev !== 'object') continue;
      const exact = ev.mediaId === mediaId;
      if (!exact && (!isWholeMatch || !isNonEmptyString(ev.mediaId) || ev.mediaFullMatch !== false
          || !isNonNegFinite(ev.previewMatchStartMs) || !isNonNegFinite(ev.previewMatchEndMs)
          || positionMs < ev.previewMatchStartMs || positionMs >= ev.previewMatchEndMs)) continue;
      if (!isNonNegInt(ev.sourceIndex)) continue;
      if (!isNonNegFinite(ev.at)) continue;
      if (
        !isNonNegFinite(ev.mediaOffsetMs) ||
        !isNonNegFinite(ev.previewStartMs) ||
        !isNonNegFinite(ev.previewEndMs) ||
        ev.previewEndMs <= ev.previewStartMs
      ) {
        continue;
      }

      const eventAtMs = Math.round(ev.at * 1000);
      const fileTimeMs = ev.mediaOffsetMs + positionMs - eventAtMs;
      if (!(fileTimeMs >= ev.previewStartMs && fileTimeMs < ev.previewEndMs)) continue;

      if (checkEligible) {
        try {
          if (!checkEligible(ev)) continue;
        } catch (_) {
          continue;
        }
      }

      const isPref = hasPreferred && ev.sourceIndex === pref;
      const dist = Math.abs(positionMs - eventAtMs);

      // A long highlight can contain several different encounters. A previous
      // selection only disambiguates two records at the same distance (e.g. a trade).
      const closer = dist < bestDist || (dist === bestDist && isPref && !bestPreferred);
      if (!best || (exact && !bestExact) || (exact === bestExact && closer)) {
        best = ev;
        bestExact = exact;
        bestPreferred = isPref;
        bestDist = dist;
      }
    }

    return best;
  }

  global.CometHoverMotion = Object.freeze({
    create,
    findReturnEvent,
  });
})(typeof window !== 'undefined' ? window : globalThis);
