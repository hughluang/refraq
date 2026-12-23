# refraq Business Rules: User PAT

## 1. Scope

This document defines **User PAT** (personal access token) rules for non-browser access to refraq APIs and MCP.

Related:

- Session / login: `docs/business-login-auth.md`
- Metadata foundation consumers: `docs/business-metadata.md`
- API shapes: `docs/api-contracts-tokens.md`
- Terminology: `docs/glossary.md`

Client (machine principal) credential management remains out of scope.

## 2. Decision

- Management Console continues to use server-managed **Session** cookies.
- Agents, scripts, and MCP clients can use a **User PAT** with `Authorization: Bearer <token>`.
- A PAT authenticates a **User** and evaluates the same Role **Permission** catalog as Session-backed requests.
- Do not reuse the Session id as a Bearer token.
- Do not model PAT as a **Client**.

## 3. Token Model

| Field | Notes |
| --- | --- |
| id | Stable id |
| user_id | Owning User |
| name | Operator-visible label |
| token_hash | Server-side hash only; plaintext shown once at creation |
| prefix | Non-secret prefix for identification in lists |
| scopes | Optional future narrowing; v1 inherits full Role permissions |
| expires_at | Null, or a future Instant. Null does not expire |
| revoked_at | Null until deactivated; cleared on restore |
| deleted_at | Null until soft-deleted; never cleared |
| created_at / last_used_at | Operational |

Rules:

- Plaintext token is returned **only** in the create response.
- List/get APIs return metadata never the secret.
- List APIs omit soft-deleted tokens (`deleted_at` set); management APIs treat them as not found.
- **Deactivate** sets `revoked_at` and is immediate for subsequent requests; **restore** clears `revoked_at`.
- **Delete** is allowed only while the token is deactivated (`revoked_at` set). It is soft: sets `deleted_at`, hides the token from the UI/list, keeps the row in the database, and cannot be restored through the product surface.
- Create requires `expires_at`. Null means the token does not expire. A non-null value that is not later than now is rejected. Omitting the field is invalid.
- Expired, deactivated, or soft-deleted tokens yield `401` with a distinct stable error code. A null `expires_at` is not expired.
- Disabled Users cannot authenticate with PAT.
- Users without `console:access` may still use PAT for permitted API/MCP calls if their Role includes the relevant resource permissions; Console login rules are unchanged.

## 4. Permissions And Console Surface

| Permission | Meaning |
| --- | --- |
| `tokens:read` | List own PAT metadata |
| `tokens:write` | Create, deactivate, restore, and soft-delete (deactivated only) own PATs |

- Users manage **only their own** tokens in this phase (no admin impersonation API).
- The identity-only Console Module `tokens` supplies the action checks for **User PAT** management inside **Account Center** (`/console/account`, `docs/business-account.md`). It has no page route (`routes.list` is null) and appears in neither workspaces nor global utilities.
- The global MCP utility (`mcp`, `/console/mcp`) requires `console:access`, not token-management permissions.
- Account Center shell access does not require `tokens:*`; the Token section is shown only when the caller has `tokens:read`.

## 5. Transport And Auth Resolution

- The general API and the **Entity Data API** accept a valid Session cookie or User PAT Bearer. OAuth delegation is a separate Bearer option: the general API requires `api` and the Data API requires `data_api`. A PAT does not need a resource-specific exchange (`docs/business-oauth-delegation.md`).
- Exactly one principal resolution path per request; do not mix partial credentials in conflicting ways.
- `last_used_at` is written when Bearer resolution accepts the PAT: the token exists, is not deactivated, is not soft-deleted, is not expired, and its User is active. An invalid, expired, deactivated, or soft-deleted PAT does not update `last_used_at`, and neither does a PAT whose User is not active. A request that authenticates by Session, and therefore never resolves the Bearer, does not update it. The Console verify control calls `GET /auth/me` with credentials omitted, so a resolved PAT records last use even when the Console then reports that the token belongs to a different user.
- Metadata MCP (`/mcp/metadata`) and Entity MCP (`/mcp/entity`) accept a User PAT or a **Delegated Access Token** bound to that endpoint in `Authorization: Bearer`. A Session cookie does not authenticate MCP. A missing, invalid, or wrong-resource Bearer returns HTTP `401` before any protocol method.
- MCP tools use the same Permission catalog as HTTP after the PAT is resolved.
- Audit events for PAT create/deactivate/restore/delete and for actions performed via PAT record the User id (and token id where relevant, never plaintext). **Entity Data API** calls do not produce **Management Audit Event**s; each call that reaches the access decision appends an Entity Access Log record carrying the User id and, for Bearer calls, the credential id (`docs/business-entity-access.md` §16).

## 6. Relation To Entity Access Control

- A PAT resolves to its User; Entity data access is then the User's effective **Access Grant**s through the User directly, every Role the User holds, and the User's **User Group**s (`docs/business-entity-access.md` §9.2). A PAT reaches exactly the Entity rows, columns, and cells its User reaches.
- A PAT does not carry its own grants and does not narrow them. A request may narrow per call with the Entity Data API `narrow` key; that only reduces.
- Deactivating or deleting a PAT stops its access immediately; it does not change the User's grants.
- Binding a token to a subset of the User's identities is outside this document (§7).

## 7. Non-Goals

- OAuth2 / OIDC authorization code flows
- Refresh-token pairs as a separate product surface
- Client credentials / machine tokens
- Admin listing of all users’ plaintext-capable tokens
- Scope narrowing UI (may be added later; v1 = Role permissions)
- Binding a PAT to a subset of its User's Roles, User Groups, or Entity grants
- Hard-delete or admin restore of soft-deleted PATs

## 8. References

- `docs/api-contracts-tokens.md`
- `docs/api-contracts-auth.md` (Session remains cookie-based)
- `docs/business-account.md`
- `docs/business-metadata.md`
- `docs/business-entity-access.md`
