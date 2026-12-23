# refraq Business Rules: Login And Permissions

## 1. Scope

This document defines the Management Foundation access slice for `refraq`:

- User identity (people)
- login and session rules
- Role as a first-class entity
- fixed Permission catalog and evaluation

This slice belongs to the **Management Foundation**, the enabling layer of refraq. The product identity is defined by **Data Product Capabilities**, not by login or permission features.

These rules are the working source of truth unless superseded by a later ADR or business document.

## 2. User Model

The current slice models people as **User** records.

Recommended User fields:

- `id`: unique identifier
- `account`: unique login account, initially treated as a username
- `display_name`: name shown in UI
- `password_hash`: stored server-side only; nullable for federated identity
- `role_ids`: the User's Role assignment set (`user_roles`; empty means no Role)
- `roles_revision`: assignment version, starting at 1 and increasing only when the Role set actually changes
- `status`: `active` or `disabled`
- `identity_source`: `local`, `oidc`, or `system`. `local` permits password login. `oidc` does not. `system` is the single **System Identity**

### 2.1 System Identity

The platform has exactly one User with `identity_source` `system`, account `system`, and id `usr_system`. It has no password, no Role, and cannot sign in, hold a Session, or hold a **User PAT**. It cannot be edited, disabled, deleted, or assigned a Role. User lists omit it unless the request asks to include it.

It exists so background work can pass **Entity Access Control** as a real subject instead of a bypass. It holds one locked **Access Grant** on every published **Business Entity** (`docs/business-entity-access.md` §17). A **Data Channel** run reads and writes Entity Tables as this User.
- `last_login_at`: latest successful login timestamp, nullable

A User whose Role permission union lacks `console:access` cannot obtain a Management Console session. A User may hold `entity:data_read` and `entity:access_manage_assigned` without `console:access`; that is a valid external-application grant.

A federated User is still a refraq User: the Identity Provider asserts identity, while refraq issues the Session and evaluates Role and Permission. One User may have at most one external identity binding; the binding key is `(issuer, subject)`, not `account` or email. See `docs/business-identity-providers.md`.

## 3. Login Identifier Rule

The first version uses a single `account` field for login.

Reason:

- Smaller contract
- Easier backend and UI implementation
- Keeps the internal account identifier independent from external federation and future login identifiers

## 4. Successful Login Rule

Login succeeds only when all conditions are true:

1. `account` exists
2. password matches (for `identity_source=local`), or a validated OIDC assertion resolves to the User external identity
3. User status is `active`
4. The union of the User's Roles includes `console:access`

On success, the system must:

- create a new session
- update `last_login_at`
- return the current user summary (including resolved permissions)
- set a session cookie for subsequent requests

## 5. Failed Login Rule

Login fails when:

- account does not exist
- password is wrong
- account is disabled
- the User's Role permission union lacks `console:access`

Behavior:

- invalid account and wrong password use the same external error wording
- disabled accounts return a distinct business error
- missing console access returns a distinct business error (`AUTH_CONSOLE_ACCESS_REQUIRED`)
- no detail should reveal password rules or internal storage details

## 6. Session Rule

The first version uses server-managed sessions.

Session rules:

- session is created on successful login
- Console browser flows use a **Session**; protected APIs also support Bearer credentials as specified in §12
- logout invalidates the current session (does not deactivate or soft-delete PATs unless a separate token action is performed)
- expired or invalid sessions behave as unauthenticated
- disabling a User invalidates all of that User's Sessions and revokes all Delegated Access Tokens immediately; a disabled User's Session, PAT, or delegated token cannot authenticate (`401`)
- re-enabling a User does not restore prior sessions; the User must sign in again (existing non-deactivated, non-deleted PATs remain subject to expiry/deactivate/delete rules in the tokens doc)

Recommended first-version session policy:

