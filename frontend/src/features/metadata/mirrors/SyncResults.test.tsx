/** @vitest-environment jsdom */
import { MantineProvider } from "@mantine/core";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import en from "@/locales/en-US/common.json";
import { SyncResults } from "./SyncResults";

const request = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", () => ({ apiClient: request }));
vi.mock("@/components/navigation/useConsoleNavigation", () => ({ useConsoleLocation: () => ({ href: "/console/catalog" }) }));
vi.mock("@/components/navigation/ConsoleLink", () => ({ ConsoleLink: "a" }));
vi.mock("@refinedev/core", () => ({ useTranslate: () => (key: string, args: Record<string, unknown> = {}) =>
  ((en as Record<string, string>)[key] ?? key).replace(/{{(.*?)}}/g, (_, field) => String(args[field])) }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("tracks only accepted operations, keeping old copies out of the published count", async () => {
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
  const retry = vi.fn();
  const selection = ["orders", "lines", "customers"].map(id => ({ id, name: "sales." + id }));
  const refs = selection.slice(0, 2).map(({ id }) => ({ object_id: id, operation_id: "op-" + id, mirror_id: "m-" + id }));
  request.mockResolvedValue({ items: [
    { ...refs[0], state: "applied", published: true, status: "ready" },
    { ...refs[1], state: "pending", published: false, status: "snapshotting", scan_percent: 61.9 },
  ] });
  render(<MantineProvider><SyncResults sid="sales" selection={selection} retry={retry} results={[
    { ...refs[0], ok: true }, { ...refs[1], ok: true }, { object_id: "customers", ok: false, code: "MIRROR_NOT_FOUND" },
  ]} /></MantineProvider>);
  expect(await screen.findByText("62%")).toBeTruthy();
  expect(screen.getByRole("status").textContent).toContain("2 of 3 accepted · 1 published");
  expect(request).toHaveBeenCalledWith("/sources/sales/mirror-batch/progress",
    expect.objectContaining({ method: "POST" }));
  expect(JSON.parse(request.mock.calls[0][1].body)).toEqual({ items: refs });
  fireEvent.click(screen.getByRole("button", { name: "Review rejected tables (1)" }));
  expect(retry).toHaveBeenCalledWith([selection[2]]);
});
