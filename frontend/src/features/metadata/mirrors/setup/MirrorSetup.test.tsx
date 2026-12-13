/** @vitest-environment jsdom */
import { createElement, forwardRef, type ComponentProps, type ReactNode } from "react";
import { MantineProvider } from "@mantine/core";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import en from "@/locales/en-US/common.json";
import { MirrorSetup } from "./MirrorSetup";
import type { SetupGuide } from "./setupModel";

const location = vi.hoisted(() => ({ pathname: "/console/mirrors/setup", search: "source_id=source-1&step=target" }));
const state = vi.hoisted(() => ({
  guide: vi.fn(),
  source: vi.fn(),
  inventory: vi.fn(),
  checkCapture: vi.fn(),
  patchSource: vi.fn(),
  canWrite: true,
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
vi.mock("@/lib/copy-text", () => ({ copyText: state.copyText }));
vi.mock("../api", () => ({ getMirrorSetup: state.guide, listMirrorInventory: state.inventory, listFleetSources: vi.fn() }));
vi.mock("@/features/metadata/sources/api/sources", () => ({
  getSource: state.source,
  listSources: vi.fn().mockResolvedValue({ items: [], total: 0 }),
  checkCapture: state.checkCapture,
  patchSource: state.patchSource,
}));

const guide: SetupGuide = {
  connector_version: "3.7.1.Final",
  compose_service: "api",
  site_inputs: [
    { token: "GATEWAY_ORIGIN", kind: "https_origin" },
    { token: "CONFIG_DIRECTORY", kind: "directory" },
  ],
  steps: ["source", "transport", "target", "gateway", "config", "runtime", "verify"],
  bounds: { poll_interval_seconds_max: 3600, sources_max: 100, timeout_seconds_max: 120, max_response_bytes_max: 1048576, readiness_max_age_seconds: 3600 },
  patterns: { connector_name: "[A-Za-z0-9_-]{1,128}", topic_prefix: "[A-Za-z0-9._-]{1,200}", bootstrap_servers: "[A-Za-z0-9.-]+:[0-9]{1,5}" },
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
  gateway: { paths: ["/v1/capture/observations"], optional_paths: ["/v1/capture/diagnostics"], connect_paths: [], required_checks: ["profile_qualified"], signing_trust_keys: [], snapshot_observer_keys: [] },
  transport: { tls_keys: ["origin"], data_partition: 0 },
  deployment_owned: ["delivery_settings_file"],
  engines: [{
    code: "postgresql", profile_key: "postgresql_profile", prerequisites: ["wal_level"], snapshot_prerequisite: "signal_relation",
    source_entry: {
      source_id: "<SOURCE_ID>",
      signals_tls: { origin: "<GATEWAY_ORIGIN>" },
      postgresql_profile: { scope: { host: "<HOST>", port: "<PORT>", database: "<DATABASE>", tables: ["<QUALIFIED_TABLE>"], username: "<USERNAME>" }, tls: {} },
    },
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

it("renders the component map, navigates setup steps, updates previews, and copies the instruction", async () => {
  renderSetup();

  // 1. Source overview renders endpoint & table without leaking username
  expect((await screen.findAllByText(/db\.example:5432\/app/)).length).toBeGreaterThan(0);
  expect(screen.getAllByText(/public\.orders/).length).toBeGreaterThan(0);
  expect(document.body.textContent).not.toContain("secretuser");
  expect(screen.queryByRole("button", { name: "Find Source" })).toBeNull();
  expect(state.checkCapture).not.toHaveBeenCalled();
  expect(screen.getByText("Source DB")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Source DB" })).toBeNull();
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

it("runs Capture Precheck inline in the Source step without leaving the page", async () => {
  location.search = "source_id=source-1&step=source";
  state.checkCapture.mockResolvedValue(precheckPass);
  renderSetup();

  const checkBtn = await screen.findByRole("button", { name: "Check capture conditions" });
  expect(screen.queryByRole("link", { name: "Open Source precheck" })).toBeNull();
  expect(state.checkCapture).not.toHaveBeenCalled();

  fireEvent.click(checkBtn);
  await waitFor(() => expect(state.checkCapture).toHaveBeenCalledWith("source-1", {}));
  expect(await screen.findByText(/1\. Connection and scope/)).toBeTruthy();
  expect(screen.getByLabelText("Capture credential")).toBeTruthy();
  expect(screen.getByLabelText("Source capture precheck")).toBeTruthy();
  expect(screen.getByText("4 passed")).toBeTruthy();
  expect(screen.queryByRole("button", { name: en["sources.precheck.brief.copy"] })).toBeNull();
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("discards the report when Source write permission is lost", async () => {
  location.search = "source_id=source-1&step=source";
  state.checkCapture.mockResolvedValue(precheckPass);
  const { rerender } = renderSetup({ capture_credential_set: true });
  fireEvent.click(await screen.findByRole("button", { name: "Check capture conditions" }));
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

  fireEvent.click(await screen.findByRole("button", { name: "Check capture conditions" }));
  fireEvent.click(screen.getByRole("button", { name: "Set capture credential" }));
  const check = screen.getByRole("button", { name: "Check with this login" });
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

  fireEvent.click(screen.getByRole("button", { name: "Check with this login" }));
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

  expect(await screen.findByText("Source write permission is required to update this credential.")).toBeTruthy();
  expect(screen.getByText("Source write permission is required to run Capture Precheck.")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Check capture conditions" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Set capture credential" })).toBeNull();
});
