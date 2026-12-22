/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { keepPreviousData, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EntityServingHealthWindow } from "@/features/dashboard/widgets/EntityServingHealthWindow";
import {
  resetSessionStoreForTests,
  useSessionStore,
  type CurrentUser,
} from "@/providers/session-store";

import * as api from "../api";
import { EntityMonitoringDetailPage } from "../EntityMonitoringDetailPage";
import { EntityMonitoringPage } from "../EntityMonitoringPage";
import {
  PILLAR_ORDER,
  pillarColor,
  pillarLabelKey,
  pillarStatusLabelKey,
  pillarTone,
} from "../pillarPresentation";
import type {
  EntityAccessLogDetail,
  EntityAccessLogPage,
  EntityMonitoringResponse,
  FleetMonitoringResponse,
  McpMonitoringResponse,
  PillarReading,
} from "../types";

const replaceMock = vi.fn();
function visit(query = "") {
  window.history.replaceState(null, "", "/console/monitoring/entities" + query);
}

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: replaceMock, push: vi.fn() }),
  usePathname: () => "/console/monitoring/entities",
  useSearchParams: () => new URLSearchParams(window.location.search),
}));

vi.mock("@refinedev/core", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@refinedev/core")>();
  return {
    ...actual,
    usePermissions: () => ({ data: useSessionStore.getState().user?.permissions }),
    useTranslate: () => (key: string) => key,
    useBreadcrumb: () => ({ breadcrumbs: [] }),
  };
});

vi.mock("@/features/platform/branding/BrandingProvider", () => ({
  useBranding: () => ({ brandName: "Refraq" }),
}));

function wrapper({ children }: { children: ReactNode }) {
  const [qc] = useState(() => new QueryClient({
    defaultOptions: { queries: { retry: false, placeholderData: keepPreviousData } },
  }));
  return (
    <QueryClientProvider client={qc}>
      <MantineProvider>{children}</MantineProvider>
    </QueryClientProvider>
  );
}

function makeUser(permissions: string[]): CurrentUser {
  return {
    id: "u1",
    account: "tester",
    display_name: "Tester",
    role_id: null,
    role_key: "operator",
    role_name: "Operator",
    locale: "en-US",
    email: null,
    identity_source: "local",
    permissions,
    display_timezone: null,
  };
}

function mkReading(
  pillar: PillarReading["pillar"],
  status: PillarReading["status"],
  reason_code: string | null = null,
): PillarReading {
  return {
    pillar,
    status,
    sli_value: null,
    sli_unit: null,
    reason_code,
    detail: {},
    evidence: null,
  };
}

const sampleFleet: FleetMonitoringResponse = {
  window: "1h",
  visible_total: 1,
  healthy_count: 0,
  attention_count: 0,
  unhealthy_count: 1,
  unknown_count: 0,
  serving_count: 1,
  not_serving_count: 0,
  publish_failed_count: 0,
  views_pending_count: 0,
  entity_mcp_status: "ready",
  entity_mcp_inconsistent: true,
  entity_mcp_probe_target: null,
  entity_db_ready: true,
  entity_index_ready: true,
  entity_index_written: 1,
  entity_index_failed: 0,
  entity_index_rebuild_owed: false,
  access_pending_rejects: 0,
  api_read_count: 25,
  api_write_count: 0,
  mcp_call_count: 0,
  channel_io_count: 0,
  limit: 25,
  offset: 0,
  slo_attainment: 0.9,
  p95_duration_ms: 120,
  error_count: 3,
  service_errors: 2,
  caller_rejects: 1,
  pillar_summary: [
    { pillar: "service", healthy_count: 0, attention_count: 0, unhealthy_count: 1, unknown_count: 0 },
    { pillar: "freshness", healthy_count: 0, attention_count: 0, unhealthy_count: 0, unknown_count: 1 },
    { pillar: "volume", healthy_count: 1, attention_count: 0, unhealthy_count: 0, unknown_count: 0 },
    { pillar: "structure", healthy_count: 1, attention_count: 0, unhealthy_count: 0, unknown_count: 0 },
    { pillar: "quality", healthy_count: 1, attention_count: 0, unhealthy_count: 0, unknown_count: 0 },
    { pillar: "lineage", healthy_count: 0, attention_count: 0, unhealthy_count: 0, unknown_count: 1 },
  ],
  items: [
    {
      entity_id: "ent_1",
      name: "Orders",
      table_name: "orders",
      domain_id: null,
      overall_status: "unhealthy",
      request_count: 25,
      error_count: 3,
      service_errors: 2,
      caller_rejects: 1,
      p95_duration_ms: 120,
      pillars: {
        service: mkReading("service", "unhealthy", "HIGH_ERROR_RATE"),
        freshness: mkReading("freshness", "unknown", "NEVER_WRITTEN"),
        volume: mkReading("volume", "healthy"),
        structure: mkReading("structure", "healthy"),
        quality: mkReading("quality", "healthy"),
        lineage: mkReading("lineage", "unknown", "NO_LINEAGE"),
      },
    },
  ],
  total: 1,
  consumers: [],
};

