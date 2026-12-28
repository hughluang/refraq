# refraq Development Guide

## Purpose

This document records the stable development conventions for contributors working inside this repository.

## Repository Boundary

- `refraq` is implemented only inside this repository.
- New product code belongs only in `backend/` and `frontend/`.
- Do not place new refraq feature work in any legacy codebase.

## Documentation Rules

- Root `README.md` is product-facing and should stay focused on repository identity and product value.
- Root `CONTEXT.md` is the domain language glossary (terms and relationships only; not implementation steps). Keep it aligned with `docs/glossary.md`.
- Documents under `docs/` are the committed source of truth for architecture, business rules, API contracts, and development conventions.
- Architecture decisions that are hard to reverse live under `docs/adr/`.
- Local process files belong in `.process/` and are not part of the committed baseline.
- Formal documents must stay self-contained and must not depend on local process files.
- Document types, skeleton, and writing rules: `docs/conventions-docs.md`.

## Working Style

- Prefer small, verifiable changes.
- Before editing, read the nearest README and the relevant document under `docs/`.
- For metadata-phase work, start with `docs/business-metadata.md` and `CONTEXT.md`.
- For **Job** / **Scheduled Task** work, start with `docs/business-jobs.md` and `docs/business-scheduled-tasks.md`.
- When code and documents disagree, resolve the mismatch instead of inventing new behavior silently.
- Grow capability modules only when real code arrives; do not pre-create empty domain packages.

## Local Commands

### Dependencies (Postgres + Redis)

- Start: `docker compose up -d` (Postgres image is `pgvector/pgvector:pg18`; `pg_trgm` and `pgvector` are required — `docs/env.md`). Local compose creates database `refraq_entity` when it is missing. Then run `python -m backend.entity.bootstrap` with `ENTITY_ADMIN_DATABASE_URL`, `ENTITY_DATABASE_URL`, and `ENTITY_READER_DATABASE_URL` so the non-superuser roles exist before a persistent API or worker starts. Site compose runs that bootstrap inside `ensure-entity-db`.
- Stop: `docker compose down`
- A leftover PG16 volume or container data directory cannot start under PG18. Dump, replace the image, restore (`scripts/upgrade_platform_postgres_to_pg18.sh`), then Foundation Upgrade.

### Profile View generation upgrade (0140)

Drain active work and upgrade the metadata database before restarting API, workers, Beat and Entity MCP on matching images. Migration 0140 adds requested and applied generations. Startup verifies actual compiler coverage for serving Entities, including older installations with equal revision counters. Existing queued view Jobs are eligible for delivery by the admission sweep. Check the sweep, failed Jobs, serving Entities with pending views and an authorized Entity MCP read after upgrade. Standalone Entity MCP and Job child producers use the same broker resolution as the API and worker.

### Multi-Role assignment upgrade

Ship the API, workers, Metadata MCP, Entity MCP and Console together in a minor release. Stop writers and scheduling, drain running Jobs, and take a verified database backup. Apply the normal Alembic upgrade once. The migration creates `user_roles`, adds `users.roles_revision`, copies each non-empty `users.role_id` into one assignment, verifies per-User assignments and Role holder counts, then drops `users.role_id`. It does not create Roles, add a second Role, change Role permissions, memberships, Access Grants or Access Restrictions. After start, confirm assignment counts, effective Permission equivalence for previously single-Role Users, existing Entity and Source grants, and that incompatible Profile Views have been rebuilt. Roll back by restoring the backup and matching application versions. After multi-Role assignments are written, a simple downgrade cannot restore single-Role semantics.

This release also removes the single-Role HTTP contract. Clients must send `role_ids` on `POST /users` and on pending-identity claim, replace Roles with `PUT /users/{id}/roles`, and read the assigned set from `roles`. `PATCH /users/{id}/role` and response fields `role_id`, `role_key`, and `role_name` are gone. A request that still sends `role_id` is `422 REQUEST_INVALID`.

### Permission catalog upgrade (0138)

Ship the API, workers and Console together in a minor release. Before upgrade, run the focused permission catalog matrix and PostgreSQL temporary-table check in `backend/tests/test_permission_catalog.py` with the integration URL. Stop writers and take a verified database backup. Apply the normal Alembic upgrade once. Do not mix versions during rollout. The migration initializes Role revision 1 and adds these grants only when the old key was held.

