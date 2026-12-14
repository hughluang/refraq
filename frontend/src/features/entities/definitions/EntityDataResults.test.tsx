/** @vitest-environment jsdom */

import { MantineProvider } from "@mantine/core";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { getDataRow, loadDataSchema } from "@/features/entities/definitions/accessApi";
import { EntityDataColumns, EntityDataResults } from "@/features/entities/definitions/EntityDataResults";
import type { DataSchema } from "@/features/entities/definitions/accessTypes";
import { useSessionStore, type CurrentUser } from "@/providers/session-store";
import { ApiError } from "@/lib/api";
import { copyText } from "@/lib/copy-text";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }) }));
vi.mock("@refinedev/core", () => ({ useTranslate: () => (key: string, values?: { field?: string }) => values?.field ? key + " " + values.field : key }));
vi.mock("@/features/entities/definitions/accessApi", () => ({ getDataRow: vi.fn(), loadDataSchema: vi.fn() }));
vi.mock("@/lib/copy-text", () => ({ copyText: vi.fn() }));
vi.mock("@/providers/notification-provider", () => ({ presentConsoleNotification: vi.fn() }));

const schema: DataSchema = {
  entity: { name: "Orders", table_name: "orders", writable: false },
  business_key: "sku",
  attributes: [{ name: "private_note", type: "text" }, { name: "sku", type: "string" }, { name: "payload", type: "json" }],
  withheld_field: "__withheld",
};
const row = { row_id: 17, sku: "ORDER-17", private_note: null, payload: { qty: 2 }, __withheld: ["private_note"] };
const props = {
  schema, rows: [row], tableName: "orders", narrow: { narrow: { type: "role", id: "operator" } },
  list: { page: 1, setPage: vi.fn(), pageSize: 50, total: 1, reload: vi.fn(), presentation: { state: "ready" as const, refreshing: false } },
  sort: null, visibleFields: null, onPageSize: vi.fn(), onSort: vi.fn(), onDetailError: vi.fn(),
};

beforeEach(() => {
  Object.defineProperty(window, "matchMedia", { configurable: true, value: (media: string) => ({
    media, matches: false, addEventListener() {}, removeEventListener() {},
  }) });
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
});

afterEach(() => { cleanup(); useSessionStore.setState({ user: null }); vi.resetAllMocks(); vi.unstubAllGlobals(); });

it("leads with the business key, sorts scalars, and falls back to row_id after hiding the key", () => {
  const view = render(<MantineProvider env="test"><EntityDataResults {...props} /></MantineProvider>);
  expect(screen.getAllByRole("columnheader")[0].textContent).toBe("sku");
  fireEvent.click(screen.getByRole("button", { name: "sku" }));
  expect(props.onSort).toHaveBeenCalledWith({ field: "sku", direction: "asc" });
  expect(within(screen.getByRole("columnheader", { name: "payload" })).queryByRole("button")).toBeNull();
  expect(screen.getByText('{"qty":2}')).toBeTruthy();
  expect(screen.getByText("entities.access.cell.withheld")).toBeTruthy();
  view.rerender(<MantineProvider env="test"><EntityDataResults {...props} visibleFields={["payload"]} /></MantineProvider>);
  expect(screen.getByRole("button", { name: "17" })).toBeTruthy();
  expect(screen.getAllByRole("columnheader")[0].textContent).toBe("row_id");
});

it("reads the whole record with the active narrow and copies only the presented value", async () => {
  vi.mocked(getDataRow).mockResolvedValue({ row: { ...row, private_note: "unavailable fixture", new_private_field: "unavailable extra" } });
  render(<MantineProvider env="test"><EntityDataResults {...props} visibleFields={["sku"]} /></MantineProvider>);
  fireEvent.click(screen.getByRole("button", { name: "ORDER-17" }));
  const drawer = within(await screen.findByRole("dialog"));
  expect(await drawer.findByText("payload")).toBeTruthy();
  expect(getDataRow).toHaveBeenCalledWith("orders", { row_id: 17, resolve_references: true, ...props.narrow });
  expect(drawer.getByText("entities.access.cell.withheld")).toBeTruthy();
  expect(drawer.queryByText(/unavailable/)).toBeNull();
  expect(drawer.queryByRole("button", { name: /copyValue private_note/ })).toBeNull();
  fireEvent.click(drawer.getByRole("button", { name: /copyValue payload/ }));
  expect(copyText).toHaveBeenCalledWith(JSON.stringify(row.payload, null, 2));
});

