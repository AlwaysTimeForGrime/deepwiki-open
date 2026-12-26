/** Frame timing: what ``GpuGraph.stats()`` reports as frame rate. */

/** Frames kept for the rate and the percentiles. */
const FRAME_SAMPLE_LIMIT = 120;

/** Deck draws only when something changes, so the gap between two draws is
 *  either a frame of continuous motion or an idle pause between interactions.
 *  Gaps longer than this are idle pauses and are not counted as frames. Long
 *  stalls during motion are still visible to a benchmark that times
 *  ``requestAnimationFrame`` directly, as the demo's does. */
const IDLE_GAP_MS = 250;

/** The value at ``fraction`` of an ascending-sorted sample. */
export function percentile(sorted: number[], fraction: number): number {
  if (sorted.length === 0) return 0;
  const index = Math.min(
    sorted.length - 1,
    Math.max(0, Math.round(fraction * (sorted.length - 1))),
  );
  return sorted[index];
}

export class FrameTimer {
  /** Frames recorded since construction. */
  count = 0;
  private times: number[] = [];
  private lastAt = 0;

  /** Count a frame drawn at ``now`` (``performance.now()``). */
  record(now: number): void {
    this.count += 1;
    if (this.lastAt > 0 && now - this.lastAt <= IDLE_GAP_MS) {
      this.times.push(now - this.lastAt);
      if (this.times.length > FRAME_SAMPLE_LIMIT) this.times.shift();
    }
    this.lastAt = now;
  }

  stats(): { fps: number; frameMsP50: number; frameMsP95: number } {
    const sorted = [...this.times].sort((a, b) => a - b);
    const total = sorted.reduce((sum, value) => sum + value, 0);
    return {
      fps: total > 0 ? (sorted.length * 1000) / total : 0,
      frameMsP50: percentile(sorted, 0.5),
      frameMsP95: percentile(sorted, 0.95),
    };
  }
}
