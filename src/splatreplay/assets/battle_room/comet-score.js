/* ==========================================================================
   对战分析 · 真格计数时间轴与星轨负空间口袋引擎 (comet-score.js)
   --------------------------------------------------------------------------
   - 仅在真格模式（zones / tower / rainmaker / clams）激活；涂地与未知模式静默隐藏
   - 优先使用仍有效的原始读数；被前后实测夹住的空档逐队取中值
   - 短暂漏读由前后 HUD 证据补足，区域罚分只在连续扣分阶段按时间递减
   - 基于世界锚定轨迹几何与实测字形墨迹（ink bbox）双维自适应填满空隙，连续平移不抖动不闪烁
   - 纯数字无缝嵌图：无底框、无描边、无队名标签；左侧复用本人轨迹色，右侧中性；罚分紧贴对应侧
   - 距离当前时刻最近的两个可见口袋在屏幕上中点平滑交接实时读数；入场、离场与读数变更柔和平滑淡变
   ========================================================================== */
(function (global) {
  'use strict';

  var FONT_DISPLAY = '"DIN Alternate", "Helvetica Neue", "Segoe UI", "PingFang SC", Arial, sans-serif';
  var DISPLAY_WEIGHT = 800;
  var PENALTY_WEIGHT = 700;
  var SEP_WEIGHT = 600;
  const MAX_BRIDGE_SECONDS = 4.1; // The movie sampler reads once per second; leave longer blind spots empty.

  var MODE_CONFIG = {
    zones: { id: 'zones', label: '区域', fullLabel: '真格区域', usesPenalty: true },
    tower: { id: 'tower', label: '塔楼', fullLabel: '真格塔楼', usesPenalty: false },
    rainmaker: { id: 'rainmaker', label: '鱼虎', fullLabel: '真格鱼虎', usesPenalty: false },
    clams: { id: 'clams', label: '蛤蜊', fullLabel: '真格蛤蜊', usesPenalty: true }
  };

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

  function normalizeMode(raw) {
    if (typeof raw !== 'string') return null;
    var s = raw.trim().toLowerCase().replace(/[\s-]+/g, '_');
    if (!s) return null;
    if (s === 'zones' || s === 'splat_zones' || s === 'splatzones' || s === 'area' || s === '区域' || s === '真格区域') {
      return MODE_CONFIG.zones;
    }
    if (s === 'tower' || s === 'tower_control' || s === 'towercontrol' || s === 'yagura' || s === '塔楼' || s === '真格塔楼') {
      return MODE_CONFIG.tower;
    }
    if (s === 'rainmaker' || s === 'hoko' || s === '鱼虎' || s === '真格鱼虎' || s === '真格鱼虎对战') {
      return MODE_CONFIG.rainmaker;
    }
    if (s === 'clams' || s === 'clam_blitz' || s === 'clamblitz' || s === 'asari' || s === '蛤蜊' || s === '真格蛤蜊') {
      return MODE_CONFIG.clams;
    }
    return null;
  }

  function parseOptionalNumber(val) {
    if (val === null || val === undefined || val === '') return null;
    if (typeof val === 'boolean') return null;
    var n = Number(val);
    return Number.isFinite(n) ? n : null;
  }

  function parseOptionalNonNeg(val) {
    var n = parseOptionalNumber(val);
    return n !== null && n >= 0 ? n : null;
  }

  function formatNumberText(n) {
    if (n === null || !Number.isFinite(n)) return '—';
    return String(n);
  }

  function buildScorePressureIndex(timeline) {
    const rawList = timeline && Array.isArray(timeline.samples) ? timeline.samples : null;
    if (!rawList || rawList.length === 0) {
      return { segments: [], clockBeats: [] };
    }

    const parsed = [];
    let isSorted = true;
    let prevAt = -Infinity;
    for (let i = 0; i < rawList.length; i++) {
      const s = rawList[i];
      if (!s || typeof s.at !== 'number' || !Number.isFinite(s.at)) continue;
      const at = s.at;
      if (at < prevAt) isSorted = false;
      prevAt = at;
      const hasUntil = typeof s.until === 'number' && Number.isFinite(s.until) && s.until > at;
      const until = hasUntil ? s.until : at;
      const ally = typeof s.ally === 'number' && Number.isFinite(s.ally) && s.ally >= 0 && s.ally <= 100 ? s.ally : null;
      const enemy = typeof s.enemy === 'number' && Number.isFinite(s.enemy) && s.enemy >= 0 && s.enemy <= 100 ? s.enemy : null;
      const remainingSec = typeof s.remainingSec === 'number' && Number.isFinite(s.remainingSec) && s.remainingSec >= 0 ? s.remainingSec : null;
      const overtime = s.overtime === true;
      parsed.push({
        at: at,
        until: until,
        hasUntil: hasUntil,
        ally: ally,
        enemy: enemy,
        hasScore: ally !== null && enemy !== null,
        remainingSec: remainingSec,
        overtime: overtime,
        hasClock: remainingSec !== null || overtime
      });
    }

    if (parsed.length === 0) {
      return { segments: [], clockBeats: [] };
    }
    if (!isSorted) {
      parsed.sort(function (a, b) { return a.at - b.at; });
    }

    const samples = [];
    for (let i = 0; i < parsed.length; i++) {
      const cur = parsed[i];
      if (samples.length > 0 && samples[samples.length - 1].at === cur.at) {
        const prev = samples[samples.length - 1];
        if (cur.hasScore || !prev.hasScore) {
          if (!cur.hasClock && prev.hasClock) {
            cur.remainingSec = prev.remainingSec;
            cur.overtime = prev.overtime;
            cur.hasClock = true;
          }
          if (prev.hasUntil && (!cur.hasUntil || prev.until > cur.until)) {
            cur.until = prev.until;
            cur.hasUntil = true;
          }
          samples[samples.length - 1] = cur;
        }
      } else {
        samples.push(cur);
      }
    }

    for (let i = 0; i < samples.length - 1; i++) {
      if (samples[i].hasUntil && samples[i].until > samples[i + 1].at) {
        samples[i].until = samples[i + 1].at;
        samples[i].hasUntil = samples[i].until > samples[i].at;
      }
    }

    const GAP_SEC = 2.0;
    const dts = [];
    let unchangedPairs = 0;
    let validPairs = 0;
    for (let i = 0; i < samples.length - 1; i++) {
      const a = samples[i];
      const b = samples[i + 1];
      const dt = b.at - a.at;
      if (dt > 0) dts.push(dt);
      if (a.hasScore && b.hasScore) {
        validPairs++;
        if (a.ally === b.ally && a.enemy === b.enemy) unchangedPairs++;
      }
    }

    let pointGapThreshold = Infinity;
    if (dts.length >= 4 && validPairs >= 4 && unchangedPairs / validPairs >= 0.25) {
      dts.sort(function (a, b) { return a - b; });
      const medianDt = dts[Math.floor(dts.length * 0.5)];
      if (medianDt <= 2.5) {
        pointGapThreshold = Math.max(4.5, medianDt * 4.5);
      }
    }

    const rawSegments = [];
    let curSeg = null;
    let lastValidIdx = -1;
    for (let i = 0; i < samples.length; i++) {
      const s = samples[i];
      if (!s.hasScore) continue;
      let isGap = false;
      if (lastValidIdx >= 0) {
        const prev = samples[lastValidIdx];
        if (i === lastValidIdx + 1) {
          isGap = prev.hasUntil
            ? (s.at - prev.until > GAP_SEC)
            : (s.at - prev.at > pointGapThreshold);
        } else {
          const missingStart = prev.hasUntil ? prev.until : samples[lastValidIdx + 1].at;
          let maxSubGap = s.at - missingStart;
          for (let j = lastValidIdx; j < i; j++) {
            const a = samples[j];
            const b = samples[j + 1];
            if (a.hasUntil) {
              const sub = b.at - a.until;
              if (sub > maxSubGap) maxSubGap = sub;
            }
          }
          isGap = maxSubGap > GAP_SEC;
        }
      }
      if (!curSeg || isGap) {
        if (curSeg) rawSegments.push(curSeg);
        curSeg = { firstRawIdx: i, lastRawIdx: i, valid: [s] };
      } else {
        curSeg.lastRawIdx = i;
        curSeg.valid.push(s);
      }
      lastValidIdx = i;
    }
    if (curSeg) rawSegments.push(curSeg);

    const segments = [];
    const clockBeats = [];
    const subOffsets = [2, 5, 10, 16, 22, 30];
    const marks = [0, 5, 10, 20, 30, 45, 60, 120, 180, 240, 300];

    for (let segIdx = 0; segIdx < rawSegments.length; segIdx++) {
      const rawSeg = rawSegments[segIdx];
      const valid = rawSeg.valid;
      const m = valid.length;
      const segStart = valid[0].at;
      const segEnd = valid[m - 1].until;

      const clockRuns = [];
      let runStart = null;
      let runEnd = null;
      let runLastHasUntil = false;
      for (let j = rawSeg.firstRawIdx; j <= rawSeg.lastRawIdx; j++) {
        const s = samples[j];
        if (s.hasScore && s.hasClock) {
          const endT = s.until;
          if (runStart === null) {
            runStart = s.at;
            runEnd = endT;
            runLastHasUntil = s.hasUntil;
          } else {
            const gapC = s.at - runEnd;
            const canBridge = runLastHasUntil ? (gapC <= 1.2) : (gapC <= pointGapThreshold);
            if (canBridge) {
              if (endT > runEnd) runEnd = endT;
              runLastHasUntil = s.hasUntil;
            } else {
              clockRuns.push({ start: runStart, end: runEnd });
              runStart = s.at;
              runEnd = endT;
              runLastHasUntil = s.hasUntil;
            }
          }
        } else if (runStart !== null) {
          clockRuns.push({ start: runStart, end: runEnd });
          runStart = null;
          runEnd = null;
          runLastHasUntil = false;
        }
      }
      if (runStart !== null) {
        clockRuns.push({ start: runStart, end: runEnd });
      }

      const cleanAlly = new Float64Array(m);
      const cleanEnemy = new Float64Array(m);
      for (let i = 0; i < m; i++) {
        cleanAlly[i] = valid[i].ally;
        cleanEnemy[i] = valid[i].enemy;
      }
      for (let i = 1; i < m - 1; i++) {
        const dur = valid[i].until - valid[i].at;
        const span = valid[i + 1].at - valid[i - 1].at;
        if (dur <= 0.8 && span <= 1.8) {
          if (Math.abs(cleanAlly[i - 1] - cleanAlly[i + 1]) <= 2 &&
              Math.abs(cleanAlly[i] - cleanAlly[i - 1]) >= 5 &&
              Math.abs(cleanAlly[i] - cleanAlly[i + 1]) >= 5) {
            cleanAlly[i] = Math.min(cleanAlly[i - 1], cleanAlly[i + 1]);
          }
          if (Math.abs(cleanEnemy[i - 1] - cleanEnemy[i + 1]) <= 2 &&
              Math.abs(cleanEnemy[i] - cleanEnemy[i - 1]) >= 5 &&
              Math.abs(cleanEnemy[i] - cleanEnemy[i + 1]) >= 5) {
            cleanEnemy[i] = Math.min(cleanEnemy[i - 1], cleanEnemy[i + 1]);
          }
        }
      }

      function isLeadConfirmed(idx, targetLeader) {
        const a0 = cleanAlly[idx];
        const e0 = cleanEnemy[idx];
        const margin0 = Math.abs(e0 - a0);
        const t0 = valid[idx].at;
        for (let j = idx; j < m; j++) {
          const aj = cleanAlly[j];
          const ej = cleanEnemy[j];
          const ld = ej > aj ? 1 : (ej < aj ? -1 : 0);
          if (ld !== targetLeader) {
            const dt = valid[j].at - t0;
            const revertedUp = (targetLeader === 1 && aj > a0) || (targetLeader === -1 && ej > e0);
            if (revertedUp && dt < 0.6) return false;
            return margin0 >= 2 || dt >= 0.35;
          }
          if (valid[j].until - t0 >= 0.4 || (j > idx && valid[j].at - t0 >= 0.35)) {
            return true;
          }
        }
        return true;
      }

      const events = [];
      let bestAlly = cleanAlly[0];
      let bestEnemy = cleanEnemy[0];
      let committedLeader = 0;
      {
        const diff0 = cleanEnemy[0] - cleanAlly[0];
        const raw0 = diff0 > 0 ? 1 : (diff0 < 0 ? -1 : 0);
        if (raw0 !== 0 && isLeadConfirmed(0, raw0)) {
          committedLeader = raw0;
        }
      }

      let prevBurstSide = 0;
      let prevBurstEnd = -Infinity;
      let prevBurstPts = 0;
      let curBurstSide = 0;
      let curBurstEnd = -Infinity;
      let curBurstPts = 0;
      let curBurstAltCredited = 0;

      for (let i = 1; i < m; i++) {
        const t = valid[i].at;
        const a = cleanAlly[i];
        const e = cleanEnemy[i];
        if (a >= 95 && e >= 95 && (bestAlly < 50 || bestEnemy < 50)) {
          bestAlly = a;
          bestEnemy = e;
          committedLeader = 0;
          prevBurstSide = 0;
          prevBurstEnd = -Infinity;
          prevBurstPts = 0;
          curBurstSide = 0;
          curBurstEnd = -Infinity;
          curBurstPts = 0;
          curBurstAltCredited = 0;
          const dReset = e - a;
          const rReset = dReset > 0 ? 1 : (dReset < 0 ? -1 : 0);
          if (rReset !== 0 && isLeadConfirmed(i, rReset)) committedLeader = rReset;
          continue;
        }

        const dAlly = bestAlly > a ? bestAlly - a : 0;
        const dEnemy = bestEnemy > e ? bestEnemy - e : 0;
        if (a < bestAlly) bestAlly = a;
        if (e < bestEnemy) bestEnemy = e;

        let revW = 0;
        const diff = e - a;
        const rawLead = diff > 0 ? 1 : (diff < 0 ? -1 : 0);
        if (rawLead !== 0 && rawLead !== committedLeader) {
          const causedByProgress = (rawLead === 1 && (dAlly > 0 || a < cleanEnemy[i - 1])) ||
                                   (rawLead === -1 && (dEnemy > 0 || e < cleanAlly[i - 1]));
          if (causedByProgress && isLeadConfirmed(i, rawLead)) {
            if (committedLeader !== 0) {
              const depthNow = clamp(1 - Math.min(a, e) / 100, 0, 1);
              revW = 0.35 + 0.65 * smoothstep(clamp((depthNow - 0.10) / 0.70, 0, 1));
            }
            committedLeader = rawLead;
          }
        }

        let altW = 0;
        if (dAlly > 0 && dEnemy > 0) {
          const bothMin = dAlly < dEnemy ? dAlly : dEnemy;
          altW = smoothstep(clamp((bothMin - 1.5) / 5.5, 0, 1));
          const domSide = dAlly >= dEnemy ? 1 : -1;
          prevBurstSide = -domSide;
          prevBurstEnd = t;
          prevBurstPts = bothMin;
          curBurstSide = domSide;
          curBurstEnd = t;
          curBurstPts = dAlly >= dEnemy ? dAlly : dEnemy;
          curBurstAltCredited = altW;
        } else if (dAlly > 0 || dEnemy > 0) {
          const side = dAlly > 0 ? 1 : -1;
          const pts = dAlly > 0 ? dAlly : dEnemy;
          if (side === curBurstSide && t - curBurstEnd <= 10.0) {
            curBurstPts += pts;
            curBurstEnd = t;
          } else {
            if (curBurstSide !== 0 && curBurstSide !== side) {
              prevBurstSide = curBurstSide;
              prevBurstEnd = curBurstEnd;
              prevBurstPts = curBurstPts;
            }
            curBurstSide = side;
            curBurstEnd = t;
            curBurstPts = pts;
            curBurstAltCredited = 0;
          }
          if (prevBurstSide === -curBurstSide && t - prevBurstEnd <= 20.0) {
            const pairMin = prevBurstPts < curBurstPts ? prevBurstPts : curBurstPts;
            const targetCredit = smoothstep(clamp((pairMin - 1.5) / 5.5, 0, 1));
            if (targetCredit > curBurstAltCredited) {
              altW = targetCredit - curBurstAltCredited;
              curBurstAltCredited = targetCredit;
            }
          }
        }

        if (dAlly > 0 || dEnemy > 0 || revW > 0 || altW > 0) {
          events.push({ t: t, dAlly: dAlly, dEnemy: dEnemy, revW: revW, altW: altW });
        }
      }

      const E = events.length;
      const prefAlly = new Float64Array(E + 1);
      const prefEnemy = new Float64Array(E + 1);
      const prefRev = new Float64Array(E + 1);
      const prefAlt = new Float64Array(E + 1);
      for (let i = 0; i < E; i++) {
        prefAlly[i + 1] = prefAlly[i] + events[i].dAlly;
        prefEnemy[i + 1] = prefEnemy[i] + events[i].dEnemy;
        prefRev[i + 1] = prefRev[i] + events[i].revW;
        prefAlt[i + 1] = prefAlt[i] + events[i].altW;
      }

      const knots = [];
      for (let i = 0; i < m; i++) {
        const a = valid[i].at;
        if (knots.length === 0 || a > knots[knots.length - 1] + 1e-6) {
          knots.push(a);
        }
        const b = i + 1 < m ? valid[i + 1].at : segEnd;
        const span = b - a;
        if (span > 2.5) {
          const mid = a + span * 0.5;
          for (let k = 0; k < subOffsets.length; k++) {
            const tAdd = a + subOffsets[k];
            if (tAdd < mid - 0.5) {
              knots.push(tAdd);
            }
          }
          for (let k = subOffsets.length - 1; k >= 0; k--) {
            const tAdd = b - subOffsets[k];
            if (tAdd > knots[knots.length - 1] + 0.5 && tAdd < b - 0.5) {
              knots.push(tAdd);
            }
          }
        }
      }
      if (segEnd > knots[knots.length - 1] + 1e-6) {
        knots.push(segEnd);
      }

      function evalWindow(l, r) {
        const sa = prefAlly[r] - prefAlly[l];
        const se = prefEnemy[r] - prefEnemy[l];
        const sr = prefRev[r] - prefRev[l];
        const salt = prefAlt[r] - prefAlt[l];
        const tot = sa + se;
        const minS = sa < se ? sa : se;
        const soloVol = smoothstep(clamp((tot - 2) / 36, 0, 1));
        const bal = tot > 0 ? (2 * minS) / tot : 0;
        const bothMag = smoothstep(clamp((minS - 2) / 10, 0, 1));
        const twoSided = bothMag * (0.45 + 0.55 * bal);
        const altScore = smoothstep(clamp(salt / 2.2, 0, 1));
        const revScore = smoothstep(clamp(sr / 1.4, 0, 1));
        const contested = clamp(0.45 * twoSided + 0.35 * altScore + 0.45 * revScore, 0, 1);
        return { soloVol: soloVol, contested: contested, revScore: revScore };
      }

      const K = knots.length;
      const times = new Float64Array(K);
      const rawDensity = new Float64Array(K);
      const rawScale = new Float64Array(K);
      const knotSampleIdx = new Int32Array(K);

      let sPtr = 0;
      let lMid = 0, rMid = 0;
      let lPast = 0, rPast = 0;
      let lCore = 0, rCore = 0;

      for (let k = 0; k < K; k++) {
        const t = knots[k];
        times[k] = t;
        while (sPtr + 1 < m && valid[sPtr + 1].at <= t) sPtr++;
        knotSampleIdx[k] = sPtr;

        while (lMid < E && events[lMid].t < t - 12.0) lMid++;
        while (rMid < E && events[rMid].t <= t + 8.0) rMid++;
        while (lPast < E && events[lPast].t < t - 20.0) lPast++;
        while (rPast < E && events[rPast].t <= t) rPast++;
        while (lCore < E && events[lCore].t < t - 6.0) lCore++;
        while (rCore < E && events[rCore].t <= t + 4.0) rCore++;

        const wMid = evalWindow(lMid, rMid);
        const wPast = evalWindow(lPast, rPast);
        const wCore = evalWindow(lCore, rCore);

        const w20Solo = Math.max(wMid.soloVol, 0.92 * wPast.soloVol);
        const w20Cont = Math.max(wMid.contested, 0.92 * wPast.contested);
        const w20Rev = Math.max(wMid.revScore, 0.92 * wPast.revScore);

        const soloVol = 0.72 * w20Solo + 0.28 * wCore.soloVol;
        const contested = 0.74 * w20Cont + 0.26 * wCore.contested;
        const revScore = 0.74 * w20Rev + 0.26 * wCore.revScore;

        const ally = cleanAlly[sPtr];
        const enemy = cleanEnemy[sPtr];
        const bestCount = ally < enemy ? ally : enemy;
        const depth = clamp(1 - bestCount / 100, 0, 1);
        const margin = Math.abs(ally - enemy);
        const closeness = smoothstep(clamp(1 - margin / 26, 0, 1)) * smoothstep(clamp(depth / 0.18, 0, 1));
        const koThreat = smoothstep(clamp((22 - bestCount) / 18, 0, 1));

        const curS = valid[sPtr];
        let clockPressure = 0;
        if (curS.overtime) {
          clockPressure = 1.0;
        } else if (curS.remainingSec !== null) {
          const endRamp = smoothstep(clamp((65 - curS.remainingSec) / 55, 0, 1));
          const finalRope = smoothstep(clamp((25 - curS.remainingSec) / 20, 0, 1));
          clockPressure = 0.55 * endRamp + 0.45 * finalRope;
        }

        const soloTerm = soloVol * (1 - 0.65 * contested);
        const activity = clamp(0.35 * soloVol + 0.85 * contested, 0, 1);
        const liveStakes = clamp(
          0.50 * closeness +
          0.55 * activity +
          (curS.overtime ? 0.55 : 0) +
          0.30 * koThreat * activity,
          0,
          1
        );
        const endBoost = clockPressure * (0.50 + 0.50 * liveStakes);

        rawDensity[k] = clamp(
          0.28 * soloTerm +
          0.58 * contested +
          0.07 * closeness * (0.25 + 0.75 * depth) +
          0.08 * koThreat * (0.25 + 0.75 * soloVol) +
          0.63 * endBoost,
          0,
          1
        );

        const climaxCore = clamp(
          0.22 * soloTerm * (0.45 + 0.55 * depth) +
          0.52 * contested * (0.55 + 0.45 * Math.max(depth, closeness)) +
          0.18 * revScore * (0.40 + 0.60 * depth) +
          0.16 * koThreat * (0.20 + 0.80 * activity) +
          0.68 * endBoost * (0.63 + 0.37 * Math.max(contested, closeness, curS.overtime ? 0.65 : 0)),
          0,
          1
        );
        rawScale[k] = clamp(
          0.35 * climaxCore + 0.65 * smoothstep(clamp((climaxCore - 0.08) / 0.86, 0, 1)),
          0,
          1
        );
      }

      const density = new Float64Array(K);
      const scale = new Float64Array(K);
      let dVal = rawDensity[0];
      let sVal = rawScale[0];
      density[0] = clamp(dVal, 0, 1);
      scale[0] = clamp(sVal, 0, 1);

      for (let k = 1; k < K; k++) {
        const dt = times[k] - times[k - 1];
        const dd = rawDensity[k] - dVal;
        const dMove = smoothstep(clamp((Math.abs(dd) - 0.015) / 0.065, 0, 1));
        const dTau = (dd >= 0 ? 1.5 : 4.8) + (1 - dMove) * 10.0;
        const dAlpha = dt > 0 ? 1 - Math.exp(-dt / dTau) : 0;
        dVal += dd * dAlpha;
        if (rawDensity[k] < 0.004 && dVal < 0.012 && dt > 0) dVal *= Math.exp(-dt / 1.5);
        density[k] = clamp(dVal, 0, 1);

        const ds = rawScale[k] - sVal;
        const sMove = smoothstep(clamp((Math.abs(ds) - 0.018) / 0.070, 0, 1));
        const sTau = (ds >= 0 ? 1.7 : 5.4) + (1 - sMove) * 11.0;
        const sAlpha = dt > 0 ? 1 - Math.exp(-dt / sTau) : 0;
        sVal += ds * sAlpha;
        if (rawScale[k] < 0.004 && sVal < 0.012 && dt > 0) sVal *= Math.exp(-dt / 1.5);
        scale[k] = clamp(sVal, 0, 1);
      }

      segments.push({
        start: segStart,
        end: segEnd,
        times: times,
        density: density,
        scale: scale
      });

      if (clockRuns.length > 0) {
        const candidates = [];
        let prevRem = null;
        let prevOT = false;
        let lastOtBeat = -Infinity;
        let lastEndBeat = -Infinity;
        let kPtr = 0;

        for (let i = 0; i < m; i++) {
          const s = valid[i];
          while (kPtr + 1 < K && times[kPtr + 1] <= s.at) kPtr++;
          if (!s.hasClock) {
            prevRem = null;
            prevOT = false;
            continue;
          }
          const dHere = density[kPtr];
          if (s.overtime) {
            if (!prevOT) {
              candidates.push({ t: s.at, priority: 4, spacing: 4.5, leadIn: 0.6, hold: 1.7 });
              lastOtBeat = s.at;
            } else if (s.at - lastOtBeat >= 8.5) {
              candidates.push({ t: s.at, priority: 2, spacing: 7.0, leadIn: 0.6, hold: 1.6 });
              lastOtBeat = s.at;
            }
            prevOT = true;
            prevRem = s.remainingSec;
          } else if (s.remainingSec !== null) {
            const rem = s.remainingSec;
            let emittedMark = false;
            for (let mi = 0; mi < marks.length; mi++) {
              const mark = marks[mi];
              const crossed = prevRem !== null && prevRem > mark && rem <= mark;
              const initHit = prevRem === null && Math.abs(rem - mark) <= 1.0;
              if (crossed || initHit) {
                if (mark === 45 && dHere < 0.35) continue;
                const priority = mark <= 30 || mark === 60 ? 3 : 1;
                const spacing = mark <= 15 ? 4.5 : (mark <= 35 ? 7.5 : 12.0);
                const leadIn = mark <= 30 ? 0.6 : 0.7;
                const hold = mark <= 30 ? 1.6 : 1.7;
                candidates.push({ t: s.at, priority: priority, spacing: spacing, leadIn: leadIn, hold: hold });
                lastEndBeat = s.at;
                emittedMark = true;
                break;
              }
            }
            if (!emittedMark && rem <= 30 && dHere >= 0.45 && (s.at - lastEndBeat) >= 10.5) {
              candidates.push({ t: s.at, priority: 2, spacing: 7.5, leadIn: 0.6, hold: 1.5 });
              lastEndBeat = s.at;
            }
            prevOT = false;
            prevRem = rem;
          }
        }

        let rPtr = 0;
        let inWave = false;
        let waveMaxS = -1;
        let waveMaxT = null;
        let waveRem = null;
        let waveOT = false;
        let waveStartT = -Infinity;

        function flushWavePeak() {
          if (waveMaxT !== null) {
            const isLate = waveOT || (waveRem !== null && waveRem <= 35);
            const isMid = !isLate && waveRem !== null && waveRem <= 65;
            candidates.push({
              t: waveMaxT,
              priority: isLate ? 2 : 1,
              spacing: isLate ? 5.5 : (isMid ? 12.0 : 24.0),
              leadIn: 0.6,
              hold: 1.6
            });
          }
          waveMaxS = -1;
          waveMaxT = null;
          waveRem = null;
          waveOT = false;
        }

        for (let k = 0; k < K; k++) {
          const t = times[k];
          while (rPtr < clockRuns.length && clockRuns[rPtr].end < t) rPtr++;
          const inClockRun = rPtr < clockRuns.length && t >= clockRuns[rPtr].start && t <= clockRuns[rPtr].end;
          const sc = scale[k];
          if (!inWave) {
            if (sc >= 0.58) {
              inWave = true;
              waveStartT = t;
              waveMaxS = -1;
              waveMaxT = null;
            }
          }
          if (inWave) {
            if (inClockRun && sc > waveMaxS) {
              const sv = valid[knotSampleIdx[k]];
              if (sv.hasClock) {
                waveMaxS = sc;
                waveMaxT = t;
                waveRem = sv.remainingSec;
                waveOT = sv.overtime;
              }
            }
            if (sc <= 0.46) {
              flushWavePeak();
              inWave = false;
            } else if (t - waveStartT >= 14.0) {
              flushWavePeak();
              waveStartT = t;
            }
          }
        }
        if (inWave) flushWavePeak();

        if (candidates.length > 0) {
          candidates.sort(function (a, b) {
            return a.t !== b.t ? a.t - b.t : b.priority - a.priority;
          });

          const accepted = [];
          for (let i = 0; i < candidates.length; i++) {
            const c = candidates[i];
            if (accepted.length === 0) {
              accepted.push(c);
            } else {
              const last = accepted[accepted.length - 1];
              const reqSpacing = c.spacing < last.spacing ? c.spacing : last.spacing;
              if (c.t - last.t >= reqSpacing) {
                accepted.push(c);
              } else if (c.priority > last.priority) {
                accepted[accepted.length - 1] = c;
              }
            }
          }

          let runIdx = 0;
          for (let i = 0; i < accepted.length; i++) {
            const c = accepted[i];
            while (runIdx < clockRuns.length && clockRuns[runIdx].end < c.t) runIdx++;
            if (runIdx >= clockRuns.length) break;
            const run = clockRuns[runIdx];
            if (c.t < run.start || c.t > run.end) continue;
            const bStart = Math.max(run.start, c.t - c.leadIn);
            const bEnd = Math.min(run.end, c.t + c.hold);
            if (bEnd >= bStart) {
              if (clockBeats.length > 0 && bStart <= clockBeats[clockBeats.length - 1].end) {
                if (bEnd > clockBeats[clockBeats.length - 1].end) {
                  clockBeats[clockBeats.length - 1].end = bEnd;
                }
              } else {
                clockBeats.push({ start: bStart, end: bEnd });
              }
            }
          }
        }
      }
    }

    return { segments: segments, clockBeats: clockBeats };
  }

  function scoreRhythmAt(index, t) {
    if (!index || !Array.isArray(index.segments) || index.segments.length === 0 ||
        typeof t !== 'number' || !Number.isFinite(t)) {
      return { density: 0, scale: 0, clock: false };
    }

    const segments = index.segments;
    let lo = 0;
    let hi = segments.length - 1;
    let seg = null;
    while (lo <= hi) {
      const mid = (lo + hi) >>> 1;
      const s = segments[mid];
      if (t < s.start) {
        hi = mid - 1;
      } else if (t > s.end) {
        lo = mid + 1;
      } else {
        seg = s;
        break;
      }
    }
    if (!seg) {
      return { density: 0, scale: 0, clock: false };
    }

    const times = seg.times;
    const dens = seg.density;
    const scl = seg.scale;
    const n = times.length;
    let d = 0;
    let sc = 0;
    if (n === 1 || t <= times[0]) {
      d = dens[0];
      sc = scl[0];
    } else if (t >= times[n - 1]) {
      d = dens[n - 1];
      sc = scl[n - 1];
    } else {
      lo = 0;
      hi = n - 1;
      while (lo + 1 < hi) {
        const mid = (lo + hi) >>> 1;
        if (times[mid] <= t) {
          lo = mid;
        } else {
          hi = mid;
        }
      }
      const span = times[hi] - times[lo];
      const frac = span > 0 ? clamp((t - times[lo]) / span, 0, 1) : 0;
      d = dens[lo] + (dens[hi] - dens[lo]) * frac;
      sc = scl[lo] + (scl[hi] - scl[lo]) * frac;
    }

    let clock = false;
    const beats = index.clockBeats;
    if (Array.isArray(beats) && beats.length > 0) {
      lo = 0;
      hi = beats.length - 1;
      while (lo <= hi) {
        const mid = (lo + hi) >>> 1;
        const b = beats[mid];
        if (t < b.start) {
          hi = mid - 1;
        } else if (t > b.end) {
          lo = mid + 1;
        } else {
          clock = true;
          break;
        }
      }
    }

    return {
      density: clamp(d, 0, 1),
      scale: clamp(sc, 0, 1),
      clock: clock
    };
  }

  function nearbyClockBeat(index, time, radius) {
    const beats = index.clockBeats;
    let lo = 0, hi = beats.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (beats[mid].end < time - radius) lo = mid + 1;
      else hi = mid;
    }
    return lo < beats.length && beats[lo].start <= time + radius;
  }

  function drawClockBeat(ctx, pocket, seconds, alpha, dark, overtime) {
    if (!ctx || !pocket) return;
    const cx = pocket.clockX;
    const cy = pocket.clockY;
    const size = pocket.clockSize;
    const maxW = pocket.clockMaxWidth;
    if (typeof cx !== 'number' || !Number.isFinite(cx) ||
        typeof cy !== 'number' || !Number.isFinite(cy) ||
        typeof size !== 'number' || !Number.isFinite(size) || size <= 0 ||
        typeof maxW !== 'number' || !Number.isFinite(maxW) || maxW <= 0) {
      return;
    }
    if (typeof alpha !== 'number' || !Number.isFinite(alpha)) return;
    const a = clamp(alpha, 0, 1);
    if (a <= 0.004) return;

    const isOT = overtime === true;
    const hasSec = typeof seconds === 'number' && Number.isFinite(seconds) && seconds >= 0;
    if (!isOT && !hasSec) return;

    const availW = maxW - 2;
    if (availW <= 2) return;

    let totalSec = 0;
    let timeStr = '';
    if (hasSec) {
      totalSec = Math.max(0, Math.round(seconds));
      const mins = Math.floor(totalSec / 60);
      const secs = totalSec % 60;
      timeStr = mins + ':' + (secs < 10 ? '0' + secs : '' + secs);
    }
    const isUrgent = isOT || (hasSec && seconds <= 10.5);
    let label = isOT ? '加时' : timeStr;

    const isDark = Boolean(dark);
    const inkMain = isDark ? '#f1f5f9' : '#0f172a';
    const inkSub = isDark ? '#cbd5e1' : '#334155';
    const inkAccent = isDark ? '#fbbf24' : '#9a3412';
    const mainAlpha = isUrgent ? 0.94 : 0.84;
    const markAlpha = isUrgent ? 0.92 : 0.72;
    const trackAlpha = isDark ? 0.24 : 0.20;

    ctx.save();
    try {
      if (typeof ctx.rect === 'function' && typeof ctx.clip === 'function') {
        ctx.beginPath();
        ctx.rect(cx - maxW * 0.5, cy - size * 0.5, maxW, size);
        ctx.clip();
      }

      const weight = isUrgent ? 700 : 600;
      const fontFamily = 'ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace';
      let fontPx = size < 6 ? size : Math.min(size, Math.max(6, size * 0.90));

      function measureLabel(txt, px) {
        ctx.font = weight + ' ' + px.toFixed(2) + 'px ' + fontFamily;
        const m = typeof ctx.measureText === 'function' ? ctx.measureText(txt) : null;
        return m && typeof m.width === 'number' && Number.isFinite(m.width) && m.width > 0
          ? m.width
          : txt.length * px * 0.62;
      }

      let textW = measureLabel(label, fontPx);
      if (isOT && label !== 'OT' && textW > availW * 0.82) {
        label = 'OT';
        textW = measureLabel(label, fontPx);
      }

      let sw = clamp(fontPx * 0.11, 0.9, 1.5);
      if (sw > size * 0.22) sw = size * 0.22;
      const r = Math.min(fontPx * 0.34, (size - sw) * 0.44);
      const markW = r > 1.5 ? (r * 2 + sw) : 0;
      const gap = markW > 0 ? Math.max(3, fontPx * 0.34) : 0;
      const showMark = markW > 0 && (markW + gap + textW <= availW);

      if (!showMark && textW > availW) {
        fontPx = Math.min(fontPx, Math.max(5, fontPx * (availW / textW)));
        textW = measureLabel(label, fontPx);
      }

      const maxTextW = Math.max(1, availW - (showMark ? markW + gap : 0));
      const drawnTextW = textW < maxTextW ? textW : maxTextW;
      const contentW = (showMark ? markW + gap : 0) + drawnTextW;
      const left = cx - contentW * 0.5;
      const baseAlpha = typeof ctx.globalAlpha === 'number' && Number.isFinite(ctx.globalAlpha) ? ctx.globalAlpha : 1;

      if (showMark) {
        const mx = left + markW * 0.5;
        const my = cy;
        const markColor = isUrgent ? inkAccent : inkSub;

        ctx.lineCap = 'round';
        ctx.lineJoin = 'round';
        ctx.lineWidth = sw;

        if (isOT) {
          ctx.globalAlpha = baseAlpha * a * markAlpha;
          ctx.strokeStyle = markColor;
          ctx.beginPath();
          ctx.arc(mx, my, r, 0, Math.PI * 2);
          ctx.stroke();

          ctx.fillStyle = markColor;
          ctx.beginPath();
          ctx.arc(mx, my, Math.max(1.0, r * 0.40), 0, Math.PI * 2);
          ctx.fill();
        } else if (hasSec && seconds <= 60) {
          ctx.globalAlpha = baseAlpha * a * trackAlpha;
          ctx.strokeStyle = inkSub;
          ctx.beginPath();
          ctx.arc(mx, my, r, 0, Math.PI * 2);
          ctx.stroke();

          const frac = clamp(seconds / 60, 0, 1);
          if (frac > 0.005) {
            const startAng = -Math.PI * 0.5;
            const endAng = startAng + Math.max(0.06, frac) * Math.PI * 2;
            ctx.globalAlpha = baseAlpha * a * markAlpha;
            ctx.strokeStyle = markColor;
            ctx.beginPath();
            ctx.arc(mx, my, r, startAng, endAng);
            ctx.stroke();
          }

          ctx.globalAlpha = baseAlpha * a * markAlpha;
          ctx.fillStyle = markColor;
          ctx.beginPath();
          ctx.arc(mx, my, Math.max(0.75, sw * 0.65), 0, Math.PI * 2);
          ctx.fill();
        } else {
          ctx.globalAlpha = baseAlpha * a * markAlpha;
          ctx.strokeStyle = markColor;
          ctx.beginPath();
          ctx.arc(mx, my, r, 0, Math.PI * 2);
          ctx.stroke();

          ctx.beginPath();
          ctx.moveTo(mx, my - r * 0.56);
          ctx.lineTo(mx, my);
          ctx.lineTo(mx + r * 0.46, my + r * 0.24);
          ctx.stroke();
        }
      }

      const textX = showMark ? (left + markW + gap) : left;
      ctx.globalAlpha = baseAlpha * a * mainAlpha;
      ctx.fillStyle = inkMain;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      ctx.fillText(label, textX, cy, maxTextW);
    } finally {
      ctx.restore();
    }
  }

  function normalizeTimeline(source) {
    var raw = source && typeof source === 'object' ? source : null;
    if (raw && (raw.scoreTimeline || raw.score_timeline || raw.meta || raw.summary) && raw.samples === undefined && raw.mode === undefined) {
      raw = raw.scoreTimeline || raw.score_timeline ||
        (raw.meta && (raw.meta.scoreTimeline || raw.meta.score_timeline)) ||
        (raw.summary && (raw.summary.scoreTimeline || raw.summary.score_timeline)) ||
        null;
    }
    if (!raw || typeof raw !== 'object') return null;

    var modeCfg = normalizeMode(raw.mode || raw.rule);
    if (!modeCfg) return null;

    var maxAgeRaw = parseOptionalNumber(raw.maxAge != null ? raw.maxAge : raw.max_age);
    var maxAge = maxAgeRaw !== null && maxAgeRaw >= 0 ? maxAgeRaw : Infinity;

    var rawSamples = Array.isArray(raw.samples) ? raw.samples : [];
    var indexed = [];
    var maxDigitsCount = 2;
    var maxDigitsPenalty = 0;
    var hasAnyPenaltySignal = false;
    var hasAnyUnknownPenalty = false;

    for (var i = 0; i < rawSamples.length; i++) {
      var item = rawSamples[i];
      if (!item || typeof item !== 'object') continue;
      var at = parseOptionalNumber(item.at);
      if (at === null || at < 0) continue;

      var ally = parseOptionalNonNeg(item.ally);
      var enemy = parseOptionalNonNeg(item.enemy);
      var allyPenRaw = item.allyPenalty !== undefined ? item.allyPenalty : item.ally_penalty;
      var enemyPenRaw = item.enemyPenalty !== undefined ? item.enemyPenalty : item.enemy_penalty;
      var allyPenalty = parseOptionalNonNeg(allyPenRaw);
      var enemyPenalty = parseOptionalNonNeg(enemyPenRaw);
      var until = parseOptionalNumber(item.until);
      if (until !== null && until < at) until = at;

      if (ally !== null) {
        var alen = String(ally).length;
        if (alen > maxDigitsCount) maxDigitsCount = alen;
      }
      if (enemy !== null) {
        var elen = String(enemy).length;
        if (elen > maxDigitsCount) maxDigitsCount = elen;
      }
      if (allyPenalty !== null && allyPenalty > 0) {
        hasAnyPenaltySignal = true;
        var aplen = String(allyPenalty).length;
        if (aplen > maxDigitsPenalty) maxDigitsPenalty = aplen;
      } else if (modeCfg.usesPenalty && ally !== null && allyPenalty === null) {
        hasAnyUnknownPenalty = true;
      }
      if (enemyPenalty !== null && enemyPenalty > 0) {
        hasAnyPenaltySignal = true;
        var eplen = String(enemyPenalty).length;
        if (eplen > maxDigitsPenalty) maxDigitsPenalty = eplen;
      } else if (modeCfg.usesPenalty && enemy !== null && enemyPenalty === null) {
        hasAnyUnknownPenalty = true;
      }

      indexed.push({
        order: i,
        at: at,
        ally: ally,
        enemy: enemy,
        allyPenalty: allyPenalty,
        enemyPenalty: enemyPenalty,
        zoneControl: ['ally', 'enemy', 'neutral'].includes(item.zoneControl) ? item.zoneControl : null,
        remainingSec: Number.isInteger(item.remainingSec) && item.remainingSec >= 0 && item.remainingSec <= 300 ? item.remainingSec : null,
        overtime: item.overtime === true,
        until: until
      });
    }

    indexed.sort(function (a, b) {
      if (a.at !== b.at) return a.at - b.at;
      return a.order - b.order;
    });

    var samples = new Array(indexed.length);
    for (var k = 0; k < indexed.length; k++) {
      var s = indexed[k];
      samples[k] = {
        at: s.at,
        ally: s.ally,
        enemy: s.enemy,
        allyPenalty: s.allyPenalty,
        enemyPenalty: s.enemyPenalty,
        zoneControl: s.zoneControl,
        remainingSec: s.remainingSec, overtime: s.overtime,
        until: s.until
      };
    }

    const timeline = {
      ranked: true,
      mode: modeCfg.id,
      modeLabel: modeCfg.label,
      modeFullLabel: modeCfg.fullLabel,
      usesPenalty: modeCfg.usesPenalty,
      maxAge: maxAge,
      samples: samples,
      countReadings: {ally: samples.filter(s => s.ally !== null), enemy: samples.filter(s => s.enemy !== null)},
      penaltySpans: modeCfg.usesPenalty ? {
        ally: penaltySpans(samples, 'ally', modeCfg.id), enemy: penaltySpans(samples, 'enemy', modeCfg.id)
      } : null,
      maxDigitsCount: Math.min(3, Math.max(2, maxDigitsCount)),
      maxDigitsPenalty: Math.min(3, maxDigitsPenalty),
      hasAnyPenaltySignal: hasAnyPenaltySignal,
      hasAnyUnknownPenalty: hasAnyUnknownPenalty
    };
    timeline.pressureIndex = buildScorePressureIndex(timeline);
    return timeline;
  }

  function resolvePenaltyState(penaltyVal, usesPenalty, sideValid, sampleValid) {
    if (!sampleValid) return 'na';
    if (penaltyVal !== null) {
      if (penaltyVal > 0) return 'positive';
      return 'zero';
    }
    if (usesPenalty && sideValid) return 'unknown';
    return 'na';
  }

  function boundaryCount(samples, index, field, step) {
    const at = samples[index].at;
    for (let j = index; j >= 0 && j < samples.length && Math.abs(samples[j].at - at) <= MAX_BRIDGE_SECONDS; j += step) {
      if (samples[j][field] !== null) return samples[j][field];
    }
    return null;
  }

  // Endpoints must agree on the scoring phase. In Zones a live debt falls by
  // about five counts in three seconds; Clam Blitz pays in discrete deposits.
  function penaltySpans(samples, side, mode) {
    const spans = [];
    const other = side === 'ally' ? 'enemy' : 'ally';
    const key = side + 'Penalty', otherKey = other + 'Penalty';
    let last = -1;
    for (let i = 0; i < samples.length; i++) {
      const end = samples[i];
      if (end[key] === null) continue;
      const first = last;
      last = i; // An explicit zero or a newly assessed penalty always breaks the old span.
      if (first < 0) continue;
      const start = samples[first], seconds = end.at - start.at;
      const drop = start[key] - end[key];
      if (!start[key] || drop < 0 || seconds <= 0 || seconds > MAX_BRIDGE_SECONDS) continue;
      const count = boundaryCount(samples, first, side, -1);
      if (count === null || count !== boundaryCount(samples, i, side, 1)) continue;
      const otherCount = drop ? boundaryCount(samples, first, other, -1) : null;
      if (drop && (mode !== 'zones' || Math.abs(drop - seconds * 5 / 3) > 1.01 ||
          otherCount === null || otherCount !== boundaryCount(samples, i, other, 1))) continue;

      let control = null, otherDebt = null, consistent = true;
      for (let j = first; j <= i; j++) {
        const row = samples[j], owner = row.zoneControl, debt = row[otherKey];
        if ((row[side] !== null && row[side] !== count) ||
            (drop && row[other] !== null && row[other] !== otherCount) ||
            (owner && ((control && control !== owner) || (drop && owner !== side))) ||
            (debt !== null && otherDebt !== null && (drop ? debt !== otherDebt : debt > otherDebt))) {
          consistent = false;
          break;
        }
        if (owner) control = owner;
        if (debt !== null) otherDebt = debt;
      }
      if (consistent) {
        const span = {start: start.at, end: end.at, from: start[key], drop: drop};
        for (let j = first; j < i; j++) spans[j] = span;
      }
    }
    return spans;
  }

  function lastSampleIndex(samples, time) {
    let lo = 0, hi = samples.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (samples[mid].at <= time + 1e-7) lo = mid + 1;
      else hi = mid;
    }
    return lo - 1;
  }

  function evaluateAt(timeline, cursorSec) {
    const index = timeline && timeline.samples ? lastSampleIndex(timeline.samples, cursorSec) : -1;
    var reading = observedAt(timeline, cursorSec, index);
    if (!reading || !Number.isFinite(cursorSec) || !timeline.countReadings) return reading;
    for (const side of ['ally', 'enemy']) {
      const span = timeline.penaltySpans && timeline.penaltySpans[side][index];
      if (span && cursorSec > span.start && cursorSec < span.end) {
        const key = side + 'Penalty';
        const elapsed = (cursorSec - span.start) / (span.end - span.start);
        const value = Math.max(1, span.from - Math.round(span.drop * elapsed));
        if (reading[key] !== value) {
          reading[key] = value;
          reading[key + 'Estimated'] = true;
          reading[key + 'State'] = 'positive';
        }
      }
      if (reading[side] !== null) continue;
      const points = timeline.countReadings[side];
      const left = lastSampleIndex(points, cursorSec);
      if (left < 0 || left + 1 >= points.length || points[left+1].at - points[left].at > MAX_BRIDGE_SECONDS) continue;
      reading[side] = Math.round((points[left][side] + points[left+1][side]) / 2);
      reading[side + 'Estimated'] = true;
      reading.hasAnyCount = true;
      reading.status = 'valid';
    }
    return reading;
  }

  // A gap in recognition can keep the last observed count on screen. Look it up
  // on the match clock so seeking backwards never carries a future reading.
  function displayAt(timeline, time) {
    const reading = evaluateAt(timeline, time);
    if (!reading || !timeline.countReadings || !Number.isFinite(time)) return reading;
    for (const side of ['ally', 'enemy']) {
      if (reading[side] !== null) continue;
      const points = timeline.countReadings[side];
      const last = lastSampleIndex(points, time);
      if (last < 0) continue;
      reading[side] = points[last][side];
      reading[side + 'Held'] = true;
      reading.status = 'valid';
      reading.hasAnyCount = true;
    }
    return reading;
  }

  function observedAt(timeline, cursorSec, found) {
    if (!timeline || !timeline.ranked) return null;
    var samples = timeline.samples;
    var usesPenalty = timeline.usesPenalty;
    var baseEmpty = {
      ranked: true,
      mode: timeline.mode,
      modeLabel: timeline.modeLabel,
      modeFullLabel: timeline.modeFullLabel,
      usesPenalty: usesPenalty,
      status: 'empty',
      at: null,
      ally: null,
      enemy: null,
      allyPenalty: null,
      enemyPenalty: null,
      allyPenaltyState: 'na',
      enemyPenaltyState: 'na',
      hasAnyCount: false
    };

    if (!samples || samples.length === 0 || !Number.isFinite(cursorSec)) {
      return baseEmpty;
    }

    if (found < 0) return baseEmpty;

    var s = samples[found];
    var maxAgeLimit = Number.isFinite(timeline.maxAge) ? s.at + timeline.maxAge : Infinity;
    var explicitUntil = s.until !== null && Number.isFinite(s.until) ? s.until : Infinity;
    var expireAt = Math.min(maxAgeLimit, explicitUntil);

    if (cursorSec >= expireAt) {
      return {
        ranked: true,
        mode: timeline.mode,
        modeLabel: timeline.modeLabel,
        modeFullLabel: timeline.modeFullLabel,
        usesPenalty: usesPenalty,
        status: 'stale',
        at: s.at,
        ally: null,
        enemy: null,
        allyPenalty: null,
        enemyPenalty: null,
        allyPenaltyState: 'na',
        enemyPenaltyState: 'na',
        hasAnyCount: false
      };
    }

    var allyValid = s.ally !== null;
    var enemyValid = s.enemy !== null;
    var hasAny = allyValid || enemyValid ||
      (s.allyPenalty !== null && s.allyPenalty > 0) ||
      (s.enemyPenalty !== null && s.enemyPenalty > 0);

    return {
      ranked: true,
      mode: timeline.mode,
      modeLabel: timeline.modeLabel,
      modeFullLabel: timeline.modeFullLabel,
      usesPenalty: usesPenalty,
      remainingSec: s.remainingSec, overtime: s.overtime,
      status: hasAny ? 'valid' : 'stale',
      at: s.at,
      ally: s.ally,
      enemy: s.enemy,
      allyPenalty: s.allyPenalty,
      enemyPenalty: s.enemyPenalty,
      allyPenaltyState: resolvePenaltyState(s.allyPenalty, usesPenalty, allyValid, hasAny),
      enemyPenaltyState: resolvePenaltyState(s.enemyPenalty, usesPenalty, enemyValid, hasAny),
      hasAnyCount: hasAny
    };
  }

  function hasScorePair(reading) {
    return reading && reading.ally !== null && reading.enemy !== null;
  }

  /* ---------------- 实测字形墨迹（ink bbox）与自适应排版指标 ---------------- */

  function formatPenaltyDisplay(penVal, penState) {
    if (penState === 'positive' && penVal !== null && penVal > 0) {
      return '+' + penVal;
    }
    return '';
  }

  function makeFont(weight, size) {
    return weight + ' ' + size + 'px ' + FONT_DISPLAY;
  }

  function getPenaltyFontSize(numSize) {
    return clamp(Math.round(numSize * 0.34), 9, 28);
  }

  function getSepFontSize(numSize) {
    return clamp(Math.round(numSize * 0.56), 10, 46);
  }

  function measureGlyphBox(ctx, font, text, fallbackHeightRatio, fallbackWidthRatio, fontSize) {
    ctx.font = font;
    var tm = ctx.measureText(text);
    var advance = (tm && Number.isFinite(tm.width) && tm.width > 0)
      ? tm.width
      : fontSize * fallbackWidthRatio * Math.max(1, text.length);
    var bboxLeft = (tm && Number.isFinite(tm.actualBoundingBoxLeft)) ? tm.actualBoundingBoxLeft : 0;
    var bboxRight = (tm && Number.isFinite(tm.actualBoundingBoxRight)) ? tm.actualBoundingBoxRight : advance;
    var inkW = Math.max(advance, bboxLeft + bboxRight);
    var hasAscent = Boolean(tm && Number.isFinite(tm.actualBoundingBoxAscent) && tm.actualBoundingBoxAscent > 0);
    var ascent = hasAscent ? tm.actualBoundingBoxAscent : fontSize * fallbackHeightRatio;
    var descent = (hasAscent && Number.isFinite(tm.actualBoundingBoxDescent))
      ? tm.actualBoundingBoxDescent
      : fontSize * 0.03;
    var inkHeight = ascent + descent;
    if (!(inkHeight > 0)) {
      ascent = fontSize * fallbackHeightRatio;
      descent = fontSize * 0.03;
      inkHeight = ascent + descent;
    }
    return {
      advance: advance,
      inkWidth: inkW,
      ascent: ascent,
      descent: descent,
      inkHeight: inkHeight
    };
  }

  function measureReferenceMetrics(ctx) {
    var REF = 100;
    ctx.save();
    ctx.textBaseline = 'alphabetic';
    ctx.textAlign = 'left';

    var numFont = makeFont(DISPLAY_WEIGHT, REF);
    var maxDigitAdv = 0;
    var maxNumAsc = 0;
    var maxNumDesc = 0;
    var sampleDigits = ['0', '8', '9'];
    for (var i = 0; i < sampleDigits.length; i++) {
      var dm = measureGlyphBox(ctx, numFont, sampleDigits[i], 0.72, 0.54, REF);
      if (dm.advance > maxDigitAdv) maxDigitAdv = dm.advance;
      if (dm.ascent > maxNumAsc) maxNumAsc = dm.ascent;
      if (dm.descent > maxNumDesc) maxNumDesc = dm.descent;
    }
    var dashM = measureGlyphBox(ctx, numFont, '—', 0.14, 0.90, REF);

    var penFont = makeFont(PENALTY_WEIGHT, REF);
    var penDigit0 = measureGlyphBox(ctx, penFont, '0', 0.72, 0.54, REF);
    var penDigit8 = measureGlyphBox(ctx, penFont, '8', 0.72, 0.54, REF);
    var penPlus = measureGlyphBox(ctx, penFont, '+', 0.54, 0.56, REF);
    var maxPenDigitAdv = Math.max(penDigit0.advance, penDigit8.advance);
    var maxPenAsc = Math.max(penDigit0.ascent, penDigit8.ascent);
    var maxPenDesc = Math.max(penDigit0.descent, penDigit8.descent);

    var sepFont = makeFont(SEP_WEIGHT, REF);
    var sepM = measureGlyphBox(ctx, sepFont, ':', 0.52, 0.28, REF);

    ctx.restore();

    return {
      digitUnitW: maxDigitAdv / REF,
      dashUnitW: dashM.inkWidth / REF,
      numAscentRatio: maxNumAsc / REF,
      numDescentRatio: maxNumDesc / REF,
      numInkHeightRatio: (maxNumAsc + maxNumDesc) / REF,
      penDigitUnitW: maxPenDigitAdv / REF,
      penPlusUnitW: penPlus.advance / REF,
      penAscentRatio: maxPenAsc / REF,
      penDescentRatio: maxPenDesc / REF,
      sepUnitW: sepM.inkWidth / REF,
      sepAscentRatio: sepM.ascent / REF,
      sepDescentRatio: sepM.descent / REF
    };
  }

  function computeWindowScoreProfile(timeline, start, end) {
    var seen = Object.create(null);
    var shapes = [];

    function pushSide(val, penVal, penState) {
      var isDash = val === null || !Number.isFinite(val);
      var digits = isDash ? 0 : Math.min(3, String(val).length);
      var penDigits = 0;
      if (penState === 'positive' && penVal !== null && penVal > 0) {
        penDigits = Math.min(3, String(penVal).length);
      }
      var key = (isDash ? 'd' : String(digits)) + '|' + penDigits;
      if (!seen[key]) {
        seen[key] = true;
        shapes.push({
          isDash: isDash,
          digits: digits,
          penDigits: penDigits
        });
      }
    }

    // Always reserve at least 2 digits per side so 1-digit -> 2-digit transitions never bounce
    pushSide(88, null, 'na');

    var startEval = evaluateAt(timeline, start);
    if (startEval && startEval.status === 'valid' && startEval.hasAnyCount) {
      pushSide(startEval.ally, startEval.allyPenalty, startEval.allyPenaltyState);
      pushSide(startEval.enemy, startEval.enemyPenalty, startEval.enemyPenaltyState);
    }

    var samples = timeline.samples || [];
    var usesPenalty = timeline.usesPenalty;
    for (var i = 0; i < samples.length; i++) {
      var s = samples[i];
      if (s.at < start - 1e-6) continue;
      if (s.at > end + 1e-6) break;
      var allyValid = s.ally !== null;
      var enemyValid = s.enemy !== null;
      var hasAny = allyValid || enemyValid ||
        (s.allyPenalty !== null && s.allyPenalty > 0) ||
        (s.enemyPenalty !== null && s.enemyPenalty > 0);
      if (!hasAny) continue;
      var aPenState = resolvePenaltyState(s.allyPenalty, usesPenalty, allyValid, true);
      var ePenState = resolvePenaltyState(s.enemyPenalty, usesPenalty, enemyValid, true);
      pushSide(s.ally, s.allyPenalty, aPenState);
      pushSide(s.enemy, s.enemyPenalty, ePenState);
    }

    return shapes;
  }

  function sideShapesKey(shapes) {
    var parts = [];
    for (var i = 0; i < shapes.length; i++) {
      var sh = shapes[i];
      parts.push((sh.isDash ? 'd' : sh.digits) + ':' + sh.penDigits);
    }
    parts.sort();
    return parts.join(',');
  }

  function getSpacingAtSize(numSize, sepUnitW) {
    var penSize = getPenaltyFontSize(numSize);
    var sepSize = getSepFontSize(numSize);
    var penGap = Math.max(1.5, numSize * 0.048);
    var sepPad = Math.max(5.5, numSize * 0.145);
    var sepW = sepUnitW * sepSize;
    return {
      numSize: numSize,
      penSize: penSize,
      sepSize: sepSize,
      penGap: penGap,
      sepPad: sepPad,
      sepW: sepW,
      sepTotalW: sepW + sepPad * 2
    };
  }

  function estimateBoxAtSize(ref, sideShapes, numSize) {
    var sp = getSpacingAtSize(numSize, ref.sepUnitW);
    var maxSideW = 0;
    for (var i = 0; i < sideShapes.length; i++) {
      var sh = sideShapes[i];
      var numW = sh.isDash ? (ref.dashUnitW * numSize) : (ref.digitUnitW * numSize * sh.digits);
      var penW = 0;
      if (sh.penDigits) {
        penW = (ref.penPlusUnitW + ref.penDigitUnitW * sh.penDigits) * sp.penSize;
      }
      var sideW = numW + (penW > 0 ? sp.penGap + penW : 0);
      if (sideW > maxSideW) maxSideW = sideW;
    }
    var totalW = maxSideW * 2 + sp.sepTotalW;
    var inkH = ref.numInkHeightRatio * numSize;
    return {
      width: totalW,
      inkHeight: inkH,
      maxSideW: maxSideW,
      spacing: sp
    };
  }

  var exactGlyphMetricsBySize = Object.create(null);

  function measureBaseMetricsAtSize(ctx, numSize) {
    var cached = exactGlyphMetricsBySize[numSize];
    if (cached) return cached;

    var penSize = getPenaltyFontSize(numSize);
    var sepSize = getSepFontSize(numSize);
    var penGap = Math.max(1.5, numSize * 0.048);
    var sepPad = Math.max(5.5, numSize * 0.145);

    ctx.save();
    ctx.textBaseline = 'alphabetic';
    ctx.textAlign = 'left';

    var numFont = makeFont(DISPLAY_WEIGHT, numSize);
    var d0 = measureGlyphBox(ctx, numFont, '0', 0.72, 0.54, numSize);
    var d8 = measureGlyphBox(ctx, numFont, '8', 0.72, 0.54, numSize);
    var d9 = measureGlyphBox(ctx, numFont, '9', 0.72, 0.54, numSize);
    var digitSlotW = Math.max(d0.advance, d8.advance, d9.advance);
    var numAscent = Math.max(d0.ascent, d8.ascent, d9.ascent);
    var numDescent = Math.max(d0.descent, d8.descent, d9.descent);
    var numInkH = numAscent + numDescent;
    var dashW = measureGlyphBox(ctx, numFont, '—', 0.14, 0.90, numSize).inkWidth;

    var penFont = makeFont(PENALTY_WEIGHT, penSize);
    var p0 = measureGlyphBox(ctx, penFont, '0', 0.72, 0.54, penSize);
    var p8 = measureGlyphBox(ctx, penFont, '8', 0.72, 0.54, penSize);
    var penDigitW = Math.max(p0.advance, p8.advance);
    var penPlusW = measureGlyphBox(ctx, penFont, '+', 0.54, 0.56, penSize).advance;

    var sepFont = makeFont(SEP_WEIGHT, sepSize);
    var sepM = measureGlyphBox(ctx, sepFont, ':', 0.52, 0.28, sepSize);
    ctx.restore();

    var metrics = {
      numSize: numSize,
      penSize: penSize,
      sepSize: sepSize,
      numFont: numFont,
      penFont: penFont,
      sepFont: sepFont,
      penGap: penGap,
      sepPad: sepPad,
      digitSlotW: digitSlotW,
      dashW: dashW,
      numAscent: numAscent,
      numDescent: numDescent,
      numInkH: numInkH,
      penDigitW: penDigitW,
      penPlusW: penPlusW,
      penAscent: Math.max(p0.ascent, p8.ascent),
      sepW: sepM.inkWidth,
      sepAscent: sepM.ascent,
      sepDescent: sepM.descent
    };
    exactGlyphMetricsBySize[numSize] = metrics;
    return metrics;
  }

  function measureExactAtSize(ctx, sideShapes, numSize) {
    var bm = measureBaseMetricsAtSize(ctx, numSize);
    var maxSideW = 0;
    for (var i = 0; i < sideShapes.length; i++) {
      var sh = sideShapes[i];
      var numW = sh.isDash ? bm.dashW : bm.digitSlotW * sh.digits;
      var penW = 0;
      if (sh.penDigits) {
        penW = bm.penPlusW + bm.penDigitW * sh.penDigits;
      }
      var sideW = numW + (penW > 0 ? bm.penGap + penW : 0);
      if (sideW > maxSideW) maxSideW = sideW;
    }

    var sepTotalW = bm.sepW + bm.sepPad * 2;
    return {
      width: maxSideW * 2 + sepTotalW,
      inkHeight: bm.numInkH,
      maxSideW: maxSideW,
      penSize: bm.penSize,
      sepSize: bm.sepSize,
      metrics: bm
    };
  }

  /* ---------------- 基于实际轨迹与事件几何的负空间口袋发现 ---------------- */

  function evalLaneYAtX(xs, ys, n, targetX) {
    if (n === 0) return 0;
    if (targetX <= xs[0]) return ys[0];
    if (targetX >= xs[n - 1]) return ys[n - 1];
    var lo = 0;
    var hi = n - 1;
    while (hi - lo > 1) {
      var mid = (lo + hi) >> 1;
      if (xs[mid] <= targetX) lo = mid;
      else hi = mid;
    }
    var dx = xs[lo + 1] - xs[lo];
    if (dx <= 1e-5) return ys[lo];
    var u = (targetX - xs[lo]) / dx;
    return ys[lo] + (ys[lo + 1] - ys[lo]) * u;
  }

  function findFirstIndexGE(arr, n, val) {
    var lo = 0;
    var hi = n;
    while (lo < hi) {
      var mid = (lo + hi) >> 1;
      if (arr[mid] < val) lo = mid + 1;
      else hi = mid;
    }
    return lo;
  }

  function computeFreeVerticalIntervals(geom, layout, x0, x1, lineMargin, markerPadX, markerPadY, isNarrow) {
    var topBound = layout.stageTop + 2;
    var botBound = layout.stageBottom - 2;
    if (botBound <= topBound + 10) return [];

    var xs = geom.xs;
    var n = geom.n;
    var occupied = [];

    // 1. Substantial participant trajectories. Resting threads share the score plane.
    var iStart = findFirstIndexGE(xs, n, x0);
    var iEnd = findFirstIndexGE(xs, n, x1);
    if (iEnd >= n) iEnd = n - 1;

    var orbitExtra = isNarrow ? 3.5 : 4.5;
    for (var l = 0; l < 5; l++) {
      var laneWeight = geom.scoreLaneWeights ? geom.scoreLaneWeights[l] : 1;
      if (laneWeight <= 0.15) continue;
      var ys = geom.laneY[l];
      var orb = geom.laneOrbit[l];
      var yA = evalLaneYAtX(xs, ys, n, x0);
      var yB = evalLaneYAtX(xs, ys, n, x1);
      var minY = yA < yB ? yA : yB;
      var maxY = yA > yB ? yA : yB;
      var anyOrbit = false;

      for (var k = iStart; k <= iEnd; k++) {
        if (xs[k] < x0 || xs[k] > x1) continue;
        var yk = ys[k];
        if (yk < minY) minY = yk;
        if (yk > maxY) maxY = yk;
        if (orb && orb[k]) anyOrbit = true;
      }

      var movingExtra = (maxY - minY) > 3 ? 1.5 : 0;
      var margin = lineMargin + (l === 0 ? 1.5 : 0) + (anyOrbit ? orbitExtra : 0) + movingExtra;
      occupied.push([minY - margin * laneWeight, maxY + margin * laneWeight]);
    }

    // 2. All visible event markers & wipeout vertical bands intersecting [x0 - markerPadX, x1 + markerPadX]
    var visEvs = geom.visibleEvents;
    for (var ei = 0; ei < visEvs.length; ei++) {
      var ve = visEvs[ei];
      if (ve.x < x0 - markerPadX) continue;
      if (ve.x > x1 + markerPadX) {
        if (geom.eventsSortedByX) break;
        continue;
      }
      if (ve.event && ve.event.isWipe) {
        return [];
      }
      occupied.push([ve.y - markerPadY, ve.y + markerPadY]);
    }

    if (occupied.length === 0) return [[topBound, botBound]];

    occupied.sort(function (a, b) {
      return a[0] - b[0];
    });

    var merged = [occupied[0]];
    for (var m = 1; m < occupied.length; m++) {
      var cur = occupied[m];
      var last = merged[merged.length - 1];
      if (cur[0] <= last[1]) {
        if (cur[1] > last[1]) last[1] = cur[1];
      } else {
        merged.push([cur[0], cur[1]]);
      }
    }

    var free = [];
    var cursorY = topBound;
    for (var f = 0; f < merged.length; f++) {
      var seg = merged[f];
      if (seg[0] > cursorY) {
        free.push([cursorY, Math.min(botBound, seg[0])]);
      }
      if (seg[1] > cursorY) cursorY = seg[1];
      if (cursorY >= botBound) break;
    }
    if (cursorY < botBound) {
      free.push([cursorY, botBound]);
    }
    return free;
  }

  function chooseAnchorStep(span) {
    var target = span / 22;
    var steps = [0.25, 0.5, 1, 1.5, 2, 3, 4, 5, 8, 10, 12, 15, 20, 30];
    for (var i = 0; i < steps.length; i++) {
      if (steps[i] >= target) return steps[i];
    }
    return 30;
  }

  function collectAnchorTimes(data, geom) {
    var anchorTimes = [];
    var step = chooseAnchorStep(geom.span);
    var firstT = Math.ceil(geom.start / step) * step;
    for (var t = firstT; t <= geom.end + 1e-6; t += step) {
      if (t >= geom.start && t <= geom.end) {
        anchorTimes.push(Math.round(t * 1000) / 1000);
      }
    }

    var visEps = [];
    if (data && Array.isArray(data.episodes)) {
      for (var epi = 0; epi < data.episodes.length; epi++) {
        var ep = data.episodes[epi];
        if (ep.end < geom.start || ep.start > geom.end) continue;
        var s = Math.max(geom.start, ep.start);
        var e = Math.min(geom.end, ep.end);
        visEps.push({ start: s, end: e });
        anchorTimes.push(Math.round(0.5 * (s + e) * 1000) / 1000);
      }
    }

    if (visEps.length === 0) {
      anchorTimes.push(Math.round(0.5 * (geom.start + geom.end) * 1000) / 1000);
    } else {
      if (visEps[0].start - geom.start > geom.span * 0.08) {
        anchorTimes.push(Math.round(0.5 * (geom.start + visEps[0].start) * 1000) / 1000);
      }
      for (var ci = 0; ci < visEps.length - 1; ci++) {
        var gap = visEps[ci + 1].start - visEps[ci].end;
        if (gap > geom.span * 0.06) {
          anchorTimes.push(Math.round(0.5 * (visEps[ci].end + visEps[ci + 1].start) * 1000) / 1000);
        }
      }
      var lastEnd = visEps[visEps.length - 1].end;
      if (geom.end - lastEnd > geom.span * 0.08) {
        anchorTimes.push(Math.round(0.5 * (lastEnd + geom.end) * 1000) / 1000);
      }
    }

    anchorTimes.sort(function (a, b) { return a - b; });
    var uniqueTimes = [];
    var minDt = Math.max(0.12, step * 0.22);
    for (var ui = 0; ui < anchorTimes.length; ui++) {
      if (uniqueTimes.length === 0 || anchorTimes[ui] - uniqueTimes[uniqueTimes.length - 1] > minDt) {
        uniqueTimes.push(anchorTimes[ui]);
      }
    }
    return uniqueTimes;
  }

  function pickBestInterval(freeIntervals, reqFreeH, stageMidY) {
    var best = null;
    var bestH = 0;
    var bestMidDist = Infinity;
    for (var fi = 0; fi < freeIntervals.length; fi++) {
      var iv = freeIntervals[fi];
      var fh = iv[1] - iv[0];
      if (fh < reqFreeH) continue;
      var midDist = Math.abs(0.5 * (iv[0] + iv[1]) - stageMidY);
      if (fh > bestH + 4 || (Math.abs(fh - bestH) <= 4 && midDist < bestMidDist)) {
        bestH = fh;
        bestMidDist = midDist;
        best = iv;
      }
    }
    return best;
  }

  function probeFreeWidth(geom, layout, pocket, boundLeft, boundRight, lineMargin, markerPadX, markerPadY, isNarrow) {
    var reqH = pocket.height + clamp(pocket.fontSize * 0.14, 4, 12);
    var lo = pocket.width * 0.5;
    var hi = Math.min(pocket.cx - boundLeft, boundRight - pocket.cx);
    if (hi <= lo) return Math.round(pocket.width);
    var bestHalf = lo;
    for (var iter = 0; iter < 5; iter++) {
      var mid = 0.5 * (lo + hi);
      var ivs = computeFreeVerticalIntervals(
        geom, layout, pocket.cx - mid, pocket.cx + mid, lineMargin, markerPadX, markerPadY, isNarrow
      );
      var ok = false;
      for (var i = 0; i < ivs.length; i++) {
        var iv = ivs[i];
        if (iv[0] <= pocket.cy - reqH * 0.5 + 1 && iv[1] >= pocket.cy + reqH * 0.5 - 1) {
          ok = true;
          break;
        }
      }
      if (ok) {
        bestHalf = mid;
        lo = mid;
      } else {
        hi = mid;
      }
    }
    return Math.round(bestHalf * 2);
  }

  function makePocketId(tAnchor, cy, layout) {
    var yNorm = layout && layout.stageH > 0
      ? Math.round(((cy - layout.stageTop) / layout.stageH) * 20)
      : Math.round(cy);
    return 'p:' + Math.round(tAnchor * 20) + ':' + yNorm;
  }

  /* ---------------- 世界锚定口袋图集（连续镜头平滑滚动无抖动） ---------------- */

  var worldAtlasStore = typeof WeakMap === 'function' ? new WeakMap() : null;

  function buildWorldMeshForAtlas(data, layout, pxPerSec, evalLaneAtTime) {
    var duration = Math.max(0.5, Number(data.duration) || 180);
    var detailFactor = clamp((pxPerSec - 4.0) / 26.0, 0, 1);
    var activeStep = clamp(5.0 / Math.max(0.4, pxPerSec), 0.08, 0.25);
    var idleStep = Math.max(1.5, Math.min(4.0, duration / 40));

    var intervals = [];
    var i;
    if (Array.isArray(data.episodes)) {
      for (i = 0; i < data.episodes.length; i++) {
        var ep = data.episodes[i];
        intervals.push([Math.max(0, ep.start), Math.min(duration, ep.end)]);
      }
    }
    if (Array.isArray(data.soloDips)) {
      for (i = 0; i < data.soloDips.length; i++) {
        var dip = data.soloDips[i];
        intervals.push([Math.max(0, dip.start), Math.min(duration, dip.end)]);
      }
    }
    intervals.sort(function (a, b) { return a[0] - b[0]; });

    var merged = [];
    for (i = 0; i < intervals.length; i++) {
      var iv = intervals[i];
      if (merged.length === 0 || iv[0] > merged[merged.length - 1][1] + 0.08) {
        merged.push([iv[0], iv[1]]);
      } else {
        merged[merged.length - 1][1] = Math.max(merged[merged.length - 1][1], iv[1]);
      }
    }

    var times = [0];
    var cursor = 0;
    function pushSeg(a, b, step) {
      if (b <= a + 1e-4) return;
      var steps = Math.max(1, Math.ceil((b - a) / step));
      for (var s = 1; s <= steps; s++) {
        times.push(a + (b - a) * (s / steps));
      }
    }
    for (i = 0; i < merged.length; i++) {
      var seg = merged[i];
      if (seg[0] > cursor) pushSeg(cursor, seg[0], idleStep);
      pushSeg(seg[0], seg[1], activeStep);
      cursor = seg[1];
    }
    if (cursor < duration) pushSeg(cursor, duration, idleStep);

    var n = times.length;
    var xs = new Float32Array(n);
    var laneY = [new Float32Array(n), new Float32Array(n), new Float32Array(n), new Float32Array(n), new Float32Array(n)];
    var laneOrbit = [new Uint8Array(n), new Uint8Array(n), new Uint8Array(n), new Uint8Array(n), new Uint8Array(n)];

    for (i = 0; i < n; i++) {
      var t = times[i];
      xs[i] = t * pxPerSec;
      for (var l = 0; l < 5; l++) {
        var r = evalLaneAtTime(data, l, t, detailFactor);
        laneY[l][i] = layout.stageTop + r.yFrac * layout.stageH;
        laneOrbit[l][i] = r.inOrbit ? 1 : 0;
      }
    }

    var visibleEvents = [];
    if (Array.isArray(data.events)) {
      for (i = 0; i < data.events.length; i++) {
        var ev = data.events[i];
        visibleEvents.push({
          event: ev,
          x: ev.at * pxPerSec,
          y: ev.isWipe ? layout.stageTop + 6 : layout.stageTop + ev.meetFrac * layout.stageH
        });
      }
      visibleEvents.sort(function (a, b) { return a.x - b.x; });
    }

    return {
      start: 0,
      end: duration,
      span: duration,
      pxPerSec: pxPerSec,
      n: n,
      xs: xs,
      laneY: laneY,
      laneOrbit: laneOrbit,
      visibleEvents: visibleEvents,
      eventsSortedByX: true
    };
  }

  function collectWorldAnchorTimes(data, refSpan) {
    var duration = Math.max(0.5, Number(data.duration) || 180);
    var anchorTimes = [];
    var step = Math.max(0.75, chooseAnchorStep(refSpan));
    for (var t = step * 0.5; t < duration - 0.1; t += step) {
      anchorTimes.push(Math.round(t * 1000) / 1000);
    }

    var eps = Array.isArray(data.episodes) ? data.episodes : [];
    for (var i = 0; i < eps.length; i++) {
      var ep = eps[i];
      anchorTimes.push(Math.round(0.5 * (ep.start + ep.end) * 1000) / 1000);
    }

    if (eps.length === 0) {
      anchorTimes.push(Math.round(duration * 0.5 * 1000) / 1000);
    } else {
      if (eps[0].start > 1.2) {
        anchorTimes.push(Math.round(0.5 * eps[0].start * 1000) / 1000);
      }
      for (var ci = 0; ci < eps.length - 1; ci++) {
        var gap = eps[ci + 1].start - eps[ci].end;
        if (gap > 1.2) {
          anchorTimes.push(Math.round(0.5 * (eps[ci].end + eps[ci + 1].start) * 1000) / 1000);
        }
      }
      var lastEnd = eps[eps.length - 1].end;
      if (duration - lastEnd > 1.2) {
        anchorTimes.push(Math.round(0.5 * (lastEnd + duration) * 1000) / 1000);
      }
    }

    anchorTimes.sort(function (a, b) { return a - b; });
    var unique = [];
    var minDt = Math.max(0.25, step * 0.32);
    for (var u = 0; u < anchorTimes.length; u++) {
      var val = anchorTimes[u];
      if (val <= 0.05 || val >= duration - 0.05) continue;
      if (unique.length === 0 || val - unique[unique.length - 1] > minDt) {
        unique.push(val);
      }
    }
    return unique;
  }

  function buildWorldPocketAtlas(ctx, timeline, data, layout, pxPerSec, evalLaneAtTime, focusId) {
    var focusedWeights = focusId && Array.isArray(data.lanes)
      ? data.lanes.map(function (lane, i) { return (i === 0 || lane.id === focusId) ? 1 : 0; }) : null;
    var isNarrow = layout.isNarrow;
    var isMedium = layout.isMedium;
    var refSpan = clamp(layout.plotW / Math.max(0.2, pxPerSec), 4, Math.max(4, data.duration));
    var worldGeom = buildWorldMeshForAtlas(data, layout, pxPerSec, evalLaneAtTime);
    function laneActivityAround(t) {
      // Whole track layers follow the playhead, including the parts behind/ahead of it.
      // While this anchor is on screen, the playhead may be up to one camera span away.
      // Reserve any opponent that can light up in that interval; the rest may cross as hairlines.
      return data.laneEventTimes && global.CometModel
        ? global.CometModel.laneVisibilityWeights(data.laneEventTimes, t, null, true, refSpan) : null;
    }
    var ref = measureReferenceMetrics(ctx);
    var uniqueTimes = collectWorldAnchorTimes(data, refSpan);
    var worldWidth = worldGeom.end * pxPerSec;

    var minFont = isNarrow ? 18 : (isMedium ? 20 : 22);
    var maxFont = Math.min(isNarrow ? 100 : 168, Math.round(layout.stageH * .57));
    var laneGap = layout.stageH * 0.19;
    var stageMidY = layout.stageTop + layout.stageH * 0.5;
    var lineMargin = isNarrow ? 10 : 13;
    var horizPad = isNarrow ? 6 : 9;
    var markerPadX = isNarrow ? 16 : 20;
    var markerPadY = isNarrow ? 18 : 22;

    var profileCache = Object.create(null);

    function getLocalProfile(tAnchor) {
      var bucket = Math.round(tAnchor / Math.max(1.5, refSpan * 0.25));
      if (profileCache[bucket]) return profileCache[bucket];
      var pStart = Math.max(0, tAnchor - refSpan * 0.72);
      var pEnd = Math.min(worldGeom.end, tAnchor + refSpan * 0.72);
      var prof = computeWindowScoreProfile(timeline, pStart, pEnd);
      profileCache[bucket] = prof;
      return prof;
    }

    function evaluateCandidates(loFont, hiFont) {
      var list = [];
      for (var ti = 0; ti < uniqueTimes.length; ti++) {
        var tAnchor = uniqueTimes[ti];
        var worldCx = tAnchor * pxPerSec;
        const reading = evaluateAt(timeline, tAnchor);
        if (!hasScorePair(reading)) continue;
        var sideShapes = getLocalProfile(tAnchor);
        const rhythm = scoreRhythmAt(timeline.pressureIndex, tAnchor);
        const clockBand = nearbyClockBeat(timeline.pressureIndex, tAnchor, refSpan * .64)
          ? (isNarrow ? 16 : 20) : 0;
        const fontLimit = Math.round(lerp(Math.min(maxFont, laneGap * 1.35), maxFont, rhythm.scale));
        // These weights belong to the fixed world anchor, so a scrub does not trigger a relayout.
        // A distant opponent's single resting thread can be painted over a numeral.
        worldGeom.scoreLaneWeights = focusedWeights || laneActivityAround(tAnchor);

        var testAt = function (fontSize) {
          var est = estimateBoxAtSize(ref, sideShapes, fontSize);
          var halfW = est.width * 0.5;
          var x0 = worldCx - halfW;
          var x1 = worldCx + halfW;
          if (x0 < 2 || x1 > worldWidth - 2) return null;
          var vertAir = clamp(fontSize * 0.14, 4, 12);
          var reqFreeH = est.inkHeight + vertAir + clockBand;
          var freeIntervals = computeFreeVerticalIntervals(
            worldGeom, layout, x0 - horizPad, x1 + horizPad, lineMargin, markerPadX, markerPadY, isNarrow
          );
          if (freeIntervals.length === 0) return null;
          var iv = pickBestInterval(freeIntervals, reqFreeH, stageMidY);
          if (!iv) return null;
          return { est: est, iv: iv };
        };

        var minFit = testAt(loFont);
        if (!minFit) continue;

        var lo = loFont;
        var hi = Math.min(hiFont, fontLimit);
        var bestF = loFont;
        var bestFit = minFit;
        while (lo <= hi) {
          var mid = (lo + hi) >> 1;
          var res = mid === loFont ? minFit : testAt(mid);
          if (res) {
            bestF = mid;
            bestFit = res;
            lo = mid + 1;
          } else {
            hi = mid - 1;
          }
        }

        var finalF = bestF;
        var exact = null;
        var finalIv = bestFit.iv;
        while (finalF >= loFont) {
          var em = measureExactAtSize(ctx, sideShapes, finalF);
          var halfEW = em.width * 0.5;
          var ex0 = worldCx - halfEW;
          var ex1 = worldCx + halfEW;
          if (ex0 >= 2 && ex1 <= worldWidth - 2) {
            var vAir = clamp(finalF * 0.14, 4, 12);
            var ivs = computeFreeVerticalIntervals(
              worldGeom, layout, ex0 - horizPad, ex1 + horizPad, lineMargin, markerPadX, markerPadY, isNarrow
            );
            var iv = pickBestInterval(ivs, em.inkHeight + vAir + clockBand, stageMidY);
            if (iv) {
              exact = em;
              finalIv = iv;
              break;
            }
          }
          finalF -= 1;
        }
        if (!exact) continue;

        var bestFreeH = finalIv[1] - finalIv[0];
        var cy = 0.5 * (finalIv[0] + finalIv[1] + clockBand);
        var centerPref = 1 - Math.min(1, Math.abs(cy - stageMidY) / (layout.stageH * 0.6));
        var fillRatio = clamp(exact.inkHeight / Math.max(1, bestFreeH), 0, 1);
        var vaultBonus = bestFreeH > laneGap * 1.15 ? 48 : 0;

        // Prefer a lead change or a decisive clock beat when two readable openings compete.
        const prior = evaluateAt(timeline, tAnchor - Math.min(5, refSpan * .55));
        const leadChanged = hasScorePair(prior) && (prior.ally - prior.enemy) * (reading.ally - reading.enemy) < 0;
        var score =
          finalF * 7.2 +
          vaultBonus +
          fillRatio * 18 +
          centerPref * 16 +
          rhythm.density * 92 + (rhythm.clock ? 45 : 0) + (leadChanged ? 120 : 0);

        list.push({
          id: makePocketId(tAnchor, cy, layout),
          tAnchor: tAnchor,
          worldCx: worldCx,
          cx: worldCx,
          cy: cy,
          variant: finalF >= 40 ? 'big' : 'compact',
          fontSize: finalF,
          penaltyFontSize: exact.penSize,
          sepFontSize: exact.sepSize,
          width: Math.ceil(exact.width),
          height: Math.ceil(exact.inkHeight),
          maxSideW: exact.maxSideW,
          metrics: exact.metrics,
          freeWidth: Math.ceil(exact.width + horizPad * 2),
          freeHeight: Math.round(bestFreeH),
          clockBand: clockBand, density: rhythm.density,
          score: score
        });
      }
      return list;
    }

    var candidates = evaluateCandidates(minFont, maxFont);

    candidates.sort(function (a, b) {
      if (b.score !== a.score) return b.score - a.score;
      return a.tAnchor - b.tAnchor;
    });

    // The gap is measured between the ink edges of two readings in world space.
    // Even in a close finish the camera can pass between them without showing either.
    var chosen = [];

    for (var ci = 0; ci < candidates.length; ci++) {
      var cand = candidates[ci];
      var conflicts = false;
      for (var si = 0; si < chosen.length; si++) {
        var existing = chosen[si];
        var calm = 1 - Math.min(cand.density, existing.density);
        var early = 1 - Math.min(cand.tAnchor, existing.tAnchor) / worldGeom.end;
        var air = layout.plotW * (lerp(1.15, 2.25, calm) + .35 * early * calm);
        var reqGap = (cand.width + existing.width) * .5 + Math.max(48, air);
        if (Math.abs(cand.worldCx - existing.worldCx) < reqGap) {
          conflicts = true;
          break;
        }
      }
      if (!conflicts) chosen.push(cand);
    }

    chosen.sort(function (a, b) { return a.tAnchor - b.tAnchor; });

    for (var fi = 0; fi < chosen.length; fi++) {
      worldGeom.scoreLaneWeights = focusedWeights || laneActivityAround(chosen[fi].tAnchor);
      chosen[fi].freeWidth = probeFreeWidth(
        worldGeom, layout, chosen[fi], 2, worldWidth - 2, lineMargin, markerPadX, markerPadY, isNarrow
      );
    }

    return {
      pxPerSec: pxPerSec,
      stageTop: layout.stageTop,
      stageH: layout.stageH,
      isNarrow: isNarrow,
      isMedium: isMedium,
      plotW: layout.plotW,
      pockets: chosen,
      builds: 1
    };
  }

  function getOrBuildWorldAtlas(ctx, timeline, data, layout, geom) {
    if (!worldAtlasStore || !data) {
      return buildWorldPocketAtlas(ctx, timeline, data, layout, geom.pxPerSec, geom.evalLaneAtTime, geom.focusId);
    }
    var bucket = worldAtlasStore.get(data);
    if (!bucket) {
      bucket = { list: [], hits: 0, misses: 0 };
      worldAtlasStore.set(data, bucket);
    }

    var pxPerSec = geom.pxPerSec;
    for (var i = 0; i < bucket.list.length; i++) {
      var item = bucket.list[i];
      if (item.timeline === timeline && item.focusId === geom.focusId &&
          item.stageTop === layout.stageTop &&
          item.stageH === layout.stageH &&
          item.isNarrow === layout.isNarrow &&
          item.isMedium === layout.isMedium &&
          Math.abs(item.plotW - layout.plotW) <= 8 &&
          Math.abs(item.pxPerSec - pxPerSec) / Math.max(0.1, item.pxPerSec) <= 0.04) {
        bucket.hits += 1;
        return item.atlas;
      }
    }

    bucket.misses += 1;
    var atlas = buildWorldPocketAtlas(ctx, timeline, data, layout, pxPerSec, geom.evalLaneAtTime, geom.focusId);
    bucket.list.unshift({
      timeline: timeline,
      focusId: geom.focusId,
      stageTop: layout.stageTop,
      stageH: layout.stageH,
      isNarrow: layout.isNarrow,
      isMedium: layout.isMedium,
      plotW: layout.plotW,
      pxPerSec: pxPerSec,
      atlas: atlas
    });
    if (bucket.list.length > 5) {
      bucket.list.length = 5;
    }
    return atlas;
  }

  var EDGE_ALPHA_EPS = 0.008;

  function getPlotBounds(layout) {
    var left = layout.plotLeft;
    var right = Number.isFinite(layout.plotRight) ? layout.plotRight : left + layout.plotW;
    return {left: left, right: right, width: right - left, narrow: layout.isNarrow};
  }

  function worldEdgeAlpha(cx, width, bounds) {
    var halfW = width * 0.5;
    var clearPx = Math.min((cx - halfW) - bounds.left, bounds.right - (cx + halfW));
    if (clearPx <= -width) return 0;
    var inset = bounds.narrow
      ? clamp(Math.max(width * 0.22, bounds.width * 0.045), 16, 36)
      : clamp(Math.max(width * 0.24, Math.min(bounds.width * 0.04, 36)), 24, 60);
    var fullClearance = Math.min(inset, Math.max(0, (bounds.width - width) * 0.28));
    // The fade ends after the trailing edge crosses the plot. Its position is reversible on a scrub.
    return smoothstep((clearPx + width) / Math.max(1, fullClearance + width));
  }

  function pocketEdgeAlpha(pocket, bounds) {
    if (!pocket.worldAnchored) return 1;
    return pocket.edgeAlpha ?? worldEdgeAlpha(pocket.cx, pocket.width, bounds);
  }

  function projectWorldPockets(atlas, layout, geom) {
    var bounds = getPlotBounds(layout);
    if (bounds.width <= 0) return [];
    var span = Math.max(0.1, geom.span);
    var pxPerSec = bounds.width / span;

    var projected = [];
    var src = atlas.pockets;
    for (var i = 0; i < src.length; i++) {
      var wp = src[i];
      var cx = bounds.left + (wp.tAnchor - geom.start) * pxPerSec;
      var edgeAlpha = worldEdgeAlpha(cx, wp.width, bounds);
      if (edgeAlpha <= EDGE_ALPHA_EPS) continue;
      projected.push({
        id: wp.id,
        tAnchor: wp.tAnchor,
        cx: cx,
        cy: wp.cy,
        variant: wp.variant,
        fontSize: wp.fontSize,
        penaltyFontSize: wp.penaltyFontSize,
        sepFontSize: wp.sepFontSize,
        width: wp.width,
        height: wp.height,
        maxSideW: wp.maxSideW,
        metrics: wp.metrics,
        freeWidth: wp.freeWidth,
        freeHeight: wp.freeHeight,
        clockBand: wp.clockBand, density: wp.density,
        score: wp.score,
        edgeMarginPx: Math.min(cx - bounds.left, bounds.right - cx) - wp.width * 0.5 - (bounds.narrow ? 6 : 10),
        edgeAlpha: edgeAlpha,
        worldAnchored: true
      });
    }

    return projected;
  }

  /* ---------------- 独立窗口口袋发现（兼容直接传 geom.xs 调用） ---------------- */

  function buildCandidatesForRange(
    ctx, timeline, layout, geom, ref, sideShapes, uniqueTimes, minFont, maxFont
  ) {
    var isNarrow = layout.isNarrow;
    var laneGap = layout.stageH * 0.19;
    var edgePad = isNarrow ? 6 : 10;
    var plotLeft = layout.plotLeft + edgePad;
    var plotRight = layout.plotRight - edgePad;
    var stageMidY = layout.stageTop + layout.stageH * 0.5;
    var lineMargin = isNarrow ? 5.5 : 6.5;
    var horizPad = isNarrow ? 6 : 9;
    var markerPadX = isNarrow ? 16 : 20;
    var markerPadY = isNarrow ? 18 : 22;

    var candidates = [];

    function testSizeAt(cx, fontSize) {
      var est = estimateBoxAtSize(ref, sideShapes, fontSize);
      var halfW = est.width * 0.5;
      var x0 = cx - halfW;
      var x1 = cx + halfW;
      if (x0 < plotLeft || x1 > plotRight) return null;
      var vertAir = clamp(fontSize * 0.14, 4, 12);
      var reqFreeH = est.inkHeight + vertAir;
      var freeIntervals = computeFreeVerticalIntervals(
        geom, layout, x0 - horizPad, x1 + horizPad, lineMargin, markerPadX, markerPadY, isNarrow
      );
      if (freeIntervals.length === 0) return null;
      var iv = pickBestInterval(freeIntervals, reqFreeH, stageMidY);
      if (!iv) return null;
      return { est: est, iv: iv, vertAir: vertAir };
    }

    for (var ti = 0; ti < uniqueTimes.length; ti++) {
      var tAnchor = uniqueTimes[ti];
      if (!hasScorePair(evaluateAt(timeline, tAnchor))) continue;
      var cx = layout.plotLeft + ((tAnchor - geom.start) / geom.span) * layout.plotW;

      var minFit = testSizeAt(cx, minFont);
      if (!minFit) continue;

      var lo = minFont;
      var hi = maxFont;
      var bestF = minFont;
      var bestFit = minFit;

      while (lo <= hi) {
        var mid = (lo + hi) >> 1;
        var res = mid === minFont ? minFit : testSizeAt(cx, mid);
        if (res) {
          bestF = mid;
          bestFit = res;
          lo = mid + 1;
        } else {
          hi = mid - 1;
        }
      }

      var finalF = bestF;
      var exact = null;
      var finalIv = bestFit.iv;
      while (finalF >= minFont) {
        var em = measureExactAtSize(ctx, sideShapes, finalF);
        var halfEW = em.width * 0.5;
        var ex0 = cx - halfEW;
        var ex1 = cx + halfEW;
        if (ex0 >= plotLeft && ex1 <= plotRight) {
          var vAir = clamp(finalF * 0.14, 4, 12);
          var ivs = computeFreeVerticalIntervals(
            geom, layout, ex0 - horizPad, ex1 + horizPad, lineMargin, markerPadX, markerPadY, isNarrow
          );
          var iv = pickBestInterval(ivs, em.inkHeight + vAir, stageMidY);
          if (iv) {
            exact = em;
            finalIv = iv;
            break;
          }
        }
        finalF -= 1;
      }
      if (!exact) continue;

      var bestFreeH = finalIv[1] - finalIv[0];
      var cy = 0.5 * (finalIv[0] + finalIv[1]);
      var edgeNorm = Math.min(cx - plotLeft, plotRight - cx) / Math.max(1, layout.plotW);
      var centerPref = 1 - Math.min(1, Math.abs(cy - stageMidY) / (layout.stageH * 0.6));
      var edgePref = Math.min(1, edgeNorm * 4.5);
      var fillRatio = clamp(exact.inkHeight / Math.max(1, bestFreeH), 0, 1);
      var vaultBonus = bestFreeH > laneGap * 1.15 ? 48 : 0;

      var score =
        finalF * 7.2 +
        vaultBonus +
        fillRatio * 18 +
        centerPref * 16 +
        edgePref * 18;

      candidates.push({
        id: makePocketId(tAnchor, cy, layout),
        tAnchor: tAnchor,
        cx: cx,
        cy: cy,
        variant: finalF >= 40 ? 'big' : 'compact',
        fontSize: finalF,
        penaltyFontSize: exact.penSize,
        sepFontSize: exact.sepSize,
        width: Math.ceil(exact.width),
        height: Math.ceil(exact.inkHeight),
        maxSideW: exact.maxSideW,
        metrics: exact.metrics,
        freeWidth: Math.ceil(exact.width + horizPad * 2),
        freeHeight: Math.round(bestFreeH),
        score: score,
        edgeMarginPx: Math.min((cx - exact.width * 0.5) - plotLeft, plotRight - (cx + exact.width * 0.5))
      });
    }

    return candidates;
  }

  function computePockets(ctx, timeline, data, layout, geom) {
    if (!ctx || !timeline || !timeline.ranked || !timeline.samples || timeline.samples.length === 0) {
      return [];
    }
    if (!geom || !layout || layout.plotW < 120 || layout.stageH < 120) {
      return [];
    }

    // World-anchored fast path for smooth camera scrolling
    if (geom.worldAnchored && typeof geom.evalLaneAtTime === 'function' && data) {
      var atlas = getOrBuildWorldAtlas(ctx, timeline, data, layout, geom);
      return projectWorldPockets(atlas, layout, geom);
    }

    var isNarrow = layout.isNarrow;
    var isMedium = layout.isMedium;
    var ref = measureReferenceMetrics(ctx);
    var sideShapes = computeWindowScoreProfile(timeline, geom.start, geom.end);
    var uniqueTimes = collectAnchorTimes(data, geom);

    var minFont = isNarrow ? 18 : (isMedium ? 20 : 22);
    var maxFont = isNarrow ? 48 : (isMedium ? 66 : 84);

    var candidates = buildCandidatesForRange(
      ctx, timeline, layout, geom, ref, sideShapes, uniqueTimes, minFont, maxFont
    );
    if (candidates.length === 0) return [];

    candidates.sort(function (a, b) {
      if (b.score !== a.score) return b.score - a.score;
      return a.tAnchor - b.tAnchor;
    });

    var maxPockets;
    if (isNarrow) {
      maxPockets = layout.plotW < 280 ? 1 : 2;
    } else if (layout.plotW >= 720 && geom.span >= 75) {
      maxPockets = 3;
    } else {
      maxPockets = 2;
    }

    var minSepX = Math.max(isNarrow ? 96 : 136, layout.plotW * (maxPockets === 3 ? 0.24 : 0.28));
    var chosen = [];

    for (var ci = 0; ci < candidates.length && chosen.length < maxPockets; ci++) {
      var cand = candidates[ci];
      if (isNarrow && chosen.length >= 1 && (cand.fontSize < 22 || cand.freeHeight < 28)) {
        continue;
      }
      var conflicts = false;
      for (var si = 0; si < chosen.length; si++) {
        var existing = chosen[si];
        var reqGap = Math.max(minSepX, (cand.width + existing.width) * 0.5 + (isNarrow ? 22 : 30));
        if (Math.abs(cand.cx - existing.cx) < reqGap) {
          conflicts = true;
          break;
        }
      }
      if (!conflicts) chosen.push(cand);
    }

    chosen.sort(function (a, b) { return a.cx - b.cx; });

    var edgePad = isNarrow ? 6 : 10;
    var plotLeft = layout.plotLeft + edgePad;
    var plotRight = layout.plotRight - edgePad;
    var lineMargin = isNarrow ? 5.5 : 6.5;
    var markerPadX = isNarrow ? 16 : 20;
    var markerPadY = isNarrow ? 18 : 22;
    for (var fi = 0; fi < chosen.length; fi++) {
      chosen[fi].freeWidth = probeFreeWidth(
        geom, layout, chosen[fi], plotLeft, plotRight, lineMargin, markerPadX, markerPadY, isNarrow
      );
    }

    return chosen;
  }

  function getAtlasStats(data) {
    if (!worldAtlasStore || !data) return { hits: 0, misses: 0, atlases: 0 };
    var bucket = worldAtlasStore.get(data);
    if (!bucket) return { hits: 0, misses: 0, atlases: 0 };
    return { hits: bucket.hits, misses: bucket.misses, atlases: bucket.list.length };
  }

  /* ---------------- 实时读数归属：相邻两口袋在屏幕上中点严格交接 ---------------- */

  function resolvePocketOwnership(pockets, headX) {
    if (!pockets || pockets.length === 0) return -1;
    if (pockets.length === 1) return 0;
    var owner = 0;
    for (var i = 0; i < pockets.length - 1; i++) {
      var midX = 0.5 * (pockets[i].cx + pockets[i + 1].cx);
      if (headX >= midX) {
        owner = i + 1;
      } else {
        break;
      }
    }
    return owner;
  }

  function rectsOverlap(ax, ay, aw, ah, bx, by, bw, bh, margin) {
    var m = margin || 0;
    return !(
      ax + aw + m <= bx ||
      bx + bw + m <= ax ||
      ay + ah + m <= by ||
      by + bh + m <= ay
    );
  }

  function isDigitsOnly(str) {
    if (!str || str.length === 0) return false;
    for (var i = 0; i < str.length; i++) {
      var c = str.charCodeAt(i);
      if (c < 48 || c > 57) return false;
    }
    return true;
  }

  function drawTabularText(ctx, str, x, baselineY, digitSlotW) {
    if (isDigitsOnly(str)) {
      ctx.textAlign = 'center';
      for (var i = 0; i < str.length; i++) {
        ctx.fillText(str.charAt(i), x + (i + 0.5) * digitSlotW, baselineY);
      }
      return str.length * digitSlotW;
    }
    ctx.textAlign = 'left';
    ctx.fillText(str, x, baselineY);
    return ctx.measureText(str).width;
  }

  function drawTabularPenalty(ctx, penStr, x, baselineY, plusW, penDigitW) {
    if (!penStr) return 0;
    if (penStr.charAt(0) === '+' && isDigitsOnly(penStr.slice(1))) {
      ctx.textAlign = 'left';
      ctx.fillText('+', x, baselineY);
      var digits = penStr.slice(1);
      ctx.textAlign = 'center';
      for (var i = 0; i < digits.length; i++) {
        ctx.fillText(digits.charAt(i), x + plusW + (i + 0.5) * penDigitW, baselineY);
      }
      return plusW + digits.length * penDigitW;
    }
    ctx.textAlign = 'left';
    ctx.fillText(penStr, x, baselineY);
    return ctx.measureText(penStr).width;
  }

  function measureRuntimeLayout(ctx, numSize, allyStr, allyPenStr, enemyStr, enemyPenStr) {
    var penSize = getPenaltyFontSize(numSize);
    var sepSize = getSepFontSize(numSize);
    var penGap = Math.max(1.5, numSize * 0.048);
    var sepPad = Math.max(5.5, numSize * 0.145);

    var numFont = makeFont(DISPLAY_WEIGHT, numSize);
    var d0 = measureGlyphBox(ctx, numFont, '0', 0.72, 0.54, numSize);
    var d8 = measureGlyphBox(ctx, numFont, '8', 0.72, 0.54, numSize);
    var digitSlotW = Math.max(d0.advance, d8.advance);
    var numAscent = Math.max(d0.ascent, d8.ascent);
    var numDescent = Math.max(d0.descent, d8.descent);
    var numInkH = numAscent + numDescent;

    var allyNumW = isDigitsOnly(allyStr)
      ? allyStr.length * digitSlotW
      : measureGlyphBox(ctx, numFont, allyStr, 0.14, 0.90, numSize).inkWidth;
    var enemyNumW = isDigitsOnly(enemyStr)
      ? enemyStr.length * digitSlotW
      : measureGlyphBox(ctx, numFont, enemyStr, 0.14, 0.90, numSize).inkWidth;

    var penFont = makeFont(PENALTY_WEIGHT, penSize);
    var penDigitW = 0;
    var penPlusW = 0;
    var penAscent = penSize * 0.72;
    var allyPenW = 0;
    var enemyPenW = 0;
    if (allyPenStr || enemyPenStr) {
      var p8 = measureGlyphBox(ctx, penFont, '8', 0.72, 0.54, penSize);
      penDigitW = p8.advance;
      penAscent = p8.ascent;
      penPlusW = measureGlyphBox(ctx, penFont, '+', 0.54, 0.56, penSize).advance;
      if (allyPenStr) {
        allyPenW = (allyPenStr.charAt(0) === '+' && isDigitsOnly(allyPenStr.slice(1)))
          ? penPlusW + (allyPenStr.length - 1) * penDigitW
          : measureGlyphBox(ctx, penFont, allyPenStr, 0.54, 0.72, penSize).inkWidth;
      }
      if (enemyPenStr) {
        enemyPenW = (enemyPenStr.charAt(0) === '+' && isDigitsOnly(enemyPenStr.slice(1)))
          ? penPlusW + (enemyPenStr.length - 1) * penDigitW
          : measureGlyphBox(ctx, penFont, enemyPenStr, 0.54, 0.72, penSize).inkWidth;
      }
    }

    var sepFont = makeFont(SEP_WEIGHT, sepSize);
    var sepM = measureGlyphBox(ctx, sepFont, ':', 0.52, 0.28, sepSize);

    var allyTotalW = allyNumW + (allyPenStr ? penGap + allyPenW : 0);
    var enemyTotalW = enemyNumW + (enemyPenStr ? penGap + enemyPenW : 0);

    return {
      numSize: numSize,
      penSize: penSize,
      sepSize: sepSize,
      numFont: numFont,
      penFont: penFont,
      sepFont: sepFont,
      penGap: penGap,
      sepPad: sepPad,
      digitSlotW: digitSlotW,
      numAscent: numAscent,
      numDescent: numDescent,
      numInkH: numInkH,
      penDigitW: penDigitW,
      penPlusW: penPlusW,
      penAscent: penAscent,
      sepW: sepM.inkWidth,
      sepAscent: sepM.ascent,
      sepDescent: sepM.descent,
      allyNumW: allyNumW,
      enemyNumW: enemyNumW,
      allyPenW: allyPenW,
      enemyPenW: enemyPenW,
      allyTotalW: allyTotalW,
      enemyTotalW: enemyTotalW
    };
  }

  function buildLayoutFromCachedMetrics(pm, allyStr, allyPenStr, enemyStr, enemyPenStr) {
    var allyNumW = isDigitsOnly(allyStr) ? allyStr.length * pm.digitSlotW : pm.dashW;
    var enemyNumW = isDigitsOnly(enemyStr) ? enemyStr.length * pm.digitSlotW : pm.dashW;

    var allyPenW = allyPenStr ? pm.penPlusW + (allyPenStr.length - 1) * pm.penDigitW : 0;
    var enemyPenW = enemyPenStr ? pm.penPlusW + (enemyPenStr.length - 1) * pm.penDigitW : 0;

    return {
      numSize: pm.numSize,
      penSize: pm.penSize,
      sepSize: pm.sepSize,
      numFont: pm.numFont,
      penFont: pm.penFont,
      sepFont: pm.sepFont,
      penGap: pm.penGap,
      sepPad: pm.sepPad,
      digitSlotW: pm.digitSlotW,
      numAscent: pm.numAscent,
      numDescent: pm.numDescent,
      numInkH: pm.numInkH,
      penDigitW: pm.penDigitW,
      penPlusW: pm.penPlusW,
      penAscent: pm.penAscent,
      sepW: pm.sepW,
      sepAscent: pm.sepAscent,
      sepDescent: pm.sepDescent,
      allyNumW: allyNumW,
      enemyNumW: enemyNumW,
      allyPenW: allyPenW,
      enemyPenW: enemyPenW,
      allyTotalW: allyNumW + (allyPenStr ? pm.penGap + allyPenW : 0),
      enemyTotalW: enemyNumW + (enemyPenStr ? pm.penGap + enemyPenW : 0)
    };
  }

  function resolvePocketMetrics(ctx, pocket, allyStr, allyPenStr, enemyStr, enemyPenStr) {
    var m = pocket.metrics
      ? buildLayoutFromCachedMetrics(pocket.metrics, allyStr, allyPenStr, enemyStr, enemyPenStr)
      : measureRuntimeLayout(ctx, pocket.fontSize, allyStr, allyPenStr, enemyStr, enemyPenStr);
    var maxSideAllowed = pocket.maxSideW || (pocket.width * 0.45);
    var curMaxSide = Math.max(m.allyTotalW, m.enemyTotalW);
    if (curMaxSide > maxSideAllowed + 0.5 && curMaxSide > 1) {
      var shrunk = Math.max(12, Math.floor(pocket.fontSize * (maxSideAllowed / curMaxSide)));
      m = measureRuntimeLayout(ctx, shrunk, allyStr, allyPenStr, enemyStr, enemyPenStr);
    }
    return m;
  }

  /* ---------------- 柔和平滑的口袋状态动画（入场/离场/归属交接/读数淡变） ---------------- */

  var animStore = typeof WeakMap === 'function' ? new WeakMap() : null;
  var fallbackAnimState = null;

  function getAnimState(ctx) {
    var key = ctx && ctx.canvas ? ctx.canvas : null;
    if (animStore && key) {
      var existing = animStore.get(key);
      if (!existing) {
        existing = {
          lastNow: 0,
          lastTime: NaN,
          lastTimeline: null,
          initialized: false,
          entries: Object.create(null)
        };
        animStore.set(key, existing);
      }
      return existing;
    }
    if (!fallbackAnimState) {
      fallbackAnimState = {
        lastNow: 0,
        lastTime: NaN,
        lastTimeline: null,
        initialized: false,
        entries: Object.create(null)
      };
    }
    return fallbackAnimState;
  }

  function readingSignature(ev) {
    if (!ev || ev.status !== 'valid' || !ev.hasAnyCount) return 'invalid';
    return (ev.ally === null ? 'n' : String(ev.ally)) + '|' +
      (ev.enemy === null ? 'n' : String(ev.enemy)) + '|' +
      (ev.allyPenaltyState || 'na') + ':' + (ev.allyPenalty === null ? 'n' : String(ev.allyPenalty)) + '|' +
      (ev.enemyPenaltyState || 'na') + ':' + (ev.enemyPenalty === null ? 'n' : String(ev.enemyPenalty));
  }

  function getPocketKey(pocket, layout) {
    if (pocket && pocket.id) return pocket.id;
    return makePocketId(pocket ? pocket.tAnchor : 0, pocket ? pocket.cy : 0, layout);
  }

  function nowMs() {
    return (global.performance && typeof global.performance.now === 'function')
      ? global.performance.now()
      : Date.now();
  }

  function drawSinglePocket(ctx, pocket, evalRes, baseAlpha, theme, dark, prevEval, readBlend) {
    if (baseAlpha <= 0.008) {
      var silentM = resolvePocketMetrics(
        ctx,
        pocket,
        formatNumberText(evalRes.ally),
        formatPenaltyDisplay(evalRes.allyPenalty, evalRes.allyPenaltyState),
        formatNumberText(evalRes.enemy),
        formatPenaltyDisplay(evalRes.enemyPenalty, evalRes.enemyPenaltyState)
      );
      return {
        fontSize: silentM.numSize,
        penaltyFontSize: silentM.penSize,
        inkWidth: Math.ceil(silentM.allyTotalW + silentM.sepW + silentM.sepPad * 2 + silentM.enemyTotalW),
        inkHeight: Math.ceil(silentM.numInkH)
      };
    }

    var allyStr = formatNumberText(evalRes.ally);
    var enemyStr = formatNumberText(evalRes.enemy);
    var allyPenStr = formatPenaltyDisplay(evalRes.allyPenalty, evalRes.allyPenaltyState);
    var enemyPenStr = formatPenaltyDisplay(evalRes.enemyPenalty, evalRes.enemyPenaltyState);

    ctx.save();
    ctx.textBaseline = 'alphabetic';

    var m = resolvePocketMetrics(ctx, pocket, allyStr, allyPenStr, enemyStr, enemyPenStr);

    var allyColor = (theme && theme.lanes && theme.lanes[0] && theme.lanes[0].main)
      ? theme.lanes[0].main
      : (dark ? '#f6c453' : '#b87d0a');
    var enemyColor = dark ? '#e2ebf8' : '#202735';
    var missingColor = dark ? 'rgba(154, 168, 196, 0.56)' : 'rgba(89, 101, 121, 0.54)';
    var sepColor = dark ? 'rgba(176, 194, 224, 0.34)' : 'rgba(89, 101, 121, 0.34)';

    var sepX = pocket.cx;
    var sepHalf = m.sepW * 0.5 + m.sepPad;
    var numBaselineY = pocket.cy + (m.numAscent - m.numDescent) * 0.5;
    var sepBaselineY = pocket.cy + (m.sepAscent - m.sepDescent) * 0.5;
    var inkTopY = pocket.cy - m.numInkH * 0.5;
    var penBaselineY = inkTopY + m.numInkH * 0.04 + m.penAscent;

    var hasCrossfade = Boolean(prevEval && readBlend < 0.999);
    var fadeNew = hasCrossfade ? smoothstep(readBlend) : 1;
    var fadeOld = hasCrossfade ? (1 - fadeNew) : 0;

    var prevAllyStr = hasCrossfade ? formatNumberText(prevEval.ally) : allyStr;
    var prevEnemyStr = hasCrossfade ? formatNumberText(prevEval.enemy) : enemyStr;
    var prevAllyPenStr = hasCrossfade ? formatPenaltyDisplay(prevEval.allyPenalty, prevEval.allyPenaltyState) : allyPenStr;
    var prevEnemyPenStr = hasCrossfade ? formatPenaltyDisplay(prevEval.enemyPenalty, prevEval.enemyPenaltyState) : enemyPenStr;
    var pm = hasCrossfade
      ? resolvePocketMetrics(ctx, pocket, prevAllyStr, prevAllyPenStr, prevEnemyStr, prevEnemyPenStr)
      : m;

    var allyChanged = hasCrossfade && prevEval.ally !== null && (allyStr !== prevAllyStr || allyPenStr !== prevAllyPenStr);
    var enemyChanged = hasCrossfade && prevEval.enemy !== null && (enemyStr !== prevEnemyStr || enemyPenStr !== prevEnemyPenStr);

    // 1. Ally count + subordinate penalty (left of separator, self lane hue)
    var allyNumX = sepX - sepHalf - m.allyTotalW;
    if (allyChanged && fadeOld > 0.01) {
      var prevAllyNumX = sepX - (pm.sepW * 0.5 + pm.sepPad) - pm.allyTotalW;
      var prevNumBaseY = pocket.cy + (pm.numAscent - pm.numDescent) * 0.5;
      var prevPenBaseY = (pocket.cy - pm.numInkH * 0.5) + pm.numInkH * 0.04 + pm.penAscent;
      ctx.globalAlpha = baseAlpha * fadeOld;
      ctx.font = pm.numFont;
      ctx.fillStyle = prevEval.ally !== null ? allyColor : missingColor;
      drawTabularText(ctx, prevAllyStr, prevAllyNumX, prevNumBaseY, pm.digitSlotW);
      if (prevAllyPenStr) {
        ctx.font = pm.penFont;
        ctx.fillStyle = allyColor;
        ctx.globalAlpha = baseAlpha * fadeOld * 0.78;
        drawTabularPenalty(ctx, prevAllyPenStr, prevAllyNumX + pm.allyNumW + pm.penGap, prevPenBaseY, pm.penPlusW, pm.penDigitW);
      }
    }

    var allyAlpha = allyChanged ? baseAlpha * fadeNew : baseAlpha;
    if (allyAlpha > 0.01) {
      ctx.globalAlpha = allyAlpha;
      ctx.font = m.numFont;
      ctx.fillStyle = evalRes.ally !== null ? allyColor : missingColor;
      drawTabularText(ctx, allyStr, allyNumX, numBaselineY, m.digitSlotW);

      if (allyPenStr) {
        ctx.font = m.penFont;
        ctx.fillStyle = allyColor;
        ctx.globalAlpha = allyAlpha * 0.78;
        drawTabularPenalty(ctx, allyPenStr, allyNumX + m.allyNumW + m.penGap, penBaselineY, m.penPlusW, m.penDigitW);
      }
    }

    // 2. Fine punctuation separator (centered on glyph ink midpoint, steady across digit changes)
    ctx.globalAlpha = baseAlpha;
    ctx.font = m.sepFont;
    ctx.fillStyle = sepColor;
    ctx.textAlign = 'center';
    ctx.fillText(':', sepX, sepBaselineY);

    // 3. Enemy count + subordinate penalty (right of separator)
    var enemyNumX = sepX + sepHalf;
    if (enemyChanged && fadeOld > 0.01) {
      var prevEnemyNumX = sepX + (pm.sepW * 0.5 + pm.sepPad);
      var prevNumBaseY2 = pocket.cy + (pm.numAscent - pm.numDescent) * 0.5;
      var prevPenBaseY2 = (pocket.cy - pm.numInkH * 0.5) + pm.numInkH * 0.04 + pm.penAscent;
      ctx.globalAlpha = baseAlpha * fadeOld;
      ctx.font = pm.numFont;
      ctx.fillStyle = prevEval.enemy !== null ? enemyColor : missingColor;
      drawTabularText(ctx, prevEnemyStr, prevEnemyNumX, prevNumBaseY2, pm.digitSlotW);
      if (prevEnemyPenStr) {
        ctx.font = pm.penFont;
        ctx.fillStyle = enemyColor;
        ctx.globalAlpha = baseAlpha * fadeOld * 0.68;
        drawTabularPenalty(ctx, prevEnemyPenStr, prevEnemyNumX + pm.enemyNumW + pm.penGap, prevPenBaseY2, pm.penPlusW, pm.penDigitW);
      }
    }

    var enemyAlpha = enemyChanged ? baseAlpha * fadeNew : baseAlpha;
    if (enemyAlpha > 0.01) {
      ctx.globalAlpha = enemyAlpha;
      ctx.font = m.numFont;
      ctx.fillStyle = evalRes.enemy !== null ? enemyColor : missingColor;
      drawTabularText(ctx, enemyStr, enemyNumX, numBaselineY, m.digitSlotW);

      if (enemyPenStr) {
        ctx.font = m.penFont;
        ctx.fillStyle = enemyColor;
        ctx.globalAlpha = enemyAlpha * 0.68;
        drawTabularPenalty(ctx, enemyPenStr, enemyNumX + m.enemyNumW + m.penGap, penBaselineY, m.penPlusW, m.penDigitW);
      }
    }

    ctx.restore();

    return {
      fontSize: m.numSize,
      penaltyFontSize: m.penSize,
      inkWidth: Math.ceil((enemyNumX + m.enemyTotalW) - allyNumX),
      inkHeight: Math.ceil(m.numInkH)
    };
  }

  function renderPockets(ctx, timeline, pockets, layout, geom, state, theme, dark, calloutRect) {
    if (!ctx || !timeline || !timeline.ranked) return [];
    var anim = getAnimState(ctx);
    var curNow = nowMs();
    var rawDt = anim.lastNow > 0 ? clamp((curNow - anim.lastNow) / 1000, 0, 0.08) : 0;
    var timeDelta = Number.isFinite(anim.lastTime) ? (state.time - anim.lastTime) : 0;
    // Allow deterministic progression if frames step forward synchronously within the same ms
    var effDt = (rawDt < 0.002 && state.playing && !state.reduced && timeDelta > 0 && timeDelta < 0.25)
      ? clamp(timeDelta, 0.012, 0.08)
      : (rawDt > 0 ? rawDt : 0.016);

    var isJump = !anim.initialized ||
      anim.lastTimeline !== timeline ||
      Math.abs(timeDelta) > Math.max(1.8, effDt * 22) ||
      timeDelta < -0.04;
    var shouldSnap = !state.playing || Boolean(state.reduced) || isJump;

    anim.lastNow = curNow;
    anim.lastTime = state.time;
    anim.lastTimeline = timeline;
    anim.initialized = true;

    var plotBounds = getPlotBounds(layout);
    var safePockets = Array.isArray(pockets) ? pockets : [];
    var clampedT = clamp(state.time, geom.start, geom.end);
    var headX = plotBounds.left + ((clampedT - geom.start) / Math.max(0.1, geom.span)) * plotBounds.width;
    // A score hidden behind the event caption or dissolved past the plot boundary cannot own the live reading.
    var visible = [];
    for (var vi = 0; vi < safePockets.length; vi++) {
      var vp = safePockets[vi];
      if (!vp) continue;
      if (calloutRect && rectsOverlap(vp.cx - vp.width * 0.5, vp.cy - vp.height * 0.5, vp.width, vp.height,
        calloutRect.x, calloutRect.y, calloutRect.w, calloutRect.h, 6)) {
        continue;
      }
      if (pocketEdgeAlpha(vp, plotBounds) <= EDGE_ALPHA_EPS) {
        continue;
      }
      visible.push(vp);
    }

    const inside = visible.filter(p => p.cx - p.width / 2 >= plotBounds.left && p.cx + p.width / 2 <= plotBounds.right);
    var ownerIdx = visible.indexOf(inside[resolvePocketOwnership(inside, headX)]);
    var liveEval = displayAt(timeline, state.time);
    if (ownerIdx < 0 && liveEval && (liveEval.ally !== null || liveEval.enemy !== null) && plotBounds.width >= 100) {
      // Dense encounters or a moving viewport may leave no fully visible world pocket.
      const width = Math.min(112, plotBounds.width - 12);
      ownerIdx = visible.length;
      visible.push({id: 'live-inset', cx: plotBounds.right - 6 - width / 2, cy: layout.stageTop + 14,
        width, height: 24, fontSize: 20, tAnchor: state.time});
    }
    var isNarrow = Boolean(layout && layout.isNarrow);
    var secondaryAlpha = isNarrow ? (dark ? 0.16 : 0.18) : (dark ? 0.22 : 0.24);

    var activeKeys = Object.create(null);
    var drawn = [];

    if (shouldSnap) {
      // Clear any previous ghost entries immediately on pause / scrub / reduced motion
      anim.entries = Object.create(null);
    }

    var clipHeight = layout.height ?? ctx.canvas?.height ?? layout.stageBottom;
    var didClip = Number.isFinite(clipHeight) && plotBounds.width > 0;
    if (didClip) {
      ctx.save();
      ctx.beginPath();
      ctx.rect(plotBounds.left, 0, plotBounds.width, clipHeight);
      ctx.clip();
    }

    try {
      for (var i = 0; i < visible.length; i++) {
        var p = visible[i];
        var isOwner = i === ownerIdx;
        var evalRes = isOwner ? liveEval : evaluateAt(timeline, p.tAnchor);
        if (!evalRes || (isOwner ? evalRes.ally === null && evalRes.enemy === null : !hasScorePair(evalRes))) {
          continue;
        }

        var key = getPocketKey(p, layout);
        var sig = readingSignature(evalRes);
        activeKeys[key] = true;

        var edgeFeather = pocketEdgeAlpha(p, plotBounds);
        var entry = anim.entries[key];
        if (!entry) {
          // World pockets gliding in across a viewport edge already fade smoothly via edgeFeather;
          // pockets appearing mid-stage (e.g., callout dismissal or newly valid reading) ease in via presence.
          var initPresence = shouldSnap
            ? 1
            : (edgeFeather < 1 ? 1 : clamp(1 - Math.exp(-effDt / 0.14), 0.06, 1));
          entry = {
            id: key,
            pocket: p,
            presence: initPresence,
            ownerBlend: isOwner ? 1 : 0,
            curEval: evalRes,
            curKey: sig,
            prevEval: null,
            prevKey: '',
            readBlend: 1,
            exiting: false
          };
          anim.entries[key] = entry;
        } else {
          entry.pocket = p;
          entry.exiting = false;
          if (shouldSnap) {
            entry.presence = 1;
            entry.ownerBlend = isOwner ? 1 : 0;
            entry.curEval = evalRes;
            entry.curKey = sig;
            entry.prevEval = null;
            entry.prevKey = '';
            entry.readBlend = 1;
          } else {
            // Smooth entry / ownership handoff / per-side reading crossfade
            var presStep = 1 - Math.exp(-effDt / 0.14);
            var ownStep = 1 - Math.exp(-effDt / 0.12);
            entry.presence = clamp(entry.presence + (1 - entry.presence) * presStep, 0, 1);
            if (entry.presence > 0.995) entry.presence = 1;

            var targetOwn = isOwner ? 1 : 0;
            entry.ownerBlend = clamp(entry.ownerBlend + (targetOwn - entry.ownerBlend) * ownStep, 0, 1);
            if (Math.abs(entry.ownerBlend - targetOwn) < 0.005) entry.ownerBlend = targetOwn;

            if (sig !== entry.curKey) {
              entry.prevEval = entry.curEval;
              entry.prevKey = entry.curKey;
              entry.curEval = evalRes;
              entry.curKey = sig;
              entry.readBlend = 0;
            }
            if (entry.readBlend < 1) {
              entry.readBlend = Math.min(1, entry.readBlend + effDt / 0.18);
              if (entry.readBlend >= 0.999) {
                entry.readBlend = 1;
                entry.prevEval = null;
              }
            }
          }
        }

        var ownerAlpha = lerp(secondaryAlpha, 1.0, smoothstep(entry.ownerBlend));
        var opacity = ownerAlpha * smoothstep(entry.presence);
        var finalAlpha = isOwner ? Math.max(0.78, opacity) : opacity * edgeFeather;

        var drawnMetrics = drawSinglePocket(
          ctx, p, entry.curEval, finalAlpha, theme, dark, entry.prevEval, entry.readBlend
        );

        const beatTime = isOwner ? state.time : p.tAnchor;
        const hasClock = finalAlpha > EDGE_ALPHA_EPS && p.clockBand > 0 &&
          nearbyClockBeat(timeline.pressureIndex, beatTime, 0) &&
          (Number.isInteger(evalRes.remainingSec) || evalRes.overtime === true);
        if (hasClock) {
          drawClockBeat(ctx, {clockX:p.cx, clockY:p.cy - p.height / 2 - p.clockBand / 2,
            clockSize:isNarrow ? 11 : 13, clockMaxWidth:p.width}, evalRes.remainingSec, finalAlpha, dark, evalRes.overtime === true);
        }
        drawn.push({
          id: key,
          density: p.density, clockShown: hasClock, remainingSec: hasClock ? evalRes.remainingSec : null,
          overtime: hasClock && evalRes.overtime === true,
          tAnchor: p.tAnchor,
          cx: p.cx,
          cy: p.cy,
          width: drawnMetrics.inkWidth,
          height: drawnMetrics.inkHeight,
          fontSize: drawnMetrics.fontSize,
          penaltyFontSize: drawnMetrics.penaltyFontSize,
          inkWidth: drawnMetrics.inkWidth,
          inkHeight: drawnMetrics.inkHeight,
          freeWidth: p.freeWidth,
          freeHeight: p.freeHeight,
          variant: p.variant,
          isOwner: isOwner,
          ally: evalRes.ally,
          enemy: evalRes.enemy,
          allyPenalty: evalRes.allyPenalty,
          enemyPenalty: evalRes.enemyPenalty,
          alpha: Math.round(finalAlpha * 1000) / 1000,
          ownerBlend: Math.round(entry.ownerBlend * 1000) / 1000,
          readBlend: Math.round(entry.readBlend * 1000) / 1000
        });
      }

      // Smooth exit fade for recently departed pockets during active playback
      if (!shouldSnap) {
        var keys = Object.keys(anim.entries);
        for (var k = 0; k < keys.length; k++) {
          var ek = keys[k];
          if (activeKeys[ek]) continue;
          var ghost = anim.entries[ek];
          if (!ghost || !ghost.pocket || !ghost.curEval) {
            delete anim.entries[ek];
            continue;
          }
          ghost.exiting = true;
          var ghostEvalNow = evaluateAt(timeline, ghost.ownerBlend > 0.5 ? state.time : ghost.pocket.tAnchor);
          var ghostStale = !hasScorePair(ghostEvalNow);
          ghost.presence *= Math.exp(-effDt / (ghostStale ? 0.055 : 0.085));

          // Project exiting pocket cleanly in current viewport using the same visibility & caption rules
          var gcx = (ghost.pocket.worldAnchored && Number.isFinite(ghost.pocket.tAnchor))
            ? (plotBounds.left + ((ghost.pocket.tAnchor - geom.start) / Math.max(0.1, geom.span)) * plotBounds.width)
            : ghost.pocket.cx;
          var gHalfW = ghost.pocket.width * 0.5;
          if (!Number.isFinite(gcx) || ghost.presence <= 0.015) {
            delete anim.entries[ek];
            continue;
          }
          if (calloutRect && rectsOverlap(gcx - gHalfW, ghost.pocket.cy - ghost.pocket.height * 0.5,
            ghost.pocket.width, ghost.pocket.height,
            calloutRect.x, calloutRect.y, calloutRect.w, calloutRect.h, 6)) {
            delete anim.entries[ek];
            continue;
          }

          var gEdge = ghost.pocket.worldAnchored ? worldEdgeAlpha(gcx, ghost.pocket.width, plotBounds) : 1;
          if (gEdge <= EDGE_ALPHA_EPS || gcx + gHalfW <= plotBounds.left || gcx - gHalfW >= plotBounds.right) {
            delete anim.entries[ek];
            continue;
          }

          var gPocket = Object.assign({}, ghost.pocket, { cx: gcx });
          var gAlpha = lerp(secondaryAlpha, 1.0, smoothstep(ghost.ownerBlend)) * smoothstep(ghost.presence) * gEdge;
          if (gAlpha <= EDGE_ALPHA_EPS) {
            delete anim.entries[ek];
            continue;
          }
          drawSinglePocket(ctx, gPocket, ghost.curEval, gAlpha, theme, dark, null, 1);
        }
      }
    } finally {
      if (didClip) ctx.restore();
    }

    return drawn;
  }

  global.CometScore = {
    scoreRhythmAt: scoreRhythmAt,
    normalizeMode: normalizeMode,
    normalizeTimeline: normalizeTimeline,
    evaluateAt: evaluateAt,
    displayAt: displayAt,
    computePockets: computePockets,
    resolvePocketOwnership: resolvePocketOwnership,
    renderPockets: renderPockets,
    getAtlasStats: getAtlasStats
  };
})(window);
