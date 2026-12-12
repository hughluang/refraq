import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import {
  RUN_DETAIL_COLUMNS_MIN_REM,
  runDetailArrangement,
} from "@/features/channels/definitions/runDetailArrangement";

describe("runDetailArrangement", () => {
  const font = 16;

  it("places the index beside the stage at 64rem and above", () => {
    expect(runDetailArrangement(RUN_DETAIL_COLUMNS_MIN_REM * font, font)).toBe("columns");
    expect(runDetailArrangement(RUN_DETAIL_COLUMNS_MIN_REM * font + 1, font)).toBe("columns");
  });

  it("places the index as a band under the stage below 64rem", () => {
    expect(runDetailArrangement(RUN_DETAIL_COLUMNS_MIN_REM * font - 1, font)).toBe("band");
    expect(runDetailArrangement(0, font)).toBe("band");
  });

  it("reads rem from the root font size", () => {
    const root = 20;
    expect(runDetailArrangement(RUN_DETAIL_COLUMNS_MIN_REM * root, root)).toBe("columns");
    expect(runDetailArrangement(RUN_DETAIL_COLUMNS_MIN_REM * root - 1, root)).toBe("band");
  });

  it("falls back to a 16px rem when the root font is not positive", () => {
    expect(runDetailArrangement(RUN_DETAIL_COLUMNS_MIN_REM * 16, 0)).toBe("columns");
    expect(runDetailArrangement(RUN_DETAIL_COLUMNS_MIN_REM * 16 - 1, -2)).toBe("band");
  });

  it("gives the inspector the full stage instead of splitting width with the graph", () => {
    const css = readFileSync(resolve(__dirname, "ChannelRunDetail.css"), "utf8");
    expect(css).not.toContain("42%");
    expect(css).not.toContain("graph inspector");
    expect(css).toMatch(/\.channel-run-workspace__graph\s*\{[\s\S]*?grid-area:\s*stage;/);
    expect(css).toMatch(/\.channel-run-workspace__inspector\s*\{[\s\S]*?grid-area:\s*stage;/);
  });
});
