import { describe, expect, it } from "vitest";

import {
  evaluateCan,
  isAccessEvaluationPending,
  matchPath,
  toRefineResources,
} from "@/features/console/module-identity/adapters";
import { GENERATED_MODULE_CATALOG } from "@/features/console/module-identity/generated-catalog";

const CATALOG = GENERATED_MODULE_CATALOG;

describe("toRefineResources", () => {
  it("maps list/create/edit/show routes and label keys", () => {
    const resources = toRefineResources(CATALOG);
    expect(resources.find((item) => item.name === "schedules")).toEqual({
      name: "schedules",
      list: "/console/schedules",
      edit: "/console/schedules",
      show: "/console/sources/:id/schedules",
      meta: { label: "schedules.title" },
    });
    expect(resources.find((item) => item.name === "account")).toEqual({
      name: "account",
      show: "/console/account",
      meta: { label: "account.title" },
    });
    expect(resources.find((item) => item.name === "sources")).toEqual({
      name: "sources",
      list: "/console/sources",
      create: "/console/sources/new",
      edit: "/console/sources/:id/edit",
      show: "/console/sources/:id",
      meta: { label: "sources.title" },
    });
  });
});

describe("evaluateCan", () => {
  it("grants list when permission present", () => {
    expect(evaluateCan(CATALOG, ["users:read"], "users", "list")).toEqual({
      can: true,
    });
  });

  it("denies with required permission reason", () => {
    expect(evaluateCan(CATALOG, ["users:read"], "users", "create")).toEqual({
      can: false,
      reason: "users:write",
    });
  });

  it("grants catalog show with metadata:read", () => {
    expect(
      evaluateCan(CATALOG, ["metadata:read"], "catalog", "show"),
    ).toEqual({ can: true });
  });

  it("grants sources show with sources:read", () => {
    expect(evaluateCan(CATALOG, ["sources:read"], "sources", "show")).toEqual({
      can: true,
    });
  });

  it("denies sources show when only metadata:read is present", () => {
    expect(
      evaluateCan(CATALOG, ["metadata:read"], "sources", "show"),
    ).toEqual({ can: false, reason: "sources:read" });
  });

  it("lets sources:access_manage open the source list and record without sources:read", () => {
    expect(
      evaluateCan(CATALOG, ["sources:access_manage"], "sources", "list"),
    ).toEqual({ can: true });
    expect(
      evaluateCan(CATALOG, ["sources:access_manage"], "sources", "show"),
    ).toEqual({ can: true });
    expect(
      evaluateCan(CATALOG, ["sources:access_manage"], "sources", "create"),
    ).toEqual({ can: false, reason: "sources:write" });
    expect(
      evaluateCan(CATALOG, ["sources:access_manage"], "sources", "edit"),
    ).toEqual({ can: false, reason: "sources:write" });
    expect(
      evaluateCan(CATALOG, ["sources:access_manage"], "sources", "delete"),
    ).toEqual({ can: false, reason: "sources:write" });
    expect(
      evaluateCan(CATALOG, ["sources:access_manage"], "users", "list"),
    ).toEqual({ can: false, reason: "users:read" });
  });

  it("grants schedules show with jobs:read", () => {
    expect(
      evaluateCan(CATALOG, ["jobs:read"], "schedules", "show"),
    ).toEqual({ can: true });
  });

  it("grants account show with console:access", () => {
    expect(
      evaluateCan(CATALOG, ["console:access"], "account", "show"),
    ).toEqual({ can: true });
  });

  it("grants mcp list and show with only console:access", () => {
    const mcp = CATALOG.find((item) => item.id === "mcp");
    expect(mcp?.actions.show).toBe("console:access");
    expect(evaluateCan(CATALOG, ["console:access"], "mcp", "list")).toEqual({
      can: true,
    });
    expect(evaluateCan(CATALOG, ["console:access"], "mcp", "show")).toEqual({
      can: true,
    });
  });

  it("grants entities show with entity:read", () => {
    expect(
      evaluateCan(CATALOG, ["entity:read"], "entities", "show"),
    ).toEqual({ can: true });
  });

  it("grants entity pages to a data reader or an access manager", () => {
    for (const resource of ["entities", "entity-monitoring"] as const) {
      expect(
        evaluateCan(CATALOG, ["entity:data_read"], resource, "list"),
      ).toEqual({ can: true });
      expect(
        evaluateCan(CATALOG, ["entity:access_manage"], resource, "show"),
      ).toEqual({ can: true });
    }
    expect(
      evaluateCan(CATALOG, ["entity:data_read"], "entities", "edit"),
    ).toEqual({ can: false, reason: "entity:write" });
  });

  it("grants catalog sample with catalog:sample", () => {
    expect(
      evaluateCan(CATALOG, ["catalog:sample"], "catalog", "sample"),
    ).toEqual({ can: true });
  });

  it("denies catalog sample when only metadata:write is present", () => {
    expect(
      evaluateCan(CATALOG, ["metadata:write"], "catalog", "sample"),
    ).toEqual({ can: false, reason: "catalog:sample" });
  });

  it("rejects unknown resource and unsupported action", () => {
    expect(evaluateCan(CATALOG, [], "nope", "list")).toEqual({
      can: false,
      reason: "unknown_resource",
    });
    expect(
      evaluateCan(CATALOG, ["settings:read"], "settings", "create"),
    ).toEqual({ can: false, reason: "unsupported_action" });
  });
});

