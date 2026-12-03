import { describe, expect, it } from "vitest";

import {
  getPrecheckRemediation,
  getTableCauseRemediationKey,
} from "@/features/sources/precheckRemediation";

describe("precheckRemediation", () => {
  it("returns engine-specific remediation with sanitized scope identifiers", () => {
    const pg = getPrecheckRemediation(
      "postgresql",
      { key: "publications", action: "create_publication" },
      { schema: "sales", username: "secret_user", password: "secret_password" },
    );
    expect(pg?.stepsKey).toBe("sources.precheck.remediation.pg.publication.steps");
    expect(pg?.snippet).toContain("sales.<TABLE_1>");
    expect(pg?.snippet).not.toContain("secret_user");
    expect(pg?.snippet).not.toContain("secret_password");

    const mssql = getPrecheckRemediation(
      "mssql",
      { key: "cdc_enabled", action: "enable_database_cdc" },
      { database: "erp" },
    );
    expect(mssql?.snippet).toContain("USE [erp];");
    expect(mssql?.snippet).toContain("EXEC sys.sp_cdc_enable_db;");

    const mysql = getPrecheckRemediation(
      "mysql",
      { key: "binlog_enabled", action: "enable_binlog" },
      { database: "orders" },
    );
    expect(mysql?.snippet).toContain("binlog_format = ROW");

    const oracle = getPrecheckRemediation(
      "oracle",
      { key: "privileges", action: "grant_mining" },
      { owner: "erp_owner" },
    );
    expect(oracle?.snippet).toContain("GRANT SELECT ON ERP_OWNER.<TABLE>");
  });

  it("falls back to placeholders when scope identifiers are unsafe or missing", () => {
    const pg = getPrecheckRemediation(
      "postgresql",
      { key: "publications", action: "configure_publication" },
      { schema: "public; DROP TABLE users;" },
    );
    expect(pg?.snippet).toContain("<SCHEMA>.<TABLE_1>");
    expect(pg?.snippet).not.toContain("DROP TABLE");
  });

  it("handles common actions and table cause remediation keys", () => {
    expect(getPrecheckRemediation("postgresql", { key: "endpoint_connection", action: "connect_failed" }))
      .toEqual({ stepsKey: "sources.precheck.remediation.common.connect_failed.steps" });
    expect(getPrecheckRemediation("mssql", { key: "edition", action: "edition_unsupported" }))
      .toEqual({ stepsKey: "sources.precheck.remediation.mssql.edition_unsupported.steps" });
    expect(getPrecheckRemediation("postgresql", { key: "wal_level", action: null })).toBeNull();

    const agentUnread = getPrecheckRemediation(
      "mssql",
      { key: "agent_running", action: "catalog_unreadable" },
    );
    expect(agentUnread?.stepsKey).toBe("sources.precheck.remediation.mssql.agent_unreadable.steps");
    expect(agentUnread?.snippet).toContain("GRANT VIEW SERVER STATE TO [<CAPTURE_LOGIN>]");
    expect(agentUnread?.snippet).toContain("UPPER(filename) LIKE '%SQLAGENT%'");

    const agentStopped = getPrecheckRemediation(
      "mssql",
      { key: "agent_running", action: "start_sql_agent" },
    );
    expect(agentStopped?.snippet).toContain("net start SQLSERVERAGENT");
    expect(agentStopped?.snippet).toContain("mssql-server-agent");

    expect(getPrecheckRemediation("mssql", { key: "engine_version", action: "catalog_unreadable" }))
      .toEqual({ stepsKey: "sources.precheck.remediation.common.catalog_unreadable.steps" });

    expect(getTableCauseRemediationKey("postgresql", "permission"))
      .toBe("sources.precheck.remediation.table.permission");
    expect(getTableCauseRemediationKey("postgresql", "schema"))
      .toBe("sources.precheck.remediation.table.schema_pg");
    expect(getTableCauseRemediationKey("mssql", "schema"))
      .toBe("sources.precheck.remediation.table.schema_mssql");
    expect(getTableCauseRemediationKey("oracle", "schema"))
      .toBe("sources.precheck.remediation.table.schema_oracle");
    expect(getTableCauseRemediationKey("postgresql", null)).toBeNull();
  });
});
