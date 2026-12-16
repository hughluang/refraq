import { beforeEach, expect, it, vi } from "vitest";

import { listEntityAccessLogs } from "../api";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", () => ({ apiClient: api }));
beforeEach(() => api.mockReset());

it("requests the selected window with the current log filters, page and cancellation signal", async () => {
  const { signal } = new AbortController();
  await listEntityAccessLogs({
    window: "24h",
    entity_id: "orders/a",
    outcome: "error",
    verb: "sql",
    request_id: "req_1",
    limit: 25,
    offset: 50,
  }, signal);
  const [path, init] = api.mock.calls[0];
  const url = new URL(path, "https://example.test");
  expect(url.pathname).toBe("/entities/access-logs");
  expect(Object.fromEntries(url.searchParams)).toEqual({
    window: "24h",
    entity_id: "orders/a",
    outcome: "error",
    verb: "sql",
    request_id: "req_1",
    limit: "25",
    offset: "50",
  });
  expect(init.signal).toBe(signal);
});

const since = "2026-12-01T12:00:00Z";
const until = "2026-12-02T12:00:00Z";

it.each([{ since }, { until }, { since, until }])(
  "gives explicit log bounds %o precedence over the rolling window",
  async (bounds) => {
    await listEntityAccessLogs({ window: "7d", ...bounds });
    const url = new URL(api.mock.calls[0][0], "https://example.test");
    expect(Object.fromEntries(url.searchParams)).toEqual(bounds);
  },
);

it("leaves the default log interval to the server", async () => {
  await listEntityAccessLogs();
  expect(api.mock.calls[0][0]).toBe("/entities/access-logs");
});
