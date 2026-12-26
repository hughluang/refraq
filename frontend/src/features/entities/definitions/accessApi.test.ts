import { afterEach, expect, it, vi } from "vitest";

import { getAccessSummary, getDataRow, loadDataSchema, patchProfiles, previewAccess, queryDataRows, searchAccessSubjects } from "./accessApi";

afterEach(() => vi.unstubAllGlobals());

it("separates management requests from versioned entity data reads in the Console", async () => {
  const fetch = vi.fn().mockImplementation(async () => new Response("{}"));
  vi.stubGlobal("fetch", fetch);

  await getAccessSummary("ent_1");
  await loadDataSchema("orders", {});
  await queryDataRows("orders", { limit: 50, total_mode: "none" });
  await getDataRow("orders", { row_id: 7 });

  expect(fetch.mock.calls.map(([url, init]) => [init.method ?? "GET", url])).toEqual([
    ["GET", "/api/entities/ent_1/access"],
    ["POST", "/api/data/v1/entities/orders/schema"],
    ["POST", "/api/data/v1/entities/orders/query"],
    ["POST", "/api/data/v1/entities/orders/get"],
  ]);
});

it("encodes a scoped subject query and forwards cancellation", async () => {
  const controller = new AbortController();
  const fetch = vi.fn(async (_path: string, _init: RequestInit) => Response.json({
    items: [], total: 0, limit: 20, offset: 20,
  }));
  vi.stubGlobal("fetch", fetch);
  await searchAccessSubjects("ent_2", {
    type: "group", q: " A & B ", limit: 20, offset: 20, signal: controller.signal,
  });
  const [path, init] = fetch.mock.calls[0]!;
  const url = new URL(path, "http://localhost");
  expect(url.pathname).toBe("/api/entities/ent_2/access/subjects");
  expect(Object.fromEntries(url.searchParams)).toEqual({
    type: "group", q: "A & B", limit: "20", offset: "20",
  });
  controller.abort();
  expect(init.signal?.aborted).toBe(true);
});

it("preserves BIGINT keys when reading preview rows", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response('{"rows":{"items":[{"dept":9223372036854775807}]}}')));
  const preview = await previewAccess("e", {
    subject: { type: "user", id: "u" }, include_rows: true, resolve_references: true,
  });
  expect(preview.rows?.items[0]?.dept).toBe(BigInt("9223372036854775807"));
});

it("sends matrix additions and removals in a single PATCH", async () => {
  const fetch = vi.fn(async (_url: string, _init: RequestInit) => Response.json({ policy_revision: 4 }));
  vi.stubGlobal("fetch", fetch);
  const changes = [
    { profile_id: "p1", attribute_id: "email", level: null },
    { profile_id: "p2", attribute_id: "name", level: "clear" },
  ];
  expect(await patchProfiles("ent_1", changes)).toEqual({ policy_revision: 4 });
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch).toHaveBeenCalledWith("/api/entities/ent_1/access/profiles", expect.objectContaining({
    method: "PATCH", body: JSON.stringify({ changes }),
  }));
});
