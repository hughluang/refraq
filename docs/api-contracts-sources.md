# refraq API Contracts: Sources

## 1. Purpose

HTTP contracts for **Source** management (metadata foundation slice A+), including embedded reachability, ordinary access credentials, and capture configuration for `kind=database`.

Business rules: `docs/business-metadata.md` §6.
Transport: success `application/json`; HTTP failures `application/problem+json` ([`docs/conventions-errors.md`](conventions-errors.md)). Authentication: Session cookie **or** User PAT Bearer (`docs/api-contracts-auth.md`, `docs/api-contracts-tokens.md`).
`401` unauthenticated; `403` missing permission.

## 2. Shared Shapes

### Source (read projection)

```json
{
  "id": "src_mes_prod",
  "key": "mes-prod",
  "name": "MES production",
  "kind": "database",
  "status": "active",
  "description": null,
  "engine": "oracle",
  "access": {
    "host": "db.example.internal",
    "port": 1521,
    "username": "meta_reader",
    "ssl_mode": "disable",
    "service_name": "MES",
    "owner": "MES_APP",
    "extra": {}
  },
  "can_write": true,
  "has_access": true,
  "access_updated_at": "2026-08-05T01:00:00Z"
}
```

Slice A accepts `kind` = `database` only. Other kind values are reserved for later phases.
For `kind=database`: `engine` and `access` are required on create. Catalog scope lives **inside** `access` as engine-dialect keys. Every engine must pin scope to the schema/owner dimension so object names are unique within the Source:
- PostgreSQL: required `database` and `schema`
- MSSQL: required `database` and `schema`
- Oracle: required `service_name` and `owner`
- MySQL: required `database` only; the same value is its catalog and schema scope (no invented `schema` field)
`access` is a per-engine JSON document validated against the **Connector Spec** (`additionalProperties` forbidden at the root; `extra` may allow string KV). Secrets (fields marked `x-secret` in the Spec, e.g. `password`) live **inside** `access`. At rest the whole ordinary `access` document is application-encrypted; its secrets are not split into separate columns. The capture credential is a distinct encrypted document (§2 Capture Configuration).
Registered Metadata engines: `postgresql`, `mssql`, `oracle`, `mysql`. PostgreSQL Spec allows full TLS modes; mssql/oracle/mysql accept `ssl_mode=disable` only. MySQL rejects certificate fields and nonempty `extra`; deployments requiring TLS cannot use this adapter. MySQL structure collection covers tables/views, not routines; unsupported expression indexes fail collection. Controlled Query preserves outer ordering/offset and caps its top-level LIMIT without a derived-table wrapper. MySQL TIME is a signed duration (Normalized Type `interval`), not a time of day. Author statement/stream execution is unsupported. These adapter/API contracts do not qualify a real MySQL version, topology, timeout behavior or CDC profile.

**Read projection:** list/get/`SourceOut` decrypt then **strip** every `x-secret` property before returning `access`. Decrypt failure surfaces as `SOURCE_SECRET_REQUIRED` (does not silently null `access` while `has_access` stays true). Non-secret fields (host, port, username, ssl_mode, dialect scope keys, extra, …) remain.
**Write capability:** Full HTTP Source projections include `can_write`, the caller's effective `sources:write` permission on this Source. Identity-only list rows omit it. Every write and stored probe still checks the current permission at request time.

Member rows on `GET /sources` also include `can_read_jobs`, evaluated with the current Principal and the Source level. Identity-only rows omit this field.

**Write/edit full tree:** `GET /sources/{id}/access` (`sources:write`) returns the decrypted document including secrets.
For non-database kinds (future), `engine` / `access` may be absent.

### Capture Configuration

Source create and patch accept these independent fields; they are not part of `access` or its Connector Spec:

| Field | Write contract |
| --- | --- |
| `capture_credential` | Omitted: retain on patch, absent on create. Object: replace with exactly `{ "username": string, "password": string }`, both non-empty strings, no extra keys; values are preserved without trimming. Explicit `null`: clear |
| `snapshot_window` | Omitted: retain on patch, `null` on create. Explicit `null`: any time. Object: exactly `{ "start": "HH:mm", "end": "HH:mm" }` |

The capture credential is stored as a separate application-encrypted document. The password is write-only. Create, patch, list, get and `/sources/{id}/access` omit both members. SQL Server Capture Precheck may name the checked capture login in reference SQL (§3). Errors, audit detail, logs and connector-configuration projections omit both members. Validation uses safe messages without submitted values. There is no endpoint to fetch the previous capture credential.

Authorized full Source views (including list rows with Source access and create/patch responses) add:

```json
{
  "capture_credential_set": false,
  "capture_credential_updated_at": null,
  "capture_state": "disabled",
  "snapshot_window": null,
  "schedule_timezone": "UTC"
}
```

