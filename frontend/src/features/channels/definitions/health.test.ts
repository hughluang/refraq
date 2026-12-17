/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { BizChannelsOverviewWindow } from "@/features/dashboard/widgets/BizChannelsOverviewWindow";
import { BizChannelWatchWindow } from "@/features/dashboard/widgets/BizChannelWatchWindow";
import en from "@/locales/en-US/common.json";
import type { ChannelMonitoring, FleetMonitoring } from "@/features/channels/monitoring/types";
import { fleetStats, formatRate } from "@/features/channels/monitoring/present";

const fetchChannelFleetMonitoring = vi.hoisted(() => vi.fn());
const fetchChannelMonitoring = vi.hoisted(() => vi.fn());
const listRuns = vi.hoisted(() => vi.fn());
const translate = (key: string, options?: Record<string, unknown>) => {
  const template = (en as Record<string, string>)[key] ?? key;
  if (!options) return template;
  return template.replace(/\{\{(\w+)\}\}/g, (_match, name: string) =>
    String(options[name] ?? ""),
  );
};

vi.mock("@refinedev/core", () => ({
  useTranslate: () => translate,
}));
vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children?: ReactNode }) =>
    createElement("a", { href }, children),
  useLinkStatus: () => ({ pending: false }),
}));
vi.mock("next/navigation", () => ({
  usePathname: () => "/console/channels/chn_1",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/features/channels/monitoring/api", () => ({
  fetchChannelFleetMonitoring,
  fetchChannelMonitoring,
}));
vi.mock("@/features/channels/definitions/api", () => ({
  listRuns,
}));

const fleet: FleetMonitoring = {
  query_since: "2026-12-02T23:00:00Z",
  generated_at: "2026-12-03T22:00:00Z",
  window: "24h",
  posture: { unhealthy: 0, attention: 0, running: 0, healthy: 1, unknown: 0 },
  pillars: { runs: 0, cadence: 0, checkpoint: 0, admission: 0 },
  totals: {
    succeeded: 1,
    failed: 3,
    retried: 0,
    cancelled: 0,
    skipped: 0,
    success_rate: 0.25,
    rows_written: 8,
    p95_ms: 2500,
    running: 0,
    queued: 0,
  },
  trend: [{ bucket_start: "2026-12-03T21:00:00Z", succeeded: 1, failed: 3 }],
  items: [],
  total: 0,
};

const failing: FleetMonitoring = {
  ...fleet,
  posture: { unhealthy: 1, attention: 0, running: 0, healthy: 0, unknown: 0 },
  pillars: { runs: 1, cadence: 0, checkpoint: 0, admission: 0 },
  items: [
    {
      channel_id: "chn_1",
      name: "Order sync",
      domain_id: null,
      active: true,
      trigger_type: "trigger.scheduled",
      draft_ahead: false,
      overall_status: "unhealthy",
      primary_pillar: "runs",
      primary_reason_code: "PERSISTENT_FAILURE",
      issue_since: "2026-12-03T20:00:00Z",
      primary_evidence_href: null,
      running: false,
      queued: false,
      next_run_at: "2026-12-03T22:00:00Z",
      last_success_at: "2026-12-03T18:00:00Z",
      unconsumed: null,
      success_rate: 0.25,
      p95_ms: 2500,
      retried: 0,
      failed: 3,
      succeeded: 1,
      runs_unhealthy: true,
      query_performance: {
        query_count: 0, query_duration_ms: 0, max_query_duration_ms: 0, slow_query_count: 0,
        rows_returned: 0, measured_count: 0, temp_read_bytes: null, temp_written_bytes: null,
      },
      write_quality: { version: 1, runs: 0, matched: 0, updated: 0, unchanged: 0, update_ratio: null, full_update_streak: 0 },
    },
  ],
  total: 1,
};

const detail: ChannelMonitoring = {
  ...failing.items[0],
  generated_at: fleet.generated_at,
  query_since: fleet.query_since,
  query_nodes: [],
  query_runs: [],
  window: "24h",
  pillars: [],
  draft_runs: 0,
  rows_written: 8,
  write_trend: [],
  write_runs: [],
  trend: fleet.trend,
  errors: [],
  failed_nodes: [],
  inbound: [],
  entities: [],
  checkpoints: [],
};

