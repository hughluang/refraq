# refraq API Contracts: Account Center

## 1. Purpose

Self-service endpoints for the current authenticated **User** (Account Center). No Role permission beyond authentication is required for these routes. Callers may use Session cookie or User PAT Bearer.

Business rules: `docs/business-account.md`.

The Console account menu opens `/console/account` (`account.show`, `console:access`). The identity-only modules `account` and `tokens` do not appear in Console Navigation. Account Center links to the global MCP utility (`mcp`, `/console/mcp`) and does not call `GET /mcp/metadata/catalog` or `GET /mcp/entity/catalog`.

Related: `docs/api-contracts-auth.md` (Current User Summary), `docs/api-contracts-tokens.md` (PAT section in the UI).

## 2. Transport

Same as other protected APIs: JSON success bodies, Session **or** PAT, `401` when unauthenticated. HTTP failures: [`docs/conventions-errors.md`](conventions-errors.md).

## 3. `PATCH /account/profile`

Purpose: update the caller’s `display_name`, `email`, `locale`, and/or `display_timezone`.

### Request

```json
{
  "display_name": "Alice",
  "email": "alice@example.com",
  "locale": "zh-CN",
  "display_timezone": "Asia/Shanghai"
}
```

- At least one of `display_name`, `email`, `locale`, `display_timezone` must be present.
- `email` may be `null` or `""` to clear; empty string is stored as null.
- `locale` must be a supported code (`zh-CN`, `en-US`).
- `display_timezone` may be `null` or `""` to clear (follow browser in Console). When set, it must be a current id from `GET /time-zones` or one of that id's `aliases`. The stored and returned value is the current id (`Asia/Calcutta` is stored as `Asia/Kolkata`).

### Success Response: `200`

```json
{
  "user": {
    "id": "user_002",
    "account": "alice",
    "display_name": "Alice",
    "email": "alice@example.com",
    "locale": "zh-CN",
    "display_timezone": "Asia/Shanghai",
    "roles": [
      {
        "id": "role_operator",
        "key": "operator",
        "name": "Operator"
      }
    ],
    "roles_revision": 1,
    "permissions": ["console:access", "dashboard:read"],
    "identity_source": "local"
  }
}
```

Shape matches Current User Summary (`docs/api-contracts-auth.md`) including `email`, `locale`, and `display_timezone`.

### Failure Responses

| Status | Code | When |
| --- | --- | --- |
| `400` | `ACCOUNT_PROFILE_EMPTY` | No updatable fields provided |
| `400` | `ACCOUNT_INVALID_LOCALE` | `locale` not in the supported catalog |
| `400` | `ACCOUNT_INVALID_DISPLAY_TIMEZONE` | `display_timezone` is not a current zone id or a known alias |
| `400` | `ACCOUNT_INVALID_DISPLAY_NAME` | `display_name` empty or too long |
| `401` | auth codes | Missing/invalid Session or PAT |

## 4. `POST /account/password`

Purpose: change the caller’s local password.

### Request

```json
{
  "current_password": "old-secret",
  "new_password": "new-secret"
}
```

### Success Response: `200`

```json
{
  "success": true
}
```

Side effects: password hash updated; all other Sessions for this User are deleted; the **current** Session cookie remains valid.

### Failure Responses

| Status | Code | When |
| --- | --- | --- |
| `400` | `ACCOUNT_PASSWORD_NOT_LOCAL` | `identity_source` is not `local` |
| `400` | `ACCOUNT_PASSWORD_INVALID` | Current password wrong, or new password empty/invalid |
| `401` | auth codes | Unauthenticated |
| `400` | `ACCOUNT_PASSWORD_SESSION_REQUIRED` | Authenticated without a Session cookie (e.g. PAT-only); password change needs a Session for S1 |

Password change requires a valid **Session** cookie (not PAT-only) so the current session id can be retained under S1.

## 5. `GET /account/groups`

Purpose: the caller’s own **User Group** memberships, for Console narrowing (“view as”). Authentication only (Session or User PAT). Does not require `users:read`. Does not list other Users’ groups and does not list the tenant catalog.

### Success Response: `200`

```json
{
  "groups": [
    { "id": "grp_01HZX", "key": "east_sales", "name": "East sales" }
  ]
}
```

`groups` is sorted by `key`, then `id`, the same order as `GET /users/{id}/groups`. Each item is `id`, `key`, and `name` only.

### Failure Responses

| Status | Code | When |
| --- | --- | --- |
| `401` | auth codes | Missing/invalid Session or PAT |

## 6. `GET /time-zones`

Purpose: the shared IANA zone catalog used by **Display Timezone** and by the `schedule_timezone` **System Parameter** enum.

Permission: `console:access`.

### Success Response: `200`

```json
{
  "items": [
    { "id": "Europe/Kyiv", "aliases": ["Europe/Kiev"] },
    { "id": "UTC", "aliases": ["Etc/UTC", "Zulu"] }
  ]
}
```

`id` values are the zones in tzdata `zone1970.tab` plus `UTC`, sorted. `aliases` are historical link names that resolve to that id. `Factory`, `localtime`, and POSIX aliases such as `US/Eastern` are not ids.

### Failure Responses

| Status | Code | When |
| --- | --- | --- |
| `401` | auth codes | Missing/invalid Session or PAT |
| `403` | `AUTH_FORBIDDEN` | Authenticated but lacking `console:access` |

## 7. Non-Goals

- Forgot-password / reset links
- Email verification
- Admin changing another User’s password via this route (use future admin flows if needed)
