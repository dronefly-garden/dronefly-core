from typing import Optional

from attrs import define

ScopeKey = tuple[str, str]


@define(frozen=True)
class ScopeRecord:
    id: int
    namespace: str
    key: str
    label: Optional[str]
    created_at: str

    @property
    def scope_key(self) -> ScopeKey:
        return (self.namespace, self.key)


@define(frozen=True)
class ScopeLinkRecord:
    id: int
    source_scope_id: int
    target_scope_id: int
    relation: str
    priority: int


@define(frozen=True)
class ScopedSettingRecord:
    id: int
    scope_id: int
    name: str
    value_json: str
    updated_at: str


@define(frozen=True)
class ScopedAliasRecord:
    id: int
    scope_id: int
    kind: str
    alias: str
    target_id: Optional[int]
    target_slug: Optional[str]
    metadata_json: Optional[str]


@define(frozen=True)
class UserProfileRecord:
    id: int
    user_scope_id: int
    inat_user_id: Optional[int]
    inat_place_id: Optional[int]
    lang: Optional[str]
    known_all: bool
    updated_at: str


@define(frozen=True)
class ScopeMembershipRecord:
    id: int
    scope_id: int
    member_scope_id: int
    role: str
    token: Optional[str]
    active: bool
    updated_at: str
