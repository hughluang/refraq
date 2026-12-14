/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { GRID_MAX_ROWS } from "@/features/dashboard/grid/gridMath";
import { BizEntityDataWindow } from "./widgets/BizEntityDataWindow";
import { clearRecents, rememberRecent } from "@/lib/recents";
import {
  resetSessionStoreForTests,
  useSessionStore,
  type CurrentUser,
} from "@/providers/session-store";

const copy: Record<string, string> = {
  "dashboard.description": "Management console home",
  "dashboard.edit.refresh": "Refresh",
  "dashboard.edit.customize": "Customize",
  "dashboard.edit.add": "Add window",
  "dashboard.edit.reset": "Reset layout",
  "dashboard.edit.cancel": "Cancel",
  "dashboard.edit.save": "Save layout",
  "dashboard.edit.empty": "Nothing on the home canvas",
  "dashboard.signals.none": "Nothing needs attention",
  "dashboard.widgets.attention_signals.title": "Needs attention",
  "dashboard.widgets.recent_records.title": "Recent records",
  "status.unloaded": "Not loaded",
  "dashboard.edit.retry": "Retry",
  "users.title": "Users",
  "layout.breadcrumb": "Breadcrumb",
};

vi.mock("@refinedev/core", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@refinedev/core")>();
  return {
    ...actual,
    useTranslate: () => (key: string, options?: { count?: number }) => {
      if (key === "dashboard.edit.added") return `Added ${options?.count ?? 0}`;
      return copy[key] ?? key;
    },
    useBreadcrumb: () => ({ breadcrumbs: [] }),
  };
});

vi.mock("@/features/platform/branding/BrandingProvider", () => ({
  useBranding: () => ({ brandName: "Refraq" }),
}));

