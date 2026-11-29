(function (global) {
  'use strict';

  var TWO_PI = Math.PI * 2;
  var HALF_PI = Math.PI * 0.5;

  // ---------------- Utilities ----------------

  function clamp(v, lo, hi) {
    return v < lo ? lo : v > hi ? hi : v;
  }

  function lerp(a, b, t) {
    return a + (b - a) * t;
  }

  function smoothstep(u) {
    var x = clamp(u, 0, 1);
    return x * x * (3 - 2 * x);
  }

  function seededUnit(seed) {
    var s = Math.sin(seed * 127.1 + 311.7) * 43758.5453123;
    return s - Math.floor(s);
  }

  function seededSigned(seed) {
    return seededUnit(seed) * 2 - 1;
  }

  var rgbaCache = Object.create(null);
  var hexRgbCache = Object.create(null);
  var mixHexCache = Object.create(null);

  function parseHexRgb(hex) {
    if (hexRgbCache[hex]) return hexRgbCache[hex];
    var clean = hex.charAt(0) === '#' ? hex.slice(1) : hex;
    if (clean.length === 3) {
      clean = clean[0] + clean[0] + clean[1] + clean[1] + clean[2] + clean[2];
    }
    var n = parseInt(clean, 16);
    var rgb = [(n >> 16) & 255, (n >> 8) & 255, n & 255];
    hexRgbCache[hex] = rgb;
    return rgb;
  }

  function hexToRgba(hex, alpha) {
    var a = clamp(alpha, 0, 1);
    var key = hex + '|' + Math.round(a * 1000);
    if (rgbaCache[key]) return rgbaCache[key];
    var rgb = parseHexRgb(hex);
    var out = 'rgba(' + rgb[0] + ',' + rgb[1] + ',' + rgb[2] + ',' + (Math.round(a * 1000) / 1000) + ')';
    rgbaCache[key] = out;
    return out;
  }

  function mixHex(hexA, hexB, t) {
    var u = clamp(t, 0, 1);
    if (u <= 0.001) return hexA;
    if (u >= 0.999) return hexB;
    var step = Math.round(u * 20);
    var key = hexA + '|' + hexB + '|' + step;
    if (mixHexCache[key]) return mixHexCache[key];
    var f = step / 20;
    var a = parseHexRgb(hexA);
    var b = parseHexRgb(hexB);
    var r = Math.round(lerp(a[0], b[0], f));
    var g = Math.round(lerp(a[1], b[1], f));
    var bl = Math.round(lerp(a[2], b[2], f));
    var out = '#' + ((1 << 24) + (r << 16) + (g << 8) + bl).toString(16).slice(1);
    mixHexCache[key] = out;
    return out;
  }

  function roundRectPath(ctx, x, y, w, h, r) {
    var rad = Math.min(r, w * 0.5, h * 0.5);
    ctx.beginPath();
    ctx.moveTo(x + rad, y);
    ctx.lineTo(x + w - rad, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + rad);
    ctx.lineTo(x + w, y + h - rad);
    ctx.quadraticCurveTo(x + w, y + h, x + w - rad, y + h);
    ctx.lineTo(x + rad, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - rad);
    ctx.lineTo(x, y + rad);
    ctx.quadraticCurveTo(x, y, x + rad, y);
    ctx.closePath();
  }

  // ---------------- Pigments and Surface Reflections ----------------

  var GAME_INK_LANES = {
    dark: [
      { main: '#802bf9', deep: '#3d0bb8', glow: '#a861ff', core: '#c594ff', highlight: '#f6eeff', shape: 'star' },
      { main: '#c3e638', deep: '#5e8a00', glow: '#defc44', core: '#ecff78', highlight: '#fbffeb', shape: 'circle' },
      { main: '#08c8ff', deep: '#0058bd', glow: '#3ce0ff', core: '#82f0ff', highlight: '#f0fdff', shape: 'diamond' },
      { main: '#ff6814', deep: '#b82c00', glow: '#ff8e3b', core: '#ffb770', highlight: '#fff7f0', shape: 'triangle' },
      { main: '#ff218c', deep: '#a80054', glow: '#ff59ad', core: '#ff94ca', highlight: '#fff2f8', shape: 'square' }
    ],
    light: [
      { main: '#721ae6', deep: '#38089e', glow: '#9647ff', core: '#b87dff', highlight: '#faf5ff', shape: 'star' },
      { main: '#729000', deep: '#4a7500', glow: '#ccf224', core: '#e4ff63', highlight: '#fcfff0', shape: 'circle' },
      { main: '#0088bc', deep: '#004ca8', glow: '#26ceff', core: '#73e8ff', highlight: '#f2feff', shape: 'diamond' },
      { main: '#e05801', deep: '#a62400', glow: '#ff7d26', core: '#ffab5c', highlight: '#fff8f2', shape: 'triangle' },
      { main: '#eb147b', deep: '#96004a', glow: '#ff459e', core: '#ff85c2', highlight: '#fff5fa', shape: 'square' }
    ]
  };

  var INK_THEME_OVERRIDES = {
    dark: {
      bgTop: '#0d1016',
      bgMid: '#12161f',
      bgBot: '#0b0e14',
      paperCutoutFill: '#12161f',
      markerFill: '#0e121a',
      border: 'rgba(182, 194, 214, 0.22)',
      focusRing: hexToRgba(GAME_INK_LANES.dark[0].main, 0.76),
      gridMajor: 'rgba(188, 199, 218, 0.095)',
      gridMinor: 'rgba(188, 199, 218, 0.042)',
      railIdle: 'rgba(184, 196, 216, 0.16)',
      railActive: 'rgba(238, 241, 248, 0.30)',
      railMuted: 'rgba(154, 166, 188, 0.07)',
      regMark: 'rgba(210, 219, 234, 0.24)',
      textPrimary: '#f2f4f8',
      textSecondary: '#a8b3c7',
      textMuted: '#6d788e',
      playheadLine: hexToRgba(GAME_INK_LANES.dark[0].highlight, 0.78),
      playheadGlow: hexToRgba(GAME_INK_LANES.dark[0].main, 0.14),
      playheadPillBg: 'rgba(16, 20, 28, 0.96)',
      playheadPillBorder: hexToRgba(GAME_INK_LANES.dark[0].highlight, 0.55),
      playheadJewel: GAME_INK_LANES.dark[0].highlight,
      tooltipBg: 'rgba(14, 18, 26, 0.96)',
      tooltipBorder: 'rgba(186, 198, 220, 0.26)',
      tooltipShadow: '0 10px 28px rgba(4, 6, 10, 0.62)',
      lanePillBg: 'rgba(18, 22, 31, 0.76)',
      lanePillHoverBg: 'rgba(28, 34, 48, 0.90)',
      lanePillActiveBg: 'rgba(30, 38, 54, 0.95)',
      lanePillBorder: 'rgba(186, 198, 220, 0.18)',
      shadowColor: 'rgba(4, 6, 10, 0.76)',
      wipeEnemy: GAME_INK_LANES.dark[0].main,
      wipeAlly: '#95a5c2',
      unknownStroke: '#aebad0',
      dormantMain: '#68748a',
      dormantCore: '#95a2b8',
      dormantGlow: '#4d586e',
      dormantDeep: '#2e3545',
      dormantHighlight: '#b0bccf',
      mutedMain: '#4f5a6e',
      mutedCore: '#6c788e',
      mutedGlow: '#3d4658',
      mutedDeep: '#252b38',
      mutedHighlight: '#7c889e',
      rushInk: '#d2dcf0',
      densityFill: 'rgba(176, 192, 220, 0.17)',
      densityStroke: 'rgba(212, 222, 240, 0.50)',
      clusterBand: 'rgba(180, 194, 218, 0.085)',
      clusterHotBand: hexToRgba(GAME_INK_LANES.dark[0].main, 0.12),
      lossAccent: '#ff5a4f',
      legendBg: 'rgba(16, 20, 28, 0.92)',
      legendBorder: 'rgba(186, 198, 220, 0.24)',
      lanes: GAME_INK_LANES.dark
    },
    light: {
      bgTop: '#f8f8f6',
      bgMid: '#f2f4f6',
      bgBot: '#e9edf1',
      paperCutoutFill: '#f2f4f6',
      markerFill: '#fafaf8',
      border: '#bfc8d6',
      focusRing: hexToRgba(GAME_INK_LANES.light[0].main, 0.76),
      gridMajor: 'rgba(42, 52, 68, 0.14)',
      gridMinor: 'rgba(42, 52, 68, 0.062)',
      railIdle: 'rgba(46, 56, 72, 0.19)',
      railActive: 'rgba(24, 30, 42, 0.34)',
      railMuted: 'rgba(104, 114, 130, 0.11)',
      regMark: 'rgba(34, 44, 60, 0.30)',
      textPrimary: '#19202b',
      textSecondary: '#4d596d',
      textMuted: '#788396',
      playheadLine: 'rgba(25, 32, 43, 0.78)',
      playheadGlow: 'rgba(46, 56, 72, 0.10)',
      playheadPillBg: 'rgba(250, 250, 248, 0.98)',
      playheadPillBorder: '#9aa6b8',
      playheadJewel: '#19202b',
      tooltipBg: 'rgba(250, 250, 248, 0.98)',
      tooltipBorder: '#bfc8d6',
      tooltipShadow: '0 8px 22px rgba(25, 32, 43, 0.14)',
      lanePillBg: 'rgba(250, 250, 248, 0.88)',
      lanePillHoverBg: '#e7ebf0',
      lanePillActiveBg: '#ffffff',
      lanePillBorder: 'rgba(176, 186, 202, 0.86)',
      shadowColor: 'rgba(20, 28, 40, 0.24)',
      wipeEnemy: GAME_INK_LANES.light[0].main,
      wipeAlly: '#4f5c70',
      unknownStroke: '#5d6b80',
      dormantMain: '#7b8799',
      dormantCore: '#cfd6e0',
      dormantGlow: '#939fb0',
      dormantDeep: '#586475',
      dormantHighlight: '#e8edf2',
      mutedMain: '#a1acb9',
      mutedCore: '#d3dae3',
      mutedGlow: '#b5bfcc',
      mutedDeep: '#7f8b9c',
      mutedHighlight: '#eef1f5',
      rushInk: '#3d4a5e',
      densityFill: 'rgba(44, 56, 74, 0.12)',
      densityStroke: 'rgba(44, 56, 74, 0.44)',
      clusterBand: 'rgba(44, 56, 74, 0.065)',
      clusterHotBand: hexToRgba(GAME_INK_LANES.light[0].main, 0.12),
      lossAccent: '#d42e22',
      legendBg: 'rgba(250, 250, 248, 0.94)',
      legendBorder: 'rgba(178, 188, 204, 0.90)',
      lanes: GAME_INK_LANES.light
    }
  };

  var resolvedThemeCache = { dark: null, light: null };

  function getTheme(dark, baseTheme) {
    var mode = dark === false ? 'light' : 'dark';
    if (resolvedThemeCache[mode]) return resolvedThemeCache[mode];
    var out = Object.assign({}, baseTheme || {}, INK_THEME_OVERRIDES[mode]);
    resolvedThemeCache[mode] = out;
    return out;
  }

  function resolveInkLanePalette(theme, laneIdx, energy, isManualDimmed) {
    var pal = theme.lanes[laneIdx];
    if (laneIdx === 0) return pal;
    if (isManualDimmed) {
      return {
        main: theme.mutedMain,
        core: theme.mutedCore,
        glow: theme.mutedGlow,
        deep: theme.mutedDeep,
        highlight: theme.mutedHighlight,
        shape: pal.shape
      };
    }
    if (energy >= 0.999) return pal;
    var hueMix = lerp(0.16, 1.0, energy);
    var hiMix = lerp(0.12, 1.0, energy);
    return {
      main: mixHex(theme.dormantMain, pal.main, hueMix),
      core: mixHex(theme.dormantCore, pal.core, hiMix),
      glow: mixHex(theme.dormantGlow, pal.glow, hueMix),
      deep: mixHex(theme.dormantDeep, pal.deep, hueMix),
      highlight: mixHex(theme.dormantHighlight, pal.highlight, hiMix),
      shape: pal.shape
    };
  }

  // ---------------- Cached Ground Texture ----------------

  var paperTileCache = Object.create(null);
  var paperTileKeys = [];
  var paperCacheHits = 0;
  var paperCacheMisses = 0;

  function getPaperTileCanvas(dark, dpr) {
    var cappedDpr = Math.min(2, Math.max(1, Math.round((dpr || 1) * 2) / 2));
    var key = (dark ? 'd' : 'l') + '|' + cappedDpr;
    if (paperTileCache[key]) {
      paperCacheHits += 1;
      return { canvas: paperTileCache[key], dpr: cappedDpr };
    }

    paperCacheMisses += 1;
    if (paperTileKeys.length >= 4) {
      var oldest = paperTileKeys.shift();
      if (paperTileCache[oldest]) {
        paperTileCache[oldest].width = 0;
        delete paperTileCache[oldest];
      }
    }

    var cssSize = 128;
    var phys = Math.round(cssSize * cappedDpr);
    var c = document.createElement('canvas');
    c.width = phys;
    c.height = phys;
    var pctx = c.getContext('2d');
    pctx.setTransform(cappedDpr, 0, 0, cappedDpr, 0, 0);

    // Low-contrast ground grain leaves the wet highlights on the pigment readable.
    var speckCount = 110;
    for (var si = 0; si < speckCount; si++) {
      var sx = seededUnit(si * 43.1 + 9.4) * cssSize;
      var sy = seededUnit(si * 29.3 + 15.7) * cssSize;
      var sr = 0.55 + seededUnit(si * 19.7 + 3.2) * 0.85;
      var lightTone = si % 2 === 0;
      pctx.fillStyle = dark
        ? (lightTone ? 'rgba(220, 228, 245, 0.036)' : 'rgba(2, 4, 8, 0.08)')
        : (lightTone ? 'rgba(255, 255, 255, 0.24)' : 'rgba(32, 44, 62, 0.050)');
      pctx.fillRect(sx, sy, sr, sr);
    }

    paperTileCache[key] = c;
    paperTileKeys.push(key);
    return { canvas: c, dpr: cappedDpr };
  }

  // ---------------- Layer 0: Ground and Time Grid ----------------

  function renderSubstrate(ctx, data, layout, inkTheme, dark, focusId, dpr) {
    var w = layout.width;
    var h = layout.height;

    // Neutral ground, shared with the chart theme.
    var bg = ctx.createLinearGradient(0, 0, 0, h);
    bg.addColorStop(0, inkTheme.bgTop);
    bg.addColorStop(0.55, inkTheme.bgMid);
    bg.addColorStop(1, inkTheme.bgBot);
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, w, h);

    // Cached ground grain.
    var tileInfo = getPaperTileCanvas(dark, dpr);
    var pat = ctx.createPattern(tileInfo.canvas, 'repeat');
    if (pat) {
      ctx.save();
      var inv = 1 / tileInfo.dpr;
      ctx.scale(inv, inv);
      ctx.fillStyle = pat;
      ctx.fillRect(0, 0, w * tileInfo.dpr, h * tileInfo.dpr);
      ctx.restore();
    }

    // Darken the far edges under the time grid.
    ctx.save();
    var edgeGrad = ctx.createLinearGradient(layout.plotLeft, 0, layout.plotRight, 0);
    edgeGrad.addColorStop(0, dark ? 'rgba(0, 0, 0, 0.14)' : 'rgba(32, 44, 62, 0.032)');
    edgeGrad.addColorStop(0.06, 'rgba(0, 0, 0, 0)');
    edgeGrad.addColorStop(0.94, 'rgba(0, 0, 0, 0)');
    edgeGrad.addColorStop(1, dark ? 'rgba(0, 0, 0, 0.14)' : 'rgba(32, 44, 62, 0.032)');
    ctx.fillStyle = edgeGrad;
    ctx.fillRect(layout.plotLeft, layout.topPad - 2, layout.plotW, layout.stageBottom - layout.topPad + 8);

    // Time-grid boundaries.
    var rulerY = Math.round(layout.topPad - 1.5) + 0.5;
    var bottomY = Math.round(layout.stageBottom + 4) + 0.5;

    ctx.strokeStyle = inkTheme.gridMajor;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(layout.plotLeft, rulerY);
    ctx.lineTo(layout.plotRight, rulerY);
    ctx.moveTo(layout.plotLeft, bottomY);
    ctx.lineTo(layout.plotRight, bottomY);
    ctx.stroke();

    // Screenprint crop/registration ticks at plot corners
    ctx.strokeStyle = inkTheme.regMark;
    ctx.lineWidth = 1;
    var mk = 6;
    var corners = [
      [layout.plotLeft, rulerY, 1, 1],
      [layout.plotRight, rulerY, -1, 1],
      [layout.plotLeft, bottomY, 1, -1],
      [layout.plotRight, bottomY, -1, -1]
    ];
    for (var ci = 0; ci < corners.length; ci++) {
      var cx = Math.round(corners[ci][0]) + 0.5;
      var cy = corners[ci][1];
      var sx = corners[ci][2];
      var sy = corners[ci][3];
      ctx.beginPath();
      ctx.moveTo(cx, cy + sy * mk);
      ctx.lineTo(cx, cy);
      ctx.lineTo(cx + sx * mk, cy);
      ctx.stroke();
    }

    ctx.restore();
  }

  // ---------------- Layer 0c: Screenprint Encounter Underprint & Rush Streaks ----------------

  function renderEncounterZones(ctx, data, layout, geom, inkTheme, dark, focusId, reduced) {
    if (reduced || !geom.visibleAuras || geom.visibleAuras.length === 0) return;
    ctx.save();
    ctx.beginPath();
    ctx.rect(layout.plotLeft, layout.stageTop - 8, layout.plotW, layout.stageH + 16);
    ctx.clip();

    for (var ai = 0; ai < geom.visibleAuras.length; ai++) {
      var au = geom.visibleAuras[ai];
      var auraActive = !focusId;
      if (focusId) {
        for (var ao = 0; ao < au.oppLanes.length; ao++) {
          if (data.lanes[au.oppLanes[ao]].id === focusId) {
            auraActive = true;
            break;
          }
        }
      }
      var primaryLane = au.oppLanes.length === 1 ? au.oppLanes[0] : 0;
      var colHex = !auraActive
        ? inkTheme.mutedMain
        : (!dark && primaryLane === 0 ? inkTheme.dormantMain : inkTheme.lanes[primaryLane].main);
      var fillAlpha = (dark ? 0.060 : 0.042) * (au.bodies >= 3 ? 1.24 : 1.0) * (auraActive ? 1 : 0.20);
      var borderAlpha = (dark ? 0.14 : 0.11) * (auraActive ? 1 : 0.22);

      // Graphic flat-screenprint irregular puddle silhouette (not a soft radial neon aura!)
      var pts = 18;
      var seedBase = (au.episodeId != null ? au.episodeId * 17 : Math.round(au.cy * 3.1)) + primaryLane * 29 + au.bodies * 11;
      ctx.beginPath();
      for (var p = 0; p <= pts; p++) {
        var ang = (p / pts) * TWO_PI;
        var wob = 0.86 + 0.16 * Math.sin(ang * 3 + seedBase * 0.7) + 0.09 * Math.cos(ang * 5 - seedBase * 1.1);
        var px = au.cx + Math.cos(ang) * au.rx * wob;
        var py = au.cy + Math.sin(ang) * au.ry * wob;
        if (p === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      }
      ctx.closePath();
      ctx.fillStyle = hexToRgba(colHex, fillAlpha);
      ctx.fill();

      // Subtle dashed screenprint registration outline around major clashes
      if (auraActive && au.bodies >= 2) {
        ctx.strokeStyle = hexToRgba(colHex, borderAlpha);
        ctx.lineWidth = 0.9;
        ctx.setLineDash([4, 5]);
        ctx.stroke();
        ctx.setLineDash([]);
      }
    }
    ctx.restore();
  }

  function renderRushSlipstream(ctx, layout, geom, state, inkTheme, dark) {
    if (state.reduced) return;
    var rush = clamp(state.rush || 0, 0, 1);
    if (rush <= 0.01) return;

    var r = smoothstep(rush);
    var pxPerSec = geom.pxPerSec;
    var count = layout.isNarrow ? 9 : 14;
    var trackSpan = layout.plotW + 150;

    ctx.save();
    ctx.beginPath();
    ctx.rect(layout.plotLeft, layout.stageTop - 2, layout.plotW, layout.stageH + 4);
    ctx.clip();

    for (var i = 0; i < count; i++) {
      var uY = seededUnit(i * 19.3 + 7.1);
      var y = layout.stageTop + 10 + uY * Math.max(20, layout.stageH - 20);
      var parallax = 1.38 + seededUnit(i * 11.7 + 3.3) * 0.56;
      var baseLen = (layout.isNarrow ? 18 : 28) + seededUnit(i * 31.1 + 5.9) * (layout.isNarrow ? 22 : 38);
      var len = baseLen * (0.48 + 0.85 * r);
      var offset = seededUnit(i * 47.9 + 1.7) * trackSpan;
      var travel = (state.time * pxPerSec * parallax + offset) % trackSpan;
      var xRight = layout.plotRight + 75 - travel;
      var xLeft = xRight - len;
      if (xRight < layout.plotLeft || xLeft > layout.plotRight) continue;

      var thick = (i % 3 === 0 ? 1.8 : 1.05) * (0.7 + 0.45 * r);
      var alpha = (dark ? 0.22 : 0.18) * r * (0.55 + 0.45 * seededUnit(i * 23.7 + 9.2));

      // Tapered ink-blade speed slash (pointed tail, crisp blunt head)
      ctx.fillStyle = hexToRgba(inkTheme.rushInk, alpha);
      ctx.beginPath();
      ctx.moveTo(xLeft, y);
      ctx.lineTo(xRight - len * 0.22, y - thick * 0.65);
      ctx.lineTo(xRight, y);
      ctx.lineTo(xRight - len * 0.22, y + thick * 0.65);
      ctx.closePath();
      ctx.fill();
    }
    ctx.restore();
  }

  // ---------------- World-Time Seeded Lenticular Ink Ribbon Geometry ----------------

  // Evaluates exact asymmetric upper/lower half-widths at world time `t`.
  // Purely a function of world time & lane state => zero seam discontinuity across tiles!

  function drawTeardrop(ctx, cx, cy, angle, len, radius) {
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(angle);
    ctx.beginPath();
    ctx.moveTo(len * 0.58, 0);
    ctx.bezierCurveTo(len * 0.58, radius * 0.95, -len * 0.15, radius * 0.92, -len * 0.72, 0);
    ctx.bezierCurveTo(-len * 0.15, -radius * 0.92, len * 0.58, -radius * 0.95, len * 0.58, 0);
    ctx.closePath();
    ctx.fill();
    ctx.restore();
  }

  // Future trajectories are a thin, dashed guide ahead of the live swimmer.
  function renderInkGuide(ctx, data, layout, geom, theme, dark, focusId, helpers, mask) {
    if (!geom || !geom.depthChunks || !geom.xs || geom.xs.length < 2) return;
    var n = geom.xs.length;
    var laneCount = geom.laneY ? geom.laneY.length : 0;
    var arcLen = new Array(laneCount);
    var dt = geom.times && geom.times.length === n ? (geom.times[n - 1] - geom.times[0]) : 0;
    var pxPerSec = dt > 1e-4 ? (geom.xs[n - 1] - geom.xs[0]) / dt : 0;
    var anchor = pxPerSec > 0 ? geom.times[0] * pxPerSec : geom.xs[0];
    for (var l = 0; l < laneCount; l++) {
      var lys = geom.laneY[l];
      var dists = new Float64Array(n);
      dists[0] = anchor;
      if (lys) {
        for (var k = 1; k < n; k++) {
          dists[k] = dists[k - 1] + Math.hypot(geom.xs[k] - geom.xs[k - 1], lys[k] - lys[k - 1]);
        }
      }
      arcLen[l] = dists;
    }

    var narrow = Boolean(layout.isNarrow);
    var normDash = narrow ? [8, 4] : [11, 5];
    var normPeriod = normDash[0] + normDash[1];
    var normMark = narrow ? [2.5, 9.5] : [3, 13];
    var normShift = narrow ? 4 : 6;
    var recDash = narrow ? [4, 5] : [5, 7];
    var recPeriod = recDash[0] + recDash[1];
    var recMark = narrow ? [1.5, 7.5] : [2, 10];
    var recShift = narrow ? 1.5 : 2;
    var shatDash = narrow ? [1.5, 4.5] : [2, 6];
    var shatPeriod = shatDash[0] + shatDash[1];
    var shatMark = narrow ? [1, 5] : [1, 7];
    var shatShift = narrow ? 3 : 4;

    function dashPhase(dist, period, shift) {
      return (((dist - shift) % period) + period) % period;
    }

    ctx.save();
    ctx.lineJoin = 'round';
    ctx.lineCap = 'butt';
    for (var c = 0; c < geom.depthChunks.length; c++) {
      var chunk = geom.depthChunks[c];
      var chunkStart = c > 0 && geom.depthChunks[c - 1].i1 < chunk.i0 ? geom.depthChunks[c - 1].i1 : chunk.i0;
      var chunkEnd = chunk.i1;
      if (chunkEnd <= chunkStart) continue;
      for (var rank = 0; rank < chunk.laneOrder.length; rank++) {
        var lane = chunk.laneOrder[rank];
        if (!(mask & (1 << lane))) continue;
        var ys = geom.laneY[lane];
        var distsLane = arcLen[lane];
        if (!ys || !distsLane) continue;
        var self = lane === 0;
        var dimmed = Boolean(focusId && !helpers.isLaneHighlighted(data, lane, focusId));
        var pal = resolveInkLanePalette(theme, lane, dimmed ? 0 : 1, dimmed);
        var accent = dark ? (pal.glow || pal.main) : (pal.deep || pal.main);
        var baseW = narrow ? (self ? 3.7 : 3.2) : (self ? 4.8 : 4.1);
        var laneW = dimmed ? baseW * 0.78 : baseW;
        var states = geom.laneState && geom.laneState[lane];
        var orbits = geom.laneOrbit && geom.laneOrbit[lane];
        var i = chunkStart;
        while (i < chunkEnd) {
          var s0 = states ? states[i] : 0;
          var mode = s0 === 3 ? 3 : (s0 === 4 ? 4 : 0);
          var j = i + 1;
          while (j < chunkEnd) {
            var sj = states ? states[j] : 0;
            var mj = sj === 3 ? 3 : (sj === 4 ? 4 : 0);
            if (mj !== mode) break;
            j++;
          }
          var mid = (i + j) >> 1;
          var orbitBoost = !dimmed && orbits && orbits[mid] ? 1.07 : 1;
          var startDist = distsLane[i];

          ctx.beginPath();
          ctx.moveTo(geom.xs[i], ys[i]);
          for (var p = i + 1; p <= j; p++) ctx.lineTo(geom.xs[p], ys[p]);

          if (mode === 3) {
            ctx.setLineDash(shatDash);
            ctx.lineDashOffset = dashPhase(startDist, shatPeriod, 0);
            ctx.lineWidth = laneW * 0.68;
            ctx.strokeStyle = hexToRgba(pal.main, dimmed ? 0.08 : (dark ? 0.44 : 0.46));
            ctx.stroke();
            ctx.setLineDash(shatMark);
            ctx.lineDashOffset = dashPhase(startDist, shatPeriod, shatShift);
            ctx.lineWidth = 0.9;
            ctx.strokeStyle = hexToRgba(accent, dimmed ? 0.05 : 0.34);
            ctx.stroke();
          } else if (mode === 4) {
            ctx.setLineDash([]);
            ctx.lineWidth = laneW * 0.74;
            ctx.strokeStyle = hexToRgba(pal.main, dimmed ? 0.03 : (dark ? 0.10 : 0.08));
            ctx.stroke();
            ctx.setLineDash(recDash);
            ctx.lineDashOffset = dashPhase(startDist, recPeriod, 0);
            ctx.lineWidth = laneW * 0.74;
            ctx.strokeStyle = hexToRgba(pal.main, dimmed ? 0.10 : (dark ? 0.44 : 0.46));
            ctx.stroke();
            ctx.setLineDash(recMark);
            ctx.lineDashOffset = dashPhase(startDist, recPeriod, recShift);
            ctx.lineWidth = 0.85;
            ctx.strokeStyle = hexToRgba(accent, dimmed ? 0.05 : 0.24);
            ctx.stroke();
          } else {
            var bedAlpha = dimmed ? (dark ? 0.05 : 0.04) : Math.min(0.26, (self ? (dark ? 0.21 : 0.18) : (dark ? 0.16 : 0.14)) * orbitBoost);
            var mainAlpha = dimmed ? (dark ? 0.15 : 0.16) : Math.min(0.76, (self ? (dark ? 0.72 : 0.74) : (dark ? 0.64 : 0.65)) * orbitBoost);
            var markAlpha = dimmed ? 0.06 : (self ? (dark ? 0.34 : 0.32) : (dark ? 0.24 : 0.26));
            ctx.setLineDash([]);
            ctx.lineWidth = laneW;
            ctx.strokeStyle = hexToRgba(pal.main, bedAlpha);
            ctx.stroke();
            ctx.setLineDash(normDash);
            ctx.lineDashOffset = dashPhase(startDist, normPeriod, 0);
            ctx.lineWidth = laneW;
            ctx.strokeStyle = hexToRgba(pal.main, mainAlpha);
            ctx.stroke();
            ctx.setLineDash(normMark);
            ctx.lineDashOffset = dashPhase(startDist, normPeriod, normShift);
            ctx.lineWidth = narrow ? 0.9 : 1.05;
            ctx.strokeStyle = hexToRgba(accent, markAlpha);
            ctx.stroke();
          }
          i = j;
        }
      }
    }
    ctx.restore();
  }

  // ---------------- Layer 3: Ink Wipeout Graphic Wash Bands ----------------

  function renderWipeBands(ctx, layout, visibleEvents, state, inkTheme, dark) {
    var focusId = state.focus;
    for (var i = 0; i < visibleEvents.length; i++) {
      var ve = visibleEvents[i];
      var ev = ve.event;
      if (!ev.isWipe) continue;
      var ex = ve.x;
      var isPast = state.time >= ev.at - 0.04;
      var isSel = state.selected === ev.index;
      var dt = state.time - ev.at;
      var pulse = (!state.reduced && dt >= -0.06 && dt <= 1.25)
        ? Math.exp(-Math.pow((dt - 0.08) / 0.42, 2))
        : 0;

      var col = ev.isWipeEnemy ? inkTheme.wipeEnemy : inkTheme.wipeAlly;
      var baseAlpha = (focusId ? 0.28 : 1.0) * (isPast ? 0.94 : 0.42);
      if (isSel) baseAlpha = 1.0;

      var bandW = (isSel || pulse > 0.1) ? 18 + pulse * 10 : 12;

      // Crisp screenprint vertical wash ribbon with graphic edges
      ctx.save();
      ctx.fillStyle = hexToRgba(col, (dark ? 0.11 : 0.085) * baseAlpha + pulse * 0.09);
      ctx.fillRect(ex - bandW, layout.stageTop - 2, bandW * 2, layout.stageH + 4);

      // Subtle diagonal screenprint hatch stripes inside wipe band
      ctx.strokeStyle = hexToRgba(col, (dark ? 0.20 : 0.16) * baseAlpha);
      ctx.lineWidth = 0.85;
      ctx.beginPath();
      for (var hy = layout.stageTop + 14; hy < layout.stageBottom; hy += 12) {
        ctx.moveTo(ex - bandW * 0.72, hy);
        ctx.lineTo(ex + bandW * 0.72, hy - 6);
      }
      ctx.stroke();

      // Bold center registration axis
      ctx.strokeStyle = hexToRgba(col, (isSel ? 0.86 : 0.50) * baseAlpha + pulse * 0.30);
      ctx.lineWidth = isSel ? 1.8 : 1.25;
      if (ev.isWipeAlly) ctx.setLineDash([5, 4]);
      ctx.beginPath();
      ctx.moveTo(ex, layout.stageTop + 13);
      ctx.lineTo(ex, layout.stageBottom + 2);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.restore();
    }
  }

  // Swimmers, surface wakes and splashes

  function gameWakeSampleAt(pts, targetT) {
    var n = pts.length;
    if (n < 2 || targetT < pts[0].t || targetT > pts[n - 1].t) return null;
    var lo = 0;
    var hi = n - 2;
    while (lo < hi) {
      var mid = (lo + hi) >> 1;
      if (pts[mid + 1].t < targetT) lo = mid + 1;
      else hi = mid;
    }
    var a = pts[lo];
    var b = pts[lo + 1];
    var f = clamp((targetT - a.t) / Math.max(1e-5, b.t - a.t), 0, 1);
    var p0 = pts[Math.max(0, lo - 1)];
    var p1 = pts[Math.min(n - 1, lo + 2)];
    var dx = p1.x - p0.x;
    var dy = p1.y - p0.y;
    var len = Math.hypot(dx, dy) || 1;
    var tx = dx / len;
    var ty = dy / len;
    return { x: lerp(a.x, b.x, f), y: lerp(a.y, b.y, f), tx: tx, ty: ty, nx: -ty, ny: tx };
  }

  function gameWakeDrawGlossArc(ctx, cx, cy, ang, len, thick, curve, fillStyle) {
    if (len < 0.8 || thick < 0.22) return;
    var ux = Math.cos(ang);
    var uy = Math.sin(ang);
    var nx = -uy;
    var ny = ux;
    var hl = len * 0.5;
    var sx = cx - ux * hl;
    var sy = cy - uy * hl;
    var ex = cx + ux * hl;
    var ey = cy + uy * hl;
    var mx = cx + nx * curve;
    var my = cy + ny * curve;
    ctx.fillStyle = fillStyle;
    ctx.beginPath();
    ctx.moveTo(sx, sy);
    ctx.quadraticCurveTo(mx + nx * thick, my + ny * thick, ex, ey);
    ctx.quadraticCurveTo(mx - nx * thick * 0.72, my - ny * thick * 0.72, sx, sy);
    ctx.closePath();
    ctx.fill();
  }

  function gameWakeDrawShatter(ctx, h, pal, activeWeight, dark) {
    var prog = h.prog;
    var sFade = clamp(1 - prog * 0.76, 0.16, 1);
    ctx.globalAlpha = (h.isManualDimmed ? 0.28 : activeWeight) * sFade;
    var rimR = 4.8 + prog * 5.2;
    ctx.lineCap = 'round';
    for (var a = 0; a < 3; a++) {
      var a0 = a * 2.15 + h.lane * 0.7 + prog * 0.25;
      var a1 = a0 + 1.05 - prog * 0.25;
      ctx.strokeStyle = hexToRgba(pal.deep, dark ? 0.64 : 0.56);
      ctx.lineWidth = 2.6 * (1 - prog * 0.35);
      ctx.beginPath();
      ctx.arc(h.x + 0.6, h.y + 0.9, rimR, a0, a1);
      ctx.stroke();
      ctx.strokeStyle = pal.main;
      ctx.lineWidth = 1.9 * (1 - prog * 0.35);
      ctx.beginPath();
      ctx.arc(h.x, h.y, rimR, a0, a1);
      ctx.stroke();
    }
    for (var sf = 0; sf < 6; sf++) {
      var seed = h.lane * 17.3 + sf * 9.7;
      var sAng = (sf / 6) * TWO_PI + seededSigned(seed) * 0.32;
      var sDist = 3.8 + prog * (9.5 + seededUnit(seed + 2.1) * 7.5);
      var sfx = h.x + Math.cos(sAng) * sDist * 0.92;
      var sfy = h.y + Math.sin(sAng) * sDist + prog * prog * 3.4;
      var dr = (2.3 + seededUnit(seed + 4.3) * 1.4) * (1 - prog * 0.42);
      ctx.beginPath();
      addInkGlobule(ctx, sfx + 0.6, sfy + 0.9, sAng, dr * 1.18, dr * 0.82, 0.18);
      ctx.fillStyle = hexToRgba(pal.deep, 0.54);
      ctx.fill();
      ctx.beginPath();
      addInkGlobule(ctx, sfx, sfy, sAng, dr * 1.15, dr * 0.80, 0.18);
      ctx.fillStyle = pal.main;
      ctx.fill();
      if (!h.isManualDimmed && sf % 2 === 0 && dr > 1.3) {
        ctx.fillStyle = hexToRgba(pal.highlight, 0.72);
        ctx.beginPath();
        ctx.arc(sfx - dr * 0.24, sfy - dr * 0.26, dr * 0.28, 0, TWO_PI);
        ctx.fill();
      }
    }
  }

  function drawInkSpecularTip(ctx, pal, scale, speed, dimmed, dark, reduced) {
    if (!pal) return;
    const s = Math.max(0.4, scale || 1);
    const rawSp = Math.max(0, Math.min(1, Number.isFinite(speed) ? speed : 0));
    const sp = reduced ? rawSp * 0.25 : rawSp;
    const main = pal.main, glow = pal.glow || main, deep = pal.deep || main, hi = pal.highlight || '#ffffff';
    const boost = 1 + sp * 0.28;
    const taperLen = (11.5 + sp * 7.5) * s;
    const haloR = (8.8 + sp * 4.4) * s;
    const TAU = Math.PI * 2;
    ctx.save();
    ctx.globalAlpha *= dimmed ? 0.42 : 1;

    const halo = ctx.createRadialGradient(0.4 * s, 0, 0.5 * s, 0.4 * s, 0, haloR);
    halo.addColorStop(0, hexToRgba(dark ? glow : deep, Math.min(0.85, dark ? 0.54 * boost : 0.36)));
    halo.addColorStop(0.48, hexToRgba(main, dark ? 0.26 : 0.2));
    halo.addColorStop(1, hexToRgba(main, 0));
    ctx.fillStyle = halo;
    ctx.beginPath();
    ctx.arc(0.4 * s, 0, haloR, 0, TAU);
    ctx.fill();

    const underLen = taperLen * 0.62;
    const underGrad = ctx.createLinearGradient(-underLen, 2.1 * s, 1.8 * s, 0.72 * s);
    underGrad.addColorStop(0, hexToRgba(dark ? glow : deep, 0));
    underGrad.addColorStop(0.56, hexToRgba(dark ? glow : deep, 0.44));
    underGrad.addColorStop(1, hexToRgba(dark ? hi : main, 0));
    ctx.fillStyle = underGrad;
    ctx.beginPath();
    ctx.moveTo(-underLen, 2.05 * s);
    ctx.quadraticCurveTo(-underLen * 0.34, 2.65 * s, 1.8 * s, 0.72 * s);
    ctx.quadraticCurveTo(-underLen * 0.32, 1.18 * s, -underLen, 2.05 * s);
    ctx.fill();

    const specGrad = ctx.createLinearGradient(-taperLen, -2.55 * s, 2.6 * s, -0.22 * s);
    specGrad.addColorStop(0, hexToRgba(hi, 0));
    specGrad.addColorStop(0.36, hexToRgba(hi, Math.min(0.95, (dark ? 0.48 : 0.42) * boost)));
    specGrad.addColorStop(0.78, hexToRgba(hi, Math.min(0.98, (dark ? 0.88 : 0.84) * boost)));
    specGrad.addColorStop(1, hexToRgba('#ffffff', Math.min(1, (dark ? 0.96 : 0.92) * boost)));
    ctx.fillStyle = specGrad;
    ctx.beginPath();
    ctx.moveTo(-taperLen, -2.55 * s);
    ctx.bezierCurveTo(-taperLen * 0.56, -3.35 * s, -2.1 * s, -2.85 * s, 2.6 * s, -0.22 * s);
    ctx.bezierCurveTo(-1.3 * s, -0.58 * s, -taperLen * 0.48, -1.95 * s, -taperLen, -2.55 * s);
    ctx.fill();

    ctx.save();
    ctx.translate(0.35 * s, -0.05 * s);
    ctx.scale(1.45 + sp * 0.35, 1);
    const coreR = (2.5 + sp * 0.55) * s;
    const coreGrad = ctx.createRadialGradient(0, 0, 0, 0, 0, coreR);
    coreGrad.addColorStop(0, hexToRgba('#ffffff', Math.min(1, (dark ? 0.96 : 0.92) * boost)));
    coreGrad.addColorStop(0.45, hexToRgba(hi, dark ? 0.84 : 0.78));
    coreGrad.addColorStop(0.8, hexToRgba(glow, dark ? 0.36 : 0.28));
    coreGrad.addColorStop(1, hexToRgba(main, 0));
    ctx.fillStyle = coreGrad;
    ctx.beginPath();
    ctx.arc(0, 0, coreR, 0, TAU);
    ctx.fill();
    ctx.restore();

    ctx.fillStyle = hexToRgba('#ffffff', Math.min(1, (dark ? 0.96 : 0.92) * (0.94 + sp * 0.1)));
    ctx.beginPath();
    ctx.ellipse(0.35 * s, -0.14 * s, (1.6 + sp * 0.75) * s, (1.1 + sp * 0.15) * s, -0.08, 0, TAU);
    ctx.fill();
    if (sp > 0.04) {
      const tipX = (3.0 + sp * 4.2) * s;
      const glint = ctx.createLinearGradient(-1.5 * s, 0, tipX, 0);
      glint.addColorStop(0, hexToRgba(hi, 0));
      glint.addColorStop(0.35, hexToRgba('#ffffff', Math.min(0.95, 0.56 + sp * 0.36)));
      glint.addColorStop(1, hexToRgba(glow, 0));
      ctx.strokeStyle = glint;
      ctx.lineWidth = (0.85 + sp * 0.4) * s;
      ctx.lineCap = 'round';
      ctx.beginPath();
      ctx.moveTo(-1.5 * s, 0);
      ctx.lineTo(tipX, 0);
      ctx.stroke();
    }
    ctx.restore();
  }

  function renderLiveSwimmers(ctx, data, layout, geom, state, inkTheme, dark, helpers) {
    var time = state.time;
    if (time < geom.start - 0.02) return;

    var headT = clamp(time, geom.start, geom.end);
    var headX = layout.plotLeft + ((headT - geom.start) / geom.span) * layout.plotW;
    var showHeads = time >= geom.start - 0.005 && time <= geom.end + 0.02;
    var isManualFocus = Boolean(state.focus);
    var rush = state.reduced ? 0 : clamp(state.rush || 0, 0, 1);
    var rushEase = smoothstep(rush);

    var baseWakeDur = state.reduced
      ? Math.min(geom.span * 0.04, 0.75)
      : clamp(geom.span * 0.095, 1.10, 12.0);
    var wakeDuration = state.reduced
      ? baseWakeDur
      : Math.min(geom.span * 0.34, baseWakeDur * (1 + rushEase * 1.15));
    var wakeStartT = Math.max(geom.start, time - wakeDuration);
    var waveDt = clamp(geom.span * 0.019, 0.24, 1.65);

    var heads = [];
    var dtSlope = clamp(geom.span * 0.006, 0.02, 0.09);
    for (var l = 0; l < 5; l++) {
      if (!state.laneWeights[l]) continue;
      var res = helpers.evalLiveHead(data, l, headT, geom.detailFactor);
      var prevT = Math.max(0, headT - dtSlope);
      var prevRes = helpers.evalLaneAtTime(data, l, prevT, geom.detailFactor);
      var hl = helpers.isLaneHighlighted(data, l, state.focus);
      var isManualDimmed = isManualFocus && !hl;
      var effEnergy = isManualDimmed ? 0 : 1;
      var yCur = layout.stageTop + res.yFrac * layout.stageH;
      var yPrev = layout.stageTop + prevRes.yFrac * layout.stageH;
      var dxPx = Math.max(2.0, (headT - prevT) * geom.pxPerSec);
      heads.push({
        lane: l, x: headX, y: yCur, z: res.z,
        angle: clamp(Math.atan2(yCur - yPrev, dxPx), -0.62, 0.62),
        state: res.state, prog: res.stateProgress, inOrbit: res.inOrbit,
        lostAtContact: Boolean(res.duel && res.duel.won === false && res.state === 'shatter'),
        hl: hl, isManualDimmed: isManualDimmed, energy: effEnergy
      });
    }

    heads.sort(function (a, b) {
      if (isManualFocus) {
        if (a.hl !== b.hl) return a.hl ? 1 : -1;
      } else {
        var aAct = a.lane === 0 || a.energy > 0.05;
        var bAct = b.lane === 0 || b.energy > 0.05;
        if (aAct !== bAct) return aAct ? 1 : -1;
      }
      if (Math.abs(a.z - b.z) > 0.01) return a.z - b.z;
      return b.lane - a.lane;
    });

    ctx.save();
    ctx.beginPath();
    ctx.rect(layout.plotLeft - 2, layout.stageTop - 18, layout.plotW + 22, layout.stageH + 36);
    ctx.clip();

    var wakeSpan = Math.max(0.01, headT - wakeStartT);
    var sampleCount = state.reduced ? 8 : clamp(Math.round(wakeSpan * geom.pxPerSec / 10), 12, 22);

    for (var hi = 0; hi < heads.length; hi++) {
      var h = heads[hi];
      if (h.lostAtContact) continue;
      ctx.globalAlpha = state.laneWeights[h.lane];
      var pal = resolveInkLanePalette(inkTheme, h.lane, h.energy, h.isManualDimmed);
      var palGlow = pal.glow || pal.highlight || pal.main;
      var isActivelyShattered = h.state === 'shatter' && h.prog > 0.10;
      var activeWeight = h.isManualDimmed ? 0.22 : (h.lane === 0 ? 1.0 : lerp(0.32, 1.0, h.energy));

      if (wakeStartT < headT - 0.01 && !isActivelyShattered) {
        var wakePts = [];
        for (var si = 0; si <= sampleCount; si++) {
          var tk = wakeStartT + wakeSpan * (si / sampleCount);
          var lr = helpers.evalLaneAtTime(data, h.lane, tk, geom.detailFactor);
          if (lr.state === 'shatter' && lr.stateProgress > 0.10) {
            wakePts.length = 0;
            continue;
          }
          wakePts.push({
            x: layout.plotLeft + ((tk - geom.start) / geom.span) * layout.plotW,
            y: layout.stageTop + lr.yFrac * layout.stageH,
            t: tk,
            u: clamp((tk - wakeStartT) / Math.max(0.01, headT - wakeStartT), 0, 1)
          });
        }

        if (wakePts.length >= 3) {
          var maxSpread = (h.lane === 0 ? 10.6 : 8.6) * (1 + h.z * 0.15) * lerp(0.45, 1.0, activeWeight);
          if (h.state === 'victory' && !h.isManualDimmed) maxSpread *= 1.18;
          if (h.state === 'recover') maxSpread *= lerp(0.45, 0.92, h.prog);

          var kMax = Math.floor((headT - 0.01) / waveDt);
          var maxWaves = state.reduced ? 3 : 6;
          var kMin = Math.max(Math.ceil(wakePts[0].t / waveDt), kMax - maxWaves + 1);
          var wakeAlpha = (h.isManualDimmed ? (dark ? 0.24 : 0.26) : (dark ? 0.84 : 0.78)) * activeWeight;

          ctx.save();
          // Recessed churning wake trough immediately behind advancing heap
          var troughStart = Math.max(0, wakePts.length - 7);
          if (wakePts.length - troughStart >= 3) {
            var trTop = [];
            var trBot = [];
            for (var tp = troughStart; tp < wakePts.length; tp++) {
              var wp = wakePts[tp];
              var prevP = wakePts[Math.max(troughStart, tp - 1)];
              var nextP = wakePts[Math.min(wakePts.length - 1, tp + 1)];
              var tdx = nextP.x - prevP.x;
              var tdy = nextP.y - prevP.y;
              var tlen = Math.hypot(tdx, tdy) || 1;
              var tnx = -tdy / tlen;
              var tny = tdx / tlen;
              var tu = (tp - troughStart) / Math.max(1, wakePts.length - 1 - troughStart);
              var tw = (1.6 + maxSpread * 0.36) * Math.sin(tu * Math.PI * 0.85);
              trTop.push({ x: wp.x + tnx * tw, y: wp.y + tny * tw + 0.6 });
              trBot.push({ x: wp.x - tnx * tw, y: wp.y - tny * tw + 0.6 });
            }
            ctx.beginPath();
            ctx.moveTo(trTop[0].x, trTop[0].y);
            for (var ti = 1; ti < trTop.length; ti++) ctx.lineTo(trTop[ti].x, trTop[ti].y);
            for (var tj = trBot.length - 1; tj >= 0; tj--) ctx.lineTo(trBot[tj].x, trBot[tj].y);
            ctx.closePath();
            ctx.fillStyle = hexToRgba(pal.deep, wakeAlpha * 0.42);
            ctx.fill();
          }

          // Overlapping time-anchored crescent/V liquid waves peeling off behind swimmer
          for (var k = kMin; k <= kMax; k++) {
            var wSeed = h.lane * 37.1 + k * 11.9;
            var wTime = k * waveDt + seededSigned(wSeed) * waveDt * 0.24;
            var smp = gameWakeSampleAt(wakePts, wTime);
            if (!smp) continue;
            var age = clamp((headT - wTime) / Math.max(0.05, wakeDuration), 0, 1);
            var fade = Math.pow(1 - age, 0.85) * smoothstep(clamp(age / 0.14, 0, 1));
            if (fade <= 0.04) continue;

            var asym = 1 + seededSigned(wSeed + 2.3) * 0.18;
            var wing = (3.4 + maxSpread * Math.pow(age, 0.66)) * (1 + rushEase * 0.14);
            var sweep = (3.2 + maxSpread * 0.48 * Math.pow(age, 0.72));
            var lipThick = (h.lane === 0 ? 2.85 : 2.25) * (1 - age * 0.56) * lerp(0.55, 1.0, activeWeight);
            var noseX = smp.x + smp.tx * (lipThick * 0.65);
            var noseY = smp.y + smp.ty * (lipThick * 0.65);
            var uWingX = smp.x - smp.tx * sweep * asym + smp.nx * wing * asym;
            var uWingY = smp.y - smp.ty * sweep * asym + smp.ny * wing * asym;
            var lWingX = smp.x - smp.tx * sweep / asym - smp.nx * wing / asym;
            var lWingY = smp.y - smp.ty * sweep / asym - smp.ny * wing / asym;
            var backX = smp.x - smp.tx * (lipThick * 1.15);
            var backY = smp.y - smp.ty * (lipThick * 1.15);

            // Shadowed trough lip behind crescent
            ctx.beginPath();
            ctx.moveTo(uWingX + 0.5, uWingY + 1.0);
            ctx.quadraticCurveTo(noseX + 0.5, noseY + 1.1, lWingX + 0.5, lWingY + 1.0);
            ctx.quadraticCurveTo(backX + 0.5, backY + 1.2, uWingX + 0.5, uWingY + 1.0);
            ctx.closePath();
            ctx.fillStyle = hexToRgba(pal.deep, wakeAlpha * fade * 0.58);
            ctx.fill();

            // Raised viscous liquid crest
            ctx.beginPath();
            ctx.moveTo(uWingX, uWingY);
            ctx.quadraticCurveTo(noseX, noseY, lWingX, lWingY);
            ctx.quadraticCurveTo(backX, backY, uWingX, uWingY);
            ctx.closePath();
            ctx.fillStyle = hexToRgba(mixHex(pal.main, palGlow, 0.22 * (1 - age)), wakeAlpha * fade * 0.94);
            ctx.fill();

            // Irregular short wet specular gleams perched on crest shoulders
            if (!h.isManualDimmed && fade > 0.18 && (h.lane === 0 || h.energy > 0.25 || rushEase > 0.14)) {
              var gSide = seededSigned(wSeed + 5.7) >= 0 ? 1 : -1;
              var gx = lerp(noseX, gSide > 0 ? uWingX : lWingX, 0.36 + seededUnit(wSeed + 7.1) * 0.22);
              var gy = lerp(noseY, gSide > 0 ? uWingY : lWingY, 0.36 + seededUnit(wSeed + 7.1) * 0.22);
              var gAng = Math.atan2((gSide > 0 ? uWingY : lWingY) - noseY, (gSide > 0 ? uWingX : lWingX) - noseX);
              gameWakeDrawGlossArc(
                ctx, gx, gy, gAng, wing * (0.44 + seededUnit(wSeed + 9.3) * 0.24),
                Math.max(0.45, lipThick * 0.34), -gSide * 0.55,
                hexToRgba(mixHex(pal.main, pal.highlight, 0.74), (dark ? 0.84 : 0.72) * fade * activeWeight)
              );
            }
          }
          ctx.restore();
        }
      }

      if (!showHeads) continue;

      ctx.save();
      var sizeMult = h.isManualDimmed ? 0.68 : (h.lane === 0 ? 1.0 : lerp(0.72, 1.0, h.energy));
      var finScale = (h.lane === 0 ? 1.16 : 1.0) * (1 + h.z * 0.15) * sizeMult * (layout.isNarrow ? 0.92 : 1.0);
      if (h.state === 'victory' && !h.isManualDimmed) finScale *= 1.14;
      if (h.state === 'recover') finScale *= lerp(0.56, 0.96, h.prog);

      if (isActivelyShattered) {
        gameWakeDrawShatter(ctx, h, pal, activeWeight, dark);
      } else {
        ctx.translate(h.x, h.y);
        ctx.rotate(h.angle);
        ctx.globalAlpha = state.laneWeights[h.lane] * (h.isManualDimmed ? (dark ? 0.36 : 0.40) : 1);

        var glintSpeed = h.state === 'victory' ? 1 : rushEase;
        drawInkSpecularTip(ctx, pal, finScale, glintSpeed, h.isManualDimmed, dark, state.reduced);
      }
      ctx.restore();
    }
    ctx.restore();
  }

  // ---------------- Layer 5: Event-Specific Grounded Ink Splashes, Forked Filaments & Wet Rings ----------------

  function drawOrganicInkRing(ctx, ex, ey, baseR, seed, strokeStyle, lineWidth, brokenArc) {
    var segs = 22;
    ctx.strokeStyle = strokeStyle;
    ctx.lineWidth = lineWidth;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';

    if (brokenArc) {
      // Two ruptured hand-printed ink arcs (for defeats)
      var arcs = [[0.22, Math.PI * 1.08], [Math.PI * 1.32, TWO_PI - 0.16]];
      for (var ai = 0; ai < arcs.length; ai++) {
        var a0 = arcs[ai][0];
        var a1 = arcs[ai][1];
        var subN = 10;
        ctx.beginPath();
        for (var j = 0; j <= subN; j++) {
          var ang = lerp(a0, a1, j / subN);
          var rr = baseR * (0.93 + 0.11 * Math.sin(ang * 3 + seed) + 0.05 * Math.cos(ang * 5 - seed * 1.4));
          var px = ex + Math.cos(ang) * rr;
          var py = ey + Math.sin(ang) * rr;
          if (j === 0) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        }
        ctx.stroke();
      }
      return;
    }

    ctx.beginPath();
    for (var i = 0; i <= segs; i++) {
      var a = (i / segs) * TWO_PI;
      var rad = baseR * (0.94 + 0.09 * Math.sin(a * 3 + seed) + 0.05 * Math.cos(a * 5 - seed * 1.3));
      var rx = ex + Math.cos(a) * rad;
      var ry = ey + Math.sin(a) * rad;
      if (i === 0) ctx.moveTo(rx, ry);
      else ctx.lineTo(rx, ry);
    }
    ctx.closePath();
    ctx.stroke();
  }

  function traceSmoothInkContour(ctx, pts) {
    var n = pts.length;
    if (n < 3) return;
    var last = pts[n - 1];
    var first = pts[0];
    ctx.moveTo((last.x + first.x) * 0.5, (last.y + first.y) * 0.5);
    for (var i = 0; i < n; i++) {
      var cur = pts[i];
      var nxt = pts[(i + 1) % n];
      ctx.quadraticCurveTo(cur.x, cur.y, (cur.x + nxt.x) * 0.5, (cur.y + nxt.y) * 0.5);
    }
    ctx.closePath();
  }

  function addInkBridge(ctx, ax, ay, wa, bx, by, wb, pinch, minX, maxX) {
    var dx = bx - ax;
    var dy = by - ay;
    var dist = Math.hypot(dx, dy);
    if (dist < 0.001) return;
    var ux = dx / dist;
    var uy = dy / dist;
    var nx = -uy;
    var ny = ux;
    var mx = lerp(ax, bx, 0.52);
    var my = lerp(ay, by, 0.52);
    var ctrlW = Math.max(0.45, Math.min(wa, wb) * pinch);

    var aTopX = clamp(ax - nx * wa, minX, maxX);
    var aTopY = ay - ny * wa;
    var bTopX = clamp(bx - nx * wb, minX, maxX);
    var bTopY = by - ny * wb;
    var bBotX = clamp(bx + nx * wb, minX, maxX);
    var bBotY = by + ny * wb;
    var aBotX = clamp(ax + nx * wa, minX, maxX);
    var aBotY = ay + ny * wa;
    var mTopX = clamp(mx - nx * ctrlW, minX, maxX);
    var mTopY = my - ny * ctrlW;
    var mBotX = clamp(mx + nx * ctrlW, minX, maxX);
    var mBotY = my + ny * ctrlW;

    ctx.moveTo(aTopX, aTopY);
    ctx.quadraticCurveTo(mTopX, mTopY, bTopX, bTopY);
    ctx.lineTo(bBotX, bBotY);
    ctx.quadraticCurveTo(mBotX, mBotY, aBotX, aBotY);
    ctx.closePath();
  }

  function addInkGlobule(ctx, cx, cy, ang, rx, ry, tailPull) {
    if (rx < 0.25 || ry < 0.25) return;
    var ux = Math.cos(ang);
    var uy = Math.sin(ang);
    var nx = -uy;
    var ny = ux;
    var shiftX = tailPull * rx * 0.16;
    var pts = [];
    var count = 12;
    for (var i = 0; i < count; i++) {
      var phi = (i / count) * TWO_PI;
      var c = Math.cos(phi);
      var s = Math.sin(phi);
      var lx = (c < 0 ? c * (1 + tailPull * 0.46) : c * (1 - tailPull * 0.06)) * rx + shiftX;
      var wMod = c < 0 ? (1 - tailPull * 0.52 * (-c)) : (1 + tailPull * 0.12 * c);
      var ly = s * ry * wMod;
      pts.push({
        x: cx + ux * lx + nx * ly,
        y: cy + uy * lx + ny * ly
      });
    }
    traceSmoothInkContour(ctx, pts);
  }

  function drawGroundedInkSheet(ctx, ex, ey, radius, seed, lobes, fillCol, deepCol, hiCol, alpha, halfMaskSign) {
    if (radius < 1.5 || alpha <= 0.01) return;
    var r = Math.min(radius, 42);
    var halfPi = Math.PI * 0.5;
    var maxReach = 43.6;
    var isHalf = halfMaskSign !== 0;
    var dirSign = halfMaskSign < 0 ? 1 : -1;
    var midAng = halfMaskSign < 0 ? 0 : Math.PI;

    var coreBasePts = [];
    if (!isHalf) {
      var coreSegs = 14;
      for (var ci = 0; ci < coreSegs; ci++) {
        var cAng = (ci / coreSegs) * TWO_PI;
        var wave = 0.74 + 0.13 * Math.sin(cAng * 2 + seed * 1.13) +
          0.09 * Math.cos(cAng * 3 - seed * 1.71) + 0.06 * Math.sin(cAng + seed * 2.27);
        var cr = Math.min(r * clamp(wave, 0.52, 0.94), maxReach * 0.78);
        coreBasePts.push({ x: Math.cos(cAng) * cr, y: Math.sin(cAng) * cr });
      }
    } else {
      var startAng = halfMaskSign < 0 ? -halfPi : halfPi;
      var endAng = halfMaskSign < 0 ? halfPi : Math.PI * 1.5;
      var hSegs = 8;
      for (var hi = 0; hi <= hSegs; hi++) {
        var hu = hi / hSegs;
        var hAng = lerp(startAng, endAng, hu);
        var hr = Math.min(r * clamp(0.64 + 0.22 * Math.sin(hu * Math.PI) + 0.11 * Math.sin(hu * Math.PI * 2 + seed * 1.3), 0.50, 0.94), maxReach * 0.78);
        var hx0 = hi === 0 || hi === hSegs ? -dirSign * r * 0.04 : Math.cos(hAng) * hr;
        coreBasePts.push({ x: hx0, y: Math.sin(hAng) * hr });
      }
      var pEnd = coreBasePts[coreBasePts.length - 1];
      var pStart = coreBasePts[0];
      coreBasePts.push({ x: -dirSign * r * (0.05 + seededUnit(seed + 0.7) * 0.06), y: lerp(pEnd.y, pStart.y, 0.34) });
      coreBasePts.push({ x: dirSign * r * (0.03 + seededUnit(seed + 1.9) * 0.05), y: lerp(pEnd.y, pStart.y, 0.66) });
    }

    var nLobes = isHalf ? clamp(Math.round((lobes || 6) * 0.45), 2, 3) : clamp(Math.round((lobes || 6) * 0.68), 3, 5);
    var heroIdx = Math.floor(seededUnit(seed + 2.7) * nLobes) % nLobes;
    var baseRot = seededUnit(seed + 4.3) * TWO_PI;
    var lobeList = [];
    for (var li = 0; li < nLobes; li++) {
      var isHero = li === heroIdx;
      var sBase = seed + 11.7 + li * 7.31;
      var lAng = !isHalf
        ? baseRot + li * (TWO_PI / nLobes) + seededSigned(sBase) * (TWO_PI / nLobes) * 0.28
        : clamp(midAng + ((nLobes === 1 ? 0.5 : (li + 0.5) / nLobes) - 0.5) * 2.02 + seededSigned(sBase) * 0.24, midAng - 1.02, midAng + 1.02);
      var bulbR = r * (isHero ? (0.31 + seededUnit(sBase + 1.9) * 0.10) : (0.21 + seededUnit(sBase + 1.9) * 0.12));
      var dist = r * (isHero ? (0.63 + seededUnit(sBase + 3.7) * 0.16) : (0.46 + seededUnit(sBase + 3.7) * 0.22));
      if (dist + bulbR > Math.min(r * 1.22, maxReach - 1.2)) {
        var trim = Math.min(r * 1.22, maxReach - 1.2) / (dist + bulbR);
        dist *= trim;
        bulbR *= Math.max(0.82, trim);
      }
      var lx = Math.cos(lAng) * dist;
      var ly = Math.sin(lAng) * dist;
      if (isHalf && lx * dirSign < bulbR * 0.88) {
        lAng = lerp(lAng, midAng, 0.46);
        lx = Math.cos(lAng) * dist;
        ly = Math.sin(lAng) * dist;
      }
      lobeList.push({
        ang: lAng, dist: dist, lx: lx, ly: ly,
        bx: lx - Math.cos(lAng) * bulbR * 0.12, by: ly - Math.sin(lAng) * bulbR * 0.12,
        bulbR: bulbR,
        rootX: isHalf ? dirSign * r * 0.20 : Math.cos(lAng) * r * 0.16,
        rootY: Math.sin(lAng) * r * 0.16,
        wa: bulbR * (1.06 + seededUnit(sBase + 5.1) * 0.20),
        wb: bulbR * 0.94,
        pinch: 0.24 + seededUnit(sBase + 6.4) * 0.14
      });
    }

    var dropList = [];
    if (r >= 5.2 && lobeList.length > 0) {
      var dropCount = isHalf ? (r >= 9.0 ? 2 : 1) : (r >= 13.0 ? 4 : 2);
      for (var di = 0; di < dropCount; di++) {
        var parent = lobeList[(heroIdx + di) % lobeList.length];
        var ds = seed + 41.3 + di * 13.17;
        var dAng = parent.ang + seededSigned(ds) * 0.24;
        if (isHalf) dAng = clamp(dAng, midAng - 1.08, midAng + 1.08);
        var dRad = clamp(r * (di === 0 ? 0.16 : (di === 1 ? 0.11 : 0.08)) * (0.85 + seededUnit(ds + 2.1) * 0.30), 1.1, 5.0);
        var stretch = di === 0 ? 1.18 : 1.08;
        var dDist = Math.min(parent.dist + parent.bulbR + clamp(r * (0.10 + di * 0.04 + seededUnit(ds + 4.3) * 0.08), 1.5, 4.8) + dRad, maxReach - dRad * stretch);
        dropList.push({
          x: Math.cos(dAng) * dDist, y: Math.sin(dAng) * dDist, ang: dAng,
          rx: dRad * stretch, ry: dRad / Math.sqrt(stretch), rBase: dRad, tail: di === 0 ? 0.16 : 0.06
        });
      }
    }

    function traceSheetUnion(ox, oy, pad, scale) {
      var minX = isHalf && halfMaskSign < 0 ? ex + ox - r * 0.06 : -1e9;
      var maxX = isHalf && halfMaskSign > 0 ? ex + ox + r * 0.06 : 1e9;
      ctx.beginPath();
      var scaledCore = [];
      for (var i = 0; i < coreBasePts.length; i++) {
        scaledCore.push({ x: ex + ox + coreBasePts[i].x * scale, y: ey + oy + coreBasePts[i].y * scale });
      }
      traceSmoothInkContour(ctx, scaledCore);
      for (var j = 0; j < lobeList.length; j++) {
        var lb = lobeList[j];
        addInkBridge(ctx, ex + ox + lb.rootX * scale, ey + oy + lb.rootY * scale, lb.wa * scale + pad * 0.7,
          ex + ox + lb.bx * scale, ey + oy + lb.by * scale, lb.wb * scale + pad * 0.7, lb.pinch, minX, maxX);
        var br = lb.bulbR * scale + pad;
        ctx.moveTo(ex + ox + lb.lx * scale + br, ey + oy + lb.ly * scale);
        ctx.arc(ex + ox + lb.lx * scale, ey + oy + lb.ly * scale, br, 0, TWO_PI, false);
      }
      for (var k = 0; k < dropList.length; k++) {
        var dp = dropList[k];
        addInkGlobule(ctx, ex + ox + dp.x * scale, ey + oy + dp.y * scale, dp.ang, dp.rx + pad * 0.85, dp.ry + pad * 0.85, dp.tail);
      }
    }

    ctx.save();
    ctx.fillStyle = hexToRgba(deepCol, alpha * 0.68);
    traceSheetUnion(clamp(r * 0.056, 0.9, 1.85), clamp(r * 0.082, 1.25, 2.4), clamp(r * 0.028, 0.38, 0.92), 1.02);
    ctx.fill();

    ctx.fillStyle = hexToRgba(fillCol, alpha);
    traceSheetUnion(0, 0, 0, 1.0);
    ctx.fill();

    if (r >= 6.5) {
      ctx.fillStyle = hexToRgba(mixHex(fillCol, deepCol, 0.34), alpha * 0.32);
      ctx.beginPath();
      ctx.arc(ex + (isHalf ? dirSign * r * 0.24 : r * 0.14), ey + r * 0.18, r * 0.42, 0, TWO_PI);
      ctx.fill();
    }

    if (hiCol && r >= 6.0 && alpha > 0.20) {
      var hiAng = halfMaskSign > 0 ? Math.PI * 1.18 : -0.82;
      var wetHi = mixHex(fillCol, hiCol, 0.68);
      gameWakeDrawGlossArc(
        ctx, ex + Math.cos(hiAng) * r * 0.44, ey + Math.sin(hiAng) * r * 0.44,
        hiAng + halfPi, r * 0.62, clamp(r * 0.11, 0.8, 2.4), -r * 0.12, hexToRgba(wetHi, alpha * 0.72)
      );
      if (r >= 10.5 && lobeList.length > 0) {
        var hero = lobeList[heroIdx];
        gameWakeDrawGlossArc(
          ctx, ex + hero.lx - hero.bulbR * 0.26, ey + hero.ly - hero.bulbR * 0.28,
          hero.ang + 0.9, hero.bulbR * 0.78, clamp(hero.bulbR * 0.19, 0.65, 1.7), -0.65, hexToRgba(hiCol, alpha * 0.64)
        );
      }
      for (var dk = 0; dk < Math.min(2, dropList.length); dk++) {
        var gd = dropList[dk];
        if (gd.rBase >= 1.45) {
          ctx.fillStyle = hexToRgba(hiCol, alpha * 0.66);
          ctx.beginPath();
          ctx.arc(ex + gd.x - gd.rBase * 0.26, ey + gd.y - gd.rBase * 0.28, clamp(gd.rBase * 0.28, 0.55, 1.35), 0, TWO_PI);
          ctx.fill();
        }
      }
    }
    ctx.restore();
  }

  function drawForkedFilamentAndDroplets(
    ctx, ex, ey, baseAng, maxLen, launchEase, settle, fadeAlpha, seed, colMain, colDeep, colHi, sparksLevel
  ) {
    if (fadeAlpha <= 0.01) return;
    var sClamp = clamp(settle, 0, 1);
    var lClamp = clamp(launchEase, 0, 1.25);
    var curLen = Math.min(maxLen * lClamp, 42.5);
    if (curLen < 2.2) return;

    var spk = clamp(sparksLevel || 0, 0, 3);
    var energy = 0.86 + spk * 0.13;
    var maxReach = 43.8;
    var dirX = Math.cos(baseAng);
    var dirY = Math.sin(baseAng);
    var perpX = -dirY;
    var perpY = dirX;
    var refLen = Math.max(curLen, 5.5);
    var whip = seededSigned(seed + 3.1) * (0.30 + seededUnit(seed + 5.7) * 0.24) * refLen * 0.52;
    var gravScale = sClamp * sClamp * (2.6 + curLen * 0.11);

    function evalArc(u, latOff) {
      var px = ex + dirX * refLen * u + perpX * whip * u * u;
      var py = ey + dirY * refLen * u + perpY * whip * u * u + gravScale * u * u;
      var vx = dirX * refLen + 2 * perpX * whip * u;
      var vy = dirY * refLen + 2 * perpY * whip * u + 2 * gravScale * u;
      var vLen = Math.hypot(vx, vy) || 1;
      var tx = vx / vLen;
      var ty = vy / vLen;
      return { x: px - ty * latOff, y: py + tx * latOff, tx: tx, ty: ty, nx: -ty, ny: tx, ang: Math.atan2(ty, tx) };
    }

    function clampPointReach(pt, padR) {
      var dx = pt.x - ex;
      var dy = pt.y - ey;
      var d = Math.hypot(dx, dy);
      var lim = maxReach - padR;
      if (d > lim && d > 0.001 && lim > 1) {
        pt.x = ex + dx * (lim / d);
        pt.y = ey + dy * (lim / d);
      }
    }

    var flight = smoothstep(clamp((sClamp - 0.04) / 0.90, 0, 1));
    var settleEase = smoothstep(clamp((sClamp - 0.42) / 0.58, 0, 1));
    var uTip = lerp(0.64, 0.50, smoothstep(clamp((sClamp - 0.08) / 0.84, 0, 1)));
    var rootW = Math.min(curLen * 0.34, clamp(curLen * 0.17, 1.35, 5.1) * energy * lerp(1.06, 0.94, sClamp));
    var pinchAmt = lerp(0.10, 0.18, Math.sin(sClamp * Math.PI)) + 0.04 * sClamp;
    var minNeckW = Math.min(1.2, rootW * 0.44);

    var spineN = 8;
    var spine = [];
    for (var si = 0; si <= spineN; si++) {
      var t = si / spineN;
      var st = evalArc(t * uTip, 0);
      var dNeck = t - 0.68;
      var dHead = t - 0.92;
      var w = Math.max(minNeckW, rootW * (lerp(1.0, 0.38, Math.pow(t, 0.78)) - pinchAmt * Math.exp(-(dNeck * dNeck) / 0.022) + 0.22 * Math.exp(-(dHead * dHead) / 0.018)));
      clampPointReach(st, w + 1.0);
      st.w = w;
      spine.push(st);
    }

    var flankSign = seededSigned(seed + 11.3) >= 0 ? 1 : -1;
    var forkBud = null;
    if (spk >= 2 && curLen >= 11.5) {
      var fNode = spine[Math.floor(spineN * 0.48)];
      var fLen = clamp(curLen * (0.20 + seededUnit(seed + 19.1) * 0.10), 2.8, 7.8);
      var fAng = fNode.ang + flankSign * (0.58 + seededUnit(seed + 21.3) * 0.26);
      var fTip = { x: fNode.x + Math.cos(fAng) * fLen, y: fNode.y + Math.sin(fAng) * fLen };
      var fBulb = Math.max(1.25, fNode.w * 0.62);
      clampPointReach(fTip, fBulb + 0.8);
      forkBud = { ax: fNode.x, ay: fNode.y, wa: fNode.w * 0.74, bx: fTip.x, by: fTip.y, wb: fBulb };
    }

    var impulseStretch = (1 - settleEase) * (0.30 + 0.50 * Math.sin(sClamp * Math.PI) + 0.22 * clamp(lClamp, 0, 1));
    var dropReveal = smoothstep(clamp((lClamp * 0.78 + sClamp * 0.42 - 0.12) / 0.34, 0, 1));
    var landSplat = lerp(0.94, 1.12, settleEase);
    var globules = [];
    if (dropReveal > 0.05) {
      var specs = [
        { rScale: 1.0, uAdd: lerp(0.08, 0.38 + seededUnit(seed + 13.9) * 0.15, flight), lat: flankSign * curLen * (0.04 + seededUnit(seed + 17.1) * 0.05) * flight, strK: 0.68, tailK: 0.26 },
        { rScale: 0.68 + seededUnit(seed + 23.7) * 0.14, uAdd: lerp(0.04, 0.17 + seededUnit(seed + 27.1) * 0.14, flight), lat: -flankSign * curLen * (0.13 + seededUnit(seed + 29.3) * 0.08) * (0.35 + 0.65 * flight), strK: 0.46, tailK: 0.18 }
      ];
      if (curLen >= 7.5 && dropReveal > 0.25 && (spk >= 1 || seededUnit(seed + 37.3) > 0.28)) {
        specs.push({ rScale: 0.38 + seededUnit(seed + 41.1) * 0.10, uAdd: specs[0].uAdd + lerp(0.05, 0.15 + seededUnit(seed + 43.9) * 0.09, flight), lat: -flankSign * curLen * 0.08 * flight, strK: 0.34, tailK: 0.12 });
      }
      var rLead = clamp(curLen * 0.15, 1.9, 4.7) * energy * dropReveal * landSplat;
      for (var gi = 0; gi < specs.length; gi++) {
        var sc = specs[gi];
        var gr = Math.max(1.05 * dropReveal, rLead * sc.rScale);
        var gp = evalArc(uTip + sc.uAdd, sc.lat);
        var str = impulseStretch * sc.strK + 0.05;
        var grx = gr * (1 + str * 0.70);
        clampPointReach(gp, grx + 0.8);
        globules.push({ x: gp.x, y: gp.y, ang: gp.ang, rx: grx, ry: gr / Math.sqrt(1 + str * 0.40), rBase: gr, tail: clamp(impulseStretch * sc.tailK, 0, 0.30) });
      }
    }

    function traceSplashUnion(ox, oy, pad) {
      ctx.beginPath();
      var tPts = [];
      for (var i = 0; i <= spineN; i++) {
        var sp = spine[i];
        tPts.push({ x: sp.x + ox - sp.nx * (sp.w + pad), y: sp.y + oy - sp.ny * (sp.w + pad) });
      }
      var endS = spine[spineN];
      var wE = endS.w + pad;
      tPts.push({ x: endS.x + ox + (endS.tx * 0.74 - endS.nx * 0.68) * wE, y: endS.y + oy + (endS.ty * 0.74 - endS.ny * 0.68) * wE });
      tPts.push({ x: endS.x + ox + endS.tx * wE * 1.08, y: endS.y + oy + endS.ty * wE * 1.08 });
      tPts.push({ x: endS.x + ox + (endS.tx * 0.74 + endS.nx * 0.68) * wE, y: endS.y + oy + (endS.ty * 0.74 + endS.ny * 0.68) * wE });
      for (var j = spineN; j >= 0; j--) {
        var spR = spine[j];
        tPts.push({ x: spR.x + ox + spR.nx * (spR.w + pad), y: spR.y + oy + spR.ny * (spR.w + pad) });
      }
      var begS = spine[0];
      var w0 = begS.w + pad;
      tPts.push({ x: begS.x + ox - begS.tx * w0 * 0.76, y: begS.y + oy - begS.ty * w0 * 0.76 });
      traceSmoothInkContour(ctx, tPts);

      if (forkBud) {
        addInkBridge(ctx, forkBud.ax + ox, forkBud.ay + oy, forkBud.wa + pad * 0.7, forkBud.bx + ox, forkBud.by + oy, forkBud.wb + pad * 0.7, 0.34, -1e9, 1e9);
        var fbr = forkBud.wb + pad;
        ctx.moveTo(forkBud.bx + ox + fbr, forkBud.by + oy);
        ctx.arc(forkBud.bx + ox, forkBud.by + oy, fbr, 0, TWO_PI, false);
      }
      for (var g = 0; g < globules.length; g++) {
        var gb = globules[g];
        addInkGlobule(ctx, gb.x + ox, gb.y + oy, gb.ang, gb.rx + pad * 0.85, gb.ry + pad * 0.85, gb.tail);
      }
    }

    ctx.save();
    ctx.fillStyle = hexToRgba(colDeep, fadeAlpha * 0.56);
    traceSplashUnion(1.0, 1.45, 0.52);
    ctx.fill();

    ctx.fillStyle = hexToRgba(colMain, fadeAlpha * 0.96);
    traceSplashUnion(0, 0, 0);
    ctx.fill();

    if (colHi && fadeAlpha > 0.26) {
      var wetHi = mixHex(colMain, colHi, 0.66);
      if (curLen >= 8.5) {
        var hNode = spine[spineN - 1];
        gameWakeDrawGlossArc(
          ctx, hNode.x - hNode.nx * hNode.w * 0.26 - 0.3, hNode.y - hNode.ny * hNode.w * 0.26 - 0.35,
          hNode.ang, Math.max(2.4, hNode.w * 1.55), Math.max(0.55, hNode.w * 0.30), -0.45, hexToRgba(wetHi, fadeAlpha * 0.68)
        );
      }
      for (var hg = 0; hg < Math.min(2, globules.length); hg++) {
        var lg = globules[hg];
        if (lg.rBase >= 1.55 && (hg === 0 || spk >= 2)) {
          ctx.fillStyle = hexToRgba(colHi, fadeAlpha * (hg === 0 ? 0.72 : 0.56));
          ctx.beginPath();
          ctx.arc(lg.x - lg.rBase * 0.26, lg.y - lg.rBase * 0.28, clamp(lg.rBase * 0.29, 0.55, 1.35), 0, TWO_PI);
          ctx.fill();
        }
      }
    }
    ctx.restore();
  }

  function renderImpactSplashesAndMarkers(ctx, data, layout, geom, state, inkTheme, dark, hoveredIndex, helpers) {
    var time = state.time;
    var selected = state.selected;
    var focusId = state.focus;
    var visuals = state.visuals || { rings: 2, sparks: 2 };
    var ringsLevel = visuals.rings != null ? visuals.rings : 2;
    var sparksLevel = visuals.sparks != null ? visuals.sparks : 2;

    ctx.save();
    ctx.beginPath();
    ctx.rect(layout.plotLeft - 6, layout.topPad - 4, layout.plotW + 14, layout.height - layout.topPad + 6);
    ctx.clip();

    // 1. Graphic ink chord linking simultaneous same-second kills
    var prevSim = null;
    for (var si = 0; si < geom.visibleEvents.length; si++) {
      var sve = geom.visibleEvents[si];
      if (sve.event.coCount >= 2 && !sve.event.isWipe) {
        if (prevSim && Math.abs(prevSim.event.at - sve.event.at) <= 0.18) {
          var activeSim = time >= sve.event.at - 0.05;
          var simHL = helpers.isEventHighlighted(prevSim.event, focusId) || helpers.isEventHighlighted(sve.event, focusId);
          ctx.save();
          ctx.strokeStyle = hexToRgba(simHL ? inkTheme.lanes[0].deep : inkTheme.mutedDeep, (activeSim ? 0.56 : 0.22) * (simHL ? 1 : 0.25));
          ctx.lineWidth = activeSim ? 3.2 : 1.8;
          ctx.beginPath();
          ctx.moveTo(prevSim.x, prevSim.y);
          ctx.lineTo(sve.x, sve.y);
          ctx.stroke();
          ctx.strokeStyle = hexToRgba(simHL ? inkTheme.lanes[0].highlight : inkTheme.mutedCore, (activeSim ? 0.84 : 0.32) * (simHL ? 1 : 0.25));
          ctx.lineWidth = activeSim ? 1.4 : 0.9;
          ctx.beginPath();
          ctx.moveTo(prevSim.x, prevSim.y);
          ctx.lineTo(sve.x, sve.y);
          ctx.stroke();
          ctx.restore();
        }
        prevSim = sve;
      } else {
        prevSim = null;
      }
    }

    // 2. PASS A: Event-specific grounded ink sheets, forked filaments, droplets & expanding wet rings (UNDER markers)
    var animatedBudget = 12;
    var selfPal = inkTheme.lanes[0];

    for (var ai = 0; ai < geom.visibleEvents.length; ai++) {
      var ave = geom.visibleEvents[ai];
      var aev = ave.event;
      var aex = ave.x;
      var aey = ave.y;
      var aSel = selected === aev.index;
      var aHL = helpers.isEventHighlighted(aev, focusId);
      var aMuted = Boolean(focusId && !aHL);
      var aPast = time >= aev.at - 0.04;
      var dt = time - aev.at;

      if (!aHL && !aSel) continue;
      if (ringsLevel === 0 && sparksLevel === 0) continue;

      var oppPal = aev.oppLane >= 1 ? inkTheme.lanes[aev.oppLane] : null;
      var domPal = aev.isWipe
        ? { main: aev.isWipeEnemy ? inkTheme.wipeEnemy : inkTheme.wipeAlly, deep: inkTheme.dormantDeep, highlight: selfPal.highlight }
        : (aev.isKill && !aev.isTrade
          ? selfPal
          : (oppPal || { main: inkTheme.unknownStroke, deep: inkTheme.dormantDeep, highlight: inkTheme.dormantHighlight }));
      var secPal = aev.isTrade || aev.isKill ? (oppPal || selfPal) : selfPal;

      var isLiveBurst = !state.reduced && dt >= -0.05 && dt <= 1.55;
      var allowAnimated = isLiveBurst && animatedBudget > 0;
      if (allowAnimated) animatedBudget--;

      // --- Grounded Ink Sheets + Forked Filaments + Droplets (controlled by sparksLevel) ---
      if (sparksLevel > 0 && !aMuted && aPast) {
        var seed = aev.index * 53.7 + (aev.oppLane + 2) * 19.3;
        var scaleBySparks = sparksLevel === 1 ? 0.68 : (sparksLevel === 2 ? 1.0 : 1.28);

        if (allowAnimated) {
          var uLaunch = clamp(Math.max(0, dt) / 0.26, 0, 1);
          var launchEase = 1 - Math.pow(1 - uLaunch, 3);
          var settle = 1 - Math.exp(-Math.max(0, dt) * 4.2);
          var liveFade = dt < 0
            ? smoothstep((dt + 0.05) / 0.05)
            : clamp(1 - smoothstep((dt - 0.58) / 0.96), 0, 1);
          var sheetAlpha = lerp(dark ? 0.28 : 0.22, dark ? 0.86 : 0.80, liveFade);
          var sheetR = (aev.isWipe ? 15 : (aev.isTrade ? 13.5 : 12.0)) * scaleBySparks * lerp(0.32, 1.0, launchEase);

          if (aev.isTrade) {
            // Mutual KO: dramatic bicolor split-sheet + opposing filaments from shared contact
            drawGroundedInkSheet(ctx, aex, aey, sheetR, seed, 6, selfPal.main, selfPal.deep, selfPal.highlight, sheetAlpha, -1);
            drawGroundedInkSheet(ctx, aex, aey, sheetR, seed + 7.1, 6, secPal.main, secPal.deep, secPal.highlight, sheetAlpha, 1);
          } else {
            // The impact shears the two pigments in opposite directions.
            if (oppPal && sparksLevel >= 2) {
              var shear = (aev.isKill ? -0.57 : 0.57) * sheetR;
              drawGroundedInkSheet(ctx, aex + shear, aey - sheetR * 0.23, sheetR * 0.79, seed + 13.3, 5, secPal.main, secPal.deep, secPal.highlight, sheetAlpha * 0.9, 0);
            }
            drawGroundedInkSheet(ctx, aex, aey, sheetR, seed, 6, domPal.main, domPal.deep, domPal.highlight, sheetAlpha, 0);
          }

          // Forked filaments + detached droplets erupting from shared contact (ex, ey)
          if (dt >= 0 && liveFade > 0.02) {
            var filCount = sparksLevel === 1 ? 2 : (sparksLevel === 2 ? 4 : 6);
            if (aev.isTrade && filCount < 4) filCount = 4;
            for (var fi = 0; fi < filCount; fi++) {
              var fSeed = seed + fi * 17.9;
              var baseAng;
              var fPal;
              if (aev.isWipe) {
                // Cascade wipeout filaments downward from top stage edge into the battle plot
                baseAng = lerp(0.28, Math.PI - 0.28, (fi + 0.5) / Math.max(1, filCount)) + seededSigned(fSeed) * 0.16;
                fPal = domPal;
              } else if (aev.isTrade) {
                var isRightSide = fi % 2 === 0;
                var sideRank = Math.floor(fi / 2);
                var sideTot = Math.ceil(filCount / 2);
                baseAng = isRightSide
                  ? lerp(-1.18, 1.18, (sideRank + 0.5) / Math.max(1, sideTot))
                  : lerp(Math.PI - 1.18, Math.PI + 1.18, (sideRank + 0.5) / Math.max(1, sideTot));
                fPal = isRightSide ? selfPal : secPal;
              } else {
                var fanBase = aev.isKill ? -0.15 : Math.PI * 0.85;
                baseAng = fanBase + (fi / filCount) * TWO_PI + seededSigned(fSeed) * 0.36;
                fPal = (fi % 3 === 1 && oppPal && sparksLevel >= 2) ? secPal : domPal;
              }
              var maxFilLen = (13 + seededUnit(fSeed + 5.1) * 14) * scaleBySparks * (aev.isWipe ? 1.18 : 1.0);
              drawForkedFilamentAndDroplets(
                ctx, aex, aey, baseAng, maxFilLen, launchEase, settle, liveFade, fSeed,
                fPal.main, fPal.deep, fPal.highlight, sparksLevel
              );
            }

            // Extra crisp satellite droplets for high sparks levels
            var satCount = sparksLevel === 1 ? 2 : (sparksLevel === 2 ? 4 : 7);
            for (var sat = 0; sat < satCount; sat++) {
              var sSeed = seed + 91.3 + sat * 11.7;
              var sAng = (sat / satCount) * TWO_PI + seededUnit(sSeed) * 0.72;
              var sDist = (9 + seededUnit(sSeed + 2.3) * 20) * scaleBySparks * settle;
              var sx = aex + Math.cos(sAng) * sDist;
              var sy = aey + Math.sin(sAng) * sDist + settle * settle * 1.8;
              var sPal = (aev.isTrade ? (sat % 2 === 0 ? selfPal : secPal) : (sat % 3 === 0 && oppPal ? secPal : domPal));
              var sRad = (1.1 + seededUnit(sSeed + 4.9) * 1.25) * (0.8 + sparksLevel * 0.12);
              ctx.fillStyle = hexToRgba(sPal.main, liveFade * 0.88);
              drawTeardrop(ctx, sx, sy, sAng, sRad * 2.5, sRad);
            }
          }
        } else {
          // Grounded calm dry-ink contact scar on past real events (gives authentic graphic richness in static screenshots!)
          var dryAlpha = (dark ? 0.25 : 0.19) * (aSel ? 1.45 : 1.0) * (state.reduced ? 0.72 : 1.0);
          var dryR = (aev.isWipe ? 10.5 : 9.2) * (0.72 + sparksLevel * 0.14);
          if (aev.isTrade) {
            drawGroundedInkSheet(ctx, aex, aey, dryR, seed, 5, selfPal.main, selfPal.deep, null, dryAlpha, -1);
            drawGroundedInkSheet(ctx, aex, aey, dryR, seed + 7.1, 5, secPal.main, secPal.deep, null, dryAlpha, 1);
          } else {
            drawGroundedInkSheet(ctx, aex, aey, dryR, seed, 5, domPal.main, domPal.deep, null, dryAlpha, 0);
          }
          // 2-3 settled peripheral micro-drops resting on paper
          var restCount = sparksLevel === 1 ? 2 : (sparksLevel === 2 ? 3 : 4);
          for (var rd = 0; rd < restCount; rd++) {
            var rSeed = seed + 33.1 + rd * 13.7;
            var rAng = (rd / restCount) * TWO_PI + seededUnit(rSeed) * 0.9;
            var rDist = dryR + 3.2 + seededUnit(rSeed + 4.1) * (4.5 + sparksLevel * 1.8);
            var rPal = (aev.isTrade && rd % 2 === 1) ? secPal : domPal;
            ctx.fillStyle = hexToRgba(rPal.main, dryAlpha * 1.15);
            ctx.beginPath();
            ctx.arc(aex + Math.cos(rAng) * rDist, aey + Math.sin(rAng) * rDist, 1.0 + seededUnit(rSeed + 8.3) * 1.1, 0, TWO_PI);
            ctx.fill();
          }
        }
      }

      // --- Expanding Wet Ink Rings (controlled by ringsLevel) ---
      if (ringsLevel > 0 && (allowAnimated || (aSel && aPast))) {
        var ringEnergy = allowAnimated
          ? (dt < 0 ? smoothstep((dt + 0.05) / 0.05) : Math.exp(-dt * 2.15))
          : (state.reduced ? 0.24 : 0.40);
        if (aMuted) ringEnergy *= 0.30;

        if (ringEnergy > 0.03) {
          var ringScale = ringsLevel === 1 ? 0.72 : (ringsLevel === 2 ? 1.0 : 1.28);
          var ringProg = allowAnimated ? clamp(Math.max(0, dt) / 1.18, 0, 1) : 0.30;
          var ringEase = 1 - Math.pow(1 - ringProg, 2.3);
          var ringSeed = aev.index * 23.1 + 3.7;
          var mainR = (aev.isTrade ? 12.5 : 10.0) + ringEase * (aev.isWipe ? 26 : 19) * ringScale;
          var isBroken = aev.isDeath && !aev.isTrade;
          var ringCol = aMuted ? inkTheme.mutedMain : domPal.main;

          ctx.save();
          // Primary wet ink ring
          drawOrganicInkRing(
            ctx, aex, aey, mainR, ringSeed,
            hexToRgba(ringCol, clamp(0.84 * ringEnergy * (1 - ringProg * 0.45), 0, 1)),
            (aev.isTrade ? 2.2 : 1.75) * (0.85 + ringsLevel * 0.12),
            isBroken
          );

          // Trade dual-color nested wet ring
          if (aev.isTrade) {
            drawOrganicInkRing(
              ctx, aex, aey, mainR * 0.74, ringSeed + 4.3,
              hexToRgba(aMuted ? inkTheme.mutedMain : secPal.main, clamp(0.76 * ringEnergy * (1 - ringProg * 0.42), 0, 1)),
              1.65,
              false
            );
          }

          // Level 2+: crisp secondary capillary echo ring
          if (ringsLevel >= 2 && allowAnimated && dt >= 0.04) {
            var echoR = mainR * 1.22;
            drawOrganicInkRing(
              ctx, aex, aey, echoR, ringSeed + 9.1,
              hexToRgba(ringCol, clamp(0.42 * ringEnergy * (1 - ringProg * 0.60), 0, 1)),
              0.95,
              isBroken
            );
          }

          // Level 3: inner glossy wet meniscus ring
          if (ringsLevel >= 3 && allowAnimated && !aMuted) {
            drawOrganicInkRing(
              ctx, aex, aey, mainR * 0.58, ringSeed + 15.7,
              hexToRgba(domPal.highlight, clamp(0.64 * ringEnergy * (1 - ringProg * 0.55), 0, 1)),
              1.15,
              false
            );
          }
          ctx.restore();
        }
      }
    }

    // 3. PASS B: Crisp Factual Event Symbols (ALWAYS visible & unobstructed above ink splatters)
    for (var i = 0; i < geom.visibleEvents.length; i++) {
      var ve = geom.visibleEvents[i];
      var ev = ve.event;
      var ex = ve.x;
      var ey = ve.y;
      var isSel = selected === ev.index;
      var isHov = hoveredIndex === ev.index;
      var isPast = time >= ev.at - 0.04;
      var evHL = helpers.isEventHighlighted(ev, focusId);
      var isMutedFocus = Boolean(focusId && !evHL);

      var oppPalM = ev.oppLane >= 1 ? inkTheme.lanes[ev.oppLane] : null;
      var mutedMainCol = (isSel || isHov) ? inkTheme.dormantMain : inkTheme.mutedMain;
      var mutedCoreCol = (isSel || isHov) ? inkTheme.dormantCore : inkTheme.mutedCore;
      var accent = isMutedFocus
        ? mutedMainCol
        : (ev.isWipe
          ? (ev.isWipeEnemy ? inkTheme.wipeEnemy : inkTheme.wipeAlly)
          : (oppPalM ? oppPalM.main : inkTheme.unknownStroke));
      var coreCol = isMutedFocus
        ? mutedCoreCol
        : (ev.isWipe
          ? (ev.isWipeEnemy ? selfPal.core : inkTheme.textPrimary)
          : (oppPalM ? oppPalM.core : selfPal.core));
      var glyphSelfMain = isMutedFocus ? mutedMainCol : selfPal.main;
      var glyphSelfCore = isMutedFocus ? mutedCoreCol : selfPal.core;

      var markerAlpha = evHL ? (isPast ? 1.0 : 0.62) : (isSel ? 0.88 : (isHov ? 0.80 : 0.28));
      var r = (isSel ? 6.8 : (isHov ? 6.0 : 5.0)) * (layout.isNarrow ? 0.94 : 1.0);

      ctx.save();
      ctx.globalAlpha = markerAlpha;
      // Graphic screenprint paper-collar behind factual glyph so defeat/kill/trade pops over wet ink splashes
      if (!ev.isWipe) {
        ctx.fillStyle = inkTheme.markerFill;
        ctx.beginPath();
        ctx.arc(ex, ey, r + 2.4, 0, TWO_PI);
        ctx.fill();
        ctx.strokeStyle = hexToRgba(isMutedFocus ? inkTheme.mutedDeep : (ev.isKill && !ev.isTrade ? selfPal.deep : (oppPalM ? oppPalM.deep : inkTheme.dormantDeep)), 0.72);
        ctx.lineWidth = 1.1;
        ctx.stroke();
      }
      helpers.drawEventGlyph(ctx, ev, ex, ey, r, inkTheme, dark, accent, coreCol, glyphSelfMain, glyphSelfCore, isMutedFocus);
      ctx.restore();

      if (isHov && !isSel) {
        ctx.save();
        ctx.strokeStyle = hexToRgba(inkTheme.textPrimary, 0.72);
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.arc(ex, ey, r + 5.8, 0, TWO_PI);
        ctx.stroke();
        ctx.restore();
      }

      if (isSel) {
        ctx.save();
        var stemColor = isMutedFocus ? accent : (ev.isKill && !ev.isTrade ? selfPal.main : accent);
        var rr = r + 8.0;
        ctx.strokeStyle = hexToRgba(stemColor, isMutedFocus ? 0.78 : 0.96);
        ctx.lineWidth = isMutedFocus ? 1.5 : 1.85;
        // Crisp 4-corner screenprint crop-bracket reticle
        var arcSpan = 0.44;
        for (var q = 0; q < 4; q++) {
          var midA = q * HALF_PI + Math.PI * 0.25;
          ctx.beginPath();
          ctx.arc(ex, ey, rr, midA - arcSpan, midA + arcSpan);
          ctx.stroke();
        }
        ctx.restore();
      }
    }

    ctx.restore();
  }

  // ---------------- Modest Matching Full-Chart Ink Accents ----------------

  function renderFullDensity(ctx, layout, fullModel, inkTheme, dark, focusId, focusLaneIdx) {
    var density = fullModel.density;
    if (!density || density.n <= 1 || density.maxAll <= 0.001) return;

    var baseBot = layout.stageBottom + 3;
    var maxAmp = layout.isNarrow ? 26 : 36;
    var normDenom = Math.max(1.2, density.maxAll);

    // Overall screenprint ink-wave silhouette
    ctx.beginPath();
    ctx.moveTo(density.xs[0], baseBot);
    for (var di = 0; di < density.n; di++) {
      var amp = (density.all[di] / normDenom) * maxAmp;
      ctx.lineTo(density.xs[di], baseBot - amp);
    }
    ctx.lineTo(density.xs[density.n - 1], baseBot);
    ctx.closePath();
    ctx.fillStyle = focusId ? hexToRgba(inkTheme.mutedMain, dark ? 0.10 : 0.08) : inkTheme.densityFill;
    ctx.fill();

    // Crisp brush-crest top contour
    ctx.beginPath();
    for (var ds = 0; ds < density.n; ds++) {
      var ampS = (density.all[ds] / normDenom) * maxAmp;
      if (ds === 0) ctx.moveTo(density.xs[ds], baseBot - ampS);
      else ctx.lineTo(density.xs[ds], baseBot - ampS);
    }
    ctx.strokeStyle = focusId ? hexToRgba(inkTheme.mutedMain, 0.26) : inkTheme.densityStroke;
    ctx.lineWidth = focusId ? 1.1 : 1.75;
    ctx.stroke();

    if (focusLaneIdx >= 1 && focusLaneIdx <= 4 && density.maxByLane[focusLaneIdx] > 0.001) {
      var fArr = density.byLane[focusLaneIdx];
      var fMax = Math.max(1.0, density.maxByLane[focusLaneIdx]);
      var fPal = inkTheme.lanes[focusLaneIdx];

      ctx.beginPath();
      ctx.moveTo(density.xs[0], baseBot);
      for (var fi = 0; fi < density.n; fi++) {
        var fAmp = (fArr[fi] / fMax) * (maxAmp * 0.92);
        ctx.lineTo(density.xs[fi], baseBot - fAmp);
      }
      ctx.lineTo(density.xs[density.n - 1], baseBot);
      ctx.closePath();
      ctx.fillStyle = hexToRgba(fPal.main, dark ? 0.24 : 0.18);
      ctx.fill();

      ctx.beginPath();
      for (var fs = 0; fs < density.n; fs++) {
        var fAmpS = (fArr[fs] / fMax) * (maxAmp * 0.92);
        if (fs === 0) ctx.moveTo(density.xs[fs], baseBot - fAmpS);
        else ctx.lineTo(density.xs[fs], baseBot - fAmpS);
      }
      ctx.strokeStyle = hexToRgba(fPal.main, 0.84);
      ctx.lineWidth = 1.9;
      ctx.stroke();
    }
  }

  function renderFullClusterStamp(ctx, c, layout, selfY, outcomeCol, inkTheme, dark, clusterActive, isHovCluster, containsSel, state) {
    var spanW = Math.max(14, (c.x1 - c.x0) + 12);
    var bandLeft = 0.5 * (c.x0 + c.x1) - spanW * 0.5;
    var bandTop = layout.stageTop + 14;
    var bandH = layout.stageH - 18;
    var ringsLevel = state.visuals ? state.visuals.rings : 2;

    ctx.save();
    if (clusterActive) {
      var colFill = (c.isHotSpot || isHovCluster || containsSel)
        ? (isHovCluster ? hexToRgba(outcomeCol, dark ? 0.16 : 0.12) : inkTheme.clusterHotBand)
        : inkTheme.clusterBand;
      ctx.fillStyle = colFill;
      roundRectPath(ctx, bandLeft, bandTop, spanW, bandH, 4);
      ctx.fill();

      if (c.isHotSpot || isHovCluster || containsSel) {
        ctx.strokeStyle = hexToRgba(outcomeCol, isHovCluster ? 0.68 : (containsSel ? 0.46 : (dark ? 0.30 : 0.28)));
        ctx.lineWidth = isHovCluster ? 1.5 : 1.05;
        roundRectPath(ctx, bandLeft, bandTop, spanW, bandH, 4);
        ctx.stroke();
      }
    } else {
      ctx.fillStyle = hexToRgba(inkTheme.mutedMain, dark ? 0.045 : 0.04);
      roundRectPath(ctx, bandLeft, bandTop, spanW, bandH, 4);
      ctx.fill();
    }

    // Proportionate screenprint hot-spot ink stamp ring (replaces radial blur, respects ringsLevel > 0)
    if (clusterActive && c.isHotSpot && !state.reduced && ringsLevel > 0) {
      var stampR = c.radius * (1.55 + ringsLevel * 0.22);
      drawOrganicInkRing(
        ctx, c.x, selfY, stampR, c.id * 17.3 + 2.1,
        hexToRgba(outcomeCol, (dark ? 0.34 : 0.26) * (0.75 + ringsLevel * 0.12)),
        1.25,
        false
      );
    }
    ctx.restore();
  }

  function getCacheStats() {
    return {
      paperTiles: paperTileKeys.length,
      paperHits: paperCacheHits,
      paperMisses: paperCacheMisses
    };
  }

  global.CometInk = {
    getTheme: getTheme,
    resolveLanePalette: resolveInkLanePalette,
    renderSubstrate: renderSubstrate,
    renderEncounterZones: renderEncounterZones,
    renderRushSlipstream: renderRushSlipstream,
    renderInkGuide: renderInkGuide,
    renderGroundInkTile: global.CometInkFloor({
      clamp, lerp, smoothstep, seededUnit, seededSigned, parseHexRgb, resolveInkLanePalette
    }),
    renderWipeBands: renderWipeBands,
    renderLiveSwimmers: renderLiveSwimmers,
    renderImpactSplashesAndMarkers: renderImpactSplashesAndMarkers,
    renderFullDensity: renderFullDensity,
    renderFullClusterStamp: renderFullClusterStamp,
    getCacheStats: getCacheStats
  };
})(window);
