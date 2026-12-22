"""Domain errors for Business Entity."""

from __future__ import annotations

from typing import Any

from backend.core.errors import AppError

__all__ = [
    "DictionaryDeprecated",
    "DictionaryInUse",
    "DictionaryInvalid",
    "DictionaryNameDup",
    "DictionaryNotFound",
    "EntityAccessLogNotFound",
    "EntityAlreadyDeprecated",
    "EntityAlreadyPublished",
    "EntityAttributeInvalid",
    "EntityChangeLogQueryUnsupported",
    "EntityDeprecated",
    "EntityIndexNotReady",
    "EntitySearchEmbedFailed",
    "EntityMembershipDuplicate",
    "EntityMembershipInvalid",
    "EntityMembershipNotFound",
    "EntityNeverPublished",
    "EntityNotFound",
    "EntityNotPublished",
    "EntityNotServing",
    "EntityNotUnpublished",
    "EntityPreserveRowsIneligible",
    "EntityPublishEmpty",
    "EntityPublishing",
    "EntityReferenced",
    "EntityRequestInvalid",
    "EntityRowConflict",
    "EntityRowInvalid",
    "EntityRowLimitExceeded",
    "EntityRowNotFound",
    "EntityRowWriteFailed",
    "EntitySqlCancelled",
    "EntitySqlFailed",
    "EntitySqlInvalid",
    "EntitySqlTimeout",
    "EntityTableInService",
    "EntityTableNameDup",
    "EntityTableNameInvalid",
    "EntityVersionIdConflict",
    "EntityVersionNotFound",
    "EntityVersionSuperseded",
]


class DictionaryNotFound(AppError):
    code = "DICTIONARY_NOT_FOUND"
    http_status = 404

    def _default_message(self) -> str:
        return "Dictionary not found"


class DictionaryNameDup(AppError):
    code = "DICTIONARY_NAME_DUP"
    http_status = 409

    def _default_message(self) -> str:
        return "Dictionary name already exists"


class DictionaryInvalid(AppError):
    code = "DICTIONARY_INVALID"
    http_status = 422

    def _default_message(self) -> str:
        return "Dictionary definition is invalid"


class DictionaryInUse(AppError):
    code = "DICTIONARY_IN_USE"
    http_status = 409

    def _default_message(self) -> str:
        return "Dictionary is referenced and cannot be deleted"


class DictionaryDeprecated(AppError):
    code = "DICTIONARY_DEPRECATED"
    http_status = 422

    def _default_message(self) -> str:
        return "A deprecated Dictionary cannot be newly selected"


class EntityRequestInvalid(AppError):
    code = "REQUEST_INVALID"
    http_status = 422

    def _default_message(self) -> str:
        return "Request validation failed"


class EntityPreserveRowsIneligible(AppError):
    code = "ENTITY_PRESERVE_ROWS_INELIGIBLE"
    http_status = 422

    def _default_message(self) -> str:
        return "This version cannot preserve rows during publish"


class EntityIndexNotReady(AppError):
    """Entity vectors cannot be ranked until the current index is ready."""

    code = "ENTITY_INDEX_NOT_READY"
    http_status = 409

    def _default_message(self) -> str:
        return "Entity index is not ready"


class EntitySearchEmbedFailed(AppError):
    """The query vector was not produced. The message names no provider detail."""

    code = "ENTITY_SEARCH_EMBED_FAILED"
    http_status = 503

    def _default_message(self) -> str:
        return "Entity search query embed failed"


class EntityChangeLogQueryUnsupported(AppError):
    """A change-log lookup that cannot be answered on authorized cells.

    The message does not name a scan position or say whether a row or value
    exists.
    """

    code = "ENTITY_CHANGE_LOG_QUERY_UNSUPPORTED"
    http_status = 422

    def _default_message(self) -> str:
        return "This change-log query is not supported."


class EntityMembershipNotFound(AppError):
    code = "ENTITY_MEMBERSHIP_NOT_FOUND"
    http_status = 404

    def _default_message(self) -> str:
        return "Entity membership not found"


class EntityMembershipDuplicate(AppError):
    code = "ENTITY_MEMBERSHIP_DUPLICATE"
    http_status = 409

    def _default_message(self) -> str:
        return "A membership already exists for this subject and Entity"


class EntityMembershipInvalid(AppError):
    code = "ENTITY_MEMBERSHIP_INVALID"
    http_status = 422

    def _default_message(self) -> str:
        return "Entity membership is invalid"


class EntityAccessLogNotFound(AppError):
    code = "ENTITY_ACCESS_LOG_NOT_FOUND"
    http_status = 404

    def _default_message(self) -> str:
        return "Entity access log not found"


class EntityNotFound(AppError):
    code = "ENTITY_NOT_FOUND"
    http_status = 404

    def __init__(
        self,
        message: str | None = None,
        *,
        subjects: list[dict[str, str]] | None = None,
    ) -> None:
        super().__init__(message)
        self.subjects = subjects

    def extra_members(self) -> dict[str, Any]:
        if self.subjects is None:
            return {}
        return {"subjects": self.subjects}

    def _default_message(self) -> str:
        return "Business Entity not found"


class EntityNotServing(AppError):
    code = "ENTITY_NOT_SERVING"
    http_status = 422

    def _default_message(self) -> str:
        return "Business Entity has no serving head table"


class EntityRowWriteFailed(AppError):
    """One source row failed a batch write. The transaction is rolled back."""

    code = "ENTITY_ROW_WRITE_FAILED"
    http_status = 422

    def __init__(
        self,
        message: str | None = None,
        *,
        row_index: int | None = None,
        attribute: str | None = None,
        value: Any = None,
        reason: str = "invalid",
    ) -> None:
        super().__init__(message)
        self.row_index = row_index
        self.attribute = attribute
        self.value = value
        self.reason = reason

    def _default_message(self) -> str:
        return "Entity row write failed"