it("discards a detail response after close and asks the list to invalidate access on a denied get", async () => {
  let release!: (value: { row: typeof row }) => void;
  vi.mocked(getDataRow).mockReturnValueOnce(new Promise((resolve) => { release = resolve; }))
    .mockRejectedValueOnce(new ApiError(403, "AUTH_FORBIDDEN", "denied"));
  render(<MantineProvider env="test"><EntityDataResults {...props} /></MantineProvider>);
  fireEvent.click(screen.getByRole("button", { name: "ORDER-17" }));
  fireEvent.click(screen.getByRole("button", { name: "form.dialog.close" }));
  await act(async () => { release({ row }); });
  expect(screen.queryByRole("dialog")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "ORDER-17" }));
  await waitFor(() => expect(props.onDetailError).toHaveBeenCalledOnce());
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("opens an exact BIGINT row and preserves integer tokens and named keys in its JSON", async () => {
  const rowId = BigInt("9223372036854775807");
  const payload = { toString: "literal property", nested: [BigInt("9007199254740993")] };
  const record = { ...row, row_id: rowId, payload };
  vi.mocked(getDataRow).mockResolvedValue({ row: record });
  render(<MantineProvider env="test"><EntityDataResults {...props} rows={[record]} visibleFields={["payload"]} /></MantineProvider>);
  expect(screen.getByText('{"toString":"literal property","nested":[9007199254740993]}')).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "9223372036854775807" }));
  const drawer = within(await screen.findByRole("dialog"));
  await drawer.findByText("payload");
  expect(getDataRow).toHaveBeenCalledWith("orders", { row_id: rowId, resolve_references: true, ...props.narrow });
  fireEvent.click(drawer.getByRole("button", { name: /copyValue payload/ }));
  expect(copyText).toHaveBeenCalledWith('{\n  "toString": "literal property",\n  "nested": [\n    9007199254740993\n  ]\n}');
});

it("changes visibility without modifying the schema", () => {
  const onChange = vi.fn();
  render(<MantineProvider env="test"><EntityDataColumns schema={schema} visibleFields={null} onChange={onChange} /></MantineProvider>);
  fireEvent.click(screen.getByRole("button", { name: "entities.data.grid.columns" }));
  fireEvent.click(screen.getByRole("checkbox", { name: "sku" }));
  expect(onChange).toHaveBeenCalledWith(["private_note", "payload"]);
  fireEvent.change(screen.getByRole("textbox", { name: "entities.data.grid.findColumn" }), { target: { value: "pay" } });
  expect(screen.getAllByRole("checkbox")).toHaveLength(1);
});

it("renders resolved reference labels and supports chained perspective drill-through", async () => {
  const refSchema: DataSchema = {
    entity: { id: "ent_orders", name: "Orders", table_name: "orders", writable: false },
    business_key: "sku",
    title_attribute: "sku",
    attributes: [
      { name: "sku", type: "string" },
      {
        name: "locator_id",
        type: "reference",
        target: {
          entity_id: "ent_loc",
          name: "Locators",
          table_name: "locators",
          business_key: "code",
          title_attribute: "label",
        },
      },
      {
        name: "backup_locator_id",
        type: "reference",
        target: {
          entity_id: "ent_loc",
          name: "Locators",
          table_name: "locators",
          business_key: "code",
          title_attribute: "label",
        },
      },
    ],
    withheld_field: "__withheld",
  };
  const locSchema: DataSchema = {
    entity: { id: "ent_loc", name: "Locators", table_name: "locators", writable: false },
    business_key: "code",
    title_attribute: "label",
    attributes: [
      { name: "code", type: "string" },
      { name: "label", type: "string" },
    ],
    withheld_field: "__withheld",
  };
  const refRow = { row_id: 1, sku: "ORDER-1", locator_id: "LOC-01", backup_locator_id: "LOC-99", __withheld: [] };
  const references = {
    locators: {
      entity_id: "ent_loc",
      name: "Locators",
      table_name: "locators",
      business_key: "code",
      title_attribute: "label",
      available: true,
      resolved: [{ business_key: "LOC-01", row_id: 10, label: "Bin A1" }],
    },
  };
  vi.mocked(loadDataSchema).mockResolvedValue(locSchema);
  vi.mocked(getDataRow).mockResolvedValue({
    row: { row_id: 10, code: "LOC-01", label: "Bin A1", __withheld: [] },
  });

  render(
    <MantineProvider env="test">
      <EntityDataResults
        {...props}
        schema={refSchema}
        rows={[refRow]}
        references={references}
      />
    </MantineProvider>,
  );

  expect(screen.getByText("Bin A1")).toBeTruthy();
  expect(screen.queryByText("LOC-01")).toBeNull();
  expect(screen.getByRole("button", { name: /Bin A1/ }).getAttribute("title")).toContain("LOC-01");
  expect(screen.getByText("LOC-99")).toBeTruthy();
  expect(screen.getByText("entities.access.cell.inaccessibleRecord")).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: /Bin A1/ }));
  const drawer = within(await screen.findByRole("dialog"));
  expect(await drawer.findByText("code")).toBeTruthy();
  expect(loadDataSchema).toHaveBeenCalledWith("locators", props.narrow);
  expect(getDataRow).toHaveBeenCalledWith("locators", {
    ...props.narrow,
    row_id: 10,
    resolve_references: true,
  });
});

