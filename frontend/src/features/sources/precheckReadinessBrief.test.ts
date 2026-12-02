import { describe, expect, it } from "vitest";

import en from "@/locales/en-US/common.json";
import {
  buildPrecheckReadinessBrief,
  hasPrecheckFailures,
  precheckConstraintKey,
} from "@/features/sources/precheckReadinessBrief";
import type { CaptureCheckResult } from "@/features/sources/types";

const copy = en as Record<string, string>;

function translate(key: string, options?: Record<string, unknown>): string {
  let template = copy[key] ?? key;
  if (options) {
    for (const [name, value] of Object.entries(options)) {
      template = template.replaceAll(`{{${name}}}`, String(value));
    }
  }
  return template;
}

describe("precheckReadinessBrief", () => {
  it("detects failures across items and tables", () => {
    expect(hasPrecheckFailures([
      { key: "connectivity", status: "pass", items: [{ key: "endpoint_connection", result: "pass" }] },
    ])).toBe(false);

    expect(hasPrecheckFailures([
      { key: "connectivity", status: "pass", items: [{ key: "endpoint_connection", result: "pass" }] },
      { key: "changelog", status: "fail", items: [{ key: "cdc_enabled", result: "fail" }] },
    ])).toBe(true);
  });

  it("maps engine-specific constraints only for applicable items", () => {
    expect(precheckConstraintKey("postgresql", { key: "publications", action: "configure_publication" })).toBe(
      "pg_publication_contract",
    );
    expect(precheckConstraintKey("mssql", { key: "cdc_jobs_readable", action: "grant_cdc_jobs" })).toBe(
      "mssql_cdc_jobs",
    );
    expect(precheckConstraintKey("mssql", { key: "edition", action: "edition_unsupported" })).toBeNull();
  });

  it("builds a secret-free readiness specification with root failures, tables, and blocked summary", () => {
    const result: CaptureCheckResult = {
      ok: true,
      advisory: true,
      credential: "access",
      engine: "mssql",
      stages: [
        {
          key: "connectivity",
          status: "pass",
          items: [
            { key: "endpoint_connection", result: "pass" },
            { key: "catalog_scope", result: "pass", observed: "dbo" },
          ],
        },
        {
          key: "changelog",
          status: "fail",
          items: [
            { key: "engine_version", result: "not_applicable", observed: "16.0.1000.6" },
            { key: "edition", result: "pass", observed: "Enterprise Edition" },
            { key: "cdc_enabled", result: "fail", expected: "enabled", observed: "0", action: "enable_database_cdc" },
            { key: "retention", result: "blocked", blocked_by: "cdc_enabled" },
          ],
        },
        {
          key: "privileges",
          status: "blocked",
          blocked_by: "cdc_enabled",
          items: [
            { key: "view_server_state", result: "pass" },
            { key: "cdc_jobs_readable", result: "blocked", blocked_by: "cdc_enabled" },
          ],
        },
        {
          key: "tables",
          status: "fail",
          items: [],
          tables: {
            total: 2,
            truncated: false,
            limit: 200,
            items: [
              { name: "dbo.secret", result: "fail", cause: "permission", observed: "select=0" },
              { name: "dbo.orders", result: "blocked", cause: "schema", blocked_by: "cdc_enabled" },
            ],
          },
        },
      ],
    };

    const brief = buildPrecheckReadinessBrief(translate, {
      result,
      engine: "mssql",
      sourceId: "src_1",
      sourceName: "ERP Prod",
      endpointAccess: {
        host: "db.internal",
        port: 1433,
        database: "erp",
        schema: "dbo",
        username: "secret-user-must-not-appear",
        password: "secret-password-must-not-appear",
      },
    });

    expect(brief).toContain("ERP Prod (src_1)");
    expect(brief).toContain("db.internal:1433 · database=erp · schema=dbo");
    expect(brief).not.toContain("secret-user-must-not-appear");
    expect(brief).not.toContain("secret-password-must-not-appear");
    expect(brief).toContain("Server version: 16.0.1000.6");
    expect(brief).toContain("Database CDC: Enable CDC for the database | Expected: enabled | Observed: 0");
    expect(brief).toContain("Read permission (1): dbo.secret");
    expect(brief).toContain("CDC job catalog (Blocked by Database CDC)");
    expect(brief).toContain("1 tables blocked by upstream prerequisite failures");
  });
});
