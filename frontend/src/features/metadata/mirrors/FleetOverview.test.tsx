/** @vitest-environment jsdom */
import { createElement, forwardRef, type ComponentProps, type ReactNode } from "react";
import { MantineProvider, Table } from "@mantine/core";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";
import en from "@/locales/en-US/common.json";
import { CdcGuide } from "./CdcGuide";
import { SiteReadyHint } from "./SiteReadyHint";
import { InventoryRow, MirrorInventory } from "./MirrorInventory";
import { createFleetFixture } from "./fleet.testFixtures";
import { OperationsNavigation, operationsHref, operationsScope } from "./OperationsNavigation";

const location = vi.hoisted(() => ({ pathname: "/console/mirrors", search: "" }));
const progress = vi.hoisted(() => ({
  configured: false, loading: false, failed: false,
  sync_table_count: 0, published_count: 0,
}));
const api = vi.hoisted(() => ({
  getFleetOverview: vi.fn(),
  listMirrorInventory: vi.fn(),
  listFleetSources: vi.fn(),
}));
const catalog = vi.hoisted(() => ({ listCatalogSources: vi.fn() }));
const access = vi.hoisted(() => ({ sources: true, settings: true }));
vi.mock("./ServiceStatus", () => ({ useMirrorService: () => progress }));
vi.mock("./api", () => api);
vi.mock("@/features/metadata/catalog/api/catalog", async original => ({
  ...await original<typeof import("@/features/metadata/catalog/api/catalog")>(),
  listCatalogSources: catalog.listCatalogSources,
}));
vi.mock("@refinedev/core", () => ({ useTranslate: () => (key: string, params: Record<string, unknown> = {}) => {
  let text = (en as Record<string, string>)[key] ?? key;
  for (const [name, value] of Object.entries(params)) text = text.replaceAll(`{{${name}}}`, String(value));
  return text;
}, useCan: ({ resource }: { resource: string }) => ({ data: { can: resource === "sources" ? access.sources : resource === "settings" ? access.settings : true } }) }));
vi.mock("@/components/navigation/useConsoleNavigation", () => ({
  useConsoleLocation: () => ({ pathname: location.pathname, search: new URLSearchParams(location.search), href: location.pathname + (location.search ? `?${location.search}` : "") }),
  useConsoleNavigation: () => ({ push: vi.fn(), replace: vi.fn() }),
}));
vi.mock("next/navigation", () => ({
  usePathname: () => location.pathname,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(location.search),
}));
vi.mock("@/components/navigation/ConsoleLink", () => ({ ConsoleLink: forwardRef<HTMLAnchorElement, ComponentProps<"a">>((props, ref) => createElement("a", { ...props, ref })) }));
vi.mock("@/components/layout/PageChrome", () => ({
  PageChrome: ({ title, tabs, toolbar, children }: { title: string; tabs?: ReactNode; toolbar?: ReactNode; children?: ReactNode }) =>
    createElement("section", null, createElement("h1", null, title), tabs, toolbar, children),
}));
vi.mock("@/providers/session-store", () => ({
  useSessionStore: (selector: (state: { user: { id: string; permissions: string[] } }) => unknown) =>
    selector({ user: { id: "user-1", permissions: [] } }),
}));
vi.mock("@/hooks/useFormatInstant", () => ({ useFormatInstant: () => (value: string) => value }));
vi.mock("@/components/feedback/presentProblemNotification", () => ({ presentProblemNotification: vi.fn() }));

beforeAll(() => {
  window.matchMedia = vi.fn().mockImplementation(query => ({ matches: false, media: query, addEventListener: vi.fn(), removeEventListener: vi.fn(), addListener: vi.fn(), removeListener: vi.fn() }));
  global.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
});
beforeEach(() => {
  const fixture = createFleetFixture(8);
  api.getFleetOverview.mockImplementation(async (scope = {}) => fixture.overview(scope));
  api.listMirrorInventory.mockImplementation(async query => fixture.inventory(query));
  api.listFleetSources.mockImplementation(async query => fixture.sourcePage(query));
  catalog.listCatalogSources.mockImplementation(async ({ source_id }: { source_id?: string }) => ({
    items: fixture.sources.filter(source => !source_id || source.id === source_id).map(source => ({ id: source.id, name: source.name, key: source.id })),
    total: source_id ? 1 : fixture.sources.length, limit: 20, offset: 0,
  }));
});
afterEach(() => {
  cleanup();
  location.pathname = "/console/mirrors";
  location.search = "";
  progress.configured = false;
  progress.failed = false;
  progress.sync_table_count = 0;
  progress.published_count = 0;
  access.sources = true;
  access.settings = true;
  vi.useRealTimers();
});
const wrap = ({ children }: { children: ReactNode }) => <MantineProvider>{children}</MantineProvider>;

