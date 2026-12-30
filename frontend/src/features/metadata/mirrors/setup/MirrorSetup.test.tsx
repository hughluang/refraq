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
  configured: true,
  probe: vi.fn(),
  source: vi.fn(),
  inventory: vi.fn(),
  diagnostics: vi.fn(),
  checkCapture: vi.fn(),
  patchSource: vi.fn(),
  canWrite: true,
  readCatalog: false,
  services: vi.fn(),
  siteRead: false,
  siteWrite: false,
  cas: vi.fn(),
  userId: "user-1",
  push: vi.fn(),
  replace: vi.fn(),
  open: vi.fn(),
  copyText: vi.fn().mockResolvedValue(undefined),
}));

vi.mock("../ServiceStatus", () => ({ useMirrorService: () => ({
  configured: state.configured, loading: false, failed: false,
  sync_table_count: 0, published_count: 0,
  changed: state.changed, refresh: vi.fn(),
}) }));
vi.mock("@refinedev/core", () => ({
  useTranslate: () => (key: string, params: Record<string, unknown> = {}) => {
    let text = (en as Record<string, string>)[key] ?? key;
    for (const [name, value] of Object.entries(params)) text = text.replaceAll(`{{${name}}}`, String(value));
    return text;
  },
  useCan: ({ resource, action }: { resource?: string; action?: string } = {}) => ({
    data: { can: resource === "catalog" ? state.readCatalog : resource === "sources" ? state.canWrite : resource === "settings" && (action === "list" ? state.siteRead : state.siteWrite) },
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
vi.mock("../api", () => ({ listMirrorInventory: state.inventory, listFleetSources: vi.fn() }));
vi.mock("@/features/metadata/sources/api/sources", () => ({
  getSource: vi.fn().mockResolvedValue({ source: { id: "source-1", key: "sales", name: "Sales", engine: "postgresql" } }),
  listSources: vi.fn().mockResolvedValue({ items: [{ id: "source-1", key: "sales", name: "Sales", engine: "postgresql" }], total: 1 }),
  checkCapture: state.checkCapture,
  patchSource: state.patchSource,
}));

vi.mock("@/lib/api", async original => ({
  ...await original<typeof import("@/lib/api")>(),
  apiClient: (url: string, options: RequestInit) => {
    if (url.startsWith("/sources/") && url.endsWith("/mirror-setup/check")) return state.services(url);
    if (url.includes("/mirror-setup/cas")) return state.cas(url, options) ?? Promise.resolve({ items: [], total: 0 });
    if (url.startsWith("/sources?")) return Promise.resolve({ items: [{ id: "source-1", key: "sales", name: "Sales", engine: "postgresql" }], total: 1 });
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
  state.readCatalog = false;
  state.configured = true;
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
    identities: {}, credential_store: "unknown", configured: false, runtime_online: false, enabled_count: 0,
    credential_delivery: { state: "saved", observed_at: null, error_code: null },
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
  state.readCatalog = false;
  state.configured = true;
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
  renderSetup({ configured: true });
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
  renderSetup({ configured: true });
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
const ready = { ready: true, credential_read: "pass", credential_store: "pass", runtime: true, storage: true, kafka: true, connect: true, cluster: true,
  plugins: { postgresql: true, oracle: false } };

it("keeps incomplete connection settings for writers and saves a partial site draft without applying", async () => {
  state.configured = false;
  state.siteWrite = true;
  renderSetup();
  const input = await screen.findByLabelText(/Kafka bootstrap servers/);
  expect(screen.queryByLabelText(en["mirrorSetup.source"])).toBeNull();
  expect(screen.getByRole("navigation")).toBeTruthy();
  fireEvent.change(input, { target: { value: transport.bootstrap_servers } });
  state.guide.mockResolvedValue({ revision: 1, bootstrap_servers: transport.bootstrap_servers, identities: {},
    credential_store: "unknown", configured: false });
  fireEvent.click(screen.getByRole("button", { name: en["cdc.saveDraft"] }));
  await waitFor(() => expect(state.guide).toHaveBeenCalledWith({ revision: 0, bootstrap_servers: transport.bootstrap_servers, identities: {} }));
  expect(state.probe).not.toHaveBeenCalled();
  expect(state.changed).toHaveBeenCalledWith(false);
});

it("requires checks on the current draft and saves using only supplied changes", async () => {
  state.configured = false;
  state.siteWrite = true;
  renderSetup({ ...transport, revision: 2, identities: { kafka: { client: true, ca: true }, connect: { client: true, ca: true } } });
  const apply = await screen.findByRole("button", { name: en["cdc.testAndSave"] });

  expect(apply.hasAttribute("disabled")).toBe(false);
  state.probe.mockResolvedValue(ready);
  fireEvent.click(screen.getByRole("button", { name: en["mirrorSetup.check.run"] }));
  await screen.findByText(en["cdc.ready"]);
  expect(state.probe).toHaveBeenCalledWith({ ...transport, revision: 2, identities: {} });
  expect(apply.hasAttribute("disabled")).toBe(false);
  const input = screen.getByLabelText(/Kafka bootstrap servers/);
  fireEvent.change(input, { target: { value: "other:9093" } });
  expect(screen.queryByText(en["cdc.ready"])).toBeNull();
  expect(apply.hasAttribute("disabled")).toBe(true);
  expect(screen.getByRole("alert").textContent).toBe(en["problems.MIRROR_REPLACE_IDENTITY"]);
  fireEvent.change(input, { target: { value: transport.bootstrap_servers } });
  fireEvent.click(screen.getByRole("button", { name: en["mirrorSetup.check.run"] }));
  await screen.findByText(en["cdc.ready"]);
  state.guide.mockResolvedValue({ ...transport, revision: 3, configured: true, identities: {}, credential_store: "pass" });
  fireEvent.click(screen.getByRole("button", { name: en["cdc.testAndSave"] }));
  await waitFor(() => expect(state.guide).toHaveBeenCalledWith({ ...transport, configured: true, revision: 2, identities: {} }));
  expect(state.changed).toHaveBeenCalledWith(true);
});

it("checks publication on the Connect host and recovers without pairing", async () => {
  state.siteWrite = true;
  state.configured = false;
  location.search = "step=site&node=runtime";
  state.probe.mockResolvedValueOnce({ ...ready, ready: false, credential_store: "fail" })
    .mockResolvedValueOnce(ready);
  renderSetup({ ...transport, identities: { connect: { client: true, ca: true } } });
  const run = await screen.findByRole("button", { name: en["mirrorSetup.check.run"] });
  expect(screen.queryByRole("button", { name: /Connect agent/ })).toBeNull();
  expect(screen.getAllByRole("button", { pressed: false })).toHaveLength(3);
  fireEvent.click(run);
  expect(await screen.findByRole("button", { name: /Connect.*Credential receiver/, pressed: true })).toBeTruthy();
  fireEvent.click(run);
  expect(await screen.findByText(en["cdc.ready"])).toBeTruthy();
  expect(screen.getByText(en["cdc.readVerified"])).toBeTruthy();
  expect(screen.queryByText(en["cdc.blockedFocus"].replace("{{count}}", "1"))).toBeNull();
});

it("shows every issue for the selected node and clears the details on a verified node", async () => {
  state.siteWrite = true;
  state.configured = false;
  state.probe.mockResolvedValue({
    ...ready, ready: false, cluster: false, plugins: { mysql: false },
    runtime: false, runtime_reason: "stale", credential_store: "unknown",
  });
  renderSetup({ ...transport, connector_version: "fixture", identities: { connect: { client: true, ca: true } } });
  fireEvent.click(await screen.findByRole("button", { name: en["mirrorSetup.check.run"] }));
  await screen.findByText(new RegExp(en["cdc.runtime.stale.action"]));
  const connect = screen.getByRole("button", { name: /^Kafka Connect Needs attention/, pressed: false });
  expect(connect.textContent).toContain("2");
  expect(within(connect).getByText(en["cdc.map.cluster"])).toBeTruthy();
  expect(within(connect).getByText(en["cdc.check.plugin"])).toBeTruthy();
  fireEvent.click(connect);
  const details = screen.getByRole("region", { name: "Kafka Connect" });
  expect(details.textContent).toContain(en["cdc.fix.cluster"]);
  expect(details.textContent).toContain("Install a supported Debezium fixture");
  expect(screen.queryByText(new RegExp(en["cdc.runtime.stale.action"]))).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: /^Kafka Verified/, pressed: false }));
  expect(screen.getByRole("region", { name: "Kafka" }).textContent).toContain(en["cdc.map.pass"]);
  expect(screen.queryByText(/Install a supported Debezium fixture/)).toBeNull();
});

it("marks Connect as unverified when only cluster membership is unknown", async () => {
  state.siteWrite = true;
  state.probe.mockResolvedValue({ ...ready, ready: false, cluster: false, unverified: ["cluster"] });
  renderSetup({ ...transport, identities: { connect: { client: true, ca: true } } });
  fireEvent.click(await screen.findByRole("button", { name: en["mirrorSetup.check.run"] }));

  const connect = await screen.findByRole("button", { name: /^Kafka Connect Unverified/, pressed: true });
  expect(within(connect).getByText(en["cdc.map.clusterUnknown"])).toBeTruthy();
  const details = screen.getByRole("region", { name: "Kafka Connect" });
  expect(details.textContent).toContain(en["cdc.map.clusterUnknown"]);
  expect(details.textContent).toContain(en["cdc.fix.cluster"]);
});

it("lists every failed site check without requiring a node click", async () => {
  state.siteWrite = true;
  state.configured = false;
  state.probe.mockResolvedValue({
    ...ready, ready: false, runtime: false, storage: false, credential_store: "unknown",
    runtime_reason: "never_seen", storage_reason: "not_provisioned",
  });
  renderSetup({ ...transport, runtime_online: false, runtime_reason: "never_seen",
    identities: { kafka: { client: true, ca: true }, connect: { client: true, ca: true } } });
  expect(await screen.findByText(new RegExp(en["cdc.runtime.never_seen.title"]))).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: en["mirrorSetup.check.run"] }));
  expect(await screen.findByText(new RegExp(en["cdc.storage.not_provisioned.title"]))).toBeTruthy();
  expect(screen.getByRole("button", { name: new RegExp(en["cdc.runtime.never_seen.title"]), pressed: true })).toBeTruthy();
  expect(screen.getByText(en["cdc.blockedFocus"].replace("{{count}}", "2"))).toBeTruthy();
  expect(screen.queryByText(en["cdc.failed"])).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: new RegExp(en["cdc.storage.not_provisioned.title"]) }));
  expect(screen.getByRole("button", { name: /Mirror storage/, pressed: true })).toBeTruthy();
  const details = screen.getByRole("region", { name: "Mirror storage" });
  expect(details.textContent).toContain(en["cdc.storage.not_provisioned.action"]);
  expect(details.textContent).not.toContain(en["cdc.runtime.never_seen.action"]);
});

