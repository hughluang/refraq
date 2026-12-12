import { describe, expect, it } from "vitest";

import {
  SchemaCache,
  dictionaryCodeLabel,
  presentReferenceCell,
  referenceKeyToken,
} from "@/features/entities/definitions/referencePresentation";
import type { DataAttribute, DataReferenceMap, DataSchema } from "@/features/entities/definitions/accessTypes";

describe("referenceKeyToken", () => {
  it("separates string and integer/bigint tokens without precision loss", () => {
    expect(referenceKeyToken("10042")).toBe("s:10042");
    expect(referenceKeyToken(10042)).toBe("i:10042");
    expect(referenceKeyToken(BigInt("9223372036854775807"))).toBe(
      "i:9223372036854775807",
    );
    expect(referenceKeyToken("")).toBeNull();
    expect(referenceKeyToken(null)).toBeNull();
  });
});

describe("presentReferenceCell", () => {
  const attr: DataAttribute = {
    name: "locator_id",
    type: "reference",
    target: {
      entity_id: "ent_loc",
      name: "WMS Locator",
      table_name: "dim_wms_locator",
      business_key: "locator_id",
      title_attribute: "locator_code",
    },
    presentation: {
      row_varying: false,
      may_be_withheld: false,
      levels: [{ key: "clear", mode: "clear" }],
    },
  };

  const refs: DataReferenceMap = {
    dim_wms_locator: {
      entity_id: "ent_loc",
      name: "WMS Locator",
      table_name: "dim_wms_locator",
      business_key: "locator_id",
      title_attribute: "locator_code",
      available: true,
      resolved: [
        { business_key: BigInt("9007199254740993"), row_id: 5, label: "A-01-02" },
        { business_key: 42, row_id: 6, label: "42" },
      ],
    },
  };

  it("renders title + key for resolved references and omits redundant title when equal to key", () => {
    const resolved = presentReferenceCell({
      attribute: attr,
      value: BigInt("9007199254740993"),
      references: refs,
    });
    expect(resolved?.kind).toBe("resolved");
    if (resolved?.kind === "resolved") {
      expect(resolved.titleText).toBe("A-01-02");
      expect(resolved.keyText).toBe("9007199254740993");
    }

    const sameAsKey = presentReferenceCell({
      attribute: attr,
      value: 42,
      references: refs,
    });
    expect(sameAsKey?.kind).toBe("resolved");
    if (sameAsKey?.kind === "resolved") {
      expect(sameAsKey.titleText).toBeNull();
      expect(sameAsKey.keyText).toBe("42");
    }
  });

  it("marks unmatched keys as inaccessible when target is available and unmasked", () => {
    const missing = presentReferenceCell({
      attribute: attr,
      value: 999,
      references: refs,
    });
    expect(missing).toEqual({
      kind: "inaccessible",
      keyText: "999",
      targetName: "WMS Locator",
    });
  });

  it("falls back to non-clickable raw when target is unavailable or source column is masked", () => {
    const unavailable = presentReferenceCell({
      attribute: attr,
      value: 10,
      references: {
        dim_wms_locator: { ...refs.dim_wms_locator, available: false, resolved: [] },
      },
    });
    expect(unavailable).toMatchObject({ kind: "raw", keyText: "10", clickable: false });

    const maskedAttr: DataAttribute = {
      ...attr,
      presentation: {
        row_varying: false,
        may_be_withheld: false,
        levels: [{ key: "hash", mode: { type: "hash" } }],
      },
    };
    const masked = presentReferenceCell({
      attribute: maskedAttr,
      value: "abcd",
      references: refs,
    });
    expect(masked).toMatchObject({ kind: "raw", keyText: "abcd", clickable: false });
  });
});

describe("dictionaryCodeLabel and SchemaCache", () => {
  it("resolves dictionary code labels and evicts LRU schema entries", () => {
    const dictAttr: DataAttribute = {
      name: "status",
      type: "dictionary",
      codes: [{ code: "OPEN", label: "Open", writable: true }],
    };
    expect(dictionaryCodeLabel(dictAttr, "OPEN")).toEqual({ code: "OPEN", label: "Open" });
    expect(dictionaryCodeLabel(dictAttr, "UNKNOWN")).toBeNull();

    const cache = new SchemaCache(2);
    const s = (name: string): DataSchema => ({
      entity: { name, table_name: name, writable: false },
      attributes: [],
      withheld_field: null,
      business_key: null,
    });
    cache.set("scope", "a", s("a"));
    cache.set("scope", "b", s("b"));
    expect(cache.get("scope", "a")?.entity.name).toBe("a");
    cache.set("scope", "c", s("c"));
    expect(cache.get("scope", "b")).toBeUndefined();
    expect(cache.get("scope", "a")?.entity.name).toBe("a");
    expect(cache.get("scope", "c")?.entity.name).toBe("c");
  });
});