it("counts retained stopped copies as published and exposes attention reasons beside publication", () => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-11-24T13:05:00Z"));
  const fixture = createFleetFixture();
  const retained = fixture.mirrors.find(row => row.grouped_state === "stopped" && row.published_generation_id)!;
  expect(fixture.overview().published_count).toBe(fixture.mirrors.filter(row => row.published_generation_id).length);
  render(<Table><Table.Tbody><InventoryRow mirror={{ ...retained, grouped_state: "attention", attention_cause: "continuity",
    attention_since: "2026-11-24T12:00:00Z" }} origin="/console/mirrors?page=3" /></Table.Tbody></Table>, { wrapper: wrap });
  const row = screen.getByRole("row");
  expect(within(row).getByText(en["fleet.state.attention"])).toBeTruthy();
  expect(within(row).getByText(retained.source_name)).toBeTruthy();
  expect(within(row).getByText(en["fleet.cause.continuity"])).toBeTruthy();
  expect(within(row).getByText("For 1h 5m")).toBeTruthy();
  expect(within(row).getByRole("link").getAttribute("href")).toContain("from=%2Fconsole%2Fmirrors%3Fpage%3D3");
});

it("shows first-run guidance for an unconfigured site and a configured source", () => {
  render(<CdcGuide />, { wrapper: wrap });
  expect(screen.getByRole("region", { name: en["cdc.guide.title"] })).toBeTruthy();
  expect(screen.getByRole("link", { name: en["cdc.guide.openSite"] }).getAttribute("href")).toBe("/console/mirrors/setup?step=site");
  progress.configured = true;
  cleanup();
  render(<CdcGuide sid="orders" />, { wrapper: wrap });
  expect(screen.getByRole("region", { name: en["cdc.guide.title"] })).toBeTruthy();
  expect(screen.getByRole("link", { name: en["cdc.guide.openSource"] }).getAttribute("href"))
    .toBe("/console/mirrors/setup?source_id=orders&step=source");
});

it("shows a status retry instead of first-run guidance when progress failed to load", () => {
  progress.failed = true;
  render(<CdcGuide />, { wrapper: wrap });
  expect(screen.getByRole("button", { name: en["cdc.retryStatus"] })).toBeTruthy();
  expect(screen.queryByRole("region", { name: en["cdc.guide.title"] })).toBeNull();
  cleanup();
  render(<SiteReadyHint />, { wrapper: wrap });
  expect(screen.getByRole("alert").textContent).toBe(en["mirrorConfig.loadFailed"]);
  expect(screen.queryByText(en["cdc.needConnection"])).toBeNull();
});

it("keeps the source filter across the operations views and drops the unused runtime token", () => {
  location.search = "source_id=source-0010&grouped_state=attention";
  render(<OperationsNavigation view="overview" scope={{ source_id: "source-0010" }} />, { wrapper: wrap });
  const navigation = screen.getByRole("navigation", { name: "Operations views" });
  expect(within(navigation).getByRole("link", { name: en["sync.title"] }).getAttribute("href")).toBe("/console/mirrors?source_id=source-0010");
  expect(within(navigation).getByRole("link", { name: "Connection settings" }).getAttribute("href")).toBe("/console/mirrors/setup?source_id=source-0010");
  expect(screen.queryByText(/Scope:/)).toBeNull();
  expect(screen.queryByRole("button", { name: "Find Source" })).toBeNull();
  expect(operationsScope(new URLSearchParams("source_id=s&runtime_id=r"))).toEqual({ source_id: "s" });
  expect(operationsScope(new URLSearchParams("runtime_id=r"))).toEqual({});
  expect(operationsHref("overview", { runtime_id: "capture/a" })).toBe("/console/mirrors");
});

it("distinguishes unconfirmed admission from a running copy in inventory", () => {
  const waiting = createFleetFixture(2).mirrors.find(row => row.status === "waiting")!;
  const mirror = { ...waiting, readiness: [{ key: "capture_admission", result: "unknown" as const,
    expected: null, observed: null, observed_at: null, owner: "deployer", action: "Check source synchronization settings" }] };
  render(<Table><Table.Tbody><InventoryRow mirror={mirror} origin="/console/mirrors" /></Table.Tbody></Table>, { wrapper: wrap });
  const row = screen.getByRole("row");
  expect(within(row).getByText(en["fleet.state.copying"])).toBeTruthy();
  expect(within(row).getByText(en["sync.unobserved"])).toBeTruthy();
});