describe("isAccessEvaluationPending", () => {
  it("treats loading and undefined data as pending", () => {
    expect(isAccessEvaluationPending(true, { can: false })).toBe(true);
    expect(isAccessEvaluationPending(false, undefined)).toBe(true);
  });

  it("treats identity and permission bootstrap reasons as pending", () => {
    expect(
      isAccessEvaluationPending(false, {
        can: false,
        reason: "module_identity_not_ready",
      }),
    ).toBe(true);
    expect(
      isAccessEvaluationPending(false, {
        can: false,
        reason: "user_permissions_not_ready",
      }),
    ).toBe(true);
  });

  it("does not treat a resolved catalog:sample deny as pending", () => {
    expect(
      isAccessEvaluationPending(false, {
        can: false,
        reason: "catalog:sample",
      }),
    ).toBe(false);
    expect(isAccessEvaluationPending(false, { can: true })).toBe(false);
  });
});

describe("matchPath", () => {
  it.each([
    "/console/entity-monitoring",
    "/console/entity-monitoring/ent_1",
    "/console/channel-monitoring",
    "/console/channel-monitoring/ch_1",
    "/console/channel-variables",
  ])("does not match retired page %s", (pathname) => {
    expect(matchPath(pathname, CATALOG)).toBeNull();
  });

  it.each([
    ["/console/channels/variables", "channel-variables", "list"],
    ["/console/channels/new", "channels", "create"],
    ["/console/channels/ch_1", "channels", "show"],
    ["/console/channels/ch_1/edit", "channels", "edit"],
    ["/console/channels/ch_1/runs/job_1", "channels", "show"],
    ["/console/monitoring/entities", "entity-monitoring", "list"],
    ["/console/monitoring/entities/ent_1", "entity-monitoring", "show"],
    ["/console/monitoring/channels", "channel-monitoring", "list"],
    ["/console/monitoring/channels/ch_1", "channel-monitoring", "show"],
  ])("maps %s to %s %s", (pathname, resource, action) => {
    expect(matchPath(pathname, CATALOG)).toEqual({ resource, action });
  });

  it("prefers static routes and aliases to a dynamic alias in an earlier module", () => {
    const modules = [
      {
        id: "channels",
        label_key: "channels.title",
        routes: {
          list: "/console/channels",
          aliases: [{ path: "/console/channels/:id", action: "show" }],
        },
        actions: { list: "channel:read", show: "channel:read" },
      },
      {
        id: "channel-variables",
        label_key: "channelVariables.title",
        routes: {
          list: "/console/channels/variables",
          aliases: [{ path: "/console/channels/vars", action: "list" }],
        },
        actions: { list: "channel:read" },
      },
    ];
    for (const pathname of [
      "/console/channels/variables",
      "/console/channels/variables/",
      "/console/channels/vars",
    ]) {
      expect(matchPath(pathname, modules)).toEqual({
        resource: "channel-variables",
        action: "list",
      });
    }
  });

  it("matches list create and edit routes", () => {
    expect(matchPath("/console/users", CATALOG)).toEqual({
      resource: "users",
      action: "list",
    });
    expect(matchPath("/console/users/new", CATALOG)).toEqual({
      resource: "users",
      action: "create",
    });
    expect(matchPath("/console/roles/abc", CATALOG)).toEqual({
      resource: "roles",
      action: "edit",
    });
  });

  it("does not match removed /console/tokens path", () => {
    expect(matchPath("/console/tokens", CATALOG)).toBeNull();
  });

  it("matches metadata module routes including catalog show", () => {
    expect(matchPath("/console/sources", CATALOG)).toEqual({
      resource: "sources",
      action: "list",
    });
    expect(matchPath("/console/sources/new", CATALOG)).toEqual({
      resource: "sources",
      action: "create",
    });
    expect(matchPath("/console/sources/src_1", CATALOG)).toEqual({
      resource: "sources",
      action: "show",
    });
    expect(matchPath("/console/sources/src_1/edit", CATALOG)).toEqual({
      resource: "sources",
      action: "edit",
    });
    expect(matchPath("/console/catalog", CATALOG)).toEqual({
      resource: "catalog",
      action: "list",
    });
    expect(matchPath("/console/catalog/obj_1", CATALOG)).toEqual({
      resource: "catalog",
      action: "show",
    });
    expect(matchPath("/console/entities", CATALOG)).toEqual({
      resource: "entities",
      action: "list",
    });
    expect(matchPath("/console/entities/new", CATALOG)).toEqual({
      resource: "entities",
      action: "create",
    });
    expect(matchPath("/console/entities/ent_1", CATALOG)).toEqual({
      resource: "entities",
      action: "show",
    });
    expect(matchPath("/console/entities/ent_1/edit", CATALOG)).toEqual({
      resource: "entities",
      action: "edit",
    });
    expect(matchPath("/console/jobs", CATALOG)).toEqual({
      resource: "jobs",
      action: "list",
    });
    expect(matchPath("/console/schedules", CATALOG)).toEqual({
      resource: "schedules",
      action: "list",
    });
    expect(
      matchPath("/console/sources/src_1/structure-diffs", CATALOG),
    ).toEqual({
      resource: "sources",
      action: "show",
    });
  });

  it("matches alias and primary show routes for source subpages", () => {
    expect(
      matchPath(
        "/console/sources/src_1/structure-diffs/sdiff_1",
        CATALOG,
      ),
    ).toEqual({
      resource: "sources",
      action: "show",
    });
    expect(matchPath("/console/sources/src_1/schedules", CATALOG)).toEqual({
      resource: "schedules",
      action: "show",
    });
    expect(matchPath("/console/account", CATALOG)).toEqual({
      resource: "account",
      action: "show",
    });
  });

  it("maps the mcp overview and both detail paths", () => {
    expect(matchPath("/console/mcp", CATALOG)).toEqual({
      resource: "mcp",
      action: "list",
    });
    expect(matchPath("/console/mcp/metadata", CATALOG)).toEqual({
      resource: "mcp",
      action: "show",
    });
    expect(matchPath("/console/mcp/entity", CATALOG)).toEqual({
      resource: "mcp",
      action: "show",
    });
  });

  it("admits Metadata service health for metadata or host readers", () => {
    expect(matchPath("/console/services/metadata", CATALOG)).toEqual({
      resource: "services",
      action: "show",
    });
    expect(
      evaluateCan(CATALOG, ["metadata:read"], "services", "show").can,
    ).toBe(true);
    expect(evaluateCan(CATALOG, ["host:read"], "services", "show").can).toBe(
      true,
    );
    expect(evaluateCan(CATALOG, ["console:access"], "services", "show").can).toBe(
      false,
    );
  });

  it("returns null for unregistered paths", () => {
    expect(matchPath("/console/unknown", CATALOG)).toBeNull();
    expect(matchPath("/console/sources/src_1/not-a-page", CATALOG)).toBeNull();
  });
});