it("opens the first affected node and copies deployer items across nodes", async () => {
  state.siteWrite = true;
  state.configured = false;
  state.probe.mockResolvedValue({
    ...ready, ready: false, kafka: false, connect: false, cluster: false, runtime: false,
    credential_store: "unknown", runtime_reason: "stale",
    causes: {
      kafka: { code: "permission_denied", missing: ["topic", "group"], topic_prefix: "refraq_",
        group_prefix: "refraq-", principal: "CN=fixture" },
      connect: { code: "connector_paths_denied", paths: ["status", "config", "offsets"], status: 403 },
    },
  });
  renderSetup({ ...transport, runtime_online: false, runtime_reason: "stale",
    identities: { kafka: { client: true, ca: true }, connect: { client: true, ca: true } } });
  fireEvent.click(await screen.findByRole("button", { name: en["mirrorSetup.check.run"] }));
  expect(await screen.findByText(en["cdc.blockedFocus"].replace("{{count}}", "3"))).toBeTruthy();
  expect(screen.getByText(new RegExp(en["cdc.runtime.stale.action"]))).toBeTruthy();
  expect(screen.queryByText(/Topic prefix refraq_/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /Kafka denied authorization/ }));
  expect(screen.getByText(/Topic prefix refraq_/)).toBeTruthy();
  expect(screen.getByRole("button", { name: /^Kafka Check needed|^Kafka Needs attention/, pressed: true })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: en["cdc.todo.copy"] }));
  await waitFor(() => expect(state.copyText).toHaveBeenCalled());
  expect(String(state.copyText.mock.calls[0][0])).toContain("CN=fixture");
  expect(String(state.copyText.mock.calls[0][0])).toContain("/connectors/refraq_<24 hex>/");
});

