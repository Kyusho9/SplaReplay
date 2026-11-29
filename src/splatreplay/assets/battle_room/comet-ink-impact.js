/* Contact, airborne filaments and settled pigment share one seeded match-time animation. */
(function (global) {
  'use strict';
  global.createVictimInk = function ({clamp, smoothstep, mixHex, hexToRgba}) {
    return function drawVictimInk(ctx, q) {
      if (!ctx || !q) return;
      const age = q.age;
      if (!Number.isFinite(age) || age < 0) return;
      const ox0 = q.x;
      const oy0 = q.y;
      if (!Number.isFinite(ox0) || !Number.isFinite(oy0)) return;

      const rawStrength = q.strength == null ? 2 : q.strength;
      const strength = clamp(Math.round(rawStrength), 0, 3);
      if (strength <= 0) return;

      const reduced = Boolean(q.reduced);
      const isInk = Boolean(q.ink);
      const isDark = Boolean(q.dark);
      const isNarrow = Boolean(q.narrow);
      const geoScale = Number.isFinite(q.scale) ? clamp(q.scale, 0.65, 1.15) : 1;
      const s = geoScale * (isNarrow ? 0.82 : 1);

      const maxDur = reduced ? 1.92 : (isInk ? 2.08 : 1.78);
      if (age > maxDur) return;

      if (!q.color) return;
      const baseHex = q.color;

      function ss(u) {
        return smoothstep(clamp(u, 0, 1));
      }

      function hexLuma(hex) {
        if (typeof hex !== 'string') return 0.5;
        const h = hex.charCodeAt(0) === 35 ? hex.slice(1) : hex;
        let r;
        let g;
        let b;
        if (h.length === 3) {
          r = parseInt(h[0] + h[0], 16);
          g = parseInt(h[1] + h[1], 16);
          b = parseInt(h[2] + h[2], 16);
        } else if (h.length >= 6) {
          r = parseInt(h.slice(0, 2), 16);
          g = parseInt(h.slice(2, 4), 16);
          b = parseInt(h.slice(4, 6), 16);
        } else {
          return 0.5;
        }
        if (!Number.isFinite(r) || !Number.isFinite(g) || !Number.isFinite(b)) return 0.5;
        return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;
      }

      const rawSeed = Number.isFinite(q.seed) ? q.seed : 1;
      const seedInt = Math.floor(rawSeed);
      const seedFrac = Math.floor((rawSeed - seedInt) * 16777216);
      let rngState = (
        Math.imul(seedInt ^ 0x9e3779b9, 0x85ebca6b) ^
        Math.imul(seedFrac ^ 0x243f6a88, 0xc2b2ae35)
      ) >>> 0;
      if (rngState === 0) rngState = 0x6d2b79f5;

      function rand() {
        rngState = (rngState + 0x6d2b79f5) >>> 0;
        let t = Math.imul(rngState ^ (rngState >>> 15), 1 | rngState);
        t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
      }

      const luma = hexLuma(baseHex);
      const bodyHex = isDark
        ? (luma < 0.26 ? mixHex(baseHex, '#ffffff', 0.14) : baseHex)
        : (luma > 0.78 ? mixHex(baseHex, '#1c1814', 0.09) : baseHex);
      const rimHex = isDark
        ? mixHex(baseHex, '#05070d', 0.48)
        : mixHex(baseHex, '#12151f', luma > 0.64 ? 0.44 : 0.30);
      const shadowHex = isDark
        ? '#03050a'
        : mixHex(baseHex, '#0c1018', 0.62);
      const sheenHex = isDark
        ? mixHex(baseHex, '#ffffff', luma < 0.28 ? 0.68 : 0.78)
        : mixHex(baseHex, '#ffffff', luma > 0.72 ? 0.88 : 0.76);
      const catchHex = mixHex(baseHex, '#ffffff', 0.46);

      const LIGHT_ANGLE = -2.35619449;
      const SHADOW_DX = (isInk ? 0.95 : 0.65) * s;
      const SHADOW_DY = (isInk ? 1.25 : 0.85) * s;
      const SHADOW_ALPHA = isDark
        ? (isInk ? 0.34 : 0.18)
        : (isInk ? 0.17 : 0.09);
      const RIM_ALPHA = isDark
        ? (isInk ? 0.56 : 0.36)
        : (isInk ? (luma > 0.64 ? 0.62 : 0.48) : (luma > 0.64 ? 0.46 : 0.34));
      const SHEEN_ALPHA = isDark
        ? (isInk ? 0.68 : 0.56)
        : (isInk ? 0.76 : 0.62);
      const GLINT_ALPHA = isDark
        ? (isInk ? 0.82 : 0.70)
        : (isInk ? 0.88 : 0.72);
      const NEED_DARK_CATCH = isDark && luma < 0.34;

      const strReach = strength === 1 ? 0.74 : (strength === 2 ? 1.0 : 1.24);
      const strSize = strength === 1 ? 0.78 : (strength === 2 ? 1.0 : 1.16);
      const strAlpha = strength === 1 ? 0.86 : 1.0;
      const clearR = (isInk ? 7.6 : 6.8) * s;

      const hasDir = Number.isFinite(q.direction) && q.direction !== 0;
      const baseDir = hasDir
        ? (q.direction < 0 ? Math.PI : 0)
        : (rand() < 0.5 ? 0 : Math.PI);
      const dirTilt = (rand() - 0.5) * (hasDir ? 0.56 : 1.12);
      const dirAngle = baseDir + dirTilt;
      const flankSign = rand() < 0.5 ? -1 : 1;

      const gxBuf = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
      const gyBuf = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
      const oxBuf = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
      const oyBuf = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
      const ixBuf = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
      const iyBuf = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
      const hxBuf = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
      const hyBuf = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0];

      function traceSmoothClosed(xs, ys, n, offX, offY) {
        const mx0 = (xs[n - 1] + xs[0]) * 0.5 + offX;
        const my0 = (ys[n - 1] + ys[0]) * 0.5 + offY;
        ctx.beginPath();
        ctx.moveTo(mx0, my0);
        for (let i = 0; i < n; i++) {
          const ni = i + 1 === n ? 0 : i + 1;
          ctx.quadraticCurveTo(
            xs[i] + offX,
            ys[i] + offY,
            (xs[i] + xs[ni]) * 0.5 + offX,
            (ys[i] + ys[ni]) * 0.5 + offY
          );
        }
        ctx.closePath();
      }

      function traceCrescent(ox, oy, ix, iy, n, offX, offY) {
        ctx.beginPath();
        ctx.moveTo(ox[0] + offX, oy[0] + offY);
        for (let i = 1; i < n - 2; i++) {
          ctx.quadraticCurveTo(
            ox[i] + offX,
            oy[i] + offY,
            (ox[i] + ox[i + 1]) * 0.5 + offX,
            (oy[i] + oy[i + 1]) * 0.5 + offY
          );
        }
        ctx.quadraticCurveTo(
          ox[n - 2] + offX,
          oy[n - 2] + offY,
          ox[n - 1] + offX,
          oy[n - 1] + offY
        );
        for (let i = n - 2; i > 1; i--) {
          ctx.quadraticCurveTo(
            ix[i] + offX,
            iy[i] + offY,
            (ix[i] + ix[i - 1]) * 0.5 + offX,
            (iy[i] + iy[i - 1]) * 0.5 + offY
          );
        }
        ctx.quadraticCurveTo(
          ix[1] + offX,
          iy[1] + offY,
          ox[0] + offX,
          oy[0] + offY
        );
        ctx.closePath();
      }

      function sampleGlobVertex(
        ang,
        rxFront,
        rxBack,
        ry,
        airSpeed,
        tailTaper,
        tailBend,
        lobeGain,
        a1,
        p1,
        a2,
        p2,
        a3,
        p3,
        toeGain,
        inset,
        cosV,
        sinV,
        cx,
        cy,
        outX,
        outY,
        idx
      ) {
        const ca = Math.cos(ang);
        const sa = Math.sin(ang);
        let ex = (ca >= 0 ? rxFront : rxBack) * ca;
        let ey = ry * sa;
        let bend = 0;
        if (ca < 0 && airSpeed > 0.001) {
          const tailW = ca * ca;
          ey *= 1 - airSpeed * tailTaper * tailW;
          bend = airSpeed * tailBend * tailW;
        }
        const lobe = 1 + lobeGain * (
          a1 * Math.cos(ang + p1) +
          a2 * Math.cos(2 * ang + p2) +
          a3 * Math.cos(3 * ang + p3)
        ) + (ca > 0 && toeGain > 0 ? toeGain * ca * ca * ca : 0);
        const lx = ex * lobe * inset;
        const ly = (ey * lobe + bend) * inset;
        outX[idx] = cx + lx * cosV - ly * sinV;
        outY[idx] = cy + lx * sinV + ly * cosV;
      }

      function drawLiquidGlob(
        cx,
        cy,
        velAngle,
        rEff,
        airSpeed,
        sqEase,
        wobble,
        a1,
        p1,
        a2,
        p2,
        a3,
        p3,
        toeAmp,
        tailBend,
        alpha,
        wetAlpha,
        verts,
        bodyOp
      ) {
        if (alpha <= 0.015 || rEff <= 0.45) return;

        const rxFront = rEff * (1 + airSpeed * (isInk ? 0.40 : 0.56) + sqEase * 0.10 - wobble * 0.45);
        const rxBack = rEff * (1 + airSpeed * (isInk ? 1.50 : 2.18) - sqEase * 0.06);
        const ry = rEff * (1 - airSpeed * (isInk ? 0.24 : 0.34) + sqEase * (isInk ? 0.20 : 0.11) + wobble * 0.85);
        const tailTaper = isInk ? 0.48 : 0.64;
        const lobeGain = (isInk ? 1.0 : 0.44) * (0.26 + 0.74 * sqEase);
        const toeGain = sqEase * toeAmp * (isInk ? 1.0 : 0.55);
        const cosV = Math.cos(velAngle);
        const sinV = Math.sin(velAngle);

        for (let k = 0; k < verts; k++) {
          const ang = (k / verts) * 6.283185307;
          sampleGlobVertex(
            ang, rxFront, rxBack, ry, airSpeed, tailTaper, tailBend,
            lobeGain, a1, p1, a2, p2, a3, p3, toeGain, 1.0,
            cosV, sinV, cx, cy, gxBuf, gyBuf, k
          );
        }

        if (rEff >= 1.65 * s && alpha > 0.05) {
          traceSmoothClosed(gxBuf, gyBuf, verts, SHADOW_DX, SHADOW_DY);
          ctx.fillStyle = hexToRgba(shadowHex, clamp(SHADOW_ALPHA * alpha, 0, 1));
          ctx.fill();
        }

        traceSmoothClosed(gxBuf, gyBuf, verts, 0, 0);
        ctx.fillStyle = hexToRgba(bodyHex, clamp(bodyOp * alpha, 0, 1));
        ctx.fill();

        if (rEff >= 1.35 * s) {
          ctx.strokeStyle = hexToRgba(rimHex, clamp(RIM_ALPHA * alpha, 0, 1));
          ctx.lineWidth = clamp(rEff * (isInk ? 0.17 : 0.12), 0.55, 1.45);
          ctx.stroke();
        }

        if (wetAlpha > 0.03 && rEff >= 1.45 * s) {
          const litLocal = LIGHT_ANGLE - velAngle;
          const spread = rEff >= 2.6 * s ? 0.56 : 0.46;
          const inset = isInk ? 0.64 : 0.66;

          sampleGlobVertex(
            litLocal - spread, rxFront, rxBack, ry, airSpeed, tailTaper, tailBend,
            lobeGain, a1, p1, a2, p2, a3, p3, toeGain, inset * 0.96,
            cosV, sinV, cx, cy, hxBuf, hyBuf, 0
          );
          sampleGlobVertex(
            litLocal, rxFront, rxBack, ry, airSpeed, tailTaper, tailBend,
            lobeGain, a1, p1, a2, p2, a3, p3, toeGain, inset * 1.04,
            cosV, sinV, cx, cy, hxBuf, hyBuf, 1
          );
          sampleGlobVertex(
            litLocal + spread, rxFront, rxBack, ry, airSpeed, tailTaper, tailBend,
            lobeGain, a1, p1, a2, p2, a3, p3, toeGain, inset * 0.96,
            cosV, sinV, cx, cy, hxBuf, hyBuf, 2
          );

          if (NEED_DARK_CATCH && rEff >= 2.0 * s) {
            sampleGlobVertex(
              litLocal - 0.72, rxFront, rxBack, ry, airSpeed, tailTaper, tailBend,
              lobeGain, a1, p1, a2, p2, a3, p3, toeGain, 0.92,
              cosV, sinV, cx, cy, hxBuf, hyBuf, 3
            );
            sampleGlobVertex(
              litLocal, rxFront, rxBack, ry, airSpeed, tailTaper, tailBend,
              lobeGain, a1, p1, a2, p2, a3, p3, toeGain, 0.95,
              cosV, sinV, cx, cy, hxBuf, hyBuf, 4
            );
            sampleGlobVertex(
              litLocal + 0.72, rxFront, rxBack, ry, airSpeed, tailTaper, tailBend,
              lobeGain, a1, p1, a2, p2, a3, p3, toeGain, 0.92,
              cosV, sinV, cx, cy, hxBuf, hyBuf, 5
            );
            ctx.beginPath();
            ctx.moveTo(hxBuf[3], hyBuf[3]);
            ctx.quadraticCurveTo(hxBuf[4], hyBuf[4], hxBuf[5], hyBuf[5]);
            ctx.strokeStyle = hexToRgba(catchHex, clamp(0.46 * alpha, 0, 1));
            ctx.lineWidth = clamp(rEff * 0.14, 0.65, 1.2);
            ctx.stroke();
          }

          ctx.beginPath();
          ctx.moveTo(hxBuf[0], hyBuf[0]);
          ctx.quadraticCurveTo(hxBuf[1], hyBuf[1], hxBuf[2], hyBuf[2]);
          ctx.strokeStyle = hexToRgba(sheenHex, clamp(SHEEN_ALPHA * wetAlpha, 0, 1));
          ctx.lineWidth = clamp(rEff * (isInk ? 0.28 : 0.20), 0.7, 2.3);
          ctx.stroke();

          if (rEff >= 2.15 * s) {
            sampleGlobVertex(
              litLocal - 0.28, rxFront, rxBack, ry, airSpeed, tailTaper, tailBend,
              lobeGain, a1, p1, a2, p2, a3, p3, toeGain, 0.68,
              cosV, sinV, cx, cy, hxBuf, hyBuf, 0
            );
            sampleGlobVertex(
              litLocal - 0.04, rxFront, rxBack, ry, airSpeed, tailTaper, tailBend,
              lobeGain, a1, p1, a2, p2, a3, p3, toeGain, 0.71,
              cosV, sinV, cx, cy, hxBuf, hyBuf, 1
            );
            sampleGlobVertex(
              litLocal + 0.20, rxFront, rxBack, ry, airSpeed, tailTaper, tailBend,
              lobeGain, a1, p1, a2, p2, a3, p3, toeGain, 0.68,
              cosV, sinV, cx, cy, hxBuf, hyBuf, 2
            );
            ctx.beginPath();
            ctx.moveTo(hxBuf[0], hyBuf[0]);
            ctx.quadraticCurveTo(hxBuf[1], hyBuf[1], hxBuf[2], hyBuf[2]);
            ctx.strokeStyle = hexToRgba('#ffffff', clamp(GLINT_ALPHA * wetAlpha, 0, 1));
            ctx.lineWidth = clamp(rEff * (isInk ? 0.13 : 0.10), 0.5, 1.15);
            ctx.stroke();
          }
        }
      }

      function drawPressureSheet(
        aCenter,
        aSpan,
        samples,
        outerTravel,
        innerTravel,
        sheetDur,
        f1,
        ph1,
        f2,
        ph2,
        ph3,
        biasPh,
        rAmp1,
        rAmp2,
        alphaScale
      ) {
        if (age >= sheetDur) return;
        const u = clamp(age / sheetDur, 0, 1);
        const fadeIn = ss(age / 0.024);
        const fadeOut = 1 - ss((u - 0.34) / 0.66);
        const alpha = fadeIn * fadeOut * alphaScale * strAlpha;
        if (alpha <= 0.015) return;

        const expRate = isInk ? 15.5 : 19.5;
        const expP = 1 - Math.exp(-age * expRate);
        const rInnerBase = clearR + innerTravel * Math.pow(u, 0.72);
        const rOuterBase = clearR + (isInk ? 2.4 : 1.7) * s + outerTravel * expP;
        const thickBase = Math.max(0.6 * s, rOuterBase - rInnerBase);
        const aStart = aCenter - aSpan * 0.5;

        let bestLit = -2;
        let bestIdx = Math.floor(samples * 0.5);

        for (let i = 0; i < samples; i++) {
          const frac = i / (samples - 1);
          const ang = aStart + aSpan * frac;
          const ca = Math.cos(ang);
          const sa = Math.sin(ang);
          const env = Math.pow(Math.max(0, Math.sin(frac * Math.PI)), 0.62);
          const asym = 0.76 + 0.34 * Math.sin((frac + biasPh) * Math.PI);
          const ripple = Math.max(
            0.35,
            1 + rAmp1 * Math.sin(frac * Math.PI * f1 + ph1) +
            rAmp2 * Math.cos(frac * Math.PI * f2 + ph2)
          );
          const inWave = 1 + 0.08 * Math.sin(frac * Math.PI * 2.5 + ph3);
          const rIn = rInnerBase * inWave;
          const th = thickBase * env * asym * ripple;
          const rOut = rIn + th;

          ixBuf[i] = ox0 + ca * rIn;
          iyBuf[i] = oy0 + sa * rIn;
          oxBuf[i] = ox0 + ca * rOut;
          oyBuf[i] = oy0 + sa * rOut;

          const ndotl = Math.cos(ang - LIGHT_ANGLE);
          const hBias = ndotl >= 0 ? 0.68 : 0.40;
          const rH = rIn + th * hBias;
          hxBuf[i] = ox0 + ca * rH;
          hyBuf[i] = oy0 + sa * rH;

          if (i >= 1 && i <= samples - 2 && ndotl > bestLit) {
            bestLit = ndotl;
            bestIdx = i;
          }
        }

        traceCrescent(oxBuf, oyBuf, ixBuf, iyBuf, samples, SHADOW_DX, SHADOW_DY);
        ctx.fillStyle = hexToRgba(shadowHex, clamp(SHADOW_ALPHA * 0.85 * alpha, 0, 1));
        ctx.fill();

        traceCrescent(oxBuf, oyBuf, ixBuf, iyBuf, samples, 0, 0);
        ctx.fillStyle = hexToRgba(bodyHex, clamp((isInk ? 0.90 : 0.70) * alpha, 0, 1));
        ctx.fill();

        ctx.strokeStyle = hexToRgba(rimHex, clamp(RIM_ALPHA * 0.9 * alpha, 0, 1));
        ctx.lineWidth = (isInk ? 1.15 : 0.72) * s;
        ctx.stroke();

        if (samples >= 5) {
          const litStrength = 0.48 + 0.52 * Math.max(0, bestLit);
          ctx.beginPath();
          ctx.moveTo(hxBuf[1], hyBuf[1]);
          for (let i = 2; i < samples - 2; i++) {
            ctx.quadraticCurveTo(
              hxBuf[i],
              hyBuf[i],
              (hxBuf[i] + hxBuf[i + 1]) * 0.5,
              (hyBuf[i] + hyBuf[i + 1]) * 0.5
            );
          }
          ctx.quadraticCurveTo(
            hxBuf[samples - 2],
            hyBuf[samples - 2],
            hxBuf[samples - 2],
            hyBuf[samples - 2]
          );
          ctx.strokeStyle = hexToRgba(sheenHex, clamp(SHEEN_ALPHA * litStrength * alpha, 0, 1));
          ctx.lineWidth = clamp(thickBase * (isInk ? 0.22 : 0.17), 0.75, 2.2);
          ctx.stroke();

          const i0 = Math.max(1, bestIdx - 1);
          const i2 = Math.min(samples - 2, bestIdx + 1);
          if (i2 > i0) {
            ctx.beginPath();
            ctx.moveTo((hxBuf[i0] + hxBuf[bestIdx]) * 0.5, (hyBuf[i0] + hyBuf[bestIdx]) * 0.5);
            ctx.quadraticCurveTo(
              hxBuf[bestIdx],
              hyBuf[bestIdx],
              (hxBuf[bestIdx] + hxBuf[i2]) * 0.5,
              (hyBuf[bestIdx] + hyBuf[i2]) * 0.5
            );
            ctx.strokeStyle = hexToRgba('#ffffff', clamp(GLINT_ALPHA * litStrength * alpha, 0, 1));
            ctx.lineWidth = clamp(thickBase * (isInk ? 0.11 : 0.08), 0.5, 1.1);
            ctx.stroke();
          }
        }
      }

      function drawLigament(ax, ay, bx, by, rBase, sp, bendSign) {
        const dx = bx - ax;
        const dy = by - ay;
        const dist = Math.hypot(dx, dy);
        if (dist < 2.4 * s || dist > 36 * s) return;

        const fade = ss(sp / 0.18) * (1 - ss((sp - 0.52) / 0.48));
        const alpha = fade * (isInk ? 0.86 : 0.54) * strAlpha;
        if (alpha <= 0.02) return;

        const nx = -dy / dist;
        const ny = dx / dist;
        const wA = rBase * (isInk ? 0.54 : 0.30) * (1 - sp * 0.64);
        const wB = rBase * (isInk ? 0.46 : 0.26) * (1 - sp * 0.58);
        const wMid = rBase * (isInk ? 0.23 : 0.11) * Math.pow(Math.max(0, 1 - sp), 1.65);
        const bend = bendSign * dist * 0.10;
        const mx = (ax + bx) * 0.5 + nx * bend;
        const my = (ay + by) * 0.5 + ny * bend;

        ctx.beginPath();
        ctx.moveTo(ax + nx * wA, ay + ny * wA);
        ctx.quadraticCurveTo(mx + nx * wMid, my + ny * wMid, bx + nx * wB, by + ny * wB);
        ctx.lineTo(bx - nx * wB, by - ny * wB);
        ctx.quadraticCurveTo(mx - nx * wMid, my - ny * wMid, ax - nx * wA, ay - ny * wA);
        ctx.closePath();
        ctx.fillStyle = hexToRgba(bodyHex, clamp(alpha, 0, 1));
        ctx.fill();

        if (isInk && wMid > 0.38 * s) {
          ctx.beginPath();
          ctx.moveTo(ax + nx * wA * 0.35, ay + ny * wA * 0.35);
          ctx.quadraticCurveTo(mx, my, bx + nx * wB * 0.3, by + ny * wB * 0.3);
          ctx.strokeStyle = hexToRgba(sheenHex, clamp(SHEEN_ALPHA * 0.55 * alpha, 0, 1));
          ctx.lineWidth = clamp(wMid * 0.75, 0.45, 1.0);
          ctx.stroke();
        }
      }

      ctx.save();
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';

      if (reduced) {
        const fadeIn = ss(age / 0.09);
        const fadeOut = 1 - ss((age - 1.36) / 0.56);
        const envAlpha = fadeIn * fadeOut * strAlpha;
        if (envAlpha > 0.015) {
          const nSpots = strength === 1 ? 4 : (strength === 2 ? 6 : 8);
          const bodyOp = isInk ? 0.88 : 0.74;
          const wetFade = 1 - ss((age - 1.24) / 0.44);

          for (let i = 0; i < nSpots; i++) {
            const isCounter = i === nSpots - 1 && nSpots >= 5;
            const slot = isCounter
              ? (dirAngle - flankSign * (1.85 + rand() * 0.55))
              : (dirAngle + flankSign * 0.18 + ((i / Math.max(1, nSpots - 2)) - 0.5) * 1.95 + (rand() - 0.5) * 0.32);
            const rSpot = (i === 0 ? (2.8 + rand() * 0.9) : (1.35 + rand() * 1.65)) * s * strSize * (isInk ? 1.0 : 0.80);
            const minDist = clearR + rSpot + 3.8 * s;
            const dist = minDist + (isCounter ? (4 + rand() * 9) : (3 + rand() * 19)) * s * strReach;
            const px = ox0 + Math.cos(slot) * dist;
            const py = oy0 + Math.sin(slot) * dist;
            const rot = slot + (rand() - 0.5) * 0.5;
            const a1 = 0.06 + rand() * 0.06;
            const p1 = rand() * 6.283185307;
            const a2 = 0.05 + rand() * 0.06;
            const p2 = rand() * 6.283185307;
            const a3 = 0.03 + rand() * 0.05;
            const p3 = rand() * 6.283185307;

            drawLiquidGlob(
              px, py, rot, rSpot, 0, 1, 0,
              a1, p1, a2, p2, a3, p3, 0.08, 0,
              envAlpha, envAlpha * wetFade,
              rSpot >= 2.2 * s ? 8 : 6,
              bodyOp
            );
          }
        }
        ctx.restore();
        return;
      }

      const sheetDur = isInk ? 0.40 : 0.28;
      const primCenter = dirAngle + flankSign * (0.14 + rand() * 0.24);
      const primSpan = (isInk ? 1.88 : 1.56) + rand() * 0.44;
      const primOuter = (isInk ? 21.5 : 17.5) * s * strReach;
      const primInner = (isInk ? 14.5 : 13.5) * s * strReach;
      const pf1 = 3.1 + rand() * 1.5;
      const pph1 = rand() * 6.283185307;
      const pf2 = 5.6 + rand() * 2.1;
      const pph2 = rand() * 6.283185307;
      const pph3 = rand() * 6.283185307;
      const pBias = (rand() - 0.5) * 0.35;

      const hasSec = strength >= 2;
      const secCenter = dirAngle - flankSign * (1.82 + rand() * 0.62);
      const secSpan = 0.74 + rand() * 0.36;
      const secOuter = primOuter * 0.58;
      const secInner = primInner * 0.56;
      const sf1 = 2.4 + rand() * 1.2;
      const sph1 = rand() * 6.283185307;
      const sf2 = 4.2 + rand() * 1.6;
      const sph2 = rand() * 6.283185307;
      const sph3 = rand() * 6.283185307;
      const sBias = (rand() - 0.5) * 0.3;

      drawPressureSheet(
        primCenter, primSpan, 9, primOuter, primInner, sheetDur,
        pf1, pph1, pf2, pph2, pph3, pBias,
        isInk ? 0.29 : 0.17,
        isInk ? 0.14 : 0.08,
        1.0
      );

      if (hasSec) {
        drawPressureSheet(
          secCenter, secSpan, 5, secOuter, secInner, sheetDur * 0.86,
          sf1, sph1, sf2, sph2, sph3, sBias,
          isInk ? 0.24 : 0.14,
          isInk ? 0.10 : 0.06,
          0.84
        );
      }

      let nHeavy = strength === 1 ? 3 : (strength === 2 ? 5 : 6);
      let nSat = strength === 1 ? 4 : (strength === 2 ? 7 : 9);
      let nFast = strength === 1 ? 2 : (strength === 2 ? 4 : 5);
      if (!isInk && strength >= 2) {
        nHeavy -= 1;
        nSat -= 1;
        nFast += 1;
      }
      if (isNarrow) {
        if (nHeavy > 3) nHeavy -= 1;
        if (nSat > 3) nSat -= (strength === 3 ? 2 : 1);
        if (nFast > 2) nFast -= 1;
      }

      const satBodyOp = isInk ? 0.90 : 0.76;
      const cometReachMul = isInk ? 1.0 : 1.07;

      for (let j = 0; j < nSat; j++) {
        const isCounter = hasSec && j >= Math.ceil(nSat * 0.76);
        const uSlot = (j + 0.5) / nSat;
        const ang = isCounter
          ? (secCenter + (rand() - 0.5) * (secSpan * 1.15))
          : (primCenter + (uSlot - 0.5) * (primSpan * 1.18) + (rand() - 0.5) * 0.38);
        const rBase = (1.2 + rand() * 1.55) * s * strSize * (isInk ? 1.0 : 0.78);
        const minDist = clearR + rBase + 5.0 * s;
        const travel = (isCounter ? (8 + rand() * 15) : (12 + rand() * 34)) * s * strReach * cometReachMul;
        const landTime = 0.09 + rand() * 0.16;
        const dwellTime = (isInk ? 0.70 : 0.68) + rand() * (isInk ? 0.56 : 0.44);
        const fadeTime = 0.24 + rand() * 0.16;
        const grav = (1.2 + rand() * 3.8) * s;
        const sqSpread = 0.14 + rand() * 0.12;
        const a1 = 0.05 + rand() * 0.07;
        const p1 = rand() * 6.283185307;
        const a2 = 0.05 + rand() * 0.07;
        const p2 = rand() * 6.283185307;
        const a3 = 0.03 + rand() * 0.05;
        const p3 = rand() * 6.283185307;
        const toeAmp = 0.07 + rand() * 0.08;
        const tailBend = (rand() - 0.5) * 0.32 * rBase;

        const totalDur = landTime + dwellTime + fadeTime;
        if (age > totalDur) continue;

        const p = clamp(age / landTime, 0, 1);
        const oneMinusP = Math.max(0, 1 - p);
        const dragU = 1 - Math.pow(oneMinusP, 2.35);
        const duDp = 2.35 * Math.pow(oneMinusP, 1.35);
        const ca = Math.cos(ang);
        const sa = Math.sin(ang);
        const rStart = minDist * 0.72;
        const stepTravel = Math.max(2 * s, minDist - rStart + travel);
        const dxBase = ca * stepTravel;
        const dyBase = sa * stepTravel;

        const tLand = Math.max(0, age - landTime);
        const sqEase = ss(tLand / 0.062);
        const wobble = tLand > 0
          ? Math.exp(-tLand * 19) * Math.sin(tLand * 38) * 0.12 * (isInk ? 1 : 0.6)
          : 0;
        const airSpeed = p < 1
          ? (0.28 + 0.72 * Math.pow(oneMinusP, 1.2))
          : 0.28 * (1 - sqEase);

        const creep = isInk && tLand > 0 ? 0.35 * s * (1 - Math.exp(-tLand * 2.4)) : 0;
        const gx = ox0 + ca * rStart + dxBase * dragU;
        const gy = oy0 + sa * rStart + dyBase * dragU + grav * p * p + creep;
        const velBlend = Math.max(0.28, duDp);
        const velAngle = Math.atan2(dyBase * velBlend + grav * p * 1.1, dxBase * velBlend);

        const tFade = Math.max(0, age - (landTime + dwellTime));
        const fadeEase = ss(tFade / fadeTime);
        const entryEase = ss(age / 0.022);
        const alpha = entryEase * (1 - fadeEase) * (1 - 0.22 * fadeEase) * strAlpha;
        const wetAlpha = alpha * (1 - ss(tFade / (fadeTime * 0.72)));
        const growEase = 0.68 + 0.32 * ss(p / 0.34);
        const rEff = rBase * growEase * (1 + sqSpread * sqEase) * (1 - 0.20 * fadeEase);

        drawLiquidGlob(
          gx, gy, velAngle, rEff, airSpeed, sqEase, wobble,
          a1, p1, a2, p2, a3, p3, toeAmp, tailBend,
          alpha, wetAlpha, 6, satBodyOp
        );
      }

      const fastBodyOp = isInk ? 0.86 : 0.78;
      for (let k = 0; k < nFast; k++) {
        const isWake = !isInk && k === nFast - 1;
        const ang = isWake
          ? (dirAngle + Math.PI + (rand() - 0.5) * 0.68)
          : (primCenter + (rand() - 0.5) * (primSpan * 1.08));
        const rBase = (1.05 + rand() * 1.15) * s * strSize * (isInk ? 0.96 : 0.92);
        const travel = (20 + rand() * 34) * s * strReach * (isInk ? 1.0 : 1.14);
        const life = (isInk ? 0.36 : 0.42) + rand() * (isInk ? 0.34 : 0.36);
        const grav = (1.8 + rand() * 4.2) * s;
        const p1 = rand() * 6.283185307;
        const p2 = rand() * 6.283185307;
        const p3 = rand() * 6.283185307;
        const tailBend = (rand() - 0.5) * 0.45 * rBase;

        if (age > life) continue;

        const p = clamp(age / life, 0, 1);
        const dragU = 1 - Math.exp(-p * 3.1);
        const spd = Math.exp(-p * 2.2);
        const ca = Math.cos(ang);
        const sa = Math.sin(ang);
        const rStart = clearR + 2.8 * s;
        const dxBase = ca * travel;
        const dyBase = sa * travel;
        const gx = ox0 + ca * rStart + dxBase * dragU;
        const gy = oy0 + sa * rStart + dyBase * dragU + grav * p * p;
        const velBlend = Math.max(0.24, 3.1 * Math.exp(-p * 3.1));
        const velAngle = Math.atan2(dyBase * velBlend + grav * p * 1.3, dxBase * velBlend);

        const fadeIn = ss(age / 0.02);
        const fadeOut = 1 - ss((p - 0.36) / 0.64);
        const alpha = fadeIn * fadeOut * strAlpha;
        const rEff = rBase * (0.76 + 0.24 * ss(p / 0.22)) * (1 - 0.38 * ss((p - 0.42) / 0.58));
        const airSpeed = clamp(spd * (isInk ? 0.92 : 1.15), 0.12, 1.18);

        drawLiquidGlob(
          gx, gy, velAngle, rEff, airSpeed, 0, 0,
          0.04, p1, 0.04, p2, 0.02, p3, 0, tailBend,
          alpha, alpha * 0.9, 6, fastBodyOp
        );
      }

      const heavyBodyOp = isInk ? 0.95 : 0.82;
      const nForward = nHeavy >= 4 && hasSec ? nHeavy - 1 : nHeavy;
      const nLigaments = Math.min(isInk ? 3 : 2, nForward);

      for (let i = 0; i < nHeavy; i++) {
        const isHero = i === 0;
        const isCounter = i >= nForward;
        let ang;
        if (isCounter) {
          ang = secCenter + (rand() - 0.5) * (secSpan * 0.72);
        } else if (isHero) {
          ang = primCenter + (rand() - 0.5) * (primSpan * 0.30);
        } else {
          const fIdx = i - 1;
          const fCnt = Math.max(1, nForward - 1);
          const frac = (fIdx + 0.5) / fCnt - 0.5;
          ang = primCenter + frac * (primSpan * 0.96) + (rand() - 0.5) * 0.28;
        }

        const rMult = isHero ? 1.20 : (isCounter ? 0.76 : (0.82 + rand() * 0.28));
        const rBase = (2.85 + rand() * 1.45) * rMult * s * strSize * (isInk ? 1.0 : 0.72);
        const minDist = clearR + rBase + 4.4 * s;
        const travel = (
          isHero
            ? (18 + rand() * 14)
            : (isCounter ? (7 + rand() * 10) : (10 + rand() * 20))
        ) * s * strReach * cometReachMul;
        const landTime = (isHero ? 0.16 : 0.11) + rand() * 0.11;
        const dwellTime = (
          isHero
            ? (isInk ? 1.10 : 0.96)
            : (isInk ? 0.74 : 0.70)
        ) + rand() * (isHero ? (isInk ? 0.28 : 0.22) : (isInk ? 0.44 : 0.34));
        const fadeTime = (isHero ? 0.36 : 0.28) + rand() * 0.12;
        const grav = (1.6 + rand() * 4.4) * s * (isCounter ? 0.65 : 1.0);
        const sqSpread = (isInk ? 0.18 : 0.12) + rand() * (isInk ? 0.12 : 0.08);
        const a1 = 0.07 + rand() * 0.07;
        const p1 = rand() * 6.283185307;
        const a2 = 0.06 + rand() * 0.07;
        const p2 = rand() * 6.283185307;
        const a3 = 0.05 + rand() * 0.06;
        const p3 = rand() * 6.283185307;
        const toeAmp = 0.10 + rand() * 0.12;
        const tailBend = (rand() - 0.5) * 0.36 * rBase;
        const ligBendSign = rand() < 0.5 ? -1 : 1;

        const totalDur = landTime + dwellTime + fadeTime;
        if (age > totalDur) continue;

        const p = clamp(age / landTime, 0, 1);
        const oneMinusP = Math.max(0, 1 - p);
        const dragU = 1 - Math.pow(oneMinusP, 2.35);
        const duDp = 2.35 * Math.pow(oneMinusP, 1.35);
        const ca = Math.cos(ang);
        const sa = Math.sin(ang);
        const rStart = clearR + 2.4 * s;
        const stepTravel = Math.max(minDist - rStart, travel);
        const dxBase = ca * stepTravel;
        const dyBase = sa * stepTravel;

        const tLand = Math.max(0, age - landTime);
        const sqEase = ss(tLand / 0.070);
        const wobble = tLand > 0
          ? Math.exp(-tLand * 16.5) * Math.sin(tLand * 35) * 0.15 * (isInk ? 1 : 0.62)
          : 0;
        const airSpeed = p < 1
          ? (0.30 + 0.70 * Math.pow(oneMinusP, 1.18))
          : 0.30 * (1 - sqEase);

        const creep = isInk && tLand > 0
          ? (0.4 + rBase * 0.15) * (1 - Math.exp(-tLand * 2.1))
          : 0;
        const gx = ox0 + ca * rStart + dxBase * dragU;
        const gy = oy0 + sa * rStart + dyBase * dragU + grav * p * p + creep;
        const velBlend = Math.max(0.28, duDp);
        const velAngle = Math.atan2(dyBase * velBlend + grav * p * 1.1, dxBase * velBlend);

        const tFade = Math.max(0, age - (landTime + dwellTime));
        const fadeEase = ss(tFade / fadeTime);
        const entryEase = ss(age / 0.018);
        const alpha = entryEase * (1 - fadeEase) * (1 - 0.25 * fadeEase) * strAlpha;
        const wetAlpha = alpha * (1 - ss(tFade / (fadeTime * 0.68)));
        const growEase = 0.64 + 0.36 * ss(p / 0.30);
        const rEff = rBase * growEase * (1 + sqSpread * sqEase) * (1 - 0.22 * fadeEase);

        if (i < nLigaments && age > 0.012) {
          const ligEnd = landTime * (isInk ? 0.74 : 0.54);
          if (age < ligEnd) {
            const sp = clamp((age - 0.012) / (ligEnd - 0.012), 0, 1);
            const sheetExp = 1 - Math.exp(-age * (isInk ? 15.5 : 19.5));
            const rAnchor = clearR + (isInk ? 3.5 : 2.6) * s + primOuter * 0.58 * sheetExp;
            const ax = ox0 + ca * rAnchor;
            const ay = oy0 + sa * rAnchor;
            const bx = gx - Math.cos(velAngle) * rEff * 0.42;
            const by = gy - Math.sin(velAngle) * rEff * 0.42;
            drawLigament(ax, ay, bx, by, rEff, sp, ligBendSign);
          }
        }

        drawLiquidGlob(
          gx, gy, velAngle, rEff, airSpeed, sqEase, wobble,
          a1, p1, a2, p2, a3, p3, toeAmp, tailBend,
          alpha, wetAlpha, 10, heavyBodyOp
        );
      }

      ctx.restore();
    };
  };
})(window);
