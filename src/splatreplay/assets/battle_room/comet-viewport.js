/* Shift/pointer gestures operate on the visible range, independently of playback. */
window.CometViewport = (() => {
  'use strict';

  function install(element, {overview, getViewport, getBounds, setViewport, enabledTarget, onEditing}) {
    const band = document.createElement('div');
    band.className = 'tv-range-band';
    band.setAttribute('aria-hidden', 'true');
    element.appendChild(band);
    let active = null;

    function normalized(event, bounds) {
      return Math.max(0, Math.min(1, (event.clientX - bounds.left) / bounds.width));
    }

    function cleanupGesture() {
      if (!active) return;
      const {pointerId, listeners} = active;
      active = null;
      listeners.abort();
      delete element.dataset.tvGesture;
      band.hidden = true;
      onEditing(false);
      if (element.hasPointerCapture(pointerId)) element.releasePointerCapture(pointerId);
    }

    function onPointerDown(event) {
      if (active || event.pointerType !== 'mouse' || event.button !== 0 || !event.shiftKey ||
          event.ctrlKey || event.altKey || event.metaKey || !enabledTarget(event)) return;
      const bounds = getBounds();
      if (!bounds || bounds.width <= 0 || event.clientX < bounds.left ||
          event.clientX > bounds.left + bounds.width) return;
      const viewport = getViewport();
      if (!(viewport.duration > 0)) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      const mode = viewport.end - viewport.start >= viewport.duration - 0.01 ? 'range' : 'pan';
      const listeners = new AbortController();
      active = {
        pointerId: event.pointerId, startClientX: event.clientX, anchorNorm: normalized(event, bounds),
        viewport, bounds, mode, dragging: false, listeners
      };
      onEditing(true);
      const capture = {capture: true, signal: listeners.signal};
      window.addEventListener('pointermove', onPointerMove, capture);
      window.addEventListener('pointerup', onPointerUp, capture);
      window.addEventListener('pointercancel', onPointerCancel, capture);
      window.addEventListener('blur', cleanupGesture, {signal: listeners.signal});
      element.addEventListener('lostpointercapture', onPointerCancel, capture);
      try { element.setPointerCapture(event.pointerId); } catch (_) { /* Window listeners still own this drag. */ }
    }

    function onPointerMove(event) {
      if (!active || event.pointerId !== active.pointerId) return;
      event.preventDefault();
      event.stopPropagation();
      const dx = event.clientX - active.startClientX;
      if (!active.dragging && Math.abs(dx) < 5) return;
      active.dragging = true;
      element.dataset.tvGesture = active.mode;
      const {start, end, duration} = active.viewport;
      const bounds = active.bounds;
      if (active.mode === 'range') {
        const current = normalized(event, bounds);
        const left = Math.min(active.anchorNorm, current);
        band.style.left = bounds.left - element.getBoundingClientRect().left + left * bounds.width + 'px';
        band.style.width = Math.abs(current - active.anchorNorm) * bounds.width + 'px';
        band.hidden = false;
      } else {
        const span = end - start;
        const delta = (dx / bounds.width) * (overview ? duration : -span);
        const nextStart = Math.max(0, Math.min(start + delta, duration - span));
        setViewport(nextStart, nextStart + span);
      }
    }

    function onPointerUp(event) {
      if (!active || event.pointerId !== active.pointerId) return;
      event.preventDefault();
      event.stopPropagation();
      // A coalesced press/release may omit the last pointermove.
      onPointerMove(event);
      const gesture = active;
      const ratio = normalized(event, gesture.bounds);
      const {start, end, duration} = gesture.viewport;
      cleanupGesture();
      if (gesture.dragging) {
        if (gesture.mode === 'range') {
          setViewport(Math.min(gesture.anchorNorm, ratio) * duration, Math.max(gesture.anchorNorm, ratio) * duration);
        }
      } else {
        const at = overview ? ratio * duration : start + ratio * (end - start);
        const span = gesture.mode === 'range' ? Math.min(18, duration / 2) : (end - start) / 2;
        setViewport(at - span / 2, at + span / 2);
      }
    }

    function onPointerCancel(event) {
      if (active && active.pointerId === event.pointerId) cleanupGesture();
    }

    element.addEventListener('pointerdown', onPointerDown, true);
    band.hidden = true;
    return {destroy() {
      cleanupGesture();
      element.removeEventListener('pointerdown', onPointerDown, true);
      band.remove();
    }};
  }

  return {install};
})();