- absolute lifetime: the effective `admin_session_ttl_hours` **System Parameter**, seeded 12 hours (range 1–168), measured from session creation. Requests do not move it
- idle lifetime: the effective `admin_session_idle_minutes` **System Parameter**, seeded 30 minutes (range 5–120), measured from the last authenticated request. A request renews only this clock
- both values are copied onto the **Session** at creation. Later parameter edits do not rewrite sessions already open
- a session stored before this record shape (plain user id only) keeps its original absolute expiry and does not use the idle clock
- multiple simultaneous sessions are allowed unless later restricted
- Session cookie `Secure` follows browser-facing HTTPS stamped by the Console `/api` rewrite (`REFRAQ_BROWSER_FACING_PROTO` → `X-Forwarded-Proto`, then the request URL scheme), not `REFRAQ_ENV` and not client-supplied forwarded headers. HTTP self-deploy must keep the Session; set `REFRAQ_BROWSER_FACING_PROTO=https` when TLS terminates in front of the Console.
- OIDC callback origin uses that proto plus `REFRAQ_BROWSER_FACING_HOST` (stamped as `X-Forwarded-Host`). When the host is unset, only a loopback Host is accepted so a client-supplied `Host` cannot become `redirect_uri`. Set the host on web and API for any non-loopback Console URL.

Frontend navigation around the session boundary:

- the only return-path query param is `from` (same-origin relative path)
- successful login uses a hard (document) navigation to the validated `from` path
- successful logout uses a hard (document) navigation to `/login`
- the console client guard must not emit Refine's `to` query param after auth failure
- when a session becomes invalid while a cookie may still be present, the client redirects to `/login` with a validated `from` path and `error=AUTH_SESSION_EXPIRED`
- the Management Console may paint the AppShell before `GET /auth/me` returns: `proxy.ts` already gates on cookie presence, and `authProvider.check` is optimistic (does not await `/auth/me`)
- only protected Console documents fetch Session identity; public pages such as `/login` and `/403` stay anonymous and must never hard-navigate to login on `401`
- `GET /auth/me` is time-bounded; a timeout is a non-401 load-error terminal with retry, not a logout
- opening `/login` with a valid Session enters the Console at the validated `from` path
- opening `/login` when `GET /auth/me` fails with a non-401 error (network / 5xx / timeout) is a load-error terminal with retry, not the login form and not a logout
- the client waits for permissions and Console Module Identities before rendering page content. It checks the action registered for the route or alias, independently of list visibility. A denied action shows the forbidden state instead of module content or a data-fetch error
- the client may keep a tab-scoped **User** display summary in `sessionStorage` for UX only (account / display name / locale / display timezone). This is not a **Session**; the Session remains the HttpOnly cookie. Permissions and role fields are not persisted there and must come from login or `/auth/me`
- an invalid Session still yields `401` `AUTH_UNAUTHENTICATED` on API calls: the client clears the display summary and hard-navigates once to `/login` with a validated `from` path and `error=AUTH_SESSION_EXPIRED`. The login page states that the session ended. Other `401` codes (wrong password, invalid PAT) do not use this redirect. `/login` and `/403` never hard-navigate to login on `401`
- losing `console:access` while a Session cookie remains (`403` on `GET /console/navigation` or `GET /console/module-identities`) puts the shell in the forbidden state. An empty `sections` array is not a refusal; the global MCP utility remains available
- a `GET /auth/me` failure that is not `401` (network / 5xx), while permissions have not yet loaded this tab, is an explicit load-error terminal in the shell with retry; it is not an infinite skeleton and not a logout

## 7. Role Model

Role is a first-class entity. Each User may hold zero or more Roles (`user_roles`). Each Role may be assigned to zero or more Users. All assigned Roles take effect together. There is no primary Role, active Role, Role priority, Role inheritance, or override order. Users do not hold Permissions directly. User Groups do not hold Roles.

Effective Permissions are the union of `effective_permissions(role)` for every assigned Role. Duplicate keys are removed. Removing one source leaves the remaining sources in force. Role order does not change the result. Returned Role and Permission collections are deterministically sorted. A User with no Role has an empty Permission set. If any assigned Role is `super_admin`, the User holds the full Permission catalog by identity. `super_admin` still follows Entity data grant rules.

