import { afterEach, expect, it, vi } from "vitest";

import { queryEntityPeek } from "@/features/dashboard/api";
import { getAccessSummary, getDataRow, loadDataSchema, queryDataRows } from "./accessApi";

afterEach(() => vi.unstubAllGlobals());

it("separates management requests from versioned entity data reads in the Console and dashboard", async () => {
  const fetch = vi.fn().mockImplementation(async () => new Response("{}"));
  vi.stubGlobal("fetch", fetch);

  await getAccessSummary("ent_1");
  await loadDataSchema("orders", {});
  await queryDataRows("orders", { limit: 50 });
  await getDataRow("orders", { row_id: 7 });
  await queryEntityPeek("orders", { limit: 5, include_total: false });

  expect(fetch.mock.calls.map(([url, init]) => [init.method ?? "GET", url])).toEqual([
    ["GET", "/api/entities/ent_1/access"],
    ["POST", "/api/data/v1/entities/orders/schema"],
    ["POST", "/api/data/v1/entities/orders/query"],
    ["POST", "/api/data/v1/entities/orders/get"],
    ["POST", "/api/data/v1/entities/orders/query"],
  ]);
});