it("gates Mirror diagnostics with the same read permission as Mirror details", () => {
  const matched = matchPath("/console/mirrors/diagnostics", CATALOG);
  expect(matched).toEqual({ resource: "mirrors", action: "list" });
  expect(evaluateCan(CATALOG, ["metadata:read"], matched!.resource, matched!.action).can).toBe(true);
  expect(evaluateCan(CATALOG, [], matched!.resource, matched!.action).can).toBe(false);
});

it("gates Mirror deploy and connect as a collection rather than a Mirror ID", () => {
  const matched = matchPath("/console/mirrors/setup", CATALOG);
  expect(matched).toEqual({ resource: "mirrors", action: "list" });
  expect(evaluateCan(CATALOG, ["metadata:read"], matched!.resource, matched!.action).can).toBe(true);
  expect(evaluateCan(CATALOG, ["sources:write"], matched!.resource, matched!.action).can).toBe(true);
});

it("gates Mirror Inventory as a collection rather than a Mirror ID", () => {
  const matched = matchPath("/console/mirrors/inventory", CATALOG);
  expect(matched).toEqual({ resource: "mirrors", action: "list" });
  expect(evaluateCan(CATALOG, ["metadata:read"], matched!.resource, matched!.action).can).toBe(true);
  expect(evaluateCan(CATALOG, ["sources:write"], matched!.resource, matched!.action).can).toBe(true);
});
