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
  "revision": 1,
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
  "key": "entity:create",
  "description": "Create a Business Entity",
  "group": "entity_assigned",
  "access_level": "write",
  "scope": [
    "site", "assigned_entity"
  ],
  "requires": [
    "entity:write_assigned",
    "entity:read"
  ],
  "data_access": false,
  "privileged": false,
  "read_preset": false
}
```

The catalog owns group order (first occurrence), purpose, scope labels and save dependencies. Access levels are `read`, `write`, `execute` and `manage_permissions`. Risk flags and OAuth presets are descriptive. They do not grant access, determine delegation or define Identity Provider default-role eligibility.

### Error Response

Same HTTP Problem Details shape as other Management Foundation APIs ([`docs/conventions-errors.md`](conventions-errors.md)).

## 3. `GET /permissions`

Purpose: return the fixed Permission catalog for Role editing UIs.

- Permission: `roles:read`

### Response: `200`

The object contains `catalog_revision` (opaque, stable for identical ordered definitions) and `items` (all 61 entries in catalog order). See [Permission evaluation](business-login-auth.md#8-permission-evaluation-rule) for the keys. POST and PATCH require this revision. A stale revision returns `409 PERMISSION_CATALOG_CHANGED`. Reload the catalog and review the draft again.

The Console groups independently of menus. Group selection applies only to visible matches. It previews prerequisites and asks before adding hidden keys or removing dependents. Removing a leaf keeps its prerequisites. The final review covers the entire change against the loaded Role, including automatic changes and the assigned User count at load (including disabled accounts). High-impact additions, new self-grant combinations and loss of the editor's own Console or Role access require confirmation.

### `POST /roles/{id}/preview`

Purpose: compute holder impact of a proposed Permission set without writing.

- Permission: `roles:write`

The response reports `user_count`, cross-Role high-impact combinations among current holders, and whether the editor would lose Console or Role access. Other Roles the holders already have still contribute to the union.

`host:read` views host and Postgres occupancy. It is not implied by `console:access` or `jobs:run`, it is not seeded onto `operator`, and it is not a **Source Access Level**. `sources:access_manage`, `entity:access_manage`, `entity:access_manage_assigned`, and `entity:membership_manage` are granting Permissions. They are not seeded onto `operator`, and a Role that effectively holds one cannot be an Identity Provider default Role. Of these four, only the two Entity policy permissions are delegable. The independent `entity:access_log_read` permission is non-delegable. `entity:write_assigned` requires `entity:read`. `entity:create` requires `entity:write_assigned` and `entity:read`. Catalog meanings for metadata-phase keys: `docs/business-metadata.md` §6 and `docs/business-user-tokens.md`. Platform **Job** / **Scheduled Task** permissions `jobs:read` and `jobs:run`: `docs/business-jobs.md`. Entity keys: `docs/business-entity.md` §6. Entity Data API keys: `docs/api-contracts-entity-data.md`. Entity access control: `docs/business-entity-access.md` §18. Business Domain keys: `docs/business-domains.md` §7.

## 4. `GET /roles`

Purpose: list Role records.

- Permission: `roles:read`

**Offset Page** (locked first, then `key ASC`, `id ASC`). Query params: `limit` (default **50**, max **200**), `offset` (default **0**), optional `q` and `purpose`.

With `purpose=identity_provider_default`, only Roles eligible under `docs/business-identity-providers.md` §6 match. Both eligibility and search apply before counting and paging. Omitting `purpose` includes all Roles matching the search. Any other purpose returns `422 REQUEST_INVALID`. The response shape and `roles:read` requirement are unchanged.

`q` is a case-insensitive substring of `key` or `name`. A blank or whitespace-only `q` is the same as omitting it. `%` and `_` match themselves. `total` counts the filtered set. Ordering and the envelope are unchanged.

### Response: `200`

```json
{
  "items": [
    {
      "id": "role_operator",
      "key": "operator",
      "name": "Operator",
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
      "revision": 1,
      "locked": false,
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
  "catalog_revision": "rev",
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
    "revision": 1,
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
    "revision": 1,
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
  "base_revision": 1,
  "catalog_revision": "rev",
  "name": "Operations",
  "permissions": ["console:access", "dashboard:read", "users:read"]
}
```

Only `name` and `permissions` are optional changes. Omitted fields stay unchanged.
PATCH requires the positive integer `base_revision` in the body, including for renames. DELETE requires the same query parameter. Missing or invalid revisions return `422`. A stale revision returns `409 ROLE_REVISION_CONFLICT` without writing. Fetch the latest Role and explicitly review any reapplication of local changes. Never resubmit a stale snapshot automatically. On delete, refresh the list and require a new decision.

Creation starts at revision 1. Each effective update increments it once. Equal names and permission sets leave it unchanged. Role creation, effective updates and deletion write `role.create`, `role.update` and `role.delete` in the same transaction as the Role. The audit includes actor and token attribution, Role id and key, catalog revision, old and new name and revision, and permissions added and removed.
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
    "revision": 2,
    "locked": false,
    "user_count": 1
  }
}
```

### Failure Responses

`400 ROLE_INVALID_PERMISSION` if any permission is outside the catalog, or if a selected permission is missing a required dependency (`entity:write_assigned` requires `entity:read`; `entity:create` requires `entity:write_assigned` and `entity:read`). `detail` names the missing keys.

`403 ROLE_LOCKED` if the role is locked and permissions would change (name-only updates on locked roles may still be rejected for simplicity; this slice rejects any PATCH on locked roles).

`404 ROLE_NOT_FOUND`

`409 IDENTITY_PROVIDER_DEFAULT_ROLE_FORBIDDEN` if the update would disqualify a Role used as a default by any Identity Provider.

## 8. `DELETE /roles/{id}?base_revision=1`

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
- Hierarchical / inherited roles
- A Grant that binds a Role to one Source. Source instance access is **Source Membership** (`docs/business-metadata.md` §6)
