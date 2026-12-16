/** @vitest-environment jsdom */
import { createElement, type ReactNode } from "react";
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

function renderPrecheck() {
  return render(
    createElement(SourceCapturePrecheck, {
      sourceId: "src_1",
      sourceName: "Ledger",
      endpointAccess: { host: "db.example", port: 5432, database: "app" },
      disabled: false,
    }),
    { wrapper: ({ children }: { children: ReactNode }) => createElement(MantineProvider, null, children) },
  );
}

it("renders inline report and copies readiness brief", async () => {
  state.checkCapture.mockResolvedValue({
    ok: true,
    advisory: true,
    credential: "access",
    engine: "mssql",
    stages: [
      { key: "connectivity", status: "pass", items: [] },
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
      { key: "privileges", status: "pass", items: [] },
      { key: "tables", status: "blocked", blocked_by: "agent_running", items: [] },
    ],
  });

  renderPrecheck();
  fireEvent.click(screen.getByRole("button", { name: en["sources.precheck.check"] }));

  await waitFor(() => expect(state.checkCapture).toHaveBeenCalledWith("src_1", {}));
  expect(await screen.findByText(/2\. Server and change log/)).toBeTruthy();
  expect(screen.getByText("2 passed")).toBeTruthy();
  expect(screen.getByText(en["mirrorSetup.precheck.summary.fail"].replace("{{count}}", "1"))).toBeTruthy();
  expect(screen.getByText("1 blocked")).toBeTruthy();
  expect(screen.getByText(en["sources.precheck.note.access_credential"])).toBeTruthy();
  expect(screen.queryByText(en["sources.precheck.action.start_sql_agent"])).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /2\. Server and change log/ }));
  expect(await screen.findByText(en["sources.precheck.action.start_sql_agent"])).toBeTruthy();
  expect(screen.getByText(en["sources.precheck.remediation.title"])).toBeTruthy();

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
  expect(state.copyText.mock.calls[0]?.[0]).toContain("mssql");
  expect(state.copyText.mock.calls[0]?.[0]).toContain("net start SQLAgent$APSALL");
});

it.each(["missing", "unsupported"] as const)("shows guidance for a %s grant login without a copyable placeholder", async issue => {
  state.checkCapture.mockResolvedValue({
    ok: true,
    advisory: true,
    credential: issue === "missing" ? "access" : "stored",
    engine: "mssql",
    stages: [{
      key: "privileges", status: "fail",
      items: [{
        key: "cdc_jobs_readable", result: "fail", action: "grant_cdc_jobs",
        snippets: [{
          kind: "sql", grant_login_issue: issue,
          text: "GRANT SELECT ON [dbo].[cdc_jobs] TO [<CAPTURE_LOGIN>];",
        }],
      }],
    }],
  });
  renderPrecheck();
  fireEvent.click(screen.getByRole("button", { name: en["sources.precheck.check"] }));
  fireEvent.click(await screen.findByRole("button", { name: /Capture account/ }));
  expect(screen.getByText(en[`sources.precheck.remediation.grantLogin.${issue}`])).toBeTruthy();
  expect(screen.queryByText(en["sources.precheck.remediation.showSnippet"])).toBeNull();
  expect(screen.queryByText(en["sources.precheck.remediation.copySnippet"])).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: en["sources.precheck.brief.preview_show"] }));
  expect(document.body.textContent).not.toContain("<CAPTURE_LOGIN>");
});

it("distinguishes a request failure from a completed timeout report on retry", async () => {
  state.checkCapture.mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce({
    ok: false,
    code: "SOURCE_CAPTURE_CHECK_TIMEOUT",
    advisory: true,
    credential: "stored",
    engine: "postgresql",
    stages: [
      { key: "connectivity", status: "fail", items: [{ key: "endpoint_connection", result: "fail", action: "connect_timed_out" }] },
      { key: "changelog", status: "blocked", items: [] },
      { key: "privileges", status: "blocked", items: [] },
      { key: "tables", status: "blocked", items: [] },
    ],
  });
  renderPrecheck();
  const check = screen.getByRole("button", { name: en["sources.precheck.check"] });
  fireEvent.click(check);
  expect(await screen.findByText(en["sources.precheck.unavailable"])).toBeTruthy();
  expect(screen.queryByLabelText(en["sources.precheck.title"])).toBeNull();
  fireEvent.click(check);
  expect(await screen.findByText(en["sources.precheck.timeout"])).toBeTruthy();
  expect(screen.queryByText(en["sources.precheck.unavailable"])).toBeNull();
  expect(screen.getByText("3 blocked")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: en["form.dialog.close"] }));
  expect(screen.queryByLabelText(en["sources.precheck.title"])).toBeNull();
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
    advisory: true,
    credential: "stored",
    engine: "postgresql",
    stages: [
      { key: "connectivity", status: "pass", items: [] },
      { key: "changelog", status: "pass", items: [] },
      { key: "privileges", status: "pass", items: [] },
      { key: "tables", status: "fail", items: [], tables: { total: items.length, truncated: false, limit: 200, items } },
    ],
  });

  renderPrecheck();
  fireEvent.click(screen.getByRole("button", { name: en["sources.precheck.check"] }));

  const region = await screen.findByLabelText(en["sources.precheck.title"]);
  expect(region).toBeTruthy();
  expect(screen.getByText("1 / 13 ready")).toBeTruthy();
  expect(screen.getByText("0 failed")).toBeTruthy();
  expect(screen.getByRole("button", { name: en["sources.precheck.brief.copy"] })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /4\. Table capture/ }));
  expect(screen.getByText(en["sources.precheck.tables.inventoryHint"])).toBeTruthy();
  fireEvent.click(await screen.findByRole("button", { name: "Show table details (13)" }));
  expect(screen.getByText("public.table_01")).toBeTruthy();
  expect(screen.queryByText("public.quiet")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Page 2" }));
  expect(screen.getByText("public.quiet")).toBeTruthy();
});
