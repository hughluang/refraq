/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { BizChannelsOverviewWindow } from "@/features/dashboard/widgets/BizChannelsOverviewWindow";
import { BizChannelWatchWindow } from "@/features/dashboard/widgets/BizChannelWatchWindow";
import en from "@/locales/en-US/common.json";

import { ChannelHealthPanel } from "./ChannelHealthPanel";
import {
  attentionSignals,
  formatAge,
  formatRate,
  healthStats,
  inboundBreakdown,
  triggerMix,
} from "./health";
import type { ChannelHealth } from "./types";

const fetchChannelHealth = vi.hoisted(() => vi.fn());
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
vi.mock("@/features/channels/api", () => ({
  fetchChannelHealth,
  listRuns,
}));

const empty: ChannelHealth = {
  window: "24h",
  since: "2026-12-02T22:00:00Z",
  until: "2026-12-03T21:00:00Z",
  bucket: "hour",
  population: { total: 0, active: 0, inactive: 0, never_published: 0, draft_ahead: 0 },
  runs: {
    total: 0,
    succeeded: 0,
    failed: 0,
    cancelled: 0,
    skipped: 0,
    success_rate: null,
    p95_duration_ms: null,
    rows_inserted: 0,
    rows_updated: 0,
    rows_deleted: 0,
    rows_unchanged: 0,
  },
  by_trigger: [],
  inbound: [],
  trend: [],
  errors: [],
  attention: [],
  channel: null,
};

const failing: ChannelHealth = {
  ...empty,
  population: { total: 1, active: 1, inactive: 0, never_published: 0, draft_ahead: 0 },
  runs: {
    ...empty.runs,
    total: 4,
    succeeded: 1,
    failed: 3,
    success_rate: 0.25,
    p95_duration_ms: 2500,
    rows_inserted: 8,
  },
  by_trigger: [
    {
      trigger_kind: "schedule",
      total: 4,
      succeeded: 1,
      failed: 3,
      cancelled: 0,
      skipped: 0,
      success_rate: 0.25,
    },
  ],
  inbound: [{ outcome: "accepted", count: 2 }],
  trend: [{ bucket_start: "2026-12-03T21:00:00Z", succeeded: 1, failed: 3 }],
  errors: [{ code: "CHANNEL_NODE_FAILED", count: 3 }],
  attention: [
    {
      channel_id: "chn_1",
      name: "Order sync",
      reason: "persistent_failure",
      failure_streak: 3,
      failed: 3,
      succeeded: 1,
      total: 4,
    },
  ],
  channel: {
    id: "chn_1",
    name: "Order sync",
    last_succeeded_at: "2026-12-03T18:00:00Z",
    last_failed_at: "2026-12-03T20:00:00Z",
    last_run_at: "2026-12-03T20:00:00Z",
    next_run_at: "2026-12-03T22:00:00Z",
    queued: 0,
    running: 0,
    failure_streak: 3,
    failed_nodes: [{ node_id: "n_write", name: "Write orders", count: 3 }],
    checkpoint_advanced_at: "2026-12-03T18:00:04Z",
  },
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
    value: () => ({
      matches: false,
      addListener: () => undefined,
      removeListener: () => undefined,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      dispatchEvent: () => false,
    }),
  });
  fetchChannelHealth.mockReset();
  listRuns.mockReset();
});

afterEach(() => {
  cleanup();
});

it("maps an empty window to dashes and a failing window to attention", () => {
  expect(formatRate(null)).toBe("—");
  expect(healthStats(empty, translate)[1]?.value).toBe("—");
  expect(healthStats(empty, translate).map((item) => item.id)).toEqual([
    "runs",
    "rate",
    "failed",
    "rows",
  ]);
  expect(healthStats(failing, translate).find((item) => item.id === "inbound")?.value).toBe(2);
  expect(triggerMix(failing, translate)[0]?.label).toBe("Scheduled");
  expect(attentionSignals(failing, translate)[0]?.label).toBe("Order sync");
  expect(inboundBreakdown(failing, translate)[0]?.label).toBe("Accepted");
  expect(formatAge("2026-12-03T20:00:00Z", new Date("2026-12-03T22:30:00Z"), translate)).toBe(
    "2 h ago",
  );
});

it("shows stats only while the overview window is short", async () => {
  fetchChannelHealth.mockResolvedValue(failing);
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
  fetchChannelHealth.mockResolvedValue(failing);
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
          config: { window: "7d" },
        },
        chrome,
      }),
    ),
  );
  expect(await screen.findByText("Order sync")).toBeTruthy();
  expect(screen.getByText("Persistent failure")).toBeTruthy();
});

it("shows dashes when the watched channel has no runs", async () => {
  fetchChannelHealth.mockResolvedValue({
    ...empty,
    channel: { ...failing.channel, failure_streak: 0, running: 0, failed_nodes: [] },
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
  fetchChannelHealth.mockResolvedValue(failing);
  listRuns.mockResolvedValue({
    items: [
      {
        job_id: "job_1",
        status: "failed",
        trigger_kind: "retry",
        failed_node_id: "n_write",
        nodes: [{ id: "n_write", name: "Write orders" }],
        scheduled_for: null,
        created_at: "2026-12-03T20:00:00Z",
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

it("shows an empty checkpoint line", async () => {
  fetchChannelHealth.mockResolvedValue({
    ...empty,
    channel: {
      ...failing.channel,
      last_succeeded_at: null,
      next_run_at: null,
      failure_streak: 0,
      failed_nodes: [],
      checkpoint_advanced_at: null,
    },
  });
  render(wrap(createElement(ChannelHealthPanel, { channelId: "chn_1" })));
  expect(await screen.findByText("Checkpoint advanced —")).toBeTruthy();
});

it("shows failures on the channel health panel", async () => {
  fetchChannelHealth.mockResolvedValue(failing);
  render(wrap(createElement(ChannelHealthPanel, { channelId: "chn_1" })));
  expect(await screen.findByText("CHANNEL_NODE_FAILED")).toBeTruthy();
  expect(screen.getByText("Write orders")).toBeTruthy();
  expect(screen.getByText("Accepted")).toBeTruthy();
});