`capture_credential_updated_at` is the UTC Instant of the last replacement or effective clear; initially null. Re-clearing an absent credential is a no-op. `capture_state` is `disabled` when no credential is stored and `configured` when one is stored. It describes configuration only: `configured` does not mean enabled Source, running connector, verified readiness, or available CDC components. Source `status` independently gates capture use. Neither `available` nor `degraded` is a value of this field. `capture_revision` is a durable internal monotonic revision, initially zero, incremented on every replacement (even identical values) and effective clear, committed atomically with the credential change; it is not part of the public projection.

`start` and `end` must match `(?:[01][0-9]|2[0-3]):[0-5][0-9]` exactly and must differ. The interval is start-inclusive, end-exclusive; a start later than end crosses midnight. Membership converts the actual Instant into the live Schedule Timezone, then compares its local clock against the interval. Both occurrences of a repeated DST clock time are evaluated; skipped clock times create no extra Instant. The window gates snapshot dispatch, not completion, including startup/recovery dispatch; only an explicit audited run-now override bypasses it. It is not a cron expansion rule or a Source-owned Scheduled Task. `schedule_timezone` is the current site Schedule Timezone projection, not a Source field or a writable input; reading it on an authorized Source view requires no `settings:read`. A timezone change changes window interpretation without rewriting the Source. Window validation/storage does not promise a dispatch scheduler.

Capture writes require the same `sources:write` Role and instance checks as ordinary Source updates (create uses the Role check only). `sources:access_manage` alone grants neither capture writes nor capture presence. Identity-only rows omit all five fields above.

The first capture credential configuration reserves a durable binding in the Source transaction, before any external allocation. The reservation is conservative even if no connector, slot or topic exists. While a credential or retained binding exists, a patch changing `engine` or any `access` property except ordinary access `username` and Connector Spec `x-secret` properties returns `409 SOURCE_CAPTURE_SCOPE_LOCKED`. Compare validated documents, not ciphertext; unchanged resubmission is permitted. This includes host, port, TLS, database/schema, service/owner, and `extra`. Credential replacement, clear (in the same or a separate request), disable and confirmed stop do not release the binding or permit retargeting. There is no automatic release or ordinary Source release endpoint. Safe explicit resource reconciliation/release requires a separately authorized protocol; never silently rebind a stable capture identity.

Replacement preserves stable Source-id-derived capture identity, topics, slots, and offsets. Clear records disabled desired capture while preserving continuity and any mirror data; a manager must reconcile that revision before any restart and must not apply a stale replacement after a clear. Saving configuration makes no claim that a manager has run. Disable, delete, and last Mirror disable must not silently discard continuity or drop replication slots (`docs/business-metadata.md` §4.1.1).

Malformed capture credentials or windows return `422 REQUEST_INVALID` with secret-free details. Capture/window-only mutations participate in the same missing-default-schedule ensure as other mutating Source updates. Capture changes are audited through Source create/update using field names and retain/replace/clear intent only, never either credential member or ciphertext.

### Capture transport settings

Source detail and PATCH responses include `capture_transport` (initially null). List and identity projections omit the values. PATCH omission retains the settings, null clears them and an object replaces all four fields. The object contains only the following strings.

```json
{
  "bootstrap_servers": "broker-1:9093,broker-2:9093",
  "connect_origin": "https://connect.example:8443",
  "connector_name": "orders-cdc",
  "topic_prefix": "west"
}
```

Use comma-separated Kafka host and port pairs, an HTTPS origin without credentials, path, query or fragment, and the Mirror setup connector and prefix patterns. The API trims surrounding whitespace and removes a trailing origin slash. Invalid settings return 422. These non-secret settings belong to the Source. Once managed or allocated, update transport through Mirror setup. A legacy transport-only patch leaves capture revision, bindings and schedules unchanged. Source update audit records the field name without its contents.

### Error

HTTP protocol failures use Problem Details ([`docs/conventions-errors.md`](conventions-errors.md)):

```json
{
  "type": "urn:refraq:problem:SOURCE_ACCESS_REQUIRED",
  "status": 400,
  "detail": "A database source requires engine and access",
  "code": "SOURCE_ACCESS_REQUIRED",
  "request_id": "…"
}
```

Source probe completed-failure remains HTTP 200 `{ "ok": false, "code", "message" }` (result document; not Problem Details).

## 3. Source Endpoints

| Method | Path | Permission | Purpose |
| --- | --- | --- | --- |
| `GET` | `/sources` | `sources:read` or `sources:access_manage` | List Sources the caller can open, plus identity rows for `sources:access_manage` (**Offset Page**; optional `q`, `engine`) |
| `GET` | `/sources/access-schema/{engine}` | `sources:read` | Connector Spec (JSON Schema) for SpecTree + validation |
| `POST` | `/sources` | `sources:write` | Create (database kind requires engine + full `access` including secrets and dialect scope) |
| `GET` | `/sources/{id}` | `sources:read` | Get (projected `access`) |
| `GET` | `/sources/{id}/access` | `sources:write` | Decrypted full `access` tree for edit |
| `PATCH` | `/sources/{id}` | `sources:write` | Update fields / status / replace full `access`; may seed missing product-default schedules |
| `DELETE` | `/sources/{id}` | `sources:write` | Hard-delete a **disabled** Source (and its catalog) |
| `POST` | `/sources/test` | `sources:write` | Reachability probe for a draft Source (not persisted) |
| `POST` | `/sources/{id}/test` | `sources:write` | Reachability probe for a stored Source |
| `POST` | `/sources/capture-check` | `sources:write` | **Capture Precheck** for a draft Source (not persisted) |
| `POST` | `/sources/{id}/capture-check` | `sources:write` | **Capture Precheck** for a stored Source |
| `POST` | `/sources/{id}/transport-check` | `sources:write` | Test the submitted Kafka and Connect settings with Source instance write access |

