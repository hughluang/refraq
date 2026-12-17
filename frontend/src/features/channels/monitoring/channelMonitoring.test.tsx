/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/locales/en-US/common.json";
import { ApiError } from "@/lib/api";
import { resetSessionStoreForTests, useSessionStore } from "@/providers/session-store";

import { ChannelMonitoringDetailPage } from "./ChannelMonitoringDetailPage";
import { ChannelMonitoringPage } from "./ChannelMonitoringPage";
import { diagnosisText } from "./present";
import type { ChannelMonitoring, FleetMonitoring, MonitoringRow } from "./types";

const fetchChannelFleetMonitoring = vi.hoisted(() => vi.fn());
const fetchChannelMonitoring = vi.hoisted(() => vi.fn());
const fetchChangedFieldCounts = vi.hoisted(() => vi.fn());
const getDatasetCapacity = vi.hoisted(() => vi.fn());

const translate = (key: string, options?: Record<string, unknown>) => {
  const template = (en as Record<string, string>)[key] ?? key;
  if (!options) return template;
  return template.replace(/\{\{(\w+)\}\}/g, (_match, name: string) => String(options[name] ?? ""));
};

vi.mock("@refinedev/core", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@refinedev/core")>();
  return {
    ...actual,
    useTranslate: () => translate,
    useBreadcrumb: () => ({ breadcrumbs: [] }),
  };
});
vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children?: ReactNode }) =>
    createElement("a", { href }, children),
  useLinkStatus: () => ({ pending: false }),
}));
vi.mock("next/navigation", () => ({
  usePathname: () => "/console/monitoring/channels",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/features/platform/branding/BrandingProvider", () => ({
  useBranding: () => ({ brandName: "Refraq" }),
}));
vi.mock("@/features/channels/monitoring/api", () => ({
  fetchChannelFleetMonitoring,
  fetchChannelMonitoring,
  fetchChangedFieldCounts,
}));
vi.mock("@/hooks/useFormatInstant", () => ({
  useShowInstant: () => (value: string) => value,
  useFormatInstant: () => (value: string) => value,
}));
vi.mock("@/features/channels/definitions/api", () => ({
  getDatasetCapacity,
}));
vi.mock("@/features/channels/dataset-usage/DatasetUsagePage", () => ({
  DatasetUsagePage: () => null,
}));

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return (
    <QueryClientProvider client={client}>
      <MantineProvider>{children}</MantineProvider>
    </QueryClientProvider>
  );
}

function row(partial: Partial<MonitoringRow> & Pick<MonitoringRow, "channel_id" | "name" | "overall_status">): MonitoringRow {
  return {
    domain_id: null,
    active: true,
    trigger_type: "trigger.scheduled",
    draft_ahead: false,
    primary_pillar: null,
    primary_reason_code: null,
    issue_since: null,
    primary_evidence_href: null,
    running: false,
    queued: false,
    next_run_at: null,
    last_success_at: null,
    unconsumed: null,
    success_rate: 1,
    p95_ms: 1000,
    retried: 0,
    failed: 0,
    succeeded: 1,
    runs_unhealthy: false,
    query_performance: {
      query_count: 0, query_duration_ms: 0, max_query_duration_ms: 0, slow_query_count: 0,
      rows_returned: 0, measured_count: 0, temp_read_bytes: null, temp_written_bytes: null,
    },
    write_quality: { version: 1, runs: 0, matched: 0, updated: 0, unchanged: 0, update_ratio: null, full_update_streak: 0 },
    ...partial,
  };
}

const unhealthy = row({
  channel_id: "chn_bad",
  name: "Order sync",
  overall_status: "unhealthy",
  primary_pillar: "runs",
  primary_reason_code: "PERSISTENT_FAILURE",
  issue_since: new Date(Date.now() - 14 * 60 * 60 * 1000).toISOString(),
  runs_unhealthy: true,
  success_rate: 0.96,
  failed: 1,
  succeeded: 28,
});

const quiet = row({
  channel_id: "chn_ok",
  name: "Quiet",
  overall_status: "healthy",
});

const fleet: FleetMonitoring = {
  query_since: "2026-12-08T01:00:00Z",
  generated_at: "2026-12-09T00:00:00Z",
  window: "24h",
  posture: { unhealthy: 1, attention: 0, running: 0, healthy: 1, unknown: 0 },
  pillars: { runs: 1, cadence: 0, checkpoint: 0, admission: 0 },
  totals: {
    succeeded: 29,
    failed: 1,
    retried: 2,
    cancelled: 0,
    skipped: 0,
    success_rate: 0.966,
    rows_written: 10,
    p95_ms: 1200,
    running: 0,
    queued: 0,
  },
  trend: [{ bucket_start: "2026-12-08T00:00:00Z", succeeded: 29, failed: 1 }],
  items: [unhealthy, quiet],
  total: 2,
};

