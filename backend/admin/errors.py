"""Domain exceptions for the refraq Management Foundation auth slice."""

from __future__ import annotations

from backend.core.errors import AppError


class AuthError(AppError):
    """Base class for Foundation auth-related domain errors."""

    code: str = "AUTH_ERROR"
    http_status: int = 400


class AuthInvalidCredentials(AuthError):
    code = "AUTH_INVALID_CREDENTIALS"
    http_status = 401

    def _default_message(self) -> str:
        return "Invalid account or password"


class AuthAccountDisabled(AuthError):
    code = "AUTH_ACCOUNT_DISABLED"
    http_status = 403

    def _default_message(self) -> str:
        return "This account is disabled"


class AuthConsoleAccessRequired(AuthError):
    code = "AUTH_CONSOLE_ACCESS_REQUIRED"
    http_status = 403

    def _default_message(self) -> str:
        return "This account cannot sign in to the console"


class AuthUnauthenticated(AuthError):
    code = "AUTH_UNAUTHENTICATED"
    http_status = 401

    def _default_message(self) -> str:
        return "Not signed in or session expired"


class AuthForbidden(AuthError):
    code = "AUTH_FORBIDDEN"
    http_status = 403

    def _default_message(self) -> str:
        return "You do not have permission for this action"


class AuthPatInvalid(AuthError):
    code = "AUTH_PAT_INVALID"
    http_status = 401

    def _default_message(self) -> str:
        return "Invalid, expired, or revoked personal access token"


class TokenNotFound(AuthError):
    code = "TOKEN_NOT_FOUND"
    http_status = 404

    def _default_message(self) -> str:
        return "Token not found"


class TokenInvalidExpiresAt(AuthError):
    code = "TOKEN_INVALID_EXPIRES_AT"
    http_status = 400

    def _default_message(self) -> str:
        return "expires_at must be in the future"


class TokenNotDeactivated(AuthError):
    code = "TOKEN_NOT_DEACTIVATED"
    http_status = 409

    def _default_message(self) -> str:
        return "Token must be deactivated before delete"


class AuditEventNotFound(AuthError):
    code = "AUDIT_EVENT_NOT_FOUND"
    http_status = 404

    def _default_message(self) -> str:
        return "Audit event not found"


class UserAccountDuplicate(AuthError):
    code = "USER_ACCOUNT_DUPLICATE"
    http_status = 409

    def _default_message(self) -> str:
        return "Account already exists"


class UserInvalidRole(AuthError):
    code = "USER_INVALID_ROLE"
    http_status = 400

    def _default_message(self) -> str:
        return "Invalid role"


class UserInvalidStatus(AuthError):
    code = "USER_INVALID_STATUS"
    http_status = 400

    def _default_message(self) -> str:
        return "Invalid status"


class UserSelfDisableForbidden(AuthError):
    code = "USER_SELF_DISABLE_FORBIDDEN"
    http_status = 403

    def _default_message(self) -> str:
        return "You cannot disable your own account"


class UserSystemImmutable(AuthError):
    code = "USER_SYSTEM_IMMUTABLE"
    http_status = 409

    def _default_message(self) -> str:
        return "The system identity cannot be changed"


class UserLastLocalSuperAdmin(AuthError):
    code = "USER_LAST_LOCAL_SUPER_ADMIN"
    http_status = 409

    def _default_message(self) -> str:
        return "The last active local super admin cannot leave that role"


class UserNotFound(AuthError):
    code = "USER_NOT_FOUND"
    http_status = 404

    def _default_message(self) -> str:
        return "User not found"


class RoleInvalidKey(AuthError):
    code = "ROLE_INVALID_KEY"
    http_status = 400

    def _default_message(self) -> str:
        return "Invalid role key"


class RoleInvalidPermission(AuthError):
    code = "ROLE_INVALID_PERMISSION"
    http_status = 400

    def _default_message(self) -> str:
        return "Permission is not in the catalog"


class RoleKeyDuplicate(AuthError):
    code = "ROLE_KEY_DUPLICATE"
    http_status = 409

    def _default_message(self) -> str:
        return "Role key already exists"


class RoleLocked(AuthError):
    code = "ROLE_LOCKED"
    http_status = 403

    def _default_message(self) -> str:
        return "System roles cannot be modified or deleted"


class RoleInUse(AuthError):
    code = "ROLE_IN_USE"
    http_status = 409

    def _default_message(self) -> str:
        return "Role is still assigned to users and cannot be deleted"


class RoleNotFound(AuthError):
    code = "ROLE_NOT_FOUND"
    http_status = 404

    def _default_message(self) -> str:
        return "Role not found"


class AccountProfileEmpty(AuthError):
    code = "ACCOUNT_PROFILE_EMPTY"
    http_status = 400

    def _default_message(self) -> str:
        return "At least one profile field is required"


class AccountInvalidLocale(AuthError):
    code = "ACCOUNT_INVALID_LOCALE"
    http_status = 400

    def _default_message(self) -> str:
        return "Unsupported locale"


class AccountInvalidDisplayTimezone(AuthError):
    code = "ACCOUNT_INVALID_DISPLAY_TIMEZONE"
    http_status = 400

    def _default_message(self) -> str:
        return "Invalid Display Timezone (current zone id or known alias required)"


class AccountInvalidDisplayName(AuthError):
    code = "ACCOUNT_INVALID_DISPLAY_NAME"
    http_status = 400

    def _default_message(self) -> str:
        return "Invalid display name"


class AccountPasswordNotLocal(AuthError):
    code = "ACCOUNT_PASSWORD_NOT_LOCAL"
    http_status = 400

    def _default_message(self) -> str:
        return "Password change is only available for local identity"


class AccountPasswordInvalid(AuthError):
    code = "ACCOUNT_PASSWORD_INVALID"
    http_status = 400

    def _default_message(self) -> str:
        return "Current password is incorrect or new password is invalid"


class AccountPasswordSessionRequired(AuthError):
    code = "ACCOUNT_PASSWORD_SESSION_REQUIRED"
    http_status = 400

    def _default_message(self) -> str:
        return "Password change requires a console session"


class DashboardLayoutInvalid(AuthError):
    code = "DASHBOARD_LAYOUT_INVALID"
    http_status = 422

    def _default_message(self) -> str:
        return "Dashboard layout or window configuration is invalid"


class UserRolesRevisionConflict(AuthError):
    code = "USER_ROLES_REVISION_CONFLICT"
    http_status = 409

    def _default_message(self) -> str:
        return "User Roles changed. Review the latest assignment before saving."


class UserRolesInvalid(AuthError):
    code = "REQUEST_INVALID"
    http_status = 422

    def _default_message(self) -> str:
        return "Role assignment request is invalid"


class RoleRevisionConflict(AuthError):

    code = "ROLE_REVISION_CONFLICT"
    http_status = 409

    def _default_message(self) -> str:
        return "Role changed. Review the latest version before saving."


class PermissionCatalogChanged(AuthError):
    code = "PERMISSION_CATALOG_CHANGED"
    http_status = 409

    def _default_message(self) -> str:
        return "Permission catalog changed. Review the latest permissions."