There is **no** `PUT /sources/{id}/secret`. Ordinary access credential changes are a full `access` replace via create/patch (or probe override). Capture credential changes use the independent write-only `capture_credential` field, never a probe override.

Instance checks follow the Role check (`docs/business-metadata.md` §6.1). A missing Role key is `403` `AUTH_FORBIDDEN` before the id is resolved. No **Source Access Level** on that Source is `404` `SOURCE_NOT_FOUND`, the same code as an unknown id. A level that does not include the route's key is `403` `AUTH_FORBIDDEN`. `sources:access_manage` does not pass an instance check. `POST /sources`, draft `POST /sources/test`, draft `POST /sources/capture-check`, and `GET /sources/access-schema/{engine}` use only the Role key in the table.

A successful `POST /sources` writes a `user` **Source Membership** for the creator at `maintainer` in the same transaction as the Source and its seed schedules, and writes `source_membership.create`. Hard-delete removes memberships whose target is that Source id. Every-Source memberships remain. `SOURCE_NOT_DISABLED` is returned only after the level check passes.

### `GET /sources`

**Offset Page** (`key ASC`, `id ASC`). Query params: `limit` (default **100**, max **500**), `offset` (default **0**), optional `q`, optional `engine`.

`q` is a case-insensitive substring of `key`, `name`, or `locator_key`. A blank or whitespace-only `q` is the same as omitting it. `%` and `_` match themselves. `engine`, when present, is an exact match of a supported engine code (`postgresql`, `mssql`, `oracle`, `mysql`). Any other value is `422 REQUEST_INVALID`. It combines with `q`. `total` counts the filtered set. Ordering and the envelope are unchanged.

Response: `{ "items": […], "total": N, "limit": L, "offset": O }`. The page is filtered before pagination. An empty visible set is an empty page.

A row the caller has a level on uses the projected Source shape. A row included only because the caller holds `sources:access_manage`, and on which the caller has no level, is an identity object: `id`, `key`, `name`, `kind`, `engine`, `status`. It omits `locator_key`, `description`, `access`, `has_access`, `access_updated_at`, and every capture/window/timezone field (§2 Capture Configuration).

### `GET /sources/access-schema/{engine}`

Returns `{ "engine": "postgresql", "schema": { … JSON Schema … } }` with `x-secret` markers on sensitive properties. Spec is the single source of truth for API validation and Console SpecTree. Unsupported engine → `SOURCE_ENGINE_UNSUPPORTED`.

### `POST /sources` body

```json
{
  "key": "mes-prod",
  "name": "MES production",
  "kind": "database",
  "description": null,
  "engine": "oracle",
  "access": {
    "host": "db.example.internal",
    "port": 1521,
    "username": "meta_reader",
    "password": "not-a-real-password",
    "ssl_mode": "disable",
    "service_name": "MES",
    "owner": "MES_APP",
    "extra": {}
  }
}
```

Rules: for `kind=database`, `engine` and `access` are required (`SOURCE_ACCESS_REQUIRED` / `SOURCE_ACCESS_INVALID` / `SOURCE_ENGINE_UNSUPPORTED` as applicable). Spec validation enforces required dialect scope keys. Creating a database Source also inserts two ordinary **Scheduled Task**s: one structure (product default daily `0 2 * * *`, enabled, default name `structure · {source_key}`) and one join-detection (product default daily `0 4 * * *`, enabled, default name `join_detection · {source_key}`). Cron uses the **Schedule Timezone** System Parameter. Create and both seeds succeed or fail together. The response remains `{ "source": { … } }` — it does not include the seeds. Updating `access` does not delete catalog; the next structure Job re-collects against the new endpoint.
**Cutover:** rows that used plaintext `access` JSONB plus a separate secret column are **not** auto-migrated; operators must re-enter connectivity after upgrade. Pre-0021 top-level `database_name` / `schema_filter` are one-shot backfilled into `access` then dropped.

### `PATCH /sources/{id}`

Partial update of name, description, status, engine, `access`, `capture_credential`, `snapshot_window` and/or `capture_transport` (§2). When business fields actually change on a database Source, the product inserts a default **Scheduled Task** for each missing work kind (`structure`, `join_detection`; disabled schedules of that kind count as present). The success body is `{ "source": { … }, "schedules": [ … ] }` only when at least one insert happened; otherwise `{ "source": { … } }` with the `schedules` key omitted. GET and `POST /sources` never include `schedules`.

### `GET /sources/{id}/access`

