(() => {
  'use strict';

  let uid = 0;

  const SVG = {
    expand: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M9.5 2.5h4v4M13.5 2.5L9 7M6.5 13.5h-4v-4M2.5 13.5L7 9" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    library: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2.5 3.5h11v9h-11zM6.5 6.2l3.4 1.8-3.4 1.8z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/></svg>',
    save: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2.5v7.5m0 0l-2.8-2.8M8 10l2.8-2.8M3 13h10" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    copy: '<svg viewBox="0 0 16 16" aria-hidden="true"><rect x="5.5" y="5.5" width="7.5" height="7.5" rx="1.4" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M10.5 5.5V4a1.2 1.2 0 00-1.2-1.2H4A1.2 1.2 0 002.8 4v5.3A1.2 1.2 0 004 10.5h1.5" fill="none" stroke="currentColor" stroke-width="1.4"/></svg>',
    close: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>',
    edit: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M10.8 2.8l2.4 2.4-7.4 7.4-3 .6.6-3z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/></svg>',
  };

  const ASIDE_HTML = `
    <div id="media-frame" class="cev-media-frame">
      <button type="button" class="cev-media-hit">
        <img id="media-img" class="cev-media-img" alt="" hidden>
        <span class="cev-cover-pill" hidden>片段封面</span>
      </button>
      <div class="cev-media-actions" role="group" aria-label="关键帧操作">
        <button id="btn-media-expand" type="button" class="cev-btn cev-icon-btn" aria-label="放大查看关键帧">${SVG.expand}<span>放大</span></button>
        <button id="event-frame-link" type="button" class="cev-btn cev-icon-btn" aria-label="在回放资料库定位片段">${SVG.library}<span>定位片段</span></button>
      </div>
    </div>
    <div id="media-caption" class="cev-media-caption"></div>
    <div class="cev-status cev-aside-status" role="status" aria-live="polite" hidden></div>
    <div class="cev-ctx-menu" popover="manual" role="menu" aria-label="图片操作">
      <button type="button" class="cev-menu-item" role="menuitem" data-action="save">${SVG.save}<span>图片另存为…</span></button>
      <button type="button" class="cev-menu-item" role="menuitem" data-action="copy">${SVG.copy}<span>复制图片</span></button>
    </div>`;

  const pickerHtml = (id) => `
    <span class="cev-picker">
      <button type="button" class="cev-btn cev-picker-trigger" aria-haspopup="dialog" aria-expanded="false" aria-controls="${id}">${SVG.edit}<span class="cev-picker-label"></span></button>
      <div id="${id}" class="cev-picker-popover" popover="auto" role="dialog" aria-label="手动标记归属">
        <div class="cev-picker-list" role="group" aria-label="可选归属"></div>
        <div class="cev-picker-error" role="alert" hidden></div>
      </div>
    </span>`;

  const modalHtml = (id) => `
    <dialog class="cev-modal-dialog" aria-modal="true" aria-labelledby="${id}">
      <div class="cev-modal-box">
        <div class="cev-modal-head">
          <div class="cev-modal-title-wrap">
            <span id="${id}" class="cev-modal-title"></span>
            <span class="cev-cover-pill cev-modal-pill" hidden>片段封面</span>
          </div>
          <div class="cev-modal-actions" role="toolbar" aria-label="图片操作">
            <button type="button" class="cev-btn cev-icon-btn" data-action="save">${SVG.save}<span>图片另存为…</span></button>
            <button type="button" class="cev-btn cev-icon-btn" data-action="copy">${SVG.copy}<span>复制图片</span></button>
            <button type="button" class="cev-btn cev-icon-btn cev-btn-close" data-action="close" aria-label="关闭">${SVG.close}<span>关闭</span></button>
          </div>
        </div>
        <div class="cev-modal-stage"><img class="cev-modal-img" alt=""></div>
        <div class="cev-status cev-modal-status" role="status" aria-live="polite" hidden></div>
      </div>
    </dialog>`;

  const evIndex = (ev) => (ev ? (ev.sourceIndex ?? ev.index) : null);
  const evKey = (ev) => (ev ? (ev.attributionKey || `${evIndex(ev) ?? ''}:${ev.kind ?? ''}:${ev.at ?? ''}:${ev.mediaId ?? ''}`) : '');

  function placePopover(el, rect, alignRight) {
    const pad = 8;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const { width: w, height: h } = el.getBoundingClientRect();
    let x = alignRight ? rect.right - w : rect.left;
    if (x + w > vw - pad) x = rect.right - w;
    x = Math.max(pad, Math.min(x, vw - w - pad));
    let y = rect.bottom + 6;
    if (y + h > vh - pad && rect.top - 6 - h >= pad) y = rect.top - 6 - h;
    y = Math.max(pad, Math.min(y, vh - h - pad));
    el.style.left = `${Math.round(x)}px`;
    el.style.top = `${Math.round(y)}px`;
  }

  function moveFocus(root, selector, step) {
    const items = [...root.querySelectorAll(selector)].filter((el) => !el.disabled && !el.hidden);
    if (!items.length) return;
    const i = items.indexOf(document.activeElement);
    const next = step === 'first' ? 0 : step === 'last' ? items.length - 1 : (i + step + items.length) % items.length;
    items[next].focus();
  }

  function create(opts = {}) {
    const { aside, attribution, modal } = opts;
    const ac = new AbortController();
    const sig = { signal: ac.signal };
    const id = ++uid;

    const S = {
      ev: null, key: '', opponents: [], caption: '',
      activeUrl: '', shownKind: '', imgState: 'empty',
      pushed: null, failed: new Set(), requested: false,
      pickerOpen: false, pickerSig: '', assignBusy: false, actionBusy: false,
      modalOpener: null, ctxOpener: null, restoreModal: true, fbTimer: 0,
    };

    aside.classList.add('cev-aside');
    aside.innerHTML = ASIDE_HTML;
    aside.hidden = true;

    const mediaHit = aside.querySelector('.cev-media-hit');
    const mediaImg = aside.querySelector('#media-img');
    const coverPill = aside.querySelector('.cev-cover-pill');
    const mediaCaption = aside.querySelector('#media-caption');
    const btnExpand = aside.querySelector('#btn-media-expand');
    const btnLibrary = aside.querySelector('#event-frame-link');
    const asideStatus = aside.querySelector('.cev-aside-status');
    const ctxMenu = aside.querySelector('.cev-ctx-menu');

    const pickerTpl = document.createElement('template');
    pickerTpl.innerHTML = pickerHtml(`cev-picker-popover-${id}`).trim();
    const pickerWrap = pickerTpl.content.firstElementChild;
    const pickerTrigger = pickerWrap.querySelector('.cev-picker-trigger');
    const pickerLabel = pickerWrap.querySelector('.cev-picker-label');
    const pickerPopover = pickerWrap.querySelector('.cev-picker-popover');
    const pickerList = pickerWrap.querySelector('.cev-picker-list');
    const pickerError = pickerWrap.querySelector('.cev-picker-error');
    pickerTrigger.popoverTargetElement = pickerPopover;
    pickerTrigger.popoverTargetAction = 'toggle';

    modal.classList.add('cev-modal-host');
    modal.innerHTML = modalHtml(`cev-modal-title-${id}`);
    modal.hidden = true;
    const dialog = modal.querySelector('.cev-modal-dialog');
    const modalTitle = modal.querySelector('.cev-modal-title');
    const modalPill = modal.querySelector('.cev-modal-pill');
    const modalImg = modal.querySelector('.cev-modal-img');
    const modalStatus = modal.querySelector('.cev-modal-status');
    const btnModalSave = modal.querySelector('[data-action="save"]');
    const btnModalCopy = modal.querySelector('[data-action="copy"]');
    const btnModalClose = modal.querySelector('[data-action="close"]');

    const canPhoto = () => Boolean(S.ev && S.activeUrl && S.imgState === 'ready');

    function setFeedback(el, text, isErr) {
      clearTimeout(S.fbTimer);
      el.textContent = text;
      el.classList.toggle('is-error', Boolean(isErr));
      el.hidden = !text;
      if (text && !isErr) {
        S.fbTimer = setTimeout(() => { el.hidden = true; el.textContent = ''; }, 2600);
      }
    }

    function clearFeedback() {
      clearTimeout(S.fbTimer);
      asideStatus.hidden = true;
      asideStatus.textContent = '';
      modalStatus.hidden = true;
      modalStatus.textContent = '';
    }

    function captionText() {
      if (S.imgState === 'broken') return '图片不可用';
      if (S.imgState === 'empty') return S.requested ? '正在提取截图…' : '暂无截图';
      if (S.shownKind === 'cover') return S.caption && !S.caption.includes('片段封面') ? `片段封面 · ${S.caption}` : '片段封面';
      return S.caption || S.ev?.label || '事件截图';
    }

    function renderMediaUI() {
      const usable = canPhoto();
      const isCover = usable && S.shownKind === 'cover';
      mediaImg.hidden = !usable;
      mediaImg.alt = usable ? (isCover ? '片段封面' : '事件关键帧') + ' · ' + S.caption : '';
      coverPill.hidden = !isCover;
      mediaHit.disabled = !usable;
      mediaHit.classList.toggle('is-broken', !usable);
      const hitLabel = !usable ? '图片不可用' : (S.ev?.mediaId ? '在回放资料库中打开对应片段' : '放大查看事件截图');
      mediaHit.setAttribute('aria-label', hitLabel);
      mediaHit.title = hitLabel;
      btnExpand.disabled = !usable;
      btnLibrary.hidden = !S.ev?.mediaId;
      mediaCaption.textContent = captionText();

      if (dialog.open) {
        modalTitle.textContent = captionText();
        modalImg.alt = mediaImg.alt;
        modalPill.hidden = !isCover;
        modalImg.hidden = !usable;
        btnModalSave.disabled = !usable || S.actionBusy;
        btnModalCopy.disabled = !usable || S.actionBusy;
        if (usable && modalImg.getAttribute('src') !== S.activeUrl) modalImg.src = S.activeUrl;
        if (!usable) {
          modalImg.removeAttribute('src');
          setFeedback(modalStatus, '图片不可用', true);
        }
      }
      if (!usable && ctxMenu.matches(':popover-open')) ctxMenu.hidePopover();
    }

    function applyImage(url, kind) {
      if (!url) {
        S.activeUrl = '';
        S.shownKind = '';
        S.imgState = S.failed.size ? 'broken' : 'empty';
        mediaImg.removeAttribute('src');
        renderMediaUI();
        return;
      }
      S.shownKind = kind === 'cover' ? 'cover' : 'frame';
      if (S.activeUrl === url && S.imgState !== 'broken') {
        renderMediaUI();
        return;
      }
      S.activeUrl = url;
      S.imgState = 'loading';
      mediaImg.src = url;
      if (mediaImg.complete && mediaImg.naturalWidth > 0) S.imgState = 'ready';
      renderMediaUI();
    }

    function resolveImage() {
      if (!S.ev) return;
      const { frame, cover, mediaId } = S.ev;
      if (frame && !S.failed.has(frame)) {
        applyImage(frame, 'frame');
        return;
      }
      if (S.pushed?.url && !S.failed.has(S.pushed.url)) {
        applyImage(S.pushed.url, S.pushed.kind);
        return;
      }
      if ((!frame || S.failed.has(frame)) && mediaId && !S.requested) {
        S.requested = true;
        opts.onRequestFrame?.(S.ev);
      }
      if (cover && !S.failed.has(cover)) {
        applyImage(cover, 'cover');
        return;
      }
      applyImage('', '');
    }

    function openModal(opener) {
      if (!canPhoto()) return;
      if (ctxMenu.matches(':popover-open')) ctxMenu.hidePopover();
      if (pickerPopover.matches(':popover-open')) pickerPopover.hidePopover();
      S.modalOpener = opener || document.activeElement;
      S.restoreModal = true;
      modalStatus.hidden = true;
      modalStatus.textContent = '';
      modalImg.src = S.activeUrl;
      modal.hidden = false;
      if (!dialog.open) dialog.showModal();
      renderMediaUI();
      btnModalClose.focus();
    }

    function closeModal(restore = true) {
      S.restoreModal = restore;
      if (dialog.open) dialog.close();
      modal.hidden = true;
    }

    function openCtx(x, y, opener) {
      if (!canPhoto()) return;
      S.ctxOpener = opener || mediaHit;
      if (ctxMenu.matches(':popover-open')) ctxMenu.hidePopover();
      ctxMenu.showPopover();
      placePopover(ctxMenu, { left: x, right: x, top: y, bottom: y }, false);
      ctxMenu.querySelector('[data-action="save"]')?.focus();
    }

    // A macOS right click opens on mouse-down. Automatic dismissal on the
    // matching mouse-up would close the menu before either item can be used.
    document.addEventListener('pointerdown', event => {
      if (ctxMenu.matches(':popover-open') && !ctxMenu.contains(event.target)) ctxMenu.hidePopover();
    }, { capture: true, signal: ac.signal });
    window.addEventListener('blur', () => {
      if (ctxMenu.matches(':popover-open')) ctxMenu.hidePopover();
    }, sig);

    async function runFrameAction(action, statusEl) {
      if (!canPhoto() || S.actionBusy || !opts.onFrameAction) return;
      const snapEv = S.ev;
      const snapKey = S.key;
      const role = S.shownKind === 'cover' ? 'cover' : 'frame';
      S.actionBusy = true;
      renderMediaUI();
      try {
        const msg = await Promise.resolve(opts.onFrameAction(snapEv, action, role));
        if (S.key !== snapKey) return;
        if (msg) setFeedback(statusEl, String(msg), true);
        else setFeedback(statusEl, action === 'copy' ? '已复制' : '已保存', false);
      } catch (err) {
        if (S.key === snapKey) setFeedback(statusEl, err?.message || '操作失败', true);
      } finally {
        S.actionBusy = false;
        renderMediaUI();
      }
    }

    async function runAssign(choice) {
      if (!S.ev || S.assignBusy || !opts.onAssign) return;
      const snapEv = S.ev;
      const snapKey = S.key;
      S.assignBusy = true;
      pickerError.hidden = true;
      for (const b of pickerList.querySelectorAll('.cev-choice')) b.disabled = true;
      try {
        const msg = await Promise.resolve(opts.onAssign(snapEv, choice));
        if (S.key !== snapKey) return;
        if (msg) {
          pickerError.textContent = String(msg);
          pickerError.hidden = false;
          if (pickerPopover.matches(':popover-open')) placePopover(pickerPopover, pickerTrigger.getBoundingClientRect(), true);
        } else {
          pickerError.hidden = true;
          pickerError.textContent = '';
          if (pickerPopover.matches(':popover-open')) pickerPopover.hidePopover();
          if (pickerTrigger.isConnected) pickerTrigger.focus();
        }
      } catch (err) {
        if (S.key === snapKey) {
          pickerError.textContent = err?.message || '保存失败';
          pickerError.hidden = false;
        }
      } finally {
        S.assignBusy = false;
        for (const b of pickerList.querySelectorAll('.cev-choice')) b.disabled = false;
      }
    }

    function renderPicker(sameEvent) {
      if (!attribution) return;
      if (!S.ev || !S.ev.editableAttribution) {
        S.pickerOpen = false;
        if (pickerPopover.matches(':popover-open')) pickerPopover.hidePopover();
        if (pickerWrap.parentNode) pickerWrap.remove();
        return;
      }
      if (pickerWrap.parentNode !== attribution) attribution.append(pickerWrap);

      const cur = S.ev.manualAttribution || (S.ev.environment ? 'environment' : S.ev.opponent || '');
      const curOpp = S.opponents.find((o) => o && o.id === cur);
      const curName = cur === 'environment' ? '自行阵亡' : (curOpp?.label || (cur ? cur : '未明'));
      pickerLabel.textContent = S.ev.manualAttribution ? '修改归属' : '归属未明';
      pickerTrigger.classList.toggle('is-manual', Boolean(S.ev.manualAttribution));
      pickerTrigger.setAttribute('aria-label', `手动标记归属（当前：${curName}）`);

      const sigKey = JSON.stringify([S.opponents, S.ev.kind, S.ev.manualAttribution || '', cur]);
      if (!sameEvent || sigKey !== S.pickerSig) {
        S.pickerSig = sigKey;
        const frag = document.createDocumentFragment();
        const addBtn = (choice, name, meta, cls = '') => {
          const b = document.createElement('button');
          b.type = 'button';
          b.className = `cev-choice${cls ? ` ${cls}` : ''}`;
          b.dataset.choice = choice;
          const active = choice !== 'reset' && cur === choice;
          if (choice !== 'reset') b.setAttribute('aria-pressed', active ? 'true' : 'false');
          b.setAttribute('aria-label', `${name}${meta ? ` · ${meta}` : ''}${active ? '（当前）' : ''}`);
          const n = document.createElement('span');
          n.className = 'cev-choice-name';
          n.textContent = name;
          b.append(n);
          if (meta) {
            const m = document.createElement('span');
            m.className = 'cev-choice-meta';
            m.textContent = meta;
            b.append(m);
          }
          frag.append(b);
        };
        for (const opp of S.opponents.slice(0, 4)) {
          if (opp?.id) addBtn(opp.id, opp.label || opp.id, opp.weapon || '');
        }
        if (S.ev.kind === 'death') addBtn('environment', '自行阵亡', '落水、坠落等环境原因');
        if (S.ev.manualAttribution) addBtn('reset', '撤销手动标记', '', 'cev-choice-reset');
        pickerList.replaceChildren(frag);
      }

      if (!sameEvent) {
        pickerError.hidden = true;
        pickerError.textContent = '';
      }
      if (sameEvent && S.pickerOpen && !pickerPopover.matches(':popover-open')) {
        pickerPopover.showPopover();
      }
    }

    function dismiss() {
      S.pickerOpen = false;
      if (pickerPopover.matches(':popover-open')) pickerPopover.hidePopover();
      if (ctxMenu.matches(':popover-open')) ctxMenu.hidePopover();
      closeModal(false);
    }

    mediaImg.addEventListener('load', () => {
      if (!S.activeUrl || mediaImg.naturalWidth <= 0) return;
      S.imgState = 'ready';
      renderMediaUI();
    }, sig);

    mediaImg.addEventListener('error', () => {
      if (!S.activeUrl) return;
      S.failed.add(S.activeUrl);
      if (S.ev?.mediaId && !S.requested) {
        S.requested = true;
        opts.onRequestFrame?.(S.ev);
      }
      resolveImage();
    }, sig);

    mediaHit.addEventListener('click', (e) => {
      e.stopPropagation();
      if (!canPhoto()) return;
      if (S.ev?.mediaId) opts.onLibrary?.(S.ev);
      else openModal(mediaHit);
    }, sig);

    mediaHit.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      e.stopPropagation();
      openCtx(e.clientX, e.clientY, mediaHit);
    }, sig);

    mediaHit.addEventListener('keydown', e => {
      if (e.key !== 'ContextMenu' && !(e.shiftKey && e.key === 'F10')) return;
      e.preventDefault();
      e.stopPropagation();
      const bounds = mediaHit.getBoundingClientRect();
      openCtx(bounds.left + bounds.width / 2, bounds.top + bounds.height / 2, mediaHit);
    }, sig);

    btnExpand.addEventListener('click', (e) => {
      e.stopPropagation();
      openModal(btnExpand);
    }, sig);

    btnLibrary.addEventListener('click', (e) => {
      e.stopPropagation();
      if (S.ev?.mediaId) opts.onLibrary?.(S.ev);
    }, sig);

    ctxMenu.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-action]');
      if (!btn) return;
      e.stopPropagation();
      ctxMenu.hidePopover();
      runFrameAction(btn.dataset.action, asideStatus);
    }, sig);

    ctxMenu.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown' || e.key === 'ArrowRight') { e.preventDefault(); moveFocus(ctxMenu, '.cev-menu-item', 1); }
      else if (e.key === 'ArrowUp' || e.key === 'ArrowLeft') { e.preventDefault(); moveFocus(ctxMenu, '.cev-menu-item', -1); }
      else if (e.key === 'Home') { e.preventDefault(); moveFocus(ctxMenu, '.cev-menu-item', 'first'); }
      else if (e.key === 'End') { e.preventDefault(); moveFocus(ctxMenu, '.cev-menu-item', 'last'); }
      else if (e.key === 'Escape' || e.key === 'Tab') {
        e.preventDefault();
        e.stopPropagation();
        ctxMenu.hidePopover();
        if (S.ctxOpener?.isConnected && !S.ctxOpener.disabled) S.ctxOpener.focus();
      }
    }, sig);

    dialog.addEventListener('click', (e) => {
      if (e.target === dialog) { e.stopPropagation(); closeModal(true); return; }
      const btn = e.target.closest('[data-action]');
      if (!btn) return;
      e.stopPropagation();
      if (btn.dataset.action === 'close') closeModal(true);
      else runFrameAction(btn.dataset.action, modalStatus);
    }, sig);

    dialog.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowRight' || e.key === 'ArrowDown') { e.preventDefault(); moveFocus(dialog, '[data-action]', 1); }
      else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') { e.preventDefault(); moveFocus(dialog, '[data-action]', -1); }
      else if (e.key === 'Tab') { e.preventDefault(); moveFocus(dialog, '[data-action]', e.shiftKey ? -1 : 1); }
    }, sig);

    dialog.addEventListener('close', () => {
      modal.hidden = true;
      const opener = S.modalOpener;
      S.modalOpener = null;
      if (S.restoreModal && opener?.isConnected && !opener.disabled && !opener.closest('[hidden]')) opener.focus();
    }, sig);

    pickerTrigger.addEventListener('click', (e) => e.stopPropagation(), sig);

    pickerPopover.addEventListener('toggle', (e) => {
      const open = e.newState === 'open';
      pickerTrigger.setAttribute('aria-expanded', open ? 'true' : 'false');
      if (open) {
        S.pickerOpen = true;
        placePopover(pickerPopover, pickerTrigger.getBoundingClientRect(), true);
        if (!pickerPopover.contains(document.activeElement)) {
          (pickerList.querySelector('[aria-pressed="true"]') || pickerList.querySelector('.cev-choice'))?.focus();
        }
      } else if (pickerWrap.isConnected) {
        S.pickerOpen = false;
      }
    }, sig);

    pickerPopover.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-choice]');
      if (!btn) return;
      e.stopPropagation();
      runAssign(btn.dataset.choice);
    }, sig);

    pickerPopover.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown' || e.key === 'ArrowRight') { e.preventDefault(); moveFocus(pickerList, '.cev-choice', 1); }
      else if (e.key === 'ArrowUp' || e.key === 'ArrowLeft') { e.preventDefault(); moveFocus(pickerList, '.cev-choice', -1); }
      else if (e.key === 'Home') { e.preventDefault(); moveFocus(pickerList, '.cev-choice', 'first'); }
      else if (e.key === 'End') { e.preventDefault(); moveFocus(pickerList, '.cev-choice', 'last'); }
      else if (e.key === 'Tab') { e.preventDefault(); moveFocus(pickerList, '.cev-choice', e.shiftKey ? -1 : 1); }
      else if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        pickerPopover.hidePopover();
        if (pickerTrigger.isConnected) pickerTrigger.focus();
      }
    }, sig);

    window.addEventListener('resize', () => {
      if (pickerPopover.matches(':popover-open')) placePopover(pickerPopover, pickerTrigger.getBoundingClientRect(), true);
      if (ctxMenu.matches(':popover-open')) ctxMenu.hidePopover();
    }, sig);

    return {
      sync(ev, opponents, caption) {
        if (!ev) {
          dismiss();
          clearFeedback();
          S.ev = null; S.key = ''; S.opponents = []; S.caption = '';
          S.activeUrl = ''; S.shownKind = ''; S.imgState = 'empty';
          S.pushed = null; S.failed.clear(); S.requested = false; S.pickerSig = '';
          mediaImg.removeAttribute('src');
          aside.hidden = true;
          if (pickerWrap.parentNode) pickerWrap.remove();
          return;
        }
        const nextKey = evKey(ev);
        const same = Boolean(S.key && nextKey === S.key);
        if (!same) {
          dismiss();
          clearFeedback();
          S.pushed = null; S.failed.clear(); S.requested = false;
          S.activeUrl = ''; S.shownKind = ''; S.imgState = 'empty'; S.pickerSig = '';
        }
        S.ev = ev;
        S.key = nextKey;
        S.opponents = Array.isArray(opponents) ? opponents : [];
        S.caption = caption || '';

        const hasMedia = Boolean(ev.frame || ev.cover || ev.mediaId);
        aside.hidden = !hasMedia;
        if (hasMedia) resolveImage();
        else applyImage('', '');
        renderPicker(same);
      },

      picture(sourceIndex, url, kind) {
        if (!S.ev || String(sourceIndex) !== String(evIndex(S.ev))) return;
        const role = kind === 'cover' ? 'cover' : 'frame';
        if (url) {
          S.pushed = { url, kind: role };
          S.failed.delete(url);
          applyImage(url, role);
        } else if (role === 'frame') {
          S.requested = true;
          if (S.ev.cover && !S.failed.has(S.ev.cover)) applyImage(S.ev.cover, 'cover');
          else { S.failed.add('__empty__'); applyImage('', ''); }
        }
      },

      dismiss,

      destroy() {
        dismiss();
        clearFeedback();
        ac.abort();
        aside.replaceChildren();
        aside.hidden = true;
        modal.replaceChildren();
        modal.hidden = true;
        if (pickerWrap.parentNode) pickerWrap.remove();
      },
    };
  }

  window.CometEvidence = { create };
})();
