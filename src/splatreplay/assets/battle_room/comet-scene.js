(function (global) {
  'use strict';

  var TWO_PI = Math.PI * 2;
  var HALF_PI = Math.PI * 0.5;

  // Color system harmonized with native palette.py:
  // Dark: midnight ink-blue / obsidian-indigo star chart
  // Light: cool daylight (#ffffff, #f5f6f8, #eceef3, slate grid/axes; gold strictly as self ink)
  var THEMES = {
    dark: {
      bgTop: '#070b15',
      bgMid: '#0c1324',
      bgBot: '#080e1b',
      markerFill: '#0a1020',
      border: 'rgba(148, 168, 212, 0.16)',
      focusRing: 'rgba(246, 196, 83, 0.58)',
      gridMajor: 'rgba(154, 178, 224, 0.075)',
      gridMinor: 'rgba(154, 178, 224, 0.032)',
      railIdle: 'rgba(165, 186, 226, 0.14)',
      railActive: 'rgba(220, 231, 252, 0.24)',
      railMuted: 'rgba(148, 166, 204, 0.065)',
      textPrimary: '#ecf1fa',
      textSecondary: '#9aa8c4',
      textMuted: '#63718f',
      playheadLine: 'rgba(246, 206, 112, 0.62)',
      playheadGlow: 'rgba(246, 196, 83, 0.16)',
      playheadPillBg: 'rgba(13, 20, 35, 0.94)',
      playheadPillBorder: 'rgba(246, 196, 83, 0.56)',
      playheadJewel: '#f6c453',
      tooltipBg: 'rgba(10, 16, 29, 0.95)',
      tooltipBorder: 'rgba(166, 188, 232, 0.24)',
      tooltipShadow: '0 10px 28px rgba(2, 5, 12, 0.58)',
      lanePillBg: 'rgba(14, 21, 36, 0.54)',
      lanePillHoverBg: 'rgba(24, 34, 56, 0.78)',
      lanePillActiveBg: 'rgba(24, 35, 58, 0.88)',
      lanePillBorder: 'rgba(160, 182, 224, 0.12)',
      shadowColor: 'rgba(2, 5, 12, 0.56)',
      wipeEnemy: '#f6c453',
      wipeAlly: '#8ea2c8',
      unknownStroke: '#a9b7d0',
      dormantMain: '#7c8ba6',
      dormantCore: '#a6b3cc',
      dormantGlow: '#5e6d88',
      mutedMain: '#66738c',
      mutedCore: '#828fa8',
      mutedGlow: '#515d73',
      rushInk: '#b7caee',
      densityFill: 'rgba(130, 162, 224, 0.16)',
      densityStroke: 'rgba(168, 196, 244, 0.42)',
      clusterBand: 'rgba(154, 178, 224, 0.085)',
      clusterHotBand: 'rgba(246, 196, 83, 0.11)',
      lossAccent: '#ff7b66',
      legendBg: 'rgba(12, 19, 34, 0.86)',
      legendBorder: 'rgba(160, 182, 224, 0.18)',
      lanes: [
        { main: '#f6c453', core: '#fff6d4', glow: '#f3ae26', shape: 'star' },
        { main: '#38d6f5', core: '#d9f9ff', glow: '#14b8de', shape: 'circle' },
        { main: '#b57dff', core: '#f0e2ff', glow: '#9352f2', shape: 'diamond' },
        { main: '#ff6f59', core: '#ffe2dc', glow: '#f04a32', shape: 'triangle' },
        { main: '#3ee8a5', core: '#dcfff0', glow: '#18c782', shape: 'square' }
      ]
    },
    light: {
      bgTop: '#ffffff',
      bgMid: '#f5f6f8',
      bgBot: '#eceef3',
      markerFill: '#ffffff',
      border: '#c6cedb',
      focusRing: 'rgba(63, 127, 184, 0.62)',
      gridMajor: 'rgba(89, 101, 121, 0.14)',
      gridMinor: 'rgba(89, 101, 121, 0.06)',
      railIdle: 'rgba(89, 101, 121, 0.18)',
      railActive: 'rgba(32, 39, 53, 0.28)',
      railMuted: 'rgba(132, 139, 153, 0.10)',
      textPrimary: '#202735',
      textSecondary: '#596579',
      textMuted: '#848b99',
      playheadLine: 'rgba(32, 39, 53, 0.64)',
      playheadGlow: 'rgba(89, 101, 121, 0.12)',
      playheadPillBg: 'rgba(255, 255, 255, 0.97)',
      playheadPillBorder: '#b2bdce',
      playheadJewel: '#202735',
      tooltipBg: 'rgba(255, 255, 255, 0.97)',
      tooltipBorder: '#c6cedb',
      tooltipShadow: '0 8px 22px rgba(32, 39, 53, 0.12)',
      lanePillBg: 'rgba(255, 255, 255, 0.80)',
      lanePillHoverBg: '#eceef3',
      lanePillActiveBg: '#ffffff',
      lanePillBorder: 'rgba(198, 206, 219, 0.78)',
      shadowColor: 'rgba(32, 39, 53, 0.14)',
      wipeEnemy: '#b87d0a',
      wipeAlly: '#596579',
      unknownStroke: '#6c7a91',
      dormantMain: '#7d8a9e',
      dormantCore: '#b0bacb',
      dormantGlow: '#95a2b5',
      mutedMain: '#9aa5b8',
      mutedCore: '#bdc6d4',
      mutedGlow: '#adb7c7',
      rushInk: '#596579',
      densityFill: 'rgba(89, 101, 121, 0.11)',
      densityStroke: 'rgba(89, 101, 121, 0.36)',
      clusterBand: 'rgba(89, 101, 121, 0.068)',
      clusterHotBand: 'rgba(89, 101, 121, 0.125)',
      lossAccent: '#c93c28',
      legendBg: 'rgba(255, 255, 255, 0.90)',
      legendBorder: 'rgba(198, 206, 219, 0.86)',
      lanes: [
        { main: '#b87d0a', core: '#fff7db', glow: '#d19216', shape: 'star' },
        { main: '#0b7da8', core: '#dff7ff', glow: '#1499c9', shape: 'circle' },
        { main: '#6f3bc4', core: '#f1e7ff', glow: '#8650dc', shape: 'diamond' },
        { main: '#c93c28', core: '#ffe6e1', glow: '#de523d', shape: 'triangle' },
        { main: '#0d8a5b', core: '#defce9', glow: '#19a670', shape: 'square' }
      ]
    }
  };

  // Top-to-bottom lane baselines: self, enemy-1..4
  var LANE_FRACS = [0.132, 0.336, 0.526, 0.716, 0.906];
  var FONT_SANS = '-apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Segoe UI", sans-serif';
  var FONT_MONO = 'ui-monospace, "SF Mono", Menlo, Monaco, Consolas, monospace';

  // Per-opponent engagement energy envelope (real match seconds around each direct kill/death)
  var ENERGY_LEAD_IN = 2.60;
  var ENERGY_PEAK_BEFORE = 0.85;
  var ENERGY_HOLD_AFTER = 0.90;
  var ENERGY_LEAD_OUT = 2.60;
  var ENERGY_LEVELS = 6;

  // ---------------- Utility Helpers ----------------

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

  function smootherstep(u) {
    var x = clamp(u, 0, 1);
    return x * x * x * (10 - 15 * x + 6 * x * x);
  }

  function seededUnit(seed) {
    var s = Math.sin(seed * 127.1 + 311.7) * 43758.5453123;
    return s - Math.floor(s);
  }

  var DEFAULT_VISUALS = {
    style: 'ink',
    rings: 2,
    sparks: 2,
    shake: 1
  };

  function sanitizeVisualLevel(val, fallback) {
    if (val === undefined || val === null || val === '') return fallback;
    var n = Number(val);
    if (!Number.isFinite(n)) return fallback;
    return clamp(Math.round(n), 0, 3);
  }

  function sanitizeVisuals(raw) {
    var v = (raw && typeof raw === 'object') ? raw : null;
    var styleStr = v && typeof v.style === 'string' ? v.style.toLowerCase() : '';
    return {
      style: styleStr === 'comet' ? 'comet' : DEFAULT_VISUALS.style,
      rings: sanitizeVisualLevel(v ? v.rings : undefined, DEFAULT_VISUALS.rings),
      sparks: sanitizeVisualLevel(v ? v.sparks : undefined, DEFAULT_VISUALS.sparks),
      shake: sanitizeVisualLevel(v ? v.shake : undefined, DEFAULT_VISUALS.shake)
    };
  }

  const laneThemeVariants = new WeakMap();

  function resolveVisualTheme(dark, visuals, palette = 0) {
    var baseTheme = dark ? THEMES.dark : THEMES.light;
    if (visuals && visuals.style === 'ink' && global.CometInk && typeof global.CometInk.getTheme === 'function') {
      baseTheme = global.CometInk.getTheme(dark, baseTheme);
    }
    if (!Number.isInteger(palette) || palette <= 0 || palette >= baseTheme.lanes.length) return baseTheme;
    let variants = laneThemeVariants.get(baseTheme);
    if (!variants) {
      variants = [];
      laneThemeVariants.set(baseTheme, variants);
    }
    if (!variants[palette]) {
      // Move the full pigment (body, glow, highlights) but keep each participant's glyph.
      const lanes = baseTheme.lanes.map((slot, i, all) => ({...all[(i + palette) % all.length], shape: slot.shape}));
      const self = lanes[0];
      variants[palette] = {...baseTheme, lanes, wipeEnemy: self.main,
        focusRing: hexToRgba(self.main, 0.74), clusterHotBand: hexToRgba(self.main, 0.12)};
      if (dark) Object.assign(variants[palette], {
        playheadJewel: self.core, playheadLine: hexToRgba(self.core, 0.76),
        playheadGlow: hexToRgba(self.main, 0.16), playheadPillBorder: hexToRgba(self.main, 0.58)
      });
    }
    return variants[palette];
  }

  // Travel in CSS pixels and roll in degrees for one hit at the reference canvas size.
  const IMPACT_MOTION = [
    null,
    {travel: 3.2, maxTravel: 4.6, roll: 0.25, maxRoll: 0.40, duration: 0.23},
    {travel: 6.8, maxTravel: 9.4, roll: 0.55, maxRoll: 0.85, duration: 0.30},
    {travel: 11.4, maxTravel: 14.4, roll: 1.00, maxRoll: 1.35, duration: 0.38}
  ];

  function limitCameraImpulse(value, limit) {
    if (value <= limit * 0.8) return value;
    return limit * (0.8 + 0.2 * Math.tanh((value / limit - 0.8) / 0.2));
  }

  function computeCameraImpactImpulse(layout, geom, state, isScrubbing) {
    const zero = { dx: 0, dy: 0, angle: 0, active: false };
    const level = clamp(Math.round(state?.visuals?.shake || 0), 0, 3);
    if (!state?.playing || state.reduced || state.viewMode === 'full' || isScrubbing || level === 0) return zero;
    const visible = geom?.visibleEvents;
    const now = state.time;
    if (!visible?.length || !Number.isFinite(now)) return zero;

    const {plotW, stageH} = layout;
    const motion = IMPACT_MOTION[level];
    const scale = clamp(Math.sqrt(plotW * stageH) / 600, 0.65, 1.25);
    const basePx = motion.travel * scale;
    const maxPx = Math.min(motion.maxTravel * scale, Math.min(plotW, stageH) * 0.05);
    const radians = Math.PI / 180;
    const attackSec = 0.018;
    let dx = 0, dy = 0, angle = 0;

    for (let i = 0; i < visible.length; i++) {
      const ev = visible[i]?.event;
      if (!ev || !(ev.isKill || ev.isDeath || ev.isWipe || ev.isTrade)) continue;
      if (state.focus && !isEventHighlighted(ev, state.focus)) continue;
      const dur = ev.isWipe ? motion.duration * 1.15 : motion.duration;
      const dt = now - ev.at;
      if (!(dt >= 0 && dt < dur)) continue;

      const u = dt / dur;
      const post = Math.max(0, dt - attackSec);
      const atk = smoothstep(dt / attackSec);
      const tail = 1 - smoothstep((u - 0.62) / 0.38);
      const env = atk * Math.exp(-3.6 * (post / dur)) * tail;
      const extras = Math.max(0, (ev.coCount || 1) - 1);
      const boost = clamp(1 + Math.min(0.28, extras * 0.1) + (ev.isWipe ? 0.24 : 0) + (ev.isTrade ? 0.06 : 0), 1, 1.42);

      const seed = ev.index ?? i;
      const theta = seededUnit(seed * 3 + 1) * Math.PI * 2;
      const rollDir = Math.sin(seededUnit(seed * 3 + 2) * TWO_PI) >= 0 ? 1 : -1;
      const freq = (7.4 + 1.1 * Math.abs(Math.cos(seededUnit(seed * 3 + 3) * Math.PI))) * TWO_PI;
      const along = env * Math.cos(freq * post);
      const cross = env * 0.28 * Math.sin(freq * 1.35 * post);
      const ux = Math.cos(theta), uy = Math.sin(theta);
      const amp = basePx * boost;

      dx += amp * (ux * along - uy * cross);
      dy += amp * (uy * along + ux * cross);
      angle += motion.roll * radians * boost * rollDir * env * Math.cos(freq * 0.85 * post);
    }

    const distance = Math.hypot(dx, dy);
    const travel = limitCameraImpulse(distance, maxPx);
    if (distance > 0) {
      dx *= travel / distance;
      dy *= travel / distance;
    }
    angle = Math.sign(angle) * limitCameraImpulse(Math.abs(angle), motion.maxRoll * radians);
    const active = travel > 0.02 || Math.abs(angle) > 0.0002;
    return active ? { dx, dy, angle, active } : zero;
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

  function resolveLanePalette(theme, laneIdx, energy, isManualDimmed) {
    var pal = theme.lanes[laneIdx];
    if (laneIdx === 0) return pal;
    if (isManualDimmed) {
      return {
        main: theme.mutedMain,
        core: theme.mutedCore,
        glow: theme.mutedGlow,
        shape: pal.shape
      };
    }
    if (energy >= 0.999) return pal;
    var hueMix = lerp(0.14, 1.0, energy);
    var coreMix = lerp(0.10, 1.0, energy);
    return {
      main: mixHex(theme.dormantMain, pal.main, hueMix),
      core: mixHex(theme.dormantCore, pal.core, coreMix),
      glow: mixHex(theme.dormantGlow, pal.glow, hueMix),
      shape: pal.shape
    };
  }

  function evalEventEnvelope(dt) {
    if (dt <= -ENERGY_LEAD_IN || dt >= ENERGY_LEAD_OUT) return 0;
    if (dt < -ENERGY_PEAK_BEFORE) {
      return smootherstep((dt + ENERGY_LEAD_IN) / (ENERGY_LEAD_IN - ENERGY_PEAK_BEFORE));
    }
    if (dt <= ENERGY_HOLD_AFTER) return 1;
    return 1 - smootherstep((dt - ENERGY_HOLD_AFTER) / (ENERGY_LEAD_OUT - ENERGY_HOLD_AFTER));
  }

  function evalOpponentEnergy(data, laneIdx, t) {
    if (laneIdx === 0) return 1;
    var times = data.laneEventTimes && data.laneEventTimes[laneIdx];
    if (!times || times.length === 0) return 0;
    var n = times.length;
    var lo = 0;
    var hi = n;
    while (lo < hi) {
      var mid = (lo + hi) >> 1;
      if (times[mid] < t) lo = mid + 1;
      else hi = mid;
    }
    var best = 0;
    if (lo < n) {
      var eNext = evalEventEnvelope(t - times[lo]);
      if (eNext > best) best = eNext;
    }
    if (lo > 0) {
      var ePrev = evalEventEnvelope(t - times[lo - 1]);
      if (ePrev > best) best = ePrev;
    }
    return best;
  }

  function quantizeEnergyLevel(e) {
    if (e <= 0.001) return 0;
    if (e >= 0.999) return ENERGY_LEVELS;
    return 1 + Math.min(ENERGY_LEVELS - 2, Math.floor(e * (ENERGY_LEVELS - 1)));
  }

  function formatTime(sec, withTenths) {
    var s = Math.max(0, Number(sec) || 0);
    var mins = Math.floor(s / 60);
    var rem = s - mins * 60;
    if (withTenths) {
      var tenths = Math.round(rem * 10) / 10;
      if (tenths >= 60) {
        mins += 1;
        tenths = 0;
      }
      var whole = Math.floor(tenths);
      var frac = Math.round((tenths - whole) * 10);
      return mins + ':' + (whole < 10 ? '0' : '') + whole + '.' + frac;
    }
    var rounded = Math.round(rem);
    if (rounded >= 60) {
      mins += 1;
      rounded = 0;
    }
    return mins + ':' + (rounded < 10 ? '0' : '') + rounded;
  }

  function chooseTickStep(span, plotWidth) {
    var maxLabels = Math.max(3, Math.floor(plotWidth / 64));
    var raw = span / maxLabels;
    var steps = [0.5, 1, 2, 5, 10, 15, 20, 30, 45, 60, 90, 120];
    for (var i = 0; i < steps.length; i++) {
      if (steps[i] >= raw) return steps[i];
    }
    return 120;
  }

  function createEl(tag, styles, attrs) {
    var el = document.createElement(tag);
    if (styles) {
      var keys = Object.keys(styles);
      for (var i = 0; i < keys.length; i++) {
        el.style[keys[i]] = styles[keys[i]];
      }
    }
    if (attrs) {
      var akeys = Object.keys(attrs);
      for (var j = 0; j < akeys.length; j++) {
        el.setAttribute(akeys[j], attrs[akeys[j]]);
      }
    }
    return el;
  }

  function createSvgShape(shape, color, size) {
    var ns = 'http://www.w3.org/2000/svg';
    var svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('width', String(size));
    svg.setAttribute('height', String(size));
    svg.setAttribute('viewBox', '-8 -8 16 16');
    svg.setAttribute('aria-hidden', 'true');
    svg.style.display = 'block';
    svg.style.flexShrink = '0';

    var node;
    if (shape === 'star') {
      node = document.createElementNS(ns, 'path');
      node.setAttribute('d', 'M0,-6.6 L1.8,-1.8 L6.6,0 L1.8,1.8 L0,6.6 L-1.8,1.8 L-6.6,0 L-1.8,-1.8 Z');
      node.setAttribute('fill', color);
    } else if (shape === 'circle') {
      node = document.createElementNS(ns, 'circle');
      node.setAttribute('cx', '0');
      node.setAttribute('cy', '0');
      node.setAttribute('r', '4.8');
      node.setAttribute('fill', color);
    } else if (shape === 'diamond') {
      node = document.createElementNS(ns, 'path');
      node.setAttribute('d', 'M0,-5.8 L5.8,0 L0,5.8 L-5.8,0 Z');
      node.setAttribute('fill', color);
    } else if (shape === 'triangle') {
      node = document.createElementNS(ns, 'path');
      node.setAttribute('d', 'M6.0,0 L-4.4,-5.0 L-2.6,0 L-4.4,5.0 Z');
      node.setAttribute('fill', color);
    } else {
      node = document.createElementNS(ns, 'rect');
      node.setAttribute('x', '-4.2');
      node.setAttribute('y', '-4.2');
      node.setAttribute('width', '8.4');
      node.setAttribute('height', '8.4');
      node.setAttribute('rx', '1.8');
      node.setAttribute('fill', color);
    }
    svg.appendChild(node);
    return svg;
  }

  function laneWeaponArt(lane) {
    const url = lane.weaponIcon || lane.portraitIcon;
    if (!url) return null;
    const art = createEl('span', null, {class: 'lane-weapon-art', 'aria-hidden': 'true',
      title: lane.weapon || '主武器未识别'});
    const image = createEl('img', null, {alt: '', decoding: 'async'});
    image.addEventListener('error', () => {
      const button = art.parentNode;
      art.remove();
      if (button) button.style.gridTemplateColumns = 'minmax(0, 1fr)';
    });
    image.src = url;
    art.append(image);
    return art;
  }

  // ---------------- Monotone Cubic Hermite Spline ----------------

  function buildHermiteSpline(knots) {
    var n = knots.length;
    if (n === 0) return { evalY: function () { return 0; } };
    if (n === 1) {
      var y0 = knots[0].y;
      return { evalY: function () { return y0; } };
    }
    var ts = new Float64Array(n);
    var ys = new Float64Array(n);
    var ms = new Float64Array(n);
    var i;
    for (i = 0; i < n; i++) {
      ts[i] = knots[i].t;
      ys[i] = knots[i].y;
    }
    var ds = new Float64Array(n - 1);
    for (i = 0; i < n - 1; i++) {
      var dt = ts[i + 1] - ts[i];
      ds[i] = dt > 1e-6 ? (ys[i + 1] - ys[i]) / dt : 0;
    }
    ms[0] = knots[0].zeroSlope ? 0 : ds[0];
    ms[n - 1] = knots[n - 1].zeroSlope ? 0 : ds[n - 2];
    for (i = 1; i < n - 1; i++) {
      if (knots[i].zeroSlope) {
        ms[i] = 0;
      } else if (ds[i - 1] * ds[i] <= 0) {
        ms[i] = 0;
      } else {
        var dt0 = ts[i] - ts[i - 1];
        var dt1 = ts[i + 1] - ts[i];
        var w1 = 2 * dt1 + dt0;
        var w2 = dt1 + 2 * dt0;
        ms[i] = (w1 + w2) / (w1 / ds[i - 1] + w2 / ds[i]);
      }
    }
    for (i = 0; i < n - 1; i++) {
      if (Math.abs(ds[i]) < 1e-8) {
        ms[i] = 0;
        ms[i + 1] = 0;
      } else {
        var a = ms[i] / ds[i];
        var b = ms[i + 1] / ds[i];
        var h = a * a + b * b;
        if (h > 9) {
          var tau = 3 / Math.sqrt(h);
          ms[i] = tau * a * ds[i];
          ms[i + 1] = tau * b * ds[i];
        }
      }
    }

    return {
      evalY: function (t) {
        if (t <= ts[0]) return ys[0];
        if (t >= ts[n - 1]) return ys[n - 1];
        var lo = 0;
        var hi = n - 1;
        while (hi - lo > 1) {
          var mid = (lo + hi) >> 1;
          if (ts[mid] <= t) lo = mid;
          else hi = mid;
        }
        var h = ts[lo + 1] - ts[lo];
        if (h <= 1e-6) return ys[lo];
        var u = (t - ts[lo]) / h;
        var u2 = u * u;
        var u3 = u2 * u;
        var h00 = 2 * u3 - 3 * u2 + 1;
        var h10 = u3 - 2 * u2 + u;
        var h01 = -2 * u3 + 3 * u2;
        var h11 = u3 - u2;
        return h00 * ys[lo] + h10 * h * ms[lo] + h01 * ys[lo + 1] + h11 * h * ms[lo + 1];
      }
    };
  }

  function pushKnotSafe(knots, t, y, zeroSlope) {
    if (knots.length === 0) {
      knots.push({ t: t, y: y, zeroSlope: Boolean(zeroSlope) });
      return;
    }
    var prev = knots[knots.length - 1];
    if (t <= prev.t + 0.015) {
      prev.y = y;
      if (zeroSlope) prev.zeroSlope = true;
    } else {
      knots.push({ t: t, y: y, zeroSlope: Boolean(zeroSlope) });
    }
  }

  // ---------------- Model Normalization & Celestial Physics Engine ----------------

  // Ordered per-lane outcomes let the film head and the impact use the same attribution.
  function buildDuelOutcomes(events) {
    var lanes = [[], [], [], [], []];
    function record(lane, ev, won) {
      var history = lanes[lane];
      var prev = history[history.length - 1];
      var pair = ev.isTrade ? Math.min(ev.index, ev.tradePartner) : -1;
      var opponents = ev.oppLane > 0 ? 1 << ev.oppLane : 0;
      if (prev && prev.at === ev.at) {
        if (won === false || (prev.won !== false && won === true)) {
          prev.won = won;
          prev.pair = pair;
        }
        prev.opponents |= opponents;
      } else {
        history.push({at: ev.at, won: won, pair: pair, opponents: opponents});
      }
    }
    events.forEach(function (ev) {
      if (ev.kind !== 'kill' && ev.kind !== 'death') return;
      // The other half of a confirmed trade gets its loss at its own timestamp.
      var selfWon = ev.isKill ? (ev.isTrade ? null : true) : false;
      record(0, ev, selfWon);
      if (ev.oppLane > 0 && !ev.environment) {
        record(ev.oppLane, ev, ev.isKill ? false : (ev.isTrade ? null : true));
      }
    });
    return lanes;
  }

  function recentDuelOutcome(data, lane, time) {
    var history = data.duelOutcomes[lane];
    var lo = 0, hi = history.length;
    while (lo < hi) {
      var mid = (lo + hi) >>> 1;
      if (history[mid].at <= time) lo = mid + 1;
      else hi = mid;
    }
    if (!lo) return null;
    var result = history[lo - 1];
    // A second trade report cannot undo a loss that just became visible.
    if (result.won === null && lo >= 2 && history[lo - 2].won === false &&
        history[lo - 2].pair === result.pair) result = history[lo - 2];
    return time - result.at <= 1.25 ? result : null;
  }

  function evalLiveHead(data, lane, time, detailFactor) {
    var res = evalLaneAtTime(data, lane, time, detailFactor);
    var result = recentDuelOutcome(data, lane, time);
    if (result) {
      var age = time - result.at;
      res.state = result.won === null ? 'approach' : result.won ? 'victory' : age < 0.92 ? 'shatter' : 'recover';
      res.stateProgress = res.state === 'recover' ? smoothstep((age - 0.92) / 0.33) : clamp(age / 1.25, 0, 1);
      res.duel = result;
    }
    return res;
  }

  function buildTimelineData(model) {
    var safeModel = model || {};
    var duration = Math.max(1, Number(safeModel.duration) || 180);

    var rawLanes = Array.isArray(safeModel.lanes) ? safeModel.lanes : [];
    var lanes = [];
    var laneIndexById = Object.create(null);
    var opponentIdSet = Object.create(null);

    for (var li = 0; li < Math.min(rawLanes.length, 5); li++) {
      var rl = rawLanes[li] || {};
      var lid = rl.id || (li === 0 ? 'self' : 'enemy-' + li);
      lanes.push({
        index: li,
        id: lid,
        label: rl.label || (li === 0 ? '本人' : '对手 ' + li),
        weapon: rl.weapon || '',
        weaponIcon: rl.weaponIcon || null,
        portraitIcon: rl.portraitIcon || null,
        badges: Array.isArray(rl.badges) ? rl.badges : [],
        badgeStatus: rl.badgeStatus || 'unknown',
        kills: Number(rl.kills) || 0,
        deaths: Number(rl.deaths) || 0,
        tags: Array.isArray(rl.tags) ? rl.tags : [],
        baseFrac: LANE_FRACS[li] != null ? LANE_FRACS[li] : 0.14 + li * 0.19
      });
      laneIndexById[lid] = li;
      if (li > 0) opponentIdSet[lid] = true;
    }

    while (lanes.length < 5) {
      var idx = lanes.length;
      var fid = idx === 0 ? 'self' : 'enemy-' + idx;
      lanes.push({
        index: idx,
        id: fid,
        label: idx === 0 ? '本人' : '对手 ' + idx,
        weapon: '',
        kills: 0,
        deaths: 0,
        tags: [],
        baseFrac: LANE_FRACS[idx]
      });
      laneIndexById[fid] = idx;
      if (idx > 0) opponentIdSet[fid] = true;
    }

    var selfId = lanes[0].id;

    // Normalize events strictly from model evidence (zero guessed opponents)
    var rawEvents = Array.isArray(safeModel.events) ? safeModel.events : [];
    var events = [];
    var eventByIndex = Object.create(null);

    for (var ei = 0; ei < rawEvents.length; ei++) {
      var re = rawEvents[ei];
      if (!re) continue;
      var evIndex = re.index != null ? Number(re.index) : ei;
      var at = clamp(Number(re.at) || 0, 0, duration);
      var kind = String(re.kind || '').toLowerCase();
      var isWipeAlly = kind === 'wipe_ally';
      var isWipeEnemy = kind === 'wipe_enemy';
      var isWipe = isWipeAlly || isWipeEnemy || kind.indexOf('wipe') === 0;
      var isKill = kind === 'kill';
      var isDeath = !isKill && !isWipe;
      var hasRealOpp = Boolean(
        (isKill || kind === 'death') &&
        !re.environment &&
        typeof re.opponent === 'string' &&
        opponentIdSet[re.opponent]
      );
      var oppId = hasRealOpp ? re.opponent : null;
      var oppLane = hasRealOpp ? laneIndexById[oppId] : -1;
      var tags = Array.isArray(re.tags) ? re.tags.slice() : [];

      var ev = {
        index: evIndex,
        rawOrder: ei,
        at: at,
        kind: kind,
        isKill: isKill,
        isDeath: isDeath,
        isWipe: isWipe,
        isWipeAlly: isWipeAlly,
        isWipeEnemy: isWipeEnemy,
        environment: Boolean(re.environment),
        opponent: oppId,
        oppLane: oppLane,
        label: re.label || '',
        tags: tags,
        isTrade: false,
        tradePartner: Number.isInteger(re.tradePartner) ? re.tradePartner : -1,
        tradeRole: 0,
        coSlot: 0,
        coCount: 1,
        coOffsetFrac: 0,
        meetFrac: lanes[0].baseFrac,
        nexusFrac: null,
        groupId: -1
      };

      events.push(ev);
      eventByIndex[evIndex] = ev;
    }
    for (var pei = 0; pei < events.length; pei++) {
      var pairedEvent = events[pei];
      var partner = eventByIndex[pairedEvent.tradePartner];
      if (partner && partner.tradePartner === pairedEvent.index && pairedEvent.opponent &&
          partner.opponent === pairedEvent.opponent && partner.isDeath !== pairedEvent.isDeath) {
        pairedEvent.isTrade = true;
        pairedEvent.tradeRole = pairedEvent.index < partner.index ? -1 : 1;
      }
    }

    events.sort(function (a, b) {
      if (a.at !== b.at) return a.at - b.at;
      if (a.oppLane !== b.oppLane) return a.oppLane - b.oppLane;
      return a.index - b.index;
    });

    // Resolve groups from model.groups
    var rawGroups = Array.isArray(safeModel.groups) ? safeModel.groups : [];
    var assignedEventMap = Object.create(null);
    var normalizedGroups = [];

    for (var gi = 0; gi < rawGroups.length; gi++) {
      var rg = rawGroups[gi];
      if (!rg) continue;
      var gEvs = [];
      if (Array.isArray(rg.events)) {
        for (var ge = 0; ge < rg.events.length; ge++) {
          var item = rg.events[ge];
          var resolved = null;
          if (typeof item === 'number') {
            resolved = eventByIndex[item] || null;
          } else if (item && item.index != null) {
            resolved = eventByIndex[Number(item.index)] || null;
          }
          if (resolved) {
            gEvs.push(resolved);
            assignedEventMap[resolved.index] = true;
          }
        }
      }
      if (gEvs.length === 0) continue;
      gEvs.sort(function (a, b) {
        if (a.at !== b.at) return a.at - b.at;
        if (a.oppLane !== b.oppLane) return a.oppLane - b.oppLane;
        return a.index - b.index;
      });
      var gid = rg.id != null ? Number(rg.id) : gi;
      for (var k = 0; k < gEvs.length; k++) gEvs[k].groupId = gid;
      normalizedGroups.push({
        id: gid,
        start: Number.isFinite(Number(rg.start)) ? Number(rg.start) : gEvs[0].at - 1.9,
        end: Number.isFinite(Number(rg.end)) ? Number(rg.end) : gEvs[gEvs.length - 1].at + 1.8,
        firstAt: Number.isFinite(Number(rg.firstAt)) ? Number(rg.firstAt) : gEvs[0].at,
        lastAt: Number.isFinite(Number(rg.lastAt)) ? Number(rg.lastAt) : gEvs[gEvs.length - 1].at,
        events: gEvs,
        trade: Boolean(rg.trade),
        wipe: Boolean(rg.wipe)
      });
    }

    var nextSynthId = 10000;
    for (var ue = 0; ue < events.length; ue++) {
      var uev = events[ue];
      if (!assignedEventMap[uev.index]) {
        var sgid = nextSynthId++;
        uev.groupId = sgid;
        normalizedGroups.push({
          id: sgid,
          start: Math.max(0, uev.at - 1.9),
          end: Math.min(duration, uev.at + 1.8),
          firstAt: uev.at,
          lastAt: uev.at,
          events: [uev],
          trade: uev.isTrade,
          wipe: uev.isWipe
        });
      }
    }
    normalizedGroups.sort(function (a, b) { return a.firstAt - b.firstAt; });

    var realEvents = [];
    var soloSelfEvents = [];
    var wipeEvents = [];
    var laneEventLists = safeModel.laneEventTimes ? null : [[], [], [], [], []];

    for (var ri = 0; ri < events.length; ri++) {
      var cev = events[ri];
      if (cev.isWipe) {
        cev.meetFrac = 0.032;
        wipeEvents.push(cev);
      } else if (cev.opponent) {
        realEvents.push(cev);
        if (laneEventLists && cev.oppLane >= 1 && cev.oppLane <= 4) {
          laneEventLists[cev.oppLane].push(cev.at);
        }
      } else {
        cev.meetFrac = lanes[0].baseFrac + (cev.isKill ? -0.0364 : 0.052);
        soloSelfEvents.push(cev);
      }
    }

    var laneEventTimes = [];
    for (var lti = 0; laneEventLists && lti < 5; lti++) {
      laneEventTimes.push(new Float64Array(laneEventLists[lti]));
    }

    // Separate simultaneous multi-opponent events (<= 0.18s)
    var clusterIdx = 0;
    while (clusterIdx < realEvents.length) {
      var cluster = [realEvents[clusterIdx]];
      var cEnd = clusterIdx + 1;
      while (cEnd < realEvents.length && (realEvents[cEnd].at - cluster[0].at) <= 0.18) {
        cluster.push(realEvents[cEnd]);
        cEnd++;
      }

      var sumOppFrac = 0;
      for (var ci = 0; ci < cluster.length; ci++) {
        sumOppFrac += lanes[cluster[ci].oppLane].baseFrac;
      }
      var avgOppFrac = sumOppFrac / cluster.length;
      var nexusFrac = clamp(lerp(lanes[0].baseFrac, avgOppFrac, 0.56), 0.22, 0.78);

      if (cluster.length === 1) {
        cluster[0].coSlot = 0;
        cluster[0].coCount = 1;
        cluster[0].coOffsetFrac = 0;
        cluster[0].meetFrac = nexusFrac;
        cluster[0].nexusFrac = nexusFrac;
      } else {
        cluster.sort(function (a, b) {
          if (a.oppLane !== b.oppLane) return a.oppLane - b.oppLane;
          return a.index - b.index;
        });
        var halfSpread = cluster.length === 2 ? 0.042 : 0.037;
        for (var cj = 0; cj < cluster.length; cj++) {
          var offset = (cj - (cluster.length - 1) * 0.5) * halfSpread * 2;
          cluster[cj].coSlot = cj;
          cluster[cj].coCount = cluster.length;
          cluster[cj].coOffsetFrac = offset;
          cluster[cj].meetFrac = clamp(nexusFrac + offset, 0.16, 0.86);
          cluster[cj].nexusFrac = nexusFrac;
        }
      }
      clusterIdx = cEnd;
    }

    for (var ti2 = 0; ti2 < realEvents.length; ti2++) {
      var tev = realEvents[ti2];
      if (tev.isTrade && tev.tradePartner >= 0 && tev.coCount === 1) {
        var partner2 = eventByIndex[tev.tradePartner];
        if (partner2 && partner2.coCount === 1 && Math.abs(partner2.at - tev.at) <= 0.65) {
          var avgMeet = 0.5 * (tev.nexusFrac + partner2.nexusFrac);
          tev.meetFrac = clamp(avgMeet + (tev.tradeRole < 0 ? -0.026 : 0.026), 0.18, 0.82);
          tev.nexusFrac = avgMeet;
        }
      }
    }

    // Build Orbit Episodes ONLY for groups containing real opponent engagements
    var episodes = [];
    for (var eg = 0; eg < normalizedGroups.length; eg++) {
      var ng = normalizedGroups[eg];
      var epReal = [];
      for (var ee = 0; ee < ng.events.length; ee++) {
        if (ng.events[ee].opponent) epReal.push(ng.events[ee]);
      }
      if (epReal.length === 0) continue;

      epReal.sort(function (a, b) {
        if (a.at !== b.at) return a.at - b.at;
        if (a.oppLane !== b.oppLane) return a.oppLane - b.oppLane;
        return a.index - b.index;
      });

      var tFirst = epReal[0].at;
      var tLast = epReal[epReal.length - 1].at;
      var leadIn = clamp(tFirst - ng.start, 1.55, 2.55);
      var leadOut = clamp(ng.end - tLast, 1.50, 2.10);

      var oppSet = Object.create(null);
      var oppLanes = [];
      for (var oe = 0; oe < epReal.length; oe++) {
        var ol = epReal[oe].oppLane;
        if (!oppSet[ol]) {
          oppSet[ol] = true;
          oppLanes.push(ol);
        }
      }
      oppLanes.sort(function (a, b) { return a - b; });

      episodes.push({
        id: ng.id,
        events: epReal,
        oppLanes: oppLanes,
        tFirst: tFirst,
        tLast: tLast,
        start: Math.max(0, tFirst - leadIn),
        end: Math.min(duration, tLast + leadOut),
        trade: ng.trade,
        chirality: (epReal[0].index % 2 === 0 ? 1 : -1)
      });
    }

    for (var p = 0; p < episodes.length - 1; p++) {
      var epA = episodes[p];
      var epB = episodes[p + 1];
      if (epA.end > epB.start) {
        var mid = 0.5 * (epA.tLast + epB.tFirst);
        epA.end = Math.max(epA.tLast + 0.22, Math.min(epA.end, mid - 0.04));
        epB.start = Math.min(epB.tFirst - 0.22, Math.max(epB.start, mid + 0.04));
      }
    }

    for (var epi = 0; epi < episodes.length; epi++) {
      compileEpisodePhysics(episodes[epi], lanes, duration);
    }

    var soloDips = [];
    for (var sdi = 0; sdi < soloSelfEvents.length; sdi++) {
      var sdev = soloSelfEvents[sdi];
      soloDips.push({
        event: sdev,
        at: sdev.at,
        start: Math.max(0, sdev.at - 0.45),
        shatterEnd: Math.min(duration, sdev.at + 0.85),
        end: Math.min(duration, sdev.at + 1.70)
      });
    }

    var featureByEvent = Object.create(null);
    if (Array.isArray(safeModel.features)) {
      for (var fi = 0; fi < safeModel.features.length; fi++) {
        var feat = safeModel.features[fi];
        if (feat && feat.event != null) {
          featureByEvent[Number(feat.event)] = feat;
        }
      }
    }

    // Precompute merged active intervals for instant idle-tile detection
    var actRanges = [];
    for (var ai = 0; ai < episodes.length; ai++) {
      actRanges.push([episodes[ai].start, episodes[ai].end]);
    }
    for (var di = 0; di < soloDips.length; di++) {
      actRanges.push([soloDips[di].start, soloDips[di].end]);
    }
    for (var evi = 0; evi < events.length; evi++) {
      if (events[evi].oppLane >= 1) {
        actRanges.push([events[evi].at - ENERGY_LEAD_IN, events[evi].at + ENERGY_LEAD_OUT]);
      }
    }
    actRanges.sort(function (a, b) { return a[0] - b[0]; });
    var activeRanges = [];
    for (var ar = 0; ar < actRanges.length; ar++) {
      var rng = actRanges[ar];
      if (activeRanges.length === 0 || rng[0] > activeRanges[activeRanges.length - 1][1] + 0.05) {
        activeRanges.push([rng[0], rng[1]]);
      } else {
        activeRanges[activeRanges.length - 1][1] = Math.max(activeRanges[activeRanges.length - 1][1], rng[1]);
      }
    }

    var scoreTimeline = safeModel.scoreTimeline ||
      (global.CometScore && typeof global.CometScore.normalizeTimeline === 'function'
        ? global.CometScore.normalizeTimeline(safeModel)
        : null);

    return {
      duration: duration,
      lanes: lanes,
      selfId: selfId,
      laneIndexById: laneIndexById,
      opponentIdSet: opponentIdSet,
      events: events,
      eventByIndex: eventByIndex,
      laneEventTimes: safeModel.laneEventTimes || laneEventTimes,
      duelOutcomes: buildDuelOutcomes(events),
      wipeEvents: wipeEvents,
      episodes: episodes,
      groups: normalizedGroups,
      soloDips: soloDips,
      activeRanges: activeRanges,
      featureByEvent: featureByEvent,
      scoreTimeline: scoreTimeline
    };
  }

  function rangeHasActivity(data, t0, t1) {
    var ranges = data.activeRanges;
    if (!ranges || ranges.length === 0) return false;
    var lo = 0;
    var hi = ranges.length - 1;
    while (lo <= hi) {
      var mid = (lo + hi) >> 1;
      var r = ranges[mid];
      if (r[1] < t0) lo = mid + 1;
      else if (r[0] > t1) hi = mid - 1;
      else return true;
    }
    return false;
  }

  function compileEpisodePhysics(ep, lanes, duration) {
    var eventsByLane = [[], [], [], [], []];
    var i, ev;
    for (i = 0; i < ep.events.length; i++) {
      ev = ep.events[i];
      eventsByLane[0].push(ev);
      if (ev.oppLane >= 1 && ev.oppLane <= 4) {
        eventsByLane[ev.oppLane].push(ev);
      }
    }

    var laneTracks = [null, null, null, null, null];
    var approachWindows = [];

    for (var l = 1; l <= 4; l++) {
      var lEvs = eventsByLane[l];
      if (lEvs.length === 0) continue;

      var baseFrac = lanes[l].baseFrac;
      var firstEv = lEvs[0];
      var lastEv = lEvs[lEvs.length - 1];

      var oppLeadIn = firstEv.coCount >= 2 ? 2.25 : 2.00;
      var oppLeadOut = 1.75;
      var lStart = Math.max(ep.start, firstEv.at - oppLeadIn);
      var lEnd = Math.min(ep.end, lastEv.at + oppLeadOut);
      if (lStart >= firstEv.at - 0.18) lStart = Math.max(0, firstEv.at - 0.28);
      if (lEnd <= lastEv.at + 0.18) lEnd = Math.min(duration, lastEv.at + 0.32);

      var oppLost = lastEv.isKill || lastEv.isTrade;
      var oppTraded = lastEv.isTrade;
      for (var k = 0; k < lEvs.length; k++) {
        if (lastEv.at - lEvs[k].at <= 0.78) {
          if (lEvs[k].isKill || lEvs[k].isTrade) oppLost = true;
          if (lEvs[k].isTrade) oppTraded = true;
        }
      }

      var knots = [];
      pushKnotSafe(knots, lStart, baseFrac, true);

      var firstNexus = firstEv.nexusFrac != null ? firstEv.nexusFrac : firstEv.meetFrac;
      if (firstEv.at - lStart >= 0.65) {
        var tCapO = lerp(lStart, firstEv.at, 0.34);
        var yCapO = lerp(baseFrac, firstNexus, 0.80);
        pushKnotSafe(knots, tCapO, yCapO, false);
      }

      for (var ke = 0; ke < lEvs.length; ke++) {
        var kev = lEvs[ke];
        pushKnotSafe(knots, kev.at, kev.meetFrac, false);
      }

      var outroDur = Math.max(0.26, lEnd - lastEv.at);
      var shatterEnd = lastEv.at + outroDur * 0.48;
      if (oppLost) {
        var recoilDelta = oppTraded ? 0.068 : (baseFrac >= lastEv.meetFrac ? 0.052 : 0.038);
        var recoilY = clamp(lastEv.meetFrac + recoilDelta, 0.16, 0.945);
        pushKnotSafe(knots, lastEv.at + outroDur * 0.34, recoilY, false);
      } else {
        var surgeY = clamp(lerp(lastEv.meetFrac, baseFrac, 0.24) - 0.022, 0.14, 0.92);
        pushKnotSafe(knots, lastEv.at + outroDur * 0.30, surgeY, false);
      }
      pushKnotSafe(knots, lEnd, baseFrac, true);

      for (var ae = 0; ae < lEvs.length; ae++) {
        var aev = lEvs[ae];
        var prevT = ae === 0 ? lStart : lEvs[ae - 1].at;
        if (aev.at - prevT >= 0.34) {
          approachWindows.push({
            oppLane: l,
            tIn: prevT,
            tHit: aev.at,
            ev: aev,
            baseSep: Math.abs(baseFrac - lanes[0].baseFrac)
          });
        }
      }

      laneTracks[l] = {
        lane: l,
        start: lStart,
        end: lEnd,
        firstAt: firstEv.at,
        lastAt: lastEv.at,
        shatterEnd: shatterEnd,
        lost: oppLost,
        traded: oppTraded,
        events: lEvs,
        spline: buildHermiteSpline(knots)
      };
    }

    for (var wi = 0; wi < approachWindows.length; wi++) {
      var aw = approachWindows[wi];
      var midT = lerp(aw.tIn, aw.tHit, 0.58);
      var concurrent = [];
      for (var wj = 0; wj < approachWindows.length; wj++) {
        var bw = approachWindows[wj];
        if (midT >= bw.tIn && midT <= bw.tHit) {
          if (concurrent.indexOf(bw.oppLane) === -1) concurrent.push(bw.oppLane);
        }
      }
      concurrent.sort(function (a, b) { return a - b; });
      aw.bodyCount = 1 + concurrent.length;
      aw.rank = Math.max(0, concurrent.indexOf(aw.oppLane));
    }

    var selfEvs = eventsByLane[0];
    var selfBase = lanes[0].baseFrac;
    var selfFirst = selfEvs[0];
    var selfLast = selfEvs[selfEvs.length - 1];
    var selfLost = selfLast.isDeath || selfLast.isTrade;
    var selfTraded = selfLast.isTrade;
    for (var sk = 0; sk < selfEvs.length; sk++) {
      if (selfLast.at - selfEvs[sk].at <= 0.78) {
        if (selfEvs[sk].isDeath || selfEvs[sk].isTrade) selfLost = true;
        if (selfEvs[sk].isTrade) selfTraded = true;
      }
    }

    var selfClusters = [];
    var si = 0;
    while (si < selfEvs.length) {
      var cur = selfEvs[si];
      var targetY = cur.coCount >= 2 && cur.nexusFrac != null ? cur.nexusFrac : cur.meetFrac;
      var tStamp = cur.at;
      var sj = si + 1;
      while (sj < selfEvs.length && Math.abs(selfEvs[sj].at - tStamp) <= 0.03) {
        sj++;
      }
      selfClusters.push({
        t: tStamp,
        y: targetY,
        nexusY: cur.nexusFrac != null ? cur.nexusFrac : targetY,
        ev: cur
      });
      si = sj;
    }

    var selfKnots = [];
    pushKnotSafe(selfKnots, ep.start, selfBase, true);

    if (selfClusters.length > 0 && selfClusters[0].t - ep.start >= 0.65) {
      pushKnotSafe(
        selfKnots,
        lerp(ep.start, selfClusters[0].t, 0.34),
        lerp(selfBase, selfClusters[0].nexusY, 0.80),
        false
      );
    }

    for (var ci = 0; ci < selfClusters.length; ci++) {
      var cl = selfClusters[ci];
      pushKnotSafe(selfKnots, cl.t, cl.y, false);

      if (ci < selfClusters.length - 1) {
        var nextCl = selfClusters[ci + 1];
        var gap = nextCl.t - cl.t;
        if (gap >= 1.50) {
          var tMid1 = cl.t + Math.min(0.62, gap * 0.24);
          var yMid1 = clamp(lerp(cl.y, nextCl.nexusY, 0.28) - 0.014, 0.11, 0.84);
          pushKnotSafe(selfKnots, tMid1, yMid1, false);

          var tCapNext = nextCl.t - Math.min(1.25, gap * 0.44);
          if (tCapNext > tMid1 + 0.18) {
            var yCapNext = lerp(yMid1, nextCl.nexusY, 0.82);
            pushKnotSafe(selfKnots, tCapNext, yCapNext, false);
          }
        }
      }
    }

    var selfOutro = Math.max(0.26, ep.end - selfLast.at);
    var selfShatterEnd = selfLast.at + selfOutro * 0.48;
    var lastSelfY = selfKnots[selfKnots.length - 1].y;
    if (selfLost) {
      var recoilSelfY = selfTraded
        ? clamp(lastSelfY - 0.068, 0.10, 0.86)
        : clamp(lastSelfY + 0.058, 0.16, 0.90);
      pushKnotSafe(selfKnots, selfLast.at + selfOutro * 0.34, recoilSelfY, false);
    } else {
      var liftY = clamp(lerp(lastSelfY, selfBase, 0.32) - 0.020, 0.09, 0.86);
      pushKnotSafe(selfKnots, selfLast.at + selfOutro * 0.30, liftY, false);
    }
    pushKnotSafe(selfKnots, ep.end, selfBase, true);

    laneTracks[0] = {
      lane: 0,
      start: ep.start,
      end: ep.end,
      firstAt: selfFirst.at,
      lastAt: selfLast.at,
      shatterEnd: selfShatterEnd,
      lost: selfLost,
      traded: selfTraded,
      events: selfEvs,
      spline: buildHermiteSpline(selfKnots)
    };

    ep.laneTracks = laneTracks;
    ep.approachWindows = approachWindows;
    ep.maxBodies = 1 + ep.oppLanes.length;
  }

  function projectBraid(episode, laneIndex, t, guideY, detail) {
    var wins = episode && episode.approachWindows;
    if (!wins || !wins.length) return null;

    var isSelf = laneIndex === 0;
    var best = null;
    var targetHit = Infinity;

    for (var i = 0; i < wins.length; i++) {
      var w = wins[i];
      if (!w || !w.ev || !(w.tHit > w.tIn)) continue;
      if (!isSelf && w.oppLane !== laneIndex) continue;
      if (t > w.tIn && t < w.tHit && w.tHit < targetHit) {
        targetHit = w.tHit;
        best = w;
      }
    }
    if (!best) return null;

    var waveIn = best.tIn;
    var waveHit = best.tHit;
    var selfIn = best.tIn;
    var prevHit = -Infinity;
    var waveBodies = best.bodyCount;
    var axisSum = 0;
    var waveCount = 0;

    for (var j = 0; j < wins.length; j++) {
      var w2 = wins[j];
      if (!w2 || !w2.ev || !(w2.tHit > w2.tIn)) continue;
      if (Math.abs(w2.tHit - targetHit) <= 1e-3) {
        if (w2.tIn < waveIn) waveIn = w2.tIn;
        if (w2.tHit > waveHit) waveHit = w2.tHit;
        waveBodies = Math.max(waveBodies, w2.bodyCount);
        var c = w2.ev.nexusFrac != null ? w2.ev.nexusFrac : w2.ev.meetFrac;
        if (Number.isFinite(c)) {
          axisSum += c;
          waveCount++;
        }
        if ((isSelf || w2.oppLane === laneIndex) && w2.tIn < selfIn) {
          selfIn = w2.tIn;
        }
      } else if ((isSelf || w2.oppLane === laneIndex) && w2.tHit < targetHit - 1e-3) {
        if (w2.tHit > prevHit) prevHit = w2.tHit;
      }
    }

    if (waveCount + 1 > waveBodies) waveBodies = waveCount + 1;
    var bodies = clamp(waveBodies, 2, 5);
    var effIn = prevHit > selfIn ? prevHit : selfIn;
    var effSpan = best.tHit - effIn;
    if (!(effSpan > 1e-6) || t <= effIn || t >= best.tHit) {
      return { dy: 0, z: 0, strength: 0, bodies: bodies };
    }

    var d = Number.isFinite(detail) ? clamp(detail, 0, 1) : 1;
    var uSelf = (t - effIn) / effSpan;
    var waveSpan = waveHit - waveIn;
    var uWave = waveSpan > 1e-6 ? Math.min(1, Math.max(0, (t - waveIn) / waveSpan)) : uSelf;

    var pInT = uSelf < 0.24 ? uSelf / 0.24 : 1;
    var pOutT = uSelf > 0.80 ? (1 - uSelf) / 0.20 : 1;
    var pull = pInT * pInT * (3 - 2 * pInT) * (pOutT * pOutT * (3 - 2 * pOutT)) * (0.96 + 0.04 * d);

    var rInT = uSelf < 0.30 ? uSelf / 0.30 : 1;
    var rIn = rInT * rInT * rInT * (10 + rInT * (-15 + 6 * rInT));
    var rOutT = uSelf > 0.68 ? (1 - uSelf) / 0.32 : 1;
    var rOut = rOutT * Math.sqrt(rOutT) * (2.5 - 1.5 * rOutT);
    var spanGain = effSpan >= 0.9 ? 1 : 0.35 + 0.65 * (effSpan / 0.9);
    var rEnv = rIn * rOut * (1 - 0.08 * uSelf) * spanGain;

    var sInT = uSelf < 0.22 ? uSelf / 0.22 : 1;
    var sOutT = uSelf > 0.78 ? (1 - uSelf) / 0.22 : 1;
    var sEnv = sInT * sInT * (3 - 2 * sInT) * (sOutT * sOutT * (3 - 2 * sOutT));

    var axisY = waveCount > 0 ? axisSum / waveCount : guideY;
    var headroom = Math.max(0.028, Math.min(axisY, 1 - axisY) - 0.032);
    var rawR = (0.072 + 0.012 * (bodies - 2)) * (0.62 + 0.38 * d);
    var radius = rawR < headroom ? rawR : headroom;

    var spanScale = 0.82 + 0.22 * Math.min(1, Math.max(0, (waveSpan - 0.8) / 2.2));
    var turns = (0.86 + 0.68 * d - 0.04 * (bodies - 2)) * spanScale;
    var chir = episode.chirality < 0 ? -1 : 1;
    var slot = isSelf ? 0 : (best.rank + 1) % bodies;
    var phaseProg = uWave * (0.72 + 0.28 * uWave);
    var phi = chir * (0.35 + TWO_PI * (turns * phaseProg + slot / bodies));

    var sn = Math.sin(phi);
    var cs = Math.cos(phi);
    var zRaw = cs * rEnv * (0.84 + 0.16 * d);
    var z = clamp(zRaw, -1, 1);

    var ellip = 1 + 0.14 * d * cs * cs;
    var persp = 1 / (1 - 0.16 * d * z);
    var dy = (axisY - guideY) * pull + radius * rEnv * sn * ellip * persp;
    var strength = sEnv * (0.58 + 0.42 * d);

    return { dy: dy, z: z, strength: strength, bodies: bodies };
  }

  function evalLaneAtTime(data, laneIdx, t, detailFactor) {
    var baseFrac = data.lanes[laneIdx].baseFrac;

    if (laneIdx === 0 && data.soloDips.length > 0) {
      for (var di = 0; di < data.soloDips.length; di++) {
        var dip = data.soloDips[di];
        if (t >= dip.start && t <= dip.end) {
          var dy = 0;
          var st = 'approach';
          var prog = 0;
          if (t < dip.at) {
            var u1 = smoothstep((t - dip.start) / Math.max(0.05, dip.at - dip.start));
            dy = 0.052 * u1;
            st = 'approach';
          } else if (t <= dip.shatterEnd) {
            var u2 = (t - dip.at) / Math.max(0.05, dip.shatterEnd - dip.at);
            dy = 0.052 + 0.024 * Math.sin(u2 * HALF_PI);
            st = dip.event.isKill ? 'victory' : 'shatter';
            prog = u2;
          } else {
            var u3 = smootherstep((t - dip.shatterEnd) / Math.max(0.05, dip.end - dip.shatterEnd));
            dy = 0.076 * (1 - u3);
            st = 'recover';
            prog = u3;
          }
          return {
            yFrac: clamp(baseFrac + dy * (dip.event.isKill ? -0.7 : 1), 0.06, 0.95),
            z: dip.event.isKill ? 0.4 : (st === 'shatter' ? -0.45 : -0.15),
            state: st,
            stateProgress: prog,
            inOrbit: false,
            orbitStrength: 0,
            bodyCount: 1,
            episodeId: -1
          };
        }
      }
    }

    var eps = data.episodes;
    var lo = 0;
    var hi = eps.length - 1;
    var ep = null;
    while (lo <= hi) {
      var mid = (lo + hi) >> 1;
      var cand = eps[mid];
      if (t < cand.start) hi = mid - 1;
      else if (t > cand.end) lo = mid + 1;
      else {
        ep = cand;
        break;
      }
    }

    if (!ep) {
      return {
        yFrac: baseFrac,
        z: 0,
        state: 'idle',
        stateProgress: 0,
        inOrbit: false,
        orbitStrength: 0,
        bodyCount: 1,
        episodeId: -1
      };
    }

    var track = ep.laneTracks[laneIdx];
    if (!track || t < track.start || t > track.end) {
      return {
        yFrac: baseFrac,
        z: 0,
        state: 'idle',
        stateProgress: 0,
        inOrbit: false,
        orbitStrength: 0,
        bodyCount: 1,
        episodeId: -1
      };
    }

    var guideY = track.spline.evalY(t);
    var braid = projectBraid(ep, laneIdx, t, guideY, detailFactor);
    var dyOrbit = braid ? braid.dy : 0;
    var zOrbit = braid ? braid.z : 0;
    var orbitEnv = braid ? braid.strength : 0;
    var maxBody = braid ? braid.bodies : 1;

    var lEvents = track.events;
    var pinch = 1;
    var impactZBias = 0;
    for (var ei = 0; ei < lEvents.length; ei++) {
      var lev = lEvents[ei];
      var dt = Math.abs(t - lev.at);
      if (dt < 0.24) {
        var p = smoothstep(dt / 0.24);
        if (p < pinch) pinch = p;
      }
      if (dt < 0.42) {
        var g = Math.exp(-((dt * dt) / 0.040));
        if (lev.isTrade) {
          var tradeSign = (laneIdx === 0) ? (lev.isKill ? 0.36 : -0.36) : (lev.isDeath ? 0.36 : -0.36);
          impactZBias += tradeSign * g;
        } else {
          var isWinner = (laneIdx === 0 && lev.isKill) || (laneIdx === lev.oppLane && lev.isDeath);
          impactZBias += (isWinner ? 0.88 : -0.68) * g;
        }
      }
    }

    dyOrbit *= pinch;

    var state = 'approach';
    var stateProgress = 0;

    if (t >= track.lastAt) {
      if (track.lost) {
        if (t <= track.shatterEnd) {
          state = 'shatter';
          stateProgress = clamp((t - track.lastAt) / Math.max(0.05, track.shatterEnd - track.lastAt), 0, 1);
          zOrbit = lerp(zOrbit, -0.54, smoothstep(stateProgress));
        } else {
          state = 'recover';
          stateProgress = clamp((t - track.shatterEnd) / Math.max(0.05, track.end - track.shatterEnd), 0, 1);
          zOrbit = lerp(-0.30, 0, smootherstep(stateProgress));
        }
      } else {
        state = 'victory';
        stateProgress = clamp((t - track.lastAt) / Math.max(0.05, track.end - track.lastAt), 0, 1);
        zOrbit = lerp(0.58, 0, smootherstep(stateProgress));
      }
    } else if (laneIdx === 0 && t > track.firstAt) {
      for (var mi = lEvents.length - 1; mi >= 0; mi--) {
        var mev = lEvents[mi];
        if (t >= mev.at) {
          var since = t - mev.at;
          if (mev.isDeath && since < 0.32) {
            state = 'shatter';
            stateProgress = clamp(since / 0.32, 0, 1);
          } else if (mev.isKill && since < 0.95 && orbitEnv < 0.25) {
            state = 'victory';
            stateProgress = clamp(since / 0.95, 0, 1);
          }
          break;
        }
      }
    }

    var finalZ = clamp(zOrbit + impactZBias, -1, 1);
    var finalY = clamp(guideY + dyOrbit, 0.06, 0.955);

    return {
      yFrac: finalY,
      z: finalZ,
      state: state,
      stateProgress: stateProgress,
      inOrbit: orbitEnv > 0.025 || Math.abs(finalY - baseFrac) > 0.004,
      orbitStrength: orbitEnv,
      bodyCount: maxBody,
      episodeId: ep.id
    };
  }

  // ---------------- Responsive Layout & World-Anchored Tile Geometry ----------------

  function computeLayout(hostWidth) {
    var w = Math.max(280, Math.round(hostWidth || 640));
    var isNarrow = w < 480;
    var isMedium = w >= 480 && w < 680;
    var h = isNarrow ? 336 : (isMedium ? 356 : 376);
    var leftGutter = isNarrow ? Math.round(clamp(w * 0.29, 100, 126)) : (isMedium ? 138 : 158);
    var rightPad = isNarrow ? 12 : 20;
    var topPad = isNarrow ? 43 : 44;
    var bottomPad = isNarrow ? 14 : (isMedium ? 15 : 16);
    var stageTop = topPad + 12;
    var stageBottom = h - bottomPad;
    var stageH = Math.max(160, stageBottom - stageTop);
    var plotLeft = leftGutter + (isNarrow ? 6 : 10);
    var plotRight = w - rightPad;
    var plotW = Math.max(120, plotRight - plotLeft);

    return {
      width: w,
      height: h,
      isNarrow: isNarrow,
      isMedium: isMedium,
      leftGutter: leftGutter,
      topPad: topPad,
      bottomPad: bottomPad,
      stageTop: stageTop,
      stageBottom: stageBottom,
      stageH: stageH,
      plotLeft: plotLeft,
      plotRight: plotRight,
      plotW: plotW
    };
  }

  function buildAdaptiveTimeMesh(data, start, end, pxPerSec) {
    var span = Math.max(0.05, end - start);
    var activeStep = clamp(2.2 / Math.max(0.2, pxPerSec), 0.032, 0.14);
    var idleStep = Math.max(span / 8, 2.5);

    var intervals = [];
    var i;
    for (i = 0; i < data.episodes.length; i++) {
      var ep = data.episodes[i];
      if (ep.end >= start && ep.start <= end) {
        intervals.push([Math.max(start, ep.start), Math.min(end, ep.end)]);
      }
    }
    for (i = 0; i < data.soloDips.length; i++) {
      var dip = data.soloDips[i];
      if (dip.end >= start && dip.start <= end) {
        intervals.push([Math.max(start, dip.start), Math.min(end, dip.end)]);
      }
    }
    for (i = 0; i < data.events.length; i++) {
      var eev = data.events[i];
      if (eev.oppLane >= 1) {
        var e0 = eev.at - ENERGY_LEAD_IN;
        var e1 = eev.at + ENERGY_LEAD_OUT;
        if (e1 >= start && e0 <= end) {
          intervals.push([Math.max(start, e0), Math.min(end, e1)]);
        }
      }
    }
    intervals.sort(function (a, b) { return a[0] - b[0]; });

    var merged = [];
    for (i = 0; i < intervals.length; i++) {
      var iv = intervals[i];
      if (merged.length === 0 || iv[0] > merged[merged.length - 1][1] + 0.05) {
        merged.push([iv[0], iv[1]]);
      } else {
        merged[merged.length - 1][1] = Math.max(merged[merged.length - 1][1], iv[1]);
      }
    }

    var times = [start];
    var cursor = start;

    function pushSegment(a, b, step) {
      if (b <= a + 1e-5) return;
      var steps = Math.max(1, Math.ceil((b - a) / step));
      for (var s = 1; s <= steps; s++) {
        times.push(a + (b - a) * (s / steps));
      }
    }

    for (i = 0; i < merged.length; i++) {
      var seg = merged[i];
      if (seg[0] > cursor) pushSegment(cursor, seg[0], idleStep);
      pushSegment(seg[0], seg[1], activeStep);
      cursor = seg[1];
    }
    if (cursor < end) pushSegment(cursor, end, idleStep);

    for (i = 0; i < data.events.length; i++) {
      var ev = data.events[i];
      if (ev.at > start && ev.at < end) times.push(ev.at);
      if (ev.oppLane >= 1) {
        var eAnchors = [
          ev.at - ENERGY_LEAD_IN,
          ev.at - ENERGY_PEAK_BEFORE,
          ev.at + ENERGY_HOLD_AFTER,
          ev.at + ENERGY_LEAD_OUT
        ];
        for (var eai = 0; eai < eAnchors.length; eai++) {
          if (eAnchors[eai] > start && eAnchors[eai] < end) times.push(eAnchors[eai]);
        }
      }
    }

    times.sort(function (a, b) { return a - b; });
    var dedup = [times[0]];
    for (i = 1; i < times.length; i++) {
      if (times[i] - dedup[dedup.length - 1] > 0.004) {
        dedup.push(times[i]);
      }
    }
    if (dedup[dedup.length - 1] < end - 1e-4) dedup.push(end);
    else dedup[dedup.length - 1] = end;

    return new Float64Array(dedup);
  }

  function buildWorldTileGeometry(data, layout, tStart, tEnd, pxPerSec) {
    var detailFactor = clamp((pxPerSec - 4.0) / 26.0, 0, 1);
    var times = buildAdaptiveTimeMesh(data, tStart, tEnd, pxPerSec);
    var n = times.length;
    var xs = new Float32Array(n);
    var laneY = [];
    var laneZ = [];
    var laneState = [];
    var laneProg = [];
    var laneOrbit = [];
    var laneEnergyLevel = [];

    var STATE_CODE = { idle: 0, approach: 1, victory: 2, shatter: 3, recover: 4 };
    var l, i;

    for (i = 0; i < n; i++) {
      xs[i] = times[i] * pxPerSec;
    }

    for (l = 0; l < 5; l++) {
      laneY.push(new Float32Array(n));
      laneZ.push(new Float32Array(n));
      laneState.push(new Uint8Array(n));
      laneProg.push(new Float32Array(n));
      laneOrbit.push(new Uint8Array(n));
      laneEnergyLevel.push(new Uint8Array(n));
    }

    for (i = 0; i < n; i++) {
      var t = times[i];
      for (l = 0; l < 5; l++) {
        var r = evalLaneAtTime(data, l, t, detailFactor);
        var en = evalOpponentEnergy(data, l, t);
        laneY[l][i] = layout.stageTop + r.yFrac * layout.stageH;
        laneZ[l][i] = r.z;
        laneState[l][i] = STATE_CODE[r.state] || 0;
        laneProg[l][i] = r.stateProgress;
        laneOrbit[l][i] = r.inOrbit ? 1 : 0;
        laneEnergyLevel[l][i] = quantizeEnergyLevel(en);
      }
    }

    var splitIndices = [0];
    var prevOrderKey = '';
    for (i = 0; i < n; i++) {
      var activeAny = laneOrbit[0][i] || laneOrbit[1][i] || laneOrbit[2][i] || laneOrbit[3][i] || laneOrbit[4][i];
      var order = [0, 1, 2, 3, 4];
      if (activeAny) {
        order.sort(function (a, b) {
          var dz = laneZ[a][i] - laneZ[b][i];
          if (Math.abs(dz) > 0.015) return dz;
          return b - a;
        });
      }
      var key = order.join('') + '|' +
        laneState[0][i] + laneState[1][i] + laneState[2][i] + laneState[3][i] + laneState[4][i] + '|' +
        laneEnergyLevel[1][i] + laneEnergyLevel[2][i] + laneEnergyLevel[3][i] + laneEnergyLevel[4][i];
      if (i > 0 && key !== prevOrderKey) {
        splitIndices.push(i);
      }
      prevOrderKey = key;
    }
    if (splitIndices[splitIndices.length - 1] !== n - 1) {
      splitIndices.push(n - 1);
    }

    var depthChunks = [];
    for (var si = 0; si < splitIndices.length - 1; si++) {
      var i0 = splitIndices[si];
      var i1 = splitIndices[si + 1];
      if (i1 <= i0) continue;
      var midIdx = (i0 + i1) >> 1;
      var laneOrder = [0, 1, 2, 3, 4];
      laneOrder.sort(function (a, b) {
        var za = 0.5 * (laneZ[a][midIdx] + laneZ[a][i0]);
        var zb = 0.5 * (laneZ[b][midIdx] + laneZ[b][i0]);
        if (Math.abs(za - zb) > 0.008) return za - zb;
        return b - a;
      });
      depthChunks.push({
        i0: i0,
        i1: i1,
        laneOrder: laneOrder
      });
    }

    return {
      times: times,
      n: n,
      xs: xs,
      laneY: laneY,
      laneZ: laneZ,
      laneState: laneState,
      laneProg: laneProg,
      laneOrbit: laneOrbit,
      laneEnergyLevel: laneEnergyLevel,
      depthChunks: depthChunks
    };
  }

  function buildFrameViewGeometry(data, layout, start, end, scorePockets) {
    var span = Math.max(0.1, end - start);
    var pxPerSec = layout.plotW / span;
    var detailFactor = clamp((pxPerSec - 4.0) / 26.0, 0, 1);

    var visibleEvents = [];
    for (var i = 0; i < data.events.length; i++) {
      var ev = data.events[i];
      if (ev.at < start - 0.05) continue;
      if (ev.at > end + 0.05) break;
      var ex = layout.plotLeft + ((ev.at - start) / span) * layout.plotW;
      var ey = ev.isWipe
        ? layout.stageTop + 6
        : layout.stageTop + ev.meetFrac * layout.stageH;
      visibleEvents.push({
        event: ev,
        x: ex,
        y: ey
      });
    }

    var visibleAuras = [];
    for (var ei = 0; ei < data.episodes.length; ei++) {
      var epo = data.episodes[ei];
      if (epo.end < start) continue;
      if (epo.start > end) break;
      var ax0 = layout.plotLeft + ((Math.max(start, epo.tFirst - 1.3) - start) / span) * layout.plotW;
      var ax1 = layout.plotLeft + ((Math.min(end, epo.tLast + 0.8) - start) / span) * layout.plotW;
      var minY = layout.stageBottom;
      var maxY = layout.stageTop;
      var sumY = 0;
      for (var k = 0; k < epo.events.length; k++) {
        var my = layout.stageTop + epo.events[k].meetFrac * layout.stageH;
        if (my < minY) minY = my;
        if (my > maxY) maxY = my;
        sumY += my;
      }
      var cy = sumY / epo.events.length;
      var rx = clamp((ax1 - ax0) * 0.56, 22, layout.plotW * 0.36);
      var ry = clamp((maxY - minY) * 0.6 + (epo.maxBodies >= 3 ? 46 : 32), 26, layout.stageH * 0.36);
      visibleAuras.push({
        episodeId: epo.id,
        cx: 0.5 * (ax0 + ax1),
        cy: cy,
        rx: rx,
        ry: ry,
        oppLanes: epo.oppLanes,
        bodies: epo.maxBodies,
        trade: epo.trade
      });
    }

    return {
      start: start,
      end: end,
      span: span,
      pxPerSec: pxPerSec,
      detailFactor: detailFactor,
      visibleEvents: visibleEvents,
      visibleAuras: visibleAuras,
      scorePockets: scorePockets || [],
      worldAnchored: true,
      evalLaneAtTime: evalLaneAtTime
    };
  }

  // ---------------- Drawing Primitives ----------------

  function isLaneHighlighted(data, laneIdx, focusId) {
    if (!focusId) return true;
    if (laneIdx === 0) return true;
    return data.lanes[laneIdx] && data.lanes[laneIdx].id === focusId;
  }

  function isEventHighlighted(ev, focusId) {
    if (!focusId) return true;
    return ev.opponent === focusId;
  }

  function isEventMatchingFocus(data, ev, focusId) {
    if (!focusId) return true;
    if (!ev || ev.oppLane < 1 || ev.oppLane > 4) return false;
    var lane = data.lanes[ev.oppLane];
    return Boolean(lane && lane.id === focusId && ev.opponent === focusId);
  }

  function drawGeometricSymbol(ctx, shape, x, y, r, fill, stroke, lineWidth) {
    ctx.beginPath();
    if (shape === 'star') {
      var inner = r * 0.34;
      for (var i = 0; i < 8; i++) {
        var ang = -HALF_PI + (i * Math.PI) / 4;
        var rad = (i % 2 === 0) ? r : inner;
        var sx = x + Math.cos(ang) * rad;
        var sy = y + Math.sin(ang) * rad;
        if (i === 0) ctx.moveTo(sx, sy);
        else ctx.lineTo(sx, sy);
      }
      ctx.closePath();
    } else if (shape === 'circle') {
      ctx.arc(x, y, r * 0.78, 0, TWO_PI);
    } else if (shape === 'diamond') {
      ctx.moveTo(x, y - r);
      ctx.lineTo(x + r * 0.92, y);
      ctx.lineTo(x, y + r);
      ctx.lineTo(x - r * 0.92, y);
      ctx.closePath();
    } else if (shape === 'triangle') {
      ctx.moveTo(x + r * 1.05, y);
      ctx.lineTo(x - r * 0.78, y - r * 0.82);
      ctx.lineTo(x - r * 0.45, y);
      ctx.lineTo(x - r * 0.78, y + r * 0.82);
      ctx.closePath();
    } else {
      var hr = r * 0.72;
      ctx.rect(x - hr, y - hr, hr * 2, hr * 2);
    }
    if (fill) {
      ctx.fillStyle = fill;
      ctx.fill();
    }
    if (stroke) {
      ctx.strokeStyle = stroke;
      ctx.lineWidth = lineWidth || 1.2;
      ctx.stroke();
    }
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

  function drawEventGlyph(ctx, ev, ex, ey, r, theme, dark, accent, coreCol, glyphSelfMain, glyphSelfCore, isMutedFocus) {
    if (ev.isWipe) {
      if (ev.isWipeEnemy) {
        drawGeometricSymbol(ctx, 'star', ex, ey, r + 2.2, accent, coreCol, 1.0);
      } else {
        ctx.strokeStyle = accent;
        ctx.lineWidth = 1.8;
        ctx.beginPath();
        ctx.arc(ex, ey, r + 0.8, 0.25, Math.PI - 0.25);
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(ex, ey, r + 0.8, Math.PI + 0.25, TWO_PI - 0.25);
        ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(ex - r * 0.65, ey);
        ctx.lineTo(ex + r * 0.65, ey);
        ctx.stroke();
      }
    } else if (ev.isTrade) {
      ctx.fillStyle = theme.markerFill;
      ctx.beginPath();
      ctx.arc(ex, ey, r + 1.3, 0, TWO_PI);
      ctx.fill();
      ctx.strokeStyle = glyphSelfMain;
      ctx.lineWidth = 1.8;
      ctx.beginPath();
      ctx.arc(ex - 1.9, ey, r * 0.78, 0, TWO_PI);
      ctx.stroke();
      ctx.strokeStyle = accent;
      ctx.lineWidth = 1.8;
      ctx.beginPath();
      ctx.arc(ex + 1.9, ey, r * 0.78, 0, TWO_PI);
      ctx.stroke();
      ctx.fillStyle = coreCol;
      ctx.beginPath();
      ctx.arc(ex, ey, 1.6, 0, TWO_PI);
      ctx.fill();
    } else if (ev.isKill) {
      ctx.fillStyle = theme.markerFill;
      ctx.beginPath();
      ctx.arc(ex, ey, r + 1.3, 0, TWO_PI);
      ctx.fill();
      ctx.strokeStyle = accent;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.arc(ex, ey, r + 0.6, 0, TWO_PI);
      ctx.stroke();
      drawGeometricSymbol(ctx, 'star', ex, ey, r * 0.92, glyphSelfMain, glyphSelfCore, 0.65);
    } else if (ev.opponent) {
      ctx.fillStyle = theme.markerFill;
      ctx.beginPath();
      ctx.arc(ex, ey, r + 0.8, 0, TWO_PI);
      ctx.fill();
      ctx.strokeStyle = accent;
      ctx.lineWidth = 1.9;
      ctx.beginPath();
      ctx.arc(ex, ey, r * 0.92, 0.25, Math.PI * 1.12);
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(ex, ey, r * 0.92, Math.PI * 1.34, TWO_PI - 0.14);
      ctx.stroke();
      var cr = r * 0.36;
      ctx.strokeStyle = glyphSelfMain;
      ctx.lineWidth = 1.35;
      ctx.beginPath();
      ctx.moveTo(ex - cr, ey - cr);
      ctx.lineTo(ex + cr, ey + cr);
      ctx.moveTo(ex + cr, ey - cr);
      ctx.lineTo(ex - cr, ey + cr);
      ctx.stroke();
    } else {
      ctx.fillStyle = theme.markerFill;
      ctx.beginPath();
      ctx.moveTo(ex, ey - r * 0.72);
      ctx.lineTo(ex + r * 0.85, ey);
      ctx.lineTo(ex, ey + r * 1.12);
      ctx.lineTo(ex - r * 0.85, ey);
      ctx.closePath();
      ctx.fill();
      ctx.strokeStyle = isMutedFocus ? accent : theme.unknownStroke;
      ctx.lineWidth = 1.7;
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(ex, ey - r * 0.24);
      ctx.lineTo(ex, ey + r * 0.48);
      ctx.stroke();
    }
  }

  // ---------------- Static Substrate + Dynamic World Grid & Rush ----------------

  function renderSubstrateLayer(ctx, data, layout, theme, dark, focusId) {
    var w = layout.width;
    var h = layout.height;

    // 1. Midnight star-chart gradient (dark) / crisp cool daylight (light — zero yellow/beige!)
    var bg = ctx.createLinearGradient(0, 0, 0, h);
    bg.addColorStop(0, theme.bgTop);
    bg.addColorStop(0.54, theme.bgMid);
    bg.addColorStop(1, theme.bgBot);
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, w, h);

    if (dark) {
      var rad = ctx.createRadialGradient(
        layout.plotLeft + layout.plotW * 0.52,
        layout.stageTop + layout.stageH * 0.44,
        20,
        layout.plotLeft + layout.plotW * 0.52,
        layout.stageTop + layout.stageH * 0.44,
        Math.max(layout.plotW * 0.68, layout.stageH * 0.9)
      );
      rad.addColorStop(0, 'rgba(34, 52, 92, 0.24)');
      rad.addColorStop(0.65, 'rgba(18, 28, 52, 0.08)');
      rad.addColorStop(1, 'rgba(7, 11, 21, 0)');
      ctx.fillStyle = rad;
      ctx.fillRect(0, 0, w, h);
    } else {
      // Cool clean white/slate daylight depth — strictly no warm radial wash
      var coolRad = ctx.createRadialGradient(
        layout.plotLeft + layout.plotW * 0.50,
        layout.stageTop + layout.stageH * 0.36,
        16,
        layout.plotLeft + layout.plotW * 0.50,
        layout.stageTop + layout.stageH * 0.36,
        Math.max(layout.plotW * 0.72, layout.stageH * 0.95)
      );
      coolRad.addColorStop(0, 'rgba(255, 255, 255, 0.72)');
      coolRad.addColorStop(0.68, 'rgba(245, 246, 248, 0.18)');
      coolRad.addColorStop(1, 'rgba(236, 238, 243, 0)');
      ctx.fillStyle = coolRad;
      ctx.fillRect(0, 0, w, h);
    }

    var rulerY = layout.topPad - 1.5;

    ctx.save();
    // Horizon framing hairlines
    ctx.strokeStyle = theme.gridMajor;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(layout.plotLeft, Math.round(rulerY) + 0.5);
    ctx.lineTo(layout.plotRight, Math.round(rulerY) + 0.5);
    ctx.moveTo(layout.plotLeft, Math.round(layout.stageBottom + 4) + 0.5);
    ctx.lineTo(layout.plotRight, Math.round(layout.stageBottom + 4) + 0.5);
    ctx.stroke();

    ctx.restore();
  }

  function renderTimeGrid(ctx, layout, start, end, theme, rush, reduced) {
    var span = Math.max(0.1, end - start);
    var tickStep = chooseTickStep(span, layout.plotW);
    var firstTick = Math.ceil(start / tickStep) * tickStep;
    var showTenths = tickStep < 1;
    var rulerY = layout.topPad - 1.5;
    var labelY = layout.topPad - 14;

    ctx.save();
    ctx.font = '500 10px ' + FONT_MONO;
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'center';

    var startLabel = formatTime(start, span < 25);
    var endLabel = formatTime(end, span < 25);
    var lastLabelRight = layout.plotLeft + ctx.measureText(startLabel).width;
    var endLabelLeft = layout.plotRight - ctx.measureText(endLabel).width;

    // Minor subdivisions for smooth spatial glide during local scrolling
    var subStep = tickStep >= 2 ? tickStep * 0.5 : 0;
    if (subStep > 0 && (subStep / span) * layout.plotW >= 24) {
      var firstSub = Math.ceil(start / subStep) * subStep;
      ctx.strokeStyle = theme.gridMinor;
      ctx.lineWidth = 1;
      for (var st = firstSub; st <= end + 1e-4; st += subStep) {
        if (Math.abs((st / tickStep) - Math.round(st / tickStep)) < 0.01) continue;
        var sx = layout.plotLeft + ((st - start) / span) * layout.plotW;
        if (sx <= layout.plotLeft + 2 || sx >= layout.plotRight - 2) continue;
        var rsx = Math.round(sx) + 0.5;
        ctx.beginPath();
        ctx.moveTo(rsx, rulerY);
        ctx.lineTo(rsx, layout.stageBottom + 4);
        ctx.stroke();
      }
    }

    for (var tk = firstTick; tk <= end + 1e-4; tk += tickStep) {
      var tx = layout.plotLeft + ((tk - start) / span) * layout.plotW;
      if (tx < layout.plotLeft - 1 || tx > layout.plotRight + 1) continue;
      var rx = Math.round(tx) + 0.5;

      ctx.strokeStyle = theme.gridMajor;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(rx, rulerY);
      ctx.lineTo(rx, layout.stageBottom + 4);
      ctx.stroke();

      ctx.strokeStyle = theme.textMuted;
      ctx.globalAlpha = 0.54;
      ctx.beginPath();
      ctx.moveTo(rx, rulerY - 5);
      ctx.lineTo(rx, rulerY);
      ctx.stroke();
      ctx.globalAlpha = 1;

      var label = formatTime(tk, showTenths);
      var halfWidth = ctx.measureText(label).width * 0.5;
      if (tx - halfWidth >= lastLabelRight + 8 && tx + halfWidth <= endLabelLeft - 8) {
        ctx.fillStyle = theme.textMuted;
        ctx.fillText(label, tx, labelY);
        lastLabelRight = tx + halfWidth;
      }
    }

    // Subtle forward tick parallax along horizon ruler during quiet-interval rush
    if (!reduced && rush > 0.01) {
      var r = smoothstep(rush);
      var pxPerSec = layout.plotW / span;
      var pSpacing = 32;
      var parallaxShift = (start * pxPerSec * 1.32) % pSpacing;
      ctx.strokeStyle = hexToRgba(theme.rushInk, 0.28 * r);
      ctx.lineWidth = 1;
      for (var px = layout.plotLeft + pSpacing - parallaxShift; px < layout.plotRight - 2; px += pSpacing) {
        var rpx = Math.round(px) + 0.5;
        ctx.beginPath();
        ctx.moveTo(rpx, rulerY + 1);
        ctx.lineTo(rpx, rulerY + 4.5 + r * 2.5);
        ctx.stroke();
      }
    }

    // Start & End range anchor timestamps
    ctx.fillStyle = theme.textSecondary;
    ctx.textAlign = 'left';
    ctx.fillText(startLabel, layout.plotLeft, labelY);
    ctx.textAlign = 'right';
    ctx.fillText(endLabel, layout.plotRight, labelY);

    ctx.restore();
  }

  function renderRushSlipstream(ctx, layout, geom, state, theme, dark) {
    if (state.reduced) return;
    var rush = clamp(state.rush || 0, 0, 1);
    if (rush <= 0.01) return;

    var r = smoothstep(rush);
    var pxPerSec = geom.pxPerSec;
    var count = layout.isNarrow ? 9 : 14;
    var trackSpan = layout.plotW + 140;

    ctx.save();
    ctx.beginPath();
    ctx.rect(layout.plotLeft, layout.stageTop - 2, layout.plotW, layout.stageH + 4);
    ctx.clip();

    for (var i = 0; i < count; i++) {
      var uY = seededUnit(i * 19.3 + 7.1);
      var y = layout.stageTop + 10 + uY * Math.max(20, layout.stageH - 20);
      var parallax = 1.35 + seededUnit(i * 11.7 + 3.3) * 0.55;
      var baseLen = (layout.isNarrow ? 16 : 24) + seededUnit(i * 31.1 + 5.9) * (layout.isNarrow ? 24 : 38);
      var len = baseLen * (0.45 + 0.85 * r);
      var offset = seededUnit(i * 47.9 + 1.7) * trackSpan;
      // Smooth leftward drift proportional to world time & parallax factor
      var travel = (state.time * pxPerSec * parallax + offset) % trackSpan;
      var xRight = layout.plotRight + 70 - travel;
      var xLeft = xRight - len;
      if (xRight < layout.plotLeft || xLeft > layout.plotRight) continue;

      var alpha = (dark ? 0.16 : 0.13) * r * (0.55 + 0.45 * seededUnit(i * 23.7 + 9.2));
      var grad = ctx.createLinearGradient(xLeft, y, xRight, y);
      grad.addColorStop(0, hexToRgba(theme.rushInk, 0));
      grad.addColorStop(0.55, hexToRgba(theme.rushInk, alpha));
      grad.addColorStop(1, hexToRgba(theme.rushInk, 0));

      ctx.strokeStyle = grad;
      ctx.lineWidth = i % 3 === 0 ? 1.15 : 0.78;
      ctx.beginPath();
      ctx.moveTo(xLeft, y);
      ctx.lineTo(xRight, y);
      ctx.stroke();
    }
    ctx.restore();
  }

  function renderEncounterAuras(ctx, data, layout, geom, theme, dark, focusId, reduced) {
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
      // In light mode, avoid warm gold radial wash on substrate; use crisp cool slate for multi-body aura
      var auraHex = !auraActive
        ? theme.mutedGlow
        : (!dark && primaryLane === 0 ? theme.dormantGlow : theme.lanes[primaryLane].glow);
      var baseAlpha = dark ? 0.075 : (primaryLane === 0 ? 0.048 : 0.045);
      var auraAlpha = baseAlpha * (au.bodies >= 3 ? 1.28 : 1.0) * (auraActive ? 1 : 0.14);

      ctx.save();
      ctx.translate(au.cx, au.cy);
      ctx.scale(au.rx, au.ry);
      var ag = ctx.createRadialGradient(0, 0, 0.05, 0, 0, 1);
      ag.addColorStop(0, hexToRgba(auraHex, auraAlpha));
      ag.addColorStop(0.62, hexToRgba(auraHex, auraAlpha * 0.35));
      ag.addColorStop(1, hexToRgba(auraHex, 0));
      ctx.fillStyle = ag;
      ctx.beginPath();
      ctx.arc(0, 0, 1, 0, TWO_PI);
      ctx.fill();
      ctx.restore();
    }
    ctx.restore();
  }

  function strokePolylineRange(ctx, xs, ys, i0, i1, yOffset) {
    ctx.beginPath();
    ctx.moveTo(xs[i0], ys[i0] + yOffset);
    for (var k = i0 + 1; k <= i1; k++) {
      ctx.lineTo(xs[k], ys[k] + yOffset);
    }
    ctx.stroke();
  }

  function drawOverpassCutout(ctx, xs, ys, s0, s1, ribbonW, theme, isIgnited) {
    if (s1 <= s0) return;
    ctx.save();
    ctx.lineJoin = 'round';
    ctx.lineCap = 'butt';
    if (isIgnited) {
      ctx.globalCompositeOperation = 'source-over';
      ctx.strokeStyle = theme.shadowColor;
      ctx.lineWidth = ribbonW + 2.6;
      strokePolylineRange(ctx, xs, ys, s0, s1, 2.3);
    }
    ctx.globalCompositeOperation = 'destination-out';
    ctx.strokeStyle = isIgnited ? 'rgba(0,0,0,0.92)' : 'rgba(0,0,0,0.72)';
    ctx.lineWidth = ribbonW + (isIgnited ? 5.8 : 3.8);
    strokePolylineRange(ctx, xs, ys, s0, s1, 0);
    ctx.restore();
  }

  function drawIdleTrackRange(ctx, data, layout, x0, x1, theme, dark, focusId, isIgnited, mask) {
    if (x1 <= x0 + 0.05) return;
    var baseLineWidth = layout.isNarrow ? 2.15 : 2.55;
    var isManualFocus = Boolean(focusId);

    ctx.save();
    ctx.lineCap = 'butt';

    // Draw dimmed/dormant lanes first, then highlighted/self lanes
    var drawOrder = [4, 3, 2, 1, 0];
    if (isManualFocus) {
      var back = [];
      var front = [];
      for (var fi = 0; fi < 5; fi++) {
        var fl = drawOrder[fi];
        if (isLaneHighlighted(data, fl, focusId)) front.push(fl);
        else back.push(fl);
      }
      drawOrder = back.concat(front);
    }

    for (var r = 0; r < 5; r++) {
      var l = drawOrder[r];
      if (!(mask & (1 << l))) continue;
      var y = layout.stageTop + data.lanes[l].baseFrac * layout.stageH;
      var hl = isLaneHighlighted(data, l, focusId);
      var isManualDimmed = isManualFocus && !hl;
      var effEnergy = isManualDimmed ? 0 : 1;
      var pal = resolveLanePalette(theme, l, effEnergy, isManualDimmed);

      var widthMult = l === 0 ? 1.16 : 1.0;
      if (isManualDimmed) {
        widthMult *= 0.58;
      } else if (l > 0) {
        widthMult *= lerp(0.64, 1.0, effEnergy);
      }
      var ribbonW = Math.max(1.0, baseLineWidth * widthMult);

      var alpha;
      if (isIgnited) {
        if (isManualDimmed) {
          alpha = dark ? 0.23 : 0.27;
        } else {
          var dormantAlpha = dark ? 0.42 : 0.45;
          alpha = l === 0 ? 0.86 : lerp(dormantAlpha, 0.86, effEnergy);
        }
      } else {
        if (isManualDimmed) {
          alpha = dark ? 0.10 : 0.12;
        } else {
          var activeBpAlpha = dark ? 0.64 : 0.70;
          var dormantBpAlpha = dark ? 0.15 : 0.18;
          alpha = l === 0 ? activeBpAlpha : lerp(dormantBpAlpha, activeBpAlpha, effEnergy);
        }
        ribbonW *= 0.94;
      }

      if (isIgnited && !isManualDimmed) {
        var bloomWeight = l === 0 ? 1 : smoothstep((effEnergy - 0.25) / 0.75);
        if (bloomWeight > 0.01) {
          var glowAlpha = (dark ? 0.23 : 0.14) * 0.72 * bloomWeight;
          ctx.strokeStyle = hexToRgba(pal.glow, glowAlpha);
          ctx.lineWidth = ribbonW + 4.2 * lerp(0.65, 1.0, bloomWeight);
          ctx.beginPath();
          ctx.moveTo(x0, y);
          ctx.lineTo(x1, y);
          ctx.stroke();
        }
      }

      ctx.strokeStyle = hexToRgba(pal.main, alpha);
      ctx.lineWidth = ribbonW;
      ctx.beginPath();
      ctx.moveTo(x0, y);
      ctx.lineTo(x1, y);
      ctx.stroke();

      if (isIgnited && !isManualDimmed) {
        var rimWeight = l === 0 ? 1 : smoothstep((effEnergy - 0.30) / 0.70);
        if (rimWeight > 0.01) {
          var rimAlpha = (dark ? 0.56 : 0.44) * 0.45 * rimWeight;
          ctx.strokeStyle = hexToRgba(pal.core, rimAlpha);
          ctx.lineWidth = Math.max(0.75, ribbonW * 0.34);
          ctx.beginPath();
          ctx.moveTo(x0, y - 0.65);
          ctx.lineTo(x1, y - 0.65);
          ctx.stroke();
        }
      }
    }
    ctx.restore();
  }

  function renderTracksLayerWorld(ctx, data, layout, tileGeom, theme, dark, focusId, isIgnited, reduced, sparksEnabled, mask) {
    var showShards = sparksEnabled !== false;
    var xs = tileGeom.xs;
    var times = tileGeom.times;
    var chunks = tileGeom.depthChunks;
    var baseLineWidth = layout.isNarrow ? 2.15 : 2.55;
    var isManualFocus = Boolean(focusId);

    for (var ci = 0; ci < chunks.length; ci++) {
      var ch = chunks[ci];
      var i0 = ch.i0;
      var i1 = ch.i1;
      var mid = (i0 + i1) >> 1;

      var drawOrder = ch.laneOrder;
      var backLanes = [];
      var frontLanes = [];
      for (var fi = 0; fi < 5; fi++) {
        var fl = ch.laneOrder[fi];
        var isFront = isManualFocus
          ? isLaneHighlighted(data, fl, focusId)
          : (fl === 0 || tileGeom.laneOrbit[fl][mid] === 1 || tileGeom.laneEnergyLevel[fl][mid] > 0);
        if (isFront) frontLanes.push(fl);
        else backLanes.push(fl);
      }
      if (backLanes.length > 0 && frontLanes.length > 0) {
        drawOrder = backLanes.concat(frontLanes);
      }

      for (var r = 0; r < 5; r++) {
        var l = drawOrder[r];
        if (!(mask & (1 << l))) continue;
        var ys = tileGeom.laneY[l];
        var zs = tileGeom.laneZ[l];
        var st = tileGeom.laneState[l][mid];
        var prog = tileGeom.laneProg[l][mid];
        var inOrb = tileGeom.laneOrbit[l][mid] === 1;
        var avgZ = 0.5 * (zs[i0] + zs[i1]);

        var hl = isLaneHighlighted(data, l, focusId);
        var isManualDimmed = isManualFocus && !hl;
        var effEnergy = isManualDimmed ? 0 : 1;
        var pal = resolveLanePalette(theme, l, effEnergy, isManualDimmed);

        var depthScale = 1 + avgZ * 0.22;
        var widthMult = l === 0 ? 1.16 : 1.0;
        if (st === 2 && !isManualDimmed) widthMult *= 1.15;
        if (st === 4) widthMult *= 0.72;
        if (isManualDimmed) {
          widthMult *= 0.58;
        } else if (l > 0) {
          widthMult *= lerp(0.64, 1.0, effEnergy);
        }
        var ribbonW = Math.max(1.0, baseLineWidth * widthMult * depthScale);

        var alpha;
        if (isIgnited) {
          if (isManualDimmed) {
            alpha = dark ? 0.23 : 0.27;
            if (st === 4) alpha *= lerp(0.45, 0.85, prog);
          } else {
            var activeAlpha = 0.86 + avgZ * 0.14;
            if (st === 2) activeAlpha = Math.min(1, activeAlpha + 0.12);
            var dormantAlpha = dark ? 0.42 : 0.45;
            alpha = l === 0 ? activeAlpha : lerp(dormantAlpha, activeAlpha, effEnergy);
            if (st === 4) alpha *= lerp(0.24, 0.78, prog);
          }
        } else {
          if (isManualDimmed) {
            alpha = dark ? 0.10 : 0.12;
          } else {
            var activeBpAlpha = dark ? 0.64 : 0.70;
            if (inOrb) activeBpAlpha *= 1.10;
            var dormantBpAlpha = dark ? 0.15 : 0.18;
            alpha = l === 0 ? activeBpAlpha : lerp(dormantBpAlpha, activeBpAlpha, effEnergy);
          }
          if (st === 3) alpha *= 0.55;
          if (st === 4) alpha *= 0.45;
          ribbonW *= 0.94;
        }

        // --- SHATTER state ---
        if (st === 3) {
          ctx.save();
          ctx.lineCap = 'round';
          var subCount = Math.min(4, Math.max(1, i1 - i0));
          var segSpan = (i1 - i0) / subCount;
          for (var sb = 0; sb < subCount; sb++) {
            var aIdx = i0 + Math.floor(sb * segSpan);
            var bIdx = sb === subCount - 1 ? i1 : i0 + Math.floor((sb + 1) * segSpan);
            if (bIdx <= aIdx) continue;
            var pMid = 0.5 * (tileGeom.laneProg[l][aIdx] + tileGeom.laneProg[l][bIdx]);
            var dashL = lerp(layout.isNarrow ? 6.5 : 8.5, 2.2, pMid);
            var gapL = lerp(4.2, 8.0, pMid);
            ctx.setLineDash([dashL, gapL]);
            ctx.lineDashOffset = -(xs[aIdx] % (dashL + gapL));
            ctx.strokeStyle = hexToRgba(pal.main, alpha * lerp(0.92, 0.16, pMid));
            ctx.lineWidth = Math.max(0.9, ribbonW * lerp(0.98, 0.42, pMid));
            strokePolylineRange(ctx, xs, ys, aIdx, bIdx, 0);
          }
          ctx.setLineDash([]);

          // World-time deterministic ember shards (seam-invariant across tiles)
          if (showShards && isIgnited && !isManualDimmed && !reduced && effEnergy > 0.35) {
            var shardStepT = 0.16;
            var tA = times[i0];
            var tB = times[i1];
            var firstShardT = Math.ceil(tA / shardStepT) * shardStepT;
            for (var ts = firstShardT; ts <= tB; ts += shardStepT) {
              var kLo = i0;
              var kHi = i1;
              while (kHi - kLo > 1) {
                var kMid = (kLo + kHi) >> 1;
                if (times[kMid] <= ts) kLo = kMid;
                else kHi = kMid;
              }
              var spanK = times[kHi] - times[kLo];
              var uK = spanK > 1e-5 ? clamp((ts - times[kLo]) / spanK, 0, 1) : 0;
              var sProg = lerp(tileGeom.laneProg[l][kLo], tileGeom.laneProg[l][kHi], uK);
              if (sProg > 0.90) continue;
              var sx = lerp(xs[kLo], xs[kHi], uK);
              var sy = lerp(ys[kLo], ys[kHi], uK);
              var tangY = ys[kHi] - ys[kLo];
              var driftSign = tangY < -0.2 ? -1 : 1;
              var seed = l * 97 + Math.round(ts * 100);
              var driftY = driftSign * (4 + seededUnit(seed) * 11) * (0.28 + sProg * 0.92);
              var driftX = (seededUnit(seed + 5) - 0.25) * 6;
              var shardR = lerp(2.3, 0.85, sProg);
              var shardA = (1 - sProg) * 0.76 * effEnergy;
              ctx.fillStyle = hexToRgba(pal.core, shardA);
              ctx.beginPath();
              ctx.moveTo(sx + driftX, sy + driftY - shardR);
              ctx.lineTo(sx + driftX + shardR * 1.25, sy + driftY);
              ctx.lineTo(sx + driftX, sy + driftY + shardR);
              ctx.lineTo(sx + driftX - shardR * 0.8, sy + driftY);
              ctx.closePath();
              ctx.fill();
            }
          }
          ctx.restore();
          continue;
        }

        // --- Standard / Approach / Victory / Recover Ribbon with Exact 3D Crossing Cutouts ---
        ctx.save();
        ctx.lineJoin = 'round';
        ctx.lineCap = 'round';

        if (inOrb && r > 0 && st !== 4 && !isManualDimmed && (l === 0 || effEnergy > 0.25)) {
          var segStart = -1;
          for (var ck = i0; ck <= i1; ck++) {
            var crossesBehind = false;
            var curY = ys[ck];
            for (var br = 0; br < r; br++) {
              var behindL = drawOrder[br];
              if (!(mask & (1 << behindL))) continue;
              if (tileGeom.laneOrbit[behindL][ck] || inOrb) {
                if (Math.abs(curY - tileGeom.laneY[behindL][ck]) < 19) {
                  crossesBehind = true;
                  break;
                }
              }
            }
            if (crossesBehind && segStart === -1) {
              segStart = Math.max(i0, ck - 1);
            } else if (!crossesBehind && segStart !== -1) {
              drawOverpassCutout(ctx, xs, ys, segStart, Math.min(i1, ck), ribbonW, theme, isIgnited);
              segStart = -1;
            }
          }
          if (segStart !== -1) {
            drawOverpassCutout(ctx, xs, ys, segStart, i1, ribbonW, theme, isIgnited);
          }
        }

        if (isIgnited && !isManualDimmed && st !== 4 && (inOrb || l === 0 || st === 2 || (isManualFocus && hl))) {
          var bloomWeight = l === 0 ? 1 : smoothstep((effEnergy - 0.25) / 0.75);
          if (bloomWeight > 0.01) {
            var glowAlpha = (dark ? 0.23 : 0.14) * (inOrb ? 1.28 : 0.72) * (st === 2 ? 1.38 : 1.0) * bloomWeight;
            ctx.strokeStyle = hexToRgba(pal.glow, glowAlpha);
            ctx.lineWidth = ribbonW + (inOrb ? 6.2 : 4.2) * lerp(0.65, 1.0, bloomWeight);
            strokePolylineRange(ctx, xs, ys, i0, i1, 0);
          }
        }

        if (st === 4) {
          ctx.setLineDash([3.5, 4.5]);
          ctx.lineDashOffset = -(xs[i0] % 8);
        }
        ctx.strokeStyle = hexToRgba(pal.main, alpha);
        ctx.lineWidth = ribbonW;
        strokePolylineRange(ctx, xs, ys, i0, i1, 0);
        ctx.setLineDash([]);

        if (isIgnited && !isManualDimmed && st !== 4 && (inOrb || l === 0 || st === 2 || (isManualFocus && hl))) {
          var rimWeight = l === 0 ? 1 : smoothstep((effEnergy - 0.30) / 0.70);
          if (rimWeight > 0.01) {
            var rimAlpha = (dark ? 0.56 : 0.44) * clamp(0.45 + avgZ * 0.55, 0.14, 1.0) * rimWeight;
            if (st === 2) rimAlpha = Math.min(0.88, rimAlpha + 0.24 * rimWeight);
            ctx.strokeStyle = hexToRgba(pal.core, rimAlpha);
            ctx.lineWidth = Math.max(0.75, ribbonW * 0.34);
            strokePolylineRange(ctx, xs, ys, i0, i1, -0.65);
          }
        }

        ctx.restore();
      }
    }
  }

  // ---------------- Dynamic Live Layer (Tails, Comet Heads, Blooms, Markers) ----------------

  function renderWipeBands(ctx, layout, visibleEvents, state, theme, dark) {
    var focusId = state.focus;
    for (var i = 0; i < visibleEvents.length; i++) {
      var ve = visibleEvents[i];
      var ev = ve.event;
      if (!ev.isWipe) continue;
      var ex = ve.x;
      var isPast = state.time >= ev.at - 0.04;
      var isSel = state.selected === ev.index;
      var dt = state.time - ev.at;
      var pulse = (!state.reduced && dt >= -0.08 && dt <= 1.2)
        ? Math.exp(-Math.pow((dt - 0.08) / 0.42, 2))
        : 0;

      var col = ev.isWipeEnemy ? theme.wipeEnemy : theme.wipeAlly;
      var baseAlpha = (focusId ? 0.30 : 1.0) * (isPast ? 0.92 : 0.40);
      if (isSel) baseAlpha = 1.0;

      var bandW = (isSel || pulse > 0.1) ? 26 + pulse * 14 : 16;
      var grad = ctx.createLinearGradient(ex - bandW, 0, ex + bandW, 0);
      grad.addColorStop(0, hexToRgba(col, 0));
      grad.addColorStop(0.5, hexToRgba(col, (dark ? 0.15 : 0.12) * baseAlpha + pulse * 0.14));
      grad.addColorStop(1, hexToRgba(col, 0));
      ctx.fillStyle = grad;
      ctx.fillRect(ex - bandW, layout.stageTop - 4, bandW * 2, layout.stageH + 8);

      ctx.save();
      ctx.strokeStyle = hexToRgba(col, (isSel ? 0.72 : 0.36) * baseAlpha + pulse * 0.3);
      ctx.lineWidth = isSel ? 1.5 : 1;
      if (ev.isWipeAlly) ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.moveTo(ex, layout.stageTop + 13);
      ctx.lineTo(ex, layout.stageBottom + 2);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.restore();
    }
  }

  function drawDuelOutcome(ctx, cue) {
    if (!cue) return;
    const lvl = clamp(cue.level == null ? 2 : Math.round(cue.level), 0, 3);
    const dur = 0.68 + lvl * 0.175;
    const age = cue.age;
    if (!(age >= 0) || age >= dur) return;

    const t = clamp(age / dur, 0, 1);
    const reduced = !!cue.reduced;
    const attack = lerp(0.84, 1, smoothstep(clamp(age / 0.045, 0, 1)));
    const vis = attack * (1 - smoothstep(clamp((t - 0.28) / 0.72, 0, 1))) * (reduced ? 0.84 : 1);
    if (vis <= 0.004) return;

    const mag = Math.hypot(cue.dx || 0, cue.dy || 0);
    const tx = mag > 1e-4 ? cue.dx / mag : 1;
    const ty = mag > 1e-4 ? cue.dy / mag : 0;
    const u = reduced ? 0.36 : t;
    const ease = 1 - Math.pow(1 - u, 2.6);
    const snap = reduced ? 0.42 : 1 - smoothstep(clamp(t / 0.35, 0, 1));
    const power = lvl === 0 ? 0.68 : lvl === 1 ? 0.84 : lvl === 2 ? 1.08 : 1.28;
    const sLen = power * (cue.narrow ? 0.72 : 1);
    const sWid = power * (cue.narrow ? 0.78 : 1);
    const col = cue.color || '#f5b82e', edge = cue.edge || '#ffffff';
    const dark = !!cue.dark, ink = !!cue.ink, TAU = Math.PI * 2;

    function drawWinner() {
      const reach = (ink ? 36 : 44) * sLen * lerp(0.54, 1.06, ease);
      const halfW = (ink ? 5.8 : 4.2) * sWid * lerp(1.06, 0.74, u);
      const tailX = -4.5 * sWid;
      ctx.save();
      ctx.translate(reach * 0.2, 0);
      ctx.scale(2.15, 1);
      const auraR = halfW * 2.05;
      const aura = ctx.createRadialGradient(0, 0, 0, 0, 0, auraR);
      aura.addColorStop(0, hexToRgba(dark ? edge : col, (dark ? 0.42 : 0.26) * vis));
      aura.addColorStop(0.52, hexToRgba(col, (dark ? 0.22 : 0.14) * vis));
      aura.addColorStop(1, hexToRgba(col, 0));
      ctx.fillStyle = aura;
      ctx.beginPath();
      ctx.arc(0, 0, auraR, 0, TAU);
      ctx.fill();
      ctx.restore();

      const bodyGrad = ctx.createLinearGradient(tailX, 0, reach, 0);
      bodyGrad.addColorStop(0, hexToRgba(col, (dark ? 0.16 : 0.3) * vis));
      bodyGrad.addColorStop(0.18, hexToRgba(col, (dark ? 0.84 : 0.94) * vis));
      bodyGrad.addColorStop(0.64, hexToRgba(dark ? edge : col, (dark ? 0.82 : 0.78) * vis));
      bodyGrad.addColorStop(1, hexToRgba(dark ? edge : col, 0));
      ctx.fillStyle = bodyGrad;
      ctx.beginPath();
      ctx.moveTo(tailX, 0);
      if (ink) {
        ctx.bezierCurveTo(-2.8 * sWid, -halfW * 0.95, reach * 0.26, -halfW * 1.18, reach, 0);
        ctx.bezierCurveTo(reach * 0.26, halfW * 1.18, -2.8 * sWid, halfW * 0.95, tailX, 0);
      } else {
        ctx.lineTo(3.5 * sWid, -halfW * 0.86);
        ctx.lineTo(reach, 0);
        ctx.lineTo(3.5 * sWid, halfW * 0.86);
      }
      ctx.closePath();
      ctx.fill();

      const r0 = ink ? reach * (0.02 + 0.12 * ease) - 1.5 * sWid : -1.2 * sWid;
      const r1 = ink ? Math.min(reach * 0.94, r0 + reach * 0.72) : reach * 0.84;
      const hiGrad = ctx.createLinearGradient(r0, 0, r1, 0);
      hiGrad.addColorStop(0, hexToRgba('#ffffff', (ink ? 0 : 0.52) * vis));
      hiGrad.addColorStop(0.32, hexToRgba('#ffffff', (dark ? 0.94 : 0.9) * vis));
      hiGrad.addColorStop(0.78, hexToRgba(dark ? edge : '#ffffff', (dark ? 0.68 : 0.52) * vis));
      hiGrad.addColorStop(1, hexToRgba('#ffffff', 0));
      ctx.fillStyle = hiGrad;
      ctx.beginPath();
      if (ink) {
        const midX = (r0 + r1) * 0.46;
        ctx.moveTo(r0, -halfW * 0.24);
        ctx.quadraticCurveTo(midX, -halfW * 0.82, r1, -halfW * 0.08);
        ctx.quadraticCurveTo(midX + 1.5 * sWid, -halfW * 0.2, r0, -halfW * 0.24);
      } else {
        ctx.moveTo(r0, 0);
        ctx.lineTo(3 * sWid, -halfW * 0.36);
        ctx.lineTo(r1, 0);
        ctx.lineTo(3 * sWid, halfW * 0.36);
        ctx.closePath();
      }
      ctx.fill();

      ctx.fillStyle = hexToRgba('#ffffff', (dark ? 0.94 : 0.88) * vis);
      ctx.beginPath();
      ctx.ellipse(0.6 * sWid, 0, (3.1 + snap * 1.9) * sWid, (1.9 + snap * 0.7) * sWid, 0, 0, TAU);
      ctx.fill();

      ctx.lineCap = 'round';
      for (let i = 0; i < lvl; i++) {
        const rp = reduced ? 0.32 + i * 0.24 : clamp(u * 1.18 - i * 0.16, 0, 1);
        if (rp > 0 && rp < 1) {
          const re = 1 - Math.pow(1 - rp, 2.2);
          const ra = (1 - smoothstep(clamp((rp - 0.15) / 0.85, 0, 1))) * vis * (dark ? 0.78 : 0.76);
          ctx.strokeStyle = hexToRgba(dark ? (i === 0 ? '#ffffff' : edge) : col, ra * (i === 0 ? 1 : 0.78));
          ctx.lineWidth = Math.max(1.15, (ink ? 2.15 : 1.5) * sWid * (1 - re * 0.42));
          ctx.beginPath();
          ctx.ellipse(lerp(1.5 * sLen, reach * (0.28 + i * 0.13), re), 0, (3.4 + re * (ink ? 9.5 : 12)) * sLen, (3.8 + re * (ink ? 7.6 : 6.4)) * sWid, 0, -1.06, 1.06);
          ctx.stroke();
        }
        const side = i % 2 === 0 ? -1 : 1;
        const sx = lerp(4 * sLen, reach * (0.62 + i * 0.16), ease);
        const sy = side * halfW * (0.92 + 0.44 * ease) * (i === 2 ? 0.64 : 1);
        const sa = vis * (1 - u * 0.52) * (dark ? 0.9 : 0.88);
        if (ink) {
          ctx.fillStyle = hexToRgba(dark ? edge : col, sa);
          ctx.beginPath();
          ctx.ellipse(sx, sy, (2.2 + 0.7 * (1 - u)) * sWid, 1.15 * sWid, side * 0.1, 0, TAU);
          ctx.fill();
        } else {
          ctx.strokeStyle = hexToRgba(dark ? '#ffffff' : col, sa);
          ctx.lineWidth = Math.max(1.1, 1.3 * sWid);
          ctx.beginPath();
          ctx.moveTo(sx - (4.5 + 3.5 * ease) * sLen, sy);
          ctx.lineTo(sx + 2 * sLen, sy);
          ctx.stroke();
        }
      }
    }

    function drawLoser() {
      const decel = 1 - Math.pow(1 - u, 3);
      const sinkX = Math.max(0, ty);
      const cutH = (6.4 + (ink ? 1.1 : 0.5)) * sWid * lerp(1.12, 0.74, u);
      const gap = (0.7 + ease * 2.1) * sWid, tilt = -1.6 * sWid * ease;

      ctx.lineCap = ink ? 'round' : 'butt';
      ctx.beginPath();
      ctx.moveTo(0, -gap);
      ctx.lineTo(tilt, -cutH);
      ctx.moveTo(0, gap);
      ctx.lineTo(tilt, cutH);
      if (!dark) {
        ctx.strokeStyle = hexToRgba('#16202e', 0.36 * vis);
        ctx.lineWidth = Math.max(2.3, (ink ? 3.8 : 3.2) * sWid * (1 - u * 0.28));
        ctx.stroke();
      }
      ctx.strokeStyle = hexToRgba(col, (dark ? 0.92 : 0.94) * vis);
      ctx.lineWidth = Math.max(1.5, (ink ? 2.7 : 2.1) * sWid * (1 - u * 0.3));
      ctx.stroke();
      if (snap > 0.04) {
        ctx.strokeStyle = hexToRgba('#ffffff', (dark ? 0.92 : 0.85) * vis * snap);
        ctx.lineWidth = Math.max(1.0, (ink ? 1.35 : 1.15) * sWid);
        ctx.stroke();
      }

      const rearRings = Math.min(2, cue.rings);
      for (let i = 0; i < rearRings; i++) {
        const rp = reduced ? 0.35 + i * 0.25 : clamp(u * 1.25 - i * 0.18, 0, 1);
        if (rp <= 0 || rp >= 1) continue;
        const re = 1 - Math.pow(1 - rp, 2.4);
        const ra = (1 - smoothstep(clamp((rp - 0.1) / 0.9, 0, 1))) * vis * (dark ? 0.54 : 0.6);
        const rBack = (2.5 + re * (7.5 + i * 4.5)) * sLen, rDrop = (1.2 + re * 3.8) * sWid;
        ctx.strokeStyle = hexToRgba(i === 0 ? col : (dark ? edge : col), ra);
        ctx.lineWidth = Math.max(1.1, (ink ? 1.8 : 1.35) * sWid * (1 - re * 0.45));
        ctx.beginPath();
        ctx.ellipse(-(rBack + sinkX * rDrop * 0.9) + ty * rDrop, tx * rDrop, (3.2 + re * 4.5) * sLen, (4.4 + re * (5.2 + i * 2.2)) * sWid, 0, Math.PI * 0.64, Math.PI * 1.36);
        ctx.stroke();
      }

      const segCount = lvl === 0 ? 2 : 3, trailSpan = (ink ? 27 : 31) * sLen;
      for (let k = 0; k < segCount; k++) {
        const drift = k * 2.5 * decel * sLen;
        const b0 = (3.6 + (k / segCount) * trailSpan) * lerp(0.54, 1.06, decel) + drift;
        const b1 = (3.6 + ((k + 0.62) / segCount) * trailSpan) * lerp(0.54, 1.02, decel) + drift;
        const s0 = (1.1 + k * 2.4 + (1.8 + k * 4.0) * (u * 0.35 + u * u * 0.65)) * sWid;
        const s1 = s0 + (1.4 + 2.8 * u) * sWid;
        const x0 = -(b0 + sinkX * s0 * 0.9) + ty * s0, y0 = tx * s0;
        const x1 = -(b1 + sinkX * s1 * 0.9) + ty * s1, y1 = tx * s1;
        const mx = (x0 + x1) * 0.5 + ty * 1.2 * sWid, my = (y0 + y1) * 0.5 + tx * 1.2 * sWid;
        const segA = vis * (1 - k * 0.22) * (dark ? 0.86 : 0.94);
        const segW = Math.max(1.25, ((ink ? 4.3 : 3.2) - k * 0.9) * sWid * (1 - u * 0.26));
        ctx.strokeStyle = hexToRgba(col, segA);
        ctx.lineWidth = segW;
        ctx.beginPath();
        ctx.moveTo(x0, y0);
        if (ink) ctx.quadraticCurveTo(mx, my, x1, y1);
        else ctx.lineTo(x1, y1);
        ctx.stroke();
        if (k < 2) {
          ctx.strokeStyle = hexToRgba(dark ? edge : '#ffffff', segA * (ink ? 0.48 : 0.58) * (0.3 + 0.7 * snap));
          ctx.lineWidth = Math.max(0.85, segW * 0.34);
          ctx.beginPath();
          ctx.moveTo(x0, y0 - 0.5 * sWid);
          if (ink) ctx.quadraticCurveTo(mx, my - 0.45 * sWid, x1, y1 - 0.35 * sWid);
          else ctx.lineTo(x1, y1 - 0.35 * sWid);
          ctx.stroke();
        }
      }

      const fragCount = lvl === 0 ? 0 : lvl === 1 ? 2 : lvl === 2 ? 4 : 6;
      const fDecel = 1 - Math.pow(1 - u, 2.8);
      for (let i = 0; i < fragCount; i++) {
        const side = i % 2 === 0 ? -1 : 1, band = i >> 1;
        const fBack = (4.5 + band * 6.5 + (7 + band * 6.5 + (i % 2) * 3.2) * fDecel) * sLen;
        const fLat = side * (2.6 + band * 1.8 + (4.2 + band * 2.1) * fDecel) * sWid;
        const fDrop = (1.5 + band * 1.7 + (6.8 + band * 3.6 + (i % 2) * 2.0) * (u * 0.3 + u * u * 0.7)) * sWid;
        const fx = -(fBack + sinkX * fDrop * 0.9) + ty * fDrop, fy = fLat + tx * fDrop;
        const fa = vis * (1 - band * 0.14) * (1 - u * 0.36) * (dark ? 0.9 : 0.94);
        ctx.fillStyle = hexToRgba(i === 0 && !ink && dark ? edge : col, fa);
        ctx.beginPath();
        if (ink) {
          const r = Math.max(0.95, (2.15 - band * 0.32) * sWid * (1 - u * 0.24));
          ctx.ellipse(fx, fy, r * 1.25, r * 0.8, side * 0.22 + u * 0.2, 0, TAU);
          ctx.fill();
          if (band === 0) {
            ctx.fillStyle = hexToRgba(dark ? '#ffffff' : edge, fa * 0.55);
            ctx.beginPath();
            ctx.arc(fx + r * 0.25, fy - r * 0.25, Math.max(0.45, r * 0.34), 0, TAU);
            ctx.fill();
          }
        } else {
          const len = Math.max(1.6, (3.4 - band * 0.5) * sLen * (1 - u * 0.22));
          const hw = Math.max(0.65, (1.0 - band * 0.12) * sWid);
          const rot = side * (0.32 + band * 0.28 + u * 0.45), ca = Math.cos(rot), sa = Math.sin(rot);
          ctx.moveTo(fx + ca * len, fy + sa * len);
          ctx.lineTo(fx - sa * hw, fy + ca * hw);
          ctx.lineTo(fx - ca * len * 0.75, fy - sa * len * 0.75);
          ctx.lineTo(fx + sa * hw, fy - ca * hw);
          ctx.closePath();
          ctx.fill();
        }
      }
    }

    ctx.save();
    ctx.translate(cue.x, cue.y);
    ctx.rotate(Math.atan2(ty, tx));
    if (cue.asWinner) drawWinner();
    else drawLoser();
    ctx.restore();
  }

  const paintVictimInk = global.createVictimInk && global.createVictimInk({clamp, smoothstep, mixHex, hexToRgba});

  function renderVictimContacts(ctx, nodes, state, theme, narrow, ink, scale) {
    if (!paintVictimInk || !state.visuals.sparks) return;
    for (const node of nodes) {
      const ev = node.event, age = state.time - ev.at;
      if (age < 0 || age > 2.1 || (state.focus && ev.opponent !== state.focus)) continue;
      // A trade contains two actual events with two victims. An unattributed kill supplies no dye.
      const victim = ev.kind === 'death' ? 0 : ev.kind === 'kill' ? ev.oppLane : -1;
      if (victim < 0 || !theme.lanes[victim]) continue;
      paintVictimInk(ctx, {x: node.x, y: node.y, age, color: theme.lanes[victim].main,
        seed: ev.index * 37 + victim, direction: victim === 0 ? -1 : 1,
        strength: state.visuals.sparks, reduced: state.reduced, dark: state.dark, narrow, ink, scale});
    }
  }

  function renderDuelFeedback(ctx, data, layout, geom, state, theme, ink) {
    var time = state.time;
    if (time < geom.start || time > geom.end) return;
    var activeOpponent = state.focus ? data.laneIndexById[state.focus] : 0;
    var step = Math.min(0.06, 3 / Math.max(1, geom.pxPerSec));
    ctx.save();
    ctx.beginPath();
    ctx.rect(layout.plotLeft, layout.stageTop - 14, layout.plotW, layout.stageH + 28);
    ctx.clip();
    for (var lane = 0; lane < 5; lane++) {
      var result = recentDuelOutcome(data, lane, time);
      if (!result || result.won === null || (activeOpponent &&
          ((lane && lane !== activeOpponent) || !(result.opponents & (1 << activeOpponent))))) continue;
      // The winner tracks the playhead. Lost ink only travels a few pixels after impact.
      var age = time - result.at;
      var coast = state.reduced ? 0 : (1 - Math.exp(-age * 9)) * Math.min(0.16, 9 / geom.pxPerSec);
      var at = result.won ? time : result.at + coast;
      var x = layout.plotLeft + (at - geom.start) * geom.pxPerSec;
      var head = evalLaneAtTime(data, lane, at, geom.detailFactor);
      var before = evalLaneAtTime(data, lane, Math.max(0, at - step), geom.detailFactor);
      var y = layout.stageTop + head.yFrac * layout.stageH;
      var vx = step * geom.pxPerSec, vy = (head.yFrac - before.yFrac) * layout.stageH;
      var len = Math.hypot(vx, vy) || 1;
      var pal = theme.lanes[lane];
      drawDuelOutcome(ctx, {
        x: x, y: y, dx: vx / len, dy: vy / len, age: age,
        asWinner: result.won, color: pal.main, edge: (ink ? pal.highlight : pal.core) || pal.main,
        dark: state.dark, ink: ink, level: state.visuals.sparks, rings: state.visuals.rings,
        reduced: state.reduced, narrow: layout.isNarrow
      });
    }
    ctx.restore();
  }

  function renderLiveComets(ctx, data, layout, geom, state, theme, dark) {
    var time = state.time;
    if (time < geom.start - 0.02) return;

    var headT = clamp(time, geom.start, geom.end);
    var headX = layout.plotLeft + ((headT - geom.start) / geom.span) * layout.plotW;
    var showHeads = time >= geom.start - 0.005 && time <= geom.end + 0.02;
    var isManualFocus = Boolean(state.focus);
    var rush = state.reduced ? 0 : clamp(state.rush || 0, 0, 1);
    var rushEase = smoothstep(rush);

    var baseTailDur = state.reduced
      ? Math.min(geom.span * 0.045, 0.9)
      : clamp(geom.span * 0.115, 1.40, 16.0);
    // Smoothly lengthen comet tails during quiet-interval rush
    var tailDuration = state.reduced
      ? baseTailDur
      : Math.min(geom.span * 0.42, baseTailDur * (1 + rushEase * 1.25));
    var tailStartT = Math.max(geom.start, time - tailDuration);

    var heads = [];
    for (var l = 0; l < 5; l++) {
      if (!state.laneWeights[l]) continue;
      var res = evalLiveHead(data, l, headT, geom.detailFactor);
      var hl = isLaneHighlighted(data, l, state.focus);
      var isManualDimmed = isManualFocus && !hl;
      var effEnergy = isManualDimmed ? 0 : 1;
      heads.push({
        lane: l,
        x: headX,
        y: layout.stageTop + res.yFrac * layout.stageH,
        z: res.z,
        state: res.state,
        prog: res.stateProgress,
        lostAtContact: Boolean(res.duel && res.duel.won === false && res.state === 'shatter'),
        inOrbit: res.inOrbit,
        hl: hl,
        isManualDimmed: isManualDimmed,
        energy: effEnergy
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
    ctx.rect(layout.plotLeft - 2, layout.stageTop - 16, layout.plotW + 18, layout.stageH + 32);
    ctx.clip();

    var tailSpan = Math.max(0.01, headT - tailStartT);
    var sampleCount = state.reduced ? 10 : clamp(Math.round(tailSpan * geom.pxPerSec / 8), 14, 30);

    for (var hi = 0; hi < heads.length; hi++) {
      var h = heads[hi];
      if (h.lostAtContact) continue;
      ctx.globalAlpha = state.laneWeights[h.lane];
      var headPal = resolveLanePalette(theme, h.lane, h.energy, h.isManualDimmed);
      var isActivelyShattered = h.state === 'shatter' && h.prog > 0.10;

      // 1. Tapered luminous plasma wake behind headX
      if (tailStartT < headT - 0.01 && !isActivelyShattered) {
        var tailPoints = [];
        for (var si = 0; si <= sampleCount; si++) {
          var frac = si / sampleCount;
          var tk = tailStartT + tailSpan * frac;
          var lr = evalLaneAtTime(data, h.lane, tk, geom.detailFactor);
          if (lr.state === 'shatter' && lr.stateProgress > 0.10) {
            tailPoints.length = 0;
            continue;
          }
          var u = clamp((tk - tailStartT) / Math.max(0.01, time - tailStartT), 0, 1);
          var ptE = h.energy;
          var tx = layout.plotLeft + ((tk - geom.start) / geom.span) * layout.plotW;
          var ty = layout.stageTop + lr.yFrac * layout.stageH;
          tailPoints.push({ x: tx, y: ty, u: u, e: ptE });
        }

        if (tailPoints.length >= 2) {
          var maxTailW = (h.lane === 0 ? 4.5 : 3.7) * (1 + h.z * 0.18) * (1 + rushEase * 0.14);
          if (h.state === 'victory' && !h.isManualDimmed) maxTailW *= 1.24;
          if (h.state === 'recover') maxTailW *= lerp(0.45, 0.92, h.prog);

          ctx.save();
          ctx.lineCap = 'round';
          for (var p = 0; p < tailPoints.length - 1; p++) {
            var aPt = tailPoints[p];
            var bPt = tailPoints[p + 1];
            var um = 0.5 * (aPt.u + bPt.u);
            var ease = um * um;
            if (ease < 0.01) continue;

            var em = 0.5 * (aPt.e + bPt.e);
            var segPal = h.isManualDimmed
              ? headPal
              : (Math.abs(em - h.energy) < 0.025 ? headPal : resolveLanePalette(theme, h.lane, em, false));
            var tailWScale = h.isManualDimmed ? 0.38 : (h.lane === 0 ? 1 : lerp(0.46, 1.0, em));
            var segW = maxTailW * tailWScale;
            var glowScale = h.isManualDimmed
              ? (dark ? 0.14 : 0.16)
              : (h.lane === 0 ? 1 : lerp(0.18 + rushEase * 0.14, 1.0, em));
            var coreScale = h.isManualDimmed
              ? (dark ? 0.18 : 0.22)
              : (h.lane === 0 ? 1 : lerp(0.32 + rushEase * 0.16, 1.0, em));

            ctx.strokeStyle = hexToRgba(segPal.glow, ease * (dark ? 0.35 : 0.22) * glowScale);
            ctx.lineWidth = segW * (1.2 + 1.65 * ease);
            ctx.beginPath();
            ctx.moveTo(aPt.x, aPt.y);
            ctx.lineTo(bPt.x, bPt.y);
            ctx.stroke();

            ctx.strokeStyle = hexToRgba(segPal.core, ease * (dark ? 0.86 : 0.74) * coreScale);
            ctx.lineWidth = Math.max(0.55, segW * 0.56 * ease);
            ctx.beginPath();
            ctx.moveTo(aPt.x, aPt.y);
            ctx.lineTo(bPt.x, bPt.y);
            ctx.stroke();
          }

          // Directional silk velocity filaments near head (extended smoothly under rush)
          var showFilaments = !state.reduced && !h.isManualDimmed && tailPoints.length >= 4 &&
            (h.lane === 0 || h.energy > 0.35 || rushEase > 0.12);
          if (showFilaments) {
            var filWeight = h.lane === 0
              ? (1 + rushEase * 0.25)
              : Math.max(smoothstep((h.energy - 0.35) / 0.65), rushEase * 0.36);
            var filLen = Math.min(tailPoints.length, Math.round(10 + rushEase * 10));
            var filStart = Math.max(0, tailPoints.length - filLen);
            ctx.lineWidth = 0.72;
            ctx.strokeStyle = hexToRgba(headPal.core, clamp((dark ? 0.32 : 0.26) * filWeight, 0, 0.55));
            for (var side = -1; side <= 1; side += 2) {
              ctx.beginPath();
              for (var fp = filStart; fp < tailPoints.length; fp++) {
                var fpt = tailPoints[fp];
                var spread = (1 - fpt.u) * (5.2 - rushEase * 1.4) * side;
                if (fp === filStart) ctx.moveTo(fpt.x, fpt.y + spread);
                else ctx.lineTo(fpt.x, fpt.y + spread);
              }
              ctx.stroke();
            }
          }
          ctx.restore();
        }
      }

      // 2. Live Comet Head Nucleus strictly at headX
      if (!showHeads) continue;

      ctx.save();
      var headSizeMult = h.isManualDimmed ? 0.72 : (h.lane === 0 ? 1 : lerp(0.78, 1.0, h.energy));
      var headScale = (h.lane === 0 ? 1.18 : 1.0) * (1 + h.z * 0.16) * headSizeMult;
      if (h.state === 'victory' && !h.isManualDimmed) headScale *= 1.18;
      if (h.state === 'recover') headScale *= lerp(0.52, 0.96, h.prog);

      if (isActivelyShattered) {
        var shatterAlpha = h.isManualDimmed
          ? (dark ? 0.24 : 0.28)
          : (h.lane === 0 ? 1 : lerp(0.45, 1.0, h.energy));
        var fade = clamp(1 - h.prog * 0.80, 0.16, 1);
        ctx.globalAlpha = state.laneWeights[h.lane] * shatterAlpha * fade;
        ctx.strokeStyle = headPal.main;
        ctx.lineWidth = 1.45;
        var brR = 4.6 * (1 + h.prog * 0.55);
        ctx.beginPath();
        ctx.arc(h.x, h.y, brR, 0.3, Math.PI * 1.1);
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(h.x, h.y, brR, Math.PI * 1.35, TWO_PI - 0.15);
        ctx.stroke();
        for (var fi = 0; fi < 4; fi++) {
          var fa = -0.8 + fi * 0.95 + h.lane * 0.5;
          var fr = 3.2 + h.prog * 10.5;
          var fx = h.x - Math.abs(Math.cos(fa)) * fr * 0.72;
          var fy = h.y + Math.sin(fa) * fr + h.prog * 3.5;
          ctx.fillStyle = headPal.core;
          ctx.beginPath();
          ctx.arc(fx, fy, 1.35 * (1 - h.prog * 0.55), 0, TWO_PI);
          ctx.fill();
        }
      } else {
        var haloIntensity = h.isManualDimmed
          ? (dark ? 0.16 : 0.20)
          : (h.lane === 0 ? 1 : lerp(0.24, 1.0, h.energy));
        var activeHaloBase = h.inOrbit ? 16.5 : 12.5;
        var haloBase = h.isManualDimmed
          ? 6.0
          : (h.lane === 0 ? activeHaloBase : lerp(7.2, activeHaloBase, h.energy));
        var haloR = haloBase * headScale;
        var halo = ctx.createRadialGradient(h.x, h.y, 0.8, h.x, h.y, haloR);
        halo.addColorStop(0, hexToRgba(headPal.core, (dark ? 0.94 : 0.80) * haloIntensity));
        halo.addColorStop(0.28, hexToRgba(headPal.main, (dark ? 0.54 : 0.44) * haloIntensity));
        halo.addColorStop(0.65, hexToRgba(headPal.glow, (dark ? 0.16 : 0.10) * haloIntensity));
        halo.addColorStop(1, hexToRgba(headPal.glow, 0));
        ctx.fillStyle = halo;
        ctx.beginPath();
        ctx.arc(h.x, h.y, haloR, 0, TWO_PI);
        ctx.fill();

        // Forward piercing spear-gleam on victory, self-lead, or quiet-interval rush
        if (!h.isManualDimmed && (h.lane === 0 || (h.state === 'victory' && h.energy > 0.4) || rushEase > 0.15)) {
          var spearAlpha = h.lane === 0 ? 1 : Math.max(h.energy, rushEase * 0.42);
          var needleLen = (h.state === 'victory' ? 19 : (h.lane === 0 ? 11 : 7)) * headScale * (1 + rushEase * 0.55);
          var ng = ctx.createLinearGradient(h.x - 4, h.y, h.x + needleLen, h.y);
          ng.addColorStop(0, hexToRgba(headPal.core, 0.90 * spearAlpha));
          ng.addColorStop(1, hexToRgba(headPal.core, 0));
          ctx.strokeStyle = ng;
          ctx.lineWidth = h.state === 'victory' ? 2.1 : (h.lane === 0 ? 1.25 : 0.9);
          ctx.beginPath();
          ctx.moveTo(h.x - 2, h.y);
          ctx.lineTo(h.x + needleLen, h.y);
          ctx.stroke();
        }

        var symAlpha = h.isManualDimmed
          ? (dark ? 0.30 : 0.34)
          : (h.lane === 0 ? 1.0 : lerp(dark ? 0.58 : 0.64, 1.0, h.energy));
        var symStrokeW = h.isManualDimmed ? 0.65 : (h.lane === 0 ? 0.9 : lerp(0.70, 0.9, h.energy));
        ctx.globalAlpha = state.laneWeights[h.lane] * symAlpha;
        drawGeometricSymbol(ctx, headPal.shape, h.x, h.y, 4.4 * headScale, headPal.main, headPal.core, symStrokeW);

        var coreDotAlpha = h.isManualDimmed ? 0.16 : (h.lane === 0 ? 1.0 : lerp(0.26, 1.0, h.energy));
        ctx.globalAlpha = state.laneWeights[h.lane] * symAlpha * coreDotAlpha;
        ctx.fillStyle = headPal.core;
        ctx.beginPath();
        ctx.arc(h.x, h.y, (h.lane === 0 ? 1.8 : lerp(1.15, 1.8, h.energy)) * headScale, 0, TWO_PI);
        ctx.fill();
      }
      ctx.restore();
    }
    ctx.restore();
  }

  function renderImpactBloomsAndMarkers(ctx, data, layout, geom, state, theme, dark, hoveredIndex) {
    var time = state.time;
    var selected = state.selected;
    var focusId = state.focus;

    ctx.save();
    ctx.beginPath();
    ctx.rect(layout.plotLeft - 6, layout.topPad - 4, layout.plotW + 14, layout.height - layout.topPad + 6);
    ctx.clip();

    // 1. Radiant nexus chord linking simultaneous same-second kills
    var prevSim = null;
    for (var si = 0; si < geom.visibleEvents.length; si++) {
      var sve = geom.visibleEvents[si];
      if (sve.event.coCount >= 2 && !sve.event.isWipe) {
        if (prevSim && Math.abs(prevSim.event.at - sve.event.at) <= 0.18) {
          var activeSim = time >= sve.event.at - 0.05;
          var simHL = isEventHighlighted(prevSim.event, focusId) || isEventHighlighted(sve.event, focusId);
          ctx.save();
          ctx.strokeStyle = hexToRgba(simHL ? theme.lanes[0].core : theme.mutedCore, (activeSim ? 0.58 : 0.24) * (simHL ? 1 : 0.25));
          ctx.lineWidth = activeSim ? 1.6 : 1;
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

    // 2. Finite intensity-graded impact halos/ripples, colliding-ray sparks + colorblind-safe event glyphs
    var visuals = state.visuals || DEFAULT_VISUALS;
    var ringsLevel = visuals.rings != null ? visuals.rings : DEFAULT_VISUALS.rings;
    var sparksLevel = visuals.sparks != null ? visuals.sparks : DEFAULT_VISUALS.sparks;
    var sparkBudget = 12;

    for (var i = 0; i < geom.visibleEvents.length; i++) {
      var ve = geom.visibleEvents[i];
      var ev = ve.event;
      var ex = ve.x;
      var ey = ve.y;
      var isSel = selected === ev.index;
      var isHov = hoveredIndex === ev.index;
      var isPast = time >= ev.at - 0.04;
      var evHL = isEventHighlighted(ev, focusId);
      var dt = time - ev.at;

      var oppPal = ev.oppLane >= 1 ? theme.lanes[ev.oppLane] : null;
      var selfPal = theme.lanes[0];
      var isMutedFocus = Boolean(focusId && !evHL);
      var mutedMainCol = (isSel || isHov) ? theme.dormantMain : theme.mutedMain;
      var mutedCoreCol = (isSel || isHov) ? theme.dormantCore : theme.mutedCore;
      var accent = isMutedFocus
        ? mutedMainCol
        : (ev.isWipe
          ? (ev.isWipeEnemy ? theme.wipeEnemy : theme.wipeAlly)
          : (oppPal ? oppPal.main : theme.unknownStroke));
      var coreCol = isMutedFocus
        ? mutedCoreCol
        : (ev.isWipe
          ? (ev.isWipeEnemy ? selfPal.core : theme.textPrimary)
          : (oppPal ? oppPal.core : selfPal.core));
      var glyphSelfMain = isMutedFocus ? mutedMainCol : selfPal.main;
      var glyphSelfCore = isMutedFocus ? mutedCoreCol : selfPal.core;

      var markerAlpha = evHL ? (isPast ? 1.0 : 0.56) : (isSel ? 0.84 : (isHov ? 0.78 : 0.28));

      var impactEnergy = 0;
      if (!state.reduced && dt >= -0.10 && dt <= 1.35) {
        impactEnergy = dt < 0 ? smoothstep((dt + 0.10) / 0.10) : Math.exp(-dt * 2.25);
      } else if (isSel && isPast) {
        impactEnergy = state.reduced ? 0.22 : 0.36;
      }

      var bloomEnergy = isMutedFocus ? impactEnergy * 0.30 : impactEnergy;
      var bloomCol = isMutedFocus ? theme.mutedGlow : (ev.isKill && !ev.isTrade ? selfPal.glow : accent);
      var bloomRingCol = isMutedFocus ? accent : (ev.isKill && !ev.isTrade ? selfPal.main : accent);

      // Intensity-graded event halos & ripples (strictly skipped at ringsLevel === 0)
      if (ringsLevel > 0 && bloomEnergy > 0.03 && (evHL || isSel)) {
        ctx.save();
        var ringScale = ringsLevel === 1 ? 0.68 : (ringsLevel === 2 ? 1.0 : 1.30);
        var ringAlphaGain = ringsLevel === 1 ? 0.72 : (ringsLevel === 2 ? 1.0 : 1.18);
        var expand = (!state.reduced && dt > 0 && dt <= 1.35) ? clamp(dt / 0.98, 0, 1) : 0.28;
        var ringR = ((ev.isTrade ? 13 : 10) + expand * (ev.isWipe ? 24 : 18)) * ringScale;

        var bgR = (13 + bloomEnergy * 12) * ringScale;
        var bgGrad = ctx.createRadialGradient(ex, ey, 1, ex, ey, bgR);
        bgGrad.addColorStop(0, hexToRgba(coreCol, clamp(0.46 * bloomEnergy * ringAlphaGain, 0, 0.85)));
        bgGrad.addColorStop(0.45, hexToRgba(bloomCol, clamp(0.25 * bloomEnergy * ringAlphaGain, 0, 0.55)));
        bgGrad.addColorStop(1, hexToRgba(bloomCol, 0));
        ctx.fillStyle = bgGrad;
        ctx.beginPath();
        ctx.arc(ex, ey, bgR, 0, TWO_PI);
        ctx.fill();

        ctx.strokeStyle = hexToRgba(bloomRingCol, clamp(0.70 * bloomEnergy * ringAlphaGain * (1 - expand * 0.52), 0, 1));
        ctx.lineWidth = (ev.isTrade ? 1.5 : 1.15) * (ringsLevel === 3 ? 1.18 : 1.0);
        if (ev.isDeath && !ev.isTrade) ctx.setLineDash([4, 3]);
        ctx.beginPath();
        ctx.arc(ex, ey, ringR, 0, TWO_PI);
        ctx.stroke();
        ctx.setLineDash([]);

        if (ev.isTrade) {
          ctx.strokeStyle = hexToRgba(isMutedFocus ? accent : selfPal.main, clamp(0.60 * bloomEnergy * ringAlphaGain * (1 - expand * 0.48), 0, 1));
          ctx.lineWidth = 1.1;
          ctx.beginPath();
          ctx.arc(ex, ey, ringR * 0.72, 0, TWO_PI);
          ctx.stroke();
        }

        // Level 2+: trailing secondary harmonic ripple
        if (ringsLevel >= 2 && !state.reduced && dt > 0.05 && dt <= 1.30) {
          var echoExp = clamp((dt - 0.05) / 1.05, 0, 1);
          var echoR = ringR * 1.24;
          ctx.strokeStyle = hexToRgba(bloomRingCol, clamp(0.36 * bloomEnergy * ringAlphaGain * (1 - echoExp * 0.72), 0, 0.65));
          ctx.lineWidth = 0.85;
          if (ev.isDeath && !ev.isTrade) ctx.setLineDash([3, 4]);
          ctx.beginPath();
          ctx.arc(ex, ey, echoR, 0, TWO_PI);
          ctx.stroke();
          ctx.setLineDash([]);
        }

        // Level 3: inner pulse wave + brief 4-point celestial cross-flare
        if (ringsLevel >= 3 && !state.reduced && !isMutedFocus && dt >= 0 && dt <= 0.65) {
          var flareFade = clamp(1 - dt / 0.65, 0, 1);
          ctx.strokeStyle = hexToRgba(coreCol, 0.52 * flareFade);
          ctx.lineWidth = 0.95;
          ctx.beginPath();
          ctx.arc(ex, ey, ringR * 0.54, 0, TWO_PI);
          ctx.stroke();

          if ((ev.isKill || ev.isTrade || ev.isWipe) && dt <= 0.34) {
            var crossFade = clamp(1 - dt / 0.34, 0, 1);
            var crossL = (12 + 12 * crossFade) * (ev.isWipe ? 1.25 : 1.0);
            ctx.strokeStyle = hexToRgba(coreCol, 0.78 * crossFade);
            ctx.lineWidth = 1.15;
            ctx.beginPath();
            ctx.moveTo(ex - crossL, ey);
            ctx.lineTo(ex + crossL, ey);
            ctx.moveTo(ex, ey - crossL * 0.72);
            ctx.lineTo(ex, ey + crossL * 0.72);
            ctx.stroke();
          }
        }
        ctx.restore();
      }

      // Intensity-graded colliding-ray shower sparks (strictly skipped at sparksLevel === 0 or reduced motion)
      if (sparksLevel > 0 && !state.reduced && !isMutedFocus && (evHL || isSel) && dt >= 0 && dt <= 0.86 && sparkBudget > 0) {
        sparkBudget--;
        ctx.save();
        var sparkDur = sparksLevel === 1 ? 0.62 : (sparksLevel === 2 ? 0.76 : 0.86);
        var sparkFade = clamp(1 - dt / sparkDur, 0, 1);
        if (sparkFade > 0.01) {
          var count = sparksLevel === 1
            ? (ev.isTrade ? 5 : 4)
            : (sparksLevel === 2 ? (ev.isTrade ? 10 : 8) : (ev.isTrade ? 16 : 14));
          var speedGain = sparksLevel === 1 ? 0.78 : (sparksLevel === 2 ? 1.0 : 1.28);

          // Colliding-ray flare spears right at contact peak (levels 2 & 3)
          if (sparksLevel >= 2 && dt <= 0.28) {
            var rayFade = clamp(1 - dt / 0.28, 0, 1);
            var rayCount = sparksLevel === 3 ? 6 : 4;
            ctx.lineCap = 'round';
            for (var ry = 0; ry < rayCount; ry++) {
              var rAng = (ry / rayCount) * TWO_PI + seededUnit(ev.index * 29 + ry * 7) * 0.45;
              var rIn = 3.5 + dt * 18;
              var rOut = rIn + (9 + seededUnit(ev.index * 13 + ry * 11) * 10) * speedGain * rayFade;
              var rayCol = ry % 2 === 0 ? (ev.isKill ? selfPal.core : coreCol) : accent;
              ctx.strokeStyle = hexToRgba(rayCol, 0.82 * rayFade);
              ctx.lineWidth = sparksLevel === 3 ? 1.45 : 1.1;
              ctx.beginPath();
              ctx.moveTo(ex + Math.cos(rAng) * rIn, ey + Math.sin(rAng) * rIn);
              ctx.lineTo(ex + Math.cos(rAng) * rOut, ey + Math.sin(rAng) * rOut);
              ctx.stroke();
            }
          }

          // Shower spark streaks + glowing heads
          ctx.lineCap = 'round';
          for (var sp = 0; sp < count; sp++) {
            var ang = (sp / count) * TWO_PI + seededUnit(ev.index * 19 + sp) * 0.55;
            var vel = (22 + seededUnit(ev.index * 7 + sp) * 20) * speedGain;
            var dragT = 1 - Math.exp(-dt * 2.8);
            var dist = 4 + vel * dragT * 0.62;
            var grav = dt * dt * 11;
            var sx = ex + Math.cos(ang) * dist;
            var sy = ey + Math.sin(ang) * dist + grav;
            var tailBack = Math.min(dist - 2, (3.2 + sparksLevel * 1.9) * sparkFade);
            var tx = sx - Math.cos(ang) * tailBack;
            var ty = sy - Math.sin(ang) * tailBack - dt * 2.2;
            var spCol = sp % 3 === 0 ? coreCol : (sp % 3 === 1 && ev.isKill ? selfPal.main : accent);

            if (tailBack > 1.2) {
              ctx.strokeStyle = hexToRgba(spCol, sparkFade * 0.62);
              ctx.lineWidth = Math.max(0.7, (0.95 + sparksLevel * 0.22) * sparkFade);
              ctx.beginPath();
              ctx.moveTo(tx, ty);
              ctx.lineTo(sx, sy);
              ctx.stroke();
            }

            ctx.fillStyle = hexToRgba(sp % 2 === 0 ? coreCol : spCol, sparkFade * 0.90);
            ctx.beginPath();
            ctx.arc(sx, sy, (1.15 + sparksLevel * 0.24) * sparkFade + 0.35, 0, TWO_PI);
            ctx.fill();
          }
        }
        ctx.restore();
      }

      ctx.save();
      ctx.globalAlpha = markerAlpha;
      var r = (isSel ? 6.6 : (isHov ? 5.8 : 4.8)) * (layout.isNarrow ? 0.94 : 1.0);
      drawEventGlyph(ctx, ev, ex, ey, r, theme, dark, accent, coreCol, glyphSelfMain, glyphSelfCore, isMutedFocus);
      ctx.restore();

      if (isHov && !isSel) {
        ctx.save();
        ctx.strokeStyle = hexToRgba(theme.textPrimary, 0.55);
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.arc(ex, ey, r + 5.5, 0, TWO_PI);
        ctx.stroke();
        ctx.restore();
      }

      if (isSel) {
        ctx.save();
        var stemColor = isMutedFocus ? accent : (ev.isKill && !ev.isTrade ? selfPal.main : accent);
        var rr = r + 7.5;
        ctx.strokeStyle = hexToRgba(stemColor, isMutedFocus ? 0.72 : 0.94);
        ctx.lineWidth = isMutedFocus ? 1.35 : 1.5;
        var arcSpan = 0.48;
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

  function renderPlayheadOverlay(ctx, layout, start, end, state, theme, dark, hoverPlotX) {
    var span = Math.max(0.1, end - start);
    var time = state.time;
    var clampedT = clamp(time, start, end);
    var headX = layout.plotLeft + ((clampedT - start) / span) * layout.plotW;
    var inWindow = time >= start - 0.01 && time <= end + 0.01;
    var rulerY = layout.topPad - 1.5;
    var lineBot = layout.stageBottom + 4;
    var pillRect = null;

    ctx.save();

    if (hoverPlotX !== null && hoverPlotX >= layout.plotLeft && hoverPlotX <= layout.plotRight) {
      var hx = Math.round(hoverPlotX) + 0.5;
      ctx.fillStyle = hexToRgba(theme.textSecondary, 0.45);
      ctx.beginPath();
      ctx.moveTo(hx, rulerY + 1);
      ctx.lineTo(hx - 3.5, rulerY - 4.5);
      ctx.lineTo(hx + 3.5, rulerY - 4.5);
      ctx.closePath();
      ctx.fill();
    }

    if (inWindow) {
      var pxLine = Math.round(headX) + 0.5;
      var timeText = formatTime(time, span < 45);
      ctx.font = '600 10.5px ' + FONT_MONO;
      var tw = ctx.measureText(timeText).width;
      var pw = tw + 14;
      var ph = 17;
      var px = clamp(headX - pw * 0.5, layout.plotLeft, layout.plotRight - pw);
      var py = 4;
      pillRect = { x: px, y: py, w: pw, h: ph };

      if (theme.playheadGlow) {
        ctx.strokeStyle = theme.playheadGlow;
        ctx.lineWidth = 4;
        ctx.beginPath();
        ctx.moveTo(pxLine, rulerY);
        ctx.lineTo(pxLine, lineBot);
        ctx.stroke();
      }

      var stemTop = (headX >= px + 3 && headX <= px + pw - 3) ? (py + ph) : rulerY;
      ctx.strokeStyle = theme.playheadLine;
      ctx.lineWidth = 1.35;
      ctx.beginPath();
      ctx.moveTo(pxLine, stemTop);
      ctx.lineTo(pxLine, lineBot);
      ctx.stroke();

      ctx.fillStyle = theme.playheadJewel;
      ctx.beginPath();
      ctx.moveTo(pxLine, rulerY + 3.5);
      ctx.lineTo(pxLine - 3.5, rulerY - 2.5);
      ctx.lineTo(pxLine + 3.5, rulerY - 2.5);
      ctx.closePath();
      ctx.fill();

      ctx.fillStyle = theme.playheadPillBg;
      ctx.strokeStyle = theme.playheadPillBorder;
      ctx.lineWidth = 1;
      roundRectPath(ctx, px, py, pw, ph, 5);
      ctx.fill();
      ctx.stroke();

      ctx.fillStyle = theme.textPrimary;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(timeText, px + pw * 0.5, py + ph * 0.5 + 0.5);
    }

    ctx.restore();
    return pillRect;
  }

  // ---------------- Full-Match '交锋星图' (Encounter Star Chart) ----------------

  function buildFullViewModel(data, layout, start, end) {
    var span = Math.max(0.1, end - start);
    var pxPerSec = layout.plotW / span;
    var selfY = layout.stageTop + data.lanes[0].baseFrac * layout.stageH;

    function timeToX(t) {
      return layout.plotLeft + ((t - start) / span) * layout.plotW;
    }

    // Collect real events inside [start, end]
    var inEvents = [];
    for (var i = 0; i < data.events.length; i++) {
      var ev = data.events[i];
      if (ev.at >= start - 0.05 && ev.at <= end + 0.05) {
        inEvents.push(ev);
      }
    }

    // Group real events into authentic encounter clusters (respecting model groups & visual legibility)
    var minGapSec = clamp(24 / Math.max(0.5, pxPerSec), 2.8, 7.5);
    var rawClusters = [];
    var cur = null;

    for (var ei = 0; ei < inEvents.length; ei++) {
      var e = inEvents[ei];
      if (!cur) {
        cur = [e];
      } else {
        var prev = cur[cur.length - 1];
        var sameGroup = prev.groupId >= 0 && e.groupId === prev.groupId;
        var closeInTime = (e.at - prev.at) <= minGapSec;
        if (sameGroup || closeInTime) {
          cur.push(e);
        } else {
          rawClusters.push(cur);
          cur = [e];
        }
      }
    }
    if (cur && cur.length > 0) rawClusters.push(cur);

    var clusters = [];
    var eventNodes = [];
    var clusterById = Object.create(null);

    for (var ci = 0; ci < rawClusters.length; ci++) {
      var evs = rawClusters[ci];
      var firstAt = evs[0].at;
      var lastAt = evs[evs.length - 1].at;
      var sumAt = 0;
      var kills = 0;
      var deaths = 0;
      var tradeEvents = 0;
      var wipeEnemy = 0;
      var wipeAlly = 0;
      var unknownDeaths = 0;
      var oppSet = Object.create(null);
      var oppLanes = [];
      var oppIds = [];
      var perOpp = Object.create(null);
      var featureEv = null;
      var firstRealEv = null;

      for (var k = 0; k < evs.length; k++) {
        var item = evs[k];
        sumAt += item.at;
        if (item.isWipeEnemy) wipeEnemy++;
        else if (item.isWipeAlly) wipeAlly++;
        else if (item.isKill) kills++;
        else {
          deaths++;
          if (!item.opponent) unknownDeaths++;
        }
        if (item.isTrade) tradeEvents++;
        if (data.featureByEvent[item.index] && !featureEv) featureEv = item;
        if (item.opponent && !firstRealEv) firstRealEv = item;

        if (item.oppLane >= 1 && item.oppLane <= 4 && item.opponent) {
          if (!oppSet[item.oppLane]) {
            oppSet[item.oppLane] = true;
            oppLanes.push(item.oppLane);
          }
          if (!perOpp[item.opponent]) {
            perOpp[item.opponent] = {
              oppId: item.opponent,
              oppLane: item.oppLane,
              kills: 0,
              deaths: 0,
              trades: 0,
              events: [],
              featureEvent: null
            };
          }
          var po = perOpp[item.opponent];
          po.events.push(item);
          if (item.isKill) po.kills++;
          else if (item.isDeath) po.deaths++;
          if (item.isTrade) po.trades++;
          if (data.featureByEvent[item.index] && !po.featureEvent) po.featureEvent = item;
        }
      }

      oppLanes.sort(function (a, b) { return a - b; });
      for (var ol = 0; ol < oppLanes.length; ol++) {
        oppIds.push(data.lanes[oppLanes[ol]].id);
      }

      var trades = Math.ceil(tradeEvents / 2);
      var total = evs.length;
      var centerAt = sumAt / total;
      var x0 = timeToX(firstAt);
      var x1 = timeToX(lastAt);
      var cx = timeToX(centerAt);
      var hasWipe = wipeEnemy > 0 || wipeAlly > 0;
      var intensity = clamp(
        (total - 1) / 4.2 + (hasWipe ? 0.34 : 0) + (oppLanes.length >= 2 ? 0.22 : 0) + (trades > 0 ? 0.14 : 0),
        0.16,
        1.0
      );
      var isHotSpot = total >= 3 || (total >= 2 && (oppLanes.length >= 2 || hasWipe)) || Boolean(featureEv);
      var radius = clamp(5.2 + Math.sqrt(total) * 2.5 + (hasWipe ? 1.5 : 0), 6.2, layout.isNarrow ? 11.5 : 13.5);
      var primaryEvent = featureEv || firstRealEv || evs[0];

      var cObj = {
        id: ci,
        events: evs,
        eventIndices: evs.map(function (it) { return it.index; }),
        firstAt: firstAt,
        lastAt: lastAt,
        centerAt: centerAt,
        x0: x0,
        x1: x1,
        x: cx,
        y: selfY,
        kills: kills,
        deaths: deaths,
        trades: trades,
        wipeEnemy: wipeEnemy,
        wipeAlly: wipeAlly,
        unknownDeaths: unknownDeaths,
        hasWipe: hasWipe,
        total: total,
        net: kills - deaths,
        oppLanes: oppLanes,
        oppIds: oppIds,
        perOpp: perOpp,
        hasFeature: Boolean(featureEv),
        primaryEvent: primaryEvent,
        primaryEventIndex: primaryEvent.index,
        intensity: intensity,
        isHotSpot: isHotSpot,
        radius: radius
      };
      clusters.push(cObj);
      clusterById[ci] = cObj;

      // Place each real event star at its authentic timestamp & real participant lane
      var laneBuckets = Object.create(null);
      for (var ek = 0; ek < evs.length; ek++) {
        var evItem = evs[ek];
        var laneRow = evItem.isWipe ? -1 : (evItem.oppLane >= 1 ? evItem.oppLane : 0);
        var ex = timeToX(evItem.at);
        var baseEy = evItem.isWipe
          ? layout.stageTop + 10
          : layout.stageTop + data.lanes[laneRow].baseFrac * layout.stageH;

        var bucket = laneBuckets[laneRow];
        if (!bucket) {
          bucket = [];
          laneBuckets[laneRow] = bucket;
        }
        var collideCount = 0;
        for (var bi = 0; bi < bucket.length; bi++) {
          if (Math.abs(bucket[bi].x - ex) < 10) collideCount++;
        }
        var yJitter = 0;
        if (collideCount > 0) {
          var sign = collideCount % 2 === 1 ? -1 : 1;
          var tier = Math.ceil(collideCount / 2);
          yJitter = sign * tier * 7.5;
        }
        var node = {
          event: evItem,
          clusterId: ci,
          cluster: cObj,
          x: ex,
          y: clamp(baseEy + yJitter, layout.stageTop + 8, layout.stageBottom - 8)
        };
        bucket.push(node);
        eventNodes.push(node);
      }
    }

    // Authentic kernel fight density along real-time horizontal axis
    var sampleN = clamp(Math.round(layout.plotW / 6), 56, 150);
    var dXs = new Float32Array(sampleN);
    var dAll = new Float32Array(sampleN);
    var dNet = new Float32Array(sampleN);
    var dByLane = [
      null,
      new Float32Array(sampleN),
      new Float32Array(sampleN),
      new Float32Array(sampleN),
      new Float32Array(sampleN)
    ];
    var sigma = clamp(span * 0.022, 1.8, 5.2);
    var inv2Sig2 = 1 / (2 * sigma * sigma);
    var maxAll = 0;
    var maxByLane = [0, 0, 0, 0, 0];

    for (var sIdx = 0; sIdx < sampleN; sIdx++) {
      var u = sIdx / (sampleN - 1);
      var ts = start + u * span;
      dXs[sIdx] = layout.plotLeft + u * layout.plotW;
      var sumA = 0;
      var sumN = 0;
      var l1 = 0, l2 = 0, l3 = 0, l4 = 0;
      for (var je = 0; je < inEvents.length; je++) {
        var jev = inEvents[je];
        var dt = ts - jev.at;
        if (Math.abs(dt) > sigma * 3.4) continue;
        var w = Math.exp(-(dt * dt) * inv2Sig2) * (jev.isWipe ? 1.25 : 1.0);
        sumA += w;
        if (jev.isKill || jev.isWipeEnemy) sumN += w;
        else if (jev.isDeath || jev.isWipeAlly) sumN -= w;
        if (jev.oppLane === 1) l1 += w;
        else if (jev.oppLane === 2) l2 += w;
        else if (jev.oppLane === 3) l3 += w;
        else if (jev.oppLane === 4) l4 += w;
      }
      dAll[sIdx] = sumA;
      dNet[sIdx] = sumN;
      dByLane[1][sIdx] = l1;
      dByLane[2][sIdx] = l2;
      dByLane[3][sIdx] = l3;
      dByLane[4][sIdx] = l4;
      if (sumA > maxAll) maxAll = sumA;
      if (l1 > maxByLane[1]) maxByLane[1] = l1;
      if (l2 > maxByLane[2]) maxByLane[2] = l2;
      if (l3 > maxByLane[3]) maxByLane[3] = l3;
      if (l4 > maxByLane[4]) maxByLane[4] = l4;
    }

    return {
      start: start,
      end: end,
      span: span,
      pxPerSec: pxPerSec,
      selfY: selfY,
      clusters: clusters,
      clusterById: clusterById,
      eventNodes: eventNodes,
      density: {
        n: sampleN,
        xs: dXs,
        all: dAll,
        net: dNet,
        byLane: dByLane,
        maxAll: maxAll,
        maxByLane: maxByLane
      }
    };
  }

  function formatClusterTally(kills, deaths, trades, wipeEnemy, wipeAlly) {
    var parts = [];
    if (kills > 0) parts.push('+' + kills);
    if (deaths > 0) parts.push('-' + deaths);
    if (parts.length === 0) {
      if (wipeEnemy > 0) return '✦团灭';
      if (wipeAlly > 0) return '◌团灭';
      return '';
    }
    var txt = parts.join('/');
    if (trades > 0 && kills === deaths && kills === trades) {
      txt = '◈' + txt;
    }
    if (wipeEnemy > 0) txt += ' ✦';
    else if (wipeAlly > 0) txt += ' ◌';
    return txt;
  }

  function layerVisibilityTiers(weights) {
    let mask = 1;
    const partials = [];
    for (let l = 1; l < 5; l++) {
      const w = weights ? weights[l] : 0;
      if (w >= 1) mask |= 1 << l;
      else if (w > 1e-4) partials.push({ l, w });
    }
    partials.sort((a, b) => b.w - a.w);
    const groups = [];
    for (let i = 0; i < partials.length; i++) {
      const p = partials[i];
      const last = groups[groups.length - 1];
      if (last && Math.abs(last.w - p.w) <= 1e-6) last.mask |= 1 << p.l;
      else groups.push({ w: p.w, mask: 1 << p.l });
    }
    const tiers = [{ mask, alpha: 1 }];
    for (let i = 0; i < groups.length; i++) {
      mask |= groups[i].mask;
      const nextW = i + 1 < groups.length ? groups[i + 1].w : 0;
      const alpha = (groups[i].w - nextW) / (1 - nextW);
      if (alpha > 1e-4) tiers.push({ mask, alpha });
    }
    return tiers;
  }

  function strokeRestingLane(ctx, path, palette, weight, ink, dark, narrow) {
    if (!ctx || !path || !palette || !palette.main) return;

    const active = clamp(Number.isFinite(weight) ? weight : 0, 0, 1);
    const rest = 1 - smoothstep(active);
    if (rest <= 0.005) return;

    const isInk = Boolean(ink);
    const isDark = Boolean(dark);
    const isNarrow = Boolean(narrow);

    const baseHex = isDark
      ? (palette.core
          ? mixHex(palette.main, palette.core, 0.2)
          : mixHex(palette.main, '#d8e2f0', 0.14))
      : (palette.deep
          ? mixHex(palette.main, palette.deep, 0.44)
          : mixHex(palette.main, '#384457', 0.28));

    const neutralHex = isDark ? '#8d9cb5' : '#4f5d72';
    const desat = isInk ? (isDark ? 0.3 : 0.28) : (isDark ? 0.36 : 0.34);
    const strokeHex = mixHex(baseHex, neutralHex, desat);

    const baseAlpha = isDark ? (isInk ? 0.30 : 0.27) : (isInk ? 0.32 : 0.30);
    const alpha = baseAlpha * rest;
    // CSS-pixel widths keep faint threads readable on both Retina and single-density surfaces.
    const width = isNarrow ? 0.95 : (isInk ? 1.08 : 1.0);

    ctx.save();
    ctx.globalCompositeOperation = 'source-over';
    ctx.shadowBlur = 0;
    ctx.shadowColor = 'rgba(0,0,0,0)';
    ctx.setLineDash([]);
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.lineWidth = width;
    ctx.strokeStyle = hexToRgba(strokeHex, alpha);
    ctx.stroke(path);
    ctx.restore();
  }

  // Reuse the actual tangent/subduction geometry. X coordinates are world pixels for local tiles,
  // or screen pixels when the atlas provides an offset. No separate timeline is synthesized.
  function laneCurvePaths(data, layout, geom, x0, x1, offset) {
    const paths = [];
    for (let lane = 0; lane < 5; lane++) {
      const path = new Path2D();
      paths.push(path);
      if (!geom || geom.n < 2) {
        const y = layout.stageTop + data.lanes[lane].baseFrac * layout.stageH;
        path.moveTo(offset + x0, y);
        path.lineTo(offset + x1, y);
        continue;
      }
      const xs = geom.xs, ys = geom.laneY[lane];
      let started = false;
      for (let i = 1; i < geom.n; i++) {
        if (xs[i] < x0) continue;
        if (xs[i - 1] > x1) break;
        const start = Math.max(x0, xs[i-1]), end = Math.min(x1, xs[i]);
        const span = xs[i] - xs[i-1];
        if (span <= 0 || end <= start) continue;
        if (!started) {
          path.moveTo(offset + start, lerp(ys[i-1], ys[i], (start-xs[i-1])/span));
          started = true;
        }
        path.lineTo(offset + end, lerp(ys[i-1], ys[i], (end-xs[i-1])/span));
      }
    }
    return paths;
  }

  // In a four-way transition, combine only the closest fading values to bound GPU surfaces.
  function limitFadeVariants(weights, maxLayers) {
    const result = weights.slice();
    if (maxLayers === 1) return result.map(w => w > 0 ? 1 : 0);
    const groups = [];
    for (let lane = 1; lane < result.length; lane++) {
      const w = result[lane];
      if (w > 0 && w < 1) groups.push({w, lanes:[lane]});
    }
    groups.sort((a,b) => a.w - b.w);
    while (groups.length > maxLayers - 1) {
      let nearest = 0;
      for (let i = 1; i + 1 < groups.length; i++) {
        if (groups[i+1].w - groups[i].w < groups[nearest+1].w - groups[nearest].w) nearest = i;
      }
      const a = groups[nearest], b = groups[nearest+1];
      a.w = (a.w*a.lanes.length + b.w*b.lanes.length)/(a.lanes.length+b.lanes.length);
      a.lanes.push(...b.lanes);
      groups.splice(nearest+1,1);
    }
    groups.forEach(g => g.lanes.forEach(lane => { result[lane] = g.w; }));
    return result;
  }

  function drawFullLaneRails(ctx, data, layout, theme, dark, focusId, ink, weights, paths) {
    const hasFocus = focusId != null && focusId !== '';
    ctx.save();
    if (ctx.setLineDash) ctx.setLineDash([]);
    ctx.lineCap = 'butt';
    for (let l = 0; l < 5; l++) {
      const w = weights ? weights[l] : 1;
      const lane = data.lanes[l];
      const c = theme.lanes[l];
      if (!lane || !c) continue;
      if (l && !hasFocus) strokeRestingLane(ctx, paths[l], c, w, ink, dark, layout.isNarrow);
      if (!(w > 0)) continue;
      const isSelf = l === 0;
      const hi = isLaneHighlighted(data, l, focusId);
      const a = clamp(w, 0, 1) * (hi ? 1 : (isSelf ? 0.55 : 0.28));
      ctx.strokeStyle = hexToRgba(c.main, clamp(a * (dark ? (isSelf ? 0.26 : 0.16) : (isSelf ? 0.22 : 0.14)), 0, 1));
      ctx.lineWidth = isSelf ? 4.5 : (hasFocus && hi ? 3.5 : 2.8);
      ctx.stroke(paths[l]);
      const coreHex = dark ? ((isSelf || (hasFocus && hi)) ? (c.core || c.main) : c.main) : (c.deep || c.main);
      const coreScale = dark ? (isSelf ? 0.88 : 0.64) : (isSelf ? 0.84 : 0.6);
      ctx.strokeStyle = hexToRgba(coreHex, clamp(a * coreScale, 0, 1));
      ctx.lineWidth = isSelf ? 1.75 : (hasFocus && hi ? 1.4 : 1.15);
      ctx.stroke(paths[l]);
    }
    ctx.restore();
  }

  function renderFullStarChart(ctx, data, layout, fullModel, state, theme, dark, hoveredIndex, hoveredClusterId, hoverPlotX) {
    var focusId = state.focus;
    var focusLaneIdx = focusId && data.laneIndexById[focusId] != null ? data.laneIndexById[focusId] : -1;
    var selfY = fullModel.selfY;
    var clusters = fullModel.clusters;
    var eventNodes = fullModel.eventNodes;
    var density = fullModel.density;
    var isInk = state.visuals && state.visuals.style === 'ink' && Boolean(global.CometInk);
    var ringsLevel = state.visuals ? state.visuals.rings : DEFAULT_VISUALS.rings;

    // 1. Real-time horizontal axis & architectural grid ticks
    renderTimeGrid(ctx, layout, fullModel.start, fullModel.end, theme, 0, state.reduced);

    ctx.save();
    ctx.beginPath();
    ctx.rect(layout.plotLeft - 2, layout.topPad - 2, layout.plotW + 4, layout.height - layout.topPad + 2);
    ctx.clip();

    drawFullLaneRails(ctx, data, layout, theme, dark, focusId, isInk, state.laneWeights, fullModel.lanePaths);

    // 2. Authentic Fight Density Terrain (bottom horizon)
    if (isInk && typeof global.CometInk.renderFullDensity === 'function') {
      global.CometInk.renderFullDensity(ctx, layout, fullModel, theme, dark, focusId, focusLaneIdx);
    } else if (density.n > 1 && density.maxAll > 0.001) {
      var baseBot = layout.stageBottom + 3;
      var maxAmp = layout.isNarrow ? 26 : 36;
      var normDenom = Math.max(1.2, density.maxAll);

      // Overall density silhouette
      ctx.beginPath();
      ctx.moveTo(density.xs[0], baseBot);
      for (var di = 0; di < density.n; di++) {
        var amp = (density.all[di] / normDenom) * maxAmp;
        ctx.lineTo(density.xs[di], baseBot - amp);
      }
      ctx.lineTo(density.xs[density.n - 1], baseBot);
      ctx.closePath();
      ctx.fillStyle = focusId ? hexToRgba(theme.mutedGlow, dark ? 0.08 : 0.065) : theme.densityFill;
      ctx.fill();

      ctx.beginPath();
      for (var ds = 0; ds < density.n; ds++) {
        var ampS = (density.all[ds] / normDenom) * maxAmp;
        if (ds === 0) ctx.moveTo(density.xs[ds], baseBot - ampS);
        else ctx.lineTo(density.xs[ds], baseBot - ampS);
      }
      ctx.strokeStyle = focusId ? hexToRgba(theme.mutedMain, 0.22) : theme.densityStroke;
      ctx.lineWidth = focusId ? 0.9 : 1.25;
      ctx.stroke();

      // Focused opponent's authentic engagement density overlay
      if (focusLaneIdx >= 1 && focusLaneIdx <= 4 && density.maxByLane[focusLaneIdx] > 0.001) {
        var fArr = density.byLane[focusLaneIdx];
        var fMax = Math.max(1.0, density.maxByLane[focusLaneIdx]);
        var fCol = theme.lanes[focusLaneIdx].main;

        ctx.beginPath();
        ctx.moveTo(density.xs[0], baseBot);
        for (var fi = 0; fi < density.n; fi++) {
          var fAmp = (fArr[fi] / fMax) * (maxAmp * 0.92);
          ctx.lineTo(density.xs[fi], baseBot - fAmp);
        }
        ctx.lineTo(density.xs[density.n - 1], baseBot);
        ctx.closePath();
        ctx.fillStyle = hexToRgba(fCol, dark ? 0.22 : 0.16);
        ctx.fill();

        ctx.beginPath();
        for (var fs = 0; fs < density.n; fs++) {
          var fAmpS = (fArr[fs] / fMax) * (maxAmp * 0.92);
          if (fs === 0) ctx.moveTo(density.xs[fs], baseBot - fAmpS);
          else ctx.lineTo(density.xs[fs], baseBot - fAmpS);
        }
        ctx.strokeStyle = hexToRgba(fCol, 0.72);
        ctx.lineWidth = 1.45;
        ctx.stroke();
      }
    }

    // 3. Quiet Match Empty State (no invented events!)
    if (clusters.length === 0) {
      ctx.save();
      ctx.font = '500 12px ' + FONT_SANS;
      ctx.fillStyle = theme.textMuted;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText('本局暂无直接交锋记录 · 拖动时间轴可查看全局时刻', layout.plotLeft + layout.plotW * 0.5, layout.stageTop + layout.stageH * 0.48);
      ctx.restore();
    }

    // 4. Wipeout Vertical Harmonic / Ink Wash Bands
    if (isInk && typeof global.CometInk.renderWipeBands === 'function') {
      global.CometInk.renderWipeBands(ctx, layout, eventNodes, state, theme, dark);
    } else {
      renderWipeBands(ctx, layout, eventNodes, state, theme, dark);
    }

    // 5. Encounter Clusters: Vertical Span Columns, Hot-Spot Coronas & Constellation Spokes
    var tallyLabels = [];
    var focusedClusterCount = 0;
    for (var ci = 0; ci < clusters.length; ci++) {
      var c = clusters[ci];
      var oppInfo = focusId ? (c.perOpp[focusId] || null) : null;
      var clusterActive = !focusId || Boolean(oppInfo);
      if (clusterActive) focusedClusterCount++;
      var isHovCluster = hoveredClusterId === c.id;
      var containsSel = false;
      for (var se = 0; se < c.events.length; se++) {
        if (c.events[se].index === state.selected) {
          containsSel = true;
          break;
        }
      }

      var cKills = oppInfo ? oppInfo.kills : c.kills;
      var cDeaths = oppInfo ? oppInfo.deaths : c.deaths;
      var cTrades = oppInfo ? Math.ceil(oppInfo.trades / 2) : c.trades;
      var cWipeE = focusId ? 0 : c.wipeEnemy;
      var cWipeA = focusId ? 0 : c.wipeAlly;
      var cTotal = oppInfo ? oppInfo.events.length : c.total;

      var outcomeCol;
      if (!clusterActive) {
        outcomeCol = theme.mutedMain;
      } else if (focusLaneIdx >= 1) {
        outcomeCol = theme.lanes[focusLaneIdx].main;
      } else if (cKills > cDeaths || (cKills === 0 && cDeaths === 0 && cWipeE > 0)) {
        outcomeCol = theme.lanes[0].main;
      } else if (cDeaths > cKills) {
        outcomeCol = theme.lossAccent;
      } else {
        outcomeCol = dark ? '#b8c8e8' : '#4b5a73';
      }

      // Vertical time-span encounter column & hot-spot corona/stamp
      if (isInk && typeof global.CometInk.renderFullClusterStamp === 'function') {
        global.CometInk.renderFullClusterStamp(
          ctx, c, layout, selfY, outcomeCol, theme, dark, clusterActive, isHovCluster, containsSel, state
        );
      } else {
        var spanW = Math.max(14, (c.x1 - c.x0) + 12);
        var bandLeft = 0.5 * (c.x0 + c.x1) - spanW * 0.5;
        var bandTop = layout.stageTop + 14;
        var bandH = layout.stageH - 18;

        ctx.save();
        if (clusterActive) {
          var colFill = (c.isHotSpot || isHovCluster || containsSel)
            ? (isHovCluster ? hexToRgba(outcomeCol, dark ? 0.14 : 0.11) : theme.clusterHotBand)
            : theme.clusterBand;
          ctx.fillStyle = colFill;
          roundRectPath(ctx, bandLeft, bandTop, spanW, bandH, 6);
          ctx.fill();

          if (c.isHotSpot || isHovCluster || containsSel) {
            ctx.strokeStyle = hexToRgba(outcomeCol, isHovCluster ? 0.52 : (containsSel ? 0.36 : (dark ? 0.24 : 0.22)));
            ctx.lineWidth = isHovCluster ? 1.25 : 0.9;
            roundRectPath(ctx, bandLeft, bandTop, spanW, bandH, 6);
            ctx.stroke();
          }
        } else {
          ctx.fillStyle = hexToRgba(theme.mutedGlow, dark ? 0.04 : 0.035);
          roundRectPath(ctx, bandLeft, bandTop, spanW, bandH, 6);
          ctx.fill();
        }
        ctx.restore();

        // Hot-spot subtle celestial corona around self nexus (suppressed at rings=0 or reduced motion)
        if (clusterActive && c.isHotSpot && !state.reduced && ringsLevel > 0) {
          var corScale = ringsLevel === 1 ? 0.78 : (ringsLevel === 2 ? 1.0 : 1.20);
          var corR = c.radius * (dark ? 2.5 : 2.1) * corScale;
          var corHex = (!dark && outcomeCol === theme.lanes[0].main) ? theme.dormantGlow : outcomeCol;
          var corGrad = ctx.createRadialGradient(c.x, selfY, 2, c.x, selfY, corR);
          corGrad.addColorStop(0, hexToRgba(corHex, (dark ? 0.28 : 0.14) * corScale));
          corGrad.addColorStop(0.55, hexToRgba(corHex, (dark ? 0.09 : 0.045) * corScale));
          corGrad.addColorStop(1, hexToRgba(corHex, 0));
          ctx.fillStyle = corGrad;
          ctx.beginPath();
          ctx.arc(c.x, selfY, corR, 0, TWO_PI);
          ctx.fill();
        }
      }

      // Constellation spokes connecting cluster nexus on self rail to each participating opponent event star
      for (var ne = 0; ne < eventNodes.length; ne++) {
        var nd = eventNodes[ne];
        if (nd.clusterId !== c.id) continue;
        var nev = nd.event;
        if (nev.isWipe || nev.oppLane < 1) continue;
        var ndMatch = isEventMatchingFocus(data, nev, focusId);
        var spokeCol = ndMatch ? theme.lanes[nev.oppLane].main : theme.mutedMain;
        var spokeAlpha = ndMatch
          ? (isHovCluster || hoveredIndex === nev.index || state.selected === nev.index ? 0.85 : (dark ? 0.56 : 0.52))
          : 0.13;

        ctx.save();
        ctx.strokeStyle = hexToRgba(spokeCol, spokeAlpha);
        ctx.lineWidth = ndMatch ? (isHovCluster ? 1.8 : 1.35) : 0.85;
        if (nev.isDeath && !nev.isTrade) ctx.setLineDash([3.5, 3]);
        ctx.beginPath();
        ctx.moveTo(c.x, selfY);
        var midY = lerp(selfY, nd.y, 0.52);
        ctx.quadraticCurveTo(c.x, midY, nd.x, nd.y);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.restore();
      }

      // Cluster Crown Medallion on Self Horizon
      var crownR = clusterActive
        ? (isHovCluster ? c.radius + 1.6 : c.radius) * (oppInfo ? clamp(0.75 + oppInfo.events.length * 0.12, 0.78, 1.05) : 1)
        : 4.2;
      var pastCluster = state.time >= c.firstAt - 0.05;
      var crownAlpha = clusterActive ? (pastCluster ? 1.0 : 0.72) : 0.22;

      ctx.save();
      ctx.globalAlpha = crownAlpha;

      // Outer intensity ring for multi-event or hot-spot clusters
      if (clusterActive && (cTotal >= 2 || c.isHotSpot || isHovCluster)) {
        ctx.strokeStyle = hexToRgba(outcomeCol, isHovCluster ? 0.88 : 0.46);
        ctx.lineWidth = isHovCluster ? 1.6 : 1.1;
        ctx.beginPath();
        ctx.arc(c.x, selfY, crownR + 3.2, 0, TWO_PI);
        ctx.stroke();
      }

      // Core medallion
      ctx.fillStyle = theme.markerFill;
      ctx.beginPath();
      ctx.arc(c.x, selfY, crownR, 0, TWO_PI);
      ctx.fill();

      // Split arc ring when cluster has both kills & deaths (changed outcomes!)
      if (clusterActive && cKills > 0 && cDeaths > 0) {
        var killFrac = cKills / (cKills + cDeaths);
        var startA = -HALF_PI;
        var splitA = startA + TWO_PI * killFrac;
        ctx.lineWidth = 2.4;
        ctx.strokeStyle = theme.lanes[0].main;
        ctx.beginPath();
        ctx.arc(c.x, selfY, crownR - 0.8, startA, splitA);
        ctx.stroke();
        ctx.strokeStyle = theme.lossAccent;
        ctx.beginPath();
        ctx.arc(c.x, selfY, crownR - 0.8, splitA, startA + TWO_PI);
        ctx.stroke();
      } else {
        ctx.lineWidth = clusterActive ? 2.0 : 1.1;
        ctx.strokeStyle = outcomeCol;
        ctx.beginPath();
        ctx.arc(c.x, selfY, crownR - 0.6, 0, TWO_PI);
        ctx.stroke();
      }

      // Inside count digit for multi-event clusters (2+)
      if (clusterActive && cTotal >= 2) {
        ctx.fillStyle = theme.textPrimary;
        ctx.font = '700 ' + (crownR >= 9 ? '10' : '9') + 'px ' + FONT_MONO;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText(String(cTotal), c.x, selfY + 0.5);
      } else if (clusterActive) {
        ctx.fillStyle = outcomeCol;
        ctx.beginPath();
        ctx.arc(c.x, selfY, 2.5, 0, TWO_PI);
        ctx.fill();
      }
      ctx.restore();

      // Queue compact outcome tally pill above cluster crown (non-overlapping pass below)
      if (clusterActive && (cTotal >= 2 || c.isHotSpot || isHovCluster || containsSel || Boolean(focusId))) {
        var tallyText = formatClusterTally(cKills, cDeaths, cTrades, cWipeE, cWipeA);
        if (tallyText) {
          tallyLabels.push({
            x: c.x,
            y: Math.max(layout.topPad + 11, selfY - crownR - 12),
            text: tallyText,
            col: outcomeCol,
            priority: (isHovCluster ? 100 : 0) + (containsSel ? 60 : 0) + (c.isHotSpot ? 30 : 0) + cTotal * 5
          });
        }
      }
    }

    // 6. Individual Real Event Stars on Participating Lanes
    renderVictimContacts(ctx, eventNodes, state, theme, layout.isNarrow, isInk, 0.65);
    for (var ni = 0; ni < eventNodes.length; ni++) {
      var node = eventNodes[ni];
      var ev = node.event;
      var ex = node.x;
      var ey = node.y;
      var isSel = state.selected === ev.index;
      var isHov = hoveredIndex === ev.index;
      var isPast = state.time >= ev.at - 0.04;
      var evMatch = isEventMatchingFocus(data, ev, focusId);
      var isMutedFocus = Boolean(focusId && !evMatch);

      var oppPal = ev.oppLane >= 1 ? theme.lanes[ev.oppLane] : null;
      var selfPal = theme.lanes[0];
      var accent = isMutedFocus
        ? theme.mutedMain
        : (ev.isWipe
          ? (ev.isWipeEnemy ? theme.wipeEnemy : theme.wipeAlly)
          : (oppPal ? oppPal.main : theme.unknownStroke));
      var coreCol = isMutedFocus
        ? theme.mutedCore
        : (ev.isWipe
          ? (ev.isWipeEnemy ? selfPal.core : theme.textPrimary)
          : (oppPal ? oppPal.core : selfPal.core));
      var glyphSelfMain = isMutedFocus ? theme.mutedMain : selfPal.main;
      var glyphSelfCore = isMutedFocus ? theme.mutedCore : selfPal.core;

      var alpha = evMatch ? (isPast ? 1.0 : 0.66) : 0.16;
      var r = (isSel ? 6.2 : (isHov ? 5.6 : 4.5)) * (layout.isNarrow ? 0.92 : 1.0);

      ctx.save();
      ctx.globalAlpha = alpha;
      drawEventGlyph(ctx, ev, ex, ey, r, theme, dark, accent, coreCol, glyphSelfMain, glyphSelfCore, isMutedFocus);
      ctx.restore();

      if (isHov && evMatch && !isSel) {
        ctx.save();
        ctx.strokeStyle = hexToRgba(theme.textPrimary, 0.58);
        ctx.lineWidth = 1.25;
        ctx.beginPath();
        ctx.arc(ex, ey, r + 5.0, 0, TWO_PI);
        ctx.stroke();
        ctx.restore();
      }

      if (isSel) {
        ctx.save();
        var retCol = isMutedFocus ? theme.dormantMain : (ev.isKill && !ev.isTrade ? selfPal.main : accent);
        var rr = r + 6.8;
        ctx.strokeStyle = hexToRgba(retCol, isMutedFocus ? 0.6 : 0.94);
        ctx.lineWidth = 1.45;
        var arcSpan = 0.48;
        for (var q = 0; q < 4; q++) {
          var midA = q * HALF_PI + Math.PI * 0.25;
          ctx.beginPath();
          ctx.arc(ex, ey, rr, midA - arcSpan, midA + arcSpan);
          ctx.stroke();
        }
        ctx.restore();
      }
    }

    // 7. Non-overlapping Cluster Outcome Tally Pills
    if (tallyLabels.length > 0) {
      tallyLabels.sort(function (a, b) { return b.priority - a.priority; });
      ctx.save();
      ctx.font = '600 9.5px ' + FONT_MONO;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      var placedRects = [];
      for (var ti = 0; ti < tallyLabels.length; ti++) {
        var tl = tallyLabels[ti];
        var tw = ctx.measureText(tl.text).width + 8;
        var th = 14;
        var tx = clamp(tl.x, layout.plotLeft + tw * 0.5 + 2, layout.plotRight - tw * 0.5 - 2);
        var bx0 = tx - tw * 0.5;
        var bx1 = tx + tw * 0.5;
        var overlaps = false;
        for (var pr = 0; pr < placedRects.length; pr++) {
          if (bx0 < placedRects[pr][1] + 4 && bx1 > placedRects[pr][0] - 4) {
            overlaps = true;
            break;
          }
        }
        if (overlaps) continue;
        placedRects.push([bx0, bx1]);

        ctx.fillStyle = theme.legendBg;
        ctx.strokeStyle = hexToRgba(tl.col, dark ? 0.48 : 0.52);
        ctx.lineWidth = 0.9;
        roundRectPath(ctx, bx0, tl.y - th * 0.5, tw, th, 4);
        ctx.fill();
        ctx.stroke();

        ctx.fillStyle = theme.textPrimary;
        ctx.fillText(tl.text, tx, tl.y + 0.5);
      }
      ctx.restore();
    }

    // Quiet focused-opponent indicator when selected opponent had zero direct engagements
    if (clusters.length > 0 && focusId && focusedClusterCount === 0) {
      var fLaneObj = focusLaneIdx >= 1 ? data.lanes[focusLaneIdx] : null;
      var quietMsg = (fLaneObj ? fLaneObj.label : '该对手') + ' 本局暂无直接交锋记录';
      ctx.save();
      ctx.font = '500 11.5px ' + FONT_SANS;
      ctx.fillStyle = theme.textMuted;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(quietMsg, layout.plotLeft + layout.plotW * 0.5, layout.stageTop + layout.stageH * 0.5);
      ctx.restore();
    }

    ctx.restore(); // end plot clip

    // 8. Current-Time Marker (playhead line + clock pill)
    var playheadPill = renderPlayheadOverlay(ctx, layout, fullModel.start, fullModel.end, state, theme, dark, hoverPlotX);

    // 9. Compact Readable Header Title & Accurate Legend (zero overlap with clusters, lanes, or playhead pill)
    renderFullViewLegend(ctx, layout, theme, dark, playheadPill, data.wipeEvents.length > 0);
  }

  function renderFullViewLegend(ctx, layout, theme, dark, playheadPill, hasWipes) {
    ctx.save();

    // Top-left compact chart identity badge inside left gutter header space
    var badgeText = layout.isNarrow ? '交锋星图' : '交锋星图 · 全场';
    ctx.font = '600 10.5px ' + FONT_SANS;
    var bw = Math.min(layout.leftGutter - 10, ctx.measureText(badgeText).width + 14);
    var bh = 18;
    var bx = layout.isNarrow ? 4 : 8;
    var by = 5;

    ctx.fillStyle = theme.legendBg;
    ctx.strokeStyle = theme.legendBorder;
    ctx.lineWidth = 1;
    roundRectPath(ctx, bx, by, bw, bh, 5);
    ctx.fill();
    ctx.stroke();

    ctx.fillStyle = theme.textSecondary;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(badgeText, bx + bw * 0.5, by + bh * 0.5 + 0.5);

    // Compact symbol legend in top header bar (y = 4..21) — shifts cleanly away from playhead pill
    var items = [
      { kind: 'kill', label: '击倒' },
      { kind: 'death', label: '被击倒' },
      { kind: 'trade', label: '同归' }
    ];
    if (hasWipes && !layout.isNarrow) {
      items.push({ kind: 'wipe', label: '团灭' });
    }
    var hint = layout.width >= 660 ? '点星团入局' : '';

    ctx.font = '500 10px ' + FONT_SANS;
    var gap = layout.isNarrow ? 8 : 11;
    var padX = 8;
    var totalW = padX * 2;
    for (var i = 0; i < items.length; i++) {
      items[i].tw = ctx.measureText(items[i].label).width;
      totalW += 11 + items[i].tw + (i < items.length - 1 ? gap : 0);
    }
    if (hint) {
      totalW += 10 + ctx.measureText(hint).width;
    }

    if (totalW <= layout.plotW - 4) {
      var ly = 4;
      var lh = 17;
      var lx = layout.plotRight - totalW;
      // Avoid playhead pill collision cleanly by flipping to plotLeft if playhead is on the right
      if (playheadPill && (playheadPill.x + playheadPill.w + 8) > lx) {
        if ((playheadPill.x - 8) >= layout.plotLeft + totalW) {
          lx = layout.plotLeft;
        } else {
          // Very narrow plot where playhead is dead-center: skip legend pill to avoid overlap
          ctx.restore();
          return;
        }
      }

      ctx.fillStyle = theme.legendBg;
      ctx.strokeStyle = theme.legendBorder;
      ctx.lineWidth = 1;
      roundRectPath(ctx, lx, ly, totalW, lh, 5);
      ctx.fill();
      ctx.stroke();

      var curX = lx + padX;
      var cy = ly + lh * 0.5;
      var selfPal = theme.lanes[0];

      for (var j = 0; j < items.length; j++) {
        var it = items[j];
        var gx = curX + 4.5;
        if (it.kind === 'kill') {
          drawGeometricSymbol(ctx, 'star', gx, cy, 4.0, selfPal.main, selfPal.core, 0.5);
        } else if (it.kind === 'death') {
          ctx.strokeStyle = theme.lossAccent;
          ctx.lineWidth = 1.4;
          ctx.beginPath();
          ctx.arc(gx, cy, 3.6, 0.25, Math.PI * 1.15);
          ctx.stroke();
          ctx.beginPath();
          ctx.arc(gx, cy, 3.6, Math.PI * 1.35, TWO_PI - 0.15);
          ctx.stroke();
        } else if (it.kind === 'trade') {
          ctx.strokeStyle = selfPal.main;
          ctx.lineWidth = 1.3;
          ctx.beginPath();
          ctx.arc(gx - 1.4, cy, 2.8, 0, TWO_PI);
          ctx.stroke();
          ctx.strokeStyle = theme.lanes[1].main;
          ctx.beginPath();
          ctx.arc(gx + 1.4, cy, 2.8, 0, TWO_PI);
          ctx.stroke();
        } else if (it.kind === 'wipe') {
          drawGeometricSymbol(ctx, 'star', gx, cy, 4.2, theme.wipeEnemy, selfPal.core, 0.6);
        }

        ctx.fillStyle = theme.textSecondary;
        ctx.textAlign = 'left';
        ctx.textBaseline = 'middle';
        ctx.fillText(it.label, curX + 11, cy + 0.5);
        curX += 11 + it.tw + gap;
      }

      if (hint) {
        ctx.fillStyle = theme.textMuted;
        ctx.fillText('· ' + hint, curX - gap + 4, cy + 0.5);
      }
    }

    ctx.restore();
  }

  // ---------------- Event Brief Text (Real Model Data Only) ----------------

  function describeEventBrief(data, ev) {
    var sym;
    if (ev.isWipeEnemy) sym = '✦';
    else if (ev.isWipeAlly) sym = '◌';
    else if (ev.isTrade) sym = '◈';
    else if (ev.isKill) sym = '◆';
    else sym = '◇';

    var text = ev.isTrade && ev.oppLane >= 1
      ? '与' + data.lanes[ev.oppLane].label + '同归于尽'
      : (ev.label || '').trim();
    if (!text) {
      var oppName = ev.oppLane >= 1 ? data.lanes[ev.oppLane].label : '';
      if (ev.isWipeEnemy) text = '敌方团灭';
      else if (ev.isWipeAlly) text = '我方团灭';
      else if (ev.isTrade) text = oppName ? ('同归 ' + oppName) : '同归于尽';
      else if (ev.isKill) text = oppName ? ('击倒 ' + oppName) : '击倒';
      else if (ev.environment) text = '场地阵亡';
      else if (oppName) text = '被 ' + oppName + ' 击倒';
      else text = '未知阵亡';
    }
    return {
      symbol: sym,
      time: formatTime(ev.at, true),
      label: text
    };
  }

  // ---------------- Mount Lifecycle ----------------

  function mount(host, model, callbacks) {
    if (!host) {
      throw new Error('CometScene.mount requires a valid host element.');
    }

    var cb = callbacks || {};
    var onSelect = typeof cb.onSelect === 'function' ? cb.onSelect : null;
    var onSeek = typeof cb.onSeek === 'function' ? cb.onSeek : null;
    var onFocus = typeof cb.onFocus === 'function' ? cb.onFocus : null;
    var onPan = typeof cb.onPan === 'function' ? cb.onPan : null;

    var data = buildTimelineData(model);
    var destroyed = false;
    var canvasFocused = false;
    var focusedLaneIndex = -1;
    var hoveredLaneIndex = -1;
    var hoverPlotX = null;
    var lastDrawnPockets = [];

    var root = createEl('div', {
      position: 'relative',
      width: '100%',
      boxSizing: 'border-box',
      overflow: 'hidden',
      borderRadius: '12px',
      border: '1px solid ' + THEMES.dark.border,
      userSelect: 'none',
      webkitUserSelect: 'none',
      fontFamily: FONT_SANS,
      lineHeight: '1.2',
      contain: 'layout style',
      transition: 'box-shadow 140ms ease'
    }, {
      role: 'region',
      'aria-label': '星轨交锋时间轴舞台',
      'data-comet-scene': 'true'
    });

    var canvas = createEl('canvas', {
      display: 'block',
      width: '100%',
      height: '376px',
      touchAction: 'pan-y',
      outline: 'none'
    }, {
      tabindex: '0',
      role: 'img',
      'aria-label': '五位选手星轨交锋图，左右方向键切换事件，上下方向键筛选对手'
    });

    var laneRail = createEl('div', {
      position: 'absolute',
      top: '0',
      left: '0',
      bottom: '0',
      pointerEvents: 'none',
      zIndex: '2'
    }, {
      role: 'group',
      'aria-label': '轨道筛选'
    });

    var laneButtons = [];
    for (var li = 0; li < 5; li++) {
      var lane = data.lanes[li];
      var btn = createEl('button', {
        position: 'absolute',
        left: '6px',
        display: 'grid',
        gridTemplateColumns: 'auto minmax(0, 1fr)',
        alignItems: 'center',
        gap: '5px',
        padding: '4px 7px',
        borderRadius: '7px',
        border: '1px solid transparent',
        background: 'transparent',
        color: THEMES.dark.textPrimary,
        fontFamily: FONT_SANS,
        fontSize: '11.5px',
        fontWeight: li === 0 ? '600' : '500',
        cursor: 'pointer',
        pointerEvents: 'auto',
        transform: 'translateY(-50%)',
        boxSizing: 'border-box',
        transition: 'opacity 140ms ease, background-color 140ms ease, border-color 140ms ease, box-shadow 120ms ease',
        whiteSpace: 'nowrap',
        overflow: 'hidden',
        outline: 'none'
      }, {
        type: 'button',
        'data-lane-id': lane.id,
        'data-lane-index': String(li),
        'data-slot': lane.id,
        class: 'lane-label',
        'aria-pressed': 'false',
        title: (li === 0 ? '本人 · ' : '') + lane.label + ' · ' + (lane.weapon || '主武器未识别')
      });

      var iconHost = createEl('span', {
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        flexShrink: '0'
      });
      var nameSpan = createEl('span', {
        overflow: 'hidden',
        textOverflow: 'ellipsis',
        whiteSpace: 'nowrap',
        minWidth: '0',
        flex: '1 1 auto',
        textAlign: 'left'
      });
      if (li > 0 && lane.label.startsWith('「') && lane.label.endsWith('」')) {
        // Ellipsize the nickname inside its quotes on a narrow rail.
        nameSpan.style.display = 'flex';
        const nickname = createEl('span', {minWidth: '0', overflow: 'hidden', textOverflow: 'ellipsis'});
        nickname.textContent = lane.label.slice(1, -1);
        nameSpan.append('「', nickname, '」');
      } else {
        nameSpan.textContent = lane.label;
      }

      var kdSpan = createEl('span', {
        fontFamily: FONT_MONO,
        fontSize: '10px',
        opacity: '0.85'
      }, {class: 'lane-kd'});
      kdSpan.textContent = lane.kills + ' / ' + lane.deaths;
      const identity = createEl('span', null, {class: 'lane-identity'});
      const stats = createEl('span', null, {class: 'lane-stat-line'});
      stats.append(iconHost);
      if (li === 0 && lane.label !== '本人' && lane.label !== '我') {
        const selfTag = createEl('span', null, {class: 'lane-self-tag'});
        selfTag.textContent = '我';
        stats.append(selfTag);
      }
      stats.append(kdSpan);
      identity.append(nameSpan, stats);
      const artwork = laneWeaponArt(lane);
      if (artwork) btn.append(artwork);
      else btn.style.gridTemplateColumns = 'minmax(0, 1fr)';
      btn.append(identity);
      laneRail.appendChild(btn);

      laneButtons.push({
        laneIndex: li,
        lane: lane,
        btn: btn,
        iconHost: iconHost,
        lastIconKey: ''
      });
    }

    var liveRegion = createEl('div', {
      position: 'absolute',
      width: '1px',
      height: '1px',
      overflow: 'hidden',
      clip: 'rect(0 0 0 0)',
      whiteSpace: 'nowrap',
      border: '0'
    }, {
      'aria-live': 'polite',
      'aria-atomic': 'true'
    });

    root.appendChild(canvas);
    root.appendChild(laneRail);
    root.appendChild(liveRegion);
    host.appendChild(root);

    var ctx = canvas.getContext('2d');
    var substrateCanvas = document.createElement('canvas');
    var substrateCtx = substrateCanvas.getContext('2d');

    var layout = computeLayout(host.clientWidth || 640);
    var dpr = Math.min(global.devicePixelRatio || 1, 3);
    var tileDpr = Math.min(dpr, 2.5);
    var substrateKey = '';
    var substrateRebuilds = 0;

    // Shared helpers passed to window.CometInk so 3D physics, energy & factual glyphs stay single-source
    var inkHelpers = {
      evalLaneAtTime: evalLaneAtTime,
      evalLiveHead: evalLiveHead,
      isLaneHighlighted: isLaneHighlighted,
      isEventHighlighted: isEventHighlighted,
      drawGeometricSymbol: drawGeometricSymbol,
      drawEventGlyph: drawEventGlyph
    };

    // World-Anchored Recycled Tile Pool for Smooth Local Camera Scrolling
    var MAX_TILES = 18;
    var tilePool = new Map();
    var tileLanePaths = new Map();
    var recycledPairs = [];
    var tileContextKey = '';
    var tileCachePxPerSec = 0;
    var tileCssW = 360;
    var tileSpan = 8;
    var tileStripTop = 0;
    var tileStripH = 300;
    var tileAccessSeq = 0;
    var tileHits = 0;
    var tileMisses = 0;
    var lastFrameMeshSamples = 0;
    var lastFrameDepthChunks = 0;

    // Cached Full-View Star Chart Model
    var fullViewModel = null;
    var fullViewKey = '';

    // Lightweight current frame geometry (local mode)
    var frameGeom = null;

    var lastState = {
      start: 0,
      end: data.duration,
      time: 0,
      viewMode: 'local',
      selected: -1,
      focus: null,
      playing: false,
      dark: true,
      reduced: false,
      rush: 0,
      visuals: sanitizeVisuals(null)
    };
    var hoveredIndex = -1;
    var hoveredClusterId = -1;
    var emittedHoverIndex = -1;
    var pointerState = null;
    var lastCameraImpulse = { dx: 0, dy: 0, angle: 0, active: false };
    var lastAnnouncedKey = '';
    var pendingRaf = 0;

    var hoverInput = 'pointer';
    function eventAnchor(index) {
      var nodes = lastState.viewMode === 'full'
        ? (fullViewModel && fullViewModel.eventNodes) : (frameGeom && frameGeom.visibleEvents);
      if (!nodes) return null;
      var node = nodes.find(function (n) { return n.event.index === index; });
      if (!node || !isEventMatchingFocus(data, node.event, lastState.focus)) return null;
      var r = canvas.getBoundingClientRect();
      // The card stays steady during an impact, while the opening in the scrim follows the painted marker.
      const anchor = {clientX: r.left + node.x, clientY: r.top + node.y, paintX: node.x, paintY: node.y};
      const impact = lastCameraImpulse;
      if (impact.active) {
        const cx = layout.plotLeft + layout.plotW * 0.5, cy = layout.stageTop + layout.stageH * 0.5;
        const x = node.x - cx, y = node.y - cy, cos = Math.cos(impact.angle), sin = Math.sin(impact.angle);
        anchor.paintX = cx + impact.dx + x * cos - y * sin;
        anchor.paintY = cy + impact.dy + x * sin + y * cos;
      }
      return anchor;
    }

    function emitHoverIndex(index, input, reason) {
      input = input || 'pointer';
      if (input === 'pointer' && index === emittedHoverIndex && input === hoverInput && reason !== 'reset') return;
      var anchor = index >= 0 ? eventAnchor(index) : null;
      if (index >= 0 && !anchor) return;
      emittedHoverIndex = index;
      hoverInput = input;
      global.dispatchEvent(new CustomEvent('spla-stage-event-hover', {detail:
        Object.assign({index: index, input: input, reason: reason || (index < 0 ? 'leave' : 'enter')}, anchor)
      }));
    }

    function clearHoverState(repaint) {
      var visualChanged = hoveredIndex !== -1 || hoveredClusterId !== -1 || hoverPlotX !== null;
      hoveredIndex = -1;
      hoveredClusterId = -1;
      hoverPlotX = null;
      emitHoverIndex(-1, 'pointer', 'reset');
      if (repaint && visualChanged) scheduleRepaint();
    }

    function flushTilePool() {
      tileLanePaths.clear();
      tilePool.forEach(function (tile) {
        if (!tile.isIdle && tile.bpCanvas && tile.igCanvas) {
          recycledPairs.push({
            bpCanvas: tile.bpCanvas,
            bpCtx: tile.bpCtx,
            igCanvas: tile.igCanvas,
            igCtx: tile.igCtx
          });
        }
      });
      tilePool.clear();
      if (recycledPairs.length > MAX_TILES) {
        while (recycledPairs.length > MAX_TILES) {
          var dropped = recycledPairs.pop();
          dropped.bpCanvas.width = 0;
          dropped.igCanvas.width = 0;
        }
      }
    }

    function evictOldestTile() {
      var oldestKey = null;
      var oldestSeq = Infinity;
      tilePool.forEach(function (tile, key) {
        if (tile.lastUsed < oldestSeq) {
          oldestSeq = tile.lastUsed;
          oldestKey = key;
        }
      });
      if (oldestKey !== null) {
        var victim = tilePool.get(oldestKey);
        tilePool.delete(oldestKey);
        if (victim && !victim.isIdle && victim.bpCanvas && victim.igCanvas) {
          recycledPairs.push({
            bpCanvas: victim.bpCanvas,
            bpCtx: victim.bpCtx,
            igCanvas: victim.igCanvas,
            igCtx: victim.igCtx
          });
        }
      }
    }

    function ensureTilePoolContext(state, pxPerSec, isInk) {
      var nextStripTop = Math.max(0, Math.floor(layout.stageTop - 16));
      var nextStripBot = Math.min(layout.height, Math.ceil(layout.stageBottom + 16));
      var nextStripH = Math.max(120, nextStripBot - nextStripTop);
      var effStyle = isInk ? 'ink' : 'comet';
      var nextTileDpr = Math.min(dpr, isInk ? 2 : 2.5);
      var sparksTileFlag = state.visuals && state.visuals.sparks === 0 ? '0' : '1';
      var nextCtxKey = nextStripTop + '|' + nextStripH + '|' + layout.isNarrow + '|' + nextTileDpr + '|' +
        (state.focus || '') + '|' + (state.dark ? '1' : '0') + '|' + (state.reduced ? '1' : '0') + '|' +
        effStyle + '|' + sparksTileFlag + '|' + state.palette;

      var zoomChanged = !(tileCachePxPerSec > 0) ||
        Math.abs(pxPerSec - tileCachePxPerSec) / Math.max(0.1, tileCachePxPerSec) > 0.035;

      if (nextCtxKey !== tileContextKey || zoomChanged) {
        flushTilePool();
        tileContextKey = nextCtxKey;
        tileDpr = nextTileDpr;
        tileCachePxPerSec = pxPerSec;
        var rawCssW = clamp(Math.round(layout.plotW * 0.52), 260, 440);
        tileCssW = Math.max(1, Math.round(rawCssW * tileDpr)) / tileDpr;
        tileStripTop = nextStripTop;
        tileStripH = Math.max(1, Math.round(nextStripH * tileDpr)) / tileDpr;
        tileSpan = tileCssW / Math.max(0.1, tileCachePxPerSec);
      }
    }

    function rememberLanePaths(k, geom) {
      if (tileLanePaths.has(k)) return;
      if (tileLanePaths.size >= 24) tileLanePaths.delete(tileLanePaths.keys().next().value);
      const x0 = k * tileSpan * tileCachePxPerSec;
      const x1 = (k + 1) * tileSpan * tileCachePxPerSec;
      tileLanePaths.set(k, laneCurvePaths(data, layout, geom, x0, x1, 0));
    }

    function getOrBuildTile(tileIdx, state, theme, isInk, mask) {
      var key = tileIdx * 32 + mask;
      var existing = tilePool.get(key);
      if (existing) {
        if (!tileLanePaths.has(tileIdx)) {
          const geometry = existing.isIdle ? null : buildWorldTileGeometry(data, layout, existing.t0, existing.t1, tileCachePxPerSec);
          rememberLanePaths(tileIdx, geometry);
        }
        existing.lastUsed = ++tileAccessSeq;
        tileHits += 1;
        return existing;
      }

      tileMisses += 1;
      if (tilePool.size >= MAX_TILES) {
        evictOldestTile();
      }

      var t0 = tileIdx * tileSpan;
      var t1 = (tileIdx + 1) * tileSpan;
      var padSec = Math.max(0.28, 18 / Math.max(0.1, tileCachePxPerSec));
      // Ink deposits are world-anchored even between encounters, so quiet ink
      // tiles use the same cache as active ones.
      if (!isInk && !rangeHasActivity(data, t0 - padSec, t1 + padSec)) {
        var idleTile = {
          index: tileIdx,
          t0: t0,
          t1: t1,
          isIdle: true,
          meshSamples: 2,
          depthChunks: 1,
          lastUsed: ++tileAccessSeq
        };
        rememberLanePaths(tileIdx, null);
        tilePool.set(key, idleTile);
        return idleTile;
      }

      var pair = recycledPairs.length > 0 ? recycledPairs.pop() : null;
      var bpCanvas = pair ? pair.bpCanvas : document.createElement('canvas');
      var igCanvas = pair ? pair.igCanvas : document.createElement('canvas');
      var bpCtx = pair ? pair.bpCtx : bpCanvas.getContext('2d');
      var igCtx = pair ? pair.igCtx : igCanvas.getContext('2d');

      var physW = Math.round(tileCssW * tileDpr);
      var physH = Math.round(tileStripH * tileDpr);
      if (bpCanvas.width !== physW || bpCanvas.height !== physH) {
        bpCanvas.width = physW;
        bpCanvas.height = physH;
      }
      if (igCanvas.width !== physW || igCanvas.height !== physH) {
        igCanvas.width = physW;
        igCanvas.height = physH;
      }

      var sampleStart = Math.max(0, t0 - padSec);
      var sampleEnd = Math.min(Math.max(data.duration, t1), t1 + padSec);
      var tGeom = buildWorldTileGeometry(data, layout, sampleStart, sampleEnd, tileCachePxPerSec);
      rememberLanePaths(tileIdx, tGeom);
      var sparksEnabled = !state.visuals || state.visuals.sparks > 0;

      bpCtx.setTransform(1, 0, 0, 1, 0, 0);
      bpCtx.globalAlpha = 1;
      bpCtx.globalCompositeOperation = 'source-over';
      bpCtx.setLineDash([]);
      bpCtx.clearRect(0, 0, physW, physH);
      bpCtx.setTransform(tileDpr, 0, 0, tileDpr, -t0 * tileCachePxPerSec * tileDpr, -tileStripTop * tileDpr);
      if (isInk) {
        global.CometInk.renderInkGuide(bpCtx, data, layout, tGeom, theme, state.dark, state.focus, inkHelpers, mask);
      } else {
        renderTracksLayerWorld(bpCtx, data, layout, tGeom, theme, state.dark, state.focus, false, state.reduced, sparksEnabled, mask);
      }

      igCtx.setTransform(1, 0, 0, 1, 0, 0);
      igCtx.globalAlpha = 1;
      igCtx.globalCompositeOperation = 'source-over';
      igCtx.setLineDash([]);
      igCtx.clearRect(0, 0, physW, physH);
      igCtx.setTransform(tileDpr, 0, 0, tileDpr, -t0 * tileCachePxPerSec * tileDpr, -tileStripTop * tileDpr);
      if (isInk) {
        global.CometInk.renderGroundInkTile(
          igCtx, data, layout, tGeom, theme, state.dark, state.focus, state.reduced, inkHelpers, sparksEnabled, mask
        );
      } else {
        renderTracksLayerWorld(igCtx, data, layout, tGeom, theme, state.dark, state.focus, true, state.reduced, sparksEnabled, mask);
      }

      var tile = {
        index: tileIdx,
        t0: t0,
        t1: t1,
        isIdle: false,
        physW: physW,
        physH: physH,
        bpCanvas: bpCanvas,
        bpCtx: bpCtx,
        igCanvas: igCanvas,
        igCtx: igCtx,
        meshSamples: tGeom.n,
        depthChunks: tGeom.depthChunks.length,
        lastUsed: ++tileAccessSeq
      };
      tilePool.set(key, tile);
      return tile;
    }

    function compositeTiledTracks(state, theme, pxPerSec, splitX, isInk, mask) {
      var kMin = Math.max(0, Math.floor(state.start / tileSpan));
      var kMax = Math.max(kMin, Math.floor(state.end / tileSpan));
      var visibleTiles = [];
      var meshSum = 0;
      var chunkSum = 0;

      for (var k = kMin; k <= kMax; k++) {
        var tile = getOrBuildTile(k, state, theme, isInk, mask);
        visibleTiles.push(tile);
        meshSum += tile.meshSamples;
        chunkSum += tile.depthChunks;
      }
      lastFrameMeshSamples = meshSum;
      lastFrameDepthChunks = chunkSum;

      // Layer 1: Future blueprint trajectories (ahead of live heads)
      var bpClipLeft = Math.max(layout.plotLeft, splitX);
      if (bpClipLeft < layout.plotRight + 1) {
        ctx.save();
        ctx.beginPath();
        ctx.rect(bpClipLeft, tileStripTop, layout.plotRight - bpClipLeft + 1, tileStripH);
        ctx.clip();
        for (var i = 0; i < visibleTiles.length; i++) {
          var bt = visibleTiles[i];
          var dstX = layout.plotLeft + (bt.t0 - state.start) * pxPerSec;
          var dstW = tileSpan * pxPerSec;
          if (dstX + dstW < bpClipLeft - 1 || dstX > layout.plotRight + 1) continue;
          if (bt.isIdle) {
            var rx0 = Math.max(dstX, bpClipLeft);
            var rx1 = Math.min(dstX + dstW, layout.plotRight);
            drawIdleTrackRange(ctx, data, layout, rx0, rx1, theme, state.dark, state.focus, false, mask);
          } else {
            ctx.drawImage(bt.bpCanvas, 0, 0, bt.physW, bt.physH, dstX, tileStripTop, dstW, tileStripH);
          }
        }
        ctx.restore();
      }

      // Layer 2: Past ignited 3D-occluded trajectories (behind live heads)
      var igClipRight = Math.min(layout.plotRight, splitX);
      if (igClipRight > layout.plotLeft - 1) {
        ctx.save();
        ctx.beginPath();
        ctx.rect(layout.plotLeft, tileStripTop, igClipRight - layout.plotLeft + 1, tileStripH);
        ctx.clip();
        for (var j = 0; j < visibleTiles.length; j++) {
          var it = visibleTiles[j];
          var iDstX = layout.plotLeft + (it.t0 - state.start) * pxPerSec;
          var iDstW = tileSpan * pxPerSec;
          if (iDstX > igClipRight + 1 || iDstX + iDstW < layout.plotLeft - 1) continue;
          if (it.isIdle) {
            var ix0 = Math.max(iDstX, layout.plotLeft);
            var ix1 = Math.min(iDstX + iDstW, igClipRight);
            drawIdleTrackRange(ctx, data, layout, ix0, ix1, theme, state.dark, state.focus, true, mask);
          } else {
            ctx.drawImage(it.igCanvas, 0, 0, it.physW, it.physH, iDstX, tileStripTop, iDstW, tileStripH);
          }
        }
        ctx.restore();
      }
    }

    function drawVisibleTracks(state, theme, pxPerSec, splitX, isInk) {
      ensureTilePoolContext(state, pxPerSec, isInk);
      var seen = Math.floor(state.end / tileSpan) - Math.floor(state.start / tileSpan) + 1;
      var variants = clamp(Math.floor(MAX_TILES / Math.max(1, seen)), 1, 3);
      var tiers = layerVisibilityTiers(limitFadeVariants(state.laneWeights, variants));
      for (var i = 0; i < tiers.length; i++) {
        ctx.save();
        ctx.globalAlpha *= tiers[i].alpha;
        compositeTiledTracks(state, theme, pxPerSec, splitX, isInk, tiers[i].mask);
        ctx.restore();
      }
    }

    function drawRestingTracks(state, theme, pxPerSec, ink) {
      if (state.focus || state.laneWeights.every(w => w === 1)) return;
      ctx.save();
      ctx.beginPath();
      ctx.rect(layout.plotLeft, layout.stageTop - 8, layout.plotW, layout.stageH + 16);
      ctx.clip();
      const impulse = lastCameraImpulse;
      if (impulse.active) {
        const cx = layout.plotLeft + layout.plotW * 0.5, cy = layout.stageTop + layout.stageH * 0.5;
        ctx.translate(cx + impulse.dx, cy + impulse.dy);
        ctx.rotate(impulse.angle);
        ctx.translate(-cx, -cy);
      }
      ctx.translate(layout.plotLeft - state.start * pxPerSec, 0);
      ctx.scale(pxPerSec / tileCachePxPerSec, 1);
      const first = Math.max(0, Math.floor(state.start / tileSpan));
      const last = Math.floor(state.end / tileSpan);
      for (let k = first; k <= last; k++) {
        const paths = tileLanePaths.get(k);
        if (!paths) continue;
        for (let lane = 1; lane < 5; lane++) {
          strokeRestingLane(ctx, paths[lane], theme.lanes[lane], state.laneWeights[lane], ink, state.dark, layout.isNarrow);
        }
      }
      ctx.restore();
    }

    function syncCanvasResolution() {
      dpr = Math.min(global.devicePixelRatio || 1, 3);
      var pw = Math.round(layout.width * dpr);
      var ph = Math.round(layout.height * dpr);

      if (canvas.width !== pw || canvas.height !== ph) {
        canvas.width = pw;
        canvas.height = ph;
        canvas.style.height = layout.height + 'px';
        root.style.height = layout.height + 'px';

        substrateCanvas.width = pw;
        substrateCanvas.height = ph;
        substrateKey = '';
        tileContextKey = '';
        fullViewKey = '';
      }
    }

    function updateLaneButtonsDOM(state, theme) {
      var pillW = layout.leftGutter - (layout.isNarrow ? 6 : 10);
      laneRail.style.width = layout.leftGutter + 'px';
      laneRail.classList.toggle('compact-lanes', layout.isNarrow);
      var focusId = state.focus;

      for (var i = 0; i < laneButtons.length; i++) {
        var item = laneButtons[i];
        var l = item.lane;
        var pal = theme.lanes[i];
        var hl = isLaneHighlighted(data, i, focusId);
        var isFocusedTarget = Boolean(focusId && l.id === focusId);
        var isHov = hoveredLaneIndex === i;
        var isKeyFocused = focusedLaneIndex === i && item.btn.matches(':focus-visible');
        var by = layout.stageTop + l.baseFrac * layout.stageH;

        item.btn.style.top = by + 'px';
        item.btn.style.width = pillW + 'px';
        item.btn.style.left = (layout.isNarrow ? '4px' : '8px');
        item.btn.style.padding = layout.isNarrow ? '3px 4px' : '4px 7px';
        item.btn.style.gap = layout.isNarrow ? '3px' : '5px';
        item.btn.style.fontSize = layout.isNarrow ? '10.5px' : '11.5px';
        item.btn.style.color = hl || isHov ? theme.textPrimary : theme.textSecondary;
        item.btn.style.opacity = hl ? '1' : (isHov ? '0.92' : '0.62');
        item.btn.style.backgroundColor = isFocusedTarget
          ? theme.lanePillActiveBg
          : (isHov ? theme.lanePillHoverBg : (hl && focusId && i === 0 ? theme.lanePillActiveBg : theme.lanePillBg));
        item.btn.style.borderColor = isFocusedTarget
          ? hexToRgba(pal.main, 0.78)
          : (isHov ? hexToRgba(pal.main, 0.45) : (hl && focusId && i === 0 ? hexToRgba(pal.main, 0.45) : theme.lanePillBorder));
        item.btn.style.boxShadow = isKeyFocused ? ('0 0 0 2px ' + theme.focusRing) : 'none';

        item.btn.setAttribute('aria-pressed', isFocusedTarget ? 'true' : 'false');
        var ariaText = i === 0
          ? '本人 ' + l.label + '，' + (l.weapon || '主武器未识别') + '，' + l.kills + ' 击倒，' + l.deaths + ' 阵亡' + (focusId ? '，显示全部轨迹' : '')
          : (isFocusedTarget ? '取消聚焦对手 ' : '聚焦对手 ') + l.label + '，' + (l.weapon || '主武器未识别') +
            '，对其 ' + l.kills + ' 击倒，被击倒 ' + l.deaths + ' 次';
        item.btn.setAttribute('aria-label', ariaText);

        var iconColor = (focusId && !hl && !isHov) ? theme.mutedMain : pal.main;
        var iconKey = iconColor + '|' + (layout.isNarrow ? 9 : 10);
        if (item.lastIconKey !== iconKey) {
          item.lastIconKey = iconKey;
          while (item.iconHost.firstChild) item.iconHost.removeChild(item.iconHost.firstChild);
          item.iconHost.appendChild(createSvgShape(pal.shape, iconColor, layout.isNarrow ? 9 : 10));
        }
      }
    }

    function updateAccessibilityState(state, theme) {
      var isFull = state.viewMode === 'full';
      var isInk = state.visuals && state.visuals.style === 'ink' && Boolean(global.CometInk);
      var effStyle = isInk ? 'ink' : 'comet';
      var mode = isFull || (state.end - state.start) > Math.max(45, data.duration * 0.42) ? 'overview' : 'detail';
      root.setAttribute('data-theme', state.dark ? 'dark' : 'light');
      root.setAttribute('data-style', effStyle);
      root.setAttribute('data-rings', String(state.visuals ? state.visuals.rings : DEFAULT_VISUALS.rings));
      root.setAttribute('data-sparks', String(state.visuals ? state.visuals.sparks : DEFAULT_VISUALS.sparks));
      root.setAttribute('data-shake', String(state.visuals ? state.visuals.shake : DEFAULT_VISUALS.shake));
      root.setAttribute('data-mode', mode);
      root.setAttribute('data-view-mode', state.viewMode);
      root.setAttribute('data-focus', state.focus || '');
      root.setAttribute('data-selected', String(state.selected));
      root.setAttribute('data-playing', state.playing ? 'true' : 'false');
      root.setAttribute('data-reduced', state.reduced ? 'true' : 'false');
      root.style.boxShadow = canvasFocused && canvas.matches(':focus-visible')
        ? ('0 0 0 2px ' + theme.focusRing) : 'none';

      var selEv = state.selected >= 0 ? data.eventByIndex[state.selected] : null;
      var desc = (isFull ? '全场交锋星图' : '星轨交锋舞台') + '，范围 ' + formatTime(state.start, false) + ' 至 ' + formatTime(state.end, false) +
        '，当前时刻 ' + formatTime(state.time, true);
      if (state.focus) {
        var fIdx = data.laneIndexById[state.focus];
        if (fIdx != null) desc += '，已聚焦对手 ' + data.lanes[fIdx].label;
      }
      if (selEv) {
        var b = describeEventBrief(data, selEv);
        desc += '，已选中 ' + b.time + ' ' + b.label;
      }
      canvas.setAttribute('aria-label', desc);

      var announceKey = state.selected + '|' + (state.focus || '') + '|' + state.viewMode;
      if (announceKey !== lastAnnouncedKey) {
        lastAnnouncedKey = announceKey;
        if (selEv) {
          var ab = describeEventBrief(data, selEv);
          liveRegion.textContent = '选中事件：' + ab.time + ' ' + ab.label;
        } else if (state.focus) {
          var fi = data.laneIndexById[state.focus];
          liveRegion.textContent = fi != null ? ('已聚焦对手 ' + data.lanes[fi].label) : '';
        } else {
          liveRegion.textContent = '';
        }
      }
    }

    function sanitizeState(raw) {
      var s = raw || {};
      var start = Number.isFinite(Number(s.start)) ? clamp(Number(s.start), 0, data.duration) : 0;
      var rawEnd = Number.isFinite(Number(s.end)) ? Number(s.end) : data.duration;
      var end = clamp(rawEnd, start + 0.1, Math.max(data.duration, start + 0.1));
      var time = Number.isFinite(Number(s.time)) ? Number(s.time) : start;
      var selected = (s.selected != null && s.selected !== '' && Number.isFinite(Number(s.selected)))
        ? Number(s.selected)
        : -1;
      var focus = (typeof s.focus === 'string' && data.opponentIdSet[s.focus]) ? s.focus : null;
      var viewMode;
      if (s.viewMode === 'full' || s.viewMode === 'local') {
        viewMode = s.viewMode;
      } else {
        viewMode = (end - start) >= Math.max(45, data.duration * 0.85) ? 'full' : 'local';
      }
      var rush = Number.isFinite(Number(s.rush)) ? clamp(Number(s.rush), 0, 1) : 0;

      return {
        start: start,
        end: end,
        time: time,
        viewMode: viewMode,
        selected: selected,
        focus: focus,
        playing: Boolean(s.playing),
        dark: s.dark !== false,
        reduced: Boolean(s.reduced),
        rush: rush,
        palette: Number.isInteger(s.palette) && s.palette >= 0 && s.palette < 5 ? s.palette : 0,
        visuals: sanitizeVisuals(s.visuals)
      };
    }

    function drawCurrentFrame() {
      if (destroyed) return;
      var state = lastState;
      state.laneWeights = global.CometModel.laneVisibilityWeights(data.laneEventTimes, state.time, state.focus, state.reduced);
      var isInk = state.visuals && state.visuals.style === 'ink' && Boolean(global.CometInk);
      var effStyle = isInk ? 'ink' : 'comet';
      var theme = resolveVisualTheme(state.dark, state.visuals, state.palette);

      syncCanvasResolution();
      root.style.borderColor = theme.border;
      root.style.backgroundColor = theme.bgMid;

      // Static substrate cache (rebuilt ONLY on resize / theme / focus / style — zero rebuilds on scroll!)
      var nextSubKey = layout.width + '|' + layout.height + '|' + dpr + '|' +
        (state.dark ? '1' : '0') + '|' + (state.focus || '') + '|' + effStyle + '|' + state.palette;
      if (nextSubKey !== substrateKey) {
        substrateCtx.setTransform(1, 0, 0, 1, 0, 0);
        substrateCtx.globalAlpha = 1;
        substrateCtx.globalCompositeOperation = 'source-over';
        substrateCtx.setLineDash([]);
        substrateCtx.clearRect(0, 0, substrateCanvas.width, substrateCanvas.height);
        substrateCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
        if (isInk) {
          global.CometInk.renderSubstrate(substrateCtx, data, layout, theme, state.dark, state.focus, dpr);
        } else {
          renderSubstrateLayer(substrateCtx, data, layout, theme, state.dark, state.focus);
        }
        substrateKey = nextSubKey;
        substrateRebuilds += 1;
      }

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.globalAlpha = 1;
      ctx.globalCompositeOperation = 'source-over';
      ctx.setLineDash([]);
      ctx.clearRect(0, 0, layout.width, layout.height);
      ctx.drawImage(substrateCanvas, 0, 0, layout.width, layout.height);

      if (state.viewMode === 'full') {
        lastCameraImpulse = { dx: 0, dy: 0, angle: 0, active: false };
        var nextFullKey = layout.width + '|' + layout.height + '|' +
          state.start.toFixed(4) + '|' + state.end.toFixed(4);
        if (nextFullKey !== fullViewKey || !fullViewModel) {
          fullViewModel = buildFullViewModel(data, layout, state.start, state.end);
          const scale = layout.plotW / Math.max(0.1, state.end - state.start);
          const geom = buildWorldTileGeometry(data, layout, state.start, state.end, scale);
          const left = state.start * scale;
          fullViewModel.lanePaths = laneCurvePaths(data, layout, geom, left, state.end * scale, layout.plotLeft-left);
          fullViewKey = nextFullKey;
        }
        frameGeom = null;
        lastDrawnPockets = [];

        renderFullStarChart(
          ctx, data, layout, fullViewModel, state, theme, state.dark,
          hoveredIndex, hoveredClusterId, pointerState ? null : hoverPlotX
        );
        updateLaneButtonsDOM(state, theme);
        updateAccessibilityState(state, theme);
        return;
      }

      // --- LOCAL CAMERA VIEW (World-Anchored Smooth Motion) ---
      var span = Math.max(0.1, state.end - state.start);
      var pxPerSec = layout.plotW / span;

      // World-anchored pocket projection (zero per-frame re-measurement!)
      var probeGeom = {
        start: state.start,
        end: state.end,
        span: span,
        pxPerSec: pxPerSec,
        focusId: state.focus,
        worldAnchored: true,
        evalLaneAtTime: evalLaneAtTime
      };
      var projectedPockets = (data.scoreTimeline && global.CometScore && typeof global.CometScore.computePockets === 'function')
        ? global.CometScore.computePockets(ctx, data.scoreTimeline, data, layout, probeGeom)
        : [];

      frameGeom = buildFrameViewGeometry(data, layout, state.start, state.end, projectedPockets);
      if (!state.focus) {
        frameGeom.visibleEvents = frameGeom.visibleEvents.filter(function (ve) {
          return ve.event.oppLane < 1 || state.laneWeights[ve.event.oppLane] > 0;
        });
        frameGeom.visibleAuras = frameGeom.visibleAuras.filter(function (aura) {
          return aura.oppLanes.some(function (lane) { return state.laneWeights[lane] > 0; });
        });
      }

      // Layer 0b: Dynamic world-anchored time grid + subtle rush parallax ticks (always steady)
      renderTimeGrid(ctx, layout, state.start, state.end, theme, state.rush, state.reduced);

      // Apply impact to the battle art. The time grid and playhead stay steady.
      lastCameraImpulse = computeCameraImpactImpulse(layout, frameGeom, state, Boolean(pointerState));

      ctx.save();
      if (lastCameraImpulse.active) {
        ctx.beginPath();
        ctx.rect(layout.plotLeft - 8, layout.topPad - 4, layout.plotW + 16, layout.height - layout.topPad + 6);
        ctx.clip();
        var pivX = layout.plotLeft + layout.plotW * 0.5;
        var pivY = layout.stageTop + layout.stageH * 0.5;
        ctx.translate(pivX + lastCameraImpulse.dx, pivY + lastCameraImpulse.dy);
        if (lastCameraImpulse.angle !== 0) ctx.rotate(lastCameraImpulse.angle);
        ctx.translate(-pivX, -pivY);
      }

      // Layer 0c: Restrained quiet-interval rush slipstream & encounter zones/auras
      if (isInk) {
        global.CometInk.renderRushSlipstream(ctx, layout, frameGeom, state, theme, state.dark);
        global.CometInk.renderEncounterZones(ctx, data, layout, frameGeom, theme, state.dark, state.focus, state.reduced);
      } else {
        renderRushSlipstream(ctx, layout, frameGeom, state, theme, state.dark);
        renderEncounterAuras(ctx, data, layout, frameGeom, theme, state.dark, state.focus, state.reduced);
      }

      var headX = layout.plotLeft + ((clamp(state.time, frameGeom.start, frameGeom.end) - frameGeom.start) / frameGeom.span) * layout.plotW;
      var splitX = state.time < frameGeom.start
        ? layout.plotLeft
        : (state.time > frameGeom.end ? layout.plotRight + 2 : headX);

      // Layer 1 & 2: Reusable world-anchored tiled tracks (blueprint ahead, ignited behind)
      drawVisibleTracks(state, theme, pxPerSec, splitX, isInk);

      // Layer 3: Unattributed wipeout vertical bands
      if (isInk) {
        global.CometInk.renderWipeBands(ctx, layout, frameGeom.visibleEvents, state, theme, state.dark);
      } else {
        renderWipeBands(ctx, layout, frameGeom.visibleEvents, state, theme, state.dark);
      }

      // Layer 4: Live swimmers (ink) or live comet tails & depth-sorted comet heads (comet)
      if (isInk) {
        global.CometInk.renderLiveSwimmers(ctx, data, layout, frameGeom, state, theme, state.dark, inkHelpers);
      } else {
        renderLiveComets(ctx, data, layout, frameGeom, state, theme, state.dark);
      }

      // Layer 5: Controlled finite collision impacts & colorblind-safe factual event glyphs
      renderVictimContacts(ctx, frameGeom.visibleEvents, state, theme, layout.isNarrow, isInk, 1);
      if (isInk) {
        global.CometInk.renderImpactSplashesAndMarkers(ctx, data, layout, frameGeom, state, theme, state.dark, hoveredIndex, inkHelpers);
      } else {
        renderImpactBloomsAndMarkers(ctx, data, layout, frameGeom, state, theme, state.dark, hoveredIndex);
      }

      renderDuelFeedback(ctx, data, layout, frameGeom, state, theme, isInk);
      ctx.restore(); // end optional ctx-only camera impulse (canvas clientRect & HUD stay rock-steady!)

      // Layer 6: Continuous single vertical playhead + top clock pill
      renderPlayheadOverlay(ctx, layout, frameGeom.start, frameGeom.end, state, theme, state.dark, pointerState ? null : hoverPlotX);

      // Layer 7: World-anchored negative-space scores (floating callout removed; pass null obstacle rect)
      if (data.scoreTimeline && global.CometScore && typeof global.CometScore.renderPockets === 'function') {
        lastDrawnPockets = global.CometScore.renderPockets(
          ctx, data.scoreTimeline, frameGeom.scorePockets, layout, frameGeom, state, theme, state.dark, null
        );
      } else {
        lastDrawnPockets = [];
      }

      drawRestingTracks(state, theme, pxPerSec, isInk);
      updateLaneButtonsDOM(state, theme);
      updateAccessibilityState(state, theme);
    }

    function scheduleRepaint() {
      if (destroyed || pendingRaf) return;
      pendingRaf = global.requestAnimationFrame(function () {
        pendingRaf = 0;
        drawCurrentFrame();
      });
    }

    // ---------------- Hit-Testing & Pointer/Keyboard Interaction ----------------

    function xToTime(px) {
      var curStart = lastState.start;
      var curSpan = Math.max(0.1, lastState.end - lastState.start);
      var u = clamp((px - layout.plotLeft) / Math.max(1, layout.plotW), 0, 1);
      return clamp(curStart + u * curSpan, 0, data.duration);
    }

    function hitTestFullView(px, py) {
      if (!fullViewModel) return null;
      var focusId = lastState.focus;
      var eventR = layout.isNarrow ? 17 : 14;

      // 1. Direct hit on individual real event star (strictly excludes other opponents when focused!)
      var bestNode = null;
      var bestDist = Infinity;
      for (var i = 0; i < fullViewModel.eventNodes.length; i++) {
        var nd = fullViewModel.eventNodes[i];
        if (focusId && !isEventMatchingFocus(data, nd.event, focusId)) continue;
        var d = Math.hypot(px - nd.x, py - nd.y);
        if (d <= eventR && d < bestDist) {
          bestDist = d;
          bestNode = nd;
        }
      }
      if (bestNode) {
        return {
          type: 'event',
          event: bestNode.event,
          cluster: bestNode.cluster,
          x: bestNode.x,
          y: bestNode.y
        };
      }

      // 2. Hit on encounter cluster crown or vertical encounter band (strictly excludes non-focused opponents!)
      var bestCluster = null;
      var bestClusterDist = Infinity;
      var selfY = fullViewModel.selfY;
      for (var ci = 0; ci < fullViewModel.clusters.length; ci++) {
        var c = fullViewModel.clusters[ci];
        var oppInfo = focusId ? (c.perOpp[focusId] || null) : null;
        if (focusId && (!oppInfo || oppInfo.events.length === 0)) continue;

        var dCrown = Math.hypot(px - c.x, py - selfY);
        var inCrown = dCrown <= (c.radius + (layout.isNarrow ? 12 : 9));
        var bandPad = layout.isNarrow ? 10 : 8;
        var inBand = px >= (c.x0 - bandPad) && px <= (c.x1 + bandPad) &&
          py >= layout.stageTop + 4 && py <= layout.stageBottom;

        if (inCrown || inBand) {
          var scoreDist = inCrown ? dCrown * 0.5 : Math.abs(px - c.x) + 12;
          if (scoreDist < bestClusterDist) {
            bestClusterDist = scoreDist;
            bestCluster = c;
          }
        }
      }

      if (bestCluster) {
        var targetEv;
        if (focusId) {
          var fo = bestCluster.perOpp[focusId];
          targetEv = fo.featureEvent || fo.events[0];
        } else {
          targetEv = bestCluster.primaryEvent;
        }
        if (targetEv) {
          return {
            type: 'cluster',
            event: targetEv,
            cluster: bestCluster,
            x: bestCluster.x,
            y: selfY
          };
        }
      }

      return null;
    }

    function hitTestLocalEvent(px, py) {
      if (!frameGeom) return null;
      // Test the moving marker in its drawing coordinates. Keep the popover and time ruler anchored.
      if (lastCameraImpulse.active) {
        const cx = layout.plotLeft + layout.plotW * 0.5;
        const cy = layout.stageTop + layout.stageH * 0.5;
        const x = px - cx - lastCameraImpulse.dx;
        const y = py - cy - lastCameraImpulse.dy;
        const cos = Math.cos(lastCameraImpulse.angle), sin = Math.sin(lastCameraImpulse.angle);
        px = cx + x * cos + y * sin;
        py = cy - x * sin + y * cos;
      }
      var maxR = layout.isNarrow ? 24 : 19;
      var best = null;
      var bestScore = Infinity;

      for (var i = 0; i < frameGeom.visibleEvents.length; i++) {
        var ve = frameGeom.visibleEvents[i];
        if (!isEventMatchingFocus(data, ve.event, lastState.focus)) continue;
        var d = Math.hypot(px - ve.x, py - ve.y);
        if (d <= maxR && d < bestScore) {
          bestScore = d;
          best = ve;
        }
      }
      return best ? { type: 'event', event: best.event, cluster: null, x: best.x, y: best.y } : null;
    }

    function hitTestScene(px, py) {
      return lastState.viewMode === 'full' ? hitTestFullView(px, py) : hitTestLocalEvent(px, py);
    }

    function getCanvasPoint(e) {
      var rect = canvas.getBoundingClientRect();
      return {
        x: e.clientX - rect.left,
        y: e.clientY - rect.top
      };
    }

    function handleLaneClick(e) {
      e.stopPropagation();
      var lid = e.currentTarget.getAttribute('data-lane-id');
      if (!onFocus) return;
      if (lid === data.selfId) {
        if (lastState.focus !== null) onFocus(null);
      } else {
        onFocus(lastState.focus === lid ? null : lid);
      }
    }

    function handleLaneEnter(e) {
      var idx = Number(e.currentTarget.getAttribute('data-lane-index'));
      if (Number.isFinite(idx) && idx !== hoveredLaneIndex) {
        hoveredLaneIndex = idx;
        updateLaneButtonsDOM(lastState, resolveVisualTheme(lastState.dark, lastState.visuals, lastState.palette));
      }
    }

    function handleLaneLeave() {
      if (hoveredLaneIndex !== -1) {
        hoveredLaneIndex = -1;
        updateLaneButtonsDOM(lastState, resolveVisualTheme(lastState.dark, lastState.visuals, lastState.palette));
      }
    }

    function handleLaneFocus(e) {
      var idx = Number(e.currentTarget.getAttribute('data-lane-index'));
      if (Number.isFinite(idx)) {
        focusedLaneIndex = idx;
        updateLaneButtonsDOM(lastState, resolveVisualTheme(lastState.dark, lastState.visuals, lastState.palette));
      }
    }

    function handleLaneBlur() {
      if (focusedLaneIndex !== -1) {
        focusedLaneIndex = -1;
        updateLaneButtonsDOM(lastState, resolveVisualTheme(lastState.dark, lastState.visuals, lastState.palette));
      }
    }

    for (var bi = 0; bi < laneButtons.length; bi++) {
      laneButtons[bi].btn.addEventListener('click', handleLaneClick);
      laneButtons[bi].btn.addEventListener('pointerenter', handleLaneEnter);
      laneButtons[bi].btn.addEventListener('pointerleave', handleLaneLeave);
      laneButtons[bi].btn.addEventListener('focus', handleLaneFocus);
      laneButtons[bi].btn.addEventListener('blur', handleLaneBlur);
    }

    function handlePointerDown(e) {
      if (e.button !== 0 && e.pointerType === 'mouse') return;
      var pt = getCanvasPoint(e);
      if (pt.x < layout.plotLeft - 8 || pt.x > layout.plotRight + 8) return;

      var hit = hitTestScene(pt.x, pt.y);

      if (hit && hit.event) {
        pointerState = {
          mode: 'maybe-select',
          eventIndex: hit.event.index,
          startX: pt.x,
          startY: pt.y,
          pointerId: e.pointerId,
          pointerType: e.pointerType
        };
      } else {
        clearHoverState(true);
        pointerState = {
          mode: 'maybe-scrub',
          eventIndex: -1,
          startX: pt.x,
          startY: pt.y,
          pointerId: e.pointerId,
          pointerType: e.pointerType
        };
      }

      if (e.pointerType === 'mouse' && typeof canvas.setPointerCapture === 'function') {
        try { canvas.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
      }
    }

    function handlePointerMove(e) {
      var pt = getCanvasPoint(e);

      if (pointerState && pointerState.pointerId === e.pointerId) {
        var dx = pt.x - pointerState.startX;
        var dy = pt.y - pointerState.startY;
        if (pointerState.mode === 'scrub') {
          emitHoverIndex(-1);
          if (onSeek) onSeek(xToTime(pt.x));
          return;
        }
        if (pointerState.pointerType !== 'mouse' && Math.abs(dy) > 10 && Math.abs(dy) > Math.abs(dx) * 1.2) {
          pointerState = null;
          canvas.style.cursor = 'default';
          return;
        }
        if (Math.abs(dx) > 6 && (pointerState.pointerType === 'mouse' || Math.abs(dx) >= Math.abs(dy) * 1.1)) {
          pointerState.mode = 'scrub';
          clearHoverState(true);
          if (typeof canvas.setPointerCapture === 'function') {
            try { canvas.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
          }
          canvas.style.cursor = 'ew-resize';
          if (onSeek) onSeek(xToTime(pt.x));
        }
        return;
      }

      var inPlot = pt.x >= layout.plotLeft - 4 && pt.x <= layout.plotRight + 4;
      var hit = inPlot ? hitTestScene(pt.x, pt.y) : null;
      var nextHover = (hit && hit.type === 'event' && hit.event) ? hit.event.index : -1;
      var nextHoverCluster = (hit && hit.cluster) ? hit.cluster.id : -1;
      var nextPreviewIndex = (hit && hit.event && typeof hit.event.index === 'number') ? hit.event.index : -1;
      var nextHoverPlotX = (inPlot && !hit) ? clamp(pt.x, layout.plotLeft, layout.plotRight) : null;
      canvas.style.cursor = hit ? 'pointer' : (inPlot ? 'ew-resize' : 'default');

      emitHoverIndex(nextPreviewIndex);

      var hoverPlotChanged = (nextHoverPlotX === null) !== (hoverPlotX === null) ||
        (nextHoverPlotX !== null && hoverPlotX !== null && Math.abs(nextHoverPlotX - hoverPlotX) >= 1);

      if (nextHover !== hoveredIndex || nextHoverCluster !== hoveredClusterId || hoverPlotChanged) {
        hoveredIndex = nextHover;
        hoveredClusterId = nextHoverCluster;
        hoverPlotX = nextHoverPlotX;
        scheduleRepaint();
      }
    }

    function finishPointer(e, canceled) {
      if (!pointerState || pointerState.pointerId !== e.pointerId) return;
      var ps = pointerState;
      pointerState = null;

      if (typeof canvas.releasePointerCapture === 'function') {
        try { canvas.releasePointerCapture(e.pointerId); } catch (err) { /* ignore */ }
      }
      canvas.style.cursor = 'default';

      if (canceled) {
        clearHoverState(true);
        return;
      }

      var pt = getCanvasPoint(e);
      if (ps.mode === 'maybe-select' && ps.eventIndex >= 0) {
        if (ps.pointerType === 'touch' || ps.pointerType === 'pen') {
          emitHoverIndex(ps.eventIndex, 'touch');
          return;
        }
        if (lastState.viewMode === 'local' && typeof cb.onOpenEventMedia === 'function' &&
            cb.onOpenEventMedia(ps.eventIndex)) return;
        if (onSelect) onSelect(ps.eventIndex);
      } else if (ps.mode === 'maybe-scrub') {
        emitHoverIndex(-1);
        if (onSeek) onSeek(xToTime(pt.x));
      }
    }

    function handlePointerUp(e) {
      finishPointer(e, false);
    }

    function handlePointerCancel(e) {
      finishPointer(e, true);
    }

    function handlePointerLeave() {
      if (!pointerState && (hoveredIndex !== -1 || hoveredClusterId !== -1 || hoverPlotX !== null || emittedHoverIndex !== -1)) {
        var visualChanged = hoveredIndex !== -1 || hoveredClusterId !== -1 || hoverPlotX !== null;
        hoveredIndex = -1;
        hoveredClusterId = -1;
        hoverPlotX = null;
        canvas.style.cursor = 'default';
        if (hoverInput !== 'touch') emitHoverIndex(-1);
        if (visualChanged) scheduleRepaint();
      }
    }

    function handleWheel(e) {
      if (lastState.viewMode === 'full') return;
      var span = Math.max(0.1, lastState.end - lastState.start);
      if (!onPan || span >= data.duration - 0.5) return;
      var deltaPx = 0;
      if (e.shiftKey && Math.abs(e.deltaY) > 0) {
        deltaPx = e.deltaY;
      } else if (Math.abs(e.deltaX) > Math.abs(e.deltaY) * 1.2 && Math.abs(e.deltaX) > 0) {
        deltaPx = e.deltaX;
      }
      if (!deltaPx) return;
      e.preventDefault();
      clearHoverState(false);
      var deltaSec = (deltaPx / Math.max(1, layout.plotW)) * span;
      onPan(deltaSec);
    }

    function handleCanvasFocus() {
      canvasFocused = true;
      if (!pointerState && !canvas.dataset.returningFromPreview && canvas.matches(':focus-visible') && lastState.selected >= 0)
        emitHoverIndex(lastState.selected, 'keyboard');
      updateAccessibilityState(lastState, resolveVisualTheme(lastState.dark, lastState.visuals, lastState.palette));
    }

    function handleCanvasBlur(e) {
      canvasFocused = false;
      if (hoverInput === 'keyboard' && !e.relatedTarget?.closest?.('.event-float')) emitHoverIndex(-1, 'keyboard', 'reset');
      updateAccessibilityState(lastState, resolveVisualTheme(lastState.dark, lastState.visuals, lastState.palette));
    }

    function handleKeyDown(e) {
      if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
        e.preventDefault();
        var dir = e.key === 'ArrowRight' ? 1 : -1;
        if (e.shiftKey) {
          clearHoverState(true);
          if (onSeek) {
            var step = (lastState.viewMode === 'full' || (lastState.end - lastState.start) > 45) ? 5 : 1;
            onSeek(clamp(lastState.time + dir * step, lastState.start, lastState.end));
          }
          return;
        }
        if (onSelect && data.events.length > 0) {
          var pool = data.events;
          if (lastState.focus) {
            var focusedPool = data.events.filter(function (ev) {
              return isEventMatchingFocus(data, ev, lastState.focus);
            });
            if (focusedPool.length === 0) return;
            pool = focusedPool;
          }
          var curPos = -1;
          for (var i = 0; i < pool.length; i++) {
            if (pool[i].index === lastState.selected) {
              curPos = i;
              break;
            }
          }
          var nextPos = curPos === -1
            ? (dir > 0 ? 0 : pool.length - 1)
            : clamp(curPos + dir, 0, pool.length - 1);
          var keyIndex = pool[nextPos].index;
          onSelect(keyIndex);
          global.requestAnimationFrame(function () {
            if (!destroyed && document.activeElement === canvas) emitHoverIndex(keyIndex, 'keyboard');
          });
        }
      } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        if (!onFocus) return;
        var cycle = [null, data.lanes[1].id, data.lanes[2].id, data.lanes[3].id, data.lanes[4].id];
        var idx = cycle.indexOf(lastState.focus);
        var nextIdx = (idx + (e.key === 'ArrowDown' ? 1 : cycle.length - 1)) % cycle.length;
        onFocus(cycle[nextIdx]);
      } else if (e.key === 'Escape') {
        if (onFocus && lastState.focus !== null) {
          e.preventDefault();
          onFocus(null);
        }
      }
    }

    canvas.addEventListener('pointerdown', handlePointerDown);
    canvas.addEventListener('pointermove', handlePointerMove);
    canvas.addEventListener('pointerup', handlePointerUp);
    canvas.addEventListener('pointercancel', handlePointerCancel);
    canvas.addEventListener('pointerleave', handlePointerLeave);
    canvas.addEventListener('wheel', handleWheel, { passive: false });
    canvas.addEventListener('focus', handleCanvasFocus);
    canvas.addEventListener('blur', handleCanvasBlur);
    canvas.addEventListener('keydown', handleKeyDown);

    var resizeObserver = null;
    function handleHostResize() {
      if (destroyed) return;
      var w = host.clientWidth || (host.getBoundingClientRect ? host.getBoundingClientRect().width : 640);
      if (w < 40) return;
      var nextLayout = computeLayout(w);
      if (nextLayout.width !== layout.width || nextLayout.height !== layout.height) {
        layout = nextLayout;
        substrateKey = '';
        tileContextKey = '';
        fullViewKey = '';
        scheduleRepaint();
      }
    }

    if (typeof global.ResizeObserver === 'function') {
      resizeObserver = new global.ResizeObserver(handleHostResize);
      resizeObserver.observe(host);
    }

    // Read-only debug/verification touchpoint (stable public diagnostics + visuals/motion/star-chart telemetry)
    host.__cometSceneDebug = {
      getMetrics: function () {
        var curVis = lastState.visuals || DEFAULT_VISUALS;
        var effStyle = (curVis.style === 'ink' && Boolean(global.CometInk)) ? 'ink' : 'comet';
        return {
          width: layout.width,
          height: layout.height,
          dpr: dpr,
          lanes: data.lanes.length,
          events: data.events.length,
          episodes: data.episodes.length,
          meshSamples: lastState.viewMode === 'full' ? 0 : lastFrameMeshSamples,
          depthChunks: lastState.viewMode === 'full' ? 0 : lastFrameDepthChunks,
          viewMode: lastState.viewMode,
          isFullView: lastState.viewMode === 'full',
          rush: lastState.rush,
          tileCacheSize: tilePool.size,
          tileHits: tileHits,
          tileMisses: tileMisses,
          substrateRebuilds: substrateRebuilds,
          fullClusters: fullViewModel ? fullViewModel.clusters.length : 0,
          visuals: {
            style: curVis.style,
            rings: curVis.rings,
            sparks: curVis.sparks,
            shake: curVis.shake
          },
          effectiveStyle: effStyle,
          cameraImpulse: {
            dx: lastCameraImpulse.dx,
            dy: lastCameraImpulse.dy,
            angle: lastCameraImpulse.angle
          },
          hoverIndex: emittedHoverIndex,
          state: Object.assign({}, lastState, {
            visuals: {
              style: curVis.style,
              rings: curVis.rings,
              sparks: curVis.sparks,
              shake: curVis.shake
            }
          })
        };
      },
      sampleLane: function (laneId, t) {
        var idx = data.laneIndexById[laneId];
        if (idx == null) return null;
        var span = Math.max(0.1, lastState.end - lastState.start);
        var pxPerSec = layout.plotW / span;
        var df = clamp((pxPerSec - 4.0) / 26.0, 0, 1);
        var r = evalLiveHead(data, idx, t, df);
        return {
          x: layout.plotLeft + ((t - lastState.start) / span) * layout.plotW,
          y: layout.stageTop + r.yFrac * layout.stageH,
          z: r.z,
          state: r.state,
          outcome: r.duel ? r.duel.won : null,
          inOrbit: r.inOrbit,
          bodyCount: r.bodyCount
        };
      },
      getVisibleEvents: function () {
        if (lastState.viewMode === 'full' && fullViewModel) {
          return fullViewModel.eventNodes.map(function (nd) {
            return {
              index: nd.event.index,
              at: nd.event.at,
              kind: nd.event.kind,
              opponent: nd.event.opponent,
              oppLane: nd.event.oppLane,
              isTrade: nd.event.isTrade,
              clusterId: nd.clusterId,
              selectable: !lastState.focus || isEventMatchingFocus(data, nd.event, lastState.focus),
              x: nd.x,
              y: nd.y
            };
          });
        }
        if (!frameGeom) return [];
        return frameGeom.visibleEvents.map(function (ve) {
          return {
            index: ve.event.index,
            at: ve.event.at,
            kind: ve.event.kind,
            opponent: ve.event.opponent,
            oppLane: ve.event.oppLane,
            isTrade: ve.event.isTrade,
            x: ve.x,
            y: ve.y
          };
        });
      },
      getFullViewClusters: function () {
        if (!fullViewModel) return [];
        var focusId = lastState.focus;
        return fullViewModel.clusters.map(function (c) {
          var oppInfo = focusId ? (c.perOpp[focusId] || null) : null;
          var selectableEv = focusId
            ? (oppInfo ? (oppInfo.featureEvent || oppInfo.events[0]) : null)
            : c.primaryEvent;
          return {
            id: c.id,
            firstAt: c.firstAt,
            lastAt: c.lastAt,
            centerAt: c.centerAt,
            x: c.x,
            y: c.y,
            x0: c.x0,
            x1: c.x1,
            radius: c.radius,
            kills: oppInfo ? oppInfo.kills : c.kills,
            deaths: oppInfo ? oppInfo.deaths : c.deaths,
            trades: oppInfo ? Math.ceil(oppInfo.trades / 2) : c.trades,
            wipeEnemy: focusId ? 0 : c.wipeEnemy,
            wipeAlly: focusId ? 0 : c.wipeAlly,
            total: oppInfo ? oppInfo.events.length : c.total,
            intensity: c.intensity,
            isHotSpot: c.isHotSpot,
            oppLanes: c.oppLanes.slice(),
            oppIds: c.oppIds.slice(),
            eventIndices: c.eventIndices.slice(),
            primaryEventIndex: selectableEv ? selectableEv.index : -1,
            focusedMatch: !focusId || Boolean(oppInfo)
          };
        });
      },
      getCacheStats: function () {
        var pocketStats = (global.CometScore && typeof global.CometScore.getAtlasStats === 'function')
          ? global.CometScore.getAtlasStats(data)
          : { hits: 0, misses: 0, atlases: 0 };
        var inkStats = (global.CometInk && typeof global.CometInk.getCacheStats === 'function')
          ? global.CometInk.getCacheStats()
          : { paperTiles: 0, paperHits: 0, paperMisses: 0 };
        return {
          tileCacheSize: tilePool.size,
          tileHits: tileHits,
          tileMisses: tileMisses,
          substrateRebuilds: substrateRebuilds,
          pocketCacheHits: pocketStats.hits,
          pocketCacheMisses: pocketStats.misses,
          inkPaperTiles: inkStats.paperTiles,
          inkPaperHits: inkStats.paperHits,
          inkPaperMisses: inkStats.paperMisses
        };
      },
      getScorePockets: function () {
        return lastDrawnPockets.slice();
      }
    };

    function render(state) {
      if (destroyed) return;
      var prevViewMode = lastState.viewMode;
      var prevFocus = lastState.focus;
      lastState = sanitizeState(state);

      if (lastState.viewMode !== prevViewMode) {
        hoveredIndex = -1;
        hoveredClusterId = -1;
        emitHoverIndex(-1, 'pointer', 'reset');
      } else if (lastState.focus !== prevFocus) {
        if (hoveredClusterId >= 0) {
          hoveredClusterId = -1;
          hoveredIndex = -1;
          emitHoverIndex(-1, 'pointer', 'reset');
        } else if (emittedHoverIndex >= 0) {
          var focusEv = data.eventByIndex[emittedHoverIndex];
          if (!focusEv || !isEventMatchingFocus(data, focusEv, lastState.focus)) {
            hoveredIndex = -1;
            emitHoverIndex(-1, 'pointer', 'reset');
          }
        }
      }
      if (emittedHoverIndex >= 0) {
        var visEv = data.eventByIndex[emittedHoverIndex];
        if (!visEv || visEv.at < lastState.start - 0.05 || visEv.at > lastState.end + 0.05) {
          hoveredIndex = -1;
          hoveredClusterId = -1;
          emitHoverIndex(-1, 'pointer', 'reset');
        }
      }

      var curW = host.clientWidth || 0;
      if (curW >= 40 && Math.abs(Math.round(curW) - layout.width) > 1) {
        layout = computeLayout(curW);
      }
      drawCurrentFrame();
    }

    function destroy() {
      if (destroyed) return;
      destroyed = true;
      emitHoverIndex(-1);
      if (pendingRaf) {
        global.cancelAnimationFrame(pendingRaf);
        pendingRaf = 0;
      }
      if (resizeObserver) {
        resizeObserver.disconnect();
        resizeObserver = null;
      }
      for (var k = 0; k < laneButtons.length; k++) {
        laneButtons[k].btn.removeEventListener('click', handleLaneClick);
        laneButtons[k].btn.removeEventListener('pointerenter', handleLaneEnter);
        laneButtons[k].btn.removeEventListener('pointerleave', handleLaneLeave);
        laneButtons[k].btn.removeEventListener('focus', handleLaneFocus);
        laneButtons[k].btn.removeEventListener('blur', handleLaneBlur);
      }
      canvas.removeEventListener('pointerdown', handlePointerDown);
      canvas.removeEventListener('pointermove', handlePointerMove);
      canvas.removeEventListener('pointerup', handlePointerUp);
      canvas.removeEventListener('pointercancel', handlePointerCancel);
      canvas.removeEventListener('pointerleave', handlePointerLeave);
      canvas.removeEventListener('wheel', handleWheel);
      canvas.removeEventListener('focus', handleCanvasFocus);
      canvas.removeEventListener('blur', handleCanvasBlur);
      canvas.removeEventListener('keydown', handleKeyDown);

      try { delete host.__cometSceneDebug; } catch (e) { host.__cometSceneDebug = undefined; }

      if (root.parentNode === host) {
        host.removeChild(root);
      }

      flushTilePool();
      while (recycledPairs.length > 0) {
        var rp = recycledPairs.pop();
        rp.bpCanvas.width = 0;
        rp.igCanvas.width = 0;
      }
      frameGeom = null;
      fullViewModel = null;
      substrateCanvas.width = 0;
    }

    syncCanvasResolution();

    return {
      render: render,
      eventAnchor: eventAnchor,
      plotBounds: function () {
        const bounds = canvas.getBoundingClientRect();
        return {left: bounds.left + layout.plotLeft, top: bounds.top,
          width: layout.plotW, height: bounds.height};
      },
      destroy: destroy
    };
  }

  function getSelfColor(dark, style, palette) {
    return resolveVisualTheme(dark !== false, {style: style}, palette).lanes[0].main;
  }

  function getLaneColors(dark, style, palette) {
    return resolveVisualTheme(dark !== false, {style: style}, palette).lanes.map(lane => lane.main);
  }

  global.CometScene = {
    mount: mount,
    getSelfColor: getSelfColor,
    getLaneColors: getLaneColors
  };
})(window);