```json
{
  "access": {
    "host": "db.example.internal",
    "port": 1521,
    "username": "meta_reader",
    "password": "not-a-real-password",
    "ssl_mode": "disable",
    "service_name": "MES",
    "owner": "MES_APP",
    "extra": {}
  }
}
```

Missing / undecryptable blob → `SOURCE_ACCESS_REQUIRED` or `SOURCE_SECRET_REQUIRED` as applicable.

### `DELETE /sources/{id}`

Hard-delete. Allowed only when `status` is `disabled`.

- Under the same Source lock used by allocation/PATCH, check retained capture bindings before any catalog/schedule destruction. A bound Source returns `409 SOURCE_CAPTURE_RESOURCES_RETAINED`, even when disabled. Clearing credentials does not release bindings. Explicit safe DBA/deployer release is outside normal deletion; no release endpoint is implied. A disabled unbound Source follows the ordinary hard-delete rule.
- Success: `204` with empty body. Catalog Objects (and columns) under the Source are removed. Historical Jobs that referenced the Source in `input` are retained (no FK).
- `status=active` (or any non-disabled) → `409` `SOURCE_NOT_DISABLED`.
- Unknown id, or a Source the caller has no level on → `404` `SOURCE_NOT_FOUND`. A level without `sources:write` is `403` `AUTH_FORBIDDEN` and is not `SOURCE_NOT_DISABLED`.

### Write target metadata

Full authorized Source projections include `write_target_fingerprint`, a versioned location digest or null for an unconfigured Source. Identity-only projections omit it. It excludes credentials. See `docs/business-data-channel.md` §4.4.

Both operations require `channel:write` and Source level `maintainer`. Neither executes a Channel or writes data.

- `POST /sources/{id}/write-target` accepts `{target_fingerprint, table}`. It queries live metadata for one literal name and returns `{target: {columns, primary_key, unique_keys}}` or `{target: null}` when the catalog has no visible match. Columns report name, type, nullable, defaulted and generated. Unique keys list eligible append keys.
- `POST /sources/{id}/write-preview` accepts `{target_fingerprint, columns, primary_key}`. Columns are the projected Dataset names and types with optional precision, scale, temporal kind and nullability. It returns inferred `{columns}` without contacting the target. Missing type information may require a pre-created table.

Location mismatch, unavailable Source and unsupported target or creation shape return 422 with a `SOURCE_WRITE_*` code. Preview results never replace execution checks.

### Source reachability test

Probe only: sync HTTP, no Job, no catalog mutation, no write to Source. Scope comes from the same `access` document used for connectivity (no probe-only database field).

#### `POST /sources/test` (draft)

```json
{
  "engine": "postgresql",
  "access": {
    "host": "db.example.internal",
    "port": 5432,
    "username": "meta_reader",
    "password": "not-a-real-password",
    "ssl_mode": "require",
    "database": "postgres",
    "extra": {}
  }
}
```

#### `POST /sources/{id}/test` (stored)

```json
{
  "engine": null,
  "access": null
}
```

Rules:

- Draft requires a full valid `access` including secrets and required dialect scope keys.
- Stored test uses body `access` when present; otherwise decrypts the stored access blob (`SOURCE_SECRET_REQUIRED` / access errors if none or decrypt fails).
- Optional `engine` on the stored endpoint overrides the row for this probe only. Missing engine (body and row) is `SOURCE_ACCESS_REQUIRED`; invalid `access` uses the same codes as create/patch.
- Success response: `{ "ok": true }`. Success proves the live endpoint **and** that the dialect catalog scope object (`schema` / `owner` from the same `access` document) exists. A reachable host with a missing scope is not success.
- Completed probe failure (unreachable, auth rejected, declared scope missing, timeout ~10s): HTTP 200 with `{ "ok": false, "code": "SOURCE_TEST_FAILED" | "SOURCE_TEST_TIMEOUT", "message": "..." }` — never row data beyond the result envelope; audit detail must not include passwords. Draft uses `resource_id` `"draft"`.
- Validation / missing Source: 400 / 404 with stable codes as elsewhere.
- Admission pool full or this actor's share full: `ADMISSION_CAPACITY_EXCEEDED` (`503`) / `ADMISSION_ACTOR_LIMIT_EXCEEDED` (`429`), same as Controlled Query (`docs/business-metadata.md` §10.5).
- Probe does not block save; results are not persisted on the Source.

### `POST /sources/{id}/transport-check`

Send the revisioned Source setup patch in the Mirror API contract §2.3. The API merges it with stored check credentials in memory. The four-field object alone is supported only before the first managed save. The API uses the Source engine and the submitted values, with the same admission pool as Source reachability. The check does not save settings, deploy a connector, create topics or consume records. See `docs/env.md` §1.4 for API network and TLS settings.

A completed request returns HTTP 200 with UTC `checked_at` and these observations.

