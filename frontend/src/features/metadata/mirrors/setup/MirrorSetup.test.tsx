/** @vitest-environment jsdom */
import { createElement, forwardRef, type ComponentProps, type ReactNode } from "react";
import { MantineProvider } from "@mantine/core";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api";
import en from "@/locales/en-US/common.json";
import { observed } from "../diagnostics.testFixtures";
import { MirrorSetup } from "./MirrorSetup";


const location = vi.hoisted(() => ({ pathname: "/console/mirrors/setup", search: "source_id=source-1&step=target" }));
const state = vi.hoisted(() => ({
  guide: vi.fn(),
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
  getSource: state.source,
  listSources: vi.fn().mockResolvedValue({ items: [], total: 0 }),
  checkCapture: state.checkCapture,
  patchSource: state.patchSource,
}));

vi.mock("@/lib/api", async original => ({
  ...await original<typeof import("@/lib/api")>(),
  apiClient: (url: string, options: RequestInit) => {
    if (url.includes("/mirror-setup/cas")) return state.cas(url, options) ?? Promise.resolve({ items: [], total: 0 });
    if (url.startsWith("/mirror-setup?")) return Promise.resolve([{ id: "source-1", key: "sales", name: "Sales" }]);
    if (url === "/sources/source-1/transport-check?identity=runtime" && options?.method === "POST")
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
  location.search = "source_id=source-1&step=target";
  state.canWrite = true;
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
    online_instances: [], enabled_count: 0, identities: {}, status: {state:"unconfigured"},
    connector_version: "3.7.1.Final",
    ...sourceOverrides,
  });
  return render(createElement(MirrorSetup), { wrapper: ({ children }: { children: ReactNode }) => createElement(MantineProvider, null, children) });
}

it("offers one credential editor per transport service and saves only capture credentials", async () => {
  location.search = "source_id=source-1&step=transport";
  renderSetup({ identities: { connect: { client: true, ca: true } } });
  const kafka = await screen.findByRole("group", { name: "Kafka" });
  const connect = screen.getByRole("group", { name: "Connect" });
  expect(screen.queryByRole("group", { name: /API check/ })).toBeNull();
  fireEvent.click(within(kafka).getByRole("button", { name: en["mirrorConfig.add"] }));
  expect(within(kafka).getByText(en["mirrorConfig.sasl"])).toBeTruthy();
  fireEvent.click(within(kafka).getByRole("button", { name: en["mirrorConfig.undo"] }));
  fireEvent.click(within(connect).getByRole("button", { name: en["mirrorConfig.clear"] }));
  state.guide.mockResolvedValue(await state.source.mock.results[0].value);
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(state.guide).toHaveBeenCalledWith(expect.objectContaining({ identities: { connect: null } })));
});

it("sends no saved secret back and preserves source isolation", async () => {
  location.search = "source_id=source-1&step=transport";
  const source = { revision: 1, identities: {connect:{client:true, ca:true, fingerprint:"abcd"}},
    transport:{bootstrap_servers:"kafka.example:9093", connect_origin:"https://example",
      connector_name:"orders", topic_prefix:"orders"} };
  renderSetup(source);
  const field = await screen.findByLabelText(/Topic prefix/);
  fireEvent.change(field, {target:{value:"orders-v2"}});
  state.guide.mockResolvedValue(await state.source.mock.results[0].value);
  fireEvent.click(screen.getByRole("button", {name:"Save"}));
  await waitFor(() => expect(state.guide).toHaveBeenCalledWith(expect.objectContaining({revision:1,identities:{}})));
  expect(screen.queryByText(/runtime.json/)).toBeNull();
});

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

it("lets a site reader inspect trust without requesting a Source or offering secret uploads", async () => {
  state.canWrite = false;
  state.siteRead = true;
  renderSetup({ target: { host: "target", database: "mirror" }, trust: {} });
  expect(await screen.findByText(en["mirrorConfig.target"])).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
  expect(document.querySelector('input[type="file"]')).toBeNull();
  expect(state.cas.mock.calls[0]?.[0]).toMatch(/^\/mirror-setup\/cas/);
  expect(state.source).toHaveBeenCalledTimes(1);
  expect(state.checkCapture).not.toHaveBeenCalled();
});

const ca = { id: "bundle", name: "Cluster CA", enabled: true, revision: 1, expires_at: "2035-10-01T00:00:00Z",
  certificates: [{fingerprint: "0123456789abcdef", subject: "Test", issuer: "Issuer"}] };
