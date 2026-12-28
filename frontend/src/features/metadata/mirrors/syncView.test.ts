import { expect, it } from "vitest";
import { attentionDurationText, hourBuckets } from "./syncView";

it("fills 24 hourly buckets and keeps observed counts", () => {
  const series = hourBuckets(
    [{ at: "2026-12-28T07:00:00Z", changes: 0 }],
    "2026-12-28T07:37:50Z",
  );
  expect(series).toHaveLength(24);
  expect(series[0]).toEqual({ at: "2026-12-27T08:00:00Z", changes: 0 });
  expect(series[23]).toEqual({ at: "2026-12-28T07:00:00Z", changes: 0 });
});

it("places a sparse later hour into the matching bucket", () => {
  const series = hourBuckets(
    [{ at: "2026-12-28T05:00:00Z", changes: 4 }, { at: "2026-12-28T07:00:00Z", changes: 3 }],
    "2026-12-28T07:10:00Z",
  );
  expect(series.find(hour => hour.at === "2026-12-28T05:00:00Z")?.changes).toBe(4);
  expect(series[23]).toEqual({ at: "2026-12-28T07:00:00Z", changes: 3 });
  expect(series.reduce((sum, hour) => sum + hour.changes, 0)).toBe(7);
});

it("shows attention duration only for causes with a known start", () => {
  const now = Date.parse("2026-11-24T13:05:00Z");
  expect(attentionDurationText("schema", "2026-11-24T12:00:00Z", now)).toBe("1h 5m");
  expect(attentionDurationText("pending_stop", "2026-11-24T12:00:00Z", now)).toBe("1h 5m");
  expect(attentionDurationText("capture_apply", "2026-11-24T12:00:00Z", now)).toBeNull();
  expect(attentionDurationText("source_prerequisite", "2026-11-24T12:00:00Z", now)).toBeNull();
  expect(attentionDurationText("schema", null, now)).toBeNull();
});
