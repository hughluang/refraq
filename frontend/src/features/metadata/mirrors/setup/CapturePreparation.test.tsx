/** @vitest-environment jsdom */
import { MantineProvider } from "@mantine/core";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, expect, it, vi } from "vitest";
import en from "@/locales/en-US/common.json";
import { CapturePreparation } from "./CapturePreparation";

const request = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", () => ({ apiClient: request }));
vi.mock("@refinedev/core", () => ({
  useTranslate: () => (key: string, args: Record<string, unknown> = {}) =>
    ((en as Record<string, string>)[key] ?? key).replace(/{{(.*?)}}/g, (_, field) => String(args[field])),
}));

afterEach(() => {
  cleanup();
  request.mockReset();
  vi.unstubAllGlobals();
});

function renderPrepare(onApplied = vi.fn()) {
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
  render(createElement(CapturePreparation, {
    sid: "source-1", tables: ["dbo.APS_DayPlan"], onApplied, canCreate: false, hasCredential: true,
    readyAction: createElement("button", { type: "button" }, en["cdc.start"].replace("{{count}}", "1")),
  }), { wrapper: ({ children }: { children: ReactNode }) => createElement(MantineProvider, null, children) });
  return onApplied;
}

it("lets the saved capture login confirm a preview so table setup can continue", async () => {
  const preview = {
    status: "preview" as const, confirmation: "a".repeat(64), guidance: [], table_count: 1,
    impacts: ["signal"], actions: ["CREATE TABLE dbo.rf_signal"],
  };
  request.mockResolvedValueOnce(preview).mockResolvedValueOnce({ ...preview, status: "applied", confirmation: null });
  const onApplied = renderPrepare();

  expect(await screen.findByRole("button", { name: en["cdc.apply"] })).toBeTruthy();
  expect(screen.queryByRole("button", { name: en["cdc.start"].replace("{{count}}", "1") })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: en["cdc.apply"] }));
  await waitFor(() => expect(request).toHaveBeenCalledTimes(2));
  expect(JSON.parse(request.mock.calls[1][1].body)).toEqual({
    tables: ["dbo.APS_DayPlan"], confirm: preview.confirmation,
  });
  expect(onApplied).toHaveBeenCalledTimes(1);
});

it("shows the start action after preparation reports the selected tables ready", async () => {
  request.mockResolvedValue({ status: "ready", confirmation: null, guidance: [], actions: [] });
  renderPrepare();
  expect(await screen.findByText(en["cdc.sourceReady"])).toBeTruthy();
  expect(screen.getByRole("button", { name: en["cdc.start"].replace("{{count}}", "1") })).toBeTruthy();
});
