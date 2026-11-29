(function () {
  'use strict';

  const kinds = new Set(['kill', 'death', 'wipe_ally', 'wipe_enemy']);
  const tradeWindow = 2; // Same confirmation interval as the match story.
  const BADGE_STATUSES = new Set(['unknown', 'empty', 'observed']);

  function decodeSvgDataSafe(dataUrl) {
    const commaIdx = dataUrl.indexOf(',');
    if (commaIdx < 0) return '';
    const meta = dataUrl.slice(0, commaIdx);
    const body = dataUrl.slice(commaIdx + 1);
    try {
      if (/;base64/i.test(meta) && typeof atob === 'function') {
        return atob(body.replace(/\s+/g, ''));
      }
      return decodeURIComponent(body);
    } catch (_err) {
      return body;
    }
  }

  function sanitizeUrl(raw, allowImageData) {
    if (typeof raw !== 'string') return null;
    const s = raw.trim();
    if (!s || /[\u0000-\u001f\u007f]/.test(s)) return null;
    if (allowImageData && /^data:image\/(?:png|jpe?g|webp|gif|avif|bmp|x-icon|vnd\.microsoft\.icon|svg\+xml)(?:;[a-z0-9.+-]+(?:=[a-z0-9.+-]+)?)*,/i.test(s)) {
      if (/^data:image\/svg\+xml/i.test(s)) {
        const decoded = decodeSvgDataSafe(s);
        if (/<script\b|javascript:|vbscript:|on[a-z]+\s*=/i.test(decoded)) return null;
      }
      return s;
    }
    if (/^\/\//.test(s)) return null;
    if (/^(?:file:\/\/|qrc:\/\/|qrc:\/)/i.test(s)) return s;
    if (/^https?:\/\/(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?(?:\/|$)/i.test(s)) return s;
    if (!/^[a-z][a-z0-9+.-]*:/i.test(s)) return s;
    return null;
  }

  function normalizeBadges(rawBadges, rawStatus) {
    const list = [];
    if (Array.isArray(rawBadges)) {
      const prepared = rawBadges
        .filter(item => item && typeof item === 'object')
        .map((item, idx) => {
          const slotNum = Number(item.slot);
          const icon = sanitizeUrl(item.icon || item.url || item.src, true);
          const label = typeof item.label === 'string' ? item.label.trim() : '';
          return {
            slot: Number.isFinite(slotNum) ? slotNum : idx,
            order: idx,
            icon,
            label
          };
        })
        .filter(item => Boolean(item.icon || item.label));

      prepared.sort((a, b) => a.slot - b.slot || a.order - b.order);
      for (let i = 0; i < Math.min(3, prepared.length); i++) {
        list.push({
          slot: prepared[i].slot,
          icon: prepared[i].icon,
          label: prepared[i].label
        });
      }
    }

    const statusLower = typeof rawStatus === 'string' ? rawStatus.trim().toLowerCase() : '';
    let badgeStatus = BADGE_STATUSES.has(statusLower) ? statusLower : (list.length > 0 ? 'observed' : 'unknown');
    if (badgeStatus === 'observed' && list.length === 0) {
      badgeStatus = 'empty';
    }
    return {badges: list, badgeStatus};
  }

  function normalizeEventKind(rawEvent) {
    const k = String(rawEvent.kind || rawEvent.type || '').trim().toLowerCase();
    if (k === 'kill' || k === 'splat' || k === 'ko') return {kind: 'kill', environment: false};
    if (k === 'death' || k === 'killed' || k === 'splatted') {
      return {kind: 'death', environment: rawEvent.environment === true};
    }
    if (k === 'environment' || k === 'fall' || k === 'hazard' || k === 'env_death') {
      return {kind: 'death', environment: true};
    }
    if (k === 'wipe_enemy' || k === 'wipeout_enemy' || k === 'enemy_wipe') return {kind: 'wipe_enemy', environment: false};
    if (k === 'wipe_ally' || k === 'wipeout_ally' || k === 'ally_wipe') return {kind: 'wipe_ally', environment: false};
    return {kind: k, environment: rawEvent.environment === true};
  }

  function parseStrictFinite(v) {
    if (v === null || v === undefined || v === '' || typeof v === 'boolean') return NaN;
    const n = Number(v);
    return Number.isFinite(n) ? n : NaN;
  }

  function resolveEventAt(rawEvent) {
    if (rawEvent == null) return NaN;
    if (typeof rawEvent === 'number') return rawEvent;
    const direct = parseStrictFinite(rawEvent.at);
    if (Number.isFinite(direct)) return direct;
    const ms = parseStrictFinite(rawEvent.atMs ?? rawEvent.at_ms ?? rawEvent.positionMs ?? rawEvent.position_ms);
    if (Number.isFinite(ms)) return ms / 1000;
    const alt = parseStrictFinite(rawEvent.time ?? rawEvent.t ?? rawEvent.timeSec ?? rawEvent.time_sec);
    if (Number.isFinite(alt)) return alt;
    return NaN;
  }

  function resolveDuration(match) {
    const meta = match.meta && typeof match.meta === 'object' ? match.meta : {};
    const summary = match.summary && typeof match.summary === 'object' ? match.summary : {};
    const secCandidates = [
      match.duration, match.durationSec, match.duration_sec,
      meta.duration, meta.durationSec, meta.duration_sec,
      summary.duration, summary.durationSec, summary.duration_sec
    ];
    for (const c of secCandidates) {
      if (c != null && c !== '' && Number.isFinite(Number(c)) && Number(c) > 0) {
        return Number(c);
      }
    }
    const msCandidates = [match.durationMs, match.duration_ms, meta.durationMs, meta.duration_ms, summary.durationMs];
    for (const c of msCandidates) {
      if (c != null && c !== '' && Number.isFinite(Number(c)) && Number(c) > 0) {
        return Number(c) / 1000;
      }
    }
    return 0;
  }

  function streakCount(event) {
    for (const tag of event.tags) {
      const count = /^(\d+)\s*连杀$/.exec(tag);
      if (count) return Number(count[1]);
    }
    return 1;
  }

  function groupEvents(events, duration) {
    const sets = events.map(event => [event]);
    const paired = new Set();

    function join(a, b) {
      const first = sets[a.index];
      const second = sets[b.index];
      if (first === second) return;
      for (const member of second) {
        first.push(member);
        sets[member.index] = first;
      }
    }

    // Use the game's verified streak annotations. Two nearby fights alone
    // do not establish a streak or simultaneous opponents.
    let lastKill = null;
    const trades = events.filter(e => e.kind === 'death' && e.opponent && e.tags.includes('同归于尽'));
    for (const event of events) {
      if (event.kind !== 'kill') continue;
      const count = streakCount(event);
      if (lastKill && count > 1 && count === streakCount(lastKill) + 1) join(lastKill, event);
      lastKill = event;
      if (!event.opponent || !event.tags.includes('同归于尽')) continue;
      let nearest;
      for (const death of trades) {
        if (paired.has(death.index) || death.opponent !== event.opponent) continue;
        const delta = Math.abs(death.at - event.at);
        if (delta <= tradeWindow && (!nearest || delta < Math.abs(nearest.at - event.at))) nearest = death;
      }
      if (nearest) {
        join(event, nearest);
        event.tradePartner = nearest.index;
        nearest.tradePartner = event.index;
        paired.add(nearest.index);
        paired.add(event.index);
      }
    }

    const groups = [...new Set(sets)].map((members, id) => {
      members.sort((a, b) => a.index - b.index);
      const firstAt = members[0].at;
      const lastAt = members[members.length - 1].at;
      return {
        id, firstAt, lastAt, events: members,
        start: Math.max(0, firstAt - (members.length > 1 ? 2.5 : 1.65)),
        end: Math.min(duration, lastAt + 1.9),
        opponents: [...new Set(members.map(event => event.opponent).filter(Boolean))],
        kills: members.filter(e => e.kind === 'kill').length,
        deaths: members.filter(e => e.kind === 'death').length,
        trade: members.some(e => paired.has(e.index)),
        wipe: members.some(e => e.kind.startsWith('wipe_'))
      };
    });
    // Separate the drawn approach/departure arcs for adjacent bouts. The
    // recorded timestamps themselves (including equal timestamps) never move.
    for (let i = 1; i < groups.length; i++) {
      const before = groups[i - 1], after = groups[i];
      if (before.lastAt < after.firstAt && before.end > after.start) {
        const between = (before.lastAt + after.firstAt) / 2;
        before.end = Math.min(before.end, between);
        after.start = Math.max(after.start, between);
      }
    }
    return groups;
  }

  // Strength of the active trail. A zero-weight opponent still has a resting hairline.
  function laneVisibilityWeights(laneEventTimes, time, focusId, reduced, windowRadius = 0) {
    if (focusId != null && focusId !== '') return [1, 1, 1, 1, 1];
    const out = [1, 0, 0, 0, 0];
    if (!Number.isFinite(time) || !laneEventTimes) return out;
    for (let l = 1; l < 5; l++) {
      const times = laneEventTimes[l];
      const n = times ? times.length : 0;
      if (n === 0) continue;
      let lo = 0;
      let hi = n;
      while (lo < hi) {
        const mid = (lo + hi) >>> 1;
        if (times[mid] < time) lo = mid + 1;
        else hi = mid;
      }
      let dist = Infinity;
      if (lo < n) dist = times[lo] - time;
      if (lo > 0) {
        const prevDist = time - times[lo - 1];
        if (prevDist < dist) dist = prevDist;
      }
      // A score anchor reserves every lane that can become active while on screen.
      // For the tracks themselves the radius is zero and the clock is a single point.
      dist = Math.max(0, dist - windowRadius);
      if (!Number.isFinite(dist) || dist >= 20) {
        out[l] = 0;
      } else if (reduced || dist <= 17) {
        out[l] = 1;
      } else {
        const u = (20 - dist) / 3;
        out[l] = u * u * (3 - 2 * u);
      }
    }
    return out;
  }

  function create(match = {}) {
    const safeMatch = match && typeof match === 'object' ? match : {};
    const rawLanes = Array.isArray(safeMatch.lanes) ? safeMatch.lanes : [];
    const roster = new Map();
    const aliasToCanonical = new Map();
    const canonicalIds = ['self', 'enemy-1', 'enemy-2', 'enemy-3', 'enemy-4'];

    for (let i = 0; i < rawLanes.length; i++) {
      const lane = rawLanes[i];
      if (!lane || typeof lane !== 'object') continue;
      const lid = typeof lane.id === 'string' && lane.id.trim() ? lane.id.trim() : (typeof lane.slot === 'string' && lane.slot.trim() ? lane.slot.trim() : '');
      if (lid && canonicalIds.includes(lid)) {
        roster.set(lid, lane);
        aliasToCanonical.set(lid, lid);
      }
    }
    // Positional fallback if native supplies 5 lanes with custom IDs
    let nextEnemySlot = 1;
    for (let i = 0; i < rawLanes.length; i++) {
      const lane = rawLanes[i];
      if (!lane || typeof lane !== 'object') continue;
      const lid = typeof lane.id === 'string' && lane.id.trim() ? lane.id.trim() : '';
      if (lid && aliasToCanonical.has(lid)) continue;
      const targetId = (i === 0 || lane.isSelf || lane.role === 'self') && !roster.has('self')
        ? 'self'
        : (nextEnemySlot <= 4 ? 'enemy-' + nextEnemySlot++ : null);
      if (targetId && !roster.has(targetId)) {
        roster.set(targetId, lane);
        if (lid) aliasToCanonical.set(lid, targetId);
      }
    }

    const lanes = canonicalIds.map((id, index) => {
      const raw = roster.get(id) || {};
      const weaponIcon = sanitizeUrl(raw.weaponIcon || raw.weapon_icon, true);
      const badgeInfo = normalizeBadges(raw.badges, raw.badgeStatus !== undefined ? raw.badgeStatus : raw.badge_status);
      const label = (typeof raw.label === 'string' && raw.label.trim())
        ? raw.label.trim()
        : ((typeof raw.name === 'string' && raw.name.trim()) ? raw.name.trim() : (index ? '对手 ' + index : '本人'));
      const weapon = (typeof raw.weapon === 'string' && raw.weapon.trim())
        ? raw.weapon.trim()
        : ((typeof raw.weaponName === 'string' && raw.weaponName.trim()) ? raw.weaponName.trim() : ((typeof raw.weapon_name === 'string' && raw.weapon_name.trim()) ? raw.weapon_name.trim() : ''));
      return {
        id,
        label,
        weapon,
        weaponIcon,
        portraitIcon: sanitizeUrl(raw.portraitIcon, true),
        species: ['squid', 'octopus'].includes(raw.species) ? raw.species : null,
        badges: badgeInfo.badges,
        badgeStatus: badgeInfo.badgeStatus,
        kills: 0,
        deaths: 0,
        tags: []
      };
    });

    const self = lanes[0], opponents = lanes.slice(1);
    const byOpponent = new Map(opponents.map(lane => [lane.id, lane]));
    for (const rival of safeMatch.rivals || []) {
      if (!rival || typeof rival !== 'object') continue;
      const rawId = rival.id || rival.laneId || rival.opponent || '';
      const mappedId = aliasToCanonical.get(rawId) || rawId;
      const lane = byOpponent.get(mappedId);
      const tagLabel = rival.label || rival.tag || rival.title || '';
      if (lane && typeof tagLabel === 'string' && tagLabel.trim() && !lane.tags.includes(tagLabel.trim())) {
        lane.tags.push(tagLabel.trim());
        if (typeof rival.description === 'string' && rival.description.trim()) {
          (lane.tagHelp ||= Object.create(null))[tagLabel.trim()] = rival.description.trim();
        }
      }
    }

    const rawEventsInput = Array.isArray(safeMatch.events) ? safeMatch.events.slice() : [];
    const baseEventCount = rawEventsInput.length;

    // Adapt top-level unknown_deaths when supplied as an array of timestamped entries without duplicating existing events
    let unknownDeathsCount = 0;
    const rawUnknown = safeMatch.unknown_deaths !== undefined ? safeMatch.unknown_deaths : safeMatch.unknownDeaths;
    if (typeof rawUnknown === 'number' && Number.isFinite(rawUnknown) && rawUnknown > 0) {
      unknownDeathsCount = Math.round(rawUnknown);
    } else if (Array.isArray(rawUnknown)) {
      unknownDeathsCount = rawUnknown.length;
      for (const item of rawUnknown) {
        const at = resolveEventAt(item);
        if (!Number.isFinite(at) || at < 0) continue;
        const alreadyPresent = rawEventsInput.some(ev => {
          if (!ev) return false;
          const nk = normalizeEventKind(ev);
          const evAt = resolveEventAt(ev);
          return nk.kind === 'death' && !ev.opponent && Number.isFinite(evAt) && Math.abs(evAt - at) <= 0.05;
        });
        if (!alreadyPresent) {
          const obj = item && typeof item === 'object' ? item : {};
          rawEventsInput.push({
            kind: 'death',
            at,
            opponent: null,
            environment: obj.environment === true,
            label: typeof obj.label === 'string' ? obj.label : '',
            tags: Array.isArray(obj.tags) ? obj.tags : [],
            frame: obj.frame || null,
            video: obj.video || null
          });
        }
      }
    }

    const entries = rawEventsInput.map((event, sourceIndex) => {
      if (!event || typeof event !== 'object') return null;
      const nk = normalizeEventKind(event);
      const at = resolveEventAt(event);
      if (!kinds.has(nk.kind) || !Number.isFinite(at) || at < 0) return null;
      return {event, nk, at, sourceIndex};
    }).filter(Boolean).sort((a, b) => a.at - b.at || a.sourceIndex - b.sourceIndex);

    const indices = new Map();
    for (let i = 0; i < entries.length; i++) {
      if (entries[i].sourceIndex < baseEventCount) {
        indices.set(entries[i].sourceIndex, i);
      }
    }

    const events = entries.map(({event, nk, at, sourceIndex}, index) => {
      const kind = nk.kind;
      const isDuel = kind === 'kill' || kind === 'death';
      const environment = kind === 'death' && nk.environment;
      const rawOpp = event.opponent ?? event.opponentId ?? event.opponent_id ?? null;
      const mappedOpp = typeof rawOpp === 'string' ? (aliasToCanonical.get(rawOpp) || rawOpp) : null;
      const opponent = isDuel && !environment && mappedOpp ? byOpponent.get(mappedOpp) : null;
      if (isDuel) {
        const column = kind === 'kill' ? 'kills' : 'deaths';
        self[column]++;
        if (opponent) opponent[column]++;
      }
      const frame = sanitizeUrl(event.frame || event.frameUrl || event.frame_url || event.thumbnail, true);
      const video = sanitizeUrl(event.video || event.videoUrl || event.video_url || event.clip, false);
      const tags = Array.isArray(event.tags)
        ? event.tags.filter(t => typeof t === 'string' && t.trim()).map(t => t.trim())
        : [];
      return {
        index,
        sourceIndex,
        attributionKey: typeof event.attributionKey === 'string' ? event.attributionKey : '',
        manualAttribution: typeof event.manualAttribution === 'string' ? event.manualAttribution : '',
        editableAttribution: event.editableAttribution === true,
        cover: sanitizeUrl(event.cover, true),
        mediaId: typeof event.mediaId === 'string' ? event.mediaId : null,
        mediaOffsetMs: Number.isFinite(event.mediaOffsetMs) ? Math.max(0, event.mediaOffsetMs) : 0,
        previewStartMs: Number.isFinite(event.previewStartMs) ? event.previewStartMs : -1,
        previewEndMs: Number.isFinite(event.previewEndMs) ? event.previewEndMs : -1,
        mediaFullMatch: event.mediaFullMatch,
        previewMatchStartMs: Number.isFinite(event.previewMatchStartMs) ? event.previewMatchStartMs : -1,
        previewMatchEndMs: Number.isFinite(event.previewMatchEndMs) ? event.previewMatchEndMs : -1,
        at,
        kind,
        opponent: opponent?.id || null,
        label: typeof event.label === 'string' ? event.label.trim() : '',
        environment,
        tradePartner: null,
        tags,
        frame,
        video
      };
    });

    const recordedUnknownDeaths = events.filter(e => e.kind === 'death' && !e.environment && !e.opponent).length;
    if (recordedUnknownDeaths > unknownDeathsCount) unknownDeathsCount = recordedUnknownDeaths;

    const rawDuration = resolveDuration(safeMatch);
    const duration = Math.max(1, rawDuration, events.at(-1)?.at || 0);

    const rawFeatures = Array.isArray(safeMatch.features)
      ? safeMatch.features
      : (safeMatch.summary && Array.isArray(safeMatch.summary.features) ? safeMatch.summary.features : []);
    const features = [];
    for (const feature of rawFeatures) {
      if (!feature || typeof feature !== 'object') continue;
      let mappedEvent = -1;
      if (Number.isInteger(feature.event) && indices.has(feature.event)) {
        mappedEvent = indices.get(feature.event);
      } else if (Number.isFinite(Number(feature.at))) {
        const targetAt = Number(feature.at);
        let bestDiff = 0.12;
        for (const ev of events) {
          const d = Math.abs(ev.at - targetAt);
          if (d <= bestDiff) {
            bestDiff = d;
            mappedEvent = ev.index;
          }
        }
      }
      if (mappedEvent >= 0) {
        features.push({...feature, event: mappedEvent});
      }
    }

    const groups = groupEvents(events, duration);
    const eventGroups = new Map();
    for (const group of groups) {
      for (const event of group.events) eventGroups.set(event.index, group);
    }
    function groupForEvent(index) {
      return eventGroups.get(index) || null;
    }
    function windowForEvent(index) {
      const group = groupForEvent(index);
      if (!group) return {start: 0, end: duration};
      const span = Math.min(duration, Math.max(7.5, group.end - group.start + 2.6));
      const start = Math.max(0, Math.min(duration - span, (group.start + group.end - span) / 2));
      return {start, end: start + span};
    }

    // Normalized events are chronological. Only direct, attributed duels retain an opponent ID.
    const laneEventTimes = lanes.map(lane => Float64Array.from(
      events.filter(event => event.opponent === lane.id), event => event.at
    ));

    const scoreTimeline = window.CometScore && typeof window.CometScore.normalizeTimeline === 'function'
      ? window.CometScore.normalizeTimeline(safeMatch)
      : null;

    const shortId = safeMatch.shortId || safeMatch.short_id ||
      (safeMatch.meta && (safeMatch.meta.shortId || safeMatch.meta.short_id)) ||
      (safeMatch.summary && (safeMatch.summary.shortId || safeMatch.summary.short_id)) || '';

    return {
      laneEventTimes,
      shortId,
      duration,
      self,
      opponents,
      lanes,
      events,
      features,
      groups,
      unknownDeaths: unknownDeathsCount,
      scoreTimeline,
      meta: safeMatch.meta && typeof safeMatch.meta === 'object' ? safeMatch.meta : null,
      summary: safeMatch.summary && typeof safeMatch.summary === 'object' ? safeMatch.summary : null,
      initialIndex: features[0]?.event ?? (events.length ? 0 : -1),
      groupForEvent,
      windowForEvent
    };
  }

  window.CometModel = {create, sanitizeUrl, laneVisibilityWeights};
})();
