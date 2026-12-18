import { describe, it, expect } from "vitest";
import {
  writeInputs,
  columnMapping,
  sampleColumns,
  possibleTypeMismatch,
} from "./writeSource";

describe("Write Source", () => {
  const columns = [
    { name: "id", type: "integer" },
    { name: "amount", type: "decimal" },
  ];
  it("offers upstream datasets and row arrays as editable expressions", () => {
    const dataset = { dataset_id: "ds", count: 2, columns };
    const options = writeInputs({
      context: { channel: null, platform: null, run: null },
      nodes: [
        {
          ref: "query",
          name: "Query",
          schema: null,
          sample: { dataset, rows: [{ id: 1 }], values: [1, 2], count: 1 },
        },
        { ref: "result", name: "Result", schema: null, sample: dataset },
      ],
    });
    expect(options.map((o) => o.value)).toEqual([
      "{{ self.query.output.dataset }}",
      "{{ self.query.output.rows }}",
      "{{ self.result.output }}",
    ]);
    expect(sampleColumns(options[0].sample)).toEqual(columns);
    expect(sampleColumns(options[1].sample)).toEqual([{ name: "id", type: "" }]);
    expect(options[2].sample).toBe(dataset);
  });
  it("keeps unmatched and duplicate keys editable without previewing a partial table", () => {
    for (const key of ["id", "missing"]) {
      const mapping = [{ key: "id", column: "first" }, { key, column: "other" }];
      const { rows, projected } = columnMapping(columns, mapping, true);
      expect(rows[0].column).toBe("first");
      expect(rows[2]).toMatchObject({ manual: true, index: 1, column: "other" });
      expect(projected).toEqual([]);
    }
  });
  it("distinguishes renaming from explicit inclusion on schema changes", () => {
    const mapping = [{ key: "amount", column: "total" }];
    const all = columnMapping(columns, mapping, false);
    const selected = columnMapping(columns, mapping, true);
    expect(all.projected.map((c) => c.name)).toEqual(["id", "total"]);
    expect(selected.projected).toEqual([{ name: "total", type: "decimal" }]);
    expect(selected.rows.map((r) => r.checked)).toEqual([false, true]);
    expect(columnMapping([], mapping, true).rows[0]).toMatchObject({ manual: true, index: 0 });
    expect(possibleTypeMismatch("string", "DECIMAL(9,2)")).toBe(true);
    expect(possibleTypeMismatch("integer", "BIGINT")).toBe(false);
  });
});
