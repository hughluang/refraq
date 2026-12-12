import { readdirSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

import { GENERATED_MODULE_CATALOG } from "@/features/console/module-identity/generated-catalog";
import type { ModuleIdentity } from "@/features/console/module-identity/types";

const CONSOLE_APP_DIR = path.resolve(
  import.meta.dirname,
  "../../../app/console",
);

const CATCH_ALL_SEGMENT = "[...slug]";

function collectCatalogRoutePaths(modules: ModuleIdentity[]): Set<string> {
  const paths = new Set<string>();
  for (const module of modules) {
    const { list, create, edit, show, aliases } = module.routes;
    for (const route of [list, create, edit, show]) {
      if (route) {
        paths.add(route);
      }
    }
    for (const alias of aliases ?? []) {
      paths.add(alias.path);
    }
  }
  return paths;
}

function pageFileToRoute(relativePagePath: string): string | null {
  const parts = relativePagePath.split(path.sep);
  if (parts.pop() !== "page.tsx" || parts.includes(CATCH_ALL_SEGMENT)) {
    return null;
  }
  const segments = parts
    .filter((segment) => !(segment.startsWith("(") && segment.endsWith(")")))
    .map((segment) => segment.replace(/^\[(.+)\]$/, ":$1"));
  return ["/console", ...segments].join("/");
}

function collectConsolePageRoutes(files: string[]): Set<string> {
  const routes = new Set<string>();
  const pageByPattern = new Map<string, string>();
  for (const file of files) {
    const route = pageFileToRoute(file);
    if (!route) continue;
    const pattern = route.replace(/\/:[^/]+/g, "/:param");
    const previous = pageByPattern.get(pattern);
    if (previous) {
      throw new Error(
        `Duplicate console route ${route}: ${previous} and ${file}`,
      );
    }
    pageByPattern.set(pattern, file);
    routes.add(route);
  }
  return routes;
}

describe("console module catalog routes vs page.tsx", () => {
  it("omits route groups at any depth and skips shell files and the fallback", () => {
    const routes = collectConsolePageRoutes([
      path.join("(workbench)", "page.tsx"),
      path.join("(operations)", "monitoring", "(detail)", "entities", "[id]", "page.tsx"),
      path.join(CATCH_ALL_SEGMENT, "page.tsx"),
      "layout.tsx",
    ]);
    expect(routes).toEqual(
      new Set(["/console", "/console/monitoring/entities/:id"]),
    );
  });

  it.each([
    ["variables", "variables", "/console/channels/variables"],
    ["[id]", "[channelId]", "/console/channels/:channelId"],
  ])("rejects %s and %s across groups as duplicate routes", (left, right, route) => {
    const first = path.join("(first)", "channels", left, "page.tsx");
    const second = path.join("(second)", "channels", right, "page.tsx");
    expect(() => collectConsolePageRoutes([first, second])).toThrow(
      `Duplicate console route ${route}: ${first} and ${second}`,
    );
  });

  it("matches every catalog route to exactly one console page and vice versa", () => {
    const catalogRoutes = collectCatalogRoutePaths(GENERATED_MODULE_CATALOG);
    const pageRoutes = collectConsolePageRoutes(
      readdirSync(CONSOLE_APP_DIR, { recursive: true }),
    );

    const onlyInCatalog = [...catalogRoutes].filter(
      (route) => !pageRoutes.has(route),
    );
    const onlyInPages = [...pageRoutes].filter(
      (route) => !catalogRoutes.has(route),
    );

    expect(
      { onlyInCatalog, onlyInPages },
      "catalog routes and console page.tsx files must be in bijection",
    ).toEqual({ onlyInCatalog: [], onlyInPages: [] });
  });
});
