/** @vitest-environment jsdom */
import { renderHook } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { useEntityValuePresentation } from "./entityValuePresentation";
import type { DataAttribute, PreviewRow } from "./accessTypes";

vi.mock("@refinedev/core", () => ({ useTranslate: () => (key: string) => key }));

const department: DataAttribute = {
  name: "dept",
  type: "reference",
  target: { entity_id: "D", table_name: "departments", business_key: "code" },
};
const schema = { attributes: [department], withheld_field: "__withheld" };

it("uses the same title and exact key for both surfaces and only links from data", () => {
  const key = BigInt("9223372036854775807");
  const row: PreviewRow = {
    dept: key,
    __references: { dept: { status: "resolved", label: "Research" } },
  };
  const data = renderHook(() =>
    useEntityValuePresentation({
      kind: "data",
      schema,
      rows: [row],
      references: {
        departments: {
          ...department.target!,
          title_attribute: "name",
          name: "Departments",
          available: true,
          resolved: [{ business_key: key, label: "Research", row_id: 45 }],
        },
      },
    }),
  ).result.current.cell(row, department);
  const preview = renderHook(() =>
    useEntityValuePresentation({
      kind: "preview",
      schema,
      rows: [row],
    }),
  ).result.current.cell(row, department);
  expect(data.link?.locator).toEqual({ row_id: 45 });
  expect(preview.link).toBeUndefined();
  expect(preview).toMatchObject({ text: "Research", stored: String(key), hint: data.hint });
});

it("keeps preview titles local to the authorized cell and distinguishes empty values", () => {
  const rows: PreviewRow[] = [
    { dept: "A", __references: { dept: { status: "resolved", label: "Research" } } },
    { dept: "A", __references: {} },
    { dept: "A", __withheld: ["dept"], __references: { dept: { status: "resolved", label: "Research" } } },
    { dept: "A", __references: { dept: { status: "inaccessible" } } },
    { dept: "A", __references: { dept: { status: "unavailable" } } },
    { dept: null },
    { dept: "" },
  ];
  const { cell } = renderHook(() => useEntityValuePresentation({ kind: "preview", schema, rows })).result.current;
  expect(rows.map((row) => cell(row, department).text)).toEqual([
    "Research",
    "A",
    "entities.access.cell.withheld",
    "A",
    "A",
    "NULL",
    "entities.data.grid.emptyString",
  ]);
  expect(cell(rows[2], department).stored).toBeUndefined();
  expect(cell(rows[3], department).status).toBe("inaccessible");
  expect(cell(rows[4], department).status).toBe("unavailable");
});