const transport = { bootstrap_servers: "broker:9093", connect_origin: "https://connect.example",
  connector_name: "sales", topic_prefix: "sales" };

it("guides a self-hosted deployment without copying connection values", async () => {
  location.search = "source_id=source-1&step=transport";
  renderSetup({ engine: "mssql", transport });
  const panel = await screen.findByRole("group", { name: en["mirrorConfig.history"] });
  expect(panel.textContent).toContain("sales.schema");
  expect(await screen.findByText(en["mirrorCa.ask"])).toBeTruthy();
  expect(screen.queryByRole("button", { name: en["mirrorCa.import"] })).toBeNull();
  fireEvent.click(screen.getByText(en["mirrorGuide.title"]));
  fireEvent.click(screen.getByText(en["mirrorGuide.copy"]));
  const text = state.copyText.mock.calls[0][0];
  expect(text).toContain("3.7.1.Final");
  expect(text).toContain("FileConfigProvider");
  expect(text).not.toContain("broker:9093");
  expect(state.cas.mock.calls[0][0]).toMatch(/^\/sources\/source-1\/mirror-setup\/cas/);
});

it("selects the saved Kafka CA for schema history without copying client credentials", async () => {
  location.search = "source_id=source-1&step=transport";
  state.cas.mockResolvedValue({items:[ca], total:1});
  renderSetup({ engine:"mysql", transport, identities:{kafka:{client:true, ca:true, authority:ca}} });
  const panel = await screen.findByRole("group", {name:en["mirrorConfig.history"]});
  fireEvent.click(within(panel).getByText(en["mirrorConfig.add"]));
  expect(panel.querySelector('input[type=file]')).toBeNull();
  fireEvent.click(await within(panel).findByText(en["mirrorCa.useKafka"]));
  state.guide.mockResolvedValue(await state.source.mock.results[0].value);
  fireEvent.click(screen.getByRole("button", {name:"Save"}));
  await waitFor(() => expect(state.guide).toHaveBeenCalledWith(expect.objectContaining({
    identities: {history:{ca_id:ca.id}},
  })));
});

it("rotates only the Connect trust anchor without asking for saved secrets", async () => {
  location.search = "source_id=source-1&step=transport";
  state.cas.mockResolvedValue({items:[ca], total:1});
  renderSetup({transport, identities:{kafka:{ca:true, authority:ca}, connect:{client:true,ca:true,
    authority:{...ca, id:"old", expired:true, enabled:false}}}});
  expect(await screen.findByText(en["mirrorGuide.role.connect"], {exact:false})).toBeTruthy();
  expect(screen.queryByRole("group", {name:en["mirrorConfig.history"]})).toBeNull();
  const panel = screen.getByRole("group", {name:"Connect"});
  expect(panel.textContent).toContain(en["mirrorCa.expired"]);
  fireEvent.click(within(panel).getByText(en["mirrorCa.rotate"]));
  fireEvent.click(await within(panel).findByText(en["mirrorCa.useKafka"]));
  expect(panel.querySelector("input[type=file]")).toBeNull();
  state.guide.mockResolvedValue(await state.source.mock.results[0].value);
  fireEvent.click(screen.getByRole("button", {name:"Save"}));
  await waitFor(() => expect(state.guide).toHaveBeenCalledWith(expect.objectContaining({
    identities: {}, ca_updates: { connect:ca.id },
  })));
});

it("imports into the site library without resetting the connection draft", async () => {
  location.search = "source_id=source-1&step=transport";
  state.siteWrite = true;
  state.cas.mockImplementation((_url, opts) => Promise.resolve(opts?.method === "POST" ? ca : {items:[],total:0}));
  renderSetup({transport});
  const prefix = await screen.findByLabelText(/Topic prefix/);
  fireEvent.change(prefix, {target:{value:"newprefix"}});
  fireEvent.click(screen.getByRole("button", {name:en["mirrorCa.import"]}));
  const dialog = await screen.findByRole("dialog");
  fireEvent.change(within(dialog).getByLabelText(/CA name/), {target:{value:ca.name}});
  const pem = "-----BEGIN CERTIFICATE-----\nfixture\n-----END CERTIFICATE-----";
  fireEvent.change(dialog.querySelector("input[type=file]")!, {target:{files:[new File([pem],"ca.pem")]}});
  const submit = within(dialog).getByRole("button", {name:en["mirrorCa.import"]});
  await waitFor(() => expect(submit.hasAttribute("disabled")).toBe(false));
  fireEvent.click(submit);
  await waitFor(() => expect(state.cas).toHaveBeenCalledWith("/mirror-setup/cas",expect.objectContaining({method:"POST"})));
  expect((prefix as HTMLInputElement).value).toBe("newprefix");
  expect(state.guide).not.toHaveBeenCalled();
});

