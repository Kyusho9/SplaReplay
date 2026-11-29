/* Match time drives the camera, score and the native review cursor together. */
(function (global) {
  'use strict';

  const MAX_RATE = 6;
  const LEAD_IN = 2.5;
  const TAIL_OUT = 2;
  const RAMP = 5;

  function createClock(events, duration) {
    const end = Math.max(0, duration);
    // Include the match boundaries so playback starts and finishes at normal speed.
    const anchors = [0, ...events.map(e => e.at).filter(t => Number.isFinite(t) && t > 0 && t < end), end];
    anchors.sort((a, b) => a - b);

    function rushAt(time) {
      let lo = 1, hi = anchors.length - 1;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (anchors[mid] < time) lo = mid + 1;
        else hi = mid;
      }
      const left = anchors[lo - 1] + TAIL_OUT;
      const right = anchors[lo] - LEAD_IN;
      // Keep nearby exchanges, trades and their lead-ups at the chosen speed.
      if (right - left < RAMP) return 0;
      const x = Math.min(1, Math.max(0, Math.min(time - left, right - time) / RAMP));
      return x * x * x * (x * (6 * x - 15) + 10);
    }

    function advance(time, elapsed, speed, limit, allowRush) {
      const stop = Math.min(end, Math.max(0, limit));
      let next = Math.min(stop, Math.max(0, time));
      if (allowRush && speed > 0) {
        // Integrate against match time. A slow display and a 120 Hz display
        // should both reach the same fight after the same wall-clock interval.
        let remaining = Math.min(Math.max(0, elapsed), (stop - next) / speed);
        while (remaining > 1e-8 && next < stop) {
          const step = Math.min(remaining, 1 / 30);
          const baseStep = step * speed;
          const midpoint = next + baseStep * (1 + (MAX_RATE - 1) * rushAt(next)) / 2;
          next = Math.min(stop, next + baseStep * (1 + (MAX_RATE - 1) * rushAt(midpoint)));
          remaining -= step;
        }
      } else {
        next = Math.min(stop, next + Math.max(0, elapsed) * Math.max(0, speed));
      }
      const rush = allowRush && next < stop ? rushAt(next) : 0;
      return {time: next, rush, multiplier: speed * (1 + (MAX_RATE - 1) * rush)};
    }

    return {advance};
  }

  global.CometPlayback = {createClock};
})(window);
