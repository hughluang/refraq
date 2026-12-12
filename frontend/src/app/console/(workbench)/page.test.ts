import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

describe("console home module wall", () => {
  it("mounts the dashboard and does not render the retired module shortcut wall", () => {
    const source = readFileSync(new URL("./page.tsx", import.meta.url), "utf8");
    expect(source).toContain("ConsoleDashboardPage");
    expect(source).not.toContain("home.modules");
    expect(source).not.toContain("home.recents");
  });
});
