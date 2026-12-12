from __future__ import annotations

from typing import Any, Optional

from attrs import define, field

ScopeKey = tuple[str, str]
ScopePath = tuple[str, ...]
MetadataDict = dict[str, Any]


def parse_scope_key(raw: str) -> ScopeKey:
    """Parse a 'namespace:key' or 'namespace.key' identifier into a ScopeKey."""
    for sep in (":", "."):
        if sep in raw:
            ns, key = raw.split(sep, 1)
            return (ns, key)
    raise ValueError(f"Invalid scope key format: {raw!r}")


@define(frozen=True)
class ScopeRecord:
    namespace: str
    key: str
    id: Optional[int] = None
    label: Optional[str] = None
    path: Optional[ScopePath] = None
    parent_scope_key: Optional[ScopeKey] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    metadata: MetadataDict = field(factory=dict)

    @property
    def scope_key(self) -> ScopeKey:
        return (self.namespace, self.key)


@define(frozen=True)
class ScopeLinkRecord:
    source_scope_id: Optional[int] = None
    target_scope_id: Optional[int] = None
    id: Optional[int] = None
    source_scope_key: Optional[ScopeKey] = None
    target_scope_key: Optional[ScopeKey] = None
    source_path: Optional[ScopePath] = None
    target_path: Optional[ScopePath] = None
    relation: str = "inherits"
    priority: int = 0
    metadata: MetadataDict = field(factory=dict)


@define(frozen=True)
class ScopedSettingRecord:
    name: str
    value: Any
    id: Optional[int] = None
    scope_id: Optional[int] = None
    scope_key: Optional[ScopeKey] = None
    scope_path: Optional[ScopePath] = None
    updated_at: Optional[str] = None


@define(frozen=True)
class ScopedAliasRecord:
    kind: str
    alias: str
    id: Optional[int] = None
    scope_id: Optional[int] = None
    scope_key: Optional[ScopeKey] = None
    scope_path: Optional[ScopePath] = None
    target_id: Optional[int] = None
    target_slug: Optional[str] = None
    metadata: MetadataDict = field(factory=dict)


@define(frozen=True)
class UserProfileRecord:
    id: Optional[int] = None
    user_key: Optional[str] = None
    user_scope_id: Optional[int] = None
    user_scope_key: Optional[ScopeKey] = None
    inat_user_id: Optional[int] = None
    inat_place_id: Optional[int] = None
    lang: Optional[str] = None
    known_all: bool = False
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    metadata: MetadataDict = field(factory=dict)


@define(frozen=True)
class ScopeMembershipRecord:
    id: Optional[int] = None
    scope_id: Optional[int] = None
    member_scope_id: Optional[int] = None
    scope_key: Optional[ScopeKey] = None
    member_scope_key: Optional[ScopeKey] = None
    role: str = "member"
    token: Optional[str] = None
    active: bool = True
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    metadata: MetadataDict = field(factory=dict)