vi.mock("next/link", () => ({
  useLinkStatus: () => ({ pending: false }),
  default: ({
    href,
    children,
    onNavigate: _onNavigate,
    ...props
  }: {
    href: string;
    children: ReactNode;
    onNavigate?: () => void;
  }) => createElement("a", { href, ...props }, children),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/console",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

const fetchDashboardLayout = vi.fn();
const fetchDashboardSignals = vi.fn();

vi.mock("@/features/dashboard/api", () => ({
  fetchDashboardLayout: (...args: unknown[]) => fetchDashboardLayout(...args),
  fetchDashboardSignals: (...args: unknown[]) => fetchDashboardSignals(...args),
  saveDashboardLayout: vi.fn(),
  resetDashboardLayout: vi.fn(),
}));

const USER: CurrentUser = {
  id: "user_1",
  account: "ada",
  display_name: "Ada",
  email: null,
  locale: "en-US",
  display_timezone: null,
  role_id: null,
  role_key: null,
  role_name: null,
  permissions: ["dashboard:read"],
  identity_source: "local",
};

const LAYOUT = {
  is_customized: false,
  schema_version: 1,
  updated_at: null,
  items: [
    { id: "signals", kind: "attention_signals", x: 0, y: 0, w: 6, h: 3, config: {} },
    { id: "recents", kind: "recent_records", x: 6, y: 0, w: 6, h: 3, config: {} },
  ],
  catalog: [
    {
      kind: "attention_signals",
      category: "signals",
      title_key: "dashboard.widgets.attention_signals.title",
      description_key: "dashboard.widgets.attention_signals.desc",
      allow_multiple: false,
      default_w: 6,
      default_h: 3,
      min_w: 4,
      min_h: 2,
      max_w: 12,
      max_h: 6,
    },
    {
      kind: "recent_records",
      category: "signals",
      title_key: "dashboard.widgets.recent_records.title",
      description_key: "dashboard.widgets.recent_records.desc",
      allow_multiple: false,
      default_w: 6,
      default_h: 3,
      min_w: 3,
      min_h: 2,
      max_w: 12,
      max_h: 5,
    },
  ],
};

function stubDomApis() {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: (query: string) => ({
      matches: false,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }),
  });
  class ResizeObserverStub {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  globalThis.ResizeObserver = ResizeObserverStub;
}

function shell(node: ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return createElement(
    QueryClientProvider,
    { client },
    createElement(MantineProvider, { env: "test" }, node),
  );
}

function entityWindow(config: Record<string, unknown>, title = "Orders preview") {
  return (
    <BizEntityDataWindow
      item={{
        ...LAYOUT.items[0], id: title, kind: "biz_entity_data",
        config: { entity_id: "ent_1", limit: 1, ...config },
      }}
      chrome={{ title, editMode: false, dragging: false, configurable: false, dragHandleProps: {} }}
    />
  );
}

async function renderHome() {
  const { useModuleIdentityStore } = await import("@/features/console/module-identity");
  useModuleIdentityStore.setState({
    status: "ready",
    modules: [
      {
        id: "users",
        label_key: "users.title",
        icon: "users",
        routes: {
          list: "/console/users",
          create: "/console/users/new",
          show: "/console/users/:id",
        },
        actions: {
          list: "users:read",
          create: "users:write",
          edit: null,
          delete: null,
          show: "users:read",
          sample: null,
        },
      },
    ],
  });
  const { default: ConsoleHomePage } = await import("@/app/console/(workbench)/page");
  render(shell(createElement(ConsoleHomePage)));
}

describe("console dashboard home", () => {
  beforeEach(() => {
    stubDomApis();
    window.localStorage.clear();
    resetSessionStoreForTests();
    useSessionStore.setState({ user: USER, permissionsReady: true });
    clearRecents(USER.id);
    fetchDashboardLayout.mockReset();
    fetchDashboardSignals.mockReset();
    fetchDashboardLayout.mockResolvedValue(LAYOUT);
    fetchDashboardSignals.mockRejectedValue(new Error("signals unavailable"));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    clearRecents(USER.id);
    resetSessionStoreForTests();
    cleanup();
  });

  it.each([
    ["stat", "exact", "80", false],
    ["stat_and_table", "exact", "80", false],
    [undefined, "exact", "80", false],
    ["table", "none", "SKU-1", false],
    ["table", "none", "Nothing on the home canvas", true],
  ])("uses %s mode with %s counting to show %s", async (mode, count, expected, empty) => {
    const items = empty ? "[]" : '[{"sku":"SKU-1","meta":{"id":9223372036854775807}}]';
    const fetch = vi.fn(async (url: string, init: RequestInit) => {
      if (url === "/api/entities/ent_1") {
        return Response.json({ entity: { table_name: "orders", name: "Orders" } });
      }
      const { total_mode } = JSON.parse(String(init.body));
      const total = total_mode === "exact" ? 80 : null;
      return new Response(
        `{"items":${items},"total":${total},"has_more":${!empty},"limit":1,"offset":0}`,
      );
    });
    vi.stubGlobal("fetch", fetch);
    render(shell(entityWindow({ mode })));
    expect(await screen.findByText(expected)).toBeTruthy();
    expect(fetch.mock.calls[1][0]).toBe("/api/data/v1/entities/orders/query");
    expect(JSON.parse(String(fetch.mock.calls[1][1].body))).toEqual({ limit: 1, total_mode: count });
    if (mode !== "stat" && !empty) {
      expect(within(screen.getByRole("table")).getByText('{"id":9223372036854775807}')).toBeTruthy();
    } else {
      expect(screen.queryByRole("table")).toBeNull();
    }
  });

  it("keeps separate previews for different columns and sort orders on one entity", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
      if (url === "/api/entities/ent_1") {
        return Response.json({ entity: { table_name: "orders", name: "Orders" } });
      }
      const { fields, sort } = JSON.parse(String(init.body));
      const value = fields[0] === "sku" ? "SKU-1" : sort.direction === "asc" ? 12 : 90;
      return Response.json({
        items: [{ [fields[0]]: value }], total: null, has_more: true, limit: 1, offset: 0,
      });
    }));
    const config = {
      mode: "table", columns: ["price"], order_by: [{ field: "price", direction: "asc" }],
    };
    render(shell(
      <>
        {entityWindow(config, "Lowest price")}
        {entityWindow({ ...config, columns: ["sku"] }, "Cheapest SKU")}
        {entityWindow({ ...config, order_by: [{ field: "price", direction: "desc" }] }, "Highest price")}
      </>,
    ));
    for (const [name, value] of [["Lowest price", "12"], ["Cheapest SKU", "SKU-1"], ["Highest price", "90"]]) {
      const preview = within(screen.getByRole("region", { name }));
      expect(await preview.findByRole("cell", { name: value })).toBeTruthy();
    }
  });

  it("keeps a failed window isolated and shows recent records without module cards", async () => {
    rememberRecent(USER.id, {
      moduleId: "users",
      title: "Ada Lovelace",
      href: "/console/users/user_1",
    });
    await renderHome();

    expect(await screen.findByRole("heading", { name: "Refraq" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Modules" })).toBeNull();
    expect(screen.queryByText("home.modules")).toBeNull();
    expect(await screen.findByText("Not loaded")).toBeTruthy();
    const recent = await screen.findByRole("link", { name: /Ada Lovelace/ });
    expect(recent.getAttribute("href")).toBe("/console/users/user_1");
    expect(screen.getByRole("button", { name: "Customize" })).toBeTruthy();
  });

  it("switches between view and edit without a module shortcut wall", async () => {
    await renderHome();
    fireEvent.click(await screen.findByRole("button", { name: "Customize" }));
    expect(screen.getByRole("button", { name: "Add window" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Reset layout" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Save layout" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("button", { name: "Customize" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Save layout" })).toBeNull();
    expect(await screen.findByText("Nothing needs attention")).toBeTruthy();
  });

  it("disables adding a window when the canvas has no free slot", async () => {
    const multi = {
      kind: "biz_entity_data",
      category: "business",
      title_key: "dashboard.widgets.biz_entity_data.title",
      description_key: "dashboard.widgets.biz_entity_data.desc",
      allow_multiple: true,
      default_w: 6,
      default_h: 4,
      min_w: 3,
      min_h: 2,
      max_w: 12,
      max_h: 8,
    };

    fetchDashboardLayout.mockResolvedValue({
      ...LAYOUT,
      items: [
        {
          id: "full",
          kind: "attention_signals",
          x: 0,
          y: 0,
          w: 12,
          h: GRID_MAX_ROWS,
          config: {},
        },
      ],
      catalog: [multi],
    });
    await renderHome();
    fireEvent.click(await screen.findByRole("button", { name: "Customize" }));
    fireEvent.click(screen.getByRole("button", { name: "Add window" }));
    const fullDialog = await screen.findByRole("dialog");
    const blockedAdd = within(fullDialog).getByRole("button", { name: "Add window" });
    expect((blockedAdd as HTMLButtonElement).disabled).toBe(true);

    cleanup();
    fetchDashboardLayout.mockResolvedValue({
      ...LAYOUT,
      items: [],
      catalog: [multi],
    });
    await renderHome();
    fireEvent.click(await screen.findByRole("button", { name: "Customize" }));
    fireEvent.click(screen.getByRole("button", { name: "Add window" }));
    const openDialog = await screen.findByRole("dialog");
    const freeAdd = within(openDialog).getByRole("button", { name: "Add window" });
    expect((freeAdd as HTMLButtonElement).disabled).toBe(false);
  });
});