| Stored grant | Additional grant |
| --- | --- |
| `entity:read` | `dictionary:read` |
| `entity:write` | `dictionary:write` |
| `metadata:read` | `type_mapping:read` |
| `metadata:write` | `type_mapping:write` |
| `jobs:run` | `jobs:read` |

Verify one `permission_catalog.migrate` audit event with scanned, changed and per-key additions for Roles and OAuth clients. Super Admin remains full by identity. Operator follows stored grants. Only API-enabled client allowlists expand. Reload open forms, refresh Console identity and review high-impact grants. Update explicit OAuth scope requests and exchange again. Previously issued tokens retain their ceiling. Roll back by restoring the backup and matching application versions. Independent grants cannot be safely merged by downgrade.

### Channel graph upgrade

Before upgrading through `0132_channel_order`, back up the management database, stop API writes and scheduling, drain running Jobs and stop workers. Use the new backend image with the persistent database settings. Run the read-only check with `python -m backend.alembic.versions.0132_channel_order` before starting services. It scans drafts, versions and non-null run graphs. The upgrade preserves revisions and recorded executions, rewrites graph storage in place and discards node geometry. Only notes retain positions.

Each unresolved group is reported with the table, channel, record key, conflict token and suggested node ids. Review the intended execution order. Set `CHANNEL_ORDER_FILE` to the path of a JSON object mapping each reported token to the complete ordered array of its node ids. Mount the file for the upgrade process and repeat the check. Missing or invalid decisions block the upgrade. Run `python -m backend.core.upgrade` with the same settings. Remove the override after success. Upgrade clients, API, workers and Beat together. Graph requests must omit layout and node positions (see `docs/api-contracts-data-channel.md` section 3). Rollback requires restoring the backup and the previous binaries.

### Backend

- Install dependencies: `python -m pip install -r backend/requirements.txt`
- Copy env: `cp backend/.env.example backend/.env` (and point URLs at Compose)
- Foundation Upgrade (metadata schema + System Role identity ensure, no serve): `python -m backend.core.upgrade`. It does not apply entity-database bootstrap.
- After entity bootstrap statements change, re-run `python -m backend.entity.bootstrap` before a persistent API or worker starts. The command is idempotent. Change-log commit positions are backfilled only when the commit-sequence column or its counter table is first installed; ordinary bootstraps do not rebuild the counter from the full entry table.
  - When upgrading from inline Change Log commit sequences, pause scheduling, drain active runs and stop all readers and writers before Entity Bootstrap. It installs `entity_change_log.commit_order` and the deferred trigger in one transaction. Existing numbered entries, counters and Checkpoints stay in place. Verify the bootstrap and restart all processes on the same new version. Old readers skip mapped entries. Once new writes commit, rolling back requires restoring a consistent backup or converting mapped entries before restarting old binaries. Schedule optional space recovery separately (`docs/env.md` section 12).
  - An existing installation must run this command once from the updated image before starting the updated API, Entity MCP, or worker. Bootstrap creates the non-login role `refraq_open_exposure_owner`, grants it use of `entity_data` and `entity_exposure`, drops `entity_access.open_entity_sql`, `acl.sql_sig_ok`, legacy `entity_exposure` views owned by `refraq_exposure_owner`, and the retired `refraq_open_reader` role, and keeps the `entity_access.profile_page` checks. Startup reconciliation rebuilds Profile Views so each non-row-dependent shape gains a base-table policy and an unbarriered `entity_exposure` companion owned by `refraq_open_exposure_owner`. Foundation Upgrade or an image update alone does not apply these changes.
  - Startup seed occupy installs `entity_page_limit_max` at 200 when missing without overwriting operator values. After the function update, changing or resetting this parameter affects subsequent queries and previews without restart or another bootstrap. Requests still default to 50 rows. Larger pages increase database work, memory use, and response size (`docs/business-system-parameters.md` §5).
- Official start (upgrade then serve): `python -m backend.core.entry`
- MCP HTTP (same env as API; local bind `127.0.0.1:8001`): `python -m backend.metadata.mcp_http`
- Local CDC host directories default to the site paths `/run/refraq-mirror`, `/run/refraq-capture`, `/var/lib/refraq/capture` and `/var/lib/refraq/connect-credentials`. A non-root local process cannot create those paths. Set `REFRAQ_MIRROR_DIR`, `REFRAQ_CAPTURE_LOGIN_DIR`, `REFRAQ_CAPTURE_STATE_DIR` and `REFRAQ_CONNECT_CREDENTIALS_DIR` to writable directories owned by the process user, or use the `.vscode` **Full Local Platform** compound. That compound runs Foundation Upgrade, then `python -m backend.metadata.mirrors.bootstrap --provision-target` and `--provision-runtime`, and starts `python -m backend.metadata.capture.runtime`. Local capture uses the process group as `REFRAQ_CONNECT_GID` when that variable is unset.
- Dev reload after schema is current: `uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000`
  - Direct `uvicorn` runs **Site Bootstrap** only (empty stores). It does not run schema migrate or System Role identity ensure, and it does not start or reload Celery.
  - After metadata schema changes, run `python -m backend.core.upgrade` (or use `entry`), then restart worker and Beat (`docs/env.md` §8). Super Admin effective permissions follow the Permission catalog by identity; adding a catalog key does not require Upgrade for Super Admin authz.
