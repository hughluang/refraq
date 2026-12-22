# refraq API Contracts: Roles And Permissions

## 1. Purpose

This document defines Role management and the Permission catalog for the **Management Foundation**.

Endpoints are gated by `roles:read` and `roles:write`. `roles:read` permits catalog listing and makes the Roles module (`roles`, `/console/roles`) visible in Identity & access (`identity`).

Transport rules match `docs/api-contracts-auth.md` §2.

## 2. Shared Response Shapes

### Role Summary

```json
{
  "id": "role_operator",
  "key": "operator",
  "name": "Operator",
  "permissions": ["console:access", "dashboard:read"],
  "locked": false,
  "user_count": 1
}
```

`locked` is `true` only for the system role `super_admin`.
For `super_admin`, `permissions` in API responses is the **effective** full Permission catalog (by identity), not the stored list.
`user_count` is the number of Users currently referencing the Role.

### Permission Catalog Entry

```json
{
  "key": "users:read",
  "description": "List and view users"
}
```

### Error Response

Same HTTP Problem Details shape as other Management Foundation APIs ([`docs/conventions-errors.md`](conventions-errors.md)).

## 3. `GET /permissions`

Purpose: return the fixed Permission catalog for Role editing UIs.

- Permission: `roles:read`

### Response: `200`

```json
{
  "items": [
    { "key": "console:access", "description": "Sign in to the Management Console" },
    { "key": "dashboard:read", "description": "View the console home" },
    { "key": "users:read", "description": "List and view users" },
    { "key": "users:write", "description": "Create users and change user status" },
    { "key": "roles:read", "description": "List roles and the permission catalog" },
    { "key": "roles:write", "description": "Create, update, and delete roles" },
    { "key": "settings:read", "description": "View platform system parameters" },
    { "key": "settings:write", "description": "Change platform system parameters" },
    { "key": "branding:read", "description": "View site branding configuration" },
    { "key": "branding:write", "description": "Change and reset site branding and assets" },
    { "key": "sources:read", "description": "List and view Sources (non-secret fields)" },
    { "key": "sources:write", "description": "Create, update, and hard-delete (disabled only) Sources; set secrets; run reachability tests; creating a database Source also inserts the product-default structure Scheduled Task" },
    { "key": "sources:access_manage", "description": "Manage Source memberships and Source access levels" },
    { "key": "metadata:read", "description": "Browse catalog objects, semantics, and joins" },
    { "key": "metadata:write", "description": "Write semantics and join edges" },
    { "key": "jobs:run", "description": "Enqueue and manage Jobs; manage domain Scheduled Tasks" },
    { "key": "query:run", "description": "Run controlled read-only SQL against a Source endpoint" },
    { "key": "catalog:sample", "description": "Run Catalog Sample (structured live peek) on a Catalog Object" },
    { "key": "tokens:read", "description": "List own User PAT metadata" },
    { "key": "tokens:write", "description": "Create, deactivate, restore, and soft-delete (deactivated only) own User PATs" },
    { "key": "audit:read", "description": "Read management audit events" },
    { "key": "identity_providers:read", "description": "View identity providers" },
    { "key": "identity_providers:write", "description": "Create, update, test, and delete identity providers" },
    { "key": "model_services:read", "description": "View Model Services and embedding purpose state" },
    { "key": "model_services:write", "description": "Create, update, test, activate, close, open, clean, rebuild, and delete Model Services" },
    { "key": "domain:read", "description": "List and view Business Domains, Domain Relations, and cross-domain couplings" },
    { "key": "domain:write", "description": "Create, update, reorder, transfer, and delete Business Domains" },
    { "key": "entity:read", "description": "Read Business Entity definitions, versions, and attributes" },
    { "key": "entity:write", "description": "Create and save unpublished Business Entity definitions, publish, open versions, deprecate, and delete a never-published definition" },
    { "key": "entity:write_assigned", "description": "Manage definitions of assigned Business Entities" },
    { "key": "entity:create", "description": "Create a Business Entity" },
    { "key": "entity:drop_table", "description": "Enqueue an Entity Table drop" },
    { "key": "entity:access_manage", "description": "Manage Entity access ladders, profiles, grants, and restrictions" },
    { "key": "entity:access_manage_assigned", "description": "Manage access policy of assigned Business Entities" },
    { "key": "entity:access_log_read", "description": "Read site-wide Entity access logs, consumer identities, and SQL summaries" },
    { "key": "entity:membership_manage", "description": "Assign Entity Memberships" },
    { "key": "entity:data_read", "description": "Entity Data API schema, get, and query" },
    { "key": "entity:data_write", "description": "Entity Data API write verbs (required together with entity:data_read)" },
    { "key": "channel:read", "description": "Read Data Channels, drafts, versions, and run lists" },
    { "key": "channel:write", "description": "Create, edit, save drafts, validate, publish, delete Data Channels, change the activation switch, start on-demand runs, and cancel channel runs; reference an existing Webhook, Email Account, or HTTP Account" },
    { "key": "channel:code_write", "description": "Add or edit a Data Channel Code node, and publish a draft that contains one" },
    { "key": "channel:source_query", "description": "Add or edit a Data Channel live Source query node, and publish a draft that contains one" },
    { "key": "tag:read", "description": "List and view Tags" },
    { "key": "tag:write", "description": "Create, rename, describe, and delete Tags" },
    { "key": "webhook:read", "description": "List and view Webhooks" },
    { "key": "webhook:write", "description": "Create, update, test, and delete Webhooks" },
    { "key": "email_account:read", "description": "List and view Email Accounts" },
    { "key": "email_account:write", "description": "Create, update, test, and delete Email Accounts" },
    { "key": "http_account:read", "description": "List and view HTTP Accounts" },
    { "key": "http_account:write", "description": "Create, update, and delete HTTP Accounts" },
    { "key": "inbound_credential:read", "description": "List and view Inbound Credentials" },
    { "key": "inbound_credential:write", "description": "Create, update, and delete Inbound Credentials" },
    { "key": "host:read", "description": "View host and Postgres occupancy" }
  ]
}
```