it("keeps a resolved reference key in the drawer tooltip and copy without showing it inline", async () => {
  const refSchema: DataSchema = {
    entity: { id: "ent_orders", name: "Orders", table_name: "orders", writable: false },
    business_key: "sku",
    title_attribute: "sku",
    attributes: [
      { name: "sku", type: "string" },
      {
        name: "locator_id",
        type: "reference",
        target: {
          entity_id: "ent_loc",
          name: "Locators",
          table_name: "locators",
          business_key: "code",
          title_attribute: "label",
        },
      },
    ],
    withheld_field: "__withheld",
  };
  const refRow = { row_id: 1, sku: "ORDER-1", locator_id: "LOC-01", __withheld: [] };
  const references = {
    locators: {
      entity_id: "ent_loc",
      name: "Locators",
      table_name: "locators",
      business_key: "code",
      title_attribute: "label",
      available: true,
      resolved: [{ business_key: "LOC-01", row_id: 10, label: "Bin A1" }],
    },
  };
  vi.mocked(getDataRow).mockResolvedValue({ row: refRow, references });

  render(
    <MantineProvider env="test">
      <EntityDataResults {...props} schema={refSchema} rows={[refRow]} references={references} />
    </MantineProvider>,
  );

  fireEvent.click(screen.getByRole("button", { name: "ORDER-1" }));
  const drawer = within(await screen.findByRole("dialog"));
  const link = await drawer.findByRole("button", { name: /Bin A1/ });
  expect(link.textContent).toContain("Bin A1");
  expect(link.textContent).not.toContain("LOC-01");
  expect(link.getAttribute("title")).toBe("Bin A1 · LOC-01 (Locators)");
  expect(drawer.queryByText("LOC-01")).toBeNull();
  fireEvent.click(drawer.getByRole("button", { name: /copyValue locator_id/ }));
  expect(copyText).toHaveBeenCalledWith("LOC-01");
});

it("shows a dictionary label without the stored code and keeps the code on hover and copy", async () => {
  const dictSchema: DataSchema = {
    entity: { name: "Orders", table_name: "orders", writable: false },
    business_key: "sku",
    attributes: [
      { name: "sku", type: "string" },
      {
        name: "channel",
        type: "dictionary",
        codes: [{ code: "national_exam", label: "National exam", writable: true }],
      },
    ],
    withheld_field: "__withheld",
  };
  const dictRow = { row_id: 3, sku: "ORDER-3", channel: "national_exam", __withheld: [] };
  vi.mocked(getDataRow).mockResolvedValue({ row: dictRow });

  render(
    <MantineProvider env="test">
      <EntityDataResults {...props} schema={dictSchema} rows={[dictRow]} />
    </MantineProvider>,
  );

  const cell = screen.getByTitle("National exam (national_exam)");
  expect(cell.textContent).toBe("National exam");
  expect(screen.queryByText("national_exam")).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "ORDER-3" }));
  const drawer = within(await screen.findByRole("dialog"));
  const drawerLabel = await drawer.findByTitle("National exam (national_exam)");
  expect(drawerLabel.textContent).toBe("National exam");
  expect(drawer.queryByText("national_exam")).toBeNull();
  fireEvent.click(drawer.getByRole("button", { name: /copyValue channel/ }));
  expect(copyText).toHaveBeenCalledWith("national_exam");
});