const sampleDetail: EntityMonitoringResponse = {
  window: "1h",
  entity_id: "ent_1",
  name: "Orders",
  table_name: "orders",
  domain_id: null,
  overall_status: "unhealthy",
  request_count: 25,
  error_count: 3,
  service_errors: 2,
  caller_rejects: 1,
  p95_duration_ms: 120,
  pillars: sampleFleet.items[0].pillars,
  by_surface: [
    { surface: "data_api", calls: 25, errors: 3, service_errors: 2, caller_rejects: 1 },
  ],
  series: [{ ts: "2026-12-03T09:00:00Z", calls: 25, errors: 3 }],
  top_codes: [],
  volume_history: [],
  lineage: [],
  consumers: [],
};

const sampleMcp: McpMonitoringResponse = {
  window: "1h",
  status: "attention",
  reasons: ["PROBE_INCONSISTENT"],
  probe_status: "ready",
  probe_target: "http://127.0.0.1:8002/readyz",
  prom_up: false,
  inconsistent: true,
  loop_lag_seconds: 0.01,
  tools_list_ttl_ms: 5000,
  total_calls: 10,
  error_calls: 1,
  service_errors: 1,
  caller_rejects: 0,
  p95_ms: 45,
  tools: [],
  rejections: [],
  clients: [],
  sql_run_count: 5,
  sql_digests: [],
  entities: [],
};

const sampleLogPage: EntityAccessLogPage = {
  total: 1,
  limit: 50,
  offset: 0,
  items: [
    {
      id: "log_1",
      created_at: "2026-12-03T09:30:00Z",
      entity_id: "ent_1",
      entity_name: "Orders",
      table_name: "orders",
      verb: "sql",
      outcome_code: "ok",
      duration_ms: 14,
      row_count: 5,
      user_id: "u1",
      user_label: "Tester",
      pat_id: null,
      request_id: "req_1",
      view_name: "v_orders",
    },
  ],
};

const sampleLogDetail: EntityAccessLogDetail = {
  ...sampleLogPage.items[0],
  effective_grant_ids: ["g1"],
  narrowing: null,
  policy_revision: 1,
  preview_subject_user_id: null,
  sql_sha256: "abc",
  statement_summary: "select 1",
};