it("lets a settings writer inspect visible usage and retire an immutable CA", async () => {
  state.siteWrite = true;
  state.canWrite = false;
  state.cas.mockImplementation((url, options) => Promise.resolve(
    url.includes("/usage") ? { items: [{ source_id: "s", role: "kafka", name: "Orders" }], total: 1 }
      : options?.method === "PATCH" ? { ...ca, enabled: false, revision: 2 }
      : { items: [ca], total: 1 },
  ));
  renderSetup({ target: { host: "target", database: "mirror" }, trust: {} });
  const library = await screen.findByRole("region", { name: en["mirrorCa.title"] });
  const summary = await within(library).findByText(/Cluster CA/, { selector: "summary" });
  fireEvent.click(summary);
  expect(await within(library).findByText(/Orders/)).toBeTruthy();
  fireEvent.click(within(library).getByRole("button", { name: en["mirrorCa.disable"] }));
  await waitFor(() => expect(state.cas).toHaveBeenCalledWith("/mirror-setup/cas/bundle", expect.objectContaining({
    method: "PATCH", body: JSON.stringify({ name: ca.name, revision: 1, enabled: false }),
  })));
  expect(state.guide).not.toHaveBeenCalled();
});

it("blocks incomplete Oracle history mTLS and drops pending uploads on undo", async () => {
  location.search = "source_id=source-1&step=transport";
  state.cas.mockResolvedValue({items:[ca], total:1});
  renderSetup({ engine:"oracle", transport, identities:{kafka:{ca:true, authority:ca}} });
  const panel = await screen.findByRole("group", {name:en["mirrorConfig.history"]});
  fireEvent.click(within(panel).getByText(en["mirrorConfig.add"]));
  fireEvent.click(await within(panel).findByText(en["mirrorCa.useKafka"]));
  const save = screen.getByRole("button", {name:"Save"});
  expect(save.hasAttribute("disabled")).toBe(false);
  fireEvent.click(within(panel).getByRole("checkbox"));
  expect(save.hasAttribute("disabled")).toBe(true);
  let finish!: (text: string) => void;
  const pending = new Promise<string>(resolve => { finish = resolve; });
  const file = new File(["fake"], "pending.pem");
  Object.defineProperty(file, "text", {value: () => pending});
  fireEvent.change(panel.querySelector("input[type=file]")!, {target:{files:[file]}});
  fireEvent.click(within(panel).getByText(en["mirrorConfig.undo"]));
  await act(async () => { finish("-----BEGIN CERTIFICATE-----"); });
  expect(panel.querySelector("input[type=file]")).toBeNull();
  expect(within(panel).queryByRole("checkbox")).toBeNull();
  expect(state.guide).not.toHaveBeenCalled();
});

it("tests unsaved transport settings without an instance and discards stale results", async () => {
  location.search = "source_id=source-1&step=transport";
  renderSetup({ transport });
  const check = await screen.findByRole("button", { name: en["mirrorSetup.check.run"] });
  const broker = screen.getByDisplayValue(transport.bootstrap_servers);
  fireEvent.change(broker, { target: { value: "other:9093" } });
  const report = { checked_at: "2026-01-01T00:00:00Z", kafka: "reachable", connect: "denied" };
  state.probe.mockResolvedValueOnce(report);
  fireEvent.click(check);
  expect(await screen.findByText(en["mirrorSetup.check.denied"])).toBeTruthy();
  expect(screen.getByText(en["mirrorSetup.check.reachable"])).toBeTruthy();
  fireEvent.click(screen.getByText(en["mirrorSetup.check.denied"]));
  expect(screen.getByText(en["mirrorEvidence.legacy"])).toBeTruthy();
  expect(state.probe).toHaveBeenCalledWith({
    revision: 0, transport: { ...transport, bootstrap_servers: "other:9093" }, identities: {}, ca_updates: {},
  });
  fireEvent.change(broker, { target: { value: "" } });
  expect(screen.queryByText(en["mirrorSetup.check.reachable"])).toBeNull();
  let finish!: () => void;
  state.probe.mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve(report); }));
  fireEvent.click(check);
  expect(state.probe.mock.lastCall?.[0].transport.bootstrap_servers).toBe("");
  fireEvent.change(broker, { target: { value: "new:9093" } });
  await act(async () => finish());
  expect(screen.queryByText(en["mirrorSetup.check.reachable"])).toBeNull();
  expect(state.guide).not.toHaveBeenCalled();
});