class EntityRowInvalid(AppError):
    code = "ENTITY_ROW_INVALID"
    http_status = 422

    def _default_message(self) -> str:
        return "Entity row values or filters are invalid"


class EntityRowNotFound(AppError):
    code = "ENTITY_ROW_NOT_FOUND"
    http_status = 404

    def _default_message(self) -> str:
        return "Entity row not found"


class EntityRowConflict(AppError):
    code = "ENTITY_ROW_CONFLICT"
    http_status = 409

    def _default_message(self) -> str:
        return "Entity row unique constraint conflict"


class EntityRowLimitExceeded(AppError):
    code = "ENTITY_ROW_LIMIT_EXCEEDED"
    http_status = 409

    def _default_message(self) -> str:
        return "Conditional write matched more than the row write limit"


class EntityVersionNotFound(AppError):
    code = "ENTITY_VERSION_NOT_FOUND"
    http_status = 404

    def _default_message(self) -> str:
        return "Entity Version not found"


class EntityTableNameInvalid(AppError):
    code = "ENTITY_TABLE_NAME_INVALID"
    http_status = 422

    def _default_message(self) -> str:
        return "Business Entity table_name is invalid"


class EntityVersionIdConflict(Exception):
    """The version id primary key is already taken."""


class EntityInUse(AppError):
    code = "ENTITY_IN_USE"
    http_status = 409

    def _default_message(self) -> str:
        return "A Data Channel still references this Business Entity"


class EntityTableNameDup(AppError):
    code = "ENTITY_TABLE_NAME_DUP"
    http_status = 409

    def _default_message(self) -> str:
        return "Business Entity table_name already exists"


class EntityAttributeInvalid(AppError):
    code = "ENTITY_ATTRIBUTE_INVALID"
    http_status = 422

    def _default_message(self) -> str:
        return "Attribute definition is invalid"


class EntityNotUnpublished(AppError):
    code = "ENTITY_NOT_UNPUBLISHED"
    http_status = 422

    def _default_message(self) -> str:
        return "Save and publish target an unpublished version"


class EntityNotPublished(AppError):
    code = "ENTITY_NOT_PUBLISHED"
    http_status = 422

    def _default_message(self) -> str:
        return "A new version opens only from a published current version"


class EntityPublishing(AppError):
    code = "ENTITY_PUBLISHING"
    http_status = 422

    def _default_message(self) -> str:
        return "A publishing version refuses writes"


class EntityPublishEmpty(AppError):
    code = "ENTITY_PUBLISH_EMPTY"
    http_status = 422

    def _default_message(self) -> str:
        return "Publish requires at least one attribute"


class EntityDeprecated(AppError):
    code = "ENTITY_DEPRECATED"
    http_status = 422

    def __init__(
        self,
        message: str | None = None,
        *,
        subjects: list[dict[str, str]] | None = None,
    ) -> None:
        super().__init__(message)
        self.subjects = subjects

    def extra_members(self) -> dict[str, Any]:
        if self.subjects is None:
            return {}
        return {"subjects": self.subjects}

    def _default_message(self) -> str:
        return "A deprecated Business Entity is closed"


class EntityNeverPublished(AppError):
    code = "ENTITY_NEVER_PUBLISHED"
    http_status = 422

    def _default_message(self) -> str:
        return "Deprecate requires a published Business Entity"


class EntityAlreadyDeprecated(AppError):
    code = "ENTITY_ALREADY_DEPRECATED"
    http_status = 422

    def _default_message(self) -> str:
        return "The Business Entity is already deprecated"


class EntityAlreadyPublished(AppError):
    code = "ENTITY_ALREADY_PUBLISHED"
    http_status = 409

    def _default_message(self) -> str:
        return "A published Business Entity cannot be deleted"


class EntityReferenced(AppError):
    code = "ENTITY_REFERENCED"
    http_status = 409

    def _default_message(self) -> str:
        return (
            "A current-version Entity Reference aims at this Business Entity"
        )


class EntityVersionSuperseded(AppError):
    code = "ENTITY_VERSION_SUPERSEDED"
    http_status = 422

    def _default_message(self) -> str:
        return "Save and publish target the current version only"


class EntitySqlInvalid(AppError):
    code = "ENTITY_SQL_INVALID"
    http_status = 400

    def _default_message(self) -> str:
        return "Entity SQL is invalid"


class EntitySqlCancelled(AppError):
    code = "ENTITY_SQL_CANCELLED"
    http_status = 499

    def _default_message(self) -> str:
        return "Entity SQL was canceled because the caller disconnected"


class EntitySqlTimeout(AppError):
    code = "ENTITY_SQL_TIMEOUT"
    http_status = 504

    def _default_message(self) -> str:
        return "Entity SQL exceeded the platform timeout"


class EntitySqlFailed(AppError):
    code = "ENTITY_SQL_FAILED"
    http_status = 502

    def __init__(self, message: str | None = None, *, sqlstate: str | None = None) -> None:
        self.sqlstate = sqlstate
        if message is None and sqlstate:
            message = f"Entity SQL execution failed (SQLSTATE {sqlstate})"
        super().__init__(message)

    def extra_members(self) -> dict[str, Any]:
        if not self.sqlstate:
            return {}
        return {"sqlstate": self.sqlstate}

    def _default_message(self) -> str:
        return "Entity SQL execution failed"


class EntityTableInService(AppError):
    code = "ENTITY_TABLE_IN_SERVICE"
    http_status = 422

    def _default_message(self) -> str:
        return (
            "This table still serves the Entity; drop it after the Entity is deprecated."
            " Opening a new version does not take it out of service"
        )

