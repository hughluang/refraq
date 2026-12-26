/** @vitest-environment jsdom */
import { createElement, forwardRef, type ComponentProps, type ReactNode } from "react";
import { MantineProvider } from "@mantine/core";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import en from "@/locales/en-US/common.json";
import { MirrorSetup } from "./MirrorSetup";


const location = vi.hoisted(() => ({ pathname: "/console/mirrors/setup", search: "source_id=source-1&step=site" }));
const state = vi.hoisted(() => ({
  guide: vi.fn(),
  changed: vi.fn(),
  enabled: true,
  pair: vi.fn(),
  probe: vi.fn(),
  source: vi.fn(),
  inventory: vi.fn(),
  diagnostics: vi.fn(),
  checkCapture: vi.fn(),
  patchSource: vi.fn(),
  canWrite: true,
  siteRead: false,
  siteWrite: false,
  cas: vi.fn(),
  userId: "user-1",
  push: vi.fn(),
  replace: vi.fn(),
  open: vi.fn(),
  copyText: vi.fn().mockResolvedValue(undefined),
}));

vi.mock("../ServiceStatus", () => ({ useMirrorService: () => ({ enabled: state.enabled, changed: state.changed }) }));
vi.mock("@refinedev/core", () => ({
  useTranslate: () => (key: string, params: Record<string, unknown> = {}) => {
    let text = (en as Record<string, string>)[key] ?? key;
    for (const [name, value] of Object.entries(params)) text = text.replaceAll(`{{${name}}}`, String(value));
    return text;
  },
  useCan: ({ resource, action }: { resource?: string; action?: string } = {}) => ({
    data: { can: resource === "sources" ? state.canWrite : resource === "settings" && (action === "list" ? state.siteRead : state.siteWrite) },
  }),
  useNotification: () => ({ open: state.open }),
}));
vi.mock("@/components/navigation/useConsoleNavigation", () => ({
  useConsoleLocation: () => ({ pathname: location.pathname, search: new URLSearchParams(location.search), href: `${location.pathname}?${location.search}` }),
  useConsoleNavigation: () => ({ push: state.push, replace: state.replace }),
}));
vi.mock("@/components/navigation/ConsoleLink", () => ({ ConsoleLink: forwardRef<HTMLAnchorElement, ComponentProps<"a">>((props, ref) => createElement("a", { ...props, ref })) }));
vi.mock("@/components/layout/PageChrome", () => ({
  PageChrome: ({ title, description, actions, tabs, children }: { title: string; description?: string; actions?: ReactNode; tabs?: ReactNode; children?: ReactNode }) =>
    createElement("section", null, createElement("h1", null, title), description, actions, tabs, children),
}));
vi.mock("@/providers/session-store", () => ({
  useSessionStore: (selector: (value: { user: { id: string } }) => unknown) => selector({ user: { id: state.userId } }),
}));
vi.mock("@/lib/copy-text", () => ({ copyText: state.copyText }));
vi.mock("@/hooks/useFormatInstant", () => ({ useFormatInstant: () => (value: string) => value }));
vi.mock("@/components/feedback/presentProblemNotification", () => ({ presentProblemNotification: vi.fn() }));
vi.mock("../api", () => ({ getSourceDiagnostics: state.diagnostics, listMirrorInventory: state.inventory, listFleetSources: vi.fn() }));
vi.mock("@/features/metadata/sources/api/sources", () => ({
  getSource: vi.fn().mockResolvedValue({ source: { id: "source-1", key: "sales", name: "Sales", engine: "postgresql" } }),
  listSources: vi.fn().mockResolvedValue({ items: [{ id: "source-1", key: "sales", name: "Sales", engine: "postgresql" }], total: 1 }),
  checkCapture: state.checkCapture,
  patchSource: state.patchSource,
}));

vi.mock("@/lib/api", async original => ({
  ...await original<typeof import("@/lib/api")>(),
  apiClient: (url: string, options: RequestInit) => {
    if (url.includes("/mirror-setup/cas")) return state.cas(url, options) ?? Promise.resolve({ items: [], total: 0 });
    if (url.startsWith("/sources?")) return Promise.resolve({ items: [{ id: "source-1", key: "sales", name: "Sales", engine: "postgresql" }], total: 1 });
    if (url === "/mirror-setup/site/agents") return state.pair(options.method);
    if (url === "/mirror-setup/site/check" && options?.method === "POST")
      return state.probe(JSON.parse(String(options.body)));
    if (options?.method === "PATCH") return state.guide(JSON.parse(String(options.body)));
    return state.source();
  },
}));