it("shows delivery failures separately from the source login check", async () => {
  location.search = "step=source&source_id=source-1";
  state.services.mockResolvedValue({ ready: true, items: [] });
  renderSetup({ credential_delivery: { state: "failed", error_code: "connector_failed" } });
  expect(await screen.findByText(en["cdc.delivery.failed"])).toBeTruthy();
  expect(screen.getByText(en["cdc.fault.connector_failed.title"])).toBeTruthy();
});

it("shows a source certificate hostname fault with the DBA action and hides the next-table step", async () => {
  state.readCatalog = true;
  location.search = "source_id=source-1&step=source";
  state.checkCapture.mockResolvedValue(precheckPass);
  state.services.mockResolvedValue({ ready: true, items: [] });
  renderSetup({
    engine: "mssql", capture_credential_set: true, enabled_count: 1,
    access: { host: "192.168.110.168", port: 1433, database: "APSALL" },
    connector_name: "refraq_6c7fe3291a862db83779ef05",
    credential_delivery: { state: "failed", error_code: "source_tls_hostname",
      first_at: "2026-12-28T01:35:27Z", retry_at: "2026-12-28T01:36:27Z", http_status: 400 },
  });
  expect(await screen.findByText(en["cdc.fault.source_tls_hostname.title"])).toBeTruthy();
  expect(screen.getByText(en["cdc.owner.dba"])).toBeTruthy();
  expect(screen.getByText(/192\.168\.110\.168/)).toBeTruthy();
  expect(screen.getByText(/refraq_6c7fe3291a862db83779ef05/)).toBeTruthy();
  expect(screen.queryByRole("link", { name: en["cdc.nextTables"] })).toBeNull();
  expect(screen.getByRole("link", { name: en["mirrorSetup.openStep"] }).getAttribute("href"))
    .toBe("/console/mirrors/setup?source_id=source-1&step=source");
});