it("uses the detail response for user labels and copies the original user ID", async () => {
  useSessionStore.setState({ user: { id: "viewer", permissions: ["users:read"] } as CurrentUser });
  vi.stubGlobal("fetch", async () => Response.json({
    items: [{ id: "user_A", display_name: "Lee", account: "ec002" }],
  }));
  const page = { ...schema, attributes: [{ name: "owner", type: "user" }] };
  vi.mocked(getDataRow).mockResolvedValue({
    row: { row_id: 17, owner: "user_A" }, clear_user_fields: ["owner"],
  });
  render(<MantineProvider env="test"><EntityDataResults {...props} schema={page} /></MantineProvider>);
  fireEvent.click(screen.getByRole("button", { name: "17" }));
  const detail = within(await screen.findByRole("dialog"));
  expect(await detail.findByText("Lee (ec002)")).toBeTruthy();
  expect(getDataRow).toHaveBeenCalledWith("orders", expect.objectContaining({ include_clear_user_fields: true }));
  fireEvent.click(detail.getByRole("button", { name: "entities.data.grid.copyValue owner" }));
  expect(copyText).toHaveBeenCalledWith("user_A");
});

it("refreshes an open detail when the viewer gains directory access", async () => {
  useSessionStore.setState({ user: { id: "viewer", permissions: [] } as CurrentUser });
  const page = { ...schema, attributes: [{ name: "owner", type: "user" }] };
  const fetchLabels = vi.fn(async () => Response.json({
    items: [{ id: "user_B", display_name: "Lee", account: "ec002" }],
  }));
  vi.stubGlobal("fetch", fetchLabels);
  vi.mocked(getDataRow)
    .mockResolvedValueOnce({ row: { row_id: 17, owner: "user_A" } })
    .mockResolvedValueOnce({ row: { row_id: 17, owner: "user_B" }, clear_user_fields: ["owner"] });
  render(<MantineProvider env="test"><EntityDataResults {...props} schema={page} /></MantineProvider>);
  fireEvent.click(screen.getByRole("button", { name: "17" }));
  expect(await screen.findByText("user_A")).toBeTruthy();
  expect(fetchLabels).not.toHaveBeenCalled();
  act(() => useSessionStore.setState({ user: { id: "viewer", permissions: ["users:read"] } as CurrentUser }));
  expect(await screen.findByText("Lee (ec002)")).toBeTruthy();
  expect(getDataRow).toHaveBeenLastCalledWith("orders", expect.objectContaining({ include_clear_user_fields: true }));
  expect(fetchLabels).toHaveBeenCalledWith(expect.anything(), expect.objectContaining({ body: '{"ids":["user_B"]}' }));
});

it("batches distinct users and ignores late labels for a previous page", async () => {
  useSessionStore.setState({ user: { id: "viewer", permissions: ["users:read"] } as CurrentUser });
  const requests: string[][] = [];
  let finish!: (response: Response) => void;
  const pending = new Promise<Response>(resolve => { finish = resolve; });
  vi.stubGlobal("fetch", async (_path: string, init: RequestInit) => {
    const ids = JSON.parse(String(init.body)).ids as string[];
    requests.push(ids);
    if (requests.length === 1) return pending;
    if (requests.length === 2) return Response.json({ items: [] });
    return Response.json({ items: [{ id: "usr_0", display_name: "Current", account: "ops" }] });
  });
  const pageSchema: DataSchema = { ...schema, attributes: [{ name: "owner", type: "user" }] };
  const page = (size: number) => (
    <MantineProvider env="test">
      <EntityDataResults {...props} schema={pageSchema} clearUserFields={["owner"]}
        rows={Array.from({ length: size }, (_, i) => ({ row_id: i + 1, owner: "usr_" + (i % 201) }))} />
    </MantineProvider>
  );
  const view = render(page(202));
  await waitFor(() => expect(requests.map(ids => ids.length)).toEqual([200, 1]));
  expect(requests[1]).toEqual(["usr_200"]);
  expect(screen.getByText("usr_200")).toBeTruthy();
  view.rerender(page(1));
  expect(await screen.findByText("Current (ops)")).toBeTruthy();
  await act(async () => {
    finish(Response.json({ items: [{ id: "usr_0", display_name: "Previous", account: "old" }] }));
    await pending;
  });
  expect(screen.queryByText("Previous (old)")).toBeNull();
  expect(screen.getByText("Current (ops)")).toBeTruthy();
});
