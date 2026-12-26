import { describe, expect, it } from "vitest";
import { FrameTimer } from "../src/frames.ts";

describe("FrameTimer", () => {
  it("reports the rate of continuous drawing and leaves idle pauses out", () => {
    const frames = new FrameTimer();

    for (const now of [100, 110, 120, 5000, 5010]) frames.record(now);

    expect(frames.count).toBe(5);
    expect(frames.stats()).toEqual({ fps: 100, frameMsP50: 10, frameMsP95: 10 });
  });

  it("reports zero before anything was drawn", () => {
    expect(new FrameTimer().stats()).toEqual({ fps: 0, frameMsP50: 0, frameMsP95: 0 });
  });
});
