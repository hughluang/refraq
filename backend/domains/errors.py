"""Business Domain errors."""

from __future__ import annotations

from typing import Any

from backend.core.errors import AppError

__all__ = [
    "DomainCycleInvalid",
    "DomainDepthExceeded",
    "DomainDescriptionInvalid",
    "DomainInUse",
    "DomainNameConflict",
    "DomainNameInvalid",
    "DomainNotFound",
    "DomainOrderInvalid",
    "DomainParentNotFound",
    "DomainTransferInvalid",
]


class DomainNotFound(AppError):
    code = "DOMAIN_NOT_FOUND"
    http_status = 404

    def _default_message(self) -> str:
        return "Business Domain not found"


class DomainParentNotFound(AppError):
    code = "DOMAIN_PARENT_NOT_FOUND"
    http_status = 404

    def _default_message(self) -> str:
        return "Parent Business Domain not found"


class DomainNameInvalid(AppError):
    code = "DOMAIN_NAME_INVALID"
    http_status = 422

    def _default_message(self) -> str:
        return "Business Domain name is not valid"


class DomainDescriptionInvalid(AppError):
    code = "DOMAIN_DESCRIPTION_INVALID"
    http_status = 422

    def _default_message(self) -> str:
        return "Business Domain description is not valid"


class DomainNameConflict(AppError):
    code = "DOMAIN_NAME_CONFLICT"
    http_status = 409

    def __init__(self, *, conflicting_names: list[str] | None = None) -> None:
        super().__init__()
        self.conflicting_names = conflicting_names

    def extra_members(self) -> dict[str, Any]:
        if self.conflicting_names is None:
            return {}
        return {"conflicting_names": self.conflicting_names}

    def _default_message(self) -> str:
        return "A Business Domain with this name already exists at this level"


class DomainCycleInvalid(AppError):
    code = "DOMAIN_CYCLE_INVALID"
    http_status = 422

    def _default_message(self) -> str:
        return "A Business Domain cannot be placed under itself or its descendant"


class DomainDepthExceeded(AppError):
    code = "DOMAIN_DEPTH_EXCEEDED"
    http_status = 422

    def _default_message(self) -> str:
        return (
            "Business Domain hierarchy exceeds the engineering depth guard of 64 levels"
        )


class DomainOrderInvalid(AppError):
    code = "DOMAIN_ORDER_INVALID"
    http_status = 422

    def _default_message(self) -> str:
        return "ordered_ids must match the exact current children of parent_id"


class DomainInUse(AppError):
    code = "DOMAIN_IN_USE"
    http_status = 409

    def __init__(
        self, child_count: int, entity_count: int, channel_count: int
    ) -> None:
        super().__init__()
        self.child_count = child_count
        self.entity_count = entity_count
        self.channel_count = channel_count

    def extra_members(self) -> dict[str, Any]:
        return {
            "child_count": self.child_count,
            "entity_count": self.entity_count,
            "channel_count": self.channel_count,
        }

    def _default_message(self) -> str:
        return "Business Domain still has child domains or assigned records"


class DomainTransferInvalid(AppError):
    code = "DOMAIN_TRANSFER_INVALID"
    http_status = 422

    def _default_message(self) -> str:
        return "Transfer must select at least one item to move or delete_source"
