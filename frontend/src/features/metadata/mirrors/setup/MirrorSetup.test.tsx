/** @vitest-environment jsdom */
import { createElement, forwardRef, type ComponentProps, type ReactNode } from "react";
import { MantineProvider } from "@mantine/core";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import en from "@/locales/en-US/common.json";
import { observed } from "../diagnostics.testFixtures";
import { MirrorSetup } from "./MirrorSetup";
import type { SetupGuide } from "./setupModel";

const location = vi.hoisted(() => ({ pathname: "/console/mirrors/setup", search: "source_id=source-1&step=target" }));
const state = vi.hoisted(() => ({
  guide: vi.fn(),
  source: vi.fn(),
  inventory: vi.fn(),
  diagnostics: vi.fn(),
  checkCapture: vi.fn(),
  checkTransport: vi.fn(),
  patchSource: vi.fn(),
  canWrite: true,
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
  useCan: ({ resource }: { resource?: string } = {}) => ({
    data: { can: resource === "sources" ? state.canWrite : true },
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
vi.mock("../api", () => ({ getSourceDiagnostics: state.diagnostics, getMirrorSetup: state.guide, listMirrorInventory: state.inventory, listFleetSources: vi.fn() }));
vi.mock("@/features/metadata/sources/api/sources", () => ({
  getSource: state.source,
  listSources: vi.fn().mockResolvedValue({ items: [], total: 0 }),
  checkCapture: state.checkCapture,
  checkTransport: state.checkTransport,
  patchSource: state.patchSource,
}));

const guide: SetupGuide = {
  connector_version: "3.7.1.Final",
  compose_service: "api",
  site_inputs: [
    { token: "KAFKA_BOOTSTRAP_SERVERS", kind: "bootstrap_servers" },
    { token: "CONNECT_ORIGIN", kind: "https_origin" },
    { token: "CONNECTOR_NAME", kind: "connector_name" },
    { token: "TOPIC_PREFIX", kind: "topic_prefix" },
    { token: "GATEWAY_ORIGIN", kind: "https_origin" },
    { token: "CONFIG_DIRECTORY", kind: "directory" },
  ],
  steps: ["source", "transport", "target", "gateway", "config", "runtime", "verify"],
  bounds: { poll_interval_seconds_max: 3600, sources_max: 100, timeout_seconds_max: 120, max_response_bytes_max: 1048576, readiness_max_age_seconds: 3600 },
  patterns: { connector_name: "[A-Za-z0-9_-]{1,128}", topic_prefix: "[A-Za-z0-9._-]{1,200}", bootstrap_servers: "[A-Za-z0-9.-]+:[0-9]{1,5}(?:,[A-Za-z0-9.-]+:[0-9]{1,5})*" },
  protected_forbidden_bits: 63,
  target: {
    schema_version: 4, schemas: ["source_mirror"], roles: ["refraq_mirror_owner"], login_roles: ["refraq_mirror_gateway", "refraq_mirror_applier"],
    setting: "REFRAQ_MIRROR_TARGET", setting_fields: ["gateway_url", "applier_url"], driver: "postgresql+psycopg", sslmode: "verify-full",
    url_template: "postgresql+psycopg://<ROLE>:<PASSWORD>@<HOST>/<DATABASE>?sslmode=verify-full", bootstrap_env: "MIRROR_ADMIN_URL",
  },
  commands: {
    bootstrap: { argv: ["python", "-m", "backend.metadata.mirrors.bootstrap", "--admin-url-env", "MIRROR_ADMIN_URL"], env: ["MIRROR_ADMIN_URL"], mount: null, host: false },
    directories: { argv: ["install", "-d", "-m", "700", "<CONFIG_DIRECTORY>"], env: [], mount: null, host: true },
    check: { argv: ["python", "-m", "backend.metadata.capture.runtime", "--once"], env: [], mount: "<CONFIG_DIRECTORY>", host: false },
    start: { argv: ["python", "-m", "backend.metadata.capture.runtime"], env: [], mount: "<CONFIG_DIRECTORY>", host: false },
  },
  runtime_config: { poll_interval_seconds: "<POLL_INTERVAL_SECONDS>", sources: ["<SOURCE_ENTRY>"] },
  runtime: {
    config_keys: ["sources"], check_flag: "--once", recovery_flag: "--dispatch-recovery", exit_codes: { ready: 0, blocked: 2 },
    fatal_message: "capture_runtime_blocked", fault_codes: ["readiness_unknown_or_failed"], readiness_policy_keys: [], credential_file_keys: [],
    delivery_settings_keys: [], native_types: ["numeric"],
  },
  gateway: { paths: ["/v1/capture/observations"], optional_paths: ["/v1/capture/diagnostics"], connect_paths: ["/connectors/{name}/status"], required_checks: ["profile_qualified"], signing_trust_keys: [], snapshot_observer_keys: [] },
  transport: { tls_keys: ["origin"], data_partition: 0 },
  deployment_owned: ["delivery_settings_file"],
  engines: [{
    code: "postgresql", profile_key: "postgresql_profile", prerequisites: ["wal_level"], snapshot_prerequisite: "signal_relation",
    source_entry: {
      source_id: "<SOURCE_ID>",
      connect_tls: { origin: "<CONNECT_ORIGIN>", ca_file: "<CONFIG_DIRECTORY>/ca.pem" },
      signals_tls: { origin: "<GATEWAY_ORIGIN>" },
      postgresql_profile: { scope: { host: "<HOST>", port: "<PORT>", database: "<DATABASE>", tables: ["<QUALIFIED_TABLE>"], username: "<USERNAME>" }, tls: {} },
    },
  }, {
    code: "mssql", profile_key: "mssql_profile",
    prerequisites: ["engine_version", "cdc_enabled", "agent_running", "retention"],
    snapshot_prerequisite: "signal_relation",
    source_entry: { source_id: "<SOURCE_ID>" },
  }],
};

beforeAll(() => {
  window.matchMedia = vi.fn().mockImplementation(query => ({ matches: false, media: query, addEventListener: vi.fn(), removeEventListener: vi.fn(), addListener: vi.fn(), removeListener: vi.fn() }));
  global.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  location.search = "source_id=source-1&step=target";
  state.canWrite = true;
  state.userId = "user-1";
  localStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function renderSetup(sourceOverrides: Record<string, unknown> = {}) {
  state.guide.mockResolvedValue(guide);
  state.source.mockResolvedValue({
    source: {
      id: "source-1",
      name: "Sales",
      engine: "postgresql",
      can_write: true,
      capture_credential_set: false,
      capture_credential_updated_at: null,
      access: { host: "db.example", port: 5432, database: "app", username: "secretuser" },
      ...sourceOverrides,
    },
  });
  state.inventory.mockResolvedValue({ items: [{ qualified_table: "public.orders" }], total: 1 });
  return render(createElement(MirrorSetup), { wrapper: ({ children }: { children: ReactNode }) => createElement(MantineProvider, null, children) });
}

it("guides a first-time operator from requesting missing transport values to checking a populated preview", async () => {
  location.search = "source_id=source-1&step=transport";
  renderSetup();
  const summary = await screen.findByText(en["mirrorSetup.transport.guideTitle"]);
  const details = summary.closest("details")!;
  expect(details.open).toBe(false);
  fireEvent.click(summary);
  const checklist = within(details).getByRole("button", { name: "Copy checklist for operations" });
  expect(screen.getByText(/does not install Kafka/)).toBeTruthy();
  expect(screen.getByLabelText("Topic prefix").getAttribute("placeholder")).toContain("Example");
  fireEvent.click(screen.getByText("Installing the services yourself"));
  expect(screen.getByText(/plugin\.path/)).toBeTruthy();
  expect(screen.getByText(/GET \/connector-plugins/)).toBeTruthy();
  const fill = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
  fill("Kafka bootstrap servers", "kafka1:9093,kafka2:9093");
  fill("Kafka Connect HTTPS address", "https://user:secret@connect.internal");
  expect(screen.getByText(en["mirrorSetup.transport.connectError"])).toBeTruthy();
  fireEvent.click(checklist);
  const request = state.copyText.mock.calls[0][0];
  expect(request).toContain("Sales");
  expect(request).toContain("kafka1:9093,kafka2:9093");
  expect(request).toContain("Kafka Connect HTTPS address");
  expect(request).toContain("Debezium 3.7.1.Final");
  expect(request).toContain("PostgreSQL");
  expect(request).not.toMatch(/secret|sales-cdc|refraq\.sales|<CONNECT_ORIGIN>/);

  fill("Kafka Connect HTTPS address", "https://connect.internal:8443/");
  fill("Connector name", "orders-cdc");
  fill("Topic prefix", "west");
  expect(details.textContent).toContain("west.public.orders");
  expect(screen.queryByRole("status")).toBeNull();
  expect(screen.getByText(en["mirrorSetup.check.scope"])).toBeTruthy();
  expect(details.open).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Copy preview" }));
  const preview = state.copyText.mock.calls[1][0];
  expect(preview).toContain("https://connect.internal:8443/connectors/orders-cdc/status");
  expect(preview).toContain("west.public.orders");
  expect(preview).toContain("<CONFIG_DIRECTORY>/ca.pem");
  expect(preview).not.toMatch(/west\.schema|secret/);
  fireEvent.click(screen.getByRole("button", { name: "Copy service checks" }));
  expect(state.copyText.mock.calls[2][0]).toContain("--bootstrap-server 'kafka1:9093,kafka2:9093'");
  expect(state.copyText.mock.calls[2][0]).toContain("https://connect.internal:8443/connector-plugins");
  fireEvent.click(screen.getByRole("button", { name: "Copy post-start checks" }));
  expect(state.copyText.mock.calls[3][0]).toContain("https://connect.internal:8443/connectors/orders-cdc/status");
  expect(state.copyText.mock.calls[3][0]).toContain("west\\.public\\.orders");
  fill("Topic prefix", "invalid prefix");
  expect(screen.queryByText(/kafka-topics.sh/)).toBeNull();
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Test connection" }).disabled).toBe(true);
  expect(state.diagnostics).not.toHaveBeenCalled();
  expect(screen.queryByRole("button", { name: "Refresh" })).toBeNull();
  expect(details.textContent).not.toContain("west.public.orders");
  expect(screen.getByRole("status").textContent).toContain("Topic prefix");
});

function fillTransport() {
  const fill = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
  fill("Kafka bootstrap servers", " kafka1:9093 ");
  fill("Kafka Connect HTTPS address", "https://connect.internal:8443");
  fill("Connector name", "orders-cdc");
  fill("Topic prefix", "west");
}

const transport = {
  bootstrap_servers: "kafka1:9093", connect_origin: "https://connect.internal:8443",
  connector_name: "orders-cdc", topic_prefix: "west",
};

const report = {
  checked_at: observed, kafka: "reachable", connect: "reachable", plugin: "installed",
  connector: "running", topic: "prefixSeen", cluster_mismatch: true,
};

it("tests the four current fields on the API before saving and clears stale results", async () => {
  location.search = "source_id=source-1&step=transport";
  state.checkTransport.mockResolvedValueOnce(report);
  renderSetup();
  const test = await screen.findByRole<HTMLButtonElement>("button", { name: "Test connection" });
  expect(test.disabled).toBe(true);
  fillTransport();
  expect(state.checkTransport).not.toHaveBeenCalled();
  fireEvent.click(test);
  expect(await screen.findByText("All running")).toBeTruthy();
  expect(screen.getAllByText("Connected")).toHaveLength(2);
  expect(screen.getByText(en["mirrorSetup.check.mismatch"])).toBeTruthy();
  expect(state.checkTransport).toHaveBeenCalledWith("source-1", transport, expect.any(AbortSignal));
  expect(state.patchSource).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("Topic prefix"), { target: { value: "east" } });
  expect(screen.queryByText("All running")).toBeNull();
  let finish!: (result: typeof report) => void;
  state.checkTransport.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
  fireEvent.click(test);
  fireEvent.change(screen.getByLabelText("Connector name"), { target: { value: "inventory" } });
  await act(async () => finish(report));
  expect(screen.queryByText("All running")).toBeNull();
});

it("ignores a late save and check after the operator changes Source", async () => {
  location.search = "source_id=source-1&step=transport";
  const page = renderSetup();
  let finishSave!: (result: unknown) => void;
  let finishCheck!: (result: unknown) => void;
  state.patchSource.mockReturnValueOnce(new Promise(resolve => { finishSave = resolve; }));
  state.checkTransport.mockReturnValueOnce(new Promise(resolve => { finishCheck = resolve; }));
  const save = await screen.findByRole("button", { name: "Save" });
  fillTransport();
  fireEvent.click(save);
  fireEvent.click(screen.getByRole("button", { name: "Test connection" }));
  const signal = state.checkTransport.mock.calls[0]![2] as AbortSignal;
  state.source.mockResolvedValue({ source: {
    id: "source-2", name: "Other", engine: "mysql", can_write: true,
    capture_transport: { ...transport, topic_prefix: "east" },
  } });
  location.search = "source_id=source-2&step=transport";
  page.rerender(createElement(MirrorSetup));
  expect(await screen.findByDisplayValue("east")).toBeTruthy();
  expect(signal.aborted).toBe(true);
  await act(async () => {
    finishSave({ source: { capture_transport: transport } });
    finishCheck(report);
  });
  expect(screen.queryByText("All running")).toBeNull();
  expect(screen.getByText(en["mirrorSetup.transport.saved"])).toBeTruthy();
  expect(screen.getByDisplayValue("east")).toBeTruthy();
  expect(state.open).not.toHaveBeenCalled();
});

it("saves only the four fields on the Source and restores the server values across users", async () => {
  location.search = "source_id=source-1&step=transport";
  const page = renderSetup();
  const save = await screen.findByRole<HTMLButtonElement>("button", { name: "Save" });
  expect(save.disabled).toBe(true);
  fillTransport();
  state.patchSource.mockResolvedValueOnce({ source: { capture_transport: transport } });
  fireEvent.click(save);
  expect(await screen.findByText(en["mirrorSetup.transport.saved"])).toBeTruthy();
  expect(state.patchSource).toHaveBeenCalledWith("source-1", { capture_transport: transport });
  expect(save.disabled).toBe(true);
  expect(localStorage.length).toBe(0);
  fireEvent.change(screen.getByLabelText("Kafka Connect HTTPS address"), { target: { value: "https://user:secret@connect.internal" } });
  expect(save.disabled).toBe(true);
  expect(screen.queryByText(en["mirrorSetup.transport.saved"])).toBeNull();
  page.unmount();

  state.userId = "user-2";
  const restored = renderSetup({ capture_transport: transport });
  expect(await screen.findByDisplayValue("kafka1:9093")).toBeTruthy();
  expect(await screen.findByText(/west[.]public[.]orders/, { selector: "pre, code" })).toBeTruthy();
  expect(screen.getByDisplayValue("orders-cdc")).toBeTruthy();
  expect(screen.getByDisplayValue("https://connect.internal:8443")).toBeTruthy();
  state.source.mockResolvedValue({ source: { id: "source-2", name: "Other", engine: "mysql" } });
  location.search = "source_id=source-2&step=transport";
  restored.rerender(createElement(MirrorSetup));
  expect(await screen.findByText(/Other/, { selector: "p" })).toBeTruthy();
  expect(screen.queryByDisplayValue("orders-cdc")).toBeNull();
});

it("uses previous local values only as a draft and keeps it on API failure", async () => {
  location.search = "source_id=source-1&step=transport";
  const key = "refraq.mirrorSetup.transport.user-1:source-1";
  localStorage.setItem(key, JSON.stringify({
    KAFKA_BOOTSTRAP_SERVERS: "kafka1:9093", CONNECT_ORIGIN: "https://connect.internal:8443",
    CONNECTOR_NAME: "orders-cdc", TOPIC_PREFIX: "west", GATEWAY_ORIGIN: "https://gateway.internal",
  }));
  renderSetup();
  expect(await screen.findByDisplayValue("orders-cdc")).toBeTruthy();
  expect(state.patchSource).not.toHaveBeenCalled();
  expect(screen.queryByText(en["mirrorSetup.transport.saved"])).toBeNull();
  const save = screen.getByRole<HTMLButtonElement>("button", { name: "Save" });
  state.patchSource.mockRejectedValueOnce(new Error("unavailable"));
  fireEvent.click(save);
  await waitFor(() => expect(save.disabled).toBe(false));
  expect(localStorage.getItem(key)).toBeTruthy();
  state.patchSource.mockResolvedValueOnce({ source: { capture_transport: transport } });
  fireEvent.click(save);
  expect(await screen.findByText(en["mirrorSetup.transport.saved"])).toBeTruthy();
  expect(localStorage.getItem(key)).toBeNull();
});

it("allows read-only users to see saved values without testing or saving", async () => {
  location.search = "source_id=source-1&step=transport";
  renderSetup({ capture_transport: transport, can_write: false });
  expect(await screen.findByDisplayValue("orders-cdc")).toBeTruthy();
  expect(screen.getByText(en["mirrorSetup.check.readOnly"])).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Test connection" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
});

it("keeps a first draft until a Source is selected and never saves other site values", async () => {
  location.search = "step=transport";
  const page = renderSetup();
  await screen.findByLabelText("Topic prefix");
  fillTransport();
  expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
  location.search = "source_id=source-1&step=transport";
  page.rerender(createElement(MirrorSetup));
  await screen.findByRole("button", { name: "Save" });
  fireEvent.click(screen.getByRole("button", { name: "Step 4 of 7: Gateway" }));
  fireEvent.change(screen.getByLabelText(en["mirrorSetup.input.GATEWAY_ORIGIN"]), { target: { value: "https://gateway.internal" } });
  fireEvent.click(screen.getByRole("button", { name: "Step 2 of 7: Kafka" }));
  state.patchSource.mockResolvedValueOnce({ source: { capture_transport: transport } });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText(en["mirrorSetup.transport.saved"])).toBeTruthy();
  expect(state.patchSource).toHaveBeenCalledWith("source-1", { capture_transport: transport });
});

it("lets an operator prepare services before choosing a Source without inventing a plugin or topic", async () => {
  location.search = "step=transport";
  renderSetup();
  expect(await screen.findByText(en["mirrorSetup.transport.selectSource"])).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Topic prefix"), { target: { value: "west" } });
  fireEvent.click(screen.getByText(en["mirrorSetup.transport.guideTitle"]));
  fireEvent.click(screen.getByRole("button", { name: "Copy checklist for operations" }));
  const request = state.copyText.mock.calls[0][0];
  expect(state.diagnostics).not.toHaveBeenCalled();
  expect(request).toContain("Confirm the database engine");
  expect(request).not.toMatch(/No Source selected|PostgreSQL|west\.schema|<QUALIFIED_TABLE>/);
});

it("keeps the topology out of step navigation and preserves the current draft when inspecting it", async () => {
  location.search = "source_id=source-1&step=transport";
  renderSetup();
  const steps = within(await screen.findByRole("navigation", { name: "Deployment steps" }));
  expect(steps.getAllByRole("button")).toHaveLength(guide.steps.length);
  const current = steps.getByRole("button", { name: "Step 2 of 7: Kafka", current: "step" });
  expect(screen.queryByRole("group", { name: "Mirror data flow" })).toBeNull();

  const brokers = screen.getByLabelText("Kafka bootstrap servers");
  fireEvent.change(brokers, { target: { value: "kafka1:9093" } });
  fireEvent.change(screen.getByLabelText("Kafka Connect HTTPS address"), { target: { value: "https://user:secret@connect.internal" } });
  expect(current.textContent).toContain("1/4");
  expect(current.getAttribute("aria-description")).toBe("1 / 4 site inputs");
  fireEvent.click(screen.getByRole("button", { name: "Deployment topology" }));
  const drawer = within(await screen.findByRole("dialog", { name: "Deployment topology" }));
  const flow = drawer.getByRole("group", { name: "Mirror data flow" });
  expect(flow.textContent).toContain("db.example:5432/app");
  expect(flow.textContent).toContain("kafka1:9093");
  expect(flow.textContent).not.toContain("secret");
  expect(drawer.getByRole("group", { name: "Runtime control connection" }).textContent).toContain("mTLS");
  fireEvent.click(drawer.getByRole("button", { name: en["mirrors.closeDrawer"] }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(steps.getByRole("button", { current: "step" })).toBe(current);
  expect(screen.getByDisplayValue("kafka1:9093")).toBe(brokers);
  expect(state.replace).not.toHaveBeenCalled();
});

it("returns focus to the selected step when moving from the footer", async () => {
  renderSetup();
  fireEvent.click(await screen.findByRole("button", { name: "Next" }));
  expect(document.activeElement).toBe(screen.getByRole("button", { name: "Step 4 of 7: Gateway", current: "step" }));
  fireEvent.click(screen.getByRole("button", { name: "Previous" }));
  expect(document.activeElement).toBe(screen.getByRole("button", { name: "Step 3 of 7: Target DB", current: "step" }));
});

it("navigates setup steps, updates previews, and copies the instruction", async () => {
  renderSetup();

  // 1. Source overview renders endpoint & table without leaking username
  expect((await screen.findAllByText(/db\.example:5432\/app/)).length).toBeGreaterThan(0);
  expect(screen.getAllByText(/public\.orders/).length).toBeGreaterThan(0);
  expect(document.body.textContent).not.toContain("secretuser");
  expect(screen.queryByRole("button", { name: "Find Source" })).toBeNull();
  expect(state.checkCapture).not.toHaveBeenCalled();
  expect(screen.getByRole("button", { name: "Step 3 of 7: Target DB", current: "step" })).toBeTruthy();

  // 2. Deep-linking ?step=target opens #setup-target with bootstrap command & REFRAQ_MIRROR_TARGET
  const target = document.getElementById("setup-target");
  expect(target).toBeTruthy();
  expect(target?.textContent).toContain("docker compose run --rm --no-deps -e MIRROR_ADMIN_URL api");
  expect(target?.textContent).toContain("REFRAQ_MIRROR_TARGET");
  expect(document.getElementById("setup-source")).toBeNull();

  // 3. Navigating to gateway step via the ordered step navigation updates URL and validates gateway origin
  const gatewayStep = screen.getByRole("button", { name: /Gateway/i });
  fireEvent.click(gatewayStep);
  expect(screen.getByRole("button", { current: "step" })).toBe(gatewayStep);
  expect(state.replace).toHaveBeenCalledWith("/console/mirrors/setup?source_id=source-1&step=gateway");
  const gatewaySection = document.getElementById("setup-gateway");
  expect(gatewaySection).toBeTruthy();

  const origin = screen.getByLabelText("Signed evidence gateway origin");
  fireEvent.change(origin, { target: { value: "http://gateway.internal" } });
  expect(screen.getByText("Use an https origin with a host and no user, path, query, or fragment.")).toBeTruthy();
  expect(gatewaySection?.textContent).toContain("<GATEWAY_ORIGIN>");

  fireEvent.change(origin, { target: { value: "https://gateway.internal" } });
  await waitFor(() => expect(gatewaySection?.textContent).not.toContain("<GATEWAY_ORIGIN>"));
  expect(gatewaySection?.textContent).toContain("https://gateway.internal");
  expect(screen.queryByText("Use an https origin with a host and no user, path, query, or fragment.")).toBeNull();

  // 4. Navigating to config step shows live derived directory tree updating
  fireEvent.click(screen.getByRole("button", { name: /Runtime config/i }));
  expect(state.replace).toHaveBeenCalledWith("/console/mirrors/setup?source_id=source-1&step=config");
  const configSection = document.getElementById("setup-config");
  expect(configSection).toBeTruthy();
  expect(configSection?.textContent).toContain("<CONFIG_DIRECTORY>/");

  const configDirInput = screen.getByLabelText("Configuration directory");
  fireEvent.change(configDirInput, { target: { value: "/etc/refraq/capture" } });
  await waitFor(() => expect(configSection?.textContent).toContain("/etc/refraq/capture/"));
  expect(configSection?.textContent).toContain("runtime.json");

  // 5. Global instruction actions are absent on non-verify steps and available on verify step
  expect(screen.queryByRole("button", { name: "Preview instruction" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Copy instruction" })).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: /Verify/i }));
  expect(state.replace).toHaveBeenCalledWith("/console/mirrors/setup?source_id=source-1&step=verify");
  const verify = document.getElementById("setup-verify");
  expect(verify?.textContent).not.toMatch(/set (the write-only )?capture credential/i);
  expect(verify?.querySelector('a[href="/console/sources/source-1"]')).toBeNull();
  expect(verify?.querySelector('a[href="/console/catalog?source=source-1"]')).toBeTruthy();
  expect(verify?.querySelector('a[href="/console/mirrors/inventory?source_id=source-1"]')).toBeTruthy();
  expect(verify?.textContent).toContain(en["mirrorSetup.step.verify.body"]);

  fireEvent.click(screen.getByRole("button", { name: "Preview instruction" }));
  await waitFor(() => expect(screen.getByRole("dialog")).toBeTruthy());
  const copyButtons = screen.getAllByRole("button", { name: "Copy instruction" });
  fireEvent.click(copyButtons[copyButtons.length - 1]!);
  await waitFor(() => expect(state.copyText).toHaveBeenCalledTimes(1));
  expect(state.copyText.mock.calls[0]?.[0]).toContain("source-1");
  expect(state.copyText.mock.calls[0]?.[0]).toContain("https://gateway.internal");
  expect(state.copyText.mock.calls[0]?.[0]).toContain("In Catalog, turn synchronization on for each table you want to mirror.");
  expect(state.copyText.mock.calls[0]?.[0]).toContain(en["mirrorSetup.step.verify.body"]);
  expect(state.copyText.mock.calls[0]?.[0]).toContain(en["mirrorSetup.prerequisite.postgresql.wal_level"]);
  expect(state.copyText.mock.calls[0]?.[0]).not.toContain("On the Source, set the capture credential.");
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
  const manual = screen.getByRole("region", { name: en["mirrorSetup.source.manual"] });
  expect(within(manual).getAllByRole("listitem").map(item => item.textContent)).toEqual([
    en["mirrorSetup.prerequisite.mssql.engine_version"],
    en["mirrorSetup.prerequisite.mssql.retention"],
    en["mirrorSetup.prerequisite.mssql.signal_relation"],
  ]);
  expect(screen.queryByText(en["mirrorSetup.prerequisite.mssql.cdc_enabled"])).toBeNull();
  expect(screen.queryByText(en["mirrorSetup.prerequisite.mssql.agent_running"])).toBeNull();

  fireEvent.click(run);
  const report = await screen.findByRole("region", { name: en["sources.precheck.title"] });
  fireEvent.click(within(report).getByRole("button", { name: /Server and change log/ }));
  expect(within(report).getByText(en["sources.precheck.action.start_sql_agent"])).toBeTruthy();
  expect(within(report).getByText(en["sources.precheck.result.not_applicable"])).toBeTruthy();
  expect(screen.queryByText(en["mirrorSetup.prerequisite.mssql.agent_running"])).toBeNull();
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
  const requirements = screen.getByRole("region", { name: en["mirrorSetup.source.requirements"] });
  expect(within(requirements).getByText(en["mirrorSetup.prerequisite.postgresql.wal_level"])).toBeTruthy();
  expect(screen.queryByRole("button", { name: en["sources.precheck.check"] })).toBeNull();
  expect(screen.queryByRole("button", { name: "Set capture credential" })).toBeNull();
});
