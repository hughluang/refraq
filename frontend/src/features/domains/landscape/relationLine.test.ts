import { describe, expect, it } from "vitest";

import { buildRootAtlasPalettes } from "./domainColors";
import { edgeCrossColor, relationLineAppearance } from "./engine/color";
import type { Domain } from "./types";

const domains: Domain[] = [
  { id: "dom-sales", name: "Sales", parentId: null },
  { id: "dom-ops", name: "Ops", parentId: null },
];

describe("relationLineAppearance", () => {
  const palettes = buildRootAtlasPalettes(domains, "light");
  const salesInk = palettes.get("dom-sales")!.ink;

  it("uses the shared root ink when both ends stay in one domain group", () => {
    expect(relationLineAppearance("dom-sales", "dom-sales", salesInk, "light")).toEqual({
      crossDomain: false,
      stroke: salesInk,
    });
    expect(relationLineAppearance(null, null, palettes.get(null)!.ink, "light").crossDomain).toBe(false);
  });

  it("uses a neutral stroke when the ends belong to different root groups", () => {
    expect(relationLineAppearance("dom-sales", "dom-ops", salesInk, "light")).toEqual({
      crossDomain: true,
      stroke: edgeCrossColor("light"),
    });
    expect(relationLineAppearance("dom-sales", null, salesInk, "dark")).toEqual({
      crossDomain: true,
      stroke: edgeCrossColor("dark"),
    });
    expect(edgeCrossColor("light")).not.toBe(salesInk);
  });
});