`host:read` views host and Postgres occupancy. It is not implied by `console:access` or `jobs:run`, it is not seeded onto `operator`, and it is not a **Source Access Level**. `sources:access_manage`, `entity:access_manage`, `entity:access_manage_assigned`, and `entity:membership_manage` are granting Permissions. They are not seeded onto `operator`, and a Role that effectively holds one cannot be an Identity Provider default Role. Of these four, only the two Entity policy permissions are delegable. The independent `entity:access_log_read` permission is non-delegable. `entity:write_assigned` requires `entity:read`. `entity:create` requires `entity:write_assigned` and `entity:read`. Catalog meanings for metadata-phase keys: `docs/business-metadata.md` §6 and `docs/business-user-tokens.md`. Platform **Job** / **Scheduled Task** permission `jobs:run`: `docs/business-jobs.md`. Entity keys: `docs/business-entity.md` §6. Entity Data API keys: `docs/api-contracts-entity-data.md`. Entity access control: `docs/business-entity-access.md` §18. Business Domain keys: `docs/business-domains.md` §7.

## 4. `GET /roles`

Purpose: list Role records.

- Permission: `roles:read`

**Offset Page** (locked first, then `key ASC`, `id ASC`). Query params: `limit` (default **50**, max **200**), `offset` (default **0**), optional `q`.

`q` is a case-insensitive substring of `key` or `name`. A blank or whitespace-only `q` is the same as omitting it. `%` and `_` match themselves. `total` counts the filtered set. Ordering and the envelope are unchanged.

### Response: `200`

```json
{
  "items": [
    {
      "id": "role_super_admin",
      "key": "super_admin",
      "name": "Super Admin",
      "permissions": [
        "console:access",
        "dashboard:read",
        "users:read",
        "users:write",
        "roles:read",
        "roles:write",
        "settings:read",
        "settings:write"
      ],
      "locked": true,
      "user_count": 1
    }
  ],
  "total": 1,
  "limit": 50,
  "offset": 0
}
```

## 5. `POST /roles`

Purpose: create a Role.

- Permission: `roles:write`

### Request

```json
{
  "key": "analyst",
  "name": "Analyst",
  "permissions": ["console:access", "dashboard:read"]
}
```

`key` must be a stable slug (`[a-z][a-z0-9_]*`, max 64).
`permissions` must be a subset of the catalog; duplicates are ignored; unknown keys are rejected.

### Success Response: `201`

```json
{
  "role": {
    "id": "role_analyst",
    "key": "analyst",
    "name": "Analyst",
    "permissions": ["console:access", "dashboard:read"],
    "locked": false,
    "user_count": 0
  }
}
```

### Failure Responses

`400 ROLE_INVALID_KEY` if the key format is invalid.

`400 ROLE_INVALID_PERMISSION` if any permission is outside the catalog, or if a selected permission is missing a required dependency (`entity:write_assigned` requires `entity:read`; `entity:create` requires `entity:write_assigned` and `entity:read`). `detail` names the missing keys.

`409 ROLE_KEY_DUPLICATE` if the key already exists.

## 6. `GET /roles/{id}`

Purpose: fetch one Role.

- Permission: `roles:read`

### Success Response: `200`

```json
{
  "role": {
    "id": "role_operator",
    "key": "operator",
    "name": "Operator",
    "permissions": ["console:access", "dashboard:read"],
    "locked": false,
    "user_count": 1
  }
}
```

### Failure Responses

`404 ROLE_NOT_FOUND`

## 7. `PATCH /roles/{id}`

Purpose: update display name and/or permissions.

- Permission: `roles:write`

### Request

```json
{
  "name": "Operations",
  "permissions": ["console:access", "dashboard:read", "users:read"]
}
```

Both fields are optional; omitted fields stay unchanged.
`key` cannot be changed via this endpoint.
Locked roles (`super_admin`) reject permission changes with `403 ROLE_LOCKED`.

### Success Response: `200`

```json
{
  "role": {
    "id": "role_operator",
    "key": "operator",
    "name": "Operations",
    "permissions": ["console:access", "dashboard:read", "users:read"],
    "locked": false,
    "user_count": 1
  }
}
```

### Failure Responses

`400 ROLE_INVALID_PERMISSION` if any permission is outside the catalog, or if a selected permission is missing a required dependency (`entity:write_assigned` requires `entity:read`; `entity:create` requires `entity:write_assigned` and `entity:read`). `detail` names the missing keys.

`403 ROLE_LOCKED` if the role is locked and permissions would change (name-only updates on locked roles may still be rejected for simplicity; this slice rejects any PATCH on locked roles).

`404 ROLE_NOT_FOUND`

## 8. `DELETE /roles/{id}`

Purpose: delete a Role.

- Permission: `roles:write`

### Success Response: `204`

Empty body.

### Failure Responses

`403 ROLE_LOCKED` if the role is the locked system role.

`409 ROLE_IN_USE` if any User still references the role.

`404 ROLE_NOT_FOUND`

## 9. Non-Goals

- Free-form permission strings outside the catalog
- Multi-role assignment to a User
- Hierarchical / inherited roles
- A Grant that binds a Role to one Source. Source instance access is **Source Membership** (`docs/business-metadata.md` §6)