it("keeps Source setup visible to a maintainer before connection settings are complete", async () => {
  state.configured = false;
  location.search = "source_id=source-1&step=source";
  renderSetup();
  expect(await screen.findByRole("button", { name: en["sources.precheck.check"] })).toBeTruthy();
  expect(screen.getAllByText(en["cdc.askAdmin"]).length).toBeGreaterThan(0);
  expect(screen.queryByRole("button", { name: en["mirrorSetup.check.run"] })).toBeNull();
});

it("retains the draft between nodes and focuses Connect when the automatic plugin check fails", async () => {
  state.configured = false;
  state.siteWrite = true;
  state.probe.mockResolvedValue({ ...ready, ready: false, plugins: { mysql: false } });
  renderSetup({ connect_origin: transport.connect_origin, connector_version: "fixture",
    identities: { connect: { client: true, ca: true } } });
  const input = await screen.findByLabelText(/Kafka bootstrap servers/) as HTMLInputElement;
  fireEvent.change(input, { target: { value: transport.bootstrap_servers } });
  fireEvent.click(screen.getByRole("button", { name: /Capture process/, pressed: false }));
  fireEvent.click(screen.getByRole("button", { name: /^Kafka Check needed/, pressed: false }));
  expect(input.value).toBe(transport.bootstrap_servers);
  fireEvent.click(screen.getByRole("button", { name: en["cdc.testAndSave"] }));
  expect(await screen.findByRole("button", { name: /Kafka Connect.*Debezium plugin/, pressed: true })).toBeTruthy();
  expect(screen.getByText(/Install a supported Debezium fixture/)).toBeTruthy();
  expect(state.guide).not.toHaveBeenCalled();
});

it("requires this source's plugin and stored database check before suggesting tables", async () => {
  state.readCatalog = true;
  location.search = "source_id=source-1&step=source";
  state.checkCapture.mockResolvedValue(precheckPass);
  state.services.mockResolvedValueOnce({ ready: false, connector_version: "fixture",
    items: [{ key: "plugin", status: "fail", reason: "missingPlugin", action: "site" }] })
    .mockResolvedValueOnce({ ready: true, items: [{ key: "plugin", status: "pass" }] });
  renderSetup({ capture_credential_set: true });
  expect(await screen.findByText(/responding worker lacks/)).toBeTruthy();
  expect(screen.queryByRole("link", { name: en["cdc.nextTables"] })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: en["cdc.recheck"] }));
  expect((await screen.findByRole("link", { name: en["cdc.nextTables"] })).getAttribute("href"))
    .toBe("/console/catalog?source=source-1&object_type=table&absent=present&cdc=1");
});

