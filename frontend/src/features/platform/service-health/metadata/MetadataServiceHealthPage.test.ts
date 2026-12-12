/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { MetadataMcpHealthWindow } from "@/features/dashboard/widgets/MetadataMcpHealthWindow";
import { MetadataServiceHealthPage } from "@/features/platform/service-health/metadata/MetadataServiceHealthPage";
import type { MetadataServiceHealth } from "@/features/platform/service-health/metadata/types";
import en from "@/locales/en-US/common.json";

const fetchMock = vi.hoisted(() => vi.fn());

const translate = (key: string) => (en as Record<string, string>)[key] ?? key;

vi.mock("@refinedev/core", () => ({
  matchResourceFromRoute: () => ({ found: false }),
  useTranslate: () => translate,
  useGetLocale: () => () => "en-US",
  useCan: () => ({ data: { can: true } }),
  usePermissions: () => ({ data: ["host:read", "metadata:read"] }),
  useBreadcrumb: () => ({ breadcrumbs: [] }),
}));
vi.mock("@/providers/time-zones", () => ({ useTimeZones: () => ({ items: [] }) }));
vi.mock("@/providers/session-store", () => ({
  useSessionStore: (select: (state: unknown) => unknown) =>
    select({ user: { locale: "en-US", display_timezone: "UTC" } }),
}));
vi.mock("@/features/platform/branding/BrandingProvider", () => ({
  useBranding: () => ({ brandName: "Refraq" }),
}));
vi.mock("next/navigation", () => ({
  usePathname: () => "/console/services/metadata",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children?: ReactNode }) =>
    createElement("a", { href }, children),
  useLinkStatus: () => ({ pending: false }),
}));
vi.mock("@/components/feedback/presentProblemNotification", () => ({
  presentProblemNotification: vi.fn(),
}));

function makeHealth(overrides: Partial<MetadataServiceHealth> = {}): MetadataServiceHealth {
  return {
    window: "1h",
    status: "healthy",
    reasons: [],
    total_calls: 120,
    service_errors: 0,
    caller_rejects: 3,
    service_error_rate: 0,
    caller_reject_rate: 0.025,
    p95_ms: 140,
    slo: {
      availability_target: 0.995,
      latency_target_ms: 2000,
      attainment: 1,
      error_budget_remaining: 1,
      budget_exhausted: false,
      latency_compliant: true,
    },
    series: [
      { ts: "2026-12-03T09:00:00Z", calls: 50, service_errors: 0, caller_rejects: 1 },
      { ts: "2026-12-03T10:00:00Z", calls: 70, service_errors: 0, caller_rejects: 2 },
    ],
    capabilities: [
      {
        capability: "search",
        calls: 80,
        service_errors: 0,
        caller_rejects: 1,
        service_error_rate: 0,
        caller_reject_rate: 0.0125,
        p95_ms: 140,
        targets: [
          {
            surface: "metadata_mcp",
            target: "search_objects",
            calls: 80,
            service_errors: 0,
            caller_rejects: 1,
            service_error_rate: 0,
            caller_reject_rate: 0.0125,
            p95_ms: 140,
            top_codes: [{ code: "CATALOG_SEARCH_QUERY_REQUIRED", count: 1, classification: "caller" }],
          },
        ],
      },
      {
        capability: "catalog_read",
        calls: 40,
        service_errors: 0,
        caller_rejects: 2,
        service_error_rate: 0,
        caller_reject_rate: 0.05,
        p95_ms: 90,
        targets: [],
      },
    ],
    top_codes: [{ code: "CATALOG_SEARCH_QUERY_REQUIRED", count: 1, classification: "caller" }],
    clients: [
      {
        actor_key: "pat:pat_1:usr_1",
        user_id: "usr_1",
        user_label: "Alice",
        pat_id: "pat_1",
        credential_kind: "pat",
        calls: 120,
        errors: 3,
        service_errors: 0,
        caller_rejects: 3,
        anonymized: false,
      },
    ],
    dependencies: {
      mcp_probe_status: "ready",
      mcp_probe_target: "127.0.0.1:8001",
      mcp_prom_up: true,
      mcp_inconsistent: false,
      mcp_loop_lag_seconds: 0.01,
      prom_available: true,
      index: {
        search_mode: "vector",
        index_ready: true,
        objects_written: 100,
        objects_failed: 0,
        columns_written: 800,
        columns_failed: 0,
        rebuild_owed: false,
        failure_summary: null,
      },
      embedding_service: {
        vector_searches: 70,
        lexical_searches: 10,
        vector_ratio: 0.875,
        neighbor_embed_p95_ms: 35,
        vector_errors: [],
      },
      admission: {
        slots_occupied: 2,
        slots_limit: 16,
        rejects: [],
      },
    },
    ...overrides,
  };
}