- Run API tests (memory Store Backend via conftest): `pytest backend/tests -q`
- Catalog store dual-adapter contract: `pytest backend/tests/test_catalog_store_conformance.py -q` (Memory always; SQL param runs when Compose Postgres is up, otherwise skips). Run this file when changing `backend/metadata/catalog/store/`.
- Entity store dual-adapter contract: `pytest backend/tests/test_entity_store_conformance.py -q` (Memory always; SQL param runs when Compose Postgres is up, otherwise skips). Run this file when changing `backend/entity/store.py`.
- Run integration tests (Compose must be up): `pytest backend/tests -q -m integration`
  - Uses isolated stores by default: Postgres DB `refraq_test` + Redis logical DB `1` (does not TRUNCATE/FLUSH interactive `refraq` / Redis `0`)
  - Override with `REFRAQ_INTEGRATION_DATABASE_URL` / `REFRAQ_INTEGRATION_REDIS_URL` if needed

### Frontend

- Install dependencies: `npm install`
- Run dev server: `npm run dev` (binds `127.0.0.1` so the sandbox Console is not reachable on the office network).
- OpenAPI UI (Swagger): `http://127.0.0.1:3000/docs` (site default host port `3001` → `http://127.0.0.1:3001/docs`); spec at `/openapi.json` on the same origin. The OpenAPI `servers` entry is `/api`, so Try it out sends `POST /data/v1/entities` to `/api/data/v1/entities`. Use **Authorize** with a User PAT or a delegated token for the operation's resource (`data_api` for the Entity Data API, `api` for definitions). Same-origin requests also send the Console Session cookie.
- Run lint: `npm run lint`
- Run build: `npm run build`
- Product theme tokens live in `frontend/src/theme/` (tones, motion, radius, component defaults). The console icon set is `frontend/src/components/icons.tsx`. Site Branding still supplies only the brand palette.
- Console form frame (`useConsoleForm`, `FormSection`, `FormDialog`) lives in `frontend/src/components/form/`. See `frontend/README.md`.
- Collection frame (`ListTable`, `ListToolbar`, `RowActions`, `useListQuery`) lives in `frontend/src/components/display/` and `frontend/src/hooks/useListQuery.ts`. See `docs/ui-console-layout.md`.
- Command palette lives in `frontend/src/components/layout/CommandPalette.tsx`. See `docs/ui-console-interaction.md`.
- Composition rules (`frontend/src/compositionRules.test.ts`) run with the console unit tests: `npm test` in `frontend/`. The rules are listed in `frontend/README.md`.
- Typecheck: `npm run typecheck` in `frontend/`.
- End-to-end tests: `npm run e2e` in `frontend/` (Playwright UI: `npm run e2e:ui`). The harness starts `uvicorn backend.main:app` with `REFRAQ_STORE_BACKEND=memory` and the standalone production server from `next build`. Ports: `E2E_API_PORT` (default `8010`), `E2E_CONSOLE_PORT` (default `4173`). See `frontend/README.md`.
- Management Console content width: `docs/ui-console-layout.md` (section containers full width; internal controls own their own width)
- Console record create / show / edit: `docs/ui-console-record-form.md`
- Console actions, notifications, live status, and motion: `docs/ui-console-interaction.md`

### Release and site install