it("allows deferred login creation only for supported engines", async () => {
  state.readCatalog = true;
  location.search = "source_id=source-1&step=source";
  state.services.mockResolvedValue({ ready: true, items: [] });
  renderSetup();
  expect(await screen.findByRole("link", { name: en["cdc.deferLogin"] })).toBeTruthy();
  cleanup();
  renderSetup({ engine: "oracle" });
  await screen.findByText(en["cdc.servicesReady"]);
  expect(screen.getByText(en["cdc.oracleLogin"])).toBeTruthy();
  expect(screen.queryByRole("link", { name: en["cdc.deferLogin"] })).toBeNull();
});

it("requires confirmation before changing a login in use", async () => {
  location.search = "step=source&source_id=source-1";
  state.checkCapture.mockResolvedValue(precheckPass);
  state.patchSource.mockResolvedValue({ source: { id: "source-1" } });
  renderSetup({ enabled_count: 1, capture_credential_set: true,
    credential_delivery: { state: "applied", observed_at: null, error_code: null } });
  fireEvent.click(await screen.findByRole("button", { name: en["sources.capture.replace"] }));
  fireEvent.change(screen.getByLabelText(/Capture username/), { target: { value: "next" } });
  fireEvent.change(screen.getByLabelText(/Capture password/), { target: { value: "fixture" } });
  fireEvent.click(screen.getByRole("button", { name: en["mirrorSetup.precheck.saveCredential"] }));
  const confirm = await screen.findByRole("dialog");
  expect(confirm.textContent).toContain("Sales");
  expect(state.patchSource).not.toHaveBeenCalled();
  fireEvent.click(within(confirm).getByRole("button", { name: en["common.confirm"] }));
  await waitFor(() => expect(state.patchSource).toHaveBeenCalledTimes(1));
});

it("confirms site changes and submits a CA rotation without replacing the Connect identity", async () => {
  state.siteWrite = true;
  location.search = "step=site&node=connect";
  state.cas.mockResolvedValue({ items: [ca], total: 1 });
  const site = { ...transport, configured: true, revision: 3,
    identities: { kafka: { authority: ca }, connect: { client: true, ca: true } } };
  state.probe.mockResolvedValue(ready);
  state.guide.mockResolvedValue({ ...site, revision: 4 });
  renderSetup(site);
  fireEvent.click(await screen.findByRole("button", { name: en["cdc.rotateCa"] }));
  fireEvent.click(await screen.findByRole("button", { name: en["mirrorCa.useKafka"] }));
  fireEvent.click(screen.getByRole("button", { name: en["cdc.testAndSave"] }));
  const confirm = await screen.findByRole("dialog");
  expect(state.guide).not.toHaveBeenCalled();
  fireEvent.click(within(confirm).getByRole("button", { name: en["cdc.testAndSave"] }));
  await waitFor(() => expect(state.guide).toHaveBeenCalledWith({
    ...transport, revision: 3, configured: true, identities: {}, rotate_ca: { connect: { ca_id: ca.id } },
  }));
});

it("allows a site save with unknown reads and explains why new syncs are blocked", async () => {
  state.siteWrite = true;
  state.configured = false;
  state.probe.mockResolvedValue({ ...ready, credential_read: "unknown", shared_history_identity: true });
  renderSetup({ ...transport, identities: { connect: { client: true, ca: true } } });
  fireEvent.click(await screen.findByRole("button", { name: en["mirrorSetup.check.run"] }));
  expect(await screen.findByText(en["cdc.saveWithoutSync"])).toBeTruthy();
  expect(screen.getByText(en["cdc.sharedIdentityWarning"])).toBeTruthy();
  expect(screen.queryByText(en["cdc.ready"])).toBeNull();
  expect(screen.getByRole("button", { name: en["cdc.testAndSave"] }).hasAttribute("disabled")).toBe(false);
});