function wrap(node: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return createElement(
    QueryClientProvider,
    { client },
    createElement(MantineProvider, null, node),
  );
}

const chrome = {
  title: "Channels",
  editMode: false,
  dragging: false,
  dragHandleProps: {},
  configurable: false,
};

beforeEach(() => {
  class ResizeObserverStub {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  Object.defineProperty(window, "ResizeObserver", {
    writable: true,
    configurable: true,
    value: ResizeObserverStub,
  });
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    configurable: true,
    value: () => ({
      matches: false,
      addListener: () => undefined,
      removeListener: () => undefined,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      dispatchEvent: () => false,
    }),
  });
  fetchChannelFleetMonitoring.mockReset();
  fetchChannelMonitoring.mockReset();
  listRuns.mockReset();
});

afterEach(() => {
  cleanup();
});

it("keeps a recovered channel neutral even when the window still has failures", () => {
  expect(formatRate(null)).toBe("—");
  expect(fleetStats(fleet, translate).find((item) => item.id === "unhealthy")?.tone).toBe(
    "neutral",
  );
  expect(fleetStats(failing, translate).find((item) => item.id === "rate")?.value).toBe("25.0%");
});

it("shows stats only while the overview window is short", async () => {
  fetchChannelFleetMonitoring.mockResolvedValue(failing);
  render(
    wrap(
      createElement(BizChannelsOverviewWindow, {
        item: {
          id: "w1",
          kind: "biz_channels_overview",
          x: 0,
          y: 0,
          w: 6,
          h: 2,
          config: { window: "24h" },
        },
        chrome,
      }),
    ),
  );
  expect(await screen.findByText("25.0%")).toBeTruthy();
  expect(screen.queryByText("Order sync")).toBeNull();
});

it("shows the failing channel once the overview window is tall", async () => {
  fetchChannelFleetMonitoring.mockResolvedValue(failing);
  render(
    wrap(
      createElement(BizChannelsOverviewWindow, {
        item: {
          id: "w1",
          kind: "biz_channels_overview",
          x: 0,
          y: 0,
          w: 6,
          h: 5,
          config: { window: "30d" },
        },
        chrome,
      }),
    ),
  );
  expect(await screen.findByText("Order sync")).toBeTruthy();
  expect(screen.getByRole("link", { name: "Order sync" }).getAttribute("href"))
    .toBe("/console/monitoring/channels/chn_1");
  expect(screen.getByText("Failed after retries were exhausted")).toBeTruthy();
  expect(screen.getByText("Degraded")).toBeTruthy();
});

it("shows dashes when the watched channel has no runs", async () => {
  fetchChannelMonitoring.mockResolvedValue({
    ...detail,
    overall_status: "unknown",
    success_rate: null,
    last_success_at: null,
    next_run_at: null,
  });
  listRuns.mockResolvedValue({ items: [], total: 0, limit: 6, offset: 0 });
  render(
    wrap(
      createElement(BizChannelWatchWindow, {
        item: {
          id: "w2",
          kind: "biz_channel_watch",
          x: 0,
          y: 0,
          w: 6,
          h: 4,
          config: { channel_id: "chn_1" },
        },
        chrome,
      }),
    ),
  );
  expect(await screen.findByText("Success rate")).toBeTruthy();
  expect(screen.getByText("Since last success")).toBeTruthy();
  expect(screen.queryByText("Write orders")).toBeNull();
});

it("shows the failed node on a watched channel", async () => {
  fetchChannelMonitoring.mockResolvedValue(detail);
  listRuns.mockResolvedValue({
    items: [
      {
        job_id: "job_1",
        status: "failed",
        trigger_kind: "retry",
        failed_node_id: "n_write",
        nodes: [{ id: "n_write", name: "Write orders" }],
      },
    ],
    total: 1,
    limit: 6,
    offset: 0,
  });
  render(
    wrap(
      createElement(BizChannelWatchWindow, {
        item: {
          id: "w2",
          kind: "biz_channel_watch",
          x: 0,
          y: 0,
          w: 6,
          h: 4,
          config: { channel_id: "chn_1" },
        },
        chrome,
      }),
    ),
  );
  expect(await screen.findByText("Write orders")).toBeTruthy();
  expect(screen.getByText("Automatic retry")).toBeTruthy();
});
