import { describe, expect, it } from "vitest";

import { formatScheduleNextRun } from "@/features/operations/schedules/nextRunPreview";

describe("formatScheduleNextRun", () => {
  const formatInstant = (value: string | null | undefined) =>
    value ? `fmt:${value}` : "—";
  const at = "2026-10-04T02:00:00Z";

  it("uses the list's paused label, instant, or em dash", () => {
    expect(
      formatScheduleNextRun(
        { enabled: false, next_run_at: at },
        formatInstant,
        "Paused",
      ),
    ).toBe("Paused");
    expect(
      formatScheduleNextRun(
        { enabled: true, next_run_at: at },
        formatInstant,
        "Paused",
      ),
    ).toBe(`fmt:${at}`);
    expect(
      formatScheduleNextRun(
        { enabled: true, next_run_at: null },
        formatInstant,
        "Paused",
      ),
    ).toBe("—");
  });
});
