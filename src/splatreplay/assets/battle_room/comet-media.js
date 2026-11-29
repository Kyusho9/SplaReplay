(function () {
  'use strict';

  const LANE_FALLBACK_ANGLES = [-11, 9, -6, 13];

  const PUDDLE_VARIANTS = [
    {
      body: 'M62 18 C82 14, 108 24, 128 19 C145 15, 162 28, 159 46 C156 61, 174 71, 169 89 C164 106, 145 109, 134 119 C121 131, 104 143, 84 137 C68 132, 60 121, 44 124 C25 127, 13 112, 18 93 C22 79, 8 67, 15 51 C21 36, 40 39, 48 27 C52 21, 56 19, 62 18 Z',
      sheen: 'M57 35 C74 28, 98 32, 113 38 C100 41, 80 39, 64 46 C51 51, 42 62, 36 72 C34 56, 43 41, 57 35 Z',
      drops: [
        { d: 'M172 34 C179 27, 189 31, 186 40 C184 47, 171 45, 172 34 Z', dx: '12px', dy: '-9px', delay: '32ms' },
        { d: 'M183 68 C189 65, 195 71, 191 77 C187 82, 179 74, 183 68 Z', dx: '15px', dy: '2px', delay: '54ms' },
        { d: 'M149 128 C156 123, 166 130, 161 139 C156 146, 144 136, 149 128 Z', dx: '10px', dy: '12px', delay: '44ms' },
        { d: 'M24 24 C30 18, 39 22, 36 30 C33 36, 20 31, 24 24 Z', dx: '-11px', dy: '-10px', delay: '38ms' },
        { d: 'M8 99 C13 94, 20 98, 18 106 C15 112, 5 106, 8 99 Z', dx: '-13px', dy: '7px', delay: '60ms' },
        { d: 'M71 144 C76 141, 82 146, 79 152 C75 156, 68 149, 71 144 Z', dx: '-3px', dy: '13px', delay: '68ms' }
      ]
    },
    {
      body: 'M49 23 C67 12, 91 25, 111 17 C131 9, 154 20, 155 41 C156 54, 177 59, 174 78 C172 95, 154 103, 147 118 C140 133, 121 141, 102 132 C88 125, 75 140, 56 135 C37 130, 31 112, 20 99 C7 85, 11 63, 25 53 C35 46, 35 31, 49 23 Z',
      sheen: 'M53 39 C71 31, 95 30, 117 36 C99 42, 77 41, 60 50 C48 56, 40 67, 36 77 C33 61, 40 46, 53 39 Z',
      drops: [
        { d: 'M166 19 C174 13, 183 19, 179 27 C175 34, 163 26, 166 19 Z', dx: '12px', dy: '-11px', delay: '34ms' },
        { d: 'M182 103 C188 99, 195 106, 190 113 C185 118, 177 109, 182 103 Z', dx: '14px', dy: '9px', delay: '52ms' },
        { d: 'M116 143 C122 139, 130 144, 127 151 C123 157, 112 149, 116 143 Z', dx: '5px', dy: '13px', delay: '62ms' },
        { d: 'M15 35 C21 29, 29 33, 26 41 C23 47, 12 41, 15 35 Z', dx: '-12px', dy: '-8px', delay: '40ms' },
        { d: 'M26 127 C33 123, 41 129, 37 137 C32 143, 22 134, 26 127 Z', dx: '-10px', dy: '11px', delay: '58ms' },
        { d: 'M92 9 C97 5, 104 9, 101 14 C98 19, 89 13, 92 9 Z', dx: '1px', dy: '-12px', delay: '48ms' }
      ]
    },
    {
      body: 'M72 16 C93 12, 108 26, 129 24 C150 22, 169 36, 163 56 C158 70, 176 83, 166 100 C156 116, 136 113, 123 127 C110 141, 88 144, 71 132 C59 124, 41 131, 27 119 C13 107, 19 88, 12 73 C5 57, 17 37, 35 35 C50 33, 55 19, 72 16 Z',
      sheen: 'M65 32 C84 26, 106 32, 124 41 C107 43, 86 40, 68 47 C54 53, 45 64, 39 76 C37 58, 48 38, 65 32 Z',
      drops: [
        { d: 'M176 47 C184 42, 193 48, 189 56 C185 63, 173 54, 176 47 Z', dx: '14px', dy: '-5px', delay: '36ms' },
        { d: 'M158 122 C165 117, 174 123, 170 131 C166 138, 154 129, 158 122 Z', dx: '11px', dy: '11px', delay: '50ms' },
        { d: 'M43 140 C49 136, 57 141, 53 148 C49 154, 39 146, 43 140 Z', dx: '-6px', dy: '13px', delay: '64ms' },
        { d: 'M9 48 C15 43, 22 47, 19 54 C16 60, 6 54, 9 48 Z', dx: '-14px', dy: '-4px', delay: '44ms' },
        { d: 'M42 15 C48 10, 56 14, 53 21 C50 26, 39 21, 42 15 Z', dx: '-8px', dy: '-12px', delay: '30ms' },
        { d: 'M135 12 C141 7, 149 12, 145 18 C142 23, 132 18, 135 12 Z', dx: '8px', dy: '-12px', delay: '56ms' }
      ]
    },
    {
      body: 'M56 20 C76 11, 98 18, 118 14 C138 10, 157 24, 154 44 C152 59, 174 68, 171 86 C168 104, 148 110, 139 123 C129 138, 108 140, 91 134 C76 129, 63 139, 45 131 C27 123, 21 104, 15 88 C9 72, 16 51, 32 44 C44 39, 43 26, 56 20 Z',
      sheen: 'M59 35 C79 28, 103 29, 121 38 C104 42, 82 40, 64 48 C50 55, 42 66, 37 78 C35 60, 44 41, 59 35 Z',
      drops: [
        { d: 'M171 27 C179 21, 188 26, 184 35 C180 42, 168 34, 171 27 Z', dx: '13px', dy: '-10px', delay: '34ms' },
        { d: 'M180 96 C187 92, 194 98, 190 105 C185 111, 176 102, 180 96 Z', dx: '14px', dy: '7px', delay: '56ms' },
        { d: 'M102 143 C108 139, 115 144, 112 151 C108 156, 98 149, 102 143 Z', dx: '2px', dy: '14px', delay: '66ms' },
        { d: 'M12 112 C18 107, 26 112, 23 120 C19 126, 9 118, 12 112 Z', dx: '-12px', dy: '10px', delay: '48ms' },
        { d: 'M18 27 C24 21, 33 25, 29 33 C26 39, 15 33, 18 27 Z', dx: '-11px', dy: '-10px', delay: '40ms' },
        { d: 'M78 7 C84 3, 91 7, 88 13 C85 18, 75 12, 78 7 Z', dx: '-2px', dy: '-12px', delay: '60ms' }
      ]
    }
  ];

  function createSvgEl(tag, attrs) {
    const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
    if (attrs) {
      const keys = Object.keys(attrs);
      for (let i = 0; i < keys.length; i += 1) {
        el.setAttribute(keys[i], attrs[keys[i]]);
      }
    }
    return el;
  }

  function hashString(str) {
    let h = 2166136261;
    for (let i = 0; i < str.length; i += 1) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return h >>> 0;
  }

  function isValidCssColor(value) {
    if (!value || typeof value !== 'string') return false;
    const v = value.trim();
    if (!v || v === 'transparent' || v === 'none' || v === 'inherit' || v === 'initial') return false;
    if (typeof CSS !== 'undefined' && typeof CSS.supports === 'function') {
      return CSS.supports('color', v);
    }
    return /^(#|rgb|hsl|oklch|lab|color\()/i.test(v);
  }

  function isValidCssAngle(value) {
    if (!value || typeof value !== 'string') return false;
    const v = value.trim();
    if (!/^-?\d+(\.\d+)?(deg|rad|grad|turn)$/i.test(v)) return false;
    if (typeof CSS !== 'undefined' && typeof CSS.supports === 'function') {
      return CSS.supports('transform', 'rotate(' + v + ')');
    }
    return true;
  }

  function isChromaticRgb(rgbStr) {
    if (!rgbStr || typeof rgbStr !== 'string') return false;
    const m = rgbStr.match(/rgba?\(\s*([\d.]+)\s*[,\s]\s*([\d.]+)\s*[,\s]\s*([\d.]+)(?:\s*[,/]\s*([\d.]+))?/i);
    if (!m) return false;
    const r = Number(m[1]);
    const g = Number(m[2]);
    const b = Number(m[3]);
    const a = m[4] === undefined ? 1 : Number(m[4]);
    if (a < 0.2) return false;
    const max = Math.max(r, g, b);
    const min = Math.min(r, g, b);
    return (max - min) >= 28;
  }

  /* =========================================================================
     Global Keyboard Modality Tracker
     ========================================================================= */
  const CardTooltipController = (function () {
    let initialized = false;
    let tipEl = null;
    let textEl = null;
    let activeChip = null;
    let rafId = 0;

    function ensureTipElement() {
      if (tipEl && tipEl.isConnected) return tipEl;
      tipEl = document.createElement('div');
      tipEl.className = 'sr-ev-badge-tip';
      tipEl.setAttribute('role', 'tooltip');
      tipEl.setAttribute('aria-hidden', 'true');
      textEl = document.createElement('span');
      textEl.className = 'sr-ev-badge-tip-text';
      tipEl.appendChild(textEl);
      if (document.body) {
        document.body.appendChild(tipEl);
      }
      return tipEl;
    }

    function positionTooltip(chip) {
      if (!tipEl || !chip || !chip.isConnected) return;
      const rect = chip.getBoundingClientRect();
      if (rect.width === 0 && rect.height === 0) {
        hide();
        return;
      }
      const vw = window.innerWidth || document.documentElement.clientWidth || 1024;
      const vh = window.innerHeight || document.documentElement.clientHeight || 768;
      const tipW = tipEl.offsetWidth || 80;
      const tipH = tipEl.offsetHeight || 28;
      const pad = 8;
      const gap = 8;

      const chipCenterX = rect.left + rect.width / 2;
      let left = Math.round(chipCenterX - tipW / 2);
      left = Math.max(pad, Math.min(vw - tipW - pad, left));

      let top = Math.round(rect.top - tipH - gap);
      let placement = 'top';
      if (top < pad) {
        top = Math.round(rect.bottom + gap);
        placement = 'bottom';
        if (top + tipH > vh - pad) {
          top = Math.max(pad, vh - tipH - pad);
        }
      }

      const arrowX = Math.max(10, Math.min(tipW - 10, Math.round(chipCenterX - left)));
      tipEl.dataset.placement = placement;
      tipEl.style.setProperty('--sr-ev-tip-x', left + 'px');
      tipEl.style.setProperty('--sr-ev-tip-y', top + 'px');
      tipEl.style.setProperty('--sr-ev-tip-arrow-x', arrowX + 'px');
    }

    function show(chip) {
      if (!chip || !chip.isConnected) return;
      const label = (chip.dataset.tagHelp || chip.dataset.badgeName || '').trim();
      if (!label) {
        hide();
        return;
      }
      ensureTipElement();
      if (!tipEl.isConnected && document.body) {
        document.body.appendChild(tipEl);
      }
      const changed = activeChip !== chip || textEl.textContent !== label;
      activeChip = chip;
      tipEl.classList.toggle('is-definition', Boolean(chip.dataset.tagHelp));
      if (changed) {
        textEl.textContent = label;
      }
      tipEl.setAttribute('aria-hidden', 'false');
      positionTooltip(chip);
      if (rafId) cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(function () {
        rafId = 0;
        if (activeChip === chip && tipEl) {
          positionTooltip(chip);
          tipEl.classList.add('is-visible');
        }
      });
    }

    function hide() {
      activeChip = null;
      if (rafId) {
        cancelAnimationFrame(rafId);
        rafId = 0;
      }
      if (tipEl) {
        tipEl.classList.remove('is-visible');
        tipEl.setAttribute('aria-hidden', 'true');
      }
    }

    function findChip(target) {
      if (!target || typeof target.closest !== 'function') return null;
      return target.closest('.opp-badge-chip[data-badge-name], .opp-tag[data-tag-help]');
    }

    function init() {
      if (initialized || typeof document === 'undefined') return;
      initialized = true;

      document.addEventListener('pointerover', function (e) {
        const chip = findChip(e.target);
        if (chip) {
          if (chip !== activeChip) {
            show(chip);
          }
        }
      }, true);

      document.addEventListener('pointerout', function (e) {
        if (!activeChip) return;
        const fromChip = findChip(e.target);
        if (!fromChip || fromChip !== activeChip) return;
        const toChip = findChip(e.relatedTarget);
        if (toChip === activeChip) return;
        if (toChip) {
          show(toChip);
        } else if (document.activeElement !== activeChip && !activeChip.contains(document.activeElement)) {
          hide();
        }
      }, true);

      document.addEventListener('focusin', function (e) {
        const chip = findChip(e.target);
        if (chip) {
          show(chip);
        }
      }, true);

      document.addEventListener('focusout', function (e) {
        if (!activeChip) return;
        const fromChip = findChip(e.target);
        if (fromChip !== activeChip) return;
        const toChip = findChip(e.relatedTarget);
        if (toChip) {
          show(toChip);
        } else {
          hide();
        }
      }, true);

      window.addEventListener('scroll', function () {
        if (!activeChip) return;
        const rect = activeChip.getBoundingClientRect();
        if (rect.bottom < 0 || rect.top > window.innerHeight) hide();
        else positionTooltip(activeChip);
      }, true);

      window.addEventListener('resize', function () {
        if (activeChip) positionTooltip(activeChip);
      }, { passive: true });

      window.addEventListener('blur', hide);

      window.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && activeChip) {
          if (findChip(e.target) === activeChip) e.preventDefault();
          hide();
        }
      }, true);
    }

    return { init: init };
  })();

  /* =========================================================================
     Opponent Card Ink Puddle Controller (.opponent-card.is-focused)
     ========================================================================= */
  const InkPuddleController = (function () {
    let initialized = false;
    let observer = null;
    const cardStateMap = new WeakMap();

    function getCardLaneIndex(card, rawSlotLane) {
      if (rawSlotLane && /^-?\d+$/.test(rawSlotLane.trim())) {
        return Math.abs(parseInt(rawSlotLane.trim(), 10)) % 4;
      }
      const dataSlot = card.getAttribute('data-slot') || card.getAttribute('data-lane') || card.getAttribute('data-index');
      if (dataSlot && /^-?\d+$/.test(dataSlot.trim())) {
        return Math.abs(parseInt(dataSlot.trim(), 10)) % 4;
      }
      const scope = card.parentElement || document;
      const cards = scope.querySelectorAll('.opponent-card');
      for (let i = 0; i < cards.length; i += 1) {
        if (cards[i] === card) return i % 4;
      }
      return 0;
    }

    function resolveInkStyle(card, art) {
      const cardCs = getComputedStyle(card);
      const artCs = getComputedStyle(art);
      const rawSlotLane = (
        cardCs.getPropertyValue('--slot-lane') ||
        artCs.getPropertyValue('--slot-lane') ||
        ''
      ).trim();

      const laneIdx = getCardLaneIndex(card, rawSlotLane);

      let angleCss = '';
      if (isValidCssAngle(rawSlotLane)) {
        angleCss = rawSlotLane;
      } else if (rawSlotLane && isValidCssColor(rawSlotLane)) {
        const h = hashString(rawSlotLane + ':' + laneIdx);
        const deg = ((h % 25) - 12);
        angleCss = (deg === 0 ? 7 : deg) + 'deg';
      } else {
        angleCss = LANE_FALLBACK_ANGLES[laneIdx % LANE_FALLBACK_ANGLES.length] + 'deg';
      }

      let colorCss = '';
      if (isValidCssColor(rawSlotLane)) {
        colorCss = 'var(--slot-lane)';
      } else {
        const varNames = [
          '--slot-color',
          '--lane-color',
          '--opp-color',
          '--opp-accent',
          '--card-accent',
          '--player-color',
          '--team-color',
          '--ink-color',
          '--accent-color',
          '--accent'
        ];
        for (let i = 0; i < varNames.length; i += 1) {
          const val = (cardCs.getPropertyValue(varNames[i]) || artCs.getPropertyValue(varNames[i]) || '').trim();
          if (isValidCssColor(val)) {
            colorCss = 'var(' + varNames[i] + ')';
            break;
          }
        }
      }

      if (!colorCss) {
        const borderCol = cardCs.borderTopColor || cardCs.borderLeftColor || '';
        if (isChromaticRgb(borderCol)) {
          colorCss = borderCol;
        }
      }

      if (!colorCss) {
        const badge = card.querySelector('.opp-badge-chip');
        if (badge) {
          const bcs = getComputedStyle(badge);
          if (isChromaticRgb(bcs.borderTopColor)) {
            colorCss = bcs.borderTopColor;
          } else if (isChromaticRgb(bcs.color)) {
            colorCss = bcs.color;
          }
        }
      }

      if (!colorCss) {
        colorCss = 'var(--sr-ev-lane-' + (laneIdx % 4) + ')';
      }

      return {
        laneIdx: laneIdx % 4,
        angleCss: angleCss,
        colorCss: colorCss
      };
    }

    function buildInkSvg(variantIdx) {
      const spec = PUDDLE_VARIANTS[variantIdx % PUDDLE_VARIANTS.length];
      const svg = createSvgEl('svg', {
        class: 'sr-ev-ink-svg',
        viewBox: '0 0 200 160',
        preserveAspectRatio: 'xMidYMid meet',
        'aria-hidden': 'true',
        focusable: 'false'
      });

      const bodyGroup = createSvgEl('g', { class: 'sr-ev-ink-core' });
      bodyGroup.appendChild(createSvgEl('path', {
        class: 'sr-ev-ink-body',
        d: spec.body
      }));
      bodyGroup.appendChild(createSvgEl('path', {
        class: 'sr-ev-ink-sheen',
        d: spec.sheen
      }));
      svg.appendChild(bodyGroup);

      const dropsGroup = createSvgEl('g', { class: 'sr-ev-ink-drops' });
      for (let i = 0; i < spec.drops.length; i += 1) {
        const drop = spec.drops[i];
        const path = createSvgEl('path', {
          class: 'sr-ev-ink-drop',
          d: drop.d
        });
        path.style.setProperty('--sr-ev-drop-dx', drop.dx);
        path.style.setProperty('--sr-ev-drop-dy', drop.dy);
        path.style.setProperty('--sr-ev-drop-delay', drop.delay);
        dropsGroup.appendChild(path);
      }
      svg.appendChild(dropsGroup);
      return svg;
    }

    function ensureInkLayer(card) {
      if (!card || !card.isConnected) return null;
      const art = card.querySelector('.opp-weapon-art');
      if (!art) return null;

      art.classList.add('sr-ev-art-host');
      if (getComputedStyle(art).position === 'static') {
        art.classList.add('sr-ev-art-rel');
      }

      let state = cardStateMap.get(card);
      if (state && state.art === art && state.layer && state.layer.isConnected) {
        return state;
      }

      const existing = art.querySelector(':scope > .sr-ev-ink-layer');
      if (existing) {
        existing.remove();
      }

      const resolved = resolveInkStyle(card, art);
      const layer = document.createElement('span');
      layer.className = 'sr-ev-ink-layer';
      layer.setAttribute('aria-hidden', 'true');
      layer.appendChild(buildInkSvg(resolved.laneIdx));
      art.insertBefore(layer, art.firstChild);

      state = {
        art: art,
        layer: layer,
        variantIdx: resolved.laneIdx,
        focused: false
      };
      cardStateMap.set(card, state);
      return state;
    }

    function syncCard(card, forceReplay) {
      const state = ensureInkLayer(card);
      if (!state) return;

      const resolved = resolveInkStyle(card, state.art);
      if (resolved.laneIdx !== state.variantIdx) {
        state.variantIdx = resolved.laneIdx;
        state.layer.textContent = '';
        state.layer.appendChild(buildInkSvg(resolved.laneIdx));
      }

      state.layer.style.setProperty('--sr-ev-ink-color', resolved.colorCss);
      state.layer.style.setProperty('--sr-ev-ink-angle', resolved.angleCss);

      const isFocused = card.classList.contains('is-focused');
      const becameFocused = isFocused && !state.focused;
      state.focused = isFocused;

      if (isFocused) {
        if (becameFocused || forceReplay) {
          state.layer.classList.remove('is-active');
          void state.layer.offsetWidth;
          state.layer.classList.add('is-active');
        } else {
          state.layer.classList.add('is-active');
        }
      } else {
        state.layer.classList.remove('is-active');
      }
    }

    function scanAll(root) {
      const scope = root && typeof root.querySelectorAll === 'function' ? root : document;
      if (root && root.nodeType === 1 && root.classList && root.classList.contains('opponent-card')) {
        syncCard(root, false);
      }
      const cards = scope.querySelectorAll('.opponent-card');
      for (let i = 0; i < cards.length; i += 1) {
        syncCard(cards[i], false);
      }
    }

    function init() {
      if (initialized || typeof document === 'undefined') return;
      initialized = true;

      const start = function () {
        scanAll(document);
        if (observer || !document.documentElement) return;
        observer = new MutationObserver(function (mutations) {
          let themeChanged = false;
          for (let i = 0; i < mutations.length; i += 1) {
            const m = mutations[i];
            if (m.type === 'attributes') {
              const target = m.target;
              if (target === document.documentElement && m.attributeName === 'data-theme') {
                themeChanged = true;
              } else if (target && target.nodeType === 1) {
                if (target.classList && target.classList.contains('opponent-card')) {
                  syncCard(target, false);
                }
              }
            } else if (m.type === 'childList' && m.addedNodes && m.addedNodes.length) {
              for (let j = 0; j < m.addedNodes.length; j += 1) {
                const node = m.addedNodes[j];
                if (node && node.nodeType === 1) {
                  if (node.classList && node.classList.contains('opponent-card')) {
                    syncCard(node, false);
                  } else if (node.querySelector) {
                    if (node.querySelector('.opponent-card')) {
                      scanAll(node);
                    } else if (node.closest && node.closest('.opponent-card')) {
                      syncCard(node.closest('.opponent-card'), false);
                    }
                  }
                }
              }
            }
          }
          if (themeChanged) {
            scanAll(document);
          }
        });

        observer.observe(document.documentElement, {
          subtree: true,
          childList: true,
          attributes: true,
          attributeFilter: ['class', 'style', 'data-theme']
        });
      };

      if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', start, { once: true });
      } else {
        start();
      }
    }

    return { init: init, scanAll: scanAll };
  })();

  function createReturnOwnershipController(options) {
    const opts = options || {};
    const root = opts.root;
    const MOVE_THRESHOLD = 0.5;

    let state = 'idle'; // 'idle' | 'pending' | 'engaged'
    let hasRealMove = false;
    let seedPoint = null;
    let moveBound = false;
    let pinned = null;

    function isPointInRoot(x, y) {
      if (!root || !root.isConnected || !Number.isFinite(x) || !Number.isFinite(y)) return false;
      const r = root.getBoundingClientRect();
      return r.width > 0 && r.height > 0 && x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;
    }

    function bindMove(bind) {
      if (bind === moveBound) return;
      moveBound = bind;
      const method = bind ? 'addEventListener' : 'removeEventListener';
      window[method]('pointermove', onWindowPointerMove, { capture: true, passive: true });
    }

    function setLandingLock(locked) {
      if (!root) return;
      root.classList.toggle('is-return-landing', locked);
      if (locked) {
        root.style.transition = 'none';
        root.style.transform = 'none';
      } else {
        root.style.removeProperty('transition');
        root.style.removeProperty('transform');
      }
    }

    function engage(by) {
      if (state !== 'pending') return;
      state = 'engaged';
      bindMove(false);
      setLandingLock(false);
      if (typeof opts.onEngage === 'function') opts.onEngage(by);
    }

    function onWindowPointerMove(e) {
      if (state !== 'pending' || !e || !e.isTrusted) return;
      if (e.pointerType && e.pointerType !== 'mouse' && e.pointerType !== 'pen') return;
      const x = e.clientX;
      const y = e.clientY;
      if (!Number.isFinite(x) || !Number.isFinite(y)) return;
      if (!seedPoint) {
        seedPoint = { x, y };
        return;
      }
      if (!hasRealMove && Math.hypot(x - seedPoint.x, y - seedPoint.y) >= MOVE_THRESHOLD) {
        hasRealMove = true;
      }
      if (hasRealMove && isPointInRoot(x, y)) {
        engage('pointer');
      }
    }

    function reset() {
      state = 'idle';
      hasRealMove = false;
      seedPoint = null;
      pinned = null;
      bindMove(false);
      setLandingLock(false);
      if (root) root.classList.remove('is-return-target');
    }

    return {
      enter(meta) {
        reset();
        seedPoint = meta && meta.pointer || null;
        state = 'pending';
        pinned = meta ? Object.assign({}, meta) : null;
        if (root) root.classList.add('is-return-target');
        setLandingLock(true);
        bindMove(true);
      },
      isActive() { return state !== 'idle'; },
      isPending() { return state === 'pending'; },
      isEngaged() { return state === 'engaged'; },
      updatePinned(meta) {
        if (state === 'idle') return;
        pinned = Object.assign({}, pinned || {}, meta || {});
      },
      shouldKeepPinned(reason, env) {
        if (state === 'idle' || !pinned) return false;
        if (reason === 'scroll' || reason === 'resize' || reason === 'sync') return false;
        const sameEnv =
          env.vw === pinned.vw &&
          env.vh === pinned.vh &&
          Math.abs(env.scrollX - pinned.scrollX) < 0.5 &&
          Math.abs(env.scrollY - pinned.scrollY) < 0.5 &&
          Math.abs(env.hostLeft - pinned.hostLeft) < 0.5 &&
          Math.abs(env.hostTop - pinned.hostTop) < 0.5 &&
          Math.abs(env.hostWidth - pinned.hostWidth) < 0.5 &&
          Math.abs(env.hostHeight - pinned.hostHeight) < 0.5;
        // Even a live animated encounter must land on one stationary rectangle.
        return sameEnv;
      },
      shouldSuppressHover(detail) {
        if (state !== 'pending') return false;
        const input = detail && detail.input;
        // Pointer crossing the old toolbar, another node or the canvas cannot
        // claim a just-returned card. Selection/seek have their own handlers.
        return input !== 'keyboard' && input !== 'touch';
      },
      shouldSuppressGraceHide() {
        return state === 'pending';
      },
      shouldSuppressExternalFocus() {
        return state === 'pending';
      },
      onPointerEnter(e) {
        if (state === 'idle') return false;
        if (!e || !e.isTrusted) return false;
        if (state === 'pending') {
          if (!seedPoint && Number.isFinite(e.clientX) && Number.isFinite(e.clientY)) {
            seedPoint = { x: e.clientX, y: e.clientY };
          }
          return false; // Stationary synthetic pointerenter does not activate
        }
        return true;
      },
      onPointerLeave(e) {
        if (state === 'idle') return 'normal';
        if (e && e.relatedTarget && root && root.contains(e.relatedTarget)) return 'inside';
        if (state === 'pending') return 'suppress';
        if (state === 'engaged') {
          reset();
          return 'leave';
        }
        return 'normal';
      },
      onFocusEnter() {
        if (state === 'pending') {
          engage('focus');
          return true;
        }
        return state === 'engaged';
      },
      onFocusLeave(nextTarget, stillPointerInCard) {
        if (state === 'idle') return 'normal';
        if (nextTarget && root && root.contains(nextTarget)) return 'inside';
        if (state === 'pending') return 'suppress';
        if (state === 'engaged' && !stillPointerInCard) {
          reset();
          return 'hide';
        }
        return 'suppress';
      },
      reset,
      destroy: reset
    };
  }

  function mount(options) {
    const opts = options || {};
    const host = opts.host || null;
    const getEvent = typeof opts.getEvent === 'function' ? opts.getEvent : () => null;
    const openEvent = typeof opts.openEvent === 'function' ? opts.openEvent : () => false;
    const getAnchor = typeof opts.getAnchor === 'function' ? opts.getAnchor : null;

    const GRACE_MS = 250;
    const PAD = 8;
    const GAP = 16;

    let destroyed = false;
    let visible = false;
    let activeIndex = -1;
    let actionable = false;
    let minimized = false;
    let dockAvailable = false;
    let failedGeneration;
    const failedMedia = new Set();
    let flight = null;
    let inputMode = 'pointer';
    let pointerOnNode = false;
    let pointerInCard = false;
    let focusInCard = false;
    let currentSrc = '';
    let hideTimer = 0;
    let rafId = 0;
    let pendingRepositionReason = 'anchor';
    let sessionToken = 0;
    let imgToken = 0;
    let activeListenersBound = false;
    let lastOpenGuard = { token: -1, index: -1, at: 0 };

    const root = document.createElement('aside');
    root.className = 'event-float';
    root.dataset.index = '';
    root.dataset.state = 'snow';
    root.dataset.actionable = 'false';
    root.dataset.side = 'right';
    root.setAttribute('aria-hidden', 'true');

    const openBtn = document.createElement('button');
    openBtn.type = 'button';
    openBtn.className = 'event-float__open';
    openBtn.tabIndex = -1;
    openBtn.setAttribute('aria-disabled', 'true');

    const img = document.createElement('img');
    img.className = 'event-float__snapshot';
    img.alt = '';
    img.decoding = 'async';
    img.draggable = false;
    img.dataset.ready = '0';

    const snowCanvas = document.createElement('canvas');
    snowCanvas.className = 'event-float__snow';
    snowCanvas.width = 160;
    // A precomputed strip gives both kinds of preview the same TV static.
    // CSS steps through eight small frames only while the snow is visible.
    const snowFrames = 8;
    snowCanvas.height = 90 * snowFrames;
    snowCanvas.style.setProperty('--snow-frames', snowFrames);
    snowCanvas.setAttribute('aria-hidden', 'true');
    paintStaticSnow(snowCanvas);

    const snowNote = document.createElement('span');
    snowNote.className = 'event-float__snow-note';

    const footer = document.createElement('div');
    footer.className = 'event-float__footer';

    const timeEl = document.createElement('span');
    timeEl.className = 'event-float__time';

    const labelEl = document.createElement('span');
    labelEl.className = 'event-float__label';

    const iconEl = document.createElement('span');
    iconEl.className = 'event-float__icon';
    iconEl.setAttribute('aria-hidden', 'true');
    iconEl.innerHTML = '<svg viewBox="0 0 12 12" width="11" height="11" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M4.5 2.5h5v5"/><path d="M9.5 2.5L3 9"/></svg>';

    const heldFrame = document.createElement('canvas');
    heldFrame.className = 'event-float__held-frame';
    heldFrame.hidden = true;
    heldFrame.setAttribute('aria-hidden', 'true');
    openBtn.append(img, snowCanvas, snowNote, heldFrame);
    const motion = window.CometHoverMotion.create({
      surface: openBtn,
      readSession: opts.readSession,
      allowMotion: opts.allowMotion,
      emit: detail => window.dispatchEvent(new CustomEvent('spla-hover-loop', { detail })),
      dockClock: detail => window.dispatchEvent(new CustomEvent('spla-dock-clock', {detail}))
    });
    footer.append(timeEl, labelEl, iconEl);
    const controls = document.createElement('div');
    controls.className = 'event-float__controls';
    function iconButton(label, path) {
      const button = document.createElement('button');
      button.type = 'button';
      button.title = label;
      button.setAttribute('aria-label', label);
      const svg = createSvgEl('svg', {viewBox:'0 0 16 16', width:16, height:16, fill:'none', stroke:'currentColor', 'stroke-width':1.6, 'stroke-linecap':'round', 'stroke-linejoin':'round', 'aria-hidden':true});
      svg.append(createSvgEl('path', {d:path}));
      button.append(svg);
      return button;
    }
    const minimizeButton = iconButton('最小化录像小窗', 'M3.5 11.5h9');
    const expandButton = iconButton('在回放资料库放大', 'M8 3h5v5m0-5L7 9M5 4H3v9h9v-2');
    const restoreButton = iconButton('展开录像小窗', 'M2 3.5h12v9H2zm6 4h4v3H8z');
    restoreButton.className = 'event-float__restore';
    controls.append(minimizeButton, expandButton);
    root.append(openBtn, footer, controls, restoreButton);
    document.body.appendChild(root);

    const returnCtrl = createReturnOwnershipController({
      root,
      onEngage(by) {
        if (by === 'pointer') pointerInCard = true;
        if (by === 'focus') focusInCard = true;
        clearHideTimer();
        if (visible && activeIndex >= 0) motion.arm(getEvent(activeIndex));
      }
    });

    function paintStaticSnow(canvas) {
      const ctx = canvas.getContext('2d');
      if (!ctx) return;
      const { width: w, height: h } = canvas;
      const frame = ctx.createImageData(w, h);
      const data = frame.data;
      let seed = 0x51a7c3d9;
      for (let y = 0; y < h; y++) {
        const scan = (y & 1) ? 0.84 : 1;
        const vy = ((y % (h / snowFrames)) / (h / snowFrames) - 0.5) * 2;
        for (let x = 0; x < w; x++) {
          seed = (seed * 1664525 + 1013904223) >>> 0;
          const vx = (x / w - 0.5) * 2;
          const vig = Math.max(0.45, 1 - (vx * vx + vy * vy) * 0.28);
          const v = Math.round((32 + ((seed >>> 24) & 255) * 0.5) * scan * vig);
          const i = (y * w + x) * 4;
          data[i] = data[i + 1] = data[i + 2] = v;
          data[i + 3] = 255;
        }
      }
      ctx.putImageData(frame, 0, 0);
    }

    function getCanvas() {
      return host && host.isConnected ? host.querySelector('canvas') : null;
    }

    function aimAtNode(anchor) {
      if (!host) return;
      const x = Number.isFinite(anchor?.paintX) ? snapDpr(anchor.paintX) : -200;
      const y = Number.isFinite(anchor?.paintY) ? snapDpr(anchor.paintY) : -200;
      const point = `${x}px ${y}px`;
      if (host.style.getPropertyValue('--preview-node') !== point) {
        host.style.setProperty('--preview-node', point);
      }
    }

    function isValidFrame(src) {
      return typeof src === 'string' && /^(?:file:|data:image\/)/i.test(src.trim());
    }

    function refreshFailureGeneration() {
      const generation = String(opts.readSession()?.generation);
      if (generation !== failedGeneration) {
        failedMedia.clear();
        failedGeneration = generation;
      }
    }
    function hasClip(mediaId) {
      return typeof mediaId === 'string' && mediaId.trim().length > 0 && !failedMedia.has(mediaId);
    }

    function formatTime(sec) {
      if (typeof sec !== 'number' || !Number.isFinite(sec) || sec < 0) return '--:--';
      const tenths = Math.round(sec * 10);
      const mins = Math.floor(tenths / 600);
      const rem = tenths % 600;
      const secs = Math.floor(rem / 10);
      const frac = rem % 10;
      const base = `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
      return frac ? `${base}.${frac}` : base;
    }

    function clamp(val, min, max) {
      return Math.min(Math.max(val, min), Math.max(min, max));
    }

    function snapDpr(val) {
      const dpr = Math.max(1, window.devicePixelRatio || 1);
      return Math.round(val * dpr) / dpr;
    }

    function readEnv() {
      const target = getCanvas() || host;
      const hr = target && target.isConnected ? target.getBoundingClientRect() : null;
      return {
        vw: window.innerWidth,
        vh: window.innerHeight,
        scrollX: window.scrollX || 0,
        scrollY: window.scrollY || 0,
        hostLeft: hr ? hr.left : 0,
        hostTop: hr ? hr.top : 0,
        hostWidth: hr ? hr.width : 0,
        hostHeight: hr ? hr.height : 0
      };
    }

    function measureSurfaceRect() {
      if (!visible || !root.isConnected) return null;
      void root.offsetWidth;
      const br = openBtn.getBoundingClientRect();
      if (!Number.isFinite(br.left) || !Number.isFinite(br.top) || br.width <= 0 || br.height <= 0) {
        return null;
      }
      const cs = window.getComputedStyle(openBtn);
      const bl = parseFloat(cs.borderLeftWidth) || 0;
      const bt = parseFloat(cs.borderTopWidth) || 0;
      const brw = parseFloat(cs.borderRightWidth) || 0;
      const bb = parseFloat(cs.borderBottomWidth) || 0;
      let x = br.left + bl;
      let y = br.top + bt;
      let w = br.width - bl - brw;
      let h = br.height - bt - bb;
      if (root.dataset.state === 'image' && img.dataset.ready === '1') {
        const ir = img.getBoundingClientRect();
        if (ir.width > 0 && ir.height > 0) {
          const l = Math.max(x, ir.left);
          const t = Math.max(y, ir.top);
          const r = Math.min(x + w, ir.right);
          const b = Math.min(y + h, ir.bottom);
          if (r - l > 1 && b - t > 1) {
            x = l; y = t; w = r - l; h = b - t;
          }
        }
      }
      if (w <= 0.5 || h <= 0.5) return null;
      return { x, y, width: w, height: h };
    }

    function snapshotPreview() {
      const snap = (motion && typeof motion.snapshot === 'function' ? motion.snapshot() : null) || {};
      const rect = measureSurfaceRect() || snap.rect || null;
      return Object.assign({}, snap, rect ? { rect } : null);
    }

    function clearHideTimer() {
      if (hideTimer) {
        window.clearTimeout(hideTimer);
        hideTimer = 0;
      }
    }

    function cancelRaf() {
      if (rafId) {
        window.cancelAnimationFrame(rafId);
        rafId = 0;
      }
    }

    function focusCanvas() {
      const canvas = getCanvas();
      if (!canvas) return;
      if (canvas.tabIndex < 0 && !canvas.hasAttribute('tabindex')) canvas.tabIndex = 0;
      canvas.dataset.returningFromPreview = 'true';
      canvas.focus({ preventScroll: true });
      delete canvas.dataset.returningFromPreview;
    }

    function onWindowScroll() {
      scheduleReposition('scroll');
    }

    function onWindowResize() {
      scheduleReposition('resize');
    }

    function bindActiveListeners(bind) {
      if (bind === activeListenersBound) return;
      activeListenersBound = bind;
      const method = bind ? 'addEventListener' : 'removeEventListener';
      window[method]('scroll', onWindowScroll, { capture: true, passive: true });
      window[method]('resize', onWindowResize, { passive: true });
      window[method]('pagehide', onHardHide);
      window[method]('blur', onHardHide);
      document[method]('pointerdown', onDocumentPointerDown, true);
      document[method]('keydown', onDocumentKeyDown, true);
      document[method]('focusin', onDocumentFocusIn, true);
    }

    function place(anchor) {
      if (!anchor || !Number.isFinite(anchor.clientX) || !Number.isFinite(anchor.clientY)) return false;
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      if (anchor.clientX < 0 || anchor.clientX > vw || anchor.clientY < 0 || anchor.clientY > vh) return false;
      const cw = root.offsetWidth || 210;
      const ch = root.offsetHeight || 148;
      const vp = { l: PAD, t: PAD, r: Math.max(PAD, vw - PAD), b: Math.max(PAD, vh - PAD) };

      const target = getCanvas() || host;
      const pr = target && target.isConnected ? target.getBoundingClientRect() : null;
      if (target && (!pr || pr.width <= 0 || pr.height <= 0)) return false;

      let box = vp;
      if (pr) {
        const il = Math.max(vp.l, pr.left + PAD);
        const it = Math.max(vp.t, pr.top + PAD);
        const ir = Math.min(vp.r, pr.right - PAD);
        const ib = Math.min(vp.b, pr.bottom - PAD);
        const visRatio = (Math.max(0, ir - il) * Math.max(0, ib - it)) / (pr.width * pr.height);
        if (visRatio >= 0.55 && ir - il >= cw && ib - it >= ch) {
          box = { l: il, t: it, r: ir, b: ib };
        }
      }

      const ax = anchor.clientX;
      const ay = anchor.clientY;
      const rightInBox = ax + GAP + cw <= box.r;
      const leftInBox = ax - GAP - cw >= box.l;
      const rightInVp = ax + GAP + cw <= vp.r;
      const leftInVp = ax - GAP - cw >= vp.l;

      let side;
      let x;
      let y;

      if (rightInBox || leftInBox || rightInVp || leftInVp) {
        side = rightInBox ? 'right' : leftInBox ? 'left' : rightInVp ? 'right' : 'left';
        x = side === 'right' ? ax + GAP : ax - GAP - cw;
        y = ay - Math.round(ch * 0.34);
        if (y + ch > box.b) y = ay - ch + 14;
        y = clamp(y, box.t, box.b - ch);
      } else {
        side = ay - GAP - ch >= vp.t || ay >= vh - ay ? 'top' : 'bottom';
        x = ax - cw / 2;
        y = side === 'top' ? ay - GAP - ch : ay + GAP;
      }

      x = clamp(x, vp.l, vp.r - cw);
      y = clamp(y, vp.t, vp.b - ch);

      if (ax >= x - 6 && ax <= x + cw + 6 && ay >= y - 6 && ay <= y + ch + 6) {
        if (ay - GAP - ch >= vp.t) {
          side = 'top';
          y = clamp(ay - GAP - ch, vp.t, vp.b - ch);
        } else if (ay + GAP + ch <= vp.b) {
          side = 'bottom';
          y = clamp(ay + GAP, vp.t, vp.b - ch);
        }
        x = clamp(x, vp.l, vp.r - cw);
      }

      root.dataset.side = side;
      root.style.left = `${snapDpr(x)}px`;
      root.style.top = `${snapDpr(y)}px`;
      return true;
    }

    // Animate only a change of destination. Continuous camera movement and
    // scroll updates stay locked to the chart. Native handoffs need the exact
    // settled rectangle immediately and bypass this flight.
    let holdTimer = 0;
    function clearHeldFrame() {
      clearTimeout(holdTimer);
      holdTimer = 0;
      heldFrame.hidden = true;
    }
    function holdLastFrame() {
      clearHeldFrame();
      const source = openBtn.querySelector('.event-float__motion');
      // Qt opens a different file for the event loop. Keep the last picture
      // under its new frames while the surface travels between destinations.
      if (!source || source.hidden || !source.width || !source.height) return;
      heldFrame.width = source.width;
      heldFrame.height = source.height;
      const ctx = heldFrame.getContext('2d');
      if (!ctx) return;
      ctx.drawImage(source, 0, 0);
      heldFrame.hidden = false;
      holdTimer = setTimeout(clearHeldFrame, 580);
    }

    function flyFrom(before) {
      flight?.cancel();
      flight = null;
      if (!before || !opts.allowMotion() || typeof root.animate !== 'function') return;
      const after = root.getBoundingClientRect();
      const dx = before.left - after.left, dy = before.top - after.top;
      if (Math.abs(dx) + Math.abs(dy) < 1) return;
      flight = root.animate([
        {transform:`translate(${dx}px, ${dy}px)`},
        {transform:'translate(0,0)'}
      ], {duration:280, easing:'cubic-bezier(.22,.75,.22,1)'});
    }

    function positionDock() {
      if (!host?.isConnected) return false;
      const rect = host.getBoundingClientRect();
      const right = Math.min(rect.right, window.innerWidth) - PAD;
      const bottom = rect.bottom - PAD;
      const x = right - root.offsetWidth;
      const y = bottom - root.offsetHeight;
      // The preview belongs to the plot. Scrolling past it must not pin a
      // floating movie over the transport controls or opponent cards.
      root.style.left = snapDpr(x) + 'px';
      root.style.top = snapDpr(y) + 'px';
      const onScreen = rect.width > 0 && rect.height > 0 && right > PAD && bottom > PAD && y < window.innerHeight;
      root.toggleAttribute('data-offscreen', !onScreen);
      return onScreen;
    }
    function refreshDock(force = false, animate = true) {
      if (destroyed || document.hidden || activeIndex >= 0 || !host?.isConnected) return;
      const before = animate && visible && root.dataset.mode === 'event' ? root.getBoundingClientRect() : null;
      const entering = root.dataset.mode !== 'dock' || !visible;
      const clock = opts.readClock();
      refreshFailureGeneration();
      const available = opts.mediaRanges.some(r => clock.positionMs >= r.startMs &&
        clock.positionMs < r.endMs && !failedMedia.has(r.mediaId));
      if (entering) {
        returnCtrl.reset();
        clearHideTimer();
        if (before && available && !minimized) holdLastFrame();
        else clearHeldFrame();
        motion.cancel();
        host.removeAttribute('data-event-preview');
        root.dataset.mode = 'dock';
        root.dataset.state = 'snow';
        delete root.dataset.source;
        imgToken++;
        currentSrc = '';
        img.removeAttribute('src');
        img.dataset.ready = '0';
        root.dataset.index = '';
        root.dataset.side = 'dock';
        labelEl.textContent = '同步预览';
        labelEl.title = '跟随分析时间轴';
        visible = true;
        root.classList.add('is-visible');
        root.setAttribute('aria-hidden', 'false');
        pointerInCard = false;
        focusInCard = false;
        bindActiveListeners(true);
      }
      const changed = available !== dockAvailable;
      dockAvailable = available;
      actionable = available && !minimized;
      root.dataset.actionable = String(actionable);
      root.toggleAttribute('data-minimized', minimized);
      expandButton.disabled = !available;
      openBtn.tabIndex = actionable ? 0 : -1;
      openBtn.setAttribute('aria-disabled', String(!actionable));
      openBtn.setAttribute('aria-label','在回放资料库放大当前画面');
      timeEl.textContent = formatTime(clock.positionMs / 1000);
      snowNote.textContent = available ? '读取录像中' : '此刻没有录像';
      if (!available) clearHeldFrame();
      if (!positionDock() || !available || minimized) motion.cancel();
      else motion.syncDock(clock, force || entering || changed);
      if (before) flyFrom(before);
    }
    function dockGeometry() {
      if (activeIndex >= 0 || !visible || !dockAvailable || minimized || root.hasAttribute('data-offscreen')) return null;
      const rect = measureSurfaceRect();
      return rect && {rect, sourceIndex:-1, token:motion.getToken(), mediaOffsetMs:opts.readClock().positionMs};
    }
    function prepareDockReturn() {
      hide(true, false, true);
      minimized = false;
      refreshDock(true, false);
      return dockGeometry();
    }

    function applyEvent(index, ev) {
      const timeText = formatTime(ev.at);
      const labelText = typeof ev.label === 'string' && ev.label.trim() ? ev.label.trim() : '事件';
      const canOpen = hasClip(ev.mediaId);
      const captured = isValidFrame(ev.frame) ? ev.frame.trim() : '';
      const cover = isValidFrame(ev.cover) ? ev.cover.trim() : '';
      const nextSrc = captured || cover;
      const updateSource = isCover => {
        root.dataset.source = isCover ? 'cover' : 'capture';
        img.alt = isCover ? '关联录像封面' : '事件画面';
        labelEl.title = isCover ? labelText + ' · 录像封面' : labelText;
      };
      updateSource(!captured && Boolean(cover));

      actionable = canOpen;
      root.dataset.index = String(index);
      root.dataset.actionable = canOpen ? 'true' : 'false';
      timeEl.textContent = timeText;
      labelEl.textContent = labelText;
      snowNote.textContent = canOpen ? '无画面 · 点击打开录像' : '无可用画面';
      openBtn.tabIndex = canOpen ? 0 : -1;
      openBtn.setAttribute('aria-disabled', canOpen ? 'false' : 'true');
      openBtn.setAttribute('aria-label', canOpen ? `${timeText} ${labelText}，打开录像` : `${timeText} ${labelText}`);
      footer.style.cursor = canOpen ? 'pointer' : 'default';

      if (!nextSrc) {
        if (currentSrc) {
          currentSrc = '';
          imgToken++;
          img.removeAttribute('src');
        }
        img.dataset.ready = '0';
        root.dataset.state = 'snow';
        return;
      }

      if (nextSrc !== currentSrc) {
        currentSrc = nextSrc;
        const token = ++imgToken;
        let triedCover = !captured && Boolean(cover);
        img.dataset.ready = '0';
        root.dataset.state = 'image';
        img.onload = () => {
          if (destroyed || token !== imgToken) return;
          const ok = img.naturalWidth > 0;
          root.dataset.state = ok ? 'image' : 'snow';
          img.dataset.ready = ok ? '1' : '0';
        };
        img.onerror = () => {
          if (destroyed || token !== imgToken) return;
          if (cover && !triedCover) {
            triedCover = true;
            currentSrc = cover;
            updateSource(true);
            img.src = cover;
            return;
          }
          currentSrc = '';
          img.removeAttribute('src');
          root.dataset.state = 'snow';
          img.dataset.ready = '0';
        };
        img.src = nextSrc;
        if (img.complete) {
          const ok = img.naturalWidth > 0;
          if (!ok && cover && !triedCover) {
            triedCover = true;
            currentSrc = cover;
            updateSource(true);
            img.src = cover;
          } else {
            root.dataset.state = ok ? 'image' : 'snow';
            img.dataset.ready = ok ? '1' : '0';
            if (!ok) {
              currentSrc = '';
              img.removeAttribute('src');
            }
          }
        }
      } else if (img.complete) {
        const ok = img.naturalWidth > 0;
        root.dataset.state = ok ? 'image' : 'snow';
        img.dataset.ready = ok ? '1' : '0';
      }
    }

    function hide(immediate, returnFocus, stop = false) {
      clearHideTimer();
      cancelRaf();
      returnCtrl.reset();
      if (!stop && activeIndex < 0 && root.dataset.mode === 'dock') return;
      sessionToken++;
      const hadFocus = focusInCard || root.contains(document.activeElement);
      activeIndex = -1;
      actionable = false;
      pointerOnNode = false;
      pointerInCard = false;
      focusInCard = false;
      lastOpenGuard = { token: -1, index: -1, at: 0 };
      if (!stop && !destroyed && !document.hidden) {
        refreshDock();
        if (immediate && hadFocus && returnFocus) focusCanvas();
        return;
      }
      flight?.cancel();
      flight = null;
      clearHeldFrame();
      motion.cancel();
      visible = false;
      root.classList.remove('is-visible');
      delete root.dataset.mode;
      host?.removeAttribute('data-event-preview');
      root.dataset.index = '';
      root.dataset.actionable = 'false';
      root.setAttribute('aria-hidden', 'true');
      openBtn.tabIndex = -1;
      openBtn.setAttribute('aria-disabled', 'true');
      footer.style.cursor = 'default';
      bindActiveListeners(false);
      if (immediate && hadFocus && returnFocus) focusCanvas();
    }

    function scheduleGraceHide(delay = GRACE_MS) {
      if (!visible || activeIndex < 0 || pointerOnNode || pointerInCard || focusInCard) return;
      if (returnCtrl.shouldSuppressGraceHide()) return;
      clearHideTimer();
      const token = sessionToken;
      hideTimer = window.setTimeout(() => {
        hideTimer = 0;
        if (destroyed || token !== sessionToken || pointerOnNode || pointerInCard || focusInCard) return;
        if (returnCtrl.shouldSuppressGraceHide()) return;
        hide(true, false);
      }, delay);
    }

    function show(index, anchor, mode, initialOffsetMs = -1, pointer = null) {
      if (destroyed || !host || !host.isConnected) return;
      const ev = getEvent(index);
      if (!ev) {
        hide(true, false);
        return;
      }
      clearHideTimer();
      const resolvedAnchor = anchor && Number.isFinite(anchor.clientX) && Number.isFinite(anchor.clientY)
        ? anchor
        : (getAnchor ? getAnchor(index) : null);
      if (!resolvedAnchor) {
        hide(true, false);
        return;
      }

      const nextMode = mode || 'pointer';
      const isReturn = nextMode === 'return';
      inputMode = nextMode;
      if (!isReturn) returnCtrl.reset();
      pointerOnNode = inputMode === 'pointer';

      const switching = !visible || activeIndex !== index;
      const before = switching && visible && !isReturn && !root.hasAttribute('data-offscreen') ? root.getBoundingClientRect() : null;
      if (switching) {
        if (before && hasClip(ev.mediaId)) holdLastFrame();
        else clearHeldFrame();
        motion.cancel();
        root.dataset.mode = 'event';
        root.removeAttribute('data-minimized');
        root.removeAttribute('data-offscreen');
        sessionToken++;
        activeIndex = index;
        applyEvent(index, ev);
      }

      if (isReturn) {
        returnCtrl.enter({ index, pointer, anchor: { clientX: resolvedAnchor.clientX, clientY: resolvedAnchor.clientY } });
      }

      // Make layout-active before measuring offsetWidth/offsetHeight to prevent first-frame size drift.
      visible = true;
      root.classList.add('is-visible');
      root.setAttribute('aria-hidden', 'false');
      void root.offsetWidth;

      if (!place(resolvedAnchor)) {
        hide(true, false);
        return;
      }
      if (switching || isReturn) flyFrom(before);
      aimAtNode(Number.isFinite(resolvedAnchor.paintX) ? resolvedAnchor : getAnchor?.(index));
      host.setAttribute('data-event-preview', '');

      if (isReturn) {
        const env = readEnv();
        const rect = measureSurfaceRect();
        returnCtrl.updatePinned(Object.assign({
          index,
          rect,
          anchor: { clientX: resolvedAnchor.clientX, clientY: resolvedAnchor.clientY }
        }, env));
      }

      bindActiveListeners(true);
      motion.arm(ev, initialOffsetMs);
    }

    function applyReposition(reason) {
      if (destroyed || !visible) return false;
      if (activeIndex < 0) { refreshDock(); return true; }
      if (!host || !host.isConnected || !getAnchor) {
        hide(true, false);
        return false;
      }
      const next = getAnchor(activeIndex);
      const canvas = getCanvas();
      const rect = canvas ? canvas.getBoundingClientRect() : null;
      const inPlot = !rect || (
        next && next.clientX >= rect.left - 8 && next.clientX <= rect.right + 8 &&
        next.clientY >= rect.top - 8 && next.clientY <= rect.bottom + 8
      );
      if (!next || !inPlot) {
        hide(true, false);
        return false;
      }
      aimAtNode(next);
      const env = readEnv();
      if (returnCtrl.shouldKeepPinned(reason, env)) {
        return true;
      }
      if (!place(next)) {
        hide(true, false);
        return false;
      }
      if (returnCtrl.isActive()) {
        returnCtrl.updatePinned(Object.assign({
          anchor: { clientX: next.clientX, clientY: next.clientY },
          rect: measureSurfaceRect()
        }, env));
      }
      return true;
    }

    function scheduleReposition(reason = 'anchor') {
      if (!visible) return;
      if (reason === 'scroll' || reason === 'resize' || pendingRepositionReason === 'anchor') {
        pendingRepositionReason = reason;
      }
      if (rafId) return;
      const token = sessionToken;
      rafId = window.requestAnimationFrame(() => {
        rafId = 0;
        const r = pendingRepositionReason;
        pendingRepositionReason = 'anchor';
        if (destroyed || !visible || token !== sessionToken) return;
        applyReposition(r);
      });
    }

    function triggerOpenActiveCard() {
      if (destroyed || !visible || !actionable) return false;
      if (activeIndex < 0) {
        const dock = dockGeometry();
        if (!dock) return false;
        const preview = snapshotPreview();
        // Prefer the actual decoded picture while playing; a just-completed
        // scrub with an older frame must still open the requested instant.
        const clock = opts.readClock();
        if (preview.offsetMs < 0 || Math.abs(preview.offsetMs - clock.positionMs) > (clock.playing ? 180 * clock.rate : 75)) {
          preview.offsetMs = clock.positionMs;
        }
        return opts.openDock(preview);
      }
      const now = performance.now();
      if (lastOpenGuard.token === sessionToken && lastOpenGuard.index === activeIndex && now - lastOpenGuard.at < 200) {
        return false;
      }
      const ev = getEvent(activeIndex);
      if (!ev || ev.index !== activeIndex || !hasClip(ev.mediaId)) return false;
      lastOpenGuard = { token: sessionToken, index: activeIndex, at: now };
      const preview = snapshotPreview();
      const ok = openEvent(activeIndex, preview);
      if (ok === false) {
        lastOpenGuard = { token: -1, index: -1, at: 0 };
        return false;
      }
      return true;
    }

    function onHoverEvent(e) {
      if (destroyed) return;
      const d = e && e.detail;
      if (!d) return;
      if (returnCtrl.shouldSuppressHover(d)) return;
      const idx = Number.isInteger(d.index) ? d.index : -1;
      if (idx >= 0) {
        show(idx, d, d.input || 'pointer');
        return;
      }
      if (activeIndex < 0) return;
      if (d.reason === 'leave') {
        pointerOnNode = false;
        if (!pointerInCard && !focusInCard) motion.cancelPendingHover();
        scheduleGraceHide();
        return;
      }
      hide(true, false);
    }

    function onHardHide() {
      hide(true, false);
    }

    function onVisibilityChange() {
      if (document.hidden) hide(true, false, true);
      else refreshDock(true);
    }

    function onDocumentPointerDown(e) {
      if (!visible) return;
      if (root.contains(e.target) || (host && host.contains(e.target))) return;
      hide(true, false);
    }

    function onDocumentFocusIn(e) {
      if (!visible) return;
      if (root.contains(e.target)) return;
      if (returnCtrl.shouldSuppressExternalFocus()) return;
      if (host && host.contains(e.target)) return;
      if (inputMode === 'keyboard' || focusInCard || returnCtrl.isEngaged()) {
        hide(true, false);
      }
    }

    function onDocumentKeyDown(e) {
      if (!visible || activeIndex < 0) return;
      if (e.key === 'Escape') {
        const fromCard = root.contains(document.activeElement);
        e.preventDefault();
        e.stopPropagation();
        hide(true, fromCard);
        return;
      }
      if (e.key === 'Tab' && !e.altKey && !e.ctrlKey && !e.metaKey) {
        const active = document.activeElement;
        const fromHostOrBody =
          (host && host.contains(active)) ||
          (returnCtrl.isPending() && (active === document.body || active === document.documentElement || !active));
        if (!e.shiftKey && actionable && fromHostOrBody) {
          e.preventDefault();
          openBtn.focus({ preventScroll: true });
        } else if (e.shiftKey && active === openBtn) {
          e.preventDefault();
          focusCanvas();
        }
      }
    }

    root.addEventListener('pointerenter', (e) => {
      if (returnCtrl.isActive()) {
        const activated = returnCtrl.onPointerEnter(e);
        if (!activated) return; // Ignore stationary synthetic pointerenter
      }
      pointerInCard = true;
      clearHideTimer();
      if (visible && activeIndex >= 0) motion.arm(getEvent(activeIndex));
    });

    root.addEventListener('pointerleave', (e) => {
      const outcome = returnCtrl.onPointerLeave(e);
      if (outcome === 'inside' || outcome === 'suppress') return;
      pointerInCard = false;
      if (outcome === 'leave' || (inputMode !== 'keyboard' && inputMode !== 'touch')) {
        scheduleGraceHide();
      }
    });

    root.addEventListener('pointerdown', (e) => {
      if (!actionable && !e.target.closest('button')) e.preventDefault();
    });

    minimizeButton.addEventListener('click', e => {
      e.stopPropagation();
      minimized = true;
      refreshDock(true);
      restoreButton.focus({preventScroll:true});
    });
    restoreButton.addEventListener('click', e => {
      e.stopPropagation();
      minimized = false;
      refreshDock(true);
      openBtn.focus({preventScroll:true});
    });
    root.addEventListener('click', (e) => {
      if (!root.contains(e.target)) return;
      e.stopPropagation();
      triggerOpenActiveCard();
    });

    openBtn.addEventListener('focus', () => {
      focusInCard = true;
      clearHideTimer();
      returnCtrl.onFocusEnter();
      if (visible && activeIndex >= 0) motion.arm(getEvent(activeIndex));
    });

    openBtn.addEventListener('blur', (e) => {
      focusInCard = false;
      const outcome = returnCtrl.onFocusLeave(e.relatedTarget, pointerInCard);
      if (outcome === 'inside' || outcome === 'suppress') return;
      if (outcome === 'hide') {
        hide(true, false);
        return;
      }
      if (inputMode !== 'keyboard' && inputMode !== 'touch') scheduleGraceHide();
    });

    function onSourceLost({detail}) {
      const session = opts.readSession();
      if (!session || !detail?.mediaId || detail.sourceIndex !== -1 ||
          detail.matchId !== session.matchId || String(detail.generation) !== String(session.generation)) return;
      refreshFailureGeneration();
      if (failedMedia.has(detail.mediaId)) return;
      failedMedia.add(detail.mediaId);
      if (activeIndex >= 0) return;
      // Invalidate queued image decodes from the failed source before asking
      // Qt to try another file covering this same instant.
      if (detail.token === motion.getToken()) {
        motion.cancel();
        clearHeldFrame();
      }
      refreshDock(true);
    }

    window.addEventListener('spla-stage-event-hover', onHoverEvent);
    document.addEventListener('visibilitychange', onVisibilityChange);
    window.addEventListener('spla-preview-source-lost', onSourceLost);

    return {
      refreshDock, prepareDockReturn, dockGeometry,
      openCurrent() {
        if (minimized && activeIndex < 0 && dockAvailable) {
          minimized = false;
          refreshDock(true, false);
        }
        return triggerOpenActiveCard();
      },
      setFrame: motion.setFrame,
      dismiss() { hide(true, false); },
      dismissIfDifferent(index) {
        if (visible && activeIndex !== index) hide(true, false);
      },
      dismissIfIneligible(isEligible) {
        if (!visible || activeIndex < 0 || typeof isEligible !== 'function') return;
        const ev = getEvent(activeIndex);
        if (!ev || !isEligible(ev)) hide(true, false);
      },
      getPreviewForIndex(index) {
        if (destroyed || !visible || !actionable || activeIndex !== index) return null;
        const preview = snapshotPreview();
        return preview && preview.rect ? preview : null;
      },
      motionPreferenceChanged() {
        motion.cancel();
        if (visible && activeIndex >= 0) motion.arm(getEvent(activeIndex));
      },
      prepareReturn(event, initialOffsetMs, pointer) {
        if (!event || !hasClip(event.mediaId)) return null;
        hide(true, false, true);
        const anchor = getAnchor && getAnchor(event.index);
        if (!anchor) return null;
        show(event.index, anchor, 'return', initialOffsetMs, pointer);
        if (!visible) return null;
        const rect = measureSurfaceRect() || motion.snapshot().rect;
        if (!rect) return null;
        return {
          rect,
          sourceIndex: event.sourceIndex,
          token: motion.getToken(),
          mediaOffsetMs: initialOffsetMs
        };
      },
      syncReturnGeometry() {
        if (destroyed || !visible || !returnCtrl.isActive() || activeIndex < 0) return null;
        if (!applyReposition('sync')) return null;
        const ev = getEvent(activeIndex);
        const rect = measureSurfaceRect() || motion.snapshot().rect;
        if (!ev || !rect) return null;
        return {
          rect,
          sourceIndex: ev.sourceIndex,
          token: motion.getToken()
        };
      },
      updateAnchor() {
        if (activeIndex < 0) { refreshDock(); return; }
        if (!visible) return;
        if (pointerInCard || focusInCard) {
          aimAtNode(getAnchor?.(activeIndex));
          return;
        }
        scheduleReposition('anchor');
      },
      destroy() {
        if (destroyed) return;
        destroyed = true;
        hide(true, false, true);
        document.removeEventListener('visibilitychange', onVisibilityChange);
        window.removeEventListener('spla-preview-source-lost', onSourceLost);
        returnCtrl.destroy();
        motion.destroy();
        window.removeEventListener('spla-stage-event-hover', onHoverEvent);
        img.onload = null;
        img.onerror = null;
        img.removeAttribute('src');
        root.remove();
      }
    };
  }

  CardTooltipController.init();
  InkPuddleController.init();
  window.CometMedia = {mount: mount};
})();
