# dronefly/core/query/user.py
"""Shared user-reference parsing for command frontends.

Both the CLI and the Discord bot accept a flexible user argument. This module
normalizes that argument so each frontend resolves users the same way:

- empty input or `me` -> the current/default user (`is_me`)
- `#<id>` -> a local Dronefly user key (`local_ref`, normalized to `#<id>`)
- anything else -> an iNat login or user id (or, on Discord, a member
  mention/username/nickname, which the frontend resolves itself)
"""

from typing import Optional, Union

from attrs import define

ME_ALIAS = "me"

__all__ = [
    "ME_ALIAS",
    "UserReference",
    "normalize_user_ref",
    "parse_user_reference",
]


def normalize_user_ref(raw_ref: Optional[object]) -> Optional[str]:
    """Return a canonical `#<id>` local user key, or None if not supplied."""
    if raw_ref is None:
        return None
    value = str(raw_ref).strip()
    if not value:
        return None
    return value if value.startswith("#") else f"#{value}"


@define(frozen=True)
class UserReference:
    """Normalized form of a user argument passed to a command."""

    raw: str = ""
    is_me: bool = False
    local_ref: Optional[str] = None

    @property
    def match_value(self) -> str:
        """Value to pass to `match_user` (`me` resolves the context author)."""
        return ME_ALIAS if self.is_me else self.raw

    @property
    def resolver_value(self) -> Optional[str]:
        """Value for a workspace resolver; None means the current/default user."""
        return None if self.is_me else self.raw


def parse_user_reference(
    value: Optional[Union[str, int]],
    *,
    default_user_ref: Optional[Union[str, int]] = None,
) -> UserReference:
    """Parse a raw user argument into a normalized UserReference.

    `default_user_ref` is the local user key to use for `me`/empty input
    (e.g. the workspace's configured default user).
    """
    raw = "" if value is None else str(value).strip()
    if not raw or raw.lower() == ME_ALIAS:
        return UserReference(
            raw=raw,
            is_me=True,
            local_ref=normalize_user_ref(default_user_ref),
        )
    if raw.startswith("#"):
        return UserReference(raw=raw, local_ref=normalize_user_ref(raw))
    return UserReference(raw=raw)
