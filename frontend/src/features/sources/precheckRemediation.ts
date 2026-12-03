import type { CaptureCheckItem, CaptureCheckTable, SourceAccess } from "@/features/sources/types";

export type PrecheckRemediation = {
  stepsKey: string;
  noteKey?: string;
  snippet?: string;
};

const SAFE_IDENT = /^[A-Za-z0-9_$#@-]{1,128}$/;

function safeScopeIdent(access: SourceAccess | null | undefined, key: string, fallback: string): string {
  if (!access) return fallback;
  const raw = access[key];
  if (typeof raw !== "string") return fallback;
  const trimmed = raw.trim();
  if (!trimmed || !SAFE_IDENT.test(trimmed)) return fallback;
  return trimmed;
}

function commonRemediation(action: string): PrecheckRemediation | null {
  switch (action) {
    case "connect_failed":
      return { stepsKey: "sources.precheck.remediation.common.connect_failed.steps" };
    case "connect_timed_out":
      return { stepsKey: "sources.precheck.remediation.common.connect_timed_out.steps" };
    case "scope_missing":
      return { stepsKey: "sources.precheck.remediation.common.scope_missing.steps" };
    case "catalog_unreadable":
      return { stepsKey: "sources.precheck.remediation.common.catalog_unreadable.steps" };
    case "table_list_unreadable":
      return { stepsKey: "sources.precheck.remediation.common.table_list_unreadable.steps" };
    case "check_timed_out":
      return { stepsKey: "sources.precheck.remediation.common.check_timed_out.steps" };
    default:
      return null;
  }
}

export function getPrecheckRemediation(
  engine: string,
  item: Pick<CaptureCheckItem, "key" | "action">,
  endpointAccess?: SourceAccess | null,
): PrecheckRemediation | null {
  const action = item.action ?? "";
  if (!action) return null;

  const database = safeScopeIdent(endpointAccess, "database", "<DATABASE>");
  const schema = safeScopeIdent(endpointAccess, "schema", "<SCHEMA>");
  const owner = safeScopeIdent(endpointAccess, "owner", "<OWNER>").toUpperCase();

  if (engine === "postgresql") {
    switch (action) {
      case "set_wal_level":
        return {
          stepsKey: "sources.precheck.remediation.pg.set_wal_level.steps",
          noteKey: "sources.precheck.remediation.pg.set_wal_level.note",
          snippet: "ALTER SYSTEM SET wal_level = 'logical';\n-- Restart PostgreSQL for wal_level to take effect.",
        };
      case "create_publication":
      case "configure_publication":
        return {
          stepsKey: "sources.precheck.remediation.pg.publication.steps",
          snippet: `CREATE PUBLICATION <PUBLICATION_NAME>\n  FOR TABLE ${schema}.<TABLE_1>, ${schema}.<TABLE_2>\n  WITH (publish = 'insert, update, delete, truncate');`,
        };
      case "grant_replication":
        return {
          stepsKey: "sources.precheck.remediation.pg.grant_replication.steps",
          snippet: `ALTER ROLE <CAPTURE_ROLE> WITH REPLICATION;\nGRANT USAGE ON SCHEMA ${schema} TO <CAPTURE_ROLE>;\nGRANT SELECT ON ALL TABLES IN SCHEMA ${schema} TO <CAPTURE_ROLE>;`,
        };
      case "reject_superuser":
        return {
          stepsKey: "sources.precheck.remediation.pg.reject_superuser.steps",
          snippet: `CREATE ROLE <CAPTURE_ROLE> WITH LOGIN REPLICATION PASSWORD '<STRONG_PASSWORD>';\nGRANT USAGE ON SCHEMA ${schema} TO <CAPTURE_ROLE>;\nGRANT SELECT ON ALL TABLES IN SCHEMA ${schema} TO <CAPTURE_ROLE>;`,
        };
      default:
        break;
    }
  }

  if (engine === "mysql") {
    switch (action) {
      case "enable_binlog":
        return {
          stepsKey: "sources.precheck.remediation.mysql.enable_binlog.steps",
          noteKey: "sources.precheck.remediation.mysql.enable_binlog.note",
          snippet: "[mysqld]\nserver-id = 1\nlog_bin = mysql-bin\nbinlog_format = ROW\nbinlog_row_image = FULL\nbinlog_expire_logs_seconds = 259200",
        };
      case "set_row_format":
        return {
          stepsKey: "sources.precheck.remediation.mysql.set_row_format.steps",
          snippet: "SET GLOBAL binlog_format = 'ROW';\n-- Also persist binlog_format = ROW in my.cnf or parameter group.",
        };
      case "set_full_row_image":
        return {
          stepsKey: "sources.precheck.remediation.mysql.set_full_row_image.steps",
          snippet: "SET GLOBAL binlog_row_image = 'FULL';\n-- Also persist binlog_row_image = FULL in my.cnf or parameter group.",
        };
      case "retention_missing":
      case "retention_unreadable":
        return {
          stepsKey: "sources.precheck.remediation.mysql.retention.steps",
          snippet: "SET GLOBAL binlog_expire_logs_seconds = 259200;\n-- Persist in my.cnf (259200 = 72h). Ensure performance_schema is readable.",
        };
      case "grant_performance_schema_read":
        return {
          stepsKey: "sources.precheck.remediation.mysql.grant_performance_schema.steps",
          snippet: "GRANT SELECT ON performance_schema.* TO '<CAPTURE_USER>'@'<CLIENT_HOST>';",
        };
      case "grant_replication_privileges":
        return {
          stepsKey: "sources.precheck.remediation.mysql.grant_replication.steps",
          snippet: `GRANT REPLICATION SLAVE, REPLICATION CLIENT ON *.* TO '<CAPTURE_USER>'@'<CLIENT_HOST>';\nGRANT SELECT ON ${database}.* TO '<CAPTURE_USER>'@'<CLIENT_HOST>';`,
        };
      default:
        break;
    }
  }

  if (engine === "mssql") {
    switch (action) {
      case "edition_unsupported":
        return {
          stepsKey: "sources.precheck.remediation.mssql.edition_unsupported.steps",
        };
      case "enable_database_cdc":
        return {
          stepsKey: "sources.precheck.remediation.mssql.enable_database_cdc.steps",
          snippet: `USE [${database}];\nEXEC sys.sp_cdc_enable_db;`,
        };
      case "start_sql_agent":
        return {
          stepsKey: "sources.precheck.remediation.mssql.start_sql_agent.steps",
          noteKey: "sources.precheck.remediation.mssql.start_sql_agent.note",
          snippet: [
            "SELECT servicename, status_desc, filename",
            "FROM sys.dm_server_services",
            "WHERE UPPER(filename) LIKE '%SQLAGENT%';",
            "",
            "-- Windows default instance. Named instance: net start SQLAgent$<INSTANCE>",
            "net start SQLSERVERAGENT",
            "",
            "-- Linux",
            "sudo systemctl enable --now mssql-server-agent",
          ].join("\n"),
        };
      case "catalog_unreadable":
        if (item.key !== "agent_running") break;
        return {
          stepsKey: "sources.precheck.remediation.mssql.agent_unreadable.steps",
          snippet: [
            "USE [master];",
            "GRANT VIEW SERVER STATE TO [<CAPTURE_LOGIN>];",
            "",
            "SELECT servicename, status_desc, filename",
            "FROM sys.dm_server_services",
            "WHERE UPPER(filename) LIKE '%SQLAGENT%';",
          ].join("\n"),
        };
      case "retention_missing":
      case "retention_unreadable":
        return {
          stepsKey: "sources.precheck.remediation.mssql.retention.steps",
          snippet: `USE [${database}];\nEXEC sys.sp_cdc_change_job @job_type = N'cleanup', @retention = 4320;`,
        };
      case "grant_view_server_state":
        return {
          stepsKey: "sources.precheck.remediation.mssql.grant_view_server_state.steps",
          snippet: "USE [master];\nGRANT VIEW SERVER STATE TO [<CAPTURE_LOGIN>];",
        };
      case "grant_cdc_jobs":
        return {
          stepsKey: "sources.precheck.remediation.mssql.grant_cdc_jobs.steps",
          snippet: "USE [msdb];\nCREATE USER [<CAPTURE_LOGIN>] FOR LOGIN [<CAPTURE_LOGIN>];\nGRANT SELECT ON [dbo].[cdc_jobs] TO [<CAPTURE_LOGIN>];",
        };
      default:
        break;
    }
  }

  if (engine === "oracle") {
    switch (action) {
      case "enable_archivelog":
        return {
          stepsKey: "sources.precheck.remediation.oracle.enable_archivelog.steps",
          noteKey: "sources.precheck.remediation.oracle.enable_archivelog.note",
          snippet: "SHUTDOWN IMMEDIATE;\nSTARTUP MOUNT;\nALTER DATABASE ARCHIVELOG;\nALTER DATABASE OPEN;",
        };
      case "enable_supplemental_logging":
        return {
          stepsKey: "sources.precheck.remediation.oracle.enable_supplemental_logging.steps",
          snippet: "ALTER DATABASE ADD SUPPLEMENTAL LOG DATA;",
        };
      case "retention_missing":
        return {
          stepsKey: "sources.precheck.remediation.oracle.retention.steps",
          noteKey: "sources.precheck.remediation.oracle.retention.note",
        };
      case "grant_select_catalog_role":
        return {
          stepsKey: "sources.precheck.remediation.oracle.grant_select_catalog_role.steps",
          snippet: "GRANT SELECT_CATALOG_ROLE TO <CAPTURE_USER>;",
        };
      case "grant_mining":
        return {
          stepsKey: "sources.precheck.remediation.oracle.grant_mining.steps",
          snippet: `GRANT CREATE SESSION, LOGMINING, SELECT ANY TRANSACTION TO <CAPTURE_USER>;\nGRANT SELECT ON ${owner}.<TABLE> TO <CAPTURE_USER>;`,
        };
      default:
        break;
    }
  }

  return commonRemediation(action);
}

export function getTableCauseRemediationKey(
  engine: string,
  cause: CaptureCheckTable["cause"],
): string | null {
  if (cause === "permission") {
    return "sources.precheck.remediation.table.permission";
  }
  if (cause === "schema") {
    if (engine === "postgresql") return "sources.precheck.remediation.table.schema_pg";
    if (engine === "mssql") return "sources.precheck.remediation.table.schema_mssql";
    if (engine === "oracle") return "sources.precheck.remediation.table.schema_oracle";
    if (engine === "mysql") return "sources.precheck.remediation.table.schema_mysql";
    return null;
  }
  return null;
}
