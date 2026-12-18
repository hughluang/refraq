import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { IconApps, IconStack2 } from "@tabler/icons-react";
import { describe, expect, it } from "vitest";

import { moduleIcon } from "@/components/icons";
import { GENERATED_MODULE_CATALOG } from "@/features/console/module-identity/generated-catalog";
import en from "@/locales/en-US/common.json";
import zh from "@/locales/zh-CN/common.json";

const COPY_KEYS = [
  "layout.workspace.governance",
  "domains.title",
  "domains.create",
  "domains.overview",
  "domains.empty",
  "domains.emptyMatch",
  "domains.filterAll",
  "domains.uncategorized",
  "domains.assignModalTitle",
  "domains.assignSaved",
  "domains.tabs.entities",
  "domains.tabs.channels",
  "domains.actions.manageAssets",
  "domains.actions.transfer",
  "problems.DOMAIN_NOT_FOUND",
  "problems.DOMAIN_PARENT_NOT_FOUND",
  "problems.DOMAIN_NAME_INVALID",
  "problems.DOMAIN_DESCRIPTION_INVALID",
  "problems.DOMAIN_NAME_CONFLICT",
  "problems.DOMAIN_CYCLE_INVALID",
  "problems.DOMAIN_DEPTH_EXCEEDED",
  "problems.DOMAIN_ORDER_INVALID",
  "problems.DOMAIN_TRANSFER_INVALID",
  "problems.DOMAIN_IN_USE",
  "problems.DOMAIN_IN_USE_BARE",
] as const;

describe("domain module", () => {
  it("registers list and show routes only", () => {
    const domains = GENERATED_MODULE_CATALOG.find(
      (module) => module.id === "domains",
    );
    expect(domains?.routes).toEqual({
      list: "/console/domains",
      create: null,
      edit: null,
      show: "/console/domains/:id",
      aliases: [],
    });
    expect(domains?.icon).toBe("stack-2");
    expect(domains?.label_key).toBe("domains.title");
  });

  it("resolves the stack-2 icon instead of the apps fallback", () => {
    const rendered = renderToStaticMarkup(createElement(moduleIcon("stack-2")));
    const stack = renderToStaticMarkup(
      createElement(IconStack2, { size: 16, stroke: 1.5 }),
    );
    const apps = renderToStaticMarkup(
      createElement(IconApps, { size: 16, stroke: 1.5 }),
    );
    expect(rendered).toBe(stack);
    expect(rendered).not.toBe(apps);
  });

  it("has English and Chinese operator copy", () => {
    const english = en as Record<string, string>;
    const chinese = zh as Record<string, string>;
    for (const key of COPY_KEYS) {
      expect(english[key], key).toEqual(expect.any(String));
      expect(chinese[key], key).toEqual(expect.any(String));
      expect(english[key].length).toBeGreaterThan(0);
      expect(chinese[key].length).toBeGreaterThan(0);
    }
  });
});