describe("entity-monitoring", () => {
  beforeEach(() => {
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
    replaceMock.mockReset();
    visit();
    vi.restoreAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it("maps pillar status to single-source colors, tones, and labels", () => {
    expect(PILLAR_ORDER).toHaveLength(6);
    expect(pillarColor("healthy")).toBe("green");
    expect(pillarColor("attention")).toBe("yellow");
    expect(pillarColor("unhealthy")).toBe("red");
    expect(pillarTone("unhealthy")).toBe("danger");
    expect(pillarLabelKey("service")).toBe("entityMonitoring.pillar.service");
    expect(pillarStatusLabelKey("attention")).toBe("entityMonitoring.status.attention");
  });

  it("renders overview, updates pillar filter, and hides logs tab without entity:access_log_read", async () => {
    useSessionStore.setState({ user: makeUser(["entity:read"]) });
    const fetchSpy = vi.spyOn(api, "fetchFleetMonitoring").mockResolvedValue(sampleFleet);
    vi.spyOn(api, "fetchMcpMonitoring").mockResolvedValue(sampleMcp);

    render(<EntityMonitoringPage />, { wrapper });

    await waitFor(() => {
      expect(screen.getByText("Orders")).toBeTruthy();
    });
    expect(screen.queryByText("entityMonitoring.tab.logs")).toBeNull();
    expect(screen.getByRole("link", { name: "Orders" }).getAttribute("href"))
      .toBe("/console/monitoring/entities/ent_1");
    expect(screen.getByText("entityMonitoring.tab.mcp")).toBeTruthy();

    fireEvent.click(screen.getAllByText("entityMonitoring.pillar.freshness")[0]);
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        expect.objectContaining({ pillar: "freshness" }),
        expect.any(AbortSignal),
      );
    });
    expect(await screen.findByText("Orders")).toBeTruthy();
  });

  it("shows service errors apart from caller rejects on the detail page", async () => {
    useSessionStore.setState({ user: makeUser(["entity:read"]) });
    vi.spyOn(api, "fetchEntityMonitoring").mockResolvedValue({
      ...sampleDetail,
      request_count: 10,
      error_count: 6,
      service_errors: 5,
      caller_rejects: 1,
      pillars: {
        ...sampleDetail.pillars,
        service: {
          ...sampleDetail.pillars.service,
          status: "attention",
          sli_value: 0.5,
          sli_unit: "ratio",
          reason_code: "ERRORS_OBSERVED",
          detail: {
            calls: 10,
            errors: 5,
            service_errors: 5,
            caller_rejects: 1,
          },
        },
      },
      by_surface: [
        {
          surface: "data_api",
          calls: 10,
          errors: 6,
          service_errors: 5,
          caller_rejects: 1,
        },
      ],
      top_codes: [
        { code: "ENTITY_ACCESS_PENDING", count: 5, classification: "service" },
        { code: "ENTITY_ROW_CONFLICT", count: 1, classification: "caller" },
      ],
    });

    render(<EntityMonitoringDetailPage entityId="ent_1" />, { wrapper });

    await screen.findByText("Orders");
    expect(screen.getAllByText("entityMonitoring.col.serviceErrors").length).toBeGreaterThan(0);
    expect(screen.getAllByText("entityMonitoring.col.callerRejects").length).toBeGreaterThan(0);
    expect(screen.getByText(/5 \/ 10/)).toBeTruthy();

    fireEvent.click(screen.getByRole("tab", { name: "entityMonitoring.pillar.service" }));
    expect(
      screen.getByText("ENTITY_ACCESS_PENDING (5) · entityMonitoring.classification.service"),
    ).toBeTruthy();
    expect(
      screen.getByText("ENTITY_ROW_CONFLICT (1) · entityMonitoring.classification.caller"),
    ).toBeTruthy();
    expect(screen.getByText("data_api")).toBeTruthy();
  });

  it("renders detail page and hides access logs tab without entity:access_log_read", async () => {
    useSessionStore.setState({ user: makeUser(["entity:access_manage"]) });
    visit("?tab=logs&window=7d");
    const logs = vi.spyOn(api, "listEntityAccessLogs").mockResolvedValue(sampleLogPage);
    vi.spyOn(api, "fetchEntityMonitoring").mockResolvedValue(sampleDetail);

    render(<EntityMonitoringDetailPage entityId="ent_1" />, { wrapper });

    await waitFor(() => {
      expect(screen.getByText("Orders")).toBeTruthy();
    });
    expect(screen.queryByText("entityMonitoring.tab.logs")).toBeNull();
    expect(logs).not.toHaveBeenCalled();
  });

  it("links back to the object and preserves the access log filter", async () => {
    visit("?window=24h");
    useSessionStore.setState({ user: makeUser(["entity:access_log_read"]) });
    vi.spyOn(api, "fetchEntityMonitoring").mockResolvedValue({
      ...sampleDetail,
      pillars: {
        ...sampleDetail.pillars,
        service: {
          ...sampleDetail.pillars.service,
          evidence: { kind: "access_logs", entity_id: "ent_1", outcome: "error" },
        },
      },
    });
    render(<EntityMonitoringDetailPage entityId="ent_1" />, { wrapper });
    const logs = await screen.findByRole("link", { name: "entityMonitoring.evidence.accessLogs" });
    expect(logs.getAttribute("href")).toBe(
      "/console/monitoring/entities?tab=logs&entity_id=ent_1&outcome=error&window=24h",
    );
    const record = screen.getByRole("link", { name: "entityMonitoring.detail.openEntity" });
    expect(record.getAttribute("href")).toBe("/console/entities/ent_1");
  });

  it("opens access log detail drawer when clicking a log row", async () => {
    useSessionStore.setState({ user: makeUser(["entity:access_log_read", "host:read"]) });
    vi.spyOn(api, "listEntityAccessLogs").mockResolvedValue(sampleLogPage);
    vi.spyOn(api, "getEntityAccessLogDetail").mockResolvedValue(sampleLogDetail);

    visit("?tab=logs&window=24h");
    render(<EntityMonitoringPage />, { wrapper });

    await waitFor(() => {
      expect(screen.getByText("Orders")).toBeTruthy();
    });
    fireEvent.click(screen.getByText("Orders"));
    await waitFor(() => {
      expect(screen.getByText("select 1")).toBeTruthy();
    });
    expect(screen.getByRole("link", { name: "Orders" }).getAttribute("href"))
      .toBe("/console/monitoring/entities/ent_1?window=24h");
  });

  function changeWindow(value: string) {
    fireEvent.change(screen.getByLabelText("entityMonitoring.window.label"), { target: { value } });
  }

  it("cancels the previous window, resets paging and ignores a late result", async () => {
    useSessionStore.getState().setUser(makeUser(["entity:read"]));
    visit("?window=invalid&pillar=service&status=unhealthy&page=3");
    let finish!: (response: FleetMonitoringResponse) => void;
    const fleet = vi.spyOn(api, "fetchFleetMonitoring")
      .mockResolvedValueOnce(sampleFleet)
      .mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }))
      .mockResolvedValue({ ...sampleFleet, window: "24h" });
    render(<EntityMonitoringPage />, { wrapper });
    await screen.findByText("Orders");
    expect(fleet.mock.calls[0][0]).toMatchObject({ window: "1h", offset: 50 });
    changeWindow("7d");
    expect(screen.queryByText("Orders")).toBeNull();
    expect(screen.getByLabelText("common.loading")).toBeTruthy();
    changeWindow("24h");
    expect(fleet.mock.calls[1][1]?.aborted).toBe(true);
    expect(fleet.mock.calls[2][0]).toMatchObject({
      window: "24h", offset: 0, pillar: "service", status: "unhealthy",
    });
    const orders = await screen.findByRole("link", { name: "Orders" });
    expect(orders.getAttribute("href")).toBe("/console/monitoring/entities/ent_1?window=24h");
    await act(async () => finish({ ...sampleFleet, window: "7d", items: [] }));
    expect(screen.getByText("Orders")).toBeTruthy();
    expect(window.location.search).toBe("?window=24h&pillar=service&status=unhealthy");
  });

  it("keeps only same-window data through a failed refresh and retries an initial failure", async () => {
    useSessionStore.getState().setUser(makeUser(["entity:read"]));
    vi.spyOn(api, "fetchEntityMonitoring")
      .mockResolvedValueOnce(sampleDetail)
      .mockRejectedValueOnce(new Error("unavailable"))
      .mockResolvedValueOnce({ ...sampleDetail, window: "7d", name: "Updated" })
      .mockRejectedValueOnce(new Error("unavailable"));
    render(<EntityMonitoringDetailPage entityId="ent_1" />, { wrapper });
    await screen.findByText("Orders");
    fireEvent.click(screen.getByRole("tab", { name: "entityMonitoring.pillar.service" }));
    changeWindow("7d");
    await screen.findByText("common.error.loadFailed");
    expect(screen.queryByText("Orders")).toBeNull();
    fireEvent.click(screen.getByText("common.retry"));
    await screen.findByText("Updated");
    expect(screen.getByText("data_api")).toBeTruthy();
    fireEvent.click(screen.getByText("common.refresh"));
    await screen.findByText("entityMonitoring.refreshFailed");
    expect(screen.getByText("Updated")).toBeTruthy();
  });

  it("refreshes filtered logs only, then cancels the drawer when access is revoked", async () => {
    useSessionStore.getState().setUser(makeUser(["entity:access_log_read", "entity:read"]));
    visit("?window=7d&tab=logs&outcome=error&verb=sql&request_id=req_1&page=2");
    const logs = vi.spyOn(api, "listEntityAccessLogs").mockResolvedValue(sampleLogPage);
    const detail = vi.spyOn(api, "fetchEntityMonitoring").mockResolvedValue(sampleDetail);
    const drawer = vi.spyOn(api, "getEntityAccessLogDetail")
      .mockImplementation(() => new Promise(() => {}));
    render(<EntityMonitoringDetailPage entityId="ent_1" />, { wrapper });
    await screen.findByText("14 ms");
    fireEvent.click(screen.getByText("common.refresh"));
    expect(logs).toHaveBeenCalledTimes(2);
    expect(logs.mock.calls[1][0]).toMatchObject({
      entity_id: "ent_1", window: "7d", outcome: "error", verb: "sql", request_id: "req_1", offset: 25,
    });
    expect(detail).not.toHaveBeenCalled();
    changeWindow("24h");
    fireEvent.click(await screen.findByText("14 ms"));
    expect(logs.mock.calls[2][0]).toMatchObject({ window: "24h", outcome: "error", offset: 0 });
    expect(drawer).toHaveBeenCalledWith("log_1", expect.any(AbortSignal));
    act(() => useSessionStore.getState().setUser(makeUser(["entity:read"])));
    expect(drawer.mock.calls[0][1]?.aborted).toBe(true);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(logs).toHaveBeenCalledTimes(3);
    await screen.findByText("Orders");
  });

  it("uses the MCP window for ranking links and skips inactive reads", async () => {
    useSessionStore.getState().setUser(makeUser(["entity:read"]));
    visit("?tab=mcp&window=7d");
    const logs = vi.spyOn(api, "listEntityAccessLogs").mockResolvedValue(sampleLogPage);
    const fleet = vi.spyOn(api, "fetchFleetMonitoring").mockResolvedValue(sampleFleet);
    const mcp = vi.spyOn(api, "fetchMcpMonitoring").mockResolvedValue({
      ...sampleMcp, window: "7d",
      entities: [{ entity_id: "ent_1", table_name: "orders", name: "Orders", calls: 12, errors: 0 }],
    });
    render(<EntityMonitoringPage />, { wrapper });
    expect((await screen.findByRole("link", { name: "Orders" })).getAttribute("href"))
      .toBe("/console/monitoring/entities/ent_1?window=7d");
    fireEvent.click(screen.getByText("common.refresh"));
    expect(mcp).toHaveBeenCalledTimes(2);
    expect(mcp).toHaveBeenLastCalledWith("7d", expect.any(AbortSignal));
    expect(logs).not.toHaveBeenCalled();
    expect(fleet).not.toHaveBeenCalled();
  });

  it.each(["1h", "24h"] as const)("carries the %s health card window to the list and detail", async (windowKey) => {
    useSessionStore.getState().setUser(makeUser(["entity:read"]));
    vi.spyOn(api, "fetchFleetMonitoring").mockResolvedValue(sampleFleet);

    render(
      <EntityServingHealthWindow
        item={{ id: "w1", kind: "entity_serving_health", x: 0, y: 0, w: 4, h: 4, config: { window: windowKey } }}
        chrome={{ title: "Entity Serving Health", editMode: false, dragging: false, dragHandleProps: {}, configurable: true }}
      />,
      { wrapper },
    );

    await waitFor(() => {
      expect(screen.getByText("Orders")).toBeTruthy();
    });
    expect(screen.getByText("dashboard.signals.badge.degraded")).toBeTruthy();
    const suffix = windowKey === "1h" ? "" : "?window=24h";
    expect(screen.getByRole("link", { name: "Orders" }).getAttribute("href"))
      .toBe("/console/monitoring/entities/ent_1" + suffix);
    expect(screen.getAllByRole("link").some((link) =>
      link.getAttribute("href") === "/console/monitoring/entities" + suffix,
    )).toBe(true);
  });
});
