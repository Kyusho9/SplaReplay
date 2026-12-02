/* ==========================================================================
   星轨复盘界面与播放控制器 (comets.js)
   --------------------------------------------------------------------------
   图层对接说明：
   - 数据模型：window.CometModel.create(window.battleMatch)
   - 核心画布：window.CometScene.mount(host, model, { onSelect, onSeek, onFocus })
   - 渲染调度：由本文件通过 requestAnimationFrame 按真实时间推进并调用 scene.render(state)
   - DOM 策略：每帧仅更新时刻文本与游标位置；结构变化（选中事件/聚焦对手/视野/段落）才更新卡片与详情
   ========================================================================== */
(function () {
  'use strict';

  var SVG_NS = 'http://www.w3.org/2000/svg';

  /* ---------- 基础工具 ---------- */

  function clamp(v, min, max) {
    if (!Number.isFinite(v)) return min;
    return v < min ? min : v > max ? max : v;
  }

  function formatTime(sec, withTenth) {
    var safe = Number.isFinite(sec) ? Math.max(0, sec) : 0;
    var whole = Math.floor(safe);
    var mins = Math.floor(whole / 60);
    var secs = whole % 60;
    var mm = mins < 10 ? '0' + mins : '' + mins;
    var ss = secs < 10 ? '0' + secs : '' + secs;
    if (!withTenth) return mm + ':' + ss;
    var tenth = Math.floor((safe - whole) * 10 + 1e-6);
    if (tenth >= 10) {
      return formatTime(whole + 1, true);
    }
    return mm + ':' + ss + '.' + tenth;
  }

  function pickText(val) {
    if (typeof val === 'string') return val.trim();
    if (val && typeof val === 'object') {
      var cand = val.zh || val.label || val.name || val.title || val.text;
      if (typeof cand === 'string') return cand.trim();
    }
    return '';
  }

  function formatPlayedAt(val) {
    if (val == null || val === '') return '';
    if (typeof val === 'number' && Number.isFinite(val)) {
      var ms = val > 1e11 ? val : val * 1000;
      var dNum = new Date(ms);
      if (!isNaN(dNum.getTime())) return formatDateObj(dNum);
      return '';
    }
    if (typeof val === 'string') {
      var trimmed = val.trim();
      if (/^\d{4}-\d{2}-\d{2}T/.test(trimmed)) {
        var dIso = new Date(trimmed);
        if (!isNaN(dIso.getTime())) return formatDateObj(dIso);
      }
      return trimmed;
    }
    return '';
  }

  function formatDateObj(d) {
    var pad = function (n) { return n < 10 ? '0' + n : '' + n; };
    return (
      d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) +
      ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes())
    );
  }

  function createSvg(paths, size) {
    var svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('viewBox', '0 0 16 16');
    svg.setAttribute('width', String(size || 13));
    svg.setAttribute('height', String(size || 13));
    svg.setAttribute('fill', 'none');
    svg.setAttribute('aria-hidden', 'true');
    for (var i = 0; i < paths.length; i++) {
      var spec = paths[i];
      var el = document.createElementNS(SVG_NS, spec.tag || 'path');
      var keys = Object.keys(spec);
      for (var k = 0; k < keys.length; k++) {
        var key = keys[k];
        if (key !== 'tag') el.setAttribute(key, spec[key]);
      }
      svg.appendChild(el);
    }
    return svg;
  }

  function splatIcon(kind, species) {
    var icon = document.createElement('span');
    var shape = species === 'squid' || species === 'octopus' ? species : (kind === 'death' ? 'octopus' : 'squid');
    icon.className = 'kd-decal ' + shape;
    icon.setAttribute('aria-hidden', 'true');
    return icon;
  }

  function createKindIcon(kindType, species) {
    if (kindType === 'kill' || kindType === 'death') {
      return splatIcon(kindType, species);
    }
    if (kindType === 'wipe_enemy' || kindType === 'wipe_ally') {
      return createSvg([
        { d: 'M8 2l1.7 4.3L14 8l-4.3 1.7L8 14l-1.7-4.3L2 8l4.3-1.7L8 2Z', stroke: 'currentColor', 'stroke-width': '1.35', 'stroke-linejoin': 'round' }
      ], 12);
    }
    if (kindType === 'env') {
      return createSvg([
        { d: 'M8 2.8L13.6 12.6H2.4L8 2.8Z', stroke: 'currentColor', 'stroke-width': '1.4', 'stroke-linejoin': 'round' },
        { d: 'M8 6.8v2.6', stroke: 'currentColor', 'stroke-width': '1.4', 'stroke-linecap': 'round' }
      ], 12);
    }
    return createSvg([
      { tag: 'circle', cx: '8', cy: '8', r: '3.2', stroke: 'currentColor', 'stroke-width': '1.5' }
    ], 12);
  }

  function classifyEventKind(ev) {
    if (!ev) return 'other';
    var k = String(ev.kind || '').toLowerCase();
    if (k === 'wipe_enemy' || k === 'wipeout_enemy' || k === 'enemy_wipe') return 'wipe_enemy';
    if (k === 'wipe_ally' || k === 'wipeout_ally' || k === 'ally_wipe') return 'wipe_ally';
    if (ev.environment || k === 'environment' || k === 'fall' || k === 'hazard') return 'env';
    if (k === 'kill' || k === 'splat' || k === 'ko') return 'kill';
    if (k === 'death' || k === 'killed' || k === 'splatted') return 'death';
    return 'other';
  }

  function kindDisplayLabel(kindType, ev) {
    if (kindType === 'kill') return '我击倒';
    if (kindType === 'death') return '我被击倒';
    if (kindType === 'wipe_enemy') return '敌方团灭';
    if (kindType === 'wipe_ally') return '我方团灭';
    if (kindType === 'env') return '环境 / 坠落';
    return ev && ev.kind ? String(ev.kind) : '对局事件';
  }

  /* 从真实 window.battleMatch 与 model 中提取头部摘要，绝不编造缺失项 */
  function extractMatchMeta(raw, model) {
    var root = raw && typeof raw === 'object' ? raw : {};
    var sub = (root.meta && typeof root.meta === 'object' && root.meta) ||
      (root.match && typeof root.match === 'object' && root.match) ||
      (root.summary && typeof root.summary === 'object' && root.summary) ||
      {};
    var pickField = function () {
      for (var i = 0; i < arguments.length; i++) {
        var k = arguments[i];
        if (root[k] != null && root[k] !== '') return root[k];
        if (sub[k] != null && sub[k] !== '') return sub[k];
      }
      return null;
    };

    var meta = {
      resultLabel: '',
      resultTone: 'neutral',
      score: '',
      stage: '',
      rule: '',
      date: '',
      shortId: (model && model.shortId) || pickText(pickField('shortId', 'short_id')) || ''
    };

    var resRaw = pickField('result', 'judgement', 'outcome', 'win');
    if (typeof resRaw === 'boolean') {
      meta.resultLabel = resRaw ? '胜利' : '败北';
      meta.resultTone = resRaw ? 'win' : 'lose';
    } else if (typeof resRaw === 'string' && resRaw.trim()) {
      var up = resRaw.trim().toUpperCase();
      if (up === 'WIN' || up === 'VICTORY' || up === 'W' || up === '胜' || up === '胜利') {
        meta.resultLabel = '胜利';
        meta.resultTone = 'win';
      } else if (up === 'LOSE' || up === 'LOSS' || up === 'DEFEAT' || up === 'L' || up === '负' || up === '败' || up === '败北') {
        meta.resultLabel = '败北';
        meta.resultTone = 'lose';
      } else {
        meta.resultLabel = resRaw.trim();
        meta.resultTone = 'neutral';
      }
    }

    var scoreRaw = pickField('score', 'scoreText', 'scoreLabel', 'scores');
    if (typeof scoreRaw === 'string' && scoreRaw.trim()) {
      meta.score = scoreRaw.trim();
    } else if (Array.isArray(scoreRaw) && scoreRaw.length >= 2 && scoreRaw[0] != null && scoreRaw[1] != null) {
      meta.score = scoreRaw[0] + ' - ' + scoreRaw[1];
    } else if (scoreRaw && typeof scoreRaw === 'object') {
      if (typeof scoreRaw.text === 'string' && scoreRaw.text.trim()) {
        meta.score = scoreRaw.text.trim();
      } else if (typeof scoreRaw.label === 'string' && scoreRaw.label.trim()) {
        meta.score = scoreRaw.label.trim();
      } else {
        var a = scoreRaw.ally != null ? scoreRaw.ally : scoreRaw.self != null ? scoreRaw.self : scoreRaw.my != null ? scoreRaw.my : scoreRaw.our != null ? scoreRaw.our : scoreRaw.us != null ? scoreRaw.us : scoreRaw.team;
        var b = scoreRaw.enemy != null ? scoreRaw.enemy : scoreRaw.opponent != null ? scoreRaw.opponent : scoreRaw.their != null ? scoreRaw.their : scoreRaw.them;
        if (a != null && b != null) {
          var unit = typeof scoreRaw.unit === 'string' ? scoreRaw.unit : '';
          meta.score = a + unit + ' - ' + b + unit;
        }
      }
    } else {
      var allyScore = pickField('allyScore', 'myScore', 'selfScore');
      var enemyScore = pickField('enemyScore', 'opponentScore');
      if (allyScore != null && enemyScore != null) {
        meta.score = allyScore + ' - ' + enemyScore;
      }
    }

    meta.stage = pickText(pickField('stage', 'map', 'stageName', 'stage_name', 'arena'));
    meta.rule = pickText(pickField('rule', 'mode', 'ruleName', 'modeName', 'rule_name'));
    meta.date = formatPlayedAt(pickField('playedAt', 'played_at', 'date', 'startedAt', 'started_at', 'timestamp', 'time', 'createdAt'));

    return meta;
  }

  /* ---------- 主初始化 ---------- */

  function init() {
    var dom = {
      root: document.documentElement,
      comparison: document.querySelector('[data-action="open-index"]'),
      stageCard: document.getElementById('stage-card'),
      paletteButton: document.getElementById('btn-lane-palette'),
      stageHost: document.getElementById('comet-stage-host'),
      stageEmpty: document.getElementById('stage-empty'),
      matchMeta: document.getElementById('match-meta'),
      selfSummary: document.getElementById('self-summary'),
      selfName: document.getElementById('self-name'),
      selfWeapon: document.getElementById('self-weapon'),
      selfKd: document.getElementById('self-kd'),
      rankedScoreboard: document.getElementById('ranked-scoreboard'),
      scoreSideAlly: document.getElementById('score-side-ally'),
      scoreAllyCount: document.getElementById('score-ally-count'),
      scoreAllyPenalty: document.getElementById('score-ally-penalty'),
      scoreSideEnemy: document.getElementById('score-side-enemy'),
      scoreEnemyCount: document.getElementById('score-enemy-count'),
      scoreEnemyPenalty: document.getElementById('score-enemy-penalty'),
      btnViewport: document.getElementById('btn-viewport'),
      viewportLabel: document.getElementById('viewport-label'),
      btnTheme: document.getElementById('btn-theme'),
      themeLabel: document.getElementById('theme-label'),
      featuresRail: document.getElementById('features-rail'),
      stageFocusChip: document.getElementById('stage-focus-chip'),
      stageFocusText: document.getElementById('stage-focus-text'),
      playbackStatusText: document.getElementById('playback-status-text'),
      windowSpanLabel: document.getElementById('window-span-label'),
      overviewTrack: document.getElementById('overview-track'),
      overviewGrid: document.getElementById('overview-grid'),
      overviewGroups: document.getElementById('overview-groups'),
      overviewBracket: document.getElementById('overview-bracket'),
      overviewEvents: document.getElementById('overview-events'),
      overviewPlayhead: document.getElementById('overview-playhead'),
      btnReplay: document.getElementById('btn-replay'),
      btnReplayLabel: document.getElementById('btn-replay-label'),
      btnPlay: document.getElementById('btn-play'),
      btnPlayLabel: document.getElementById('btn-play-label'),
      btnPrevEvent: document.getElementById('btn-prev-event'),
      btnNextEvent: document.getElementById('btn-next-event'),
      eventCounter: document.getElementById('event-counter'),
      btnViewLocal: document.getElementById('btn-view-local'),
      btnViewFull: document.getElementById('btn-view-full'),
      timeCurrent: document.getElementById('time-current'),
      timeTotal: document.getElementById('time-total'),
      btnClearFocus: document.getElementById('btn-clear-focus'),
      matchupsGrid: document.getElementById('matchups-grid'),
      inspectorSection: document.getElementById('inspector-section'),
      encounterLabel: document.getElementById('encounter-label'),
      encounterSpan: document.getElementById('encounter-span'),
      encounterFlags: document.getElementById('encounter-flags'),
      encounterNote: document.getElementById('encounter-note'),
      encounterEvents: document.getElementById('encounter-events'),
      detailTime: document.getElementById('detail-time'),
      detailKind: document.getElementById('detail-kind'),
      detailTags: document.getElementById('detail-tags'),
      detailLabel: document.getElementById('detail-label'),
      detailAttribution: document.getElementById('detail-attribution'),
      inspectorMedia: document.getElementById('inspector-media'),
      mediaModal: document.getElementById('media-modal'),
      speedButtons: Array.prototype.slice.call(document.querySelectorAll('[data-action="set-speed"]'))
    };

    if (!window.CometModel || typeof window.CometModel.create !== 'function' || !window.battleMatch) {
      if (dom.stageEmpty) {
        dom.stageEmpty.hidden = false;
        dom.stageEmpty.textContent = '对战分析室尚无可显示的对局数据。';
      }
      return;
    }

    var model;
    try {
      model = window.CometModel.create(window.battleMatch);
    } catch (err) {
      if (dom.stageEmpty) {
        dom.stageEmpty.hidden = false;
        dom.stageEmpty.textContent = '对局数据解析失败：' + (err && err.message ? err.message : String(err));
      }
      return;
    }

    var scoreTimeline = model.scoreTimeline ||
      (window.CometScore && typeof window.CometScore.normalizeTimeline === 'function'
        ? window.CometScore.normalizeTimeline(window.battleMatch)
        : null);

    var duration = Number.isFinite(model.duration) && model.duration > 0 ? model.duration : 180;
    var lanes = Array.isArray(model.lanes) ? model.lanes : [];
    var selfLane = model.self || lanes[0] || { id: 'self', label: '本人', weapon: '', kills: 0, deaths: 0, tags: [] };
    var allOpponents = Array.isArray(model.opponents) ? model.opponents : lanes.slice(1, 5);
    var orderedEvents = Array.isArray(model.events) ? model.events.slice() : [];
    var groups = Array.isArray(model.groups) ? model.groups : [];
    var features = Array.isArray(model.features) ? model.features : [];

    /* 识别宿主真实提供的玩家槽位，避免在空房中编造虚假对手或本人摘要 */
    var suppliedLaneIds = new Set();
    var rawLanesInput = window.battleMatch && Array.isArray(window.battleMatch.lanes) ? window.battleMatch.lanes : [];
    var canonicalLaneIds = ['self', 'enemy-1', 'enemy-2', 'enemy-3', 'enemy-4'];
    var rawMatchedIds = new Set();
    for (var rli = 0; rli < rawLanesInput.length; rli++) {
      var rLane = rawLanesInput[rli];
      if (!rLane || typeof rLane !== 'object') continue;
      var rLid = typeof rLane.id === 'string' && rLane.id.trim()
        ? rLane.id.trim()
        : (typeof rLane.slot === 'string' && rLane.slot.trim() ? rLane.slot.trim() : '');
      if (rLid && canonicalLaneIds.indexOf(rLid) >= 0) {
        suppliedLaneIds.add(rLid);
        rawMatchedIds.add(rLid);
      }
    }
    var nextSuppliedEnemy = 1;
    for (var rlj = 0; rlj < rawLanesInput.length; rlj++) {
      var rLane2 = rawLanesInput[rlj];
      if (!rLane2 || typeof rLane2 !== 'object') continue;
      var rLid2 = typeof rLane2.id === 'string' && rLane2.id.trim() ? rLane2.id.trim() : '';
      if (rLid2 && rawMatchedIds.has(rLid2)) continue;
      var targetCanon = (rlj === 0 || rLane2.isSelf || rLane2.role === 'self') && !suppliedLaneIds.has('self')
        ? 'self'
        : (nextSuppliedEnemy <= 4 ? 'enemy-' + nextSuppliedEnemy++ : null);
      if (targetCanon) {
        suppliedLaneIds.add(targetCanon);
        if (rLid2) rawMatchedIds.add(rLid2);
      }
    }

    var opponents = [];
    for (var aoi = 0; aoi < allOpponents.length; aoi++) {
      var candOpp = allOpponents[aoi];
      if (!candOpp || !candOpp.id) continue;
      var hasEvidence = suppliedLaneIds.has(candOpp.id) ||
        (Number.isFinite(candOpp.kills) && candOpp.kills > 0) ||
        (Number.isFinite(candOpp.deaths) && candOpp.deaths > 0) ||
        Boolean(candOpp.weapon) ||
        Boolean(candOpp.weaponIcon) ||
        Boolean(candOpp.portraitIcon) ||
        (Array.isArray(candOpp.badges) && candOpp.badges.length > 0) ||
        (Array.isArray(candOpp.tags) && candOpp.tags.length > 0);
      if (hasEvidence) {
        opponents.push(candOpp);
      }
    }

    /* 索引映射：保证按真实 event.index 与顺序精准定位 */
    var laneById = new Map();
    var slotById = new Map();
    var opponentIdSet = new Set();
    var slotNames = ['self', 'enemy-1', 'enemy-2', 'enemy-3', 'enemy-4'];

    for (var li = 0; li < lanes.length; li++) {
      var ln = lanes[li];
      if (!ln || !ln.id) continue;
      laneById.set(ln.id, ln);
      slotById.set(ln.id, slotNames[li] || ln.id);
    }
    for (var oi = 0; oi < opponents.length; oi++) {
      if (opponents[oi] && opponents[oi].id) {
        opponentIdSet.add(opponents[oi].id);
        if (!slotById.has(opponents[oi].id)) {
          slotById.set(opponents[oi].id, 'enemy-' + (oi + 1));
        }
      }
    }

    var eventByIndex = new Map();
    var posByIndex = new Map();
    for (var ei = 0; ei < orderedEvents.length; ei++) {
      var evObj = orderedEvents[ei];
      var key = typeof evObj.index === 'number' ? evObj.index : ei;
      eventByIndex.set(key, evObj);
      posByIndex.set(key, ei);
    }

    var featureByEvent = new Map();
    for (var fi = 0; fi < features.length; fi++) {
      if (features[fi] && typeof features[fi].event === 'number' && !featureByEvent.has(features[fi].event)) {
        featureByEvent.set(features[fi].event, features[fi]);
      }
    }

    // The navigator and playback clock share exactly the same event list for each opponent.
    var eventsByOpponent = new Map();
    var clocksByFocus = new Map();

    function isValidEventIndex(idx) {
      return typeof idx === 'number' && Number.isInteger(idx) && idx >= 0 && eventByIndex.has(idx);
    }

    function getEvent(idx) {
      if (!isValidEventIndex(idx)) return null;
      return eventByIndex.get(idx) || null;
    }

    function getRealOpponent(ev) {
      if (!ev || ev.environment) return null;
      var k = classifyEventKind(ev);
      if (k === 'wipe_enemy' || k === 'wipe_ally' || k === 'env') return null;
      if (!ev.opponent || !opponentIdSet.has(ev.opponent)) return null;
      return laneById.get(ev.opponent) || null;
    }

    function isEventEligible(ev, focusId) {
      if (!ev) return false;
      if (!focusId) return true;
      var opp = getRealOpponent(ev);
      return Boolean(opp && opp.id === focusId);
    }

    function getEligibleEvents(focusId) {
      var fid = focusId !== undefined ? focusId : state.focus;
      if (!fid) return orderedEvents;
      if (!eventsByOpponent.has(fid)) {
        eventsByOpponent.set(fid, orderedEvents.filter(function (ev) {
          return isEventEligible(ev, fid);
        }));
      }
      return eventsByOpponent.get(fid);
    }

    function clockForFocus(focusId) {
      if (!clocksByFocus.has(focusId)) {
        clocksByFocus.set(focusId, window.CometPlayback.createClock(getEligibleEvents(focusId), duration));
      }
      return clocksByFocus.get(focusId);
    }

    function findEligiblePosition(eligible, eventIndex) {
      if (!isValidEventIndex(eventIndex) || !eligible || eligible.length === 0) return -1;
      for (var i = 0; i < eligible.length; i++) {
        if (eligible[i].index === eventIndex) return i;
      }
      return -1;
    }

    function getSlotForEvent(ev) {
      var opp = getRealOpponent(ev);
      if (opp) return slotById.get(opp.id) || 'neutral';
      var k = classifyEventKind(ev);
      if (k === 'kill') return 'self';
      return 'neutral';
    }

    function getGroupFor(eventIndex) {
      if (!isValidEventIndex(eventIndex)) return null;
      if (typeof model.groupForEvent === 'function') {
        try {
          return model.groupForEvent(eventIndex) || null;
        } catch (_e) {
          /* fallback below */
        }
      }
      for (var gi = 0; gi < groups.length; gi++) {
        var g = groups[gi];
        if (g && Array.isArray(g.events)) {
          for (var j = 0; j < g.events.length; j++) {
            if (g.events[j] && g.events[j].index === eventIndex) return g;
          }
        }
      }
      return null;
    }

    function getFilteredGroupEvents(ev, group, focusId) {
      if (!ev) return [];
      var fid = focusId !== undefined ? focusId : state.focus;
      var base = group && Array.isArray(group.events) && group.events.length > 0 ? group.events : [ev];
      if (!fid) return base;
      var filtered = [];
      for (var i = 0; i < base.length; i++) {
        if (isEventEligible(base[i], fid)) filtered.push(base[i]);
      }
      if (filtered.length === 0 && isEventEligible(ev, fid)) {
        filtered.push(ev);
      }
      return filtered;
    }

    function getWindowFor(eventIndex, focusIdOverride) {
      var ev = getEvent(eventIndex);
      var fid = focusIdOverride !== undefined ? focusIdOverride : state.focus;
      if (ev && fid) {
        var filteredGroup = getFilteredGroupEvents(ev, getGroupFor(eventIndex), fid);
        var fFirst = filteredGroup.length > 0 ? filteredGroup[0].at : ev.at;
        var fLast = filteredGroup.length > 0 ? filteredGroup[filteredGroup.length - 1].at : ev.at;
        var gStart = Math.max(0, fFirst - (filteredGroup.length > 1 ? 2.5 : 1.65));
        var gEnd = Math.min(duration, fLast + 1.9);
        var fSpan = Math.min(duration, Math.max(7.5, gEnd - gStart + 2.6));
        var fStart = clamp((gStart + gEnd - fSpan) * 0.5, 0, Math.max(0, duration - fSpan));
        return {
          start: fStart,
          end: clamp(fStart + fSpan, Math.min(duration, fStart + 2), duration)
        };
      }
      if (typeof model.windowForEvent === 'function' && isValidEventIndex(eventIndex)) {
        try {
          var w = model.windowForEvent(eventIndex);
          if (w && Number.isFinite(w.start) && Number.isFinite(w.end) && w.end > w.start) {
            return {
              start: clamp(w.start, 0, duration),
              end: clamp(w.end, 0, duration)
            };
          }
        } catch (_e) {
          /* fallback below */
        }
      }
      var center = ev ? ev.at : duration * 0.5;
      var half = 9;
      var s = clamp(center - half, 0, Math.max(0, duration - half * 2));
      var e = clamp(s + half * 2, Math.min(duration, s + 2), duration);
      return { start: s, end: e };
    }

    function findDefaultEventIndex(focusId) {
      var fid = focusId !== undefined ? focusId : null;
      for (var fi = 0; fi < features.length; fi++) {
        var feat = features[fi];
        if (feat && isValidEventIndex(feat.event) && isEventEligible(getEvent(feat.event), fid)) {
          return feat.event;
        }
      }
      if (isValidEventIndex(model.initialIndex) && isEventEligible(getEvent(model.initialIndex), fid)) {
        return model.initialIndex;
      }
      var eligible = getEligibleEvents(fid);
      if (eligible.length > 0) {
        return eligible[0].index;
      }
      return -1;
    }

    /* ---------- 解析宿主会话、URL 查询参数与系统偏好 ---------- */

    function readLiveSession() {
      var s = window.SplaRoomSession;
      return s && typeof s === 'object' ? s : null;
    }

    var params = new URLSearchParams(window.location.search);
    var initSession = readLiveSession();
    const paletteMatch = initSession?.matchId || window.battleMatch?.match_id || model.shortId;
    const paletteKey = paletteMatch ? 'SplaReplay.lanePalette.' + paletteMatch : null;
    let initialPalette = 0;
    try {
      const stored = paletteKey && Number(window.localStorage.getItem(paletteKey));
      if (Number.isInteger(stored) && stored >= 0 && stored < 5) initialPalette = stored;
    } catch { /* Storage may be unavailable in a private embedded view. */ }
    var themeParam = params.get('theme');
    var initialDark = initSession && typeof initSession.dark === 'boolean'
      ? initSession.dark
      : (themeParam === 'light' ? false : true);
    var hasInitialPositionMs = Boolean(
      initSession &&
      initSession.positionMs !== null &&
      initSession.positionMs !== undefined &&
      initSession.positionMs !== '' &&
      typeof initSession.positionMs !== 'boolean' &&
      Number.isFinite(Number(initSession.positionMs))
    );
    var initialPositionSec = hasInitialPositionMs
      ? clamp(Number(initSession.positionMs) / 1000, 0, duration)
      : null;

    var viewParam = params.get('view');
    var returnStyle = ['duel', 'tide', 'orbit', 'film'].includes(params.get('from')) ? params.get('from') : 'orbit';
    var initialViewMode = viewParam === 'full' ? 'full' : 'local';
    var focusParam = params.get('focus');
    var initialFocus = focusParam && opponentIdSet.has(focusParam) ? focusParam : null;
    var vpParam = params.get('viewport');
    var initialNarrow = vpParam === 'narrow' || vpParam === '390';

    var initialEventIndex = findDefaultEventIndex(initialFocus);
    var hasExplicitEventParam = false;
    var eventParam = params.get('event');
    if (eventParam !== null && eventParam !== '') {
      var parsedEvent = Number(eventParam);
      if (isValidEventIndex(parsedEvent) && isEventEligible(getEvent(parsedEvent), initialFocus)) {
        initialEventIndex = parsedEvent;
        hasExplicitEventParam = true;
      }
    }

    var reducedQuery = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
    var initialReduced = Boolean(reducedQuery && reducedQuery.matches);

    /* ---------- 集中状态 ---------- */

    var state = {
      dark: initialDark,
      palette: initialPalette,
      reduced: initialReduced,
      visuals: initSession && initSession.visuals || {style: 'ink', rings: 2, sparks: 2, shake: 1},
      viewportNarrow: initialNarrow,
      viewMode: initialViewMode,
      rush: 0,
      start: 0,
      end: duration,
      time: 0,
      selected: initialEventIndex,
      focus: initialFocus,
      playing: false,
      speed: 1,
      originalSpeed: false,
      effectiveRate: 1,
      stopAt: null,
      replayKind: null,
      playheadEventIndex: -1
    };

    var lastLocalSpan = Math.min(duration, 18);
    var localFollowOffset = null;

    /* 缓存上一次已同步的结构状态，确保只在结构变化时更新对应 DOM */
    var rendered = {
      dark: null,
      reduced: null,
      viewportNarrow: null,
      playKey: '',
      speed: null,
      viewMode: null,
      windowKey: '',
      bracketKey: '',
      focus: undefined,
      selected: undefined,
      selectionUiKey: '',
      groupKey: null,
      timeText: '',
      playheadPct: -1,
      playheadEventIndex: undefined,
      scoreKey: '',
      scoreboardInitialized: false,
      allyCountText: null,
      enemyCountText: null,
      allyPenaltyText: null,
      enemyPenaltyText: null
    };

    /* 缓存已构建的轻量节点引用 */
    var featureBtns = [];
    var featureEmptyEl = null;
    var opponentCards = new Map();
    var overviewTicks = [];
    var encounterEventPills = [];

    /* 宿主游标同步：所有用户定位/结束/暂停立即上报，播放期间约 10Hz 节流上报，始终读取实时 SplaRoomSession */
    var CURSOR_PLAYBACK_INTERVAL_MS = 100;
    var lastCursorEmitTs = 0;
    var lastCursorEmitMs = null;

    function nowPerfMs() {
      return window.performance && typeof window.performance.now === 'function'
        ? window.performance.now()
        : Date.now();
    }

    function dispatchReviewCursor(force, nowTs) {
      var posMs = Math.round(clamp(state.time, 0, duration) * 1000);
      var ts = typeof nowTs === 'number' && Number.isFinite(nowTs) ? nowTs : nowPerfMs();
      if (!force) {
        if (lastCursorEmitTs > 0 && (ts - lastCursorEmitTs) < CURSOR_PLAYBACK_INTERVAL_MS) {
          return;
        }
        if (lastCursorEmitMs === posMs && lastCursorEmitTs > 0) {
          return;
        }
      }
      lastCursorEmitTs = ts;
      lastCursorEmitMs = posMs;

      var sess = readLiveSession();
      var detail = {
        matchId: sess && sess.matchId !== undefined ? sess.matchId : '',
        generation: sess && sess.generation !== undefined ? String(sess.generation) : '',
        positionMs: posMs
      };
      try {
        window.dispatchEvent(new CustomEvent('spla-review-cursor', { detail: detail }));
      } catch (_err) {
        /* ignore in restricted hosts */
      }
    }

    function resetClockPacing() {
      state.effectiveRate = state.speed;
      state.rush = 0;
    }

    function advancePlaybackTime(curTime, dtReal, baseSpeed, limit, allowRush) {
      return clockForFocus(state.focus).advance(curTime, dtReal, baseSpeed, limit, allowRush);
    }

    function centerLocalWindowOn(targetSec) {
      var curSpan = state.viewMode === 'local' ? (state.end - state.start) : lastLocalSpan;
      var span = (Number.isFinite(curSpan) && curSpan >= 6 && curSpan < duration - 0.5)
        ? curSpan
        : Math.min(duration, lastLocalSpan >= 6 && lastLocalSpan < duration - 0.5 ? lastLocalSpan : 18);
      if (span >= duration - 0.05) {
        state.start = 0;
        state.end = duration;
        return;
      }
      var s = clamp(targetSec - span * 0.5, 0, Math.max(0, duration - span));
      var e = clamp(s + span, Math.min(duration, s + 2), duration);
      state.start = s;
      state.end = e;
      lastLocalSpan = e - s;
    }

    function syncSelectedNearTime(t) {
      var nearest = getEvent(findNearestEventIndex(t, state.focus));
      var current = getEvent(state.selected);
      // Keep the explicitly chosen event when a trade has two records at the same instant.
      if (!nearest || !current || !isEventEligible(current, state.focus) || current.at !== nearest.at) {
        state.selected = nearest ? nearest.index : -1;
      }
    }

    /* ---------- 构建一次性静态结构 ---------- */

    function buildHeader() {
      var meta = extractMatchMeta(window.battleMatch, model);
      if (dom.matchMeta) {
        dom.matchMeta.textContent = '';

        var pieces = [];
        if (meta.resultLabel) {
          var resEl = document.createElement('span');
          resEl.className = 'meta-result';
          resEl.setAttribute('data-tone', meta.resultTone);
          resEl.textContent = meta.resultLabel;
          pieces.push(resEl);
        }
        if (meta.score) {
          var scoreEl = document.createElement('span');
          scoreEl.className = 'meta-score';
          scoreEl.textContent = meta.score;
          pieces.push(scoreEl);
        }
        if (meta.rule) {
          var ruleEl = document.createElement('span');
          ruleEl.className = 'meta-item';
          ruleEl.textContent = meta.rule;
          pieces.push(ruleEl);
        }
        if (meta.stage) {
          var stageEl = document.createElement('span');
          stageEl.className = 'meta-item';
          stageEl.textContent = meta.stage;
          pieces.push(stageEl);
        }
        if (meta.date) {
          var dateEl = document.createElement('span');
          dateEl.className = 'meta-item';
          dateEl.textContent = meta.date;
          pieces.push(dateEl);
        }
        if (meta.shortId) {
          var idEl = document.createElement('span');
          idEl.className = 'meta-id';
          idEl.textContent = '#' + meta.shortId;
          pieces.push(idEl);
        }

        if (pieces.length === 0 || (pieces.length === 1 && pieces[0].className === 'meta-id')) {
          var fallback = document.createElement('span');
          fallback.className = 'match-title-fallback';
          fallback.textContent = '对战分析室';
          dom.matchMeta.appendChild(fallback);
        }
        for (var i = 0; i < pieces.length; i++) {
          if (i > 0 && pieces[i].className === 'meta-item' && pieces[i - 1].className === 'meta-item') {
            var dot = document.createElement('span');
            dot.className = 'meta-dot';
            dot.setAttribute('aria-hidden', 'true');
            dom.matchMeta.appendChild(dot);
          }
          dom.matchMeta.appendChild(pieces[i]);
        }
      }

      /* 本人整局摘要（仅在存在真实本人数据或击倒记录时展示） */
      if (dom.selfSummary && selfLane) {
        var sk = Number.isFinite(selfLane.kills) ? selfLane.kills : 0;
        var sd = Number.isFinite(selfLane.deaths) ? selfLane.deaths : 0;
        var hasSelfData = suppliedLaneIds.has('self') || sk > 0 || sd > 0 || Boolean(selfLane.weapon);
        dom.selfSummary.hidden = !hasSelfData;
        if (hasSelfData) {
          if (selfLane.portraitIcon && !dom.selfSummary.querySelector('.self-portrait')) {
            const portrait = document.createElement('img');
            portrait.className = 'opp-portrait self-portrait';
            portrait.alt = '';
            portrait.src = selfLane.portraitIcon;
            portrait.addEventListener('error', () => portrait.remove());
            dom.selfSummary.insertBefore(portrait, dom.selfName);
          }
          if (dom.selfName) dom.selfName.textContent = selfLane.label || '本人';
          if (dom.selfWeapon) {
            dom.selfWeapon.textContent = selfLane.weapon || '';
            dom.selfWeapon.hidden = !selfLane.weapon;
          }
          if (dom.selfKd) dom.selfKd.textContent = '我击倒 ' + sk + ' · 我被击倒 ' + sd;
        }
      }
    }

    function syncParticipantColors() {
      const style = state.visuals?.style === 'ink' ? 'ink' : 'comet';
      const colors = window.CometScene?.getLaneColors?.(state.dark, style, state.palette);
      if (!colors) return;
      dom.root.dataset.trackStyle = style;
      dom.root.style.setProperty('--score-self-color', colors[0]);
      // Markers, opponent cards, weapon plates and the chart share each participant's ink.
      colors.forEach((color, index) => {
        const slot = '--c-' + (index === 0 ? 'self' : 'enemy-' + index);
        for (const [suffix, percent] of [['', 100], ['-soft', 13], ['-border', 42], ['-glow', 20]]) {
          dom.root.style.setProperty(slot + suffix, percent === 100 ? color : `color-mix(in srgb, ${color} ${percent}%, transparent)`);
        }
      });
    }

    function buildScoreboard() {
      if (!dom.rankedScoreboard) return;
      if (!scoreTimeline || !scoreTimeline.ranked) {
        dom.rankedScoreboard.hidden = true;
        dom.rankedScoreboard.setAttribute('data-mode', '');
        return;
      }
      dom.rankedScoreboard.hidden = false;
      dom.rankedScoreboard.setAttribute('data-mode', scoreTimeline.mode || '');
      dom.rankedScoreboard.setAttribute('aria-label', (scoreTimeline.modeFullLabel || '真格') + '实时剩余计数');
    }

    function buildFeaturesRail() {
      if (!dom.featuresRail) return;
      dom.featuresRail.textContent = '';
      featureBtns = [];
      featureEmptyEl = document.createElement('span');
      featureEmptyEl.className = 'overview-title';
      featureEmptyEl.hidden = true;
      dom.featuresRail.appendChild(featureEmptyEl);

      for (var i = 0; i < features.length; i++) {
        var feat = features[i];
        var ev = getEvent(feat.event);
        if (!ev) continue;
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'feature-chip';
        btn.setAttribute('data-action', 'select-feature');
        btn.setAttribute('data-event', String(feat.event));
        btn.setAttribute('aria-pressed', 'false');
        if (feat.detail) btn.title = feat.detail;

        var titleSpan = document.createElement('span');
        titleSpan.textContent = feat.title || '关键交锋';
        btn.appendChild(titleSpan);

        var tSpan = document.createElement('span');
        tSpan.className = 'feature-chip-time';
        tSpan.textContent = formatTime(ev.at, true);
        btn.appendChild(tSpan);

        dom.featuresRail.appendChild(btn);
        featureBtns.push({ el: btn, eventIndex: feat.event, event: ev, group: getGroupFor(feat.event) });
      }
    }

    function renderOverviewGroups(focusId) {
      if (!dom.overviewGroups) return;
      dom.overviewGroups.textContent = '';
      for (var gi = 0; gi < groups.length; gi++) {
        var g = groups[gi];
        if (!g || !Array.isArray(g.events) || g.events.length === 0) continue;
        var matching = [];
        for (var j = 0; j < g.events.length; j++) {
          if (isEventEligible(g.events[j], focusId)) {
            matching.push(g.events[j]);
          }
        }
        if (matching.length === 0) continue;
        var firstAt = focusId ? matching[0].at : g.firstAt;
        var lastAt = focusId ? matching[matching.length - 1].at : g.lastAt;
        var leftPct = clamp((firstAt / duration) * 100, 0, 100);
        var rightPct = clamp((lastAt / duration) * 100, leftPct, 100);
        var band = document.createElement('span');
        band.className = 'overview-group-band';
        band.style.left = leftPct.toFixed(3) + '%';
        band.style.width = Math.max(0.45, rightPct - leftPct).toFixed(3) + '%';
        dom.overviewGroups.appendChild(band);
      }
    }

    function buildOverviewTimeline() {
      if (dom.overviewGrid) dom.overviewGrid.textContent = '';
      if (dom.overviewGroups) dom.overviewGroups.textContent = '';
      if (dom.overviewEvents) dom.overviewEvents.textContent = '';
      overviewTicks = [];
      if (dom.overviewTrack) {
        dom.overviewTrack.setAttribute('aria-valuemax', String(Math.round(duration * 10) / 10));
      }
      if (dom.timeTotal) dom.timeTotal.textContent = formatTime(duration, false);

      /* 整局分钟/半分钟参考刻度线，方便阅读无交手平行段与节奏 */
      var gridStep = duration > 240 ? 60 : 30;
      if (dom.overviewGrid) {
        for (var sec = gridStep; sec < duration - 8; sec += gridStep) {
          var mark = document.createElement('span');
          mark.className = 'overview-grid-mark';
          mark.style.left = ((sec / duration) * 100).toFixed(3) + '%';
          if (sec % 60 === 0) {
            var lbl = document.createElement('span');
            lbl.className = 'overview-grid-label';
            lbl.textContent = formatTime(sec, false);
            mark.appendChild(lbl);
          }
          dom.overviewGrid.appendChild(mark);
        }
      }

      /* 交锋段落底带（按聚焦状态过滤，不侵占其他对手时间线） */
      renderOverviewGroups(state.focus);

      /* 全部真实事件刻度点 */
      if (dom.overviewEvents) {
        for (var i = 0; i < orderedEvents.length; i++) {
          var ev = orderedEvents[i];
          var kindType = classifyEventKind(ev);
          var opp = getRealOpponent(ev);
          var tick = document.createElement('span');
          var cls = 'overview-tick';
          if (kindType === 'kill') cls += ' is-kill';
          else if (kindType === 'death') cls += ' is-death';
          else if (kindType === 'wipe_enemy' || kindType === 'wipe_ally') cls += ' is-wipe';
          else cls += ' is-neutral';

          if (featureByEvent.has(ev.index)) cls += ' is-feature';

          tick.className = cls;
          tick.setAttribute('data-slot', getSlotForEvent(ev));
          tick.style.left = clamp((ev.at / duration) * 100, 0.3, 99.7).toFixed(3) + '%';
          dom.overviewEvents.appendChild(tick);

          overviewTicks.push({
            el: tick,
            eventIndex: ev.index,
            event: ev,
            opponentId: opp ? opp.id : null
          });
        }
      }
    }

    function matchupTally(count, caption, side, species) {
      var cell = document.createElement('div');
      cell.className = 'kd-side kd-side-' + side;
      cell.title = caption + ' ' + count + ' · ' + ({ squid: '鱿鱼', octopus: '章鱼' }[species] || '形态未识别');
      var heading = document.createElement('div');
      heading.className = 'kd-heading';
      var label = document.createElement('span');
      label.className = 'kd-caption';
      label.textContent = caption;
      var value = document.createElement('strong');
      value.className = 'kd-val';
      value.textContent = String(count);
      heading.append(label, value);

      var marks = document.createElement('div');
      marks.className = 'kd-stencils';
      marks.setAttribute('aria-hidden', 'true');
      function wing(count, multiple) {
        var formation = document.createElement('span');
        formation.className = 'kd-wing';
        for (var i = 0; i < count; i++) {
          formation.appendChild(splatIcon(side, species));
        }
        if (multiple > 1) {
          var multiplier = document.createElement('span');
          multiplier.className = 'kd-multiplier';
          multiplier.textContent = '×' + multiple;
          formation.appendChild(multiplier);
        }
        marks.appendChild(formation);
      }
      if (count === 0) {
        marks.classList.add('is-empty');
      } else if (count <= 10) {
        wing(Math.min(count, 5), 1);
        if (count > 5) wing(count - 5, 1);
      } else {
        // Each complete five-mark formation repeats as a unit; the number above stays exact.
        wing(5, Math.floor(count / 5));
        if (count % 5) wing(count % 5, 1);
      }
      cell.append(heading, marks);
      return cell;
    }

    function buildOpponentCards() {
      if (!dom.matchupsGrid) return;
      dom.matchupsGrid.textContent = '';
      opponentCards.clear();

      if (opponents.length === 0) {
        var emptyNote = document.createElement('div');
        emptyNote.className = 'matchups-empty';
        emptyNote.textContent = '本局暂无对手对位记录';
        dom.matchupsGrid.appendChild(emptyNote);
        return;
      }

      for (var oi = 0; oi < opponents.length; oi++) {
        var opp = opponents[oi];
        if (!opp) continue;
        var slot = slotById.get(opp.id) || 'enemy-' + (oi + 1);
        var kills = Number.isFinite(opp.kills) ? opp.kills : 0;
        var deaths = Number.isFinite(opp.deaths) ? opp.deaths : 0;
        var tags = Array.isArray(opp.tags) ? opp.tags : [];
        var weaponIcon = typeof opp.weaponIcon === 'string' && opp.weaponIcon.trim() ? opp.weaponIcon.trim() : null;
        var badges = Array.isArray(opp.badges) ? opp.badges.slice(0, 3) : [];

        var card = document.createElement('article');
        card.className = 'opponent-card';
        card.setAttribute('data-opponent-id', opp.id);
        card.setAttribute('data-slot', slot);
        var select = document.createElement('button');
        select.type = 'button';
        select.className = 'opp-select';
        select.setAttribute('aria-pressed', 'false');
        select.setAttribute(
          'aria-label',
          '聚焦本人与对手 ' + (opp.label || opp.id) +
          (opp.weapon ? '（' + opp.weapon + '）' : '') +
          '，我击倒 ' + kills + ' 次，我被击倒 ' + deaths + ' 次'
        );
        card.appendChild(select);

        /* 右上角真实武器原图：仅在存在合法 weaponIcon 时呈现，绝不添加占位图标 */
        if (weaponIcon) {
          card.classList.add('has-weapon-icon');
          var weaponArt = document.createElement('span');
          weaponArt.className = 'opp-weapon-art';
          weaponArt.setAttribute('aria-hidden', 'true');
          var weaponImg = document.createElement('img');
          weaponImg.className = 'opp-weapon-img';
          weaponImg.alt = '';
          weaponImg.decoding = 'async';
          weaponImg.src = weaponIcon;
          (function (artNode, cardNode) {
            weaponImg.addEventListener('error', function () {
              if (artNode.parentNode) artNode.parentNode.removeChild(artNode);
              cardNode.classList.remove('has-weapon-icon');
            });
          })(weaponArt, card);
          weaponArt.appendChild(weaponImg);
          card.appendChild(weaponArt);
        }

        var head = document.createElement('div');
        head.className = 'opp-head';

        var ident = document.createElement('div');
        ident.className = 'opp-identity';

        var dot = document.createElement('span');
        dot.className = 'slot-dot';
        dot.setAttribute('aria-hidden', 'true');
        ident.appendChild(dot);

        var names = document.createElement('div');
        names.className = 'opp-names';

        var nameRow = document.createElement('div');
        nameRow.className = 'opp-name-row';

        if (opp.portraitIcon) {
          var portrait = document.createElement('img');
          portrait.className = 'opp-portrait';
          portrait.alt = '';
          portrait.src = opp.portraitIcon;
          portrait.addEventListener('error', (event) => event.currentTarget.remove());
          nameRow.appendChild(portrait);
        }

        var nameEl = document.createElement('span');
        nameEl.className = 'opp-name';
        nameEl.textContent = opp.label || opp.id;
        nameRow.appendChild(nameEl);

        /* 真实玩家徽章（0-3 枚）紧邻玩家名展示，绝无占位装饰 */
        if (badges.length > 0) {
          var badgesWrap = document.createElement('span');
          badgesWrap.className = 'opp-badges';
          badgesWrap.setAttribute('aria-label', '玩家徽章');
          for (var bi = 0; bi < badges.length; bi++) {
            var badge = badges[bi];
            if (!badge || typeof badge !== 'object') continue;
            var bIcon = typeof badge.icon === 'string' && badge.icon.trim() ? badge.icon.trim() : null;
            var bLabel = typeof badge.label === 'string' ? badge.label.trim() : '';
            if (bIcon) {
              var chip = document.createElement('span');
              chip.className = 'opp-badge-chip';
              chip.dataset.badgeName = bLabel || '对战徽章';
              chip.tabIndex = 0;
              chip.setAttribute('aria-label', chip.dataset.badgeName);
              var bImg = document.createElement('img');
              bImg.className = 'opp-badge-img';
              bImg.src = bIcon;
              bImg.alt = bLabel || '';
              bImg.decoding = 'async';
              (function (chipNode, wrapNode, fallbackLabel) {
                bImg.addEventListener('error', function () {
                  if (fallbackLabel) {
                    var txt = document.createElement('span');
                    txt.className = 'opp-badge-text';
                    txt.textContent = fallbackLabel;
                    txt.title = fallbackLabel;
                    if (chipNode.parentNode) chipNode.parentNode.replaceChild(txt, chipNode);
                  } else {
                    if (chipNode.parentNode) chipNode.parentNode.removeChild(chipNode);
                    if (wrapNode.childNodes.length === 0 && wrapNode.parentNode) {
                      wrapNode.parentNode.removeChild(wrapNode);
                    }
                  }
                });
              })(chip, badgesWrap, bLabel);
              chip.appendChild(bImg);
              badgesWrap.appendChild(chip);
            } else if (bLabel) {
              var bText = document.createElement('span');
              bText.className = 'opp-badge-chip unidentified-badge';
              bText.dataset.badgeName = bLabel;
              bText.setAttribute('aria-label', bLabel);
              bText.tabIndex = 0;
              bText.textContent = '?';
              badgesWrap.appendChild(bText);
            }
          }
          if (badgesWrap.childNodes.length > 0) {
            nameRow.appendChild(badgesWrap);
          }
        }

        names.appendChild(nameRow);

        if (opp.weapon) {
          var weaponEl = document.createElement('span');
          weaponEl.className = 'opp-weapon';
          weaponEl.textContent = opp.weapon;
          names.appendChild(weaponEl);
        }

        ident.appendChild(names);
        head.appendChild(ident);

        card.appendChild(head);

        /* 重点对手标签并列展示 */
        if (tags.length > 0) {
          var tagsWrap = document.createElement('div');
          tagsWrap.className = 'opp-tags';
          for (var ti = 0; ti < tags.length; ti++) {
            if (!tags[ti]) continue;
            var tagEl = document.createElement('span');
            tagEl.className = 'opp-tag';
            tagEl.textContent = tags[ti];
            var definition = document.createElement('span');
            definition.id = 'duel-tag-' + oi + '-' + ti;
            definition.hidden = true;
            definition.textContent = opp.tagHelp?.[tags[ti]] ||
              ('此组已确认你击倒对方 ' + kills + ' 次，对方击倒你 ' + deaths + ' 次。');
            tagEl.tabIndex = 0;
            tagEl.setAttribute('aria-describedby', definition.id);
            tagEl.dataset.tagHelp = definition.textContent;
            tagsWrap.appendChild(tagEl);
            tagsWrap.appendChild(definition);
          }
          if (tagsWrap.childNodes.length > 0) {
            card.appendChild(tagsWrap);
          }
        }

        var kdBlock = document.createElement('div');
        kdBlock.className = 'opp-kd-block';
        kdBlock.append(matchupTally(kills, '我击倒', 'kill', opp.species),
                       matchupTally(deaths, '我被击倒', 'death', selfLane.species));

        if (kills === 0 && deaths === 0) {
          var quiet = document.createElement('span');
          quiet.className = 'opp-quiet-note';
          quiet.textContent = '本局未产生直接击倒记录';
          kdBlock.appendChild(quiet);
        }

        card.appendChild(kdBlock);
        dom.matchupsGrid.appendChild(card);
        opponentCards.set(opp.id, card);
      }
    }

    /* ---------- 挂载核心星轨画布（CometScene） ---------- */

    var scene = null;
    var lastOpenedSourceIndex = -1;
    function openEventMedia(index, preview) {
      var ev = getEvent(index);
      var session = readLiveSession();
      if (!ev || !ev.mediaId || !session || !isEventEligible(ev, state.focus)) return false;
      var detail = {matchId: session.matchId, generation: session.generation, sourceIndex: ev.sourceIndex};
      if (preview && preview.rect) Object.assign(detail, preview);
      lastOpenedSourceIndex = ev.sourceIndex;
      window.dispatchEvent(new CustomEvent('spla-open-event-media', {detail: detail}));
      return true;
    }
    function openEventMediaFromNode(index, preview) {
      var resolved = (preview && preview.rect)
        ? preview
        : (stageMedia && typeof stageMedia.getPreviewForIndex === 'function'
            ? stageMedia.getPreviewForIndex(index)
            : null);
      return openEventMedia(index, resolved);
    }
    const volumeControl = document.getElementById('analysis-volume');
    const muteButton = document.getElementById('analysis-mute');
    let volume = 65;
    let muted = true;
    try {
      const value = JSON.parse(localStorage.getItem('SplaReplay.analysisVolume'));
      if (value && Number.isInteger(value.level)) volume = clamp(value.level, 0, 100);
      if (value && typeof value.muted === 'boolean') muted = value.muted;
    } catch { /* Session controls remain available when storage is unavailable. */ }
    function analysisVolume() { return muted ? 0 : volume; }
    function syncVolume(persist) {
      const effective = analysisVolume();
      volumeControl.value = effective;
      volumeControl.style.setProperty('--level', effective + '%');
      volumeControl.title = '分析室音量 ' + effective + '%';
      muteButton.setAttribute('aria-pressed', String(!effective));
      muteButton.title = effective ? '静音分析室' : '开启分析室声音';
      muteButton.setAttribute('aria-label', muteButton.title);
      if (persist) {
        try { localStorage.setItem('SplaReplay.analysisVolume', JSON.stringify({level:volume, muted})); }
        catch { /* Retain the current session setting. */ }
      }
      const session = readLiveSession();
      if (session) window.dispatchEvent(new CustomEvent('spla-preview-volume', {detail:{
        matchId:session.matchId, generation:session.generation, volume:effective
      }}));
      stageMedia?.refreshDock(true);
    }
    volumeControl.addEventListener('input', () => {
      volume = Number(volumeControl.value);
      muted = volume === 0;
      syncVolume(true);
    });
    muteButton.addEventListener('click', () => {
      muted = analysisVolume() > 0;
      if (!muted && volume === 0) volume = 65;
      syncVolume(true);
    });
    window.addEventListener('spla-evidence-ready', () => queueMicrotask(() => syncVolume(false)));
    var stageMedia = window.CometMedia && dom.stageHost ? window.CometMedia.mount({
      host: dom.stageHost, getEvent: getEvent, openEvent: openEventMedia,
      readClock: () => ({
        positionMs: Math.round(state.time * 1000),
        playing: state.playing, rate: state.effectiveRate, volume: analysisVolume()
      }),
      mediaRanges: window.battleMatch?.mediaRanges || [],
      openDock: preview => {
        const session = readLiveSession();
        if (!session) return false;
        const detail = Object.assign({matchId: session.matchId, generation: session.generation, sourceIndex: -1}, preview);
        window.dispatchEvent(new CustomEvent('spla-open-event-media', {detail}));
        return true;
      },
      readSession: readLiveSession, allowMotion: function () {return !state.reduced;},
      getAnchor: function (index) { return scene && scene.eventAnchor(index); }
    }) : null;
    var isRenderingScene = false;
    if (dom.stageHost && window.CometScene && typeof window.CometScene.mount === 'function') {
      try {
        scene = window.CometScene.mount(dom.stageHost, model, {
          onOpenEventMedia: openEventMediaFromNode,
          /* 画布点击某条事件：校验聚焦过滤、选中真实事件并钻取至局部交锋 */
          onSelect: function (eventIndex) {
            if (isRenderingScene || !isValidEventIndex(eventIndex)) return;
            var ev = getEvent(eventIndex);
            if (!isEventEligible(ev, state.focus)) return;
            if (stageMedia) stageMedia.dismissIfDifferent(eventIndex);
            selectEventFromUser(eventIndex);
          },
          /* 画布拖动进度：手动定位时间，暂停并重置节拍 */
          onSeek: function (seconds) {
            if (isRenderingScene || !Number.isFinite(seconds)) return;
            if (stageMedia) stageMedia.dismiss();
            handleManualSeek(seconds, 'scene');
          },
          /* 画布点击轨道：仅切换聚焦对手，绝不改变当前时间、游标或播放进程 */
          onFocus: function (opponentIdOrNull) {
            if (isRenderingScene) return;
            setFocus(opponentIdOrNull || null);
            if (stageMedia) {
              stageMedia.dismissIfIneligible(function (ev) { return isEventEligible(ev, state.focus); });
            }
          },
          /* 画布水平滚轮平移局部窗口，不改变当前时间 */
          onPan: function (deltaSec) {
            if (isRenderingScene || !Number.isFinite(deltaSec) || state.viewMode !== 'local') return;
            var span = state.end - state.start;
            if (span >= duration - 0.1) return;
            var nextStart = clamp(state.start + deltaSec, 0, Math.max(0, duration - span));
            state.start = nextStart;
            state.end = clamp(nextStart + span, Math.min(duration, nextStart + 2), duration);
            lastLocalSpan = state.end - state.start;
            if (state.playing && state.time >= state.start && state.time <= state.end) {
              localFollowOffset = state.time - state.start;
            }
            syncWindowBracketUI();
            scheduleRender();
          }
        });
      } catch (sceneErr) {
        if (dom.stageEmpty) {
          dom.stageEmpty.hidden = false;
          dom.stageEmpty.textContent = '星轨画布初始化异常：' + (sceneErr && sceneErr.message ? sceneErr.message : String(sceneErr));
        }
      }
    } else if (dom.stageEmpty) {
      dom.stageEmpty.hidden = false;
      dom.stageEmpty.textContent = '等待核心星轨图层（comet-scene.js）载入。';
    }

    function renderSceneSafely() {
      if (!scene || typeof scene.render !== 'function') return;
      isRenderingScene = true;
      try {
        scene.render(getSceneState());
        if (stageMedia) stageMedia.updateAnchor();
      } finally {
        isRenderingScene = false;
      }
    }

    /* ---------- 渲染调度（rAF 按真实时间驱动 scene.render） ---------- */

    var rafId = 0;
    var lastFrameTs = 0;

    function getSceneState() {
      return {
        palette: state.palette,
        start: state.start,
        end: state.end,
        time: state.time,
        selected: state.selected,
        focus: state.focus,
        playing: state.playing,
        viewMode: state.viewMode,
        rush: clamp(Number(state.rush) || 0, 0, 1),
        dark: state.dark,
        reduced: state.reduced,
        visuals: state.visuals
      };
    }

    function computePlayheadEventIndex(t) {
      var eligible = getEligibleEvents(state.focus);
      var best = -1;
      for (var i = 0; i < eligible.length; i++) {
        if (eligible[i].at <= t + 0.06) {
          best = eligible[i].index;
        } else {
          break;
        }
      }
      return best;
    }

    function pulseScoreFade(el) {
      if (!el || state.reduced || !rendered.scoreboardInitialized) return;
      var nextA = !el.classList.contains('is-fade-a');
      el.classList.toggle('is-fade-a', nextA);
      el.classList.toggle('is-fade-b', !nextA);
    }

    function applyPenaltyUI(sideEl, penEl, penVal, penState, sideLabel, prevTextKey, estimated) {
      var stateAttr = penState || 'na';
      if (sideEl) sideEl.setAttribute('data-penalty-state', stateAttr);
      if (!penEl) return;
      penEl.toggleAttribute('data-estimated', !!estimated);
      var nextText = '';
      if (stateAttr === 'positive' && penVal !== null && penVal > 0) {
        nextText = '+' + penVal;
        penEl.textContent = nextText;
        penEl.hidden = false;
        penEl.title = sideLabel + '罚分 +' + penVal + (estimated ? '（按相邻录像读数估算）' : '');
        penEl.setAttribute('aria-label', penEl.title);
      } else {
        penEl.textContent = '';
        penEl.hidden = true;
        penEl.removeAttribute('title');
        penEl.removeAttribute('aria-label');
      }
      if (rendered[prevTextKey] !== null && rendered[prevTextKey] !== nextText && nextText !== '') {
        pulseScoreFade(penEl);
      }
      rendered[prevTextKey] = nextText;
    }

    function describeScoreSide(sideLabel, countVal, penVal, penState, isStale) {
      if (isStale) return sideLabel + '计数已过期或未读出';
      var base = (countVal !== null && Number.isFinite(countVal))
        ? (sideLabel + '剩余计数 ' + countVal)
        : (sideLabel + '计数未读出');
      if (penState === 'positive' && penVal !== null && penVal > 0) {
        return base + '，罚分 +' + penVal;
      }
      if (penState === 'unknown') {
        return base + '，罚分未读出';
      }
      return base;
    }

    function renderScoreboard() {
      if (!dom.rankedScoreboard || !scoreTimeline || !scoreTimeline.ranked) return;
      if (!window.CometScore || typeof window.CometScore.displayAt !== 'function') return;

      var ev = window.CometScore.displayAt(scoreTimeline, state.time);
      if (!ev || !ev.ranked) {
        dom.rankedScoreboard.hidden = true;
        return;
      }

      var allyKey = ev.ally === null ? 'n' : String(ev.ally);
      var enemyKey = ev.enemy === null ? 'n' : String(ev.enemy);
      var allyPenKey = (ev.allyPenaltyState || 'na') + ':' + (ev.allyPenalty === null ? 'n' : String(ev.allyPenalty));
      var enemyPenKey = (ev.enemyPenaltyState || 'na') + ':' + (ev.enemyPenalty === null ? 'n' : String(ev.enemyPenalty));
      var key = [!!ev.allyEstimated, !!ev.enemyEstimated, !!ev.allyPenaltyEstimated, !!ev.enemyPenaltyEstimated,
        !!ev.allyHeld, !!ev.enemyHeld, ev.status, allyKey, enemyKey, allyPenKey, enemyPenKey].join('|');
      if (rendered.scoreKey === key) return;
      rendered.scoreKey = key;

      var isStale = ev.status !== 'valid';
      dom.rankedScoreboard.setAttribute('data-stale', isStale ? 'true' : 'false');

      var allyDesc = describeScoreSide('我方', ev.ally, ev.allyPenalty, ev.allyPenaltyState, isStale);
      var enemyDesc = describeScoreSide('对方', ev.enemy, ev.enemyPenalty, ev.enemyPenaltyState, isStale);
      if (ev.allyHeld) allyDesc += '（沿用上次读数）';
      if (ev.enemyHeld) enemyDesc += '（沿用上次读数）';
      if (ev.allyEstimated) allyDesc += '（主计数取前后读数的中值）';
      if (ev.enemyEstimated) enemyDesc += '（主计数取前后读数的中值）';
      if (ev.allyPenaltyEstimated) allyDesc += '（罚分由相邻录像读数估算）';
      if (ev.enemyPenaltyEstimated) enemyDesc += '（罚分由相邻录像读数估算）';
      if (dom.scoreAllyCount) dom.scoreAllyCount.toggleAttribute('data-estimated', !!ev.allyEstimated || !!ev.allyHeld);
      if (dom.scoreEnemyCount) dom.scoreEnemyCount.toggleAttribute('data-estimated', !!ev.enemyEstimated || !!ev.enemyHeld);
      var boardSummary = (scoreTimeline.modeFullLabel || '真格') + '实时剩余计数：' + allyDesc + '；' + enemyDesc;
      dom.rankedScoreboard.setAttribute('aria-label', boardSummary);
      dom.rankedScoreboard.title = boardSummary;

      if (dom.scoreSideAlly) {
        dom.scoreSideAlly.setAttribute('aria-label', allyDesc);
        dom.scoreSideAlly.title = allyDesc;
      }
      if (dom.scoreSideEnemy) {
        dom.scoreSideEnemy.setAttribute('aria-label', enemyDesc);
        dom.scoreSideEnemy.title = enemyDesc;
      }

      var nextAllyText = (ev.ally !== null && Number.isFinite(ev.ally)) ? String(ev.ally) : '—';
      if (dom.scoreAllyCount) {
        if (ev.ally !== null && Number.isFinite(ev.ally)) {
          dom.scoreAllyCount.textContent = nextAllyText;
          dom.scoreAllyCount.removeAttribute('data-unknown');
          dom.scoreAllyCount.title = allyDesc;
        } else {
          dom.scoreAllyCount.textContent = '—';
          dom.scoreAllyCount.setAttribute('data-unknown', 'true');
          dom.scoreAllyCount.title = isStale ? '当前时刻计数已过期或未读出' : '我方计数未读出';
        }
        if (rendered.allyCountText !== null && rendered.allyCountText !== nextAllyText) {
          dom.scoreAllyCount.dataset.previous = rendered.allyCountText;
          pulseScoreFade(dom.scoreAllyCount);
        }
      }
      rendered.allyCountText = nextAllyText;

      var nextEnemyText = (ev.enemy !== null && Number.isFinite(ev.enemy)) ? String(ev.enemy) : '—';
      if (dom.scoreEnemyCount) {
        if (ev.enemy !== null && Number.isFinite(ev.enemy)) {
          dom.scoreEnemyCount.textContent = nextEnemyText;
          dom.scoreEnemyCount.removeAttribute('data-unknown');
          dom.scoreEnemyCount.title = enemyDesc;
        } else {
          dom.scoreEnemyCount.textContent = '—';
          dom.scoreEnemyCount.setAttribute('data-unknown', 'true');
          dom.scoreEnemyCount.title = isStale ? '当前时刻计数已过期或未读出' : '对方计数未读出';
        }
        if (rendered.enemyCountText !== null && rendered.enemyCountText !== nextEnemyText) {
          dom.scoreEnemyCount.dataset.previous = rendered.enemyCountText;
          pulseScoreFade(dom.scoreEnemyCount);
        }
      }
      rendered.enemyCountText = nextEnemyText;

      applyPenaltyUI(dom.scoreSideAlly, dom.scoreAllyPenalty, ev.allyPenalty, ev.allyPenaltyState, '我方', 'allyPenaltyText', ev.allyPenaltyEstimated);
      applyPenaltyUI(dom.scoreSideEnemy, dom.scoreEnemyPenalty, ev.enemyPenalty, ev.enemyPenaltyState, '对方', 'enemyPenaltyText', ev.enemyPenaltyEstimated);
      rendered.scoreboardInitialized = true;
    }

    function syncWindowBracketUI() {
      var bracketKey = state.viewMode + ':' + state.start.toFixed(3) + ':' + state.end.toFixed(3);
      if (rendered.bracketKey === bracketKey) return;
      rendered.bracketKey = bracketKey;

      var leftPct = clamp((state.start / duration) * 100, 0, 100);
      var widthPct = clamp(((state.end - state.start) / duration) * 100, 1, 100 - leftPct);
      if (dom.overviewBracket) {
        dom.overviewBracket.style.left = leftPct.toFixed(3) + '%';
        dom.overviewBracket.style.width = widthPct.toFixed(3) + '%';
      }
      if (dom.windowSpanLabel) {
        dom.windowSpanLabel.textContent =
          (state.viewMode === 'full' ? '全局战图 ' : '局部交锋 ') +
          formatTime(state.start, false) + ' — ' + formatTime(state.end, false);
      }
    }

    /* 每帧轻量更新：时刻文本、进度游标、随动窗口框与固定真格计数 */
    function renderContinuousUI() {
      var tStr = formatTime(state.time, true);
      if (tStr !== rendered.timeText) {
        rendered.timeText = tStr;
        if (dom.timeCurrent) dom.timeCurrent.textContent = tStr;
        if (dom.overviewTrack) {
          dom.overviewTrack.setAttribute('aria-valuenow', (Math.round(state.time * 10) / 10).toString());
          dom.overviewTrack.setAttribute('aria-valuetext', tStr);
        }
      }

      var pct = clamp((state.time / duration) * 100, 0, 100);
      if (Math.abs(pct - rendered.playheadPct) > 0.015) {
        rendered.playheadPct = pct;
        if (dom.overviewPlayhead) dom.overviewPlayhead.style.left = pct.toFixed(3) + '%';
      }

      syncWindowBracketUI();
      renderScoreboard();
      syncInspectorAtPlayhead();

      var phIdx = computePlayheadEventIndex(state.time);
      if (phIdx !== rendered.playheadEventIndex) {
        rendered.playheadEventIndex = phIdx;
        state.playheadEventIndex = phIdx;
        for (var i = 0; i < encounterEventPills.length; i++) {
          var item = encounterEventPills[i];
          item.el.classList.toggle('is-playhead', item.eventIndex === phIdx);
        }
      }
    }

    /* 结构性 UI 同步：仅在对应状态发生变化时更新 DOM */
    function syncStructuralUI() {
      if (dom.comparison) {
        var comparisonParams = new URLSearchParams({ theme: state.dark ? 'dark' : 'light' });
        if (isValidEventIndex(state.selected)) comparisonParams.set('event', String(state.selected));
        if (state.viewportNarrow) comparisonParams.set('width', 'narrow');
        dom.comparison.href = 'index.html?' + comparisonParams + '#' + returnStyle;
      }

      /* 1. 主题与减少动态偏好 */
      if (rendered.dark !== state.dark) {
        rendered.dark = state.dark;
        dom.root.setAttribute('data-theme', state.dark ? 'dark' : 'light');
        if (dom.btnTheme) dom.btnTheme.setAttribute('aria-pressed', state.dark ? 'false' : 'true');
        if (dom.themeLabel) dom.themeLabel.textContent = state.dark ? '浅色' : '深色';
        syncParticipantColors();
      }

      if (rendered.reduced !== state.reduced) {
        rendered.reduced = state.reduced;
        dom.root.setAttribute('data-reduced', state.reduced ? 'true' : 'false');
      }

      /* 2. 窄窗预览开关（可选演示控件，缺失时静默跳过） */
      if (rendered.viewportNarrow !== state.viewportNarrow) {
        rendered.viewportNarrow = state.viewportNarrow;
        if (dom.btnViewport) {
          if (state.viewportNarrow) {
            dom.root.setAttribute('data-viewport', 'narrow');
          } else {
            dom.root.removeAttribute('data-viewport');
          }
          dom.btnViewport.setAttribute('aria-pressed', state.viewportNarrow ? 'true' : 'false');
        }
        if (dom.viewportLabel) dom.viewportLabel.textContent = state.viewportNarrow ? '恢复宽屏' : '390px';
      }

      var eligible = getEligibleEvents(state.focus);
      var hasEligible = eligible.length > 0;
      var selectedEv = getEvent(state.selected);
      var hasEligibleSelected = Boolean(selectedEv && isEventEligible(selectedEv, state.focus));
      var focusedOppObj = state.focus && laneById.has(state.focus) ? laneById.get(state.focus) : null;
      /* 4. 播放状态、重播按钮与禁用态 */
      var playKey = (state.playing ? '1' : '0') + ':' + (state.replayKind || '') + ':' + (state.focus || '');
      if (rendered.playKey !== playKey) {
        rendered.playKey = playKey;
        if (dom.stageCard) dom.stageCard.setAttribute('data-playing', state.playing ? 'true' : 'false');

        if (dom.btnPlay) {
          dom.btnPlay.setAttribute('aria-pressed', String(state.playing));
          var playLabel = state.playing ? '暂停' : '播放对战';
          var playTitle = playLabel + '（Space）';
          dom.btnPlay.setAttribute('aria-label', playLabel);
          dom.btnPlay.title = playTitle;
          if (dom.btnPlayLabel) dom.btnPlayLabel.textContent = state.playing ? '暂停' : '播放';
        }

        if (dom.btnReplay) {
          var replayLabel = '从头重演对战';
          var replayTitle = replayLabel + '（R）';
          dom.btnReplay.setAttribute('aria-label', replayLabel);
          dom.btnReplay.title = replayTitle;
          if (dom.btnReplayLabel) dom.btnReplayLabel.textContent = replayLabel;
        }

        if (dom.playbackStatusText) {
          if (state.playing) {
            if (state.replayKind === 'encounter') {
              dom.playbackStatusText.textContent = '重演交锋中';
            } else {
              dom.playbackStatusText.textContent = '播放中';
            }
          } else {
            dom.playbackStatusText.textContent = '已暂停';
          }
        }
      }

      /* 5. 倍速 */
      const speedKey = state.originalSpeed ? 'original' : String(state.speed);
      if (rendered.speed !== speedKey) {
        rendered.speed = speedKey;
        for (var si = 0; si < dom.speedButtons.length; si++) {
          var sBtn = dom.speedButtons[si];
          var val = sBtn.getAttribute('data-speed');
          sBtn.setAttribute('aria-pressed', val === speedKey ? 'true' : 'false');
        }
      }

      /* 6. 视野与局部窗口范围 */
      var winKey = state.viewMode + ':' + state.start.toFixed(2) + ':' + state.end.toFixed(2);
      if (rendered.windowKey !== winKey || rendered.viewMode !== state.viewMode) {
        rendered.windowKey = winKey;
        rendered.viewMode = state.viewMode;
        if (dom.stageCard) dom.stageCard.setAttribute('data-view-mode', state.viewMode);
        if (dom.btnViewLocal) dom.btnViewLocal.setAttribute('aria-pressed', state.viewMode === 'local' ? 'true' : 'false');
        if (dom.btnViewFull) dom.btnViewFull.setAttribute('aria-pressed', state.viewMode === 'full' ? 'true' : 'false');
        syncWindowBracketUI();
      }

      /* 7. 对手聚焦 */
      if (rendered.focus !== state.focus) {
        rendered.focus = state.focus;
        if (dom.stageCard) dom.stageCard.setAttribute('data-focus-opponent', state.focus || 'all');

        opponentCards.forEach(function (card, oppId) {
          var isFocused = state.focus === oppId;
          var isDimmed = state.focus !== null && !isFocused;
          card.classList.toggle('is-focused', isFocused);
          card.classList.toggle('is-dimmed', isDimmed);
          card.querySelector('.opp-select').setAttribute('aria-pressed', isFocused ? 'true' : 'false');
        });

        if (dom.btnClearFocus) dom.btnClearFocus.hidden = state.focus === null;
        if (dom.selfSummary) dom.selfSummary.classList.toggle('is-focus-pair', state.focus !== null);
        if (dom.stageFocusChip) {
          if (focusedOppObj) {
            dom.stageFocusChip.hidden = false;
            dom.stageFocusChip.setAttribute('data-slot', slotById.get(state.focus) || 'neutral');
            if (dom.stageFocusText) dom.stageFocusText.textContent = '聚焦：' + (focusedOppObj.label || state.focus);
          } else {
            dom.stageFocusChip.hidden = true;
          }
        }

        renderOverviewGroups(state.focus);

        for (var ti = 0; ti < overviewTicks.length; ti++) {
          var tickObj = overviewTicks[ti];
          var tickDim = state.focus !== null && !isEventEligible(tickObj.event, state.focus);
          tickObj.el.classList.toggle('is-dimmed', tickDim);
        }
      }

      /* 8. 选中事件、高光筛选、计数与详情区（同时响应 selected 与 focus 变化） */
      var selectionUiKey = String(state.selected) + '|' + (state.focus || 'all');
      if (rendered.selectionUiKey !== selectionUiKey) {
        rendered.selectionUiKey = selectionUiKey;
        rendered.selected = state.selected;
        if (dom.stageCard) dom.stageCard.setAttribute('data-selected-event', String(state.selected));

        var ev = hasEligibleSelected ? selectedEv : null;
        var pos = ev ? findEligiblePosition(eligible, ev.index) : -1;
        if (dom.eventCounter) {
          dom.eventCounter.textContent = eligible.length > 0 && pos >= 0
            ? (pos + 1) + ' / ' + eligible.length
            : '0 / ' + eligible.length;
        }
        if (dom.btnPrevEvent) {
          dom.btnPrevEvent.disabled = eligible.length === 0 || (pos >= 0 && pos <= 0);
        }
        if (dom.btnNextEvent) {
          dom.btnNextEvent.disabled = eligible.length === 0 || (pos >= 0 && pos >= eligible.length - 1);
        }

        var activeGroup = ev ? getGroupFor(ev.index) : null;
        var visibleFeaturesCount = 0;
        for (var fi = 0; fi < featureBtns.length; fi++) {
          var fb = featureBtns[fi];
          var featEligible = isEventEligible(fb.event, state.focus);
          fb.el.hidden = !featEligible;
          fb.el.disabled = !featEligible;
          if (featEligible) visibleFeaturesCount++;
          var isMatch = false;
          if (featEligible && ev) {
            if (state.focus !== null) {
              isMatch = fb.eventIndex === ev.index;
            } else {
              isMatch = fb.eventIndex === ev.index ||
                Boolean(activeGroup && fb.group && fb.group.id === activeGroup.id);
            }
          }
          fb.el.setAttribute('aria-pressed', isMatch ? 'true' : 'false');
        }
        if (featureEmptyEl) {
          if (visibleFeaturesCount === 0) {
            featureEmptyEl.hidden = false;
            if (state.focus && !hasEligible) {
              featureEmptyEl.textContent = (focusedOppObj ? (focusedOppObj.label || state.focus) : '该对手') + ' · 0 条直接交锋';
            } else if (state.focus) {
              featureEmptyEl.textContent = (focusedOppObj ? (focusedOppObj.label || state.focus) : '该对手') + ' · ' + eligible.length + ' 条交锋';
            } else {
              featureEmptyEl.textContent = orderedEvents.length > 0 ? '对局星轨' : '本局暂无高光记录';
            }
          } else {
            featureEmptyEl.hidden = true;
          }
        }

        for (var oi = 0; oi < overviewTicks.length; oi++) {
          var tickItem = overviewTicks[oi];
          var isSelTick = Boolean(ev && tickItem.eventIndex === ev.index && isEventEligible(tickItem.event, state.focus));
          tickItem.el.classList.toggle('is-selected', isSelTick);
        }

        syncInspectorAtPlayhead();
      }
    }

    function syncInspectorAtPlayhead() {
      const position = Math.round(state.time * 1000);
      const coversCursor = event => event.mediaId && event.previewMatchStartMs >= 0 &&
        event.previewMatchStartMs <= position && position < event.previewMatchEndMs;
      let ev = null;
      let distance = Infinity;
      for (const candidate of getEligibleEvents(state.focus)) {
        if (!coversCursor(candidate)) continue;
        const gap = Math.abs(position - Math.round(candidate.at * 1000));
        if (gap < distance || (gap === distance && candidate.index === state.selected)) {
          ev = candidate;
          distance = gap;
        }
      }
      if (!ev) {
        if (dom.inspectorSection.hidden) return;
        dom.inspectorSection.hidden = true;
        rendered.groupKey = null;
        encounterEventPills = [];
        syncMedia(null);
        return;
      }

      const groupEvents = getFilteredGroupEvents(ev, getGroupFor(ev.index), state.focus).filter(coversCursor);
      const groupKey = groupEvents.map(item => item.index).join(',');
      if (rendered.groupKey === groupKey && rendered.inspectedEvent === ev.index) return;
      rendered.inspectedEvent = ev.index;
      dom.inspectorSection.hidden = false;

      if (rendered.groupKey !== groupKey) {
        rendered.groupKey = groupKey;
        var isMulti = groupEvents.length > 1;
        dom.encounterLabel.textContent = isMulti ? '连续交锋段落（' + groupEvents.length + ' 条记录）' : '单次事件记录';

        if (isMulti) {
          dom.encounterSpan.textContent = formatTime(groupEvents[0].at, true) + ' — ' + formatTime(groupEvents[groupEvents.length - 1].at, true);
        } else {
          dom.encounterSpan.textContent = formatTime(ev.at, true);
        }

        dom.encounterFlags.textContent = '';
        var visibleIdSet = new Set();
        var gk = 0;
        var gd = 0;
        var hasWipe = false;
        for (var gci = 0; gci < groupEvents.length; gci++) {
          var gev = groupEvents[gci];
          visibleIdSet.add(gev.index);
          var gkind = classifyEventKind(gev);
          if (gkind === 'kill') gk++;
          else if (gkind === 'death') gd++;
          else if (gkind === 'wipe_enemy' || gkind === 'wipe_ally') hasWipe = true;
        }
        var hasTrade = false;
        for (var gti = 0; gti < groupEvents.length; gti++) {
          var tev = groupEvents[gti];
          if (typeof tev.tradePartner === 'number' && visibleIdSet.has(tev.tradePartner)) {
            hasTrade = true;
            break;
          }
        }
        if (gk > 0 || gd > 0) {
          var countPill = document.createElement('span');
          countPill.className = 'flag-pill';
          countPill.textContent = '我击倒 ' + gk + ' · 我被击倒 ' + gd;
          dom.encounterFlags.appendChild(countPill);
        }
        if (hasTrade) {
          var tradePill = document.createElement('span');
          tradePill.className = 'flag-pill is-gold';
          tradePill.textContent = '同归于尽';
          dom.encounterFlags.appendChild(tradePill);
        }
        if (hasWipe) {
          var wipePill = document.createElement('span');
          wipePill.className = 'flag-pill is-gold';
          wipePill.textContent = '含团灭';
          dom.encounterFlags.appendChild(wipePill);
        }

        /* 若关联到属于当前过滤范围内的高光，显示其事实说明 */
        var matchedFeature = null;
        for (var mfi = 0; mfi < groupEvents.length; mfi++) {
          if (featureByEvent.has(groupEvents[mfi].index)) {
            matchedFeature = featureByEvent.get(groupEvents[mfi].index);
            break;
          }
        }
        if (matchedFeature && matchedFeature.detail) {
          dom.encounterNote.hidden = false;
          dom.encounterNote.textContent = matchedFeature.detail;
        } else {
          dom.encounterNote.hidden = true;
          dom.encounterNote.textContent = '';
        }

        /* 按真实顺序列出该段落符合聚焦条件的全部事件，同时间不同对象分别可点 */
        dom.encounterEvents.textContent = '';
        encounterEventPills = [];
        for (var i = 0; i < groupEvents.length; i++) {
          var itemEv = groupEvents[i];
          var itemKind = classifyEventKind(itemEv);
          var itemOpp = getRealOpponent(itemEv);
          var itemSlot = getSlotForEvent(itemEv);

          var pill = document.createElement('button');
          pill.type = 'button';
          pill.className = 'event-pill';
          pill.setAttribute('data-action', 'select-event');
          pill.setAttribute('data-event', String(itemEv.index));
          pill.setAttribute('data-slot', itemSlot);
          pill.setAttribute('aria-pressed', itemEv.index === ev.index ? 'true' : 'false');

          var pTime = document.createElement('span');
          pTime.className = 'event-pill-time';
          pTime.textContent = formatTime(itemEv.at, true);
          pill.appendChild(pTime);

          var pIcon = document.createElement('span');
          pIcon.className = 'event-pill-kind';
          pIcon.appendChild(createKindIcon(itemKind, itemKind === 'death' ? selfLane.species : itemOpp?.species));
          pill.appendChild(pIcon);

          var pTarget = document.createElement('span');
          pTarget.className = 'event-pill-target';
          if (itemOpp) {
            pTarget.textContent = (itemKind === 'kill' ? '击倒 ' : itemKind === 'death' ? '被击倒 · ' : '') + (itemOpp.label || itemOpp.id);
          } else {
            pTarget.textContent = kindDisplayLabel(itemKind, itemEv);
          }
          pill.appendChild(pTarget);

          if (itemEv.index === state.playheadEventIndex) {
            pill.classList.add('is-playhead');
          }

          dom.encounterEvents.appendChild(pill);
          encounterEventPills.push({
            el: pill,
            eventIndex: itemEv.index,
            opponentId: itemOpp ? itemOpp.id : null
          });
        }
      } else {
        /* 仅切换选中高亮，不重建按钮 */
        for (var pi = 0; pi < encounterEventPills.length; pi++) {
          var ep = encounterEventPills[pi];
          ep.el.setAttribute('aria-pressed', ep.eventIndex === ev.index ? 'true' : 'false');
        }
      }

      /* 选中单条事件详情 */
      var kindType = classifyEventKind(ev);
      var realOpp = getRealOpponent(ev);
      var detailSlot = getSlotForEvent(ev);

      dom.detailTime.textContent = formatTime(ev.at, true);
      dom.detailKind.textContent = '';
      dom.detailKind.setAttribute('data-slot', detailSlot);
      dom.detailKind.appendChild(createKindIcon(kindType, kindType === 'death' ? selfLane.species : realOpp?.species));
      var kindText = document.createElement('span');
      kindText.textContent = kindDisplayLabel(kindType, ev);
      dom.detailKind.appendChild(kindText);

      dom.detailTags.textContent = '';
      if (Array.isArray(ev.tags)) {
        for (var ti = 0; ti < ev.tags.length; ti++) {
          if (!ev.tags[ti]) continue;
          var tEl = document.createElement('span');
          tEl.className = 'event-tag';
          tEl.textContent = ev.tags[ti];
          dom.detailTags.appendChild(tEl);
        }
      }

      dom.detailLabel.textContent = ev.label || kindDisplayLabel(kindType, ev);

      /* 归属说明：真实对手可点聚焦；未知、环境、团灭严格保持中性不归属个人 */
      dom.detailAttribution.textContent = '';
      if (realOpp) {
        var oppBtn = document.createElement('button');
        oppBtn.type = 'button';
        oppBtn.className = 'attr-opp-btn';
        oppBtn.setAttribute('data-action', 'focus-opponent');
        oppBtn.setAttribute('data-opponent-id', realOpp.id);
        oppBtn.setAttribute('data-slot', slotById.get(realOpp.id) || 'neutral');
        oppBtn.setAttribute('aria-label', '聚焦对手 ' + (realOpp.label || realOpp.id));

        var oDot = document.createElement('span');
        oDot.className = 'slot-dot';
        oDot.setAttribute('aria-hidden', 'true');
        oppBtn.appendChild(oDot);

        var oName = document.createElement('span');
        oName.textContent = realOpp.label || realOpp.id;
        oppBtn.appendChild(oName);

        if (realOpp.weapon) {
          var oWep = document.createElement('span');
          oWep.className = 'attr-opp-weapon';
          oWep.textContent = realOpp.weapon;
          oppBtn.appendChild(oWep);
        }
        dom.detailAttribution.appendChild(oppBtn);
      } else if (!ev.editableAttribution) {
        var neutralBadge = document.createElement('span');
        neutralBadge.className = 'attr-neutral';
        if (kindType === 'wipe_enemy') {
          neutralBadge.textContent = '敌方团灭（团队状态，不归属个人）';
        } else if (kindType === 'wipe_ally') {
          neutralBadge.textContent = '我方团灭（团队状态，不归属个人）';
        } else if (kindType === 'env') {
          neutralBadge.textContent = '环境 / 坠落（非对手击倒）';
        } else {
          neutralBadge.textContent = '归属未明（不推测对手）';
        }
        dom.detailAttribution.appendChild(neutralBadge);
      }

      syncMedia(ev);
    }

    // The inspector owns a photograph. The chart hover card owns the video loop.
    const nativeEvidence = new Promise(resolve => {
      if (window.SplaEvidenceBridge) resolve(window.SplaEvidenceBridge);
      else if (window.qt?.webChannelTransport) window.addEventListener('spla-evidence-ready',
        () => resolve(window.SplaEvidenceBridge), {once: true});
      else resolve(null);
    });
    function withEvidence(method, ev, ...args) {
      const session = window.SplaRoomSession || {};
      const generation = String(session.generation);
      return nativeEvidence.then(bridge => {
        if (!bridge) return '请在回放助手中打开这条记录。';
        if (generation !== String(session.generation)) return '事件已切换。';
        return new Promise(resolve => bridge[method](session.matchId, generation, ev.sourceIndex, ...args, resolve));
      });
    }
    const evidence = window.CometEvidence.create({
      aside: dom.inspectorMedia, attribution: dom.detailAttribution, modal: dom.mediaModal,
      onAssign: (ev, choice) => withEvidence('assignEvent', ev, choice, {
        time: state.time, focus: state.focus || '', speed: state.originalSpeed ? 'original' : state.speed,
        viewMode: state.viewMode, scroll: window.scrollY
      }),
      onRequestFrame: ev => withEvidence('requestStill', ev),
      onFrameAction: (ev, action, kind) => withEvidence('stillAction', ev, action, kind),
      onInspect: () => { if (state.playing) pause(); },
      onLibrary: (ev, rect, stillKind) => openEventMedia(ev.index, {rect, stillKind})
    });
    function syncMedia(ev) {
      evidence.sync(ev, model.opponents, ev ? formatTime(ev.at, true) + ' · ' + ev.label : '');
      dom.inspectorSection.classList.toggle('no-media', dom.inspectorMedia.hidden);
    }
    function restoreAttribution(key, view) {
      const ev = orderedEvents.find(item => item.attributionKey === key);
      if (!ev) return;
      setFocus(view.focus && isEventEligible(ev, view.focus) ? view.focus : null);
      if (view.viewMode) setViewMode(view.viewMode);
      if (view.speed) setSpeed(view.speed);
      if (Number.isFinite(view.time)) setPositionMs(Math.round(view.time * 1000));
      state.selected = ev.index;
      commitAndRender();
      if (Number.isFinite(view.scroll)) requestAnimationFrame(() => window.scrollTo(0, view.scroll));
    }

    /* ---------- 动画帧主循环（局部窗口随播放连续平滑推进，独立于播放范围边界） ---------- */

    function updateLocalWindowForPlayback(dtReal) {
      if (manualViewHeld || performance.now() < manualViewUntil) return;
      if (state.viewMode !== 'local') return;
      var span = state.end - state.start;
      if (!Number.isFinite(span) || span < 4) {
        span = Math.min(duration, lastLocalSpan >= 6 ? lastLocalSpan : 18);
      }
      if (span >= duration - 0.05) {
        state.start = 0;
        state.end = duration;
        return;
      }

      var centerOffset = span * 0.5;
      var curOffset = state.time - state.start;

      if (localFollowOffset === null) {
        if (curOffset >= 0 && curOffset <= span) {
          localFollowOffset = curOffset;
        } else {
          centerLocalWindowOn(state.time);
          localFollowOffset = clamp(state.time - state.start, 0, span);
          return;
        }
      }

      if (curOffset < 0 || curOffset > span) {
        centerLocalWindowOn(state.time);
        localFollowOffset = clamp(state.time - state.start, 0, span);
        return;
      }

      var nextStart = state.start;
      if (localFollowOffset > centerOffset + 0.02) {
        var alpha = state.reduced ? 0 : (1 - Math.exp(-Math.max(0, dtReal) * 1.8));
        localFollowOffset = Math.max(centerOffset, localFollowOffset - (localFollowOffset - centerOffset) * alpha);
        nextStart = clamp(state.time - localFollowOffset, 0, Math.max(0, duration - span));
        if (nextStart < state.start) nextStart = state.start;
      } else if (curOffset >= centerOffset) {
        localFollowOffset = centerOffset;
        nextStart = clamp(state.time - centerOffset, 0, Math.max(0, duration - span));
        if (nextStart < state.start) nextStart = state.start;
      } else {
        localFollowOffset = curOffset;
        nextStart = state.start;
      }

      var nextEnd = clamp(nextStart + span, Math.min(duration, nextStart + 2), duration);
      state.start = nextStart;
      state.end = nextEnd;
      lastLocalSpan = nextEnd - nextStart;
    }

    function renderFrame(now) {
      rafId = 0;
      var finishedPlayback = false;
      var activePlayback = false;

      if (state.playing) {
        var limit = state.stopAt != null ? clamp(state.stopAt, 0, duration) : duration;
        var dtReal = 0;
        if (lastFrameTs > 0) {
          dtReal = clamp((now - lastFrameTs) / 1000, 0, 0.1);
          if (dtReal > 0) {
            var allEvents = state.replayKind === 'all';
            var allowRush = allEvents && !state.originalSpeed;
            var step = advancePlaybackTime(state.time, dtReal, state.speed, limit, allowRush);
            state.time = clamp(step.time, 0, duration);
            state.rush = allowRush ? clamp(step.rush, 0, 1) : 0;
            state.effectiveRate = step.multiplier;
            if (allEvents) {
              var eligible = getEligibleEvents(state.focus);
              var reached = computePlayheadEventIndex(state.time);
              if (reached < 0 && eligible.length) reached = eligible[0].index;
              if (state.selected !== reached) {
                state.selected = reached;
                syncStructuralUI();
              }
            }
          }
        }
        lastFrameTs = now;

        if (state.time >= limit - 1e-4) {
          state.time = limit;
          if (state.viewMode === 'local') {
            updateLocalWindowForPlayback(dtReal);
          }
          state.playing = false;
          state.stopAt = null;
          state.replayKind = null;
          localFollowOffset = null;
          lastFrameTs = 0;
          resetClockPacing();
          finishedPlayback = true;
          syncStructuralUI();
        } else {
          if (state.viewMode === 'local') {
            updateLocalWindowForPlayback(dtReal);
          }
          activePlayback = true;
        }
      } else {
        lastFrameTs = 0;
        state.rush = 0;
      }

      renderSceneSafely();
      renderContinuousUI();

      if (finishedPlayback) {
        dispatchReviewCursor(true, now);
      } else if (activePlayback) {
        dispatchReviewCursor(false, now);
      }

      if (state.playing) {
        rafId = window.requestAnimationFrame(renderFrame);
      }
    }

    function scheduleRender() {
      if (!rafId) {
        rafId = window.requestAnimationFrame(renderFrame);
      }
    }

    function commitAndRender() {
      syncStructuralUI();
      if (state.playing) {
        lastFrameTs = 0;
      }
      scheduleRender();
    }

    /* ---------- 核心交互行为 ---------- */

    function computeEncounterReplayBounds(eventIndex, focusIdOverride) {
      var ev = getEvent(eventIndex);
      if (!ev) return { start: 0, end: duration };
      var fid = focusIdOverride !== undefined ? focusIdOverride : state.focus;
      var group = getGroupFor(eventIndex);
      var groupEvents = getFilteredGroupEvents(ev, group, fid);
      if (group && !fid) {
        var rawStart = Number.isFinite(group.start) ? Math.min(group.start, group.firstAt - 1.6) : group.firstAt - 2.0;
        var rawEnd = Number.isFinite(group.end) ? Math.max(group.end, group.lastAt + 1.6) : group.lastAt + 2.0;
        return {
          start: clamp(rawStart, 0, Math.max(0, group.firstAt - 0.35)),
          end: clamp(rawEnd, Math.min(duration, group.lastAt + 0.35), duration)
        };
      }
      var firstAt = groupEvents.length > 0 ? groupEvents[0].at : ev.at;
      var lastAt = groupEvents.length > 0 ? groupEvents[groupEvents.length - 1].at : ev.at;
      return {
        start: clamp(firstAt - 2.0, 0, firstAt),
        end: clamp(lastAt + 1.9, lastAt, duration)
      };
    }

    /* 保留公开方法：显式重演整段交锋（供历史调用方使用） */
    function replayEncounter(eventIndex) {
      var targetIdx = -1;
      if (isValidEventIndex(eventIndex) && isEventEligible(getEvent(eventIndex), state.focus)) {
        targetIdx = eventIndex;
      } else if (isValidEventIndex(state.selected) && isEventEligible(getEvent(state.selected), state.focus)) {
        targetIdx = state.selected;
      } else {
        targetIdx = findDefaultEventIndex(state.focus);
      }
      if (targetIdx < 0) return;

      var win = getWindowFor(targetIdx, state.focus);
      var bounds = computeEncounterReplayBounds(targetIdx, state.focus);

      state.selected = targetIdx;
      state.viewMode = 'local';
      state.start = win.start;
      state.end = win.end;
      lastLocalSpan = state.end - state.start;
      state.time = bounds.start;
      state.stopAt = bounds.end;
      state.replayKind = 'encounter';
      localFollowOffset = (state.time >= state.start && state.time <= state.end) ? (state.time - state.start) : null;
      resetClockPacing();
      state.playing = true;
      lastCursorEmitTs = 0;
      commitAndRender();
      dispatchReviewCursor(true);
    }

    /* 选中某条符合聚焦条件的真实事件并钻取至局部交锋（暂停于该事件时刻，不违背当前播放范围） */
    function selectEventFromUser(eventIndex) {
      var ev = getEvent(eventIndex);
      if (!ev || !isEventEligible(ev, state.focus)) return;

      state.playing = false;
      state.stopAt = null;
      state.replayKind = null;
      localFollowOffset = null;
      lastFrameTs = 0;
      resetClockPacing();

      state.selected = ev.index;
      if (state.viewMode !== 'local' || ev.at < state.start + 1.2 || ev.at > state.end - 1.2) {
        var win = getWindowFor(ev.index, state.focus);
        state.viewMode = 'local';
        state.start = win.start;
        state.end = win.end;
        lastLocalSpan = state.end - state.start;
      }
      state.time = ev.at;
      commitAndRender();
      dispatchReviewCursor(true);
    }

    function replayMatch() {
      state.time = 0;
      if (state.viewMode === 'local') {
        centerLocalWindowOn(0);
      }
      localFollowOffset = state.viewMode === 'local' ? (state.time - state.start) : null;
      state.stopAt = duration;
      state.replayKind = 'all';
      resetClockPacing();
      state.playing = true;
      lastCursorEmitTs = 0;
      commitAndRender();
      dispatchReviewCursor(true);
    }

    function togglePlay() {
      if (state.playing) {
        state.playing = false;
        state.stopAt = null;
        state.replayKind = null;
        localFollowOffset = null;
        lastFrameTs = 0;
        resetClockPacing();
        commitAndRender();
        dispatchReviewCursor(true);
        return;
      }

      var wrapped = false;
      if (state.time >= duration - 0.12) {
        state.time = 0;
        wrapped = true;
        if (state.viewMode === 'local') {
          centerLocalWindowOn(0);
        }
      } else if (state.viewMode === 'local' && (state.time < state.start || state.time > state.end)) {
        centerLocalWindowOn(state.time);
      }

      localFollowOffset = (state.viewMode === 'local' && state.time >= state.start && state.time <= state.end)
        ? (state.time - state.start)
        : null;
      state.stopAt = duration;
      state.replayKind = 'all';
      resetClockPacing();
      state.playing = true;
      lastCursorEmitTs = 0;
      commitAndRender();
      if (wrapped) {
        dispatchReviewCursor(true);
      }
    }

    /* 宿主调用暂停：冻结当前时刻并重置节拍，不触发回声游标事件 */
    function pause() {
      state.playing = false;
      state.stopAt = null;
      state.replayKind = null;
      localFollowOffset = null;
      lastFrameTs = 0;
      resetClockPacing();
      if (rafId) {
        window.cancelAnimationFrame(rafId);
        rafId = 0;
      }
      syncStructuralUI();
      renderContinuousUI();
      renderSceneSafely();
    }

    /* 宿主定位游标：强制暂停、重置节拍、定位并在局部视角居中，绝不回声 spla-review-cursor */
    function setPositionMs(ms) {
      var parsed = Number(ms);
      if (ms === null || ms === undefined || ms === '' || typeof ms === 'boolean' || !Number.isFinite(parsed)) {
        return;
      }
      var nextTime = clamp(parsed / 1000, 0, duration);
      state.playing = false;
      state.stopAt = null;
      state.replayKind = null;
      localFollowOffset = null;
      lastFrameTs = 0;
      resetClockPacing();
      if (rafId) {
        window.cancelAnimationFrame(rafId);
        rafId = 0;
      }

      state.time = nextTime;
      if (state.viewMode === 'local') {
        centerLocalWindowOn(nextTime);
      }
      syncSelectedNearTime(nextTime);

      lastCursorEmitTs = 0;
      lastCursorEmitMs = Math.round(nextTime * 1000);

      syncStructuralUI();
      renderContinuousUI();
      renderSceneSafely();
      stageMedia?.refreshDock(true);
    }

    function setSpeed(speedVal) {
      const original = speedVal === 'original';
      const speed = original ? 1 : Number(speedVal);
      if (![0.5, 1, 2].includes(speed)) return;
      state.originalSpeed = original;
      state.speed = speed;
      resetClockPacing();
      syncStructuralUI();
      scheduleRender();
    }

    function prepareMediaReturn(mediaId, isWholeMatch, pointer) {
      if (!dom.stageHost || !stageMedia) return null;

      var ev = window.CometHoverMotion.findReturnEvent(model.events, mediaId, Math.round(state.time * 1000),
        function (event) {return isEventEligible(event, state.focus);}, lastOpenedSourceIndex, isWholeMatch === true);
      // A longer highlight can include a nearby event just outside the previous zoom.
      // Reveal its actual node without moving the viewer's paused frame.
      if (ev && scene && state.viewMode === 'local' && !scene.eventAnchor(ev.index)
          && Math.abs(ev.at - state.time) <= 20 && (ev.at < state.start || ev.at > state.end)) {
        state.start = Math.max(0, Math.min(state.start, ev.at - 1));
        state.end = Math.min(duration, Math.max(state.end, ev.at + 1));
        lastLocalSpan = state.end - state.start;
        syncStructuralUI();
        renderContinuousUI();
        renderSceneSafely();
      }
      dom.stageHost.scrollIntoView({block: 'nearest', behavior: 'instant'});
      var fileOffsetMs = ev ? ev.mediaOffsetMs + Math.round(state.time * 1000) - Math.round(ev.at * 1000) : -1;
      var destination = stageMedia.prepareReturn(ev, fileOffsetMs, pointer);
      return destination || stageMedia.prepareDockReturn();
    }

    function syncMediaReturn() {
      if (!dom.stageHost || !stageMedia) return null;
      var synced = stageMedia.syncReturnGeometry();
      if (synced && synced.rect) return synced;
      return stageMedia.dockGeometry();
    }

    /* 视图切换（局部交锋 / 全局战图）：严禁改变当前时间、播放状态或播放边界 */
    function setViewMode(mode) {
      if (mode !== 'local' && mode !== 'full') return;
      if (state.viewMode === mode) return;
      if (mode === 'full') {
        var prevSpan = state.end - state.start;
        if (Number.isFinite(prevSpan) && prevSpan >= 6 && prevSpan < duration - 0.5) {
          lastLocalSpan = prevSpan;
        }
        state.viewMode = 'full';
        state.start = 0;
        state.end = duration;
        localFollowOffset = null;
      } else {
        state.viewMode = 'local';
        centerLocalWindowOn(state.time);
        localFollowOffset = state.playing
          ? clamp(state.time - state.start, 0, Math.max(0.1, state.end - state.start))
          : null;
      }
      syncStructuralUI();
      scheduleRender();
    }

    /* 仅聚焦本人+指定对手，严禁改变当前时间、公共游标、窗口或播放进程；
       若当前选中事件不匹配新聚焦，仅更新选中为当前时刻最近匹配事件（或 -1） */
    function setFocus(opponentIdOrNull) {
      var next = opponentIdOrNull && opponentIdSet.has(opponentIdOrNull) ? opponentIdOrNull : null;
      if (state.focus === next) return;
      state.focus = next;

      var curEv = getEvent(state.selected);
      if (!curEv || !isEventEligible(curEv, next)) {
        state.selected = findNearestEventIndex(state.time, next);
        if (state.playing && state.replayKind !== 'all') {
          // The old single-event bounds no longer describe the selected opponent.
          pause();
          return;
        }
      }

      syncStructuralUI();
      scheduleRender();
    }

    function toggleFocus(opponentId) {
      if (!opponentIdSet.has(opponentId)) return;
      setFocus(state.focus === opponentId ? null : opponentId);
    }

    function findNearestEventIndex(t, focusId) {
      var eligible = getEligibleEvents(focusId !== undefined ? focusId : state.focus);
      if (eligible.length === 0) return -1;
      var bestIdx = eligible[0].index;
      var bestDist = Math.abs(eligible[0].at - t);
      for (var i = 1; i < eligible.length; i++) {
        var d = Math.abs(eligible[i].at - t);
        if (d < bestDist) {
          bestDist = d;
          bestIdx = eligible[i].index;
        }
      }
      return bestIdx;
    }

    /* 按真实事件顺序步进（上一条 / 下一条），严格过滤当前聚焦且支持事件 ID=0 与重复时间戳 */
    function stepEvent(delta) {
      var eligible = getEligibleEvents(state.focus);
      if (eligible.length === 0) return;

      var curPos = findEligiblePosition(eligible, state.selected);
      var nextPos;
      if (curPos >= 0) {
        nextPos = clamp(curPos + delta, 0, eligible.length - 1);
      } else if (delta > 0) {
        nextPos = 0;
        for (var i = 0; i < eligible.length; i++) {
          if (eligible[i].at > state.time + 1e-4) {
            nextPos = i;
            break;
          }
        }
      } else {
        nextPos = eligible.length - 1;
        for (var j = eligible.length - 1; j >= 0; j--) {
          if (eligible[j].at < state.time - 1e-4) {
            nextPos = j;
            break;
          }
        }
      }

      var nextEv = eligible[nextPos];
      if (!nextEv) return;

      state.playing = false;
      state.stopAt = null;
      state.replayKind = null;
      localFollowOffset = null;
      lastFrameTs = 0;
      resetClockPacing();

      state.selected = nextEv.index;

      if (state.viewMode === 'local') {
        if (nextEv.at < state.start + 1.0 || nextEv.at > state.end - 1.0) {
          var win = getWindowFor(nextEv.index, state.focus);
          state.start = win.start;
          state.end = win.end;
          lastLocalSpan = state.end - state.start;
        }
      }
      state.time = nextEv.at;
      commitAndRender();
      dispatchReviewCursor(true);
    }

    /* 手动拖动时间：暂停并重置节拍，保留聚焦过滤与真实事件顺序 */
    function handleManualSeek(seconds, source) {
      var nextTime = clamp(seconds, 0, duration);
      state.playing = false;
      state.stopAt = null;
      state.replayKind = null;
      localFollowOffset = null;
      lastFrameTs = 0;
      resetClockPacing();
      state.time = nextTime;

      if (state.viewMode === 'local' && (source === 'overview' || source === 'keyboard')) {
        if (nextTime < state.start + 0.4 || nextTime > state.end - 0.4) {
          centerLocalWindowOn(nextTime);
        }
      }

      /* 拖动到另一处匹配事件附近时按真实时序同步详情；停留在同时间多事件上时不打乱手动选择 */
      syncSelectedNearTime(state.time);

      commitAndRender();
      dispatchReviewCursor(true);
    }

    function setTheme(themeOrDark) {
      var nextDark;
      if (typeof themeOrDark === 'string') {
        var norm = themeOrDark.trim().toLowerCase();
        if (norm === 'light') nextDark = false;
        else if (norm === 'dark') nextDark = true;
        else return;
      } else if (typeof themeOrDark === 'boolean') {
        nextDark = themeOrDark;
      } else {
        return;
      }
      state.dark = nextDark;
      syncStructuralUI();
      scheduleRender();
    }

    function toggleViewportNarrow() {
      state.viewportNarrow = !state.viewportNarrow;
      syncStructuralUI();
      /* 等待布局宽度变更后触发两次 rAF，使画布按新宽度重绘 */
      window.requestAnimationFrame(function () {
        scheduleRender();
      });
    }

    /* ---------- 大图 / 静音短视频预览 ---------- */

    /* ---------- 事件绑定 ---------- */

    if (dom.btnTheme) {
      dom.btnTheme.addEventListener('click', function () {
        setTheme(!state.dark);
      });
    }

    if (dom.btnViewport) {
      dom.btnViewport.addEventListener('click', function () {
        toggleViewportNarrow();
      });
    }

    if (dom.btnReplay) {
      dom.btnReplay.addEventListener('click', function () {
        replayMatch();
      });
    }

    if (dom.btnPlay) {
      dom.btnPlay.addEventListener('click', function () {
        togglePlay();
      });
    }

    if (dom.btnPrevEvent) {
      dom.btnPrevEvent.addEventListener('click', function () {
        stepEvent(-1);
      });
    }

    if (dom.btnNextEvent) {
      dom.btnNextEvent.addEventListener('click', function () {
        stepEvent(1);
      });
    }

    if (dom.btnViewLocal) {
      dom.btnViewLocal.addEventListener('click', function () {
        setViewMode('local');
      });
    }

    if (dom.btnViewFull) {
      dom.btnViewFull.addEventListener('click', function () {
        setViewMode('full');
      });
    }

    if (dom.btnClearFocus) {
      dom.btnClearFocus.addEventListener('click', function () {
        setFocus(null);
      });
    }

    if (dom.stageFocusChip) {
      dom.stageFocusChip.addEventListener('click', function () {
        setFocus(null);
      });
    }

    if (dom.paletteButton) {
      dom.paletteButton.addEventListener('click', function () {
        state.palette = (state.palette + 1) % 5;
        if (paletteKey) {
          try { window.localStorage.setItem(paletteKey, String(state.palette)); }
          catch { /* The current view still keeps the chosen colors in memory. */ }
        }
        syncParticipantColors();
        renderSceneSafely();
      });
    }

    for (var sbi = 0; sbi < dom.speedButtons.length; sbi++) {
      dom.speedButtons[sbi].addEventListener('click', function () {
        var spd = this.getAttribute('data-speed');
        setSpeed(spd);
      });
    }

    if (dom.featuresRail) {
      dom.featuresRail.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-action="select-feature"]');
        if (!btn || btn.disabled || btn.hidden) return;
        var idx = Number(btn.getAttribute('data-event'));
        var ev = getEvent(idx);
        if (ev && isEventEligible(ev, state.focus)) {
          selectEventFromUser(idx);
        }
      });
    }

    if (dom.matchupsGrid) {
      dom.matchupsGrid.addEventListener('keydown', function (e) {
        if ((e.key === 'Enter' || e.key === ' ') && e.target.closest('.opp-tag, .opp-badge-chip')) {
          e.preventDefault();
          if (!e.repeat) e.target.closest('.opponent-card').querySelector('.opp-select').click();
        }
      });
      dom.matchupsGrid.addEventListener('click', function (e) {
        var card = e.target.closest('.opponent-card[data-opponent-id]');
        if (!card) return;
        var oppId = card.getAttribute('data-opponent-id');
        if (oppId) toggleFocus(oppId);
      });
    }

    if (dom.encounterEvents) {
      dom.encounterEvents.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-action="select-event"]');
        if (!btn) return;
        var idx = Number(btn.getAttribute('data-event'));
        var ev = getEvent(idx);
        if (ev && isEventEligible(ev, state.focus)) {
          selectEventFromUser(idx);
        }
      });
    }

    if (dom.detailAttribution) {
      dom.detailAttribution.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-action="focus-opponent"]');
        if (!btn) return;
        var oppId = btn.getAttribute('data-opponent-id');
        if (oppId) toggleFocus(oppId);
      });
    }

    window.addEventListener('spla-event-media-unavailable', function () {
      if (dom.playbackStatusText) dom.playbackStatusText.textContent = '片段暂不可用';
    });

    (() => {
      const disclosures = Array.from(document.querySelectorAll('details[data-dismissible]'));
      if (!disclosures.length) return;

      const closeDisclosure = (details, restoreFocus = false) => {
        if (!details.open) return;
        details.open = false;
        if (restoreFocus) {
          details.querySelector('summary')?.focus();
        }
      };

      document.addEventListener('pointerdown', (event) => {
        for (const details of disclosures) {
          if (details.open && !details.contains(event.target)) {
            closeDisclosure(details);
          }
        }
      });

      document.addEventListener('keydown', (event) => {
        if (event.key !== 'Escape') return;
        for (const details of disclosures) {
          if (details.open) {
            event.preventDefault();
            closeDisclosure(details, true);
          }
        }
      });

      for (const details of disclosures) {
        details.addEventListener('focusout', (event) => {
          if (details.open && event.relatedTarget && !details.contains(event.relatedTarget)) {
            closeDisclosure(details);
          }
        });
      }
    })();

    // Independent of the match clock: browsing a range never seeks the local media or OBS.
    let manualViewUntil = 0;
    let manualViewHeld = false;
    function setManualViewport(start, end) {
      const width = Math.min(duration, Math.max(Math.min(6, duration), end - start));
      const left = clamp((start + end - width) / 2, 0, duration - width);
      state.start = left;
      state.end = left + width;
      state.viewMode = width >= duration - 0.01 ? 'full' : 'local';
      if (state.viewMode === 'local') lastLocalSpan = width;
      localFollowOffset = null;
      manualViewUntil = performance.now() + 2500;
      syncStructuralUI();
      scheduleRender();
    }

    const viewInputs = [];
    for (const surface of [dom.stageHost, dom.overviewTrack]) {
      if (!surface) continue;
      const isOverview = surface === dom.overviewTrack;
      const bounds = () => isOverview ? surface.getBoundingClientRect() : scene?.plotBounds();
      viewInputs.push(window.CometViewport.install(surface, {
        overview: isOverview,
        getViewport: () => ({start: state.start, end: state.end, duration}),
        setViewport: setManualViewport,
        getBounds: bounds,
        enabledTarget: e => isOverview || e.target.tagName === 'CANVAS',
        onEditing: active => { manualViewHeld = active; manualViewUntil = performance.now() + 2500; }
      }));
    }
    function zoomAtPlayhead(factor) {
      const span = state.end - state.start;
      let width = factor < 1 && state.viewMode === 'full' ? Math.min(18, span * factor) : span * factor;
      width = clamp(width, Math.min(6, duration), duration);
      setManualViewport(state.time - width / 2, state.time + width / 2);
    }

    /* 全局缩览拖动定位（支持鼠标与触控） */
    var draggingOverview = false;

    function seekFromOverviewClientX(clientX) {
      if (!dom.overviewTrack) return;
      var rect = dom.overviewTrack.getBoundingClientRect();
      if (!rect.width) return;
      var ratio = clamp((clientX - rect.left) / rect.width, 0, 1);
      handleManualSeek(ratio * duration, 'overview');
    }

    if (dom.overviewTrack) {
      dom.overviewTrack.addEventListener('pointerdown', function (e) {
        if (e.button !== 0 || !e.isPrimary) return;
        draggingOverview = true;
        if (dom.overviewTrack.setPointerCapture) {
          try {
            dom.overviewTrack.setPointerCapture(e.pointerId);
          } catch (_err) {}
        }
        seekFromOverviewClientX(e.clientX);
      });

      dom.overviewTrack.addEventListener('pointermove', function (e) {
        if (!draggingOverview) return;
        seekFromOverviewClientX(e.clientX);
      });

      function endOverviewDrag(e) {
        if (!draggingOverview) return;
        draggingOverview = false;
        if (dom.overviewTrack.releasePointerCapture) {
          try {
            dom.overviewTrack.releasePointerCapture(e.pointerId);
          } catch (_err) {}
        }
      }
      dom.overviewTrack.addEventListener('pointerup', endOverviewDrag);
      dom.overviewTrack.addEventListener('pointercancel', endOverviewDrag);
    }

    /* 优雅键盘控制：Space、左右微调时间、上下切换事件、R 重演、F 全局、Esc 解除聚焦/关闭预览 */
    window.addEventListener('keydown', function (e) {
      if (e.defaultPrevented) return;
      var tag = e.target && e.target.tagName ? e.target.tagName.toUpperCase() : '';
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (e.target && e.target.isContentEditable)) {
        return;
      }

      var modalOpen = Boolean(dom.mediaModal && !dom.mediaModal.hidden);

      if (e.key === 'Escape') {
        if (modalOpen) return;  // The dialog handles Escape and restores focus to the photograph.
        if (state.focus !== null) {
          setFocus(null);
        }
        return;
      }

      if (modalOpen || e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === '+' || e.key === '=' || e.key === '-') {
        e.preventDefault();
        zoomAtPlayhead(e.key === '-' ? 2 : 0.5);
        return;
      }

      if (e.code === 'Space' || e.key === ' ') {
        if (tag === 'A' || tag === 'BUTTON' || tag === 'SUMMARY') return;
        e.preventDefault();
        if (!e.repeat) togglePlay();
        return;
      }

      if (e.key === 'ArrowLeft') {
        e.preventDefault();
        var isOverview = e.target === dom.overviewTrack;
        var stepBack = e.shiftKey ? 1 : 5;
        handleManualSeek(state.time - stepBack, isOverview ? 'overview' : 'keyboard');
        return;
      }

      if (e.key === 'ArrowRight') {
        e.preventDefault();
        var isOverviewFwd = e.target === dom.overviewTrack;
        var stepFwd = e.shiftKey ? 1 : 5;
        handleManualSeek(state.time + stepFwd, isOverviewFwd ? 'overview' : 'keyboard');
        return;
      }

      if (e.key === 'Home' && e.target === dom.overviewTrack) {
        e.preventDefault();
        handleManualSeek(0, 'overview');
        return;
      }

      if (e.key === 'End' && e.target === dom.overviewTrack) {
        e.preventDefault();
        handleManualSeek(duration, 'overview');
        return;
      }

      if (e.key === 'ArrowUp' || e.key === '[') {
        e.preventDefault();
        stepEvent(-1);
        return;
      }

      if (e.key === 'ArrowDown' || e.key === ']') {
        e.preventDefault();
        stepEvent(1);
        return;
      }

      if ((e.key === 'r' || e.key === 'R') && !e.metaKey && !e.ctrlKey && !e.altKey) {
        e.preventDefault();
        replayMatch();
        return;
      }

      if ((e.key === 'f' || e.key === 'F') && !e.metaKey && !e.ctrlKey && !e.altKey) {
        e.preventDefault();
        setViewMode(state.viewMode === 'full' ? 'local' : 'full');
      }
    });

    if (reducedQuery && typeof reducedQuery.addEventListener === 'function') {
      reducedQuery.addEventListener('change', function (ev) {
        state.reduced = Boolean(ev.matches);
        if (stageMedia) stageMedia.motionPreferenceChanged();
        syncStructuralUI();
        scheduleRender();
      });
    }

    window.addEventListener('resize', function () {
      scheduleRender();
    });

    window.addEventListener('pagehide', function () {
      viewInputs.forEach(input => input.destroy());
      if (stageMedia) stageMedia.destroy();
      if (rafId) {
        window.cancelAnimationFrame(rafId);
        rafId = 0;
      }
      evidence.destroy();
      if (scene && typeof scene.destroy === 'function') {
        scene.destroy();
      }
    });

    /* ---------- 初始装配与首屏启动（始终以暂停态停在宿主给定位置，不触发回声） ---------- */

    buildHeader();
    buildScoreboard();
    buildFeaturesRail();
    buildOverviewTimeline();
    buildOpponentCards();

    var initEv = getEvent(state.selected);
    if (initEv && !isEventEligible(initEv, state.focus)) {
      initEv = null;
      state.selected = -1;
    }
    if (initialPositionSec !== null) {
      state.time = initialPositionSec;
      if (!hasExplicitEventParam) {
        state.selected = findNearestEventIndex(state.time, state.focus);
      }
      if (state.viewMode === 'local') {
        centerLocalWindowOn(state.time);
      } else {
        state.start = 0;
        state.end = duration;
      }
    } else if (state.viewMode === 'local' && initEv) {
      var initWin = getWindowFor(initEv.index, state.focus);
      state.start = initWin.start;
      state.end = initWin.end;
      lastLocalSpan = state.end - state.start;
      state.time = initEv.at;
    } else if (state.viewMode === 'local') {
      state.time = 0;
      centerLocalWindowOn(0);
    } else {
      state.viewMode = 'full';
      state.start = 0;
      state.end = duration;
      state.time = initEv ? initEv.at : 0;
    }

    state.playing = false;
    state.stopAt = null;
    state.replayKind = null;
    state.rush = 0;
    localFollowOffset = null;
    lastCursorEmitTs = 0;
    lastCursorEmitMs = Math.round(clamp(state.time, 0, duration) * 1000);

    syncStructuralUI();
    renderContinuousUI();
    renderSceneSafely();

    syncVolume(false);

    /* 暴露宿主联调与控制接口 */
    window.CometUI = {
      restoreAttribution: restoreAttribution,
      setStill: (index, url) => evidence.picture(index, url, 'frame'),
      getState: function () {
        return Object.assign({}, state);
      },
      pause: pause,
      setPositionMs: setPositionMs,
      openCurrentPreview: () => Boolean(stageMedia?.openCurrent()),
      prepareMediaReturn: prepareMediaReturn,
      syncMediaReturn: syncMediaReturn,
      setHoverFrame: function (token, sourceIndex, dataUrl, offsetMs) {
        return Boolean(stageMedia && stageMedia.setFrame(token, sourceIndex, dataUrl, offsetMs));
      },
      dismissHover: function () {if (stageMedia) stageMedia.dismiss();},
      setTheme: setTheme,
      setVisuals: function (options) {
        state.visuals = options;
        syncParticipantColors();
        scheduleRender();
      },
      replayEncounter: replayEncounter,
      replay: replayMatch,
      togglePlay: togglePlay,
      setSpeed: setSpeed,
      setViewMode: setViewMode,
      setFocus: setFocus,
      stepEvent: stepEvent,
      selectEvent: function (idx) {
        selectEventFromUser(idx);
      }
    };
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
