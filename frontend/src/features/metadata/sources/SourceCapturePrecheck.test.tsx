/** @vitest-environment jsdom */
import { createElement, type ComponentProps, type ReactNode } from "react";
import { MantineProvider } from "@mantine/core";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import en from "@/locales/en-US/common.json";
import { SourceCapturePrecheck } from "./SourceCapturePrecheck";

const state = vi.hoisted(() => ({
  checkCapture: vi.fn(),
  open: vi.fn(),
  copyText: vi.fn().mockResolvedValue(undefined),
}));

vi.mock("@refinedev/core", () => ({
  useTranslate: () => (key: string, params: Record<string, unknown> = {}) => {
    let text = (en as Record<string, string>)[key] ?? key;
    for (const [name, value] of Object.entries(params)) text = text.replaceAll(`{{${name}}}`, String(value));
    return text;
  },
  useNotification: () => ({ open: state.open }),
}));
vi.mock("@/lib/copy-text", () => ({ copyText: state.copyText }));
vi.mock("@/features/metadata/sources/api/sources", () => ({
  checkCapture: state.checkCapture,
}));

beforeAll(() => {
  window.matchMedia = vi.fn().mockImplementation(query => ({
    matches: false,
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn(),
  }));
  global.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function renderPrecheck(props: Partial<ComponentProps<typeof SourceCapturePrecheck>> = {}) {
  return render(
    createElement(SourceCapturePrecheck, {
      sourceId: "src_1",
      sourceName: "Ledger",
      engine: "postgresql",
      endpointAccess: { host: "db.example", port: 5432, database: "app" },
      disabled: false,
      validate: () => true,
      ...props,
    }),
    { wrapper: ({ children }: { children: ReactNode }) => createElement(MantineProvider, null, children) },
  );
}

it("renders inline report and copies readiness brief", async () => {
  state.checkCapture.mockResolvedValue({
    ok: true,
    credential: "access",
    engine: "postgresql",
    stages: [
      { key: "connectivity", status: "pass", items: [] },
      { key: "privileges", status: "pass", items: [] },
      {
        key: "changelog",
        status: "fail",
        items: [
          {
            key: "agent_running",
            result: "fail",
            expected: "Running",
            observed: "Stopped",
            action: "start_sql_agent",
            snippets: [
              { kind: "sql", platform: null, text: "SELECT status_desc FROM sys.dm_server_services;" },
              { kind: "shell", platform: "windows", text: "net start SQLAgent$APSALL" },
              { kind: "shell", platform: "linux", text: "sudo systemctl enable --now mssql-server-agent" },
            ],
          },
        ],
      },
      { key: "tables", status: "blocked", blocked_by: "agent_running", items: [] },
    ],
  });

  renderPrecheck({ engine: "mssql" });
  fireEvent.click(screen.getByRole("button", { name: en["sources.precheck.check"] }));

  await waitFor(() => expect(state.checkCapture).toHaveBeenCalledWith("src_1", {}));
  expect(await screen.findByText(/3\. Server and change log/)).toBeTruthy();
  expect(screen.getByText(en["sources.precheck.remediation.title"])).toBeTruthy();
  expect(screen.getByText(en["sources.precheck.action.start_sql_agent"])).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: en["sources.precheck.remediation.showSnippet"] }));
  expect(screen.getByText("Shell · Windows")).toBeTruthy();
  expect(screen.getByText("Shell · Linux")).toBeTruthy();
  expect(screen.getByText(/net start SQLAgent\$APSALL/)).toBeTruthy();

  const copyButtons = screen.getAllByRole("button", { name: en["sources.precheck.remediation.copySnippet"] });
  expect(copyButtons).toHaveLength(3);
  fireEvent.click(copyButtons[1]!);
  await waitFor(() => expect(state.copyText).toHaveBeenCalledWith("net start SQLAgent$APSALL"));

  state.copyText.mockClear();
  fireEvent.click(screen.getByRole("button", { name: en["sources.precheck.brief.copy"] }));
  await waitFor(() => expect(state.copyText).toHaveBeenCalledTimes(1));
  expect(state.copyText.mock.calls[0]?.[0]).toContain("src_1");
  expect(state.copyText.mock.calls[0]?.[0]).toContain("net start SQLAgent$APSALL");
});

it("supports table cause grouping and pagination", async () => {
  const items = [
    ...Array.from({ length: 11 }, (_, idx) => ({
      name: `public.table_${String(idx + 1).padStart(2, "0")}`,
      result: "fail" as const,
      cause: "permission" as const,
    })),
    { name: "public.held", result: "blocked" as const, blocked_by: "wal_level" },
    { name: "public.quiet", result: "pass" as const },
  ];
  state.checkCapture.mockResolvedValue({
    ok: true,
    credential: "stored",
    engine: "postgresql",
    stages: [
      { key: "connectivity", status: "pass", items: [] },
      { key: "privileges", status: "pass", items: [] },
      { key: "changelog", status: "pass", items: [] },
      { key: "tables", status: "fail", items: [], tables: { total: items.length, truncated: false, limit: 200, items } },
    ],
  });

  renderPrecheck();
  fireEvent.click(screen.getByRole("button", { name: en["sources.precheck.check"] }));

  const region = await screen.findByLabelText(en["sources.precheck.title"]);
  expect(region).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Show table details (13)" }));
  expect(screen.getByText("public.table_01")).toBeTruthy();
  expect(screen.queryByText("public.quiet")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Page 2" }));
  expect(screen.getByText("public.quiet")).toBeTruthy();
});