Each Role independently satisfies Permission catalog dependencies. What that User can do on one **Source** is those keys intersected with the **Source Access Level** from **Source Membership** (`docs/business-metadata.md` §6). The level never adds a key.

A caller with `users:write` may replace a User's Role set (`PUT /users/{id}/roles`) or add and remove Roles for up to 200 Users (`PATCH /users/role-assignments`) as specified in `docs/api-contracts-users.md`. An empty set means no Role. The **System Identity** cannot be assigned a Role. The last active local User who holds `super_admin` cannot lose that Role. A change takes effect on the next request. It does not invalidate Sessions or **User PAT**s. Existing personal tokens follow the latest Permission set and may gain capability after a Role is added.

A User may also belong to any number of **User Group**s and carry **Subject Attribute** values. Groups and attributes carry no Permission; they exist so **Access Grant**s and row rules on Business Entity data can name populations and facts that do not match a Role (`docs/business-entity-access.md` §2). They are managed under `users:read` / `users:write`.

### Locked system role: `super_admin`

- **System Role**: product-owned; identity is stable (`id` / `key`)
- Inserted by **Site Bootstrap** when the role store is empty (stored `permissions` may be empty; not authoritative)
- **Foundation Upgrade** ensures the identity row exists (`locked`, stable id/key/name) — it does **not** grant Super Admin access by rewriting a stored permission list
- Effective permissions are definitionally the full Permission catalog whenever `key == super_admin`
- `key` cannot be changed via Role APIs
- Cannot be deleted
- Permissions cannot be edited via Role APIs (`ROLE_LOCKED`)

### Seeded ordinary role: `operator`

- Inserted by **Site Bootstrap** when the role store is empty, with `console:access` and `dashboard:read`
- Display name and permissions are editable
- **Foundation Upgrade** never resets this role
- May be deleted only when no User is assigned to it

### Custom roles

- Creatable in the Management Console when the caller has `roles:write`
- Permissions chosen only from the fixed catalog
- Deletion forbidden while any User still references the role

`viewer` is not seeded. Operators may recreate an equivalent role via the Role UI if needed.

## 8. Permission Evaluation Rule

Permission must be checked in backend using `resource + action` strings from the union of the User's Roles.

Fixed Permission catalog (Foundation + metadata foundation extensions):

- `console:access`
- `dashboard:read`
- `users:read`
- `users:write`
- `roles:read`
- `roles:write`
- `settings:read`
- `settings:write`
- `branding:read` / `branding:write`
- `sources:read` / `sources:write`
- `sources:access_manage`
- `metadata:read` / `metadata:write`
- `jobs:read` / `jobs:run`
- `dictionary:read` / `dictionary:write`
- `type_mapping:read` / `type_mapping:write`
- `sources:data_read`
- `host:read`
- `query:run`
- `catalog:sample`
- `tokens:read` / `tokens:write`
- `audit:read`
- `identity_providers:read` / `identity_providers:write`
- `oauth_client:read` / `oauth_client:write`
- `model_services:read` / `model_services:write`
- `domain:read` / `domain:write`
- `entity:read` / `entity:write` / `entity:write_assigned` / `entity:create` / `entity:drop_table`
- `entity:access_manage` / `entity:access_manage_assigned`
- `entity:access_log_read`
- `entity:membership_manage`
- `entity:data_read` / `entity:data_write`
- `channel:read` / `channel:write`
- `channel:code_write` / `channel:source_query`
- `tag:read` / `tag:write`
- `webhook:read` / `webhook:write`
- `email_account:read` / `email_account:write`
- `http_account:read` / `http_account:write`
- `inbound_credential:read` / `inbound_credential:write`

Rules:

- Read and mutation permissions are independent. The only Role save dependencies are the Entity create and assigned-definition rules below. Execution checks, Source levels, Entity Membership and Access Grants still apply separately.
- New permissions enter the catalog in code/docs first; Role UI only checkboxes catalog entries
- Free-form permission strings are rejected
- Frontend checks are UX only; backend remains authoritative
- Seeded `operator` keeps `console:access` + `dashboard:read` only (no `settings:*`, no metadata write/query/sample/token/audit, and no `entity:*` by default). `entity:drop_table`, `entity:data_read`, and `entity:data_write` are not seeded onto `operator`. `entity:drop_table` is not implied by `entity:write`. `entity:data_read` / `entity:data_write` are not implied by `entity:read` / `entity:write` (or the reverse).
- `identity_providers:read` lists configured providers and the protocol spec; `identity_providers:write` creates, updates, tests, enables, disables, and deletes them. Neither permission grants Role or User permissions.
- Entity permission meanings: `docs/business-entity.md` §6; Entity Data API: `docs/api-contracts-entity-data.md`; Entity access control: `docs/business-entity-access.md` §18. `entity:access_manage`, `entity:access_manage_assigned`, `entity:membership_manage`, and `sources:access_manage` are granting Permissions. `entity:access_manage` is not seeded onto `operator` and is not implied by `entity:write`. `entity:write_assigned` requires `entity:read`. `entity:create` requires `entity:write_assigned` and `entity:read`. A Role write that omits a required dependency is `400 ROLE_INVALID_PERMISSION`. `sources:access_manage` is not seeded onto `operator` and is not implied by `sources:read`, `sources:write`, or `metadata:*`. `entity:data_read` / `entity:data_write` are master switches: Entity data is reached only through **Access Grant**s, and no Permission, including those of `super_admin`, bypasses them. Assigned Entity management also requires an **Entity Membership** on that Entity.
- An auto-provisioned provider default Role must not effectively contain `users:write`, `roles:write`, `identity_providers:write`, `entity:access_manage`, `entity:access_manage_assigned`, `entity:membership_manage`, `sources:access_manage`, or `oauth_client:write`; the locked `super_admin` Role is therefore never valid as an auto-provisioning default. Auto-provisioning writes the provider default Role into `user_roles` and writes no **Source Membership** and no **Entity Membership**. Later login, rebinding, or SCIM sync does not overwrite manually assigned Roles and does not clear existing Roles.
- Metadata permission meanings: `docs/business-metadata.md` §6; User PAT: `docs/business-user-tokens.md`
- Data Channel permission meanings: `docs/business-data-channel.md` §11. `channel:code_write` and `channel:source_query` are not implied by `channel:write`. `webhook:read` and `webhook:write`, `email_account:read` and `email_account:write`, `http_account:read` and `http_account:write`, and `inbound_credential:read` and `inbound_credential:write`, are not implied by `channel:write` and are not seeded onto `operator`
- Tag permission meanings: `docs/business-tags.md` §5. `tag:read` and `tag:write` are not implied by `entity:read`, `entity:write`, `channel:read`, or `channel:write`, and are not seeded onto `operator`
- Business Domain permission meanings: `docs/business-domains.md` §7. `domain:read` and `domain:write` are not implied by `entity:read`, `entity:write`, `channel:read`, or `channel:write`, and are not seeded onto `operator`
- Session absolute lifetime and idle window used at login are the **effective** values of `admin_session_ttl_hours` (seeded 12) and `admin_session_idle_minutes` (seeded 30). There is no env fallback. Changing either parameter does not rewrite existing sessions — see `docs/business-system-parameters.md` and `docs/api-contracts-settings.md`

## 9. Route Protection Rule

### Frontend

- unauthenticated users may access only public pages such as `/login`
- authenticated users may access console routes according to permissions
- users without required permission must see an explicit no-permission state instead of a broken page

### Backend