| Field | Values |
| --- | --- |
| `kafka`, `connect` | `reachable`, `unavailable`, `denied`, `timeout`, `invalid` or `profileError` |
| `plugin` | `installed` for the expected engine class and pinned version, `missingPlugin`, `wrongVersion` or `unknown` |
| `connector` | `running`, `failed`, `paused`, `stopped`, `noTasks`, `notRunning`, `notApplicable` (HTTP 404), `notCreated` in older reports, or `unknown` |
| `topic` | `prefixSeen` for a visible topic beginning with the prefix and a dot; `notApplicable` when no matching topic is visible and the named connector is absent; `prefixMissing` when the connector exists and no matching topic is visible; `unknown` when Kafka metadata is unavailable. Older reports may still use `prefixMissing` for an absent match |
| `kafka_tls`, `connect_tls` | `verified` or `unknown` |
| `cluster` | `match`, `mismatch` or `unknown` |
| `cluster_mismatch` | True only when both services report a cluster ID and the IDs differ |

Optional `evidence` records the four submitted transport settings, `expected_class`, `expected_version` and two groups of observations from the same requests. Older reports may lack evidence. Do not reconstruct it from current settings.

- `kafka` records the broker count, the count of visible error-free topics matching the prefix plus a dot, cluster ID availability, capture-prefix topic access, consumer-group access and a bounded failure category. A null count means no measurement. Topic or group authorization failure makes `kafka` `denied`.
- `connect` records individual `root`, `plugins`, `status`, `config` and `offsets` observations. Each includes the actual HTTP status when received and an optional issue code. A local timeout or skipped request has no synthetic HTTP status. Observations include root field validity, safe version tokens (up to eight distinct matching plugin versions), matched plugin count, connector state, task counts by state and cluster ID availability. HTTP 401 or 403 on connector `status`, `config` or `offsets` makes `connect` `denied`. HTTP 404 on those paths is allowed when the connector is absent.
- Both groups report certificate and hostname verification settings when known. ID availability indicates a usable comparison input. Only the top-level cluster result describes equality.

The API requests broker metadata, describes a capture-prefix topic and the capture consumer group, and reads Connect `/`, `/connector-plugins`, `/connectors/{name}/status`, `/connectors/{name}/config` and `/connectors/{name}/offsets`. A denied topic describe still describes the consumer group. Missing evidence stays unknown. The `source.transport_check` audit detail contains only the status fields above. Responses and audit omit credentials, raw errors, topic inventory and cluster IDs.

### Capture precheck

Read-only sync HTTP, same admission pool as the reachability probe. No Job, no catalog mutation, no write to the Source, and no persisted result. The result is advisory. It is not capture admission, qualification, component availability, or a readiness endpoint. Admission remains the runtime profile in `docs/business-source-mirrors.md` §10.

The check only reads system catalogs. It never runs `sp_cdc_enable_db`, `sp_cdc_enable_table`, `CREATE PUBLICATION`, supplemental-logging DDL, grants, or signal-table DDL.

#### `POST /sources/capture-check` (draft)

```json
{
  "engine": "mssql",
  "access": {
    "host": "db.example.internal",
    "port": 1433,
    "username": "meta_reader",
    "password": "not-a-real-password",
    "ssl_mode": "disable",
    "database": "APP",
    "schema": "dbo",
    "extra": {}
  },
  "capture_credential": {
    "username": "capture_reader",
    "password": "not-a-real-password"
  }
}
```

Draft requires `engine` and a full valid `access`, including secrets and dialect scope. `capture_credential` may be omitted or null. An object uses the same shape as §2 and is not stored.

#### `POST /sources/{id}/capture-check` (stored)

```json
{
  "engine": null,
  "access": null,
  "capture_credential": null
}
```

Stored rules match the stored reachability probe for `engine` and `access`: body `access` wins, otherwise the decrypted stored access blob; body `engine` overrides the row for this check only. `capture_credential` omitted or null does not clear the stored credential.

#### Login selection

Use the first login that exists:

1. Request `capture_credential` object. Response `credential` is `request`.
2. On the stored route only, the stored capture credential when it decrypts to a non-empty username and password. Response `credential` is `stored`. A decrypt failure skips this step.
3. The ordinary access username and password. Response `credential` is `access`.

When `credential` is `access`, permission observations were not made as the capture login. Each permission item, and every table item, sets `note` to `access_credential`. Other items leave `note` null.

#### Completed result

Inspection returns HTTP 200. A connected inspection uses `ok: true`. A failure to open the connection also returns the four stages, with `ok: false`.