- Numbering: `docs/conventions-versions.md`. A version is a git tag `vX.Y.Z` as that document defines. Tagging is the only image publish trigger. Ordinary commits do not build images.
- GitHub Actions builds **linux/amd64** images and pushes `ghcr.io/hughluang/refraq-api:<version>` and `ghcr.io/hughluang/refraq-web:<version>` (tag without the `v`). After both image manifests exist, the same tag creates a GitHub Release that attaches a stamped `docker-compose.yaml` (image tags written in), `.env.example`, and `prometheus.yml`. Other architectures are not published. A tag on GHCR is not by itself an installable version.
- The Release body is the curated notes from `.github/release-notes/<tag>.md` (shape: `.github/release-notes/TEMPLATE.md`), then a standard upgrade footer, then GitHub's automatic change list. A missing notes file does not block the Release. Adding that file before tagging is the release author's step.
- `deploy/compose.yaml` is a template. Do not start a site from `deploy/`.
- Deploy the web, API and MCP services together. The Console requires the `sections` and `utilities` navigation response. There are no redirects for retired page or protocol addresses. Coordinate external client changes with the site upgrade:
  - Point Entity discovery and row operations at `/api/data/v1`. Keep Entity management at `/api/entities`. For delegated data access, explicitly allow `data_api` on the OAuth Client and request a token for `{origin}/api/data` (no version). An `api` grant does not confer `data_api` access.
  - Configure Metadata MCP clients and their OAuth resource to use `{origin}/mcp/metadata`. The HTTP catalog is `/api/mcp/metadata/catalog`. Entity MCP, the OAuth issuer and token endpoint, and OIDC callbacks do not move with the Console navigation.
- Install: download the three Release assets from `https://github.com/hughluang/refraq/releases/latest`, or the stable URLs `https://github.com/hughluang/refraq/releases/latest/download/docker-compose.yaml`, `https://github.com/hughluang/refraq/releases/latest/download/.env.example`, and `https://github.com/hughluang/refraq/releases/latest/download/prometheus.yml`, into a directory outside the git tree. Fill live secrets in `.env`. Do not keep the live `.env` in the repository. Compose project name is `refraq-prod`.
- The downloaded compose statically pins the version at download time. Treat it as a replaceable artifact. Site knobs belong in `.env`. If wiring must change, use a site-owned `compose.override.yml` (not a Release asset). Do not edit the official compose and expect a later overwrite-upgrade to keep those edits.
- Start: `docker compose pull && docker compose up -d`. Do not `docker compose down -v` unless the site data should be destroyed. Worker and Beat use the same image tag as the API (stamped together).
- Upgrade: download `docker-compose.yaml` and `prometheus.yml` from Latest and overwrite both. Replacing only the Compose file leaves Prometheus without configuration, so the scrape file is replaced with it. Then `docker compose pull && docker compose up -d`. Do not overwrite the live `.env`. Diff that release's `.env.example` and add any new keys by hand. `REFRAQ_MONITOR_PASSWORD` is required and URL-safe (no `@ : / % ? #`); Compose `${REFRAQ_MONITOR_PASSWORD:?set REFRAQ_MONITOR_PASSWORD}` refuses the Postgres collector and the monitor-role one-shot when it is unset. Optional `REFRAQ_PROMETHEUS_URL` defaults to `http://prometheus:9090`. It is the API's series-store URL, not a capacity knob, and it is not grouped with `REFRAQ_HTTP_MAX_INFLIGHT`.
- New installs and this compose persist Postgres on the named volume `refraq_pg` at `/var/lib/postgresql` (the image VOLUME; default PGDATA is `/var/lib/postgresql/18/docker`). `/var/lib/postgresql/data` is not the data directory. A site that already runs with that mount, including one hand-edited to it, keeps its data when compose is replaced, provided the named volume already contains the cluster. A site that only ever used the published v0.1.8 asset (`refraq_pg:/var/lib/postgresql/data`) has its cluster in an anonymous volume; replacing compose with this file does not see that data. Move it once before `up -d`, while the v0.1.8 compose is still in place: stop postgres without removing volumes, and copy the anonymous volume's `18` directory onto `refraq_pg` (`cp -a /var/lib/postgresql/18 /var/lib/postgresql/data/18` through that container's mounts) so the cluster is at `/var/lib/postgresql/18/docker` after the new mount, or dump with `pg_dumpall` and restore. There is no automatic copy.
- Roll back: download compose and `prometheus.yml` from a prior release, not Latest: `https://github.com/hughluang/refraq/releases/download/vX.Y.Z/docker-compose.yaml` and `…/prometheus.yml`, then pull and up.
- Prometheus keeps samples for `15d` or `1073741824` bytes, whichever comes first, on the named volume `refraq_prometheus`. Its `blkio_config` weight is a relative preference under contention, not latency isolation. A second named volume on the same device is not isolation. node_exporter listens on host port `9100` because it uses the host network; block `9100` from everything except the Compose bridge. The Compose file does not publish that port and does not enforce the firewall rule.
- Sites still running an older interpolated compose with `REFRAQ_VERSION` keep that pin until they replace compose with a stamped attachment. After the switch, leftover `REFRAQ_VERSION` in `.env` has no effect.
- The web service listens on host port `3001` (`REFRAQ_WEB_PORT`). It rewrites `/api` to the internal API service `api`, streams `/mcp/metadata` to `mcp` (`REFRAQ_MCP_UPSTREAM`), and streams `/mcp/entity` to `entity-mcp` (`REFRAQ_ENTITY_MCP_UPSTREAM`). Keep local `next dev` on `127.0.0.1:3000` and run `python -m backend.metadata.mcp_http` and `python -m backend.entity.mcp.http` to use the connection URLs copied from the global MCP utility: `{origin}/mcp/metadata` and `{origin}/mcp/entity`.
- Published web images bake `REFRAQ_API_UPSTREAM=http://api:8000` at build time. The site compose also sets the same value at runtime for server-rendering (Site Branding) and sets `REFRAQ_MCP_UPSTREAM=http://mcp:8001` and `REFRAQ_ENTITY_MCP_UPSTREAM=http://entity-mcp:8002`. Compose does not publish the Metadata MCP port or the Entity MCP port.
- `action.http` reaches any address the worker can reach. Egress isolation, including blocking cloud metadata endpoints, is a network-layer duty of the deployment.