it("shows a rejected draft inline on the transport tab", async () => {
  location.search = "source_id=source-1&step=transport";
  renderSetup({ transport });
  state.probe.mockRejectedValueOnce(new ApiError(422, "MIRROR_REPLACE_IDENTITY", ""));
  fireEvent.click(await screen.findByRole("button", { name: en["mirrorSetup.check.run"] }));
  expect((await screen.findByRole("alert")).textContent).toBe(en["problems.MIRROR_REPLACE_IDENTITY"]);
});

it("shows the selected observation from the probe snapshot and clears it on edit", async () => {
  location.search = "source_id=source-1&step=transport";
  renderSetup({ transport });
  state.probe.mockResolvedValueOnce({
    checked_at: "2026-01-01T00:00:00Z", kafka: "denied", connect: "denied", plugin: "wrongVersion",
    connector: "failed", cluster: "unknown", topic: "unknown", kafka_tls: "unknown", connect_tls: "verified",
    evidence: {
      ...transport, topic_prefix: "snapshot", expected_class: "org.example.Connector", expected_version: "3.7.1.Final",
      kafka: { issue: "authorization", matches: null, brokers: null, cluster_id_present: false },
      connect: { root: { status: 403 }, plugins: { status: 200 }, status: { status: 200 },
        versions: ["2.4.0"], matched_plugins: 1, tasks: { RUNNING: 2, FAILED: 1 },
        connector_state: "RUNNING", cluster_id_present: false },
    },
  });
  fireEvent.click(await screen.findByRole("button", { name: en["mirrorSetup.check.run"] }));
  const plugin = await screen.findByText(en["mirrorSetup.check.wrongVersion"]);
  fireEvent.click(plugin);
  expect(screen.getByText("2.4.0")).toBeTruthy();
  expect(screen.getByText(/org.example.Connector.*3.7.1.Final/)).toBeTruthy();
  fireEvent.click(screen.getByText(en["mirrorSetup.check.connector"]));
  expect(screen.queryByText("2.4.0")).toBeNull();
  expect(screen.getByText("FAILED × 1")).toBeTruthy();
  fireEvent.click(screen.getByText(en["mirrorSetup.check.topic"]));
  expect(screen.getByText(/snapshot\./)).toBeTruthy();
  expect(screen.getByText(en["mirrorEvidence.noMetadata"])).toBeTruthy();
  for (const key of ["kafka_tls", "kafka", "connect", "connect_tls", "cluster"] as const) {
    fireEvent.click(screen.getByText(en[`mirrorSetup.check.${key}`]));
    expect(screen.getByText(en[`mirrorEvidence.rule.${key}`])).toBeTruthy();
  }
  fireEvent.click(plugin);
  fireEvent.click(plugin);
  expect(screen.queryByText("2.4.0")).toBeNull();
  fireEvent.click(plugin);
  fireEvent.change(screen.getByDisplayValue(transport.bootstrap_servers), { target: { value: "next:9093" } });
  expect(screen.queryByText("2.4.0")).toBeNull();
});

it("keeps missing connector and topic results not applicable until those objects exist", async () => {
  location.search = "source_id=source-1&step=transport";
  renderSetup({ transport });
  state.probe.mockResolvedValueOnce({
    checked_at: "2026-01-01T00:00:00Z", kafka: "reachable", connect: "reachable", plugin: "installed",
    connector: "notApplicable", cluster: "match", topic: "notApplicable", kafka_tls: "verified", connect_tls: "verified",
  });
  fireEvent.click(await screen.findByRole("button", { name: en["mirrorSetup.check.run"] }));
  expect(await screen.findAllByText(en["mirrorSetup.check.notApplicable"])).toHaveLength(2);
  expect(screen.getByText(en["mirrorSetup.check.initial"])).toBeTruthy();
  expect(screen.queryByText(en["mirrorSetup.check.notCreated"])).toBeNull();
  expect(screen.queryByText(en["mirrorSetup.check.prefixMissing"])).toBeNull();
});