```json
{
  "ok": true,
  "advisory": true,
  "credential": "stored",
  "engine": "mssql",
  "stages": [
    {
      "key": "changelog",
      "status": "fail",
      "blocked_by": null,
      "items": [
        {
          "key": "cdc_enabled",
          "result": "fail",
          "expected": "enabled",
          "observed": "0",
          "action": "enable_database_cdc",
          "note": null,
          "blocked_by": null,
          "snippets": [
            {
              "kind": "sql",
              "platform": null,
              "text": "USE [APP];\nEXEC sys.sp_cdc_enable_db;"
            }
          ]
        },
        {
          "key": "retention",
          "result": "blocked",
          "expected": null,
          "observed": null,
          "action": null,
          "note": null,
          "blocked_by": "cdc_enabled",
          "snippets": []
        }
      ]
    },
    {
      "key": "tables",
      "status": "fail",
      "blocked_by": null,
      "items": [],
      "tables": {
        "total": 2,
        "truncated": false,
        "limit": 200,
        "items": [
          {
            "name": "dbo.secret",
            "result": "fail",
            "cause": "permission",
            "observed": "select=0",
            "note": null,
            "blocked_by": null
          },
          {
            "name": "dbo.orders",
            "result": "blocked",
            "cause": "schema",
            "observed": null,
            "note": null,
            "blocked_by": "cdc_enabled"
          }
        ],
        "cause_snippets": {
          "permission": [
            {
              "kind": "sql",
              "platform": null,
              "text": "USE [APP];\nGRANT SELECT ON [dbo].[secret] TO [capture_reader];"
            }
          ],
          "schema": []
        }
      }
    }
  ]
}
```

`stages` is ordered `connectivity`, `changelog`, `privileges`, `tables` for every engine. `advisory` is true whenever `stages` is present. `status` is the worst of `fail`, `blocked`, and `pass` among that stage's judged facts. `not_applicable` does not change `status`. `blocked_by` is set when `status` is `blocked` and every blocked fact in the stage names the same earlier key; otherwise it is null.

Item `result` is `pass`, `fail`, `blocked`, or `not_applicable`. Table `result` is `pass`, `fail`, or `blocked`. `cause` is `schema`, `permission`, or null. `expected`, `observed`, `action`, and `blocked_by` are short secret-free strings or null. Each fact declares its allowed `action` values (plus the shared `check_timed_out` when timed out). `observed` is null when nothing was read. `blocked` means the fact was not judged because the fact named by `blocked_by` failed. A blocked fact keeps an observed value when one was read, and its `action` is null.

Each item carries `snippets` (default `[]`, non-empty only when `result` is `fail`). A snippet has `kind` (`sql`, `shell`, or `config`), optional `platform` (`windows`, `linux`, or null), and `text` with language-neutral reference commands and English comments. The server never executes these commands. `tables` carries `cause_snippets` (`{ "permission": [...], "schema": [...] }`) built from up to 20 failing tables per cause. Snippets fill validated scope identifiers (`database`, `schema`, `owner`) and table names, with placeholders for missing or unsafe identifiers.

SQL Server permission snippets name the selected capture login (`request` or `stored`) in `text` for server permissions, the CDC job catalog and table grants. The server quotes the exact name in brackets without trimming. Supported names contain 1–128 letters, digits, underscores, periods, dollar signs, number signs, at signs, backslashes or hyphens. If the check used ordinary `access` or the capture login is unsupported, the snippet retains the template and carries `grant_login_issue` (`missing` or `unsupported`, respectively). The Console and readiness specification show guidance in place of that template. Other engines keep their capture login placeholders. No snippet includes a credential password.

The SQL Server `grant_cdc_jobs` example checks the login SID and visibility of `msdb.dbo.cdc_jobs` before creating a user. It creates the user only when both the name and SID are unused in `msdb`. It grants `SELECT` only to a user or Windows group with the matching name and SID. A conflicting mapping stops the script for DBA review.

`connectivity` is `endpoint_connection` and `catalog_scope`. The declared schema (PostgreSQL, SQL Server), database (MySQL), or owner (Oracle, matched in upper case) must exist. A missing scope is `fail` with action `scope_missing`. An unreadable scope is `fail` with action `catalog_unreadable`. `changelog` is the server and log facts, including the unjudged server version. `privileges` is the capture-account facts: PostgreSQL `replication_role`, MySQL `privileges`, SQL Server `view_server_state` and `cdc_jobs_readable`, Oracle `privileges`. `tables` is `table_list` when the list was not inspected, plus the table envelope.

A fact the login cannot read is `fail`, never `pass`. `action` names the missing prerequisite: `catalog_unreadable` when the catalog read fails, `retention_unreadable` when retention cannot be read, `table_list_unreadable` when the table list cannot be read, `grant_performance_schema_read` when MySQL `performance_schema` cannot be read, and `grant_select_catalog_role` when an Oracle `v$` read fails. An unreadable MySQL privilege catalog, Oracle privilege catalog, or SQL Server CDC job catalog uses `grant_replication_privileges`, `grant_mining`, or `grant_cdc_jobs`; when SQL Server reports that `msdb.dbo.cdc_jobs` does not exist yet (error 208 / SQLSTATE `42S02`), `cdc_jobs_readable` fails with observed `missing` and action `cdc_jobs_missing`, guiding the operator to enable table CDC instead of emitting a `GRANT` snippet. PostgreSQL `publications` requires at least one publication in the schema with `puballtables = false` and `insert`, `update`, `delete`, and `truncate` all enabled; no publications in the schema uses `create_publication`, while existing publications that do not meet that contract use `configure_publication`. A comparison that needs a pinned profile value is `not_applicable` and returns the observed value: server version on every engine, cleanup or binlog or archived-log retention, and MySQL `gtid_mode` are not judged against a pin. SQL Server Express and Web editions are `fail`. Standard, Developer, Enterprise, Evaluation, and Business Intelligence editions are `pass`. Any other edition, including one that was not read, is `fail` with action `edition_unsupported`.