## Suggested Reading Order

### Metadata foundation (current next phase)

1. `CONTEXT.md`
2. `docs/business-metadata.md`
3. `docs/business-user-tokens.md`, `docs/business-account.md`
4. `docs/business-management-console.md` (Data access and Monitoring & jobs workspaces)
5. `docs/business-jobs.md`, `docs/business-scheduled-tasks.md`
6. `docs/api-contracts-sources.md`, `docs/api-contracts-jobs.md`, `docs/api-contracts-schedules.md`, `docs/api-contracts-metadata.md`
7. `docs/api-contracts-tokens.md`, `docs/api-contracts-account.md`, `docs/api-contracts-audit.md`, `docs/api-contracts-metadata-mcp.md`
8. `docs/adr/0004-redis-queue-for-ingestion.md`, `docs/adr/0005-app-encrypted-connection-secrets.md`, `docs/adr/0006-celery-platform-async-runtime.md`, `docs/adr/0007-source-owns-catalog-identity.md`, `docs/adr/0008-job-generic-input.md`, `docs/adr/0010-source-owns-access.md`, `docs/adr/0011-encrypted-access-blob-and-connector-spec.md`, `docs/adr/0021-catalog-scope-in-access.md`, `docs/adr/0022-unified-time-contract.md`, `docs/adr/0023-api-problem-details.md`, `docs/adr/0024-normalized-type-mapping.md`, `docs/adr/0027-running-time-limit-on-schedule.md`
9. `docs/backend-layout.md`, `docs/architecture.md`, `docs/modules.md`, `docs/env.md`, `docs/conventions-versions.md`, `docs/conventions-time.md`, `docs/conventions-errors.md`, `docs/conventions-pagination.md`

Treat `docs/product-core/*` as **long-horizon** reference only (files are marked superseded for near-term sequencing).

### Management Foundation auth/RBAC

1. `CONTEXT.md`
2. `docs/architecture.md`
3. `docs/modules.md`
4. `docs/adr/0001-postgres-redis-foundation-stores.md`
5. `backend/admin/console/catalog.py` (module identities), `backend/admin/console/structure.py` (placement), `backend/admin/console/projection.py` (permission filtering)
6. `docs/adr/0003-foundation-upgrade-vs-bootstrap.md` (cite by full filename; another `0003-*.md` exists)
7. `docs/business-login-auth.md`
8. `docs/business-management-console.md`
9. `docs/ui-console-layout.md` (Console main-area width); `docs/ui-console-record-form.md` (record create / show / edit); `docs/ui-console-interaction.md` (actions, notifications, live status, motion, color scheme)
10. `docs/api-contracts-auth.md`
11. `docs/api-contracts-users.md`
12. `docs/api-contracts-roles.md`
13. `docs/api-contracts-console.md`
14. `docs/business-system-parameters.md`, `docs/adr/0028-system-parameters.md`
15. `docs/api-contracts-settings.md`
16. `docs/business-branding.md`, `docs/adr/0034-site-branding-overrides-product-mark.md`
17. `docs/api-contracts-branding.md`
18. `docs/env.md`