beforeAll(() => {
  window.matchMedia = vi.fn().mockImplementation(query => ({ matches: false, media: query, addEventListener: vi.fn(), removeEventListener: vi.fn(), addListener: vi.fn(), removeListener: vi.fn() }));
  global.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  location.search = "source_id=source-1&step=site";
  state.canWrite = true;
  state.enabled = true;
  state.siteRead = false;
  state.siteWrite = false;
  state.cas.mockReset();
  state.userId = "user-1";
  localStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function renderSetup(sourceOverrides: Record<string, unknown> = {}) {
  state.source.mockResolvedValue({
    revision: 0, name: "Sales", engine: "postgresql", capture_credential_set: false,
    access: { host: "db.example", port: 5432, database: "app" },
    identities: {}, agent: { paired: false, online: false }, enabled: false, runtime_online: false,
    ...sourceOverrides,
  });
  return render(createElement(MirrorSetup), { wrapper: ({ children }: { children: ReactNode }) => createElement(MantineProvider, null, children) });
}

const precheckPass = {
  ok: true,
  advisory: true,
  credential: "stored" as const,
  engine: "postgresql",
  stages: [
    { key: "connectivity", status: "pass", items: [{ key: "connect", result: "pass" }] },
    { key: "changelog", status: "pass", items: [] },
    { key: "privileges", status: "pass", items: [] },
    { key: "tables", status: "pass", items: [] },
  ],
};

it("does not present SQL Server CDC and Agent as confirmed before running the precheck", async () => {
  location.search = "source_id=source-1&step=source";
  state.checkCapture.mockResolvedValue({
    ...precheckPass, engine: "mssql", credential: "access",
    stages: [
      precheckPass.stages[0],
      { key: "changelog", status: "fail", items: [
        { key: "engine_version", result: "not_applicable", observed: "16.0" },
        { key: "cdc_enabled", result: "pass" },
        { key: "agent_running", result: "fail", action: "start_sql_agent" },
      ] },
      ...precheckPass.stages.slice(2),
    ],
  });
  renderSetup({ engine: "mssql" });
  const run = await screen.findByRole("button", { name: en["sources.precheck.check"] });
  expect(state.checkCapture).not.toHaveBeenCalled();
  expect(screen.getByText(en["mirrorSetup.precheck.access"])).toBeTruthy();

  fireEvent.click(run);
  const report = await screen.findByRole("region", { name: en["sources.precheck.title"] });
  fireEvent.click(within(report).getByRole("button", { name: /Server and change log/ }));
  expect(within(report).getByText(en["sources.precheck.action.start_sql_agent"])).toBeTruthy();
  expect(within(report).getByText(en["sources.precheck.result.not_applicable"])).toBeTruthy();
});

it("displays and copies SQL Server grants for the saved login without a second username input", async () => {
  location.search = "source_id=source-1&step=source";
  const sql = "USE [msdb];\nGRANT SELECT ON [dbo].[cdc_jobs] TO [cdc_reader];";
  state.checkCapture.mockResolvedValue({
    ...precheckPass, engine: "mssql",
    stages: [
      ...precheckPass.stages.slice(0, 2),
      { key: "privileges", status: "fail", items: [{
        key: "cdc_jobs_readable", result: "fail", action: "grant_cdc_jobs",
        snippets: [{ kind: "sql", text: sql }],
      }] },
      precheckPass.stages[3],
    ],
  });
  renderSetup({ engine: "mssql", capture_credential_set: true });
  const panel = await screen.findByRole("region", { name: en["mirrorSetup.precheck.title"] });
  expect(within(panel).queryByRole("textbox")).toBeNull();
  fireEvent.click(within(panel).getByRole("button", { name: en["sources.precheck.check"] }));
  const report = await screen.findByRole("region", { name: en["sources.precheck.title"] });
  fireEvent.click(within(report).getByRole("button", { name: /Capture account/ }));
  fireEvent.click(await within(report).findByRole("button", { name: en["sources.precheck.remediation.showSnippet"] }));
  expect(report.querySelector("pre")?.textContent).toBe(sql);
  fireEvent.click(within(report).getByRole("button", { name: en["sources.precheck.remediation.copySnippet"] }));
  expect(state.copyText).toHaveBeenLastCalledWith(sql);
  fireEvent.click(within(report).getByRole("button", { name: en["sources.precheck.brief.copy"] }));
  const brief = state.copyText.mock.calls.at(-1)?.[0];
  expect(brief).toContain("GRANT SELECT ON [dbo].[cdc_jobs] TO [cdc_reader];");
  expect(brief).not.toContain("secretuser");
  expect(brief).not.toContain("<CAPTURE_LOGIN>");
});

it("runs Capture Precheck inline in the Source step without leaving the page", async () => {
  location.search = "source_id=source-1&step=source";
  state.checkCapture.mockResolvedValue(precheckPass);
  renderSetup();

  const checkBtn = await screen.findByRole("button", { name: en["sources.precheck.check"] });
  expect(screen.queryByRole("link", { name: "Open Source precheck" })).toBeNull();
  expect(state.checkCapture).not.toHaveBeenCalled();

  fireEvent.click(checkBtn);
  await waitFor(() => expect(state.checkCapture).toHaveBeenCalledWith("source-1", {}));
  expect(await screen.findByText(/1\. Connection and scope/)).toBeTruthy();
  expect(screen.getByLabelText("Capture credential")).toBeTruthy();
  expect(screen.getByRole("region", { name: en["mirrorSetup.precheck.title"] })).toBeTruthy();
  expect(screen.getByText("4 passed")).toBeTruthy();
  expect(screen.queryByRole("button", { name: en["sources.precheck.brief.copy"] })).toBeNull();
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("discards the report when Source write permission is lost", async () => {
  location.search = "source_id=source-1&step=source";
  state.checkCapture.mockResolvedValue(precheckPass);
  const { rerender } = renderSetup({ capture_credential_set: true });
  fireEvent.click(await screen.findByRole("button", { name: en["sources.precheck.check"] }));
  expect(screen.getByText(en["mirrorSetup.precheck.stored"])).toBeTruthy();
  expect(await screen.findByLabelText(en["sources.precheck.title"])).toBeTruthy();

  state.canWrite = false;
  rerender(createElement(MirrorSetup));
  expect(screen.getByText(en["mirrorSetup.precheck.forbidden"])).toBeTruthy();
  expect(screen.queryByLabelText(en["sources.precheck.title"])).toBeNull();

  state.canWrite = true;
  state.enabled = true;
  state.siteRead = false;
  state.siteWrite = false;
  state.cas.mockReset();
  rerender(createElement(MirrorSetup));
  expect(screen.queryByLabelText(en["sources.precheck.title"])).toBeNull();
});

it("allows a new check after editing a pending login and ignores the earlier response", async () => {
  location.search = "source_id=source-1&step=source";
  let completeFirst!: (value: typeof precheckPass) => void;
  const first = new Promise<typeof precheckPass>(resolve => { completeFirst = resolve; });
  state.checkCapture.mockResolvedValueOnce(first).mockResolvedValueOnce({ ...precheckPass, credential: "request" });
  renderSetup();

  fireEvent.click(await screen.findByRole("button", { name: en["sources.precheck.check"] }));
  fireEvent.click(screen.getByRole("button", { name: "Set capture credential" }));
  expect(screen.getByText(en["mirrorSetup.precheck.draft"])).toBeTruthy();
  const check = screen.getByRole("button", { name: en["mirrorSetup.precheck.checkWithLogin"] });
  fireEvent.click(check);
  expect(state.checkCapture).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByLabelText(/Capture username/, { selector: "input" }), { target: { value: "reader" } });
  fireEvent.change(screen.getByLabelText(/Capture password/, { selector: "input" }), { target: { value: "example" } });
  fireEvent.click(check);
  expect(state.checkCapture).toHaveBeenCalledTimes(2);
  expect(await screen.findByText(en["sources.precheck.credential.request"])).toBeTruthy();

  await act(async () => { completeFirst(precheckPass); });
  expect(screen.getByText(en["sources.precheck.credential.request"])).toBeTruthy();
  expect(screen.queryByText(en["sources.precheck.credential.stored"])).toBeNull();
});

it("tests a temporary capture login and saves or clears the Source capture credential", async () => {
  location.search = "source_id=source-1&step=source";
  state.checkCapture.mockResolvedValue({ ...precheckPass, credential: "request" });
  state.patchSource.mockResolvedValue({ source: { id: "source-1" } });
  renderSetup();

  fireEvent.click(await screen.findByRole("button", { name: "Set capture credential" }));
  fireEvent.change(screen.getByLabelText(/Capture username/), { target: { value: "cdc_reader" } });
  fireEvent.change(screen.getByLabelText(/Capture password/), { target: { value: "s3cr3t" } });

  fireEvent.click(screen.getByRole("button", { name: en["mirrorSetup.precheck.checkWithLogin"] }));
  await waitFor(() =>
    expect(state.checkCapture).toHaveBeenCalledWith("source-1", {
      capture_credential: { username: "cdc_reader", password: "s3cr3t" },
    }),
  );

  fireEvent.click(screen.getByRole("button", { name: "Save as capture credential" }));
  await waitFor(() =>
    expect(state.patchSource).toHaveBeenCalledWith("source-1", {
      capture_credential: { username: "cdc_reader", password: "s3cr3t" },
    }),
  );
  await waitFor(() => expect(state.source).toHaveBeenCalledTimes(2));

  cleanup();
  state.source.mockClear();
  state.patchSource.mockClear();
  renderSetup({ capture_credential_set: true });
  fireEvent.click(await screen.findByRole("button", { name: "Clear capture credential" }));
  const dialog = await screen.findByRole("dialog");
  const confirmButtons = dialog.querySelectorAll("button");
  fireEvent.click(confirmButtons[confirmButtons.length - 1]!);
  await waitFor(() => expect(state.patchSource).toHaveBeenCalledWith("source-1", { capture_credential: null }));
});

it("shows a permission hint instead of precheck actions when the Source is not writable", async () => {
  location.search = "source_id=source-1&step=source";
  state.canWrite = false;
  renderSetup({ can_write: false });

  expect(await screen.findByText(en["mirrorSetup.precheck.forbidden"])).toBeTruthy();
  expect(screen.queryByRole("button", { name: en["sources.precheck.check"] })).toBeNull();
  expect(screen.queryByRole("button", { name: "Set capture credential" })).toBeNull();
});

it("lets a site reader inspect the shared connection without requesting a Source or offering secret uploads", async () => {
  state.canWrite = false;
  state.siteRead = true;
  renderSetup({ enabled: true });
  expect(await screen.findByText(en["mirrorConfig.tab.transport"])).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
  expect(document.querySelector('input[type="file"]')).toBeNull();
  expect(state.cas.mock.calls[0]?.[0]).toMatch(/^\/mirror-setup\/cas/);
  expect(state.source).toHaveBeenCalledTimes(1);
  expect(state.checkCapture).not.toHaveBeenCalled();
});

const ca = { id: "bundle", name: "Cluster CA", enabled: true, revision: 1, expires_at: "2035-10-01T00:00:00Z",
  certificates: [{fingerprint: "0123456789abcdef", subject: "Test", issuer: "Issuer"}] };
it("lets a settings writer inspect visible usage and retire an immutable CA", async () => {
  state.siteWrite = true;
  state.canWrite = false;
  state.cas.mockImplementation((url, options) => Promise.resolve(
    url.includes("/usage") ? { items: [{ source_id: "s", role: "kafka", name: "Orders" }], total: 1 }
      : options?.method === "PATCH" ? { ...ca, enabled: false, revision: 2 }
      : { items: [ca], total: 1 },
  ));
  renderSetup({ enabled: true });
  const library = await screen.findByRole("region", { name: en["mirrorCa.title"] });
  fireEvent.click(library.parentElement!.querySelector("summary")!);
  const summary = await within(library).findByText(/Cluster CA/, { selector: "summary" });
  fireEvent.click(summary);
  expect(await within(library).findByText(/Orders/)).toBeTruthy();
  fireEvent.click(within(library).getByRole("button", { name: en["mirrorCa.disable"] }));
  await waitFor(() => expect(state.cas).toHaveBeenCalledWith("/mirror-setup/cas/bundle", expect.objectContaining({
    method: "PATCH", body: JSON.stringify({ name: ca.name, revision: 1, enabled: false }),
  })));
  expect(state.guide).not.toHaveBeenCalled();
});


const transport = { bootstrap_servers: "broker:9093", connect_origin: "https://connect.example" };
const ready = { ready: true, agent: true, runtime: true, storage: true, kafka: true, connect: true, cluster: true,
  plugins: { postgresql: true, oracle: false } };

it("keeps disabled CDC settings for writers and saves a partial site draft without activation", async () => {
  state.enabled = false;
  state.siteWrite = true;
  renderSetup();
  const input = await screen.findByLabelText(/Kafka bootstrap servers/);
  expect(screen.queryByText(en["mirrorSetup.source"])).toBeNull();
  expect(screen.queryByRole("navigation")).toBeNull();
  fireEvent.change(input, { target: { value: transport.bootstrap_servers } });
  state.guide.mockResolvedValue({ revision: 1, bootstrap_servers: transport.bootstrap_servers, identities: {},
    agent: { paired: false, online: false }, enabled: false });
  fireEvent.click(screen.getByRole("button", { name: en["cdc.saveDraft"] }));
  await waitFor(() => expect(state.guide).toHaveBeenCalledWith({ revision: 0, bootstrap_servers: transport.bootstrap_servers, identities: {} }));
  expect(state.probe).not.toHaveBeenCalled();
  expect(state.changed).toHaveBeenCalledWith(false);
});

it("requires checks on the current draft and activates using only supplied changes", async () => {
  state.enabled = false;
  state.siteWrite = true;
  renderSetup({ ...transport, revision: 2, identities: { kafka: { client: true, ca: true }, connect: { client: true, ca: true } } });
  const activate = await screen.findByRole("button", { name: en["cdc.enable"] });
  const test = screen.getByRole("button", { name: en["mirrorSetup.check.run"] });
  expect(activate.hasAttribute("disabled")).toBe(true);
  state.probe.mockResolvedValue(ready);
  fireEvent.click(test);
  await screen.findByText(en["cdc.ready"]);
  expect(state.probe).toHaveBeenCalledWith({ ...transport, revision: 2, identities: {} });
  expect(activate.hasAttribute("disabled")).toBe(false);
  const input = screen.getByLabelText(/Kafka bootstrap servers/);
  fireEvent.change(input, { target: { value: "other:9093" } });
  expect(screen.queryByText(en["cdc.ready"])).toBeNull();
  expect(activate.hasAttribute("disabled")).toBe(true);
  expect(screen.getByRole("alert").textContent).toBe(en["problems.MIRROR_REPLACE_IDENTITY"]);
  fireEvent.change(input, { target: { value: transport.bootstrap_servers } });
  fireEvent.click(test);
  await screen.findByText(en["cdc.ready"]);
  state.guide.mockResolvedValue({ ...transport, revision: 3, enabled: true, identities: {}, agent: { paired: true, online: true } });
  fireEvent.click(activate);
  await waitFor(() => expect(state.guide).toHaveBeenCalledWith({ ...transport, enabled: true, revision: 2, identities: {} }));
  expect(state.changed).toHaveBeenCalledWith(true);
});

it("offers the agent script and keeps the short-lived code out of browser storage", async () => {
  state.enabled = false;
  state.siteWrite = true;
  state.pair.mockResolvedValue({ code: "one-time-example", expires_at: new Date(Date.now() + 60000).toISOString() });
  renderSetup();
  expect((await screen.findByRole("link", { name: en["cdc.download"] })).getAttribute("href")).toBe("/api/mirror-setup/site/agents/script");
  fireEvent.click(screen.getByRole("button", { name: en["cdc.pair"] }));
  expect(await screen.findByText("one-time-example")).toBeTruthy();
  expect(state.pair).toHaveBeenCalledWith("POST");
  expect(JSON.stringify(localStorage) + JSON.stringify(sessionStorage)).not.toContain("one-time-example");
});

it("keeps setup invisible to a source maintainer while CDC is disabled", () => {
  state.enabled = false;
  renderSetup();
  expect(state.source).not.toHaveBeenCalled();
  expect(state.cas).not.toHaveBeenCalled();
  expect(screen.queryByRole("button", { name: en["mirrorSetup.check.run"] })).toBeNull();
});
