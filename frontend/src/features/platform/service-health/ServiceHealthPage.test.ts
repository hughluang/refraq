/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { OpsServiceHealthWindow } from "@/features/dashboard/widgets/OpsServiceHealthWindow";
import { ServiceHealthPage } from "@/features/platform/service-health/ServiceHealthPage";
import en from "@/locales/en-US/common.json";

const fetchMock = vi.hoisted(() => vi.fn());

const translate = (key: string) => (en as Record<string, string>)[key] ?? key;

vi.mock("@refinedev/core", () => ({
  matchResourceFromRoute: () => ({ found: false }),
  useTranslate: () => translate,
  useGetLocale: () => () => "en-US",
  useCan: () => ({ data: { can: true } }),
  usePermissions: () => ({ data: ["host:read"] }),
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
  usePathname: () => "/console/services",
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

const sampleHealth = {
  window: "1h",
  prometheus_available: true,
  processes: [
    {
      process: "api",
      up: true,
      loop_lag_seconds: 0.01,
      request_rate_rps: 2.5,
      error_rate: 0.0,
      p95_seconds: 0.12,
      event_count: 0,
    },
    {
      process: "mcp",
      up: true,
      loop_lag_seconds: 0.01,
      request_rate_rps: 0.4,
      error_rate: 0.0,
      p95_seconds: 0.25,
      event_count: 0,
    },
    {
      process: "entity_mcp",
      up: false,
      loop_lag_seconds: 6.0,
      request_rate_rps: 0.2,
      error_rate: 0.12,
      p95_seconds: 12.0,
      event_count: 3,
    },
  ],
  trends: [
    {
      process: "api",
      request_rate: [{ ts: "2026-12-03T00:00:00Z", v: 2.5 }],
      error_rate: [{ ts: "2026-12-03T00:00:00Z", v: 0.0 }],
      p95_seconds: [{ ts: "2026-12-03T00:00:00Z", v: 0.12 }],
    },
    {
      process: "mcp",
      request_rate: [{ ts: "2026-12-03T00:00:00Z", v: 0.4 }],
      error_rate: [{ ts: "2026-12-03T00:00:00Z", v: 0.0 }],
      p95_seconds: [{ ts: "2026-12-03T00:00:00Z", v: 0.25 }],
    },
    {
      process: "entity_mcp",
      request_rate: [{ ts: "2026-12-03T00:00:00Z", v: 0.2 }],
      error_rate: [{ ts: "2026-12-03T00:00:00Z", v: 0.12 }],
      p95_seconds: [{ ts: "2026-12-03T00:00:00Z", v: 12.0 }],
    },
  ],
  top_codes: [{ code: "PLATFORM_TIMEOUT", count: 3 }],
  top_targets: [],
};

const sampleEvents = {
  items: [
    {
      id: "sve_1",
      created_at: "2026-12-03T00:28:26Z",
      request_id: "req_abc",
      process: "entity_mcp",
      surface: "entity_mcp",
      route_or_tool: "describe_entity",
      method: null,
      status_code: 200,
      user_id: "usr_1",
      actor_token_id: "oat_1",
      code: "PLATFORM_TIMEOUT",
      message: "timed out",
      duration_ms: 25000,
    },
  ],
  total: 1,
  limit: 25,
  offset: 0,
};

function wrap(node: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return createElement(
    QueryClientProvider,
    { client: qc },
    createElement(MantineProvider, null, node),
  );
}

beforeEach(() => {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: () => ({
      matches: false,
      addEventListener() {},
      removeEventListener() {},
    }),
  });
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("renders OpsServiceHealthWindow with DOWN state for unreachable process", async () => {
  fetchMock.mockResolvedValueOnce(
    new Response(JSON.stringify(sampleHealth), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    }),
  );
  await act(async () => {
    render(
      wrap(
        createElement(OpsServiceHealthWindow, {
          item: { id: "w1", kind: "ops_service_health", x: 0, y: 0, w: 6, h: 4, config: { window: "1h" } },
          chrome: { title: "Services", editMode: false, dragging: false, configurable: true },
        }),
      ),
    );
  });
  expect(await screen.findByText("DOWN")).toBeTruthy();
  expect(screen.getByText("Entity MCP")).toBeTruthy();
});

it("renders ServiceHealthPage and opens detail drawer on row click", async () => {
  fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    if (url.includes("/console/service-health")) {
      return new Response(JSON.stringify(sampleHealth), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    if (url.includes("/console/service-events/req_abc")) {
      return new Response(
        JSON.stringify({
          request_id: "req_abc",
          events: sampleEvents.items,
          entity_access_logs: [
            {
              id: "alog_1",
              created_at: "2026-12-03T00:28:26Z",
              entity_id: "ent_1",
              verb: "schema",
              outcome_code: "ok",
              duration_ms: 25000,
              row_count: null,
              pat_id: "oat_1",
              view_name: "v_1",
            },
          ],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    return new Response(JSON.stringify(sampleEvents), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  });

  await act(async () => {
    render(wrap(createElement(ServiceHealthPage)));
  });

  expect(screen.getByRole("button", { name: "Refresh" })).toBeTruthy();

  const row = await screen.findByText("describe_entity");
  await act(async () => {
    fireEvent.click(row);
  });
  expect(await screen.findByText("Correlated Entity access logs")).toBeTruthy();
});