Blocking rules, applied transitively along the engine dependency graph so `blocked_by` names the root unmet prerequisite:

- `endpoint_connection` `fail` blocks every later fact, including `catalog_scope` and the table stage (`blocked_by` `endpoint_connection`).
- `catalog_scope` `fail` blocks PostgreSQL `publications` and the table stage.
- SQL Server `edition` `fail` blocks `cdc_enabled`, `agent_running`, `cdc_jobs_readable`, `retention`, and the table stage (`blocked_by` `edition`).
- SQL Server `view_server_state` `fail` blocks `agent_running` only when that fact was not read.
- SQL Server `agent_running` reads `status_desc` from `sys.dm_server_services` for the service whose `filename` contains `SQLAGENT`. A failed read is `catalog_unreadable`. A completed read with no such row is `fail` with action `start_sql_agent` and observed `missing`. Any other status is `fail` with action `start_sql_agent`. SQL Server also reads `SERVERPROPERTY('InstanceName')` (read-only, no separate fact item) so `start_sql_agent` snippets can name `SQLSERVERAGENT` for a default instance or `SQLAgent$<name>` for a named instance.
- SQL Server `cdc_enabled` `fail` blocks `cdc_jobs_readable`, `retention`, and table capture shape (`blocked_by` `cdc_enabled`). A table the login cannot `SELECT` stays `fail` with `cause` `permission`.
- SQL Server `cdc_jobs_readable` other than `pass` blocks `retention` only when the retention action is `retention_unreadable`.
- Oracle `archivelog` `fail` blocks `retention` when retention is `fail`.
- MySQL `binlog_enabled` `fail` blocks `row_format` and `full_row_image` when they are not `pass`, and blocks `retention` when retention is `fail`.
- PostgreSQL `publications` `fail` blocks a table whose login can `SELECT` and which has no qualifying publication (`blocked_by` `publications`). A table that is published with the wrong column set stays `fail`.

Table scope is the permanent base tables in the access schema (PostgreSQL and SQL Server), owner (Oracle), or database (MySQL). At most 200 tables are inspected, chosen by qualified name order. `total` counts the base tables in scope. `truncated` is true when `total` exceeds 200. Returned table items are the inspected subset, ordered `fail`, then `blocked`, then `pass`, then name. One failing table does not hide the others. The table `SELECT` privilege is judged even when database CDC or a publication is off. PostgreSQL passes a table when some publication covers every live column, with no row filter and no generated column, and the login can `SELECT`. SQL Server passes when CDC is enabled, the table has exactly one capture instance, the captured columns equal the live columns, and the login can `SELECT`. A missing catalog scope, an unsupported SQL Server edition, or a closed connection does not inspect table rows; the table stage is `blocked` and `table_list` is `blocked`.

A connection or authentication failure before the connection opens is HTTP 200 `{ "ok": false, "code": "SOURCE_CAPTURE_CHECK_FAILED", "message": "...", "stages": [ ... ] }`. `endpoint_connection` is `fail` with action `connect_failed`. A timeout before the connection opens uses `SOURCE_CAPTURE_CHECK_TIMEOUT` and action `connect_timed_out`. `message` is a fixed sentence. It does not include the driver exception, username, password, connection string, or ciphertext. A timeout after the connection opens keeps `ok: true`. Facts already read keep their results. Facts not read are `fail` with action `check_timed_out`, unless a blocking rule above reclassifies them. The timeout bound matches the reachability probe (about 10 seconds) for the whole inspection.

Validation and missing-Source errors use the same status codes as the reachability probe. The check does not block save and stores nothing.

Audit action is `source.capture_check`. Detail is `engine`, `host`, `port`, `credential` (`request`, `stored`, or `access`), `ok`, `code`, and, when stages are present, `stages` (stage key to `status`) plus counts of item and table results, including `blocked`. Detail never includes a username, password, ciphertext, observed row, connection string, `snippets`, or `cause_snippets`.

### 3.1 Source Membership

Business rule: `docs/business-metadata.md` §6.1. Levels are `viewer`, `steward`, `maintainer`. The every-Source target stored on a row is `*`.

| Method | Path | Permission | Purpose |
| --- | --- | --- | --- |
| `GET` | `/sources/{source_id}/memberships` | `sources:access_manage`, or `maintainer` on that Source | List memberships whose target is this Source |
| `POST` | `/sources/{source_id}/memberships` | `sources:access_manage` | Create one membership on this Source (`201`) |
| `PATCH` | `/sources/{source_id}/memberships/{membership_id}` | `sources:access_manage` | Change `level` |
| `DELETE` | `/sources/{source_id}/memberships/{membership_id}` | `sources:access_manage` | Delete (`204`) |
| `GET` | `/source-memberships` | `sources:access_manage` | List every-Source memberships |
| `POST` | `/source-memberships` | `sources:access_manage` | Create an every-Source membership (`201`) |
| `PATCH` | `/source-memberships/{membership_id}` | `sources:access_manage` | Change `level` |
| `DELETE` | `/source-memberships/{membership_id}` | `sources:access_manage` | Delete (`204`) |
| `GET` | `/users/{user_id}/source-access` | `users:read` | Effective Source access for that User |

