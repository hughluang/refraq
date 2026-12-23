# refraq API Contracts: Management Audit

## 1. Purpose

Read API for **Management Audit Events** including Role, metadata foundation and User PAT operations.

Business rules: `docs/business-metadata.md` §13.
Permission: `audit:read`.
Auth: Session or User PAT.
HTTP protocol failures: [`docs/conventions-errors.md`](conventions-errors.md).

## 2. Event Shape

```json
{
  "id": "aud_01",
  "created_at": "2026-08-05T02:10:00Z",
  "actor_user_id": "user_001",
  "actor_token_id": null,
  "resource_type": "source",
  "resource_id": "src_mes_prod",
  "action": "secret.rotate",
  "result": "success",
  "detail": {
    "summary": "Source secret rotated"
  }
}
```

Rules:

- Role writes record `role.create`, `role.update` and `role.delete` atomically with their changes. The detail identifies the Role key, catalog revision, previous and resulting revisions and names, and added and removed permission keys. No-op updates, conflicts and failures produce no success event.
- User Role assignment writes record `user.roles_replace` or `user.roles_patch` in the same transaction as the assignment. The detail identifies the target User, previous and resulting Role sets, added and removed Role ids, previous and resulting `roles_revision`, and a batch id when the change is part of a bulk operation. A no-op assignment produces no success event. Audit failure rolls the assignment back.
- The 0138 migration records one `permission_catalog.migrate` event with separate Role and OAuth client counts and per-permission additions.
- The multi-Role assignment migration records one `user_roles.migrate` event that identifies the migration source and the number of copied assignments.

- `detail` must not contain plaintext secrets or full PAT secrets.
- Controlled query events may store SQL summary/hash and row truncation flags, not Source passwords.
- `actor_token_id` set when the action was authenticated via User PAT.

## 3. Endpoints

### `GET /audit/events`

- Permission: `audit:read`
- Query filters: `resource_type`, `actor_user_id`, `from`, `to`, `action`, pagination cursors/limit

Response `200`:

```json
{
  "items": [],
  "next_cursor": null
}
```

### `GET /audit/events/{id}`

- Permission: `audit:read`
- Response: single event shape

## 4. Non-Goals

- Streaming SIEM export
- Mutualized login/Settings audit completeness in this phase
- Client-side integrity proofs