it("shows duration only for causes with a known start", () => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-11-24T13:00:00Z"));
  const waiting = createFleetFixture(2).mirrors.find(row => row.status === "waiting")!;
  render(<Table><Table.Tbody>
    <InventoryRow mirror={{ ...waiting, grouped_state: "attention", attention_cause: "schema", attention_since: "2026-11-24T12:00:00Z" }} origin="/console/mirrors" />
    <InventoryRow mirror={{ ...waiting, id: "mirror-fault", grouped_state: "attention", attention_cause: "capture_apply",
      attention_since: "2026-11-24T12:00:00Z" }} origin="/console/mirrors" />
  </Table.Tbody></Table>, { wrapper: wrap });
  const rows = screen.getAllByRole("row");
  expect(within(rows[0]).getByText(en["fleet.cause.schema"])).toBeTruthy();
  expect(within(rows[0]).getByText("For 1h 0m")).toBeTruthy();
  expect(within(rows[1]).getByText(en["fleet.cause.capture_apply"])).toBeTruthy();
  expect(within(rows[1]).queryByText(/For /)).toBeNull();
});

it("links an expired heartbeat to its service node and keeps a closed window queued", () => {
  const waiting = createFleetFixture(2).mirrors.find(row => row.status === "waiting")!;
  const check = { key: "runtime_stale", result: "unknown" as const, expected: null, observed: null,
    observed_at: null, owner: "deployer", action: "Check the capture process heartbeat." };
  const origin = "/console/mirrors";
  render(<Table><Table.Tbody>
    <InventoryRow mirror={{ ...waiting, readiness: [check] }} origin={origin} />
    <InventoryRow mirror={{ ...waiting, readiness: [{ ...check, key: "snapshot_window_closed", result: "fail" }] }}
      origin={origin} />
  </Table.Tbody></Table>, { wrapper: wrap });
  const rows = screen.getAllByRole("row");
  expect(rows).toHaveLength(2);
  expect(within(rows[0]).getByRole("link").getAttribute("href")).toContain(waiting.id);
});

it("filters inventory by source and attention cause, and drops the cause outside attention", async () => {
  location.search = "source_id=source-0001&grouped_state=attention&cause=schema";
  window.history.replaceState(null, "", "/console/mirrors?" + location.search);
  render(<MirrorInventory />, { wrapper: wrap });
  expect(screen.queryByText(/Scope:/)).toBeNull();
  const tabs = screen.getByRole("navigation", { name: "Operations views" });
  const source = screen.getByRole("button", { name: en["mirrors.source"] });
  expect(tabs.compareDocumentPosition(source) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(await screen.findByRole("columnheader", { name: en["sync.column.source"] })).toBeTruthy();
  expect(screen.queryByText(en["cdc.runtime.stale.title"])).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.queryByText(en["cdc.runtime.never_seen.title"])).toBeNull();
  const counts = await screen.findByRole("group", { name: en["fleet.stateFilter"] });
  expect(source.compareDocumentPosition(counts) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  await waitFor(() => expect(api.listMirrorInventory).toHaveBeenCalledWith(expect.objectContaining({
    source_id: "source-0001", grouped_state: "attention", cause: "schema",
  })));
  expect(await screen.findByRole("cell", { name: "PostgreSQL 0001" })).toBeTruthy();
  expect(within(screen.getByRole("button", { name: en["mirrors.source"] })).getByText("PostgreSQL 0001")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: new RegExp(en["fleet.state.copying"]) }));
  await waitFor(() => expect(api.listMirrorInventory).toHaveBeenLastCalledWith(expect.objectContaining({
    grouped_state: "copying",
  })));
  expect(api.listMirrorInventory.mock.lastCall?.[0].cause).toBeFalsy();
  expect(screen.queryByRole("combobox", { name: en["fleet.causeFilter"] })).toBeNull();
});

it("shows a capture-process problem only when the heartbeat is missing or stale", async () => {
  const fixture = createFleetFixture(8);
  api.getFleetOverview.mockImplementation(async (scope = {}) => ({
    ...fixture.overview(scope), runtime: { online: false, valid_until: null, reason: "stale" },
  }));
  render(<MirrorInventory />, { wrapper: wrap });
  const stale = await screen.findByRole("alert");
  expect(within(stale).getByText(en["cdc.runtime.stale.title"])).toBeTruthy();
  expect(within(stale).getByText(en["cdc.runtime.stale.action"])).toBeTruthy();
  expect(within(stale).getByRole("link", { name: en["mirrorConfig.site"] }).getAttribute("href"))
    .toBe("/console/mirrors/setup?step=site&node=runtime");
  cleanup();
  access.sources = false;
  access.settings = false;
  api.getFleetOverview.mockImplementation(async (scope = {}) => ({
    ...fixture.overview(scope), runtime: { online: false, valid_until: null, reason: "never_seen" },
  }));
  render(<MirrorInventory />, { wrapper: wrap });
  const missing = await screen.findByRole("alert");
  expect(within(missing).getByText(en["cdc.runtime.never_seen.title"])).toBeTruthy();
  expect(within(missing).getByText(en["cdc.runtime.never_seen.action"])).toBeTruthy();
  expect(within(missing).queryByRole("link", { name: en["mirrorConfig.site"] })).toBeNull();
});
