// Bakes a world-anchored, five-pigment surface into the analysis timeline's tile cache.
// The same field supplies color ownership, wet reflections and irregular outer edges.
'use strict';

window.CometInkFloor = function createInkFloor({
  clamp, lerp, smoothstep, seededUnit, seededSigned, parseHexRgb, resolveInkLanePalette
}) {
  var FLOOR_INK_TWO_PI = Math.PI * 2;
  var FLOOR_INK_NOISE_SZ = 128;
  var FLOOR_INK_NOISE_MASK = 127;
  var FLOOR_INK_SURF_SZ = 256;
  var FLOOR_INK_SURF_MASK = 255;
  var FLOOR_INK_GRAD_X = new Float32Array([
    1.0, 0.92388, 0.70711, 0.38268, 0.0, -0.38268, -0.70711, -0.92388,
    -1.0, -0.92388, -0.70711, -0.38268, 0.0, 0.38268, 0.70711, 0.92388
  ]);
  var FLOOR_INK_GRAD_Y = new Float32Array([
    0.0, 0.38268, 0.70711, 0.92388, 1.0, 0.92388, 0.70711, 0.38268,
    0.0, -0.38268, -0.70711, -0.92388, -1.0, -0.92388, -0.70711, -0.38268
  ]);
  var FLOOR_INK_TABLES = null;
  var FLOOR_INK_SCRATCH = null;
  var FLOOR_INK_SAMPLE_TMP = { y: 0, z: 0, en: 0, prog: 0, st: 0, orb: 0 };
  var FLOOR_INK_ASYM_TMP = { topAdd: 0, botAdd: 0 };

  function floorInkHash2(ix, iy, seed) {
    var h = (ix * 374761393 + iy * 668265263 + seed * 1442695041) | 0;
    h = Math.imul(h ^ (h >>> 13), 1274126177);
    return (h ^ (h >> 16)) & 15;
  }

  function floorInkPerlinPeriodic(fx, fy, period, seed) {
    var x0 = Math.floor(fx);
    var y0 = Math.floor(fy);
    var tx = fx - x0;
    var ty = fy - y0;
    var u = tx * tx * tx * (tx * (tx * 6 - 15) + 10);
    var v = ty * ty * ty * (ty * (ty * 6 - 15) + 10);

    var ix0 = ((x0 % period) + period) % period;
    var ix1 = ix0 + 1;
    if (ix1 >= period) ix1 -= period;
    var iy0 = ((y0 % period) + period) % period;
    var iy1 = iy0 + 1;
    if (iy1 >= period) iy1 -= period;

    var g00 = floorInkHash2(ix0, iy0, seed);
    var g10 = floorInkHash2(ix1, iy0, seed);
    var g01 = floorInkHash2(ix0, iy1, seed);
    var g11 = floorInkHash2(ix1, iy1, seed);

    var d00 = FLOOR_INK_GRAD_X[g00] * tx + FLOOR_INK_GRAD_Y[g00] * ty;
    var d10 = FLOOR_INK_GRAD_X[g10] * (tx - 1) + FLOOR_INK_GRAD_Y[g10] * ty;
    var d01 = FLOOR_INK_GRAD_X[g01] * tx + FLOOR_INK_GRAD_Y[g01] * (ty - 1);
    var d11 = FLOOR_INK_GRAD_X[g11] * (tx - 1) + FLOOR_INK_GRAD_Y[g11] * (ty - 1);

    var nx0 = d00 + (d10 - d00) * u;
    var nx1 = d01 + (d11 - d01) * u;
    return (nx0 + (nx1 - nx0) * v) * 1.41421356;
  }

  // Generate seamless normal and edge-noise maps once. Adjacent timeline tiles share them.
  function floorInkInitTables() {
    if (FLOOR_INK_TABLES) return FLOOR_INK_TABLES;

    var nSz = FLOOR_INK_NOISE_SZ;
    var noiseShape = new Float32Array(nSz * nSz);
    var noiseDetail = new Float32Array(nSz * nSz);
    var x, y, idx = 0;

    for (y = 0; y < nSz; y++) {
      var vy = y / nSz;
      for (x = 0; x < nSz; x++) {
        var vx = x / nSz;
        var wx = vx + 0.055 * floorInkPerlinPeriodic(vx * 3, vy * 3, 3, 11);
        var wy = vy + 0.055 * floorInkPerlinPeriodic(vx * 3 + 1.3, vy * 3 + 0.7, 3, 29);
        var s0 = floorInkPerlinPeriodic(wx * 4, wy * 4, 4, 43);
        var s1 = floorInkPerlinPeriodic(wx * 8, wy * 8, 8, 71);
        noiseShape[idx] = clamp(s0 * 0.68 + s1 * 0.36, -1, 1);

        var d0 = floorInkPerlinPeriodic(vx * 10, vy * 10, 10, 103);
        var d1 = floorInkPerlinPeriodic(vx * 20, vy * 20, 20, 149);
        noiseDetail[idx] = clamp(d0 * 0.66 + d1 * 0.38, -1, 1);
        idx++;
      }
    }

    var sSz = FLOOR_INK_SURF_SZ;
    var hBuf = new Float32Array(sSz * sSz);
    var surfCluster = new Float32Array(sSz * sSz);
    var surfSx = new Float32Array(sSz * sSz);
    var surfSy = new Float32Array(sSz * sSz);

    idx = 0;
    for (y = 0; y < sSz; y++) {
      var sv = y / sSz;
      var bv = sv * FLOOR_INK_TWO_PI;
      for (x = 0; x < sSz; x++) {
        var su = x / sSz;
        var au = su * FLOOR_INK_TWO_PI;

        var c0 = floorInkPerlinPeriodic(su * 3, sv * 3, 3, 211);
        var c1 = floorInkPerlinPeriodic(su * 6, sv * 6, 6, 257);
        var clusterRaw = c0 * 0.72 + c1 * 0.34;
        var cl = smoothstep(clamp((clusterRaw + 0.16) / 0.5, 0, 1));
        surfCluster[idx] = cl;

        var w0 = floorInkPerlinPeriodic(su * 3, sv * 3, 3, 311);
        var w1 = floorInkPerlinPeriodic(su * 3 + 1.7, sv * 3 + 0.9, 3, 353);
        var wu = au + w0 * 1.15 + 0.35 * Math.sin(bv * 2 + 0.6);
        var wv = bv + w1 * 1.15 + 0.32 * Math.cos(au * 2 - 0.9);

        var waveMain = 0.56 * Math.sin(wu * 2 + wv * 5 + 0.4) +
          0.44 * Math.cos(wu * 3 - wv * 4 + 1.8);
        var waveCrisp = 0.30 * Math.sin(wu * 5 + wv * 8 - 0.7) +
          0.22 * Math.cos(wu * 6 - wv * 7 + 2.3);
        var broadSwell = 0.14 * floorInkPerlinPeriodic(su * 2, sv * 2, 2, 401);

        hBuf[idx] = cl * (waveMain + waveCrisp) + broadSwell;
        idx++;
      }
    }

    var slopeGain = 2.55;
    for (y = 0; y < sSz; y++) {
      var yUp = ((y - 1) & FLOOR_INK_SURF_MASK) * sSz;
      var yMid = y * sSz;
      var yDn = ((y + 1) & FLOOR_INK_SURF_MASK) * sSz;
      for (x = 0; x < sSz; x++) {
        var xL = (x - 1) & FLOOR_INK_SURF_MASK;
        var xR = (x + 1) & FLOOR_INK_SURF_MASK;
        surfSx[yMid + x] = (hBuf[yMid + xR] - hBuf[yMid + xL]) * slopeGain;
        surfSy[yMid + x] = (hBuf[yDn + x] - hBuf[yUp + x]) * slopeGain;
      }
    }

    FLOOR_INK_TABLES = {
      noiseShape: noiseShape,
      noiseDetail: noiseDetail,
      surfSx: surfSx,
      surfSy: surfSy,
      surfCluster: surfCluster
    };
    return FLOOR_INK_TABLES;
  }

  function floorInkSample128(tbl, x, y) {
    var x0 = Math.floor(x);
    var y0 = Math.floor(y);
    var fx = x - x0;
    var fy = y - y0;
    var ix0 = x0 & FLOOR_INK_NOISE_MASK;
    var ix1 = (ix0 + 1) & FLOOR_INK_NOISE_MASK;
    var iy0 = (y0 & FLOOR_INK_NOISE_MASK) << 7;
    var iy1 = ((y0 + 1) & FLOOR_INK_NOISE_MASK) << 7;
    var a = tbl[iy0 | ix0];
    var b = tbl[iy0 | ix1];
    var c = tbl[iy1 | ix0];
    var d = tbl[iy1 | ix1];
    var top = a + (b - a) * fx;
    var bot = c + (d - c) * fx;
    return top + (bot - top) * fy;
  }

  function floorInkSample256(tbl, x, y) {
    var x0 = Math.floor(x);
    var y0 = Math.floor(y);
    var fx = x - x0;
    var fy = y - y0;
    var ix0 = x0 & FLOOR_INK_SURF_MASK;
    var ix1 = (ix0 + 1) & FLOOR_INK_SURF_MASK;
    var iy0 = (y0 & FLOOR_INK_SURF_MASK) << 8;
    var iy1 = ((y0 + 1) & FLOOR_INK_SURF_MASK) << 8;
    var a = tbl[iy0 | ix0];
    var b = tbl[iy0 | ix1];
    var c = tbl[iy1 | ix0];
    var d = tbl[iy1 | ix1];
    var top = a + (b - a) * fx;
    var bot = c + (d - c) * fx;
    return top + (bot - top) * fy;
  }

  // Reuse the field buffers across tiles. Only a larger viewport needs more capacity.
  function floorInkEnsureScratch(gridW, gridH) {
    var st = FLOOR_INK_SCRATCH;
    if (!st) {
      var c = typeof document !== 'undefined'
        ? document.createElement('canvas')
        : (typeof OffscreenCanvas !== 'undefined' ? new OffscreenCanvas(64, 64) : null);
      if (!c) return null;
      var g = c.getContext('2d');
      if (!g) return null;
      st = {
        canvas: c,
        ctx: g,
        capW: 0,
        capH: 0,
        imgData: null,
        u32: null,
        frameGen: 1,
        laneGen: 1,
        extraGen: 1,
        outStamp: null,
        outWetStamp: null,
        outWetSd: null,
        outL1: null,
        outL2: null,
        outSd1: null,
        outSd2: null,
        outClaim1: null,
        outClaim2: null,
        outAlpha1: null,
        outAlpha2: null,
        outEn1: null,
        outEn2: null,
        laneStamp: null,
        extraStamp: null,
        laneDist2: null,
        laneParam: null,
        laneSign: null,
        laneExtraSd: null,
        colMinY: null,
        colMaxY: null,
        tileMinY: null,
        tileMaxY: null,
        vertCap: 0,
        vX: null,
        vY: null,
        vT: null,
        vZ: null,
        vEn: null,
        vWTop: null,
        vWBot: null,
        vProg: null,
        vAlpha: null,
        vState: null,
        vOrb: null
      };
      FLOOR_INK_SCRATCH = st;
    }

    if (gridW > st.capW || gridH > st.capH) {
      var newW = Math.max(st.capW, ((gridW + 63) >> 6) << 6);
      var newH = Math.max(st.capH, ((gridH + 63) >> 6) << 6);
      var sz = newW * newH;
      st.capW = newW;
      st.capH = newH;
      st.canvas.width = newW;
      st.canvas.height = newH;
      st.imgData = st.ctx.createImageData(newW, newH);
      st.u32 = new Uint32Array(st.imgData.data.buffer);
      st.frameGen = 1;
      st.laneGen = 1;
      st.extraGen = 1;
      st.outStamp = new Uint32Array(sz);
      st.outWetStamp = new Uint32Array(sz);
      st.outWetSd = new Float32Array(sz);
      st.outL1 = new Uint8Array(sz);
      st.outL2 = new Uint8Array(sz);
      st.outSd1 = new Float32Array(sz);
      st.outSd2 = new Float32Array(sz);
      st.outClaim1 = new Float32Array(sz);
      st.outClaim2 = new Float32Array(sz);
      st.outAlpha1 = new Uint8Array(sz);
      st.outAlpha2 = new Uint8Array(sz);
      st.outEn1 = new Uint8Array(sz);
      st.outEn2 = new Uint8Array(sz);
      st.laneStamp = new Uint32Array(sz);
      st.extraStamp = new Uint32Array(sz);
      st.laneDist2 = new Float32Array(sz);
      st.laneParam = new Float32Array(sz);
      st.laneSign = new Int8Array(sz);
      st.laneExtraSd = new Float32Array(sz);
      st.colMinY = new Int32Array(newW);
      st.colMaxY = new Int32Array(newW);
      st.tileMinY = new Int32Array(newW);
      st.tileMaxY = new Int32Array(newW);
    }
    return st;
  }

  function floorInkEnsureVerts(st, count) {
    if (count <= st.vertCap) return;
    var cap = ((count + 127) >> 7) << 7;
    st.vertCap = cap;
    st.vX = new Float32Array(cap);
    st.vY = new Float32Array(cap);
    st.vT = new Float32Array(cap);
    st.vZ = new Float32Array(cap);
    st.vEn = new Float32Array(cap);
    st.vWTop = new Float32Array(cap);
    st.vWBot = new Float32Array(cap);
    st.vProg = new Float32Array(cap);
    st.vAlpha = new Float32Array(cap);
    st.vState = new Uint8Array(cap);
    st.vOrb = new Uint8Array(cap);
  }

  function floorInkParseRgb(hex, fallback) {
    if (typeof hex === 'string' && hex.length >= 4 && hex.charAt(0) === '#') {
      var rgb = parseHexRgb(hex);
      if (rgb && rgb.length === 3 && !isNaN(rgb[0])) return rgb;
    }
    return fallback;
  }

  function floorInkSmax(a, b, k) {
    var diff = a - b;
    if (diff < 0) diff = -diff;
    if (diff >= k) return a > b ? a : b;
    var h = (k - diff) / k;
    return (a > b ? a : b) + h * h * k * 0.25;
  }

  function floorInkSoftCap(val, room) {
    if (room <= 2.5) return Math.min(val, room);
    var knee = room * 0.68;
    if (val <= knee) return val;
    var over = val - knee;
    var span = room - knee;
    return knee + span * (over / (over + span));
  }

  function floorInkEvalAsym(wx, laneIdx, narrowScale, zoomCalm, reduced) {
    var out = FLOOR_INK_ASYM_TMP;
    var seedBase = laneIdx * 37.3 + 5.1;
    var topAdd = 0;
    var botAdd = 0;

    var pCell = 119.0;
    var k0 = Math.floor(wx / pCell);
    var dk, k, h, h2, h3, xc, rSpan, u, skew, dome, amp;

    for (dk = -1; dk <= 1; dk++) {
      k = k0 + dk;
      h = seededUnit(k * 41.17 + seedBase);
      if (h > 0.74) continue;
      h2 = seededUnit(k * 83.41 + seedBase * 1.9 + 2.7);
      h3 = seededUnit(k * 127.13 + seedBase * 2.3 + 9.4);
      xc = (k + 0.16 + 0.68 * h2) * pCell;
      rSpan = lerp(22.0, 51.0, h3);
      u = (wx - xc) / rSpan;
      if (u > -1.0 && u < 1.0) {
        skew = h3 > 0.5 ? (u < 0 ? u * 1.18 : u * 0.86) : (u < 0 ? u * 0.86 : u * 1.18);
        if (skew > -1.0 && skew < 1.0) {
          dome = 1.0 - skew * skew;
          dome = dome * dome;
          amp = lerp(7.8, 16.8, h / 0.74) * narrowScale * zoomCalm * (reduced ? 0.78 : 1.0);
          if (seededUnit(k * 19.7 + seedBase + 17.3) < 0.5) {
            topAdd += dome * amp;
            botAdd -= dome * lerp(0.4, 2.2, h2) * narrowScale;
          } else {
            botAdd += dome * amp;
            topAdd -= dome * lerp(0.4, 2.2, h2) * narrowScale;
          }
        }
      }
    }

    var nCell = 132.0;
    var nk0 = Math.floor((wx + 92.0) / nCell);
    for (dk = -1; dk <= 1; dk++) {
      k = nk0 + dk;
      h = seededUnit(k * 59.3 + seedBase + 31.7);
      if (h > 0.54) continue;
      h2 = seededUnit(k * 97.1 + seedBase * 1.3 + 5.9);
      xc = (k + 0.2 + 0.6 * h2) * nCell - 92.0;
      rSpan = lerp(13.0, 33.0, seededUnit(k * 131.7 + seedBase));
      u = (wx - xc) / rSpan;
      if (u > -1.0 && u < 1.0) {
        dome = 1.0 - u * u;
        dome = dome * dome;
        amp = lerp(3.8, 6.8, h / 0.54) * narrowScale * zoomCalm;
        if (seededUnit(k * 23.1 + seedBase + 61.1) < 0.5) {
          topAdd -= dome * amp;
        } else {
          botAdd -= dome * amp;
        }
      }
    }

    var mCell = 84.0;
    var mk0 = Math.floor(wx / mCell);
    for (dk = -1; dk <= 1; dk++) {
      k = mk0 + dk;
      h = seededUnit(k * 31.9 + seedBase + 83.2);
      if (h < 0.48) {
        h2 = seededUnit(k * 67.3 + seedBase + 11.4);
        xc = (k + 0.18 + 0.64 * h2) * mCell;
        rSpan = lerp(14.0, 34.0, seededUnit(k * 107.1 + seedBase + 3.1));
        u = (wx - xc) / rSpan;
        if (u > -1.0 && u < 1.0) {
          dome = 1.0 - u * u;
          topAdd += dome * dome * lerp(1.6, 5.2, h / 0.48) * narrowScale * zoomCalm;
        }
      }
      h = seededUnit(k * 37.7 + seedBase + 149.8);
      if (h < 0.48) {
        h2 = seededUnit(k * 71.9 + seedBase + 41.2);
        xc = (k + 0.18 + 0.64 * h2) * mCell;
        rSpan = lerp(14.0, 34.0, seededUnit(k * 113.3 + seedBase + 7.7));
        u = (wx - xc) / rSpan;
        if (u > -1.0 && u < 1.0) {
          dome = 1.0 - u * u;
          botAdd += dome * dome * lerp(1.6, 5.2, h / 0.48) * narrowScale * zoomCalm;
        }
      }
    }

    var phase = laneIdx * 2.19 + 0.63;
    var drift = (Math.sin(wx * 0.0115 + phase) * 1.15 + Math.cos(wx * 0.0235 - phase * 1.4) * 0.72) * narrowScale;
    var asymBias = Math.sin(wx * 0.0082 - phase * 0.7) * 1.65 * narrowScale;

    out.topAdd = topAdd + drift + asymBias;
    out.botAdd = botAdd + drift * 0.8 - asymBias;
    return out;
  }

  function floorInkSampleGeom(tileGeom, laneIdx, t, out) {
    var times = tileGeom.times;
    var n = tileGeom.n;
    var ys = tileGeom.laneY[laneIdx];
    var zs = tileGeom.laneZ[laneIdx];
    var sts = tileGeom.laneState[laneIdx];
    var progs = tileGeom.laneProg[laneIdx];
    var orbs = tileGeom.laneOrbit[laneIdx];

    var y, z, prog, st, orb;
    if (t <= times[0]) {
      if (times[0] > 0.001 && n >= 2 && times[1] > times[0] + 1e-5) {
        var dt0 = clamp(t - times[0], -0.45, 0);
        var sp0 = times[1] - times[0];
        y = ys[0] + dt0 * ((ys[1] - ys[0]) / sp0);
        z = zs[0];
      } else {
        y = ys[0];
        z = zs[0];
      }
      st = sts[0];
      prog = progs[0];
      orb = orbs[0];
    } else if (t >= times[n - 1]) {
      var last = n - 1;
      if (n >= 2 && times[last] > times[last - 1] + 1e-5) {
        var dt1 = clamp(t - times[last], 0, 0.45);
        var sp1 = times[last] - times[last - 1];
        y = ys[last] + dt1 * ((ys[last] - ys[last - 1]) / sp1);
        z = zs[last];
      } else {
        y = ys[last];
        z = zs[last];
      }
      st = sts[last];
      prog = progs[last];
      orb = orbs[last];
    } else {
      var lo = 0;
      var hi = n - 2;
      while (lo < hi) {
        var mid = (lo + hi + 1) >> 1;
        if (times[mid] <= t) lo = mid;
        else hi = mid - 1;
      }
      var sp = times[lo + 1] - times[lo];
      var u = sp > 1e-6 ? clamp((t - times[lo]) / sp, 0, 1) : 0;
      y = ys[lo] + (ys[lo + 1] - ys[lo]) * u;
      z = zs[lo] + (zs[lo + 1] - zs[lo]) * u;
      prog = progs[lo] + (progs[lo + 1] - progs[lo]) * u;
      st = u < 0.5 ? sts[lo] : sts[lo + 1];
      orb = (orbs[lo] || orbs[lo + 1]) ? 1 : 0;
    }

    out.y = y;
    out.z = z;
    out.prog = prog;
    out.st = st;
    out.orb = orb;
    return out;
  }

  function floorInkStampCapsule(
    st, wx0, wy0, r0, wx1, wy1, r1, gx0, gy0, step, gridW, gridH, stride,
    laneOffX, laneOffY, noiseDet, filletK, extraGen, refParam, colMinY, colMaxY, warpAmt
  ) {
    var maxR = (r0 > r1 ? r0 : r1) + warpAmt + filletK * 0.55 + 2.0;
    var minX = (wx0 < wx1 ? wx0 : wx1) - maxR;
    var maxX = (wx0 > wx1 ? wx0 : wx1) + maxR;
    var minY = (wy0 < wy1 ? wy0 : wy1) - maxR;
    var maxY = (wy0 > wy1 ? wy0 : wy1) + maxR;

    var ix0 = Math.floor((minX - gx0) / step);
    var ix1 = Math.ceil((maxX - gx0) / step);
    var iy0 = Math.floor((minY - gy0) / step);
    var iy1 = Math.ceil((maxY - gy0) / step);

    if (ix1 < 0 || ix0 >= gridW || iy1 < 0 || iy0 >= gridH) return;
    if (ix0 < 0) ix0 = 0;
    if (ix1 >= gridW) ix1 = gridW - 1;
    if (iy0 < 0) iy0 = 0;
    if (iy1 >= gridH) iy1 = gridH - 1;

    var sx = wx1 - wx0;
    var sy = wy1 - wy0;
    var len2 = sx * sx + sy * sy;
    var invLen2 = len2 > 1e-5 ? 1.0 / len2 : 0.0;
    var dr = r1 - r0;

    var extraStamp = st.extraStamp;
    var laneExtraSd = st.laneExtraSd;
    var laneParam = st.laneParam;
    var laneDist2 = st.laneDist2;

    for (var ix = ix0; ix <= ix1; ix++) {
      var wx = gx0 + (ix + 0.5) * step;
      var dx = wx - wx0;
      var nx = wx * 0.36 + laneOffX;
      for (var iy = iy0; iy <= iy1; iy++) {
        var wy = gy0 + (iy + 0.5) * step;
        var dy = wy - wy0;
        var u = invLen2 > 0 ? (dx * sx + dy * sy) * invLen2 : 0;
        if (u < 0) u = 0;
        else if (u > 1) u = 1;
        var px = dx - u * sx;
        var py = dy - u * sy;
        var d = Math.sqrt(px * px + py * py);
        var r = r0 + dr * u;
        var w = warpAmt > 0 ? floorInkSample128(noiseDet, nx, wy * 0.36 + laneOffY) * warpAmt : 0;
        var sd = r - d + w;
        if (sd < -2.4 && !(filletK > 0 && extraStamp[iy * stride + ix] === extraGen)) continue;

        var p = iy * stride + ix;
        if (extraStamp[p] === extraGen) {
          laneExtraSd[p] = filletK > 0
            ? floorInkSmax(laneExtraSd[p], sd, filletK)
            : (sd > laneExtraSd[p] ? sd : laneExtraSd[p]);
        } else if (sd > -1.8) {
          extraStamp[p] = extraGen;
          laneExtraSd[p] = sd;
          laneParam[p] = refParam;
          laneDist2[p] = 484.0;
          if (iy < colMinY[ix]) colMinY[ix] = iy;
          if (iy > colMaxY[ix]) colMaxY[ix] = iy;
        }
      }
    }
  }

  function floorInkStampBlob(
    st, cx, cy, cosA, sinA, rx, ry, gx0, gy0, step, gridW, gridH, stride,
    laneOffX, laneOffY, noiseShape, noiseDet, filletK, extraGen, refParam, colMinY, colMaxY, isHole
  ) {
    var maxR = (rx > ry ? rx : ry) + (isHole ? 2.5 : filletK * 0.5 + 3.6);
    var ix0 = Math.floor((cx - maxR - gx0) / step);
    var ix1 = Math.ceil((cx + maxR - gx0) / step);
    var iy0 = Math.floor((cy - maxR - gy0) / step);
    var iy1 = Math.ceil((cy + maxR - gy0) / step);

    if (ix1 < 0 || ix0 >= gridW || iy1 < 0 || iy0 >= gridH) return;
    if (ix0 < 0) ix0 = 0;
    if (ix1 >= gridW) ix1 = gridW - 1;
    if (iy0 < 0) iy0 = 0;
    if (iy1 >= gridH) iy1 = gridH - 1;

    var invRx = 1.0 / Math.max(0.5, rx);
    var invRy = 1.0 / Math.max(0.5, ry);
    var avgR = 0.5 * (rx + ry);

    var extraStamp = st.extraStamp;
    var laneExtraSd = st.laneExtraSd;
    var laneParam = st.laneParam;
    var laneDist2 = st.laneDist2;

    for (var ix = ix0; ix <= ix1; ix++) {
      var wx = gx0 + (ix + 0.5) * step;
      var dx = wx - cx;
      var nsx = wx * 0.24 + laneOffX;
      var ndx = wx * 0.42 + laneOffX;
      for (var iy = iy0; iy <= iy1; iy++) {
        var p = iy * stride + ix;
        if (isHole && extraStamp[p] !== extraGen) continue;

        var wy = gy0 + (iy + 0.5) * step;
        var dy = wy - cy;
        var lx = (dx * cosA + dy * sinA) * invRx;
        var ly = (-dx * sinA + dy * cosA) * invRy;
        var ellDist = Math.sqrt(lx * lx + ly * ly);
        var warp = floorInkSample128(noiseShape, nsx, wy * 0.24 + laneOffY) * (isHole ? 0.85 : 2.1) +
          floorInkSample128(noiseDet, ndx, wy * 0.42 + laneOffY) * (isHole ? 0.65 : 1.05);

        if (isHole) {
          var holeSd = (ellDist - 1.0) * avgR + warp;
          if (holeSd < laneExtraSd[p]) {
            laneExtraSd[p] = holeSd;
          }
        } else {
          var sd = (1.0 - ellDist) * avgR + warp;
          if (sd < -2.4 && !(filletK > 0 && extraStamp[p] === extraGen)) continue;
          if (extraStamp[p] === extraGen) {
            laneExtraSd[p] = filletK > 0
              ? floorInkSmax(laneExtraSd[p], sd, filletK)
              : (sd > laneExtraSd[p] ? sd : laneExtraSd[p]);
          } else if (sd > -1.8) {
            extraStamp[p] = extraGen;
            laneExtraSd[p] = sd;
            laneParam[p] = refParam;
            laneDist2[p] = 484.0;
            if (iy < colMinY[ix]) colMinY[ix] = iy;
            if (iy > colMaxY[ix]) colMaxY[ix] = iy;
          }
        }
      }
    }
  }

  function renderGroundInkTile(
    ctx, data, layout, tileGeom, inkTheme, dark, focusId, reduced, helpers, sparksEnabled, mask
  ) {
    if (!ctx || !tileGeom || !tileGeom.xs || tileGeom.n < 2 || !inkTheme || !inkTheme.lanes) return;

    var n = tileGeom.n;
    var times = tileGeom.times;
    var xs = tileGeom.xs;
    var spanT = times[n - 1] - times[0];
    var spanX = xs[n - 1] - xs[0];
    if (spanT <= 1e-6 || spanX <= 1e-4) return;

    var pxPerSec = spanX / spanT;
    var stageTop = layout ? layout.stageTop : 0;
    var stageBottom = layout ? layout.stageBottom : 320;
    var isNarrow = Boolean(layout && layout.isNarrow);
    var narrowScale = lerp(0.72, 1, smoothstep(((layout?.plotW || 700) - 310) / 560));
    var allowSparks = sparksEnabled !== false;
    var isManualFocus = Boolean(focusId);

    var scaleX = 1.0;
    var scaleY = 1.0;
    var vpX0 = xs[0];
    var vpX1 = xs[n - 1];
    var vpY0 = Math.max(0, Math.floor(stageTop - 16));
    var vpY1 = Math.ceil(stageBottom + 16);
    var cCanvas = ctx.canvas;
    if (typeof ctx.getTransform === 'function' && cCanvas && cCanvas.width > 0 && cCanvas.height > 0) {
      var mat = ctx.getTransform();
      if (mat && mat.a > 0.01 && mat.d > 0.01) {
        scaleX = mat.a;
        scaleY = mat.d;
        vpX0 = -mat.e / scaleX;
        vpY0 = -mat.f / scaleY;
        vpX1 = vpX0 + cCanvas.width / scaleX;
        vpY1 = vpY0 + cCanvas.height / scaleY;
      }
    }

    var matchDur = (data && data.duration > 0) ? data.duration : times[n - 1];
    var geomX1 = xs[n - 1];
    var drawX0 = times[0] <= 0.001 ? Math.max(0, vpX0) : vpX0;
    var drawX1 = Math.min(vpX1, Math.max(geomX1, matchDur * pxPerSec));
    if (drawX1 <= drawX0 + 0.25) return;

    var drawY0 = Math.max(vpY0, Math.floor(stageTop - 18));
    var drawY1 = Math.min(vpY1, Math.ceil(stageBottom + 18));
    if (drawY1 <= drawY0 + 0.25) return;

    var step = scaleX > 1.15 ? 0.75 : 1.0;
    var gxIdx0 = Math.floor(drawX0 / step) - 2;
    var gxIdx1 = Math.ceil(drawX1 / step) + 2;
    var gyIdx0 = Math.floor(drawY0 / step) - 2;
    var gyIdx1 = Math.ceil(drawY1 / step) + 2;
    var gridW = gxIdx1 - gxIdx0;
    var gridH = gyIdx1 - gyIdx0;
    if (gridW < 4 || gridH < 4) return;

    var gx0 = gxIdx0 * step;
    var gy0 = gyIdx0 * step;
    var tables = floorInkInitTables();
    var st = floorInkEnsureScratch(gridW, gridH);
    if (!st) return;

    var stride = st.capW;
    st.frameGen += 1;
    if (st.frameGen > 2147483000) {
      st.outStamp.fill(0);
      st.outWetStamp.fill(0);
      st.frameGen = 1;
    }
    var frameGen = st.frameGen;

    var tileMinY = st.tileMinY;
    var tileMaxY = st.tileMaxY;
    var colMinY = st.colMinY;
    var colMaxY = st.colMaxY;
    var ix, iy;
    for (ix = 0; ix < gridW; ix++) {
      tileMinY[ix] = gridH;
      tileMaxY[ix] = -1;
    }

    var noiseShape = tables.noiseShape;
    var noiseDetail = tables.noiseDetail;
    var surfSx = tables.surfSx;
    var surfSy = tables.surfSy;
    var surfCluster = tables.surfCluster;

    var outStamp = st.outStamp;
    var outWetStamp = st.outWetStamp;
    var outWetSd = st.outWetSd;
    var outL1 = st.outL1;
    var outL2 = st.outL2;
    var outSd1 = st.outSd1;
    var outSd2 = st.outSd2;
    var outClaim1 = st.outClaim1;
    var outClaim2 = st.outClaim2;
    var outAlpha1 = st.outAlpha1;
    var outAlpha2 = st.outAlpha2;
    var outEn1 = st.outEn1;
    var outEn2 = st.outEn2;

    var laneStamp = st.laneStamp;
    var extraStamp = st.extraStamp;
    var laneDist2 = st.laneDist2;
    var laneParam = st.laneParam;
    var laneSign = st.laneSign;
    var laneExtraSd = st.laneExtraSd;

    var zoomCalm = smoothstep(clamp((pxPerSec - 14.0) / 42.0, 0, 1));
    var segStep = 3.5;
    var samplePadPx = 36.0;
    var polyXStart = Math.floor((gx0 - samplePadPx) / segStep) * segStep;
    var polyXEnd = Math.ceil((gx0 + gridW * step + samplePadPx) / segStep) * segStep;
    var maxPolyX = Math.max(geomX1, matchDur * pxPerSec);
    if (times[n - 1] >= matchDur - 0.002 && polyXEnd > maxPolyX + 2.0) {
      polyXEnd = maxPolyX;
    }
    var vertCount = Math.max(2, Math.floor((polyXEnd - polyXStart) / segStep) + 1);
    floorInkEnsureVerts(st, vertCount + 4);

    var vX = st.vX;
    var vY = st.vY;
    var vT = st.vT;
    var vZ = st.vZ;
    var vEn = st.vEn;
    var vWTop = st.vWTop;
    var vWBot = st.vWBot;
    var vProg = st.vProg;
    var vAlpha = st.vAlpha;
    var vState = st.vState;
    var vOrb = st.vOrb;

    var palMainR = new Float32Array(5);
    var palMainG = new Float32Array(5);
    var palMainB = new Float32Array(5);
    var palDeepR = new Float32Array(5);
    var palDeepG = new Float32Array(5);
    var palDeepB = new Float32Array(5);
    var palGlowR = new Float32Array(5);
    var palGlowG = new Float32Array(5);
    var palGlowB = new Float32Array(5);
    var palHiR = new Float32Array(5);
    var palHiG = new Float32Array(5);
    var palHiB = new Float32Array(5);
    var palDorMainR = new Float32Array(5);
    var palDorMainG = new Float32Array(5);
    var palDorMainB = new Float32Array(5);
    var palDorDeepR = new Float32Array(5);
    var palDorDeepG = new Float32Array(5);
    var palDorDeepB = new Float32Array(5);
    var palLum = new Float32Array(5);
    var laneDimmed = new Uint8Array(5);

    var fallbackMain = [136, 52, 255];
    var fallbackDeep = [61, 11, 184];
    var fallbackHi = [248, 244, 255];
    var l, k, p;

    for (l = 0; l < 5; l++) {
      var hlLane = !isManualFocus || l === 0 || (data && data.lanes && data.lanes[l] && data.lanes[l].id === focusId);
      var dimmed = isManualFocus && !hlLane;
      laneDimmed[l] = dimmed ? 1 : 0;

      var pAct = resolveInkLanePalette(inkTheme, l, 1.0, dimmed);
      var pDor = resolveInkLanePalette(inkTheme, l, 0.0, dimmed);
      var cMain = floorInkParseRgb(pAct.main, fallbackMain);
      var cDeep = floorInkParseRgb(pAct.deep, fallbackDeep);
      var cGlow = floorInkParseRgb(pAct.glow, cMain);
      var cHi = floorInkParseRgb(pAct.highlight, fallbackHi);
      var cDorM = floorInkParseRgb(pDor.main, cMain);
      var cDorD = floorInkParseRgb(pDor.deep, cDeep);

      palMainR[l] = cMain[0]; palMainG[l] = cMain[1]; palMainB[l] = cMain[2];
      palDeepR[l] = cDeep[0]; palDeepG[l] = cDeep[1]; palDeepB[l] = cDeep[2];
      palGlowR[l] = cGlow[0]; palGlowG[l] = cGlow[1]; palGlowB[l] = cGlow[2];
      palHiR[l] = cHi[0]; palHiG[l] = cHi[1]; palHiB[l] = cHi[2];
      palDorMainR[l] = cDorM[0]; palDorMainG[l] = cDorM[1]; palDorMainB[l] = cDorM[2];
      palDorDeepR[l] = cDorD[0]; palDorDeepG[l] = cDorD[1]; palDorDeepB[l] = cDorD[2];
      palLum[l] = (0.299 * cMain[0] + 0.587 * cMain[1] + 0.114 * cMain[2]) / 255.0;
    }

    var aaHalf = step * 0.85;
    var aaPad = aaHalf + 0.8;
    var stripSafeTop = stageTop - 13.5;
    var stripSafeBot = stageBottom + 13.5;
    var samp = FLOOR_INK_SAMPLE_TMP;

    for (l = 0; l < 5; l++) {
      if (!(mask & (1 << l))) continue;
      var isDim = laneDimmed[l] === 1;
      var laneOffX = l * 31.7 + 11.3;
      var laneOffY = l * 47.9 + 5.7;

      st.laneGen += 1;
      if (st.laneGen > 2147483000) {
        laneStamp.fill(0);
        st.laneGen = 1;
      }
      var laneGen = st.laneGen;

      st.extraGen += 1;
      if (st.extraGen > 2147483000) {
        extraStamp.fill(0);
        st.extraGen = 1;
      }
      var extraGen = st.extraGen;

      for (ix = 0; ix < gridW; ix++) {
        colMinY[ix] = gridH;
        colMaxY[ix] = -1;
      }

      var anyActive = false;
      for (k = 0; k < vertCount; k++) {
        var vx = polyXStart + k * segStep;
        if (k === vertCount - 1 && vx > polyXEnd) vx = polyXEnd;
        var vt = vx / pxPerSec;
        floorInkSampleGeom(tileGeom, l, vt, samp);

        var eng = isDim ? 0 : 1;
        if (eng > 0.08) anyActive = true;

        var baseHalf;
        if (isDim) {
          baseHalf = (l === 0 ? 2.6 : 1.75) * narrowScale;
        } else {
          var fullHalf = (l === 0 ? 8.2 : 7.3) * narrowScale;
          var dormHalf = 1.95 * narrowScale;
          baseHalf = lerp(dormHalf, fullHalf, eng);
        }

        if (!isDim && eng > 0.2) {
          if (samp.orb) baseHalf *= 1.06;
          if (samp.st === 2) baseHalf *= 1.11;
        }
        baseHalf *= (1.0 + samp.z * 0.13);

        var wTop = baseHalf;
        var wBot = baseHalf;

        if (!isDim && eng > 0.08) {
          var asym = floorInkEvalAsym(vx, l, narrowScale, zoomCalm, reduced);
          var minSide = lerp(1.6, 3.8 * narrowScale, eng);
          var rawTop = baseHalf + asym.topAdd * eng;
          var rawBot = baseHalf + asym.botAdd * eng;

          var roomTop = Math.max(3.5, samp.y - stripSafeTop);
          var roomBot = Math.max(3.5, stripSafeBot - samp.y);

          if (rawTop > roomTop * 0.72 && roomTop < 22.0) {
            var spilled = (rawTop - roomTop * 0.72) * 0.58;
            rawBot += spilled;
          } else if (rawBot > roomBot * 0.72 && roomBot < 22.0) {
            var spilledB = (rawBot - roomBot * 0.72) * 0.58;
            rawTop += spilledB;
          }

          wTop = Math.max(minSide, floorInkSoftCap(Math.max(minSide, rawTop), roomTop));
          wBot = Math.max(minSide, floorInkSoftCap(Math.max(minSide, rawBot), roomBot));
        } else {
          var quietWob = Math.sin(vx * 0.025 + l * 1.9) * 0.22;
          wTop = Math.max(1.1, baseHalf + quietWob);
          wBot = Math.max(1.1, baseHalf - quietWob * 0.7);
        }

        var alpha;
        if (isDim) {
          alpha = dark ? 0.24 : 0.26;
          if (samp.st === 4) alpha *= lerp(0.45, 0.85, samp.prog);
        } else {
          var actA = samp.st === 2 ? 1.0 : clamp(0.96 + samp.z * 0.04, 0.92, 1.0);
          var dormA = dark ? 0.45 : 0.49;
          alpha = l === 0 ? actA : lerp(dormA, actA, eng);
          if (samp.st === 4) alpha *= lerp(0.32, 0.80, samp.prog);
        }

        vX[k] = vx;
        vY[k] = samp.y;
        vT[k] = vt;
        vZ[k] = samp.z;
        vEn[k] = eng;
        vWTop[k] = wTop;
        vWBot[k] = wBot;
        vProg[k] = samp.prog;
        vAlpha[k] = alpha;
        vState[k] = samp.st;
        vOrb[k] = samp.orb;
      }

      var contourPad = anyActive ? 8.3 : 2.6;
      var lastSeg = vertCount - 2;

      for (k = 0; k <= lastSeg; k++) {
        var st0 = vState[k];
        var st1 = vState[k + 1];
        var cont0 = st0 !== 3 && st0 !== 4;
        var cont1 = st1 !== 3 && st1 !== 4;
        if (!cont0 && !cont1) continue;

        var x0 = vX[k];
        var y0 = vY[k];
        var x1 = vX[k + 1];
        var y1 = vY[k + 1];
        var sx = x1 - x0;
        var sy = y1 - y0;
        var len2 = sx * sx + sy * sy;
        if (len2 < 1e-5) continue;
        var invLen2 = 1.0 / len2;
        var segLen = Math.sqrt(len2);
        var invSegLen = 1.0 / segLen;

        var wtMax = vWTop[k] > vWTop[k + 1] ? vWTop[k] : vWTop[k + 1];
        var wbMax = vWBot[k] > vWBot[k + 1] ? vWBot[k] : vWBot[k + 1];
        var maxR = (wtMax > wbMax ? wtMax : wbMax) + contourPad;

        var prevCont = k > 0 && vState[k - 1] !== 3 && vState[k - 1] !== 4 && cont0;
        var nextCont = k < lastSeg && vState[k + 2] !== 3 && vState[k + 2] !== 4 && cont1;
        var slopeSeg = Math.abs(sy) / Math.max(0.5, Math.abs(sx));
        var slopeIn = prevCont ? Math.abs(y0 - vY[k - 1]) / Math.max(0.5, x0 - vX[k - 1]) : 99;
        var slopeOut = nextCont ? Math.abs(vY[k + 2] - y1) / Math.max(0.5, vX[k + 2] - x1) : 99;

        var reachL = prevCont ? Math.min(maxR, Math.max(slopeIn, slopeSeg) * maxR + 3.2) : maxR;
        var reachR = nextCont ? Math.min(maxR, Math.max(slopeOut, slopeSeg) * maxR + 3.2) : maxR;
        var padTop = wtMax + contourPad;
        var padBot = wbMax + contourPad;

        var segMinX = x0 - reachL;
        var segMaxX = x1 + reachR;
        var segMinY = (y0 < y1 ? y0 : y1) - padTop;
        var segMaxY = (y0 > y1 ? y0 : y1) + padBot;

        var bx0 = Math.floor((segMinX - gx0) / step);
        var bx1 = Math.ceil((segMaxX - gx0) / step);
        var by0 = Math.floor((segMinY - gy0) / step);
        var by1 = Math.ceil((segMaxY - gy0) / step);

        if (bx1 < 0 || bx0 >= gridW || by1 < 0 || by0 >= gridH) continue;
        if (bx0 < 0) bx0 = 0;
        if (bx1 >= gridW) bx1 = gridW - 1;
        if (by0 < 0) by0 = 0;
        if (by1 >= gridH) by1 = gridH - 1;

        var maxR2 = maxR * maxR;
        for (ix = bx0; ix <= bx1; ix++) {
          var wx = gx0 + (ix + 0.5) * step;
          var dx = wx - x0;
          for (iy = by0; iy <= by1; iy++) {
            var wy = gy0 + (iy + 0.5) * step;
            var dy = wy - y0;
            var u = (dx * sx + dy * sy) * invLen2;
            if (u < 0) u = 0;
            else if (u > 1) u = 1;
            var px = dx - u * sx;
            var py = dy - u * sy;
            var d2 = px * px + py * py;
            if (d2 > maxR2) continue;

            p = iy * stride + ix;
            if (laneStamp[p] !== laneGen || d2 < laneDist2[p]) {
              laneStamp[p] = laneGen;
              laneDist2[p] = d2;
              laneParam[p] = k + u;
              var cross = (py * sx - px * sy) * invSegLen;
              var denom = Math.sqrt(d2) + 0.65;
              var sb = clamp(cross / denom, -1, 1);
              laneSign[p] = (sb * 127) | 0;
              if (iy < colMinY[ix]) colMinY[ix] = iy;
              if (iy > colMaxY[ix]) colMaxY[ix] = iy;
            }
          }
        }
      }

      for (ix = 0; ix < gridW; ix++) {
        var yLo = colMinY[ix];
        var yHi = colMaxY[ix];
        if (yLo > yHi) continue;
        var wxCol = gx0 + (ix + 0.5) * step;
        var nsx = wxCol * 0.24 + laneOffX;
        var ndx = wxCol * 0.44 + laneOffX;

        for (iy = yLo; iy <= yHi; iy++) {
          p = iy * stride + ix;
          if (laneStamp[p] !== laneGen) continue;

          var par = laneParam[p];
          var ki = par | 0;
          if (ki >= vertCount - 1) ki = vertCount - 2;
          var kf = par - ki;

          var wt = vWTop[ki] + (vWTop[ki + 1] - vWTop[ki]) * kf;
          var wb = vWBot[ki] + (vWBot[ki + 1] - vWBot[ki]) * kf;
          var enVal = vEn[ki] + (vEn[ki + 1] - vEn[ki]) * kf;

          var s0 = vState[ki];
          var s1 = vState[ki + 1];
          if ((s0 === 3 || s0 === 4) && (s1 !== 3 && s1 !== 4)) {
            var pinchIn = smoothstep(kf);
            wt *= pinchIn;
            wb *= pinchIn;
          } else if ((s1 === 3 || s1 === 4) && (s0 !== 3 && s0 !== 4)) {
            var pinchOut = smoothstep(1.0 - kf);
            wt *= pinchOut;
            wb *= pinchOut;
          }

          var sideBlend = laneSign[p] * (1.0 / 127.0);
          var halfW = 0.5 * (wt + wb) + 0.5 * (wb - wt) * sideBlend;
          var dist = Math.sqrt(laneDist2[p]);
          var wyRow = gy0 + (iy + 0.5) * step;

          var nSh = floorInkSample128(noiseShape, nsx, wyRow * 0.24 + laneOffY);
          var nDt = floorInkSample128(noiseDetail, ndx, wyRow * 0.44 + laneOffY);
          var warpAmp = isDim ? 0.18 : lerp(0.24, 1.0, enVal) * narrowScale;
          var rawWarp = (nSh * 4.8 + nDt * 3.1) * warpAmp;
          if (rawWarp < 0 && dist < 4.2 && enVal > 0.3) {
            rawWarp *= smoothstep(clamp((dist - 1.2) / 3.0, 0, 1));
          }

          var sdMain = halfW - dist + rawWarp;
          extraStamp[p] = extraGen;
          laneExtraSd[p] = sdMain;
        }
      }

      if (!isDim && anyActive) {
        var featCell = 112.0;
        var fk0 = Math.floor((gx0 - 40.0) / featCell);
        var fk1 = Math.ceil((gx0 + gridW * step + 40.0) / featCell);
        var featProb = reduced ? 0.35 : 0.72;
        var fk;

        for (fk = fk0; fk <= fk1; fk++) {
          var fh = seededUnit(fk * 53.7 + l * 29.3 + 4.9);
          if (fh > featProb) continue;
          var fh2 = seededUnit(fk * 91.1 + l * 43.7 + 12.1);
          var fh3 = seededUnit(fk * 137.3 + l * 61.9 + 27.5);
          var fh4 = seededUnit(fk * 179.9 + l * 17.1 + 63.3);
          var fx = (fk + 0.15 + 0.70 * fh2) * featCell;
          if (fx < polyXStart + segStep || fx > polyXEnd - segStep) continue;

          var fIdx = clamp((fx - polyXStart) / segStep, 1, vertCount - 2);
          var fi0 = fIdx | 0;
          var ff = fIdx - fi0;
          if (vState[fi0] === 3 || vState[fi0] === 4 || vState[fi0 + 1] === 3 || vState[fi0 + 1] === 4) continue;

          var fEn = vEn[fi0] + (vEn[fi0 + 1] - vEn[fi0]) * ff;
          if (fEn < 0.45) continue;

          var fy = vY[fi0] + (vY[fi0 + 1] - vY[fi0]) * ff;
          var fWt = vWTop[fi0] + (vWTop[fi0 + 1] - vWTop[fi0]) * ff;
          var fWb = vWBot[fi0] + (vWBot[fi0 + 1] - vWBot[fi0]) * ff;

          var tdx = vX[Math.min(vertCount - 1, fi0 + 2)] - vX[Math.max(0, fi0 - 2)];
          var tdy = vY[Math.min(vertCount - 1, fi0 + 2)] - vY[Math.max(0, fi0 - 2)];
          var tLen = Math.hypot(tdx, tdy) || 1;
          var tx = tdx / tLen;
          var ty = tdy / tLen;
          var nxD = -ty;
          var nyD = tx;

          var rTop = fy - stripSafeTop;
          var rBot = stripSafeBot - fy;
          var fSide;
          if (rTop < 18.0 && rBot > 22.0) fSide = 1;
          else if (rBot < 18.0 && rTop > 22.0) fSide = -1;
          else fSide = (fWb > fWt + 2.0) ? 1 : (fWt > fWb + 2.0 ? -1 : (fh3 < 0.5 ? -1 : 1));

          var sideW = fSide > 0 ? fWb : fWt;
          var sideRoom = fSide > 0 ? rBot : rTop;
          if (sideRoom < 11.5) continue;

          var arch = fh / featProb;
          var fScale = narrowScale * zoomCalm * fEn;

          if (arch < 0.44) {
            var sweepDir = fh4 < 0.62 ? -1 : 1;
            var reach1 = Math.min(sideRoom - 3.5, (sideW * 0.65 + lerp(5.5, 9.5, fh3)) * fScale);
            var reach2 = Math.min(sideRoom - 2.2, reach1 + lerp(4.2, 8.0, fh2) * fScale);
            var ax0 = fx + nxD * (fSide * sideW * 0.42);
            var ay0 = fy + nyD * (fSide * sideW * 0.42);
            var along1 = sweepDir * lerp(7.0, 14.0, fh3) * fScale;
            var along2 = along1 + sweepDir * lerp(7.5, 13.5, fh4) * fScale;

            var ax1 = fx + tx * along1 + nxD * (fSide * reach1);
            var ay1 = clamp(fy + ty * along1 + nyD * (fSide * reach1), stripSafeTop + 2, stripSafeBot - 2);
            var ax2 = fx + tx * along2 + nxD * (fSide * reach2);
            var ay2 = clamp(fy + ty * along2 + nyD * (fSide * reach2), stripSafeTop + 2, stripSafeBot - 2);

            floorInkStampCapsule(
              st, ax0, ay0, lerp(3.4, 4.8, fh2) * fScale,
              ax1, ay1, lerp(2.0, 3.0, fh3) * fScale,
              gx0, gy0, step, gridW, gridH, stride,
              laneOffX, laneOffY, noiseDetail, 4.6 * fScale, extraGen, fIdx, colMinY, colMaxY, 0.75 * fScale
            );
            floorInkStampCapsule(
              st, ax1, ay1, lerp(2.0, 2.9, fh3) * fScale,
              ax2, ay2, lerp(1.0, 1.6, fh4) * fScale,
              gx0, gy0, step, gridW, gridH, stride,
              laneOffX, laneOffY, noiseDetail, 2.2 * fScale, extraGen, fIdx, colMinY, colMaxY, 0.55 * fScale
            );

            if (allowSparks && !reduced) {
              var ddx = ax2 - ax1;
              var ddy = ay2 - ay1;
              var dLen = Math.hypot(ddx, ddy) || 1;
              var ux = ddx / dLen;
              var uy = ddy / dLen;
              var gap = lerp(4.0, 7.2, fh2) * fScale;
              var bx = ax2 + ux * gap;
              var by = clamp(ay2 + uy * gap, stripSafeTop + 2, stripSafeBot - 2);
              var bLen = lerp(3.0, 5.8, fh3) * fScale;
              floorInkStampCapsule(
                st, bx, by, lerp(0.85, 1.35, fh4) * fScale,
                bx + ux * bLen, clamp(by + uy * bLen, stripSafeTop + 2, stripSafeBot - 2),
                lerp(1.55, 2.55, fh3) * fScale,
                gx0, gy0, step, gridW, gridH, stride,
                laneOffX, laneOffY, noiseDetail, 0, extraGen, fIdx, colMinY, colMaxY, 0.35 * fScale
              );
              if (fh4 > 0.45 && sideRoom > 19.0) {
                var bx2 = bx + ux * (bLen + lerp(3.2, 5.5, fh4) * fScale);
                var by2 = clamp(by + uy * (bLen + lerp(2.8, 4.8, fh4) * fScale), stripSafeTop + 2, stripSafeBot - 2);
                floorInkStampCapsule(
                  st, bx2, by2, lerp(1.0, 1.6, fh2) * fScale,
                  bx2 + ux * 1.4, by2 + uy * 1.4, lerp(0.95, 1.45, fh2) * fScale,
                  gx0, gy0, step, gridW, gridH, stride,
                  laneOffX, laneOffY, noiseDetail, 0, extraGen, fIdx, colMinY, colMaxY, 0.22 * fScale
                );
              }
            }
          } else if (arch < 0.78) {
            var poolOff = Math.min(sideRoom - 5.5, (sideW * 0.58 + lerp(3.5, 7.5, fh3)) * fScale);
            var pcx = fx + tx * (seededSigned(fk * 21.3 + l) * 6.0) + nxD * (fSide * poolOff);
            var pcy = clamp(fy + nyD * (fSide * poolOff), stripSafeTop + 4.5, stripSafeBot - 4.5);
            var ang = Math.atan2(ty, tx) + seededSigned(fk * 37.9 + l * 7.1) * 0.28;
            var rx = lerp(9.0, 16.0, fh2) * fScale;
            var ry = Math.min(sideRoom * 0.45, lerp(5.0, 8.4, fh4) * fScale);
            floorInkStampBlob(
              st, pcx, pcy, Math.cos(ang), Math.sin(ang), rx, ry,
              gx0, gy0, step, gridW, gridH, stride,
              laneOffX, laneOffY, noiseShape, noiseDetail, 5.2 * fScale, extraGen, fIdx, colMinY, colMaxY, false
            );

            if (allowSparks && !reduced && fh3 > 0.36 && sideRoom > 18.0) {
              var isx = pcx + tx * (fh4 > 0.5 ? rx + 4.8 : -rx - 4.8);
              var isy = clamp(pcy + nyD * (fSide * lerp(1.5, 4.2, fh2)), stripSafeTop + 2.5, stripSafeBot - 2.5);
              floorInkStampBlob(
                st, isx, isy, Math.cos(ang), Math.sin(ang),
                lerp(2.2, 3.8, fh4) * fScale, lerp(1.5, 2.5, fh2) * fScale,
                gx0, gy0, step, gridW, gridH, stride,
                laneOffX, laneOffY, noiseShape, noiseDetail, 0, extraGen, fIdx, colMinY, colMaxY, false
              );
            }
          } else {
            var fDir = fh4 < 0.5 ? -1 : 1;
            var filDist = Math.min(sideRoom - 3.0, (sideW * 0.72 + lerp(4.0, 7.5, fh2)) * fScale);
            var fx0 = fx + nxD * (fSide * sideW * 0.48);
            var fy0 = fy + nyD * (fSide * sideW * 0.48);
            var fx1 = fx + tx * (fDir * lerp(12.0, 20.0, fh3) * fScale) + nxD * (fSide * filDist);
            var fy1 = clamp(fy + ty * (fDir * lerp(12.0, 20.0, fh3) * fScale) + nyD * (fSide * filDist), stripSafeTop + 2.5, stripSafeBot - 2.5);
            var fx2 = fx1 + tx * (fDir * lerp(9.0, 15.0, fh2) * fScale) + nxD * (fSide * 1.8 * fScale);
            var fy2 = clamp(fy1 + ty * (fDir * lerp(9.0, 15.0, fh2) * fScale) + nyD * (fSide * 1.8 * fScale), stripSafeTop + 2, stripSafeBot - 2);

            floorInkStampCapsule(
              st, fx0, fy0, lerp(2.5, 3.4, fh3) * fScale,
              fx1, fy1, lerp(1.4, 2.1, fh2) * fScale,
              gx0, gy0, step, gridW, gridH, stride,
              laneOffX, laneOffY, noiseDetail, 3.8 * fScale, extraGen, fIdx, colMinY, colMaxY, 0.55 * fScale
            );
            floorInkStampCapsule(
              st, fx1, fy1, lerp(1.4, 2.0, fh2) * fScale,
              fx2, fy2, lerp(0.85, 1.3, fh4) * fScale,
              gx0, gy0, step, gridW, gridH, stride,
              laneOffX, laneOffY, noiseDetail, 1.6 * fScale, extraGen, fIdx, colMinY, colMaxY, 0.38 * fScale
            );
            if (allowSparks && !reduced) {
              var bbx = fx2 + tx * (fDir * lerp(4.2, 6.8, fh4) * fScale);
              var bby = clamp(fy2 + ty * (fDir * lerp(4.2, 6.8, fh4) * fScale), stripSafeTop + 2, stripSafeBot - 2);
              floorInkStampCapsule(
                st, bbx, bby, lerp(1.2, 1.9, fh3) * fScale,
                bbx + tx * (fDir * 2.6 * fScale), bby + ty * (fDir * 2.6 * fScale), lerp(0.75, 1.2, fh2) * fScale,
                gx0, gy0, step, gridW, gridH, stride,
                laneOffX, laneOffY, noiseDetail, 0, extraGen, fIdx, colMinY, colMaxY, 0.25 * fScale
              );
            }
          }
        }

        var holeCell = 330.0;
        var hk0 = Math.floor((gx0 - 24.0) / holeCell);
        var hk1 = Math.ceil((gx0 + gridW * step + 24.0) / holeCell);
        var hk;
        for (hk = hk0; hk <= hk1; hk++) {
          var hh = seededUnit(hk * 67.3 + l * 51.1 + 19.7);
          if (hh > 0.42) continue;
          var hh2 = seededUnit(hk * 109.7 + l * 33.3 + 7.1);
          var hx = (hk + 0.18 + 0.64 * hh2) * holeCell;
          if (hx < polyXStart + segStep || hx > polyXEnd - segStep) continue;

          var hIdx = clamp((hx - polyXStart) / segStep, 1, vertCount - 2);
          var hi0 = hIdx | 0;
          var hf = hIdx - hi0;
          if (vState[hi0] === 3 || vState[hi0] === 4 || vState[hi0 + 1] === 3 || vState[hi0 + 1] === 4) continue;
          var hEn = vEn[hi0] + (vEn[hi0 + 1] - vEn[hi0]) * hf;
          if (hEn < 0.72) continue;

          var hWt = vWTop[hi0] + (vWTop[hi0 + 1] - vWTop[hi0]) * hf;
          var hWb = vWBot[hi0] + (vWBot[hi0 + 1] - vWBot[hi0]) * hf;
          var hSide = hWb >= hWt ? 1 : -1;
          var wideW = hSide > 0 ? hWb : hWt;
          var otherW = hSide > 0 ? hWt : hWb;
          if (wideW < (isNarrow ? 10.8 : 13.0) || otherW < (isNarrow ? 4.8 : 6.0)) continue;

          var hy = vY[hi0] + (vY[hi0 + 1] - vY[hi0]) * hf;
          var htdx = vX[Math.min(vertCount - 1, hi0 + 2)] - vX[Math.max(0, hi0 - 2)];
          var htdy = vY[Math.min(vertCount - 1, hi0 + 2)] - vY[Math.max(0, hi0 - 2)];
          var htLen = Math.hypot(htdx, htdy) || 1;
          var hnxD = -htdy / htLen;
          var hnyD = htdx / htLen;

          var hOff = wideW * 0.46;
          var hcx = hx + hnxD * (hSide * hOff);
          var hcy = hy + hnyD * (hSide * hOff);
          var hAng = Math.atan2(htdy, htdx) + seededSigned(hk * 29.1 + l * 9.7) * 0.24;
          var hRx = lerp(3.4, 5.8, seededUnit(hk * 41.9 + l * 13.1)) * narrowScale;
          var hRy = Math.min(wideW * 0.20, lerp(1.7, 3.0, hh2) * narrowScale);

          floorInkStampBlob(
            st, hcx, hcy, Math.cos(hAng), Math.sin(hAng), hRx, hRy,
            gx0, gy0, step, gridW, gridH, stride,
            laneOffX, laneOffY, noiseShape, noiseDetail, 0, extraGen, hIdx, colMinY, colMaxY, true
          );
        }
      }

      var hasShatter = false;
      var hasRecover = false;
      for (k = 0; k < vertCount; k++) {
        if (vState[k] === 3) hasShatter = true;
        else if (vState[k] === 4) hasRecover = true;
      }

      if (hasShatter) {
        var shStep = Math.max(0.095, 10.0 / Math.max(10.0, pxPerSec));
        var tSh0 = polyXStart / pxPerSec;
        var tSh1 = polyXEnd / pxPerSec;
        var sb0 = Math.floor(tSh0 / shStep);
        var sb1 = Math.ceil(tSh1 / shStep);
        var sTmp = { y: 0, z: 0, en: 0, prog: 0, st: 0, orb: 0 };
        var sTmp2 = { y: 0, z: 0, en: 0, prog: 0, st: 0, orb: 0 };
        var sbi;

        for (sbi = sb0; sbi <= sb1; sbi++) {
          var bt = sbi * shStep;
          floorInkSampleGeom(tileGeom, l, bt, sTmp);
          if (sTmp.st !== 3 || sTmp.prog > 0.90) continue;

          var bx = bt * pxPerSec;
          if (bx < gx0 - 24 || bx > gx0 + gridW * step + 24) continue;
          floorInkSampleGeom(tileGeom, l, bt + 0.025, sTmp2);
          var sdx = 0.025 * pxPerSec;
          var sdy = sTmp2.y - sTmp.y;
          var sLen = Math.hypot(sdx, sdy) || 1;
          var sux = sdx / sLen;
          var suy = sdy / sLen;

          var bSeed = l * 97 + sbi * 13.7;
          var bProg = sTmp.prog;
          var fade = clamp(1.0 - bProg / 0.90, 0, 1);
          var bRad = lerp(0.95, 3.1, fade) * narrowScale * (isDim ? 0.55 : 1.0) * (0.75 + 0.5 * seededUnit(bSeed));
          var bLen = lerp(1.8, 7.2, fade) * narrowScale * (0.7 + 0.6 * seededUnit(bSeed + 3.1));
          var latJit = seededSigned(bSeed + 5.7) * lerp(1.5, 7.5, bProg) * narrowScale;
          var sRef = clamp((bx - polyXStart) / segStep, 0, vertCount - 1);

          var sx0 = bx - sux * bLen * 0.45 - suy * latJit;
          var sy0 = clamp(sTmp.y - suy * bLen * 0.45 + sux * latJit, stripSafeTop + 1.5, stripSafeBot - 1.5);
          var sx1 = sx0 + sux * bLen;
          var sy1 = clamp(sy0 + suy * bLen, stripSafeTop + 1.5, stripSafeBot - 1.5);

          floorInkStampCapsule(
            st, sx0, sy0, bRad * 0.45, sx1, sy1, bRad,
            gx0, gy0, step, gridW, gridH, stride,
            laneOffX, laneOffY, noiseDetail, 0, extraGen, sRef, colMinY, colMaxY, 0.35 * fade
          );

          if (allowSparks && !isDim && !reduced && (laneDimmed[l] ? 0 : 1) > 0.25 && seededUnit(bSeed + 11.3) < 0.65) {
            var dSign = sdy < -0.15 ? -1 : 1;
            var dOffY = dSign * (4.0 + seededUnit(bSeed + 17.1) * 11.0) * (0.28 + bProg * 0.90) * narrowScale;
            var dOffX = (seededUnit(bSeed + 23.3) - 0.32) * 7.5 * narrowScale;
            var dRad = lerp(0.75, 2.0, fade) * narrowScale;
            var dx0 = bx + dOffX;
            var dy0 = clamp(sTmp.y + dOffY, stripSafeTop + 1.5, stripSafeBot - 1.5);
            floorInkStampCapsule(
              st, dx0, dy0, dRad * 0.5,
              dx0 + sux * dRad * 2.2, clamp(dy0 + (suy + dSign * 0.4) * dRad * 2.2, stripSafeTop + 1.5, stripSafeBot - 1.5),
              dRad,
              gx0, gy0, step, gridW, gridH, stride,
              laneOffX, laneOffY, noiseDetail, 0, extraGen, sRef, colMinY, colMaxY, 0.22 * fade
            );
          }
        }
      }

      if (hasRecover) {
        var recPitch = 9.5;
        var rk0 = Math.floor((gx0 - 12.0) / recPitch);
        var rk1 = Math.ceil((gx0 + gridW * step + 12.0) / recPitch);
        var rki;
        for (rki = rk0; rki <= rk1; rki++) {
          var rx = rki * recPitch;
          if (rx < polyXStart || rx > polyXEnd) continue;
          var rIdx = clamp((rx - polyXStart) / segStep, 0, vertCount - 2);
          var ri0 = rIdx | 0;
          var rf = rIdx - ri0;
          if (vState[ri0] !== 4 && vState[ri0 + 1] !== 4) continue;

          var ry = vY[ri0] + (vY[ri0 + 1] - vY[ri0]) * rf;
          var rProg = vProg[ri0] + (vProg[ri0 + 1] - vProg[ri0]) * rf;
          var rdx = vX[Math.min(vertCount - 1, ri0 + 1)] - vX[Math.max(0, ri0 - 1)];
          var rdy = vY[Math.min(vertCount - 1, ri0 + 1)] - vY[Math.max(0, ri0 - 1)];
          var rLen = Math.hypot(rdx, rdy) || 1;
          var rux = rdx / rLen;
          var ruy = rdy / rLen;
          var daubR = (isDim ? 0.95 : lerp(1.15, 2.05, rProg)) * narrowScale;
          var daubHalf = 1.85;

          floorInkStampCapsule(
            st, rx - rux * daubHalf, ry - ruy * daubHalf, daubR,
            rx + rux * daubHalf, ry + ruy * daubHalf, daubR,
            gx0, gy0, step, gridW, gridH, stride,
            laneOffX, laneOffY, noiseDetail, 0, extraGen, rIdx, colMinY, colMaxY, 0.16
          );
        }
      }

      for (ix = 0; ix < gridW; ix++) {
        var cy0 = colMinY[ix];
        var cy1 = colMaxY[ix];
        if (cy0 > cy1) continue;
        if (cy0 < 0) cy0 = 0;
        if (cy1 >= gridH) cy1 = gridH - 1;

        var wxC = gx0 + (ix + 0.5) * step;
        var cnsx = wxC * 0.20 + laneOffX * 1.3;
        var cndx = wxC * 0.52 + laneOffX * 1.7;

        for (iy = cy0; iy <= cy1; iy++) {
          p = iy * stride + ix;
          if (extraStamp[p] !== extraGen) continue;
          var sd = laneExtraSd[p];
          if (sd <= -aaPad) continue;

          var parC = laneParam[p];
          var ci = parC | 0;
          if (ci < 0) ci = 0;
          else if (ci >= vertCount - 1) ci = vertCount - 2;
          var cf = parC - ci;

          var zVal = vZ[ci] + (vZ[ci + 1] - vZ[ci]) * cf;
          var enC = vEn[ci] + (vEn[ci + 1] - vEn[ci]) * cf;
          var aVal = vAlpha[ci] + (vAlpha[ci + 1] - vAlpha[ci]) * cf;
          var stC = cf < 0.5 ? vState[ci] : vState[ci + 1];
          var orbC = vOrb[ci] || vOrb[ci + 1];

          if (stC === 3) {
            var pSh = vProg[ci] + (vProg[ci + 1] - vProg[ci]) * cf;
            aVal *= clamp(lerp(0.95, 0.20, pSh), 0, 1);
          }

          var distC = laneStamp[p] === laneGen ? Math.sqrt(laneDist2[p]) : 22.0;
          var wyC = gy0 + (iy + 0.5) * step;

          var tier = isDim ? -3.0 : (l === 0 ? 0.08 : lerp(-1.85, 0.0, enC));
          var stBoost = (stC === 2 ? 0.14 : 0.0) + (orbC ? 0.06 : 0.0) + (stC === 4 ? -0.35 : 0.0);
          var basePri = tier + zVal * 0.72 + stBoost + (4 - l) * 0.012;

          var coreLock = (!isDim && stC !== 3 && stC !== 4)
            ? smoothstep(clamp((4.8 - distC) * 0.30, 0, 1)) * 0.62 * (l === 0 ? 1.0 : enC)
            : 0.0;
          var edgeBody = smoothstep(clamp(sd * 0.24, 0, 1)) * 0.36;

          var nB1 = floorInkSample128(noiseShape, cnsx, wyC * 0.20 + laneOffY * 1.3);
          var nB2 = floorInkSample128(noiseDetail, cndx, wyC * 0.52 + laneOffY * 1.7);
          var nBound = (nB1 * 0.25 + nB2 * 0.24) * (1.0 - coreLock * 1.45);
          var claim = basePri + coreLock + edgeBody + nBound;

          var aByte = (clamp(aVal, 0, 1) * 255 + 0.5) | 0;
          var enByte = (clamp(isDim ? 0 : (l === 0 ? 1 : enC), 0, 1) * 255 + 0.5) | 0;

          if (!isDim && (l === 0 || enC > 0.18) && stC !== 4) {
            if (outWetStamp[p] !== frameGen) {
              outWetStamp[p] = frameGen;
              outWetSd[p] = sd;
            } else {
              outWetSd[p] = floorInkSmax(outWetSd[p], sd, 2.4);
            }
          }

          if (outStamp[p] !== frameGen) {
            outStamp[p] = frameGen;
            outL1[p] = l;
            outSd1[p] = sd;
            outClaim1[p] = claim;
            outAlpha1[p] = aByte;
            outEn1[p] = enByte;
            outL2[p] = 255;
            outSd2[p] = -10.0;
            outClaim2[p] = -1e6;
            outAlpha2[p] = 0;
            outEn2[p] = 0;
            if (iy < tileMinY[ix]) tileMinY[ix] = iy;
            if (iy > tileMaxY[ix]) tileMaxY[ix] = iy;
          } else if (claim > outClaim1[p]) {
            var prevSd1 = outSd1[p];
            var prevCl1 = outClaim1[p];
            var curKey2 = outSd2[p] > 0 ? outClaim2[p] : outClaim2[p] - 5.0;
            var prevKey1 = prevSd1 > 0 ? prevCl1 : prevCl1 - 5.0;
            if (prevKey1 > curKey2 || outL2[p] === 255) {
              outL2[p] = outL1[p];
              outSd2[p] = prevSd1;
              outClaim2[p] = prevCl1;
              outAlpha2[p] = outAlpha1[p];
              outEn2[p] = outEn1[p];
            }
            outL1[p] = l;
            outSd1[p] = sd;
            outClaim1[p] = claim;
            outAlpha1[p] = aByte;
            outEn1[p] = enByte;
          } else {
            var newKey2 = sd > 0 ? claim : claim - 5.0;
            var oldKey2 = outSd2[p] > 0 ? outClaim2[p] : outClaim2[p] - 5.0;
            if (outL2[p] === 255 || newKey2 > oldKey2) {
              outL2[p] = l;
              outSd2[p] = sd;
              outClaim2[p] = claim;
              outAlpha2[p] = aByte;
              outEn2[p] = enByte;
            }
          }
        }
      }
    }

    // Shade the two strongest pigments as a shared surface across overlaps.
    var u32 = st.u32;
    u32.fill(0, 0, gridH * stride);
    var pxData = st.imgData.data;

    var invTwoStep = 0.5 / step;
    var invTwoAa = 0.5 / aaHalf;
    var inv255 = 1.0 / 255.0;

    var hx = -0.2301;
    var hy = -0.3101;
    var hz = 0.9224;
    var lx = -0.4220;
    var ly = -0.5690;
    var lz = 0.7060;

    var xEnd = gridW - 2;
    var yMaxInner = gridH - 2;

    for (ix = 1; ix <= xEnd; ix++) {
      var ty0 = tileMinY[ix];
      var ty1 = tileMaxY[ix];
      if (ty0 > ty1) continue;
      if (ty0 < 1) ty0 = 1;
      if (ty1 > yMaxInner) ty1 = yMaxInner;

      var wxS = gx0 + (ix + 0.5) * step;
      var suBase = wxS * 1.85;
      var bnx = wxS * 0.14;

      for (iy = ty0; iy <= ty1; iy++) {
        p = iy * stride + ix;
        if (outStamp[p] !== frameGen) continue;

        var sd1 = outSd1[p];
        var cov1 = smoothstep((sd1 + aaHalf) * invTwoAa);
        var effA1 = cov1 * outAlpha1[p] * inv255;

        var l2 = outL2[p];
        var effA2 = 0.0;
        var sd2 = -10.0;
        if (l2 !== 255) {
          sd2 = outSd2[p];
          if (sd2 > -aaHalf) {
            effA2 = smoothstep((sd2 + aaHalf) * invTwoAa) * outAlpha2[p] * inv255;
          }
        }

        if (effA1 <= 0.003 && effA2 <= 0.003) continue;

        var l1 = outL1[p];
        var en1 = outEn1[p] * inv255;
        var en2 = l2 !== 255 ? outEn2[p] * inv255 : 0.0;
        var delta = l2 !== 255 ? (outClaim1[p] - outClaim2[p]) : 10.0;

        var mix12 = (effA2 > 0.003) ? smoothstep(clamp(delta / 0.055, 0, 1)) : 1.0;
        var w1 = mix12 * effA1;
        var w2 = (1.0 - w1) * effA2;
        var outA = w1 + w2;
        if (outA <= 0.003) continue;

        var invOutA = 1.0 / outA;
        var frac1 = w1 * invOutA;
        var frac2 = w2 * invOutA;

        var r1 = palDorMainR[l1] + (palMainR[l1] - palDorMainR[l1]) * en1;
        var g1 = palDorMainG[l1] + (palMainG[l1] - palDorMainG[l1]) * en1;
        var b1 = palDorMainB[l1] + (palMainB[l1] - palDorMainB[l1]) * en1;
        var dr1 = palDorDeepR[l1] + (palDeepR[l1] - palDorDeepR[l1]) * en1;
        var dg1 = palDorDeepG[l1] + (palDeepG[l1] - palDorDeepG[l1]) * en1;
        var db1 = palDorDeepB[l1] + (palDeepB[l1] - palDorDeepB[l1]) * en1;

        var baseR = r1;
        var baseG = g1;
        var baseB = b1;
        var deepR = dr1;
        var deepG = dg1;
        var deepB = db1;
        var glowR = palGlowR[l1];
        var glowG = palGlowG[l1];
        var glowB = palGlowB[l1];
        var hiR = palHiR[l1];
        var hiG = palHiG[l1];
        var hiB = palHiB[l1];
        var lum = palLum[l1];
        var wetEn = en1;
        var domLane = l1;

        if (frac2 > 0.002) {
          var r2 = palDorMainR[l2] + (palMainR[l2] - palDorMainR[l2]) * en2;
          var g2 = palDorMainG[l2] + (palMainG[l2] - palDorMainG[l2]) * en2;
          var b2 = palDorMainB[l2] + (palMainB[l2] - palDorMainB[l2]) * en2;
          var dr2 = palDorDeepR[l2] + (palDeepR[l2] - palDorDeepR[l2]) * en2;
          var dg2 = palDorDeepG[l2] + (palDeepG[l2] - palDorDeepG[l2]) * en2;
          var db2 = palDorDeepB[l2] + (palDeepB[l2] - palDorDeepB[l2]) * en2;

          baseR = r1 * frac1 + r2 * frac2;
          baseG = g1 * frac1 + g2 * frac2;
          baseB = b1 * frac1 + b2 * frac2;
          deepR = dr1 * frac1 + dr2 * frac2;
          deepG = dg1 * frac1 + dg2 * frac2;
          deepB = db1 * frac1 + db2 * frac2;
          glowR = glowR * frac1 + palGlowR[l2] * frac2;
          glowG = glowG * frac1 + palGlowG[l2] * frac2;
          glowB = glowB * frac1 + palGlowB[l2] * frac2;
          hiR = hiR * frac1 + palHiR[l2] * frac2;
          hiG = hiG * frac1 + palHiG[l2] * frac2;
          hiB = hiB * frac1 + palHiB[l2] * frac2;
          lum = lum * frac1 + palLum[l2] * frac2;
          wetEn = en1 * frac1 + en2 * frac2;
          if (frac2 > frac1) domLane = l2;
        }

        var wetWeight = smoothstep(clamp((wetEn - 0.16) / 0.64, 0, 1));
        var outR = baseR;
        var outG = baseG;
        var outB = baseB;

        if (wetWeight > 0.01) {
          var wyS = gy0 + (iy + 0.5) * step;
          var su = suBase + domLane * 67.0;
          var sv = wyS * 2.3 + domLane * 43.0;

          var cl = floorInkSample256(surfCluster, su, sv);
          var wSx = floorInkSample256(surfSx, su, sv) * (reduced ? 0.65 : 1.0);
          var wSy = floorInkSample256(surfSy, su, sv) * (reduced ? 0.65 : 1.0);

          var rimSx = 0.0;
          var rimSy = 0.0;
          var rimPresence = 0.0;
          var wetSd = outWetStamp[p] === frameGen ? outWetSd[p] : -4.0;

          if (wetSd > -1.2 && wetSd < 3.4) {
            var sdL = outWetStamp[p - 1] === frameGen ? outWetSd[p - 1] : -4.0;
            var sdR = outWetStamp[p + 1] === frameGen ? outWetSd[p + 1] : -4.0;
            var sdU = outWetStamp[p - stride] === frameGen ? outWetSd[p - stride] : -4.0;
            var sdD = outWetStamp[p + stride] === frameGen ? outWetSd[p + stride] : -4.0;
            var gx = (sdR - sdL) * invTwoStep;
            var gy = (sdD - sdU) * invTwoStep;
            var gLen = Math.sqrt(gx * gx + gy * gy) + 1e-4;
            var uRim = clamp(wetSd / 3.4, 0, 1);
            rimPresence = 1.0 - uRim;
            var rimTilt = rimPresence * (1.0 - uRim * 0.35) * 0.80;
            rimSx = (gx / gLen) * rimTilt;
            rimSy = (gy / gLen) * rimTilt;
          }

          var sxTot = wSx + rimSx;
          var syTot = wSy + rimSy;
          var invN = 1.0 / Math.sqrt(sxTot * sxTot + syTot * syTot + 1.0);
          var ndotl = (-sxTot * lx - syTot * ly + lz) * invN;
          var ndoth = (-sxTot * hx - syTot * hy + hz) * invN;

          // Diffuse pigment varies across a pool even between the small white crests.
          var broadDip = clamp(0.26 - floorInkSample128(noiseShape, bnx + domLane * 19.0, wyS * 0.14 + domLane * 29.0) * 0.72, 0, 0.72);
          var shadeT = broadDip;
          if (ndotl < 0.68) {
            shadeT += clamp((0.68 - ndotl) * (dark ? 0.82 : 0.92), 0, 0.50);
          }

          if (l2 !== 255 && en1 > 0.35 && en2 > 0.35 && delta < 0.105 && sd1 > 0 && sd2 > 0) {
            var seam = 1.0 - smoothstep(delta / 0.105);
            shadeT += seam * 0.17;
          }

          if (shadeT > 0.001) {
            var stClamped = clamp(shadeT * wetWeight, 0, 0.74);
            outR = outR + (deepR - outR) * stClamped;
            outG = outG + (deepG - outG) * stClamped;
            outB = outB + (deepB - outB) * stClamped;
          } else if (ndotl > 0.77) {
            var liftT = clamp((ndotl - 0.77) * 0.38, 0, 0.13) * (1.0 - lum * 0.58) * wetWeight;
            outR = outR + (glowR - outR) * liftT;
            outG = outG + (glowG - outG) * liftT;
            outB = outB + (glowB - outB) * liftT;
          }

          if (ndoth > 0.942) {
            var sheenMask = clamp(cl * 1.15 + rimPresence * 0.52, 0, 1);
            if (sheenMask > 0.02) {
              var sheen = smoothstep(clamp((ndoth - 0.942) / 0.048, 0, 1)) * (0.21 - lum * 0.12) * sheenMask * wetWeight;
              if (sheen > 0.001) {
                outR = outR + (glowR - outR) * sheen;
                outG = outG + (glowG - outG) * sheen;
                outB = outB + (glowB - outB) * sheen;
              }
            }

            if (ndoth > 0.957) {
              var spec = smoothstep(clamp((ndoth - 0.957) / 0.039, 0, 1));
              spec = spec * spec;
              var hot = smoothstep(clamp((ndoth - 0.986) / 0.013, 0, 1));
              var rimAtten = rimPresence > 0.45 && cl < 0.15 ? 0.62 : 1.0;
              var specAmt = clamp((spec * (0.77 - lum * 0.20) + hot * 0.52) * rimAtten * wetWeight, 0, 0.92);
              if (specAmt > 0.001) {
                var targetR = hiR + (255.0 - hiR) * hot;
                var targetG = hiG + (255.0 - hiG) * hot;
                var targetB = hiB + (255.0 - hiB) * hot;
                outR = outR + (targetR - outR) * specAmt;
                outG = outG + (targetG - outG) * specAmt;
                outB = outB + (targetB - outB) * specAmt;
              }
            }
          }
        }

        var byteIdx = p << 2;
        pxData[byteIdx] = outR < 0 ? 0 : (outR > 255 ? 255 : (outR + 0.5) | 0);
        pxData[byteIdx + 1] = outG < 0 ? 0 : (outG > 255 ? 255 : (outG + 0.5) | 0);
        pxData[byteIdx + 2] = outB < 0 ? 0 : (outB > 255 ? 255 : (outB + 0.5) | 0);
        pxData[byteIdx + 3] = (clamp(outA, 0, 1) * 255 + 0.5) | 0;
      }
    }

    st.ctx.putImageData(st.imgData, 0, 0, 1, 1, gridW - 2, gridH - 2);

    ctx.save();
    ctx.imageSmoothingEnabled = true;
    if ('imageSmoothingQuality' in ctx) ctx.imageSmoothingQuality = 'high';
    ctx.globalAlpha = 1;
    ctx.globalCompositeOperation = 'source-over';
    ctx.drawImage(
      st.canvas,
      1, 1, gridW - 2, gridH - 2,
      (gxIdx0 + 1) * step, (gyIdx0 + 1) * step,
      (gridW - 2) * step, (gridH - 2) * step
    );
    ctx.restore();
  }

  return renderGroundInkTile;
};