Create body:

```json
{
  "subject": { "type": "user", "id": "user_01" },
  "level": "viewer"
}
```

`subject.type` is `user`, `role`, or `group`. Change body is `{ "level": "steward" }` only. There is no Role field on the level.

List and write responses use `{ "items": [ Membership ] }` or `{ "membership": Membership }`. A membership is `{ "id", "subject", "target", "level", "created_at", "updated_at" }`. `subject` is `{ "type", "id", "display_name", "missing" }`. A subject that no longer exists has `missing: true` and `display_name: null`, and grants nothing. `target` is the Source id or `*`.

For both targets, list, create and change responses also include `subject.account` for an existing User only when the caller has effective `users:read`. The Console uses the current name and appends a distinct authorized account in parentheses. Membership matching and audit details continue to use subject ids.

A `steward` or `viewer` who lacks `sources:access_manage` and lists a Source's memberships receives `403` `AUTH_FORBIDDEN`. No level, when the caller lacks `sources:access_manage`, and an unknown Source, are `404` `SOURCE_NOT_FOUND`. `sources:access_manage` can list and write a Source that exists and on which the caller has no level. A membership id that is missing, or that belongs to the other collection, is `404` `SOURCE_MEMBERSHIP_NOT_FOUND`.

| Code | Status | When |
| --- | --- | --- |
| `SOURCE_MEMBERSHIP_DUPLICATE` | 409 | That subject already has a membership for this target |
| `SOURCE_MEMBERSHIP_SUBJECT_UNKNOWN` | 422 | Unknown subject id or subject type |
| `SOURCE_MEMBERSHIP_LEVEL_UNKNOWN` | 422 | `level` is not `viewer`, `steward`, or `maintainer` |
| `SOURCE_MEMBERSHIP_NOT_FOUND` | 404 | No row for this id on this collection |
| `SOURCE_NOT_FOUND` | 404 | Source id is unknown, or the caller has no level and lacks `sources:access_manage` |
| `USER_NOT_FOUND` | 404 | `GET /users/{user_id}/source-access` names an unknown User |
| `AUTH_FORBIDDEN` | 403 | Role key missing on a write, or a list by a caller who lacks `sources:access_manage` and whose level is not `maintainer` |

Duplicate, unknown subject, and unknown level write no audit event. A successful create, change, or delete commits the row and then writes a **Management Audit Event**: resource type `source_membership`, resource id the membership id, action `source_membership.create`, `source_membership.update`, or `source_membership.delete`. Detail is `{ "subject": { "type", "id" }, "target", "old_level", "new_level" }`. `old_level` is null on create. `new_level` is null on delete.

`GET /users/{user_id}/source-access` returns `{ "items": [ { "source_id", "key", "name", "level", "contributions" } ] }`. Each contribution is `{ "kind", "subject_name" }`. `kind` is `direct`, `group`, `role`, `every`, or `identity`. The read lists registered Sources the User reaches. `super_admin` is `maintainer` on each of those Sources with contribution `identity` and has no stored membership. A Source that is gone between the explanation and the name lookup is omitted.

## 3a. Source Collection Health (`GET /sources/collection-health`)

Purpose: return Source structure and join-detection collection schedule health, catalog readiness, and recent structure diffs scoped to Sources visible to the caller.

- Requires: authenticated User and at least one of `sources:read`, `sources:access_manage`, `metadata:read`.
- Query: optional `source_id` (`SourceNotFound` `404` when unknown or invisible).
- Response `200`: `{ "summary": { "visible_sources", "enabled_sources", "structure_healthy_sources", "structure_failed_sources", "join_healthy_sources", "join_failed_sources", "stale_sources", "capture_configured_sources", "present_objects_total", "semantics_ready_objects_total", "recent_structure_diffs_24h" }, "items": [ { "source_id", "source_key", "source_name", "kind", "status", "error_code", "summary", "occurred_at" } ] }`.

## 4. Non-Goals

- Import from external `dbmeta`
- Non-database Source kinds (CSV/file) and their attachment APIs
- A separate Connection resource or credential reuse across Sources
- Soft delete and versioned credential history (capture replacements still use secret-free Source audit; see §2 and `DELETE /sources/{id}`)
- Mirror lifecycle, applier, recovery and capture-status shapes are defined separately in `docs/api-contracts-source-mirrors.md`; no CDC version or deployment support matrix is inferred
- Source reachability test that returns query row data (the reachability body stays `ok`, `code`, and `message`)
- Capture Precheck that returns business row data (system-catalog observations only; see §3)
- Persisting probe results (last-tested timestamp, auto status flip, or blocking save until tested)
- Free-form YAML authoring; hand-written per-engine forms (use SpecTree)
- SSH tunnel / Private Link in this slice
- Auto-migration of pre-0011 `secret_ciphertext` into the access blob
