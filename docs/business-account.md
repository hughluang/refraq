# refraq Business Rules: Account Center

## 1. Scope

This document defines **Account Center** rules: the current User’s self-service Console surface for profile, local password change, UI locale, **Display Timezone**, and **User PAT** management. MCP discovery and endpoint pages belong to the global MCP utility (`mcp`), not to Account Center.

Related:

- Session / login: `docs/business-login-auth.md`
- User PAT: `docs/business-user-tokens.md`
- API shapes: `docs/api-contracts-account.md`, `docs/api-contracts-auth.md`
- Entity MCP endpoint: `docs/api-contracts-entity-mcp.md`
- Terminology: `docs/glossary.md`

Platform Settings (`settings`) in Platform management presents System Parameters (`docs/api-contracts-settings.md`); they are not Account Center preferences.

## 2. Decision

- The top-bar account menu opens Account Center at `/console/account` (`account.show`).
- `account` and `tokens` are identity-only modules with `routes.list` set to `null`. Neither appears in a workspace or in `utilities`.
- Any authenticated User with Console access may open Account Center; no extra permission is required for the shell, profile, password, locale, or Display Timezone self-service (`actions.show` → `console:access`).
- Account Center embeds **User PAT** management. Listing requires `tokens:read`; create, deactivate, restore, and soft-delete require `tokens:write`.
- Account Center links to the same `/console/mcp` overview as the top bar. It does not render endpoint cards, a tool table, or a client configuration, and does not request `/mcp/metadata/catalog` or `/mcp/entity/catalog`. The MCP utility requires `console:access` only, not `tokens:read` or `tokens:write`.
- The page may show an in-page table of contents for two self-service jobs: profile (identity, locale, Display Timezone, and local password change) and User PAT. The directory stays visible beside the form, highlights the job in view, and jumps on click. That is findability on one form page, not Account Center secondary navigation and not a Console Navigation item: it does not write a URL hash or History entry, and does not add routes. Refresh returns to the top of `/console/account`. The tokens entry is shown only when the User PAT section is shown (`tokens:read`). The directory is not an MCP section.
- Self-service mutates **only the caller’s** User; admin `/users` APIs continue to manage other Users via `users:*`.
- `GET /account/groups` returns only the caller’s own User Group memberships. Authentication is enough; `users:read` is not required. It is not the admin membership editor, it does not accept another User id, and it does not add a section to the Account Center page.

## 3. Profile, Locale, And Display Timezone

| Field | Rules |
| --- | --- |
| account | Read-only in Account Center |
| roles / identity_source | Read-only |
| display_name | Self-service editable |
| email | Optional contact field: nullable, not unique, not verified, not used for login or mail |
| locale | Persisted on the User; must be a supported Console locale code (`zh-CN`, `en-US`); applied on login / identity restore |
| display_timezone | Optional IANA zone on the User for **Management Console** Instant formatting; `null` = follow browser; must be a current id from the shared zone catalog, or a historical alias that is stored as that current id; does **not** change HTTP/MCP Instant wire (`Z`) |

## 4. Password Change

- Only when `identity_source=local`.
- Requires current password and a new password.
- On success: update password hash; invalidate **other** Sessions for that User; **keep** the current Session (S1).
- Password reset / forgot-password flows remain out of scope.

## 5. Non-Goals

- Email uniqueness or verification
- Using email as a login identifier
- Account Center secondary navigation (may come later)
- Merging Account Center into platform `settings`
- Admin impersonation of another User’s Account Center

## 6. References

- `docs/api-contracts-account.md`
- `docs/api-contracts-tokens.md`
- `docs/business-user-tokens.md`