const manual: ChannelMonitoring = {
  ...quiet,
  channel_id: "chn_manual",
  name: "Manual load",
  trigger_type: "trigger.manual",
  generated_at: fleet.generated_at,
  query_since: fleet.query_since,
  query_nodes: [],
  query_runs: [],
  window: "24h",
  pillars: [
    { pillar: "runs", status: "healthy", reason_code: "OK", issue_since: null, evidence_href: null, detail: {} },
    { pillar: "cadence", status: "unknown", reason_code: "NOT_SCHEDULED", issue_since: null, evidence_href: null, detail: {} },
    { pillar: "checkpoint", status: "unknown", reason_code: "NO_CHECKPOINT_NODE", issue_since: null, evidence_href: null, detail: {} },
    { pillar: "admission", status: "unknown", reason_code: "NO_ADMISSION_ACTIVITY", issue_since: null, evidence_href: null, detail: {} },
  ],
  draft_runs: 0,
  rows_written: 0,
  write_trend: [],
  write_runs: [],
  trend: [],
  errors: [],
  failed_nodes: [],
  inbound: [],
  entities: [],
  checkpoints: [],
};

describe("channel monitoring", () => {
  beforeEach(() => {
    class ResizeObserverStub {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
    vi.stubGlobal("ResizeObserver", ResizeObserverStub);
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: false,
        media: query,
        onchange: null,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    });
    resetSessionStoreForTests();
    useSessionStore.setState({
      user: {
        id: "u1",
        account: "tester",
        display_name: "Tester",
        role_id: "role_ops",
        role_key: "operator",
        role_name: "Operator",
        locale: "en-US",
        email: null,
        identity_source: "local",
        permissions: ["channel:read"],
        display_timezone: null,
      },
    });
    fetchChannelFleetMonitoring.mockReset();
    fetchChannelMonitoring.mockReset();
    fetchChangedFieldCounts.mockReset();
    getDatasetCapacity.mockReset();
    unhealthy.issue_since = new Date(Date.now() - 14 * 60 * 60 * 1000).toISOString();
    fetchChannelFleetMonitoring.mockResolvedValue(fleet);
    getDatasetCapacity.mockResolvedValue({ used_bytes: 1, ceiling_bytes: 10 });
  });

  afterEach(() => {
    cleanup();
  });

  it("reads the diagnosis without a hover and keeps posture when the history window changes", async () => {
    const now = new Date();
    expect(diagnosisText(unhealthy, translate, now)).toContain("Runs · Failed after retries were exhausted · For ");
    expect(diagnosisText(quiet, translate, now)).toBe("Healthy");

    render(<ChannelMonitoringPage />, { wrapper });

    await waitFor(() => {
      expect(screen.getByText("Runs · Failed after retries were exhausted · For 14h")).toBeTruthy();
    });
    const names = screen.getAllByRole("link").map((link) => link.textContent);
    expect(names.indexOf("Order sync")).toBeLessThan(names.indexOf("Quiet"));
    expect(screen.getByRole("link", { name: "Order sync" }).getAttribute("href"))
      .toBe("/console/monitoring/channels/chn_bad");
    expect(screen.getByRole("button", { name: "Refresh" })).toBeTruthy();
    expect(screen.getByText("Last 24 hours")).toBeTruthy();
    expect(fetchChannelFleetMonitoring).toHaveBeenCalledWith(
      expect.objectContaining({ window: "24h" }),
    );

    fireEvent.click(screen.getByText("Last 30 days"));
    await waitFor(() => {
      expect(fetchChannelFleetMonitoring).toHaveBeenCalledWith(
        expect.objectContaining({ window: "30d" }),
      );
      expect(screen.getByText(/Failed after retries were exhausted/)).toBeTruthy();
    });
    expect(screen.getAllByText("Unhealthy").length).toBeGreaterThan(0);
  });

  it("links to the channel record, its rejections and related entity monitoring", async () => {
    fetchChannelMonitoring.mockResolvedValue({
      ...manual,
      trigger_type: "trigger.inbound",
      entities: [{ entity_id: "ent_1", role: "target", name: "Orders", status: "healthy" }],
    });
    render(<ChannelMonitoringDetailPage channelId="chn_manual" />, { wrapper });
    const related = await screen.findByRole("link", { name: "Orders" });
    expect(related.getAttribute("href")).toBe("/console/monitoring/entities/ent_1");
    expect(screen.getByRole("link", { name: "Open channel" }).getAttribute("href"))
      .toBe("/console/channels/chn_manual");
    expect(screen.getByRole("link", { name: "Open rejections" }).getAttribute("href"))
      .toBe("/console/channels/chn_manual?panel=rejections");
  });

  it("distinguishes partial, zero and missing spill measurements in the fleet", async () => {
    const metrics = {
      query_count: 3, query_duration_ms: 9000, max_query_duration_ms: 8000,
      slow_query_count: 1, rows_returned: 12000, measured_count: 2,
      temp_read_bytes: 0, temp_written_bytes: 1048576,
    };
    fetchChannelFleetMonitoring.mockResolvedValue({
      ...fleet,
      items: [
        { ...quiet, query_performance: metrics },
        { ...unhealthy, query_performance: { ...metrics, measured_count: 0, temp_written_bytes: null } },
        { ...quiet, channel_id: "zero", query_performance: { ...metrics, measured_count: 3, temp_written_bytes: 0 } },
      ],
    });
    render(<ChannelMonitoringPage />, { wrapper });
    expect(await screen.findByText("Temp written ≥ 1 MiB")).toBeTruthy();
    expect(screen.getByText("Temp written —")).toBeTruthy();
    expect(screen.getByText("Temp written 0 B")).toBeTruthy();
  });

  it("shows actual node versions and links only to retained query runs", async () => {
    const metrics = {
      version: 3, query_count: 2, query_duration_ms: 11000, max_query_duration_ms: 10000,
      slow_query_count: 1, rows_returned: 9999, measured_count: 2,
      temp_read_bytes: 4194304, temp_written_bytes: 8388608,
    };
    const href = "/console/channels/chn_ok/runs/job_query";
    fetchChannelMonitoring.mockResolvedValue({
      ...manual, query_performance: metrics, query_since: fleet.generated_at,
      query_nodes: [{ ...metrics, node_id: "nd_resolve" }],
      query_runs: [
        { ...metrics, job_id: "job_query", finished_at: "recent", evidence_href: href },
        { ...metrics, job_id: "job_deleted", finished_at: "deleted", evidence_href: null },
      ],
    });
    render(<ChannelMonitoringDetailPage channelId="chn_ok" />, { wrapper });
    expect(await screen.findByText("nd_resolve")).toBeTruthy();
    expect(screen.getAllByText("v3")).toHaveLength(3);
    expect(screen.getAllByText("8 MiB").length).toBeGreaterThan(1);
    expect(screen.getByRole("link", { name: "recent" }).getAttribute("href")).toBe(href);
    expect(screen.queryByRole("link", { name: "deleted" })).toBeNull();
    expect(screen.getByText("deleted")).toBeTruthy();
  });

  it("shows the write ratio and loads changed fields only on request", async () => {
    const counts = { matched: 10, updated: 3, unchanged: 7, update_ratio: 0.3 };
    const href = "/console/channels/chn_ok/runs/job_ok";
    fetchChannelMonitoring.mockResolvedValue({
      ...manual, ...quiet,
      write_quality: { ...counts, version: 2, runs: 1, full_update_streak: 0 },
      write_runs: [{ ...counts, job_id: "job_ok", finished_at: fleet.generated_at, evidence_href: href }],
      entities: [{ entity_id: "ent_1", role: "write", name: "Orders", status: "healthy" }],
    });
    fetchChangedFieldCounts.mockResolvedValueOnce({
      sampled_updates: 8, fields: [{ name: "modified_at", count: 7 }],
    }).mockRejectedValueOnce(new ApiError(403, "AUTH_FORBIDDEN", ""));
    render(<ChannelMonitoringDetailPage channelId="chn_ok" />, { wrapper });
    const sample = await screen.findByRole("button", { name: "Sample changed fields" });
    expect(fetchChangedFieldCounts).not.toHaveBeenCalled();
    expect(screen.getByText(/3 updated · 7 unchanged · 30.0%/)).toBeTruthy();
    expect(screen.getByRole("link", { name: fleet.generated_at }).getAttribute("href")).toBe(href);
    fireEvent.click(sample);
    expect(await screen.findByText("modified_at")).toBeTruthy();
    expect(fetchChangedFieldCounts).toHaveBeenCalledWith("ent_1", expect.anything());
    fireEvent.click(screen.getByRole("button", { name: "Hide changed fields" }));
    fireEvent.click(screen.getByRole("button", { name: "Sample changed fields" }));
    expect(await screen.findByText(/do not have access/)).toBeTruthy();
    expect(screen.queryByText("modified_at")).toBeNull();
  });

  it("hides cadence, checkpoint, and admission sections that do not apply", async () => {
    fetchChannelMonitoring.mockResolvedValue(manual);
    render(<ChannelMonitoringDetailPage channelId="chn_manual" />, { wrapper });
    await waitFor(() => {
      expect(screen.getByText("Manual load")).toBeTruthy();
    });
    expect(screen.getByText("No retained query measurements in this window.")).toBeTruthy();
    expect(screen.getAllByText("Not applicable").length).toBeGreaterThanOrEqual(3);
    expect(screen.queryByText("Cadence / Checkpoint")).toBeNull();
    expect(screen.queryByText("Open rejections")).toBeNull();
  });
});
