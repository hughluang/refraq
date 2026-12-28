/** @vitest-environment jsdom */
import { createElement, forwardRef, type ComponentProps, type ReactNode } from "react";
import { MantineProvider, Table } from "@mantine/core";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import en from "@/locales/en-US/common.json";
import { CdcGuide } from "./CdcGuide";
import { SiteReadyHint } from "./SiteReadyHint";
import { InventoryRow } from "./MirrorInventory";
import { createFleetFixture } from "./fleet.testFixtures";
import { OperationsNavigation, operationsHref, operationsScope } from "./OperationsNavigation";

const location = vi.hoisted(() => ({ pathname: "/console/mirrors", search: "" }));
const progress = vi.hoisted(() => ({
  configured: false, loading: false, failed: false,
  sync_table_count: 0, published_count: 0,
}));
vi.mock("./ServiceStatus", () => ({ useMirrorService: () => progress }));
vi.mock("@refinedev/core", () => ({ useTranslate: () => (key: string, params: Record<string, unknown> = {}) => {
  let text = (en as Record<string, string>)[key] ?? key;
  for (const [name, value] of Object.entries(params)) text = text.replaceAll(`{{${name}}}`, String(value));
  return text;
}, useCan: () => ({ data: { can: true } }) }));
vi.mock("@/components/navigation/useConsoleNavigation", () => ({
  useConsoleLocation: () => ({ pathname: location.pathname, search: new URLSearchParams(location.search), href: location.pathname + (location.search ? `?${location.search}` : "") }),
  useConsoleNavigation: () => ({ push: vi.fn(), replace: vi.fn() }),
}));
vi.mock("@/components/navigation/ConsoleLink", () => ({ ConsoleLink: forwardRef<HTMLAnchorElement, ComponentProps<"a">>((props, ref) => createElement("a", { ...props, ref })) }));
vi.mock("@/components/layout/PageChrome", () => ({ PageChrome: () => null }));

beforeAll(() => {
  window.matchMedia = vi.fn().mockImplementation(query => ({ matches: false, media: query, addEventListener: vi.fn(), removeEventListener: vi.fn(), addListener: vi.fn(), removeListener: vi.fn() }));
  global.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
});
afterEach(() => {
  cleanup();
  location.pathname = "/console/mirrors";
  location.search = "";
  progress.configured = false;
  progress.failed = false;
  progress.sync_table_count = 0;
  progress.published_count = 0;
});
const wrap = ({ children }: { children: ReactNode }) => <MantineProvider>{children}</MantineProvider>;

it("counts retained stopped copies as published and exposes attention reasons beside publication", () => {
  const fixture = createFleetFixture();
  const retained = fixture.mirrors.find(row => row.grouped_state === "stopped" && row.published_generation_id)!;
  expect(fixture.overview().published_count).toBe(fixture.mirrors.filter(row => row.published_generation_id).length);
  render(<Table><Table.Tbody><InventoryRow mirror={{ ...retained, grouped_state: "attention", attention_cause: "continuity" }} origin="/console/mirrors?page=3" /></Table.Tbody></Table>, { wrapper: wrap });
  const row = screen.getByRole("row");
  expect(within(row).getByText(en["fleet.state.attention"])).toBeTruthy();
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

it("keeps scope across the operations views and limits chart and Inventory query tokens to their views", () => {
  location.search = "source_id=source-0010&grouped_state=attention";
  render(<OperationsNavigation view="overview" scope={{ source_id: "source-0010" }} />, { wrapper: wrap });
  const navigation = screen.getByRole("navigation", { name: "Operations views" });
  expect(within(navigation).getByRole("link", { name: en["sync.title"] }).getAttribute("href")).toBe("/console/mirrors?source_id=source-0010");
  expect(within(navigation).getByRole("link", { name: "Connection settings" }).getAttribute("href")).toBe("/console/mirrors/setup?source_id=source-0010");
  expect(operationsScope(new URLSearchParams("source_id=s&runtime_id=r"))).toEqual({ source_id: "s" });
  expect(operationsHref("overview", { runtime_id: "capture/a" })).toBe("/console/mirrors?runtime_id=capture%2Fa");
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