- protected endpoints require a credential accepted by the requested resource (§12)
- user-management endpoints, including User Groups, membership, and Subject Attributes, require `users:read` / `users:write`
- role-management endpoints require `roles:read` / `roles:write`
- platform settings endpoints require `settings:read` / `settings:write`
- metadata / token / audit endpoints use permissions in §8 and `docs/business-metadata.md`
- both Console Navigation and Console Module Identities require `console:access`. Navigation filters workspace modules and global utilities by `actions.list`, omitting empty workspaces and sections. The identity catalog is unfiltered (`docs/api-contracts-console.md`)

## 10. Logout Rule

Logout always targets the current session.

Expected behavior:

- session is invalidated server-side
- session cookie is cleared
- frontend returns user to `/login`

Calling logout while already unauthenticated may still return success for simplicity.

## 11. Audit-Oriented Events

Foundation login paths should remain easy to audit:

- login success
- login failure
- logout
- forbidden access

Persistent storage for those Foundation auth events is still not required by this document.
Management-plane audit for metadata, secrets, User PAT, and controlled query is defined in `docs/business-metadata.md` and is in scope for the metadata foundation phase.

## 12. Session And Bearer Transport

- Console browser flows continue to use **Session** cookies as defined above.
- General API and Entity Data API requests accept Session cookies or **User PAT** Bearer credentials (`docs/business-user-tokens.md`). Both MCP endpoints accept a User PAT, not a Session cookie.
- **Delegated Access Token**s are Bearer credentials bound to exactly one resource: `api`, `data_api`, `metadata_mcp`, or `entity_mcp` (`docs/business-oauth-delegation.md` §5). They do not grant Console access.
- All credentials resolve a **User**. Delegated scopes can restrict, never expand, that User's current Role-union **Permission**s.
- Do not treat Session id as a PAT; do not treat PAT as a **Client** credential.

## 13. Federated Login Rules

- The supported protocol is OIDC. The provider row stores `protocol=oidc`. Binding and provisioning consume a normalized external assertion, not OIDC wire types. This slice does not implement another protocol.
- An enabled Identity Provider has a unique normalized `issuer`. Provider deletion or disablement does not silently change already-bound Users.
- OIDC login supports provider-level auto-provisioning and a pending-identity queue. Auto-provisioning requires exact allowed-group matching and an available derived account; otherwise no Session is issued and the assertion is pending.
- When auto-provisioning is enabled, an already-bound User is checked against the provider group allowlist on every login. Failed, missing, or overflowed groups do not issue a Session, modify the User, enqueue pending state, or revoke PATs. When disabled, bound Users skip that check.
- Missing or overflowed groups are admission failures, not implicit allow. Group values use exact string comparison.
- Pending identities are not Users. They have one `pending` state, expire at the fixed `expires_at` written on first sight, and later attempts do not extend TTL. The TTL is `sso_pending_ttl_days`.
- Only `users:write` may list or claim pending identities. Existing-user claim changes only the binding; new-user claim accepts one or more selected Roles and leaves no usable local password.
- A User already bound to another external identity must be unfederated first. Unfederation clears the binding, changes `identity_source` to `local`, and sets a new initial password; Account Center cannot perform it.
- The last active local `super_admin` cannot be converted to an OIDC User.
- Provider deletion or disablement confirms bound-user count and may optionally disable those Users through the existing path. Without that option, bound Users remain enabled but the provider cannot authenticate new sessions.

## 14. Non-Goals

The Foundation login/permission slice does not require:

- password reset
- email verification
- MFA
- SAML, CAS, LDAP synchronization, and other non-OIDC federation protocols
- Continuous Role synchronization from an Identity Provider
- RP-initiated or back-channel logout, SCIM provisioning, and multi-identity-per-User binding
- Client / machine-token management APIs
- Role inheritance, composite Roles, and user-selected active Role
- User Groups that hold functional Roles
- Users that hold Permissions directly
- free-form custom permissions outside the catalog
- hard delete of User records

User PAT (person-owned Bearer tokens) is specified in `docs/business-user-tokens.md` for the metadata foundation phase and is not a Client API.