function shell(children: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return createElement(
    QueryClientProvider,
    { client: qc },
    createElement(MantineProvider, null, children),
  );
}

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: vi.fn().mockImplementation((q: string) => ({
      matches: false,
      media: q,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

it("renders MetadataMcpHealthWindow across healthy, attention, and unhealthy states", async () => {
  const chrome = {
    title: "Metadata service",
    editMode: false,
    dragging: false,
    configurable: true,
    dragHandleProps: undefined,
  };
  const item = { id: "w1", kind: "metadata_mcp_health", x: 0, y: 0, w: 6, h: 4, config: { window: "1h" } };

  fetchMock.mockResolvedValueOnce(
    new Response(JSON.stringify(makeHealth()), { status: 200, headers: { "Content-Type": "application/json" } }),
  );
  const { rerender } = render(shell(createElement(MetadataMcpHealthWindow, { item, chrome })));
  expect(await screen.findByText("120")).toBeTruthy();
  expect(screen.getByText("140ms")).toBeTruthy();
  expect(screen.getByText("100%")).toBeTruthy();

  fetchMock.mockResolvedValueOnce(
    new Response(
      JSON.stringify(makeHealth({ status: "attention", reasons: ["METADATA_SEARCH_LEXICAL_FALLBACK"] })),
      { status: 200, headers: { "Content-Type": "application/json" } },
    ),
  );
  rerender(
    shell(
      createElement(MetadataMcpHealthWindow, {
        item: { ...item, config: { window: "24h" } },
        chrome,
      }),
    ),
  );
  expect(await screen.findByText("Lexical fallback")).toBeTruthy();

  fetchMock.mockResolvedValueOnce(
    new Response(
      JSON.stringify(makeHealth({ status: "unhealthy", reasons: ["METADATA_MCP_UNREACHABLE"] })),
      { status: 200, headers: { "Content-Type": "application/json" } },
    ),
  );
  rerender(
    shell(
      createElement(MetadataMcpHealthWindow, {
        item: { ...item, config: { window: "1h" } },
        chrome,
      }),
    ),
  );
  expect(await screen.findByText("MCP unreachable")).toBeTruthy();
});

it("renders MetadataServiceHealthPage with expandable capabilities, dependencies, callers, and events", async () => {
  fetchMock.mockImplementation((input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/metadata/service-health")) {
      return Promise.resolve(
        new Response(JSON.stringify(makeHealth()), { status: 200, headers: { "Content-Type": "application/json" } }),
      );
    }
    return Promise.resolve(
      new Response(
        JSON.stringify({
          total: 1,
          limit: 10,
          offset: 0,
          items: [
            {
              id: "ev_1",
              created_at: "2026-12-03T10:00:00Z",
              request_id: "req_1",
              process: "mcp",
              surface: "metadata_mcp",
              route_or_tool: "run_sql",
              method: null,
              status_code: 200,
              user_id: "usr_1",
              actor_token_id: "pat_1",
              code: "PLATFORM_TIMEOUT",
              message: "timed out",
              duration_ms: 12000,
            },
          ],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );
  });

  render(shell(createElement(MetadataServiceHealthPage)));
  expect(await screen.findByText("Alice")).toBeTruthy();
  expect(screen.getByText("7d SLO attainment")).toBeTruthy();
  expect(screen.getByText("SLO budget left")).toBeTruthy();
  expect(screen.getByText("100/100")).toBeTruthy();
  expect(screen.getByText("run_sql")).toBeTruthy();

  const searchCap = screen.getByText(/Catalog search/);
  await act(async () => {
    fireEvent.click(searchCap);
  });
  expect(await screen.findByText("search_objects")).toBeTruthy();
});
