# Workspace TOML Schema (Schema v5)

Canonical TOML layout for `dronefly-core` workspace state, shared by
`toml_builder.py` (TOML -> SQLite), `toml_exporter.py` (SQLite -> TOML),
`red_json_importer.py` (Red JSON -> SQLite), `dronefly-cli` `init`/`import`/
`export`, and `ReadOnlyTomlOverlay`.

## Conventions

1. A property that refers to a Dronefly database entity (a scope) does not
   need an `_id` or `_key` suffix. Examples: `scope`, `member`, `source`,
   `target`, `member_event`, `default_user`.
2. `inat_*_id` properties keep `_id`. They are iNaturalist identifiers, not
   Dronefly DB entities.
3. Scope reference forms:
   - If the property name already implies the namespace (`default_user`,
     `member_event`), use a bare id: `default_user = 1`, `member_event = 1`.
   - If the target scope is a child scope of the current section, use the
     list form: `["<namespace>", <id>]`, e.g. `member = ["user", 1]`.
   - If the target scope is not a child scope of the current section, use
     the dotted path form: `"workspace.1.event.1"` (i.e. `".".join(ScopePath)`).
   - `["<namespace>", "<raw db key>"]` is also accepted for losslessness.
4. In the database, scope reference settings are stored as the JSON-safe
   list `["<namespace>", "<key>"]` so import/export is symmetric.
5. Local ids vs. DB keys:
   - TOML section ids are local to their parent section. The event section
     is `[workspace.<ws>.event.<local event id>]`.
   - The DB key for an event scope is `("<namespace>", "<ws>:<local event id>")`
     via `server_event_scope_key`. One module owns the conversion both ways
     (`scope_path_to_key` / `scope_key_to_path` in `models/workspace.py`).
6. Event sections:
   - The section key is the local event id, never the project id.
   - `inat_project_id` is an ordinary property of the event section.
   - Event alias rows (`kind="event"`) get `target_id = inat_project_id`.
   - The legacy `project_id` property is retired.
7. Memberships nest in the section that owns `scope`:
   `[[workspace.<ws>.event.<n>.membership]]` with `member = ["user", 1]`.
8. Structural links (`contains`, `inherits`, `owns_event`) are derived from
   section nesting. They are not written as `[[link]]` entries; only
   non-structural links are exported as top-level `[[link]]` (path form).
9. `member_event` is a configurable setting on the workspace scope (`["event", "<ws>:<n>"]`
   in the DB, bare local id in TOML). It replaces the hardwired "ever"
   event used by `UserFormatter` for the member badge. Only workspaces have
   this setting. **Membership is never stored.** The workspace only links
   to the Discord guild and the iNat project; whether someone is a full
   member is computed at call time from three authorities: Discord guild
   membership, the explicit `known_in` workspace membership (a `known_all`
   self-set flag never confers it), and `observed_by_ids` on the
   member-event iNat project. `ever` with `inat_project_id == 0` is a
   pseudo-project that contributes stats and the badge emoji but no iNat
   authority, so it cannot by itself make someone a member. Alias writes
   have independent grants (see `dronefly/core/permissions.py`): full
   members; holders of the role named by `manage_places_role` /
   `manage_projects_role`; and, only while that role setting is unset,
   users known in this workspace. User management is role-gated with no
   known-in default.
   Ports inject the two external authorities: Discord's `guild.get_member`
   and iNat's observed-by set. The bot fetches the member-event project on
   demand through `INatAPI`
   (`LayeredContextWorkspace.project_observed_by_ids`), so a cold project
   cache still resolves; a lookup failure fails closed. A workspace with no
   `member_event` (no main `ever` event) shows no badge for anyone, and
   `known_all` alone never confers one.
10. A leading underscore marks node metadata (`_label`, `_created_at`,
    `_updated_at`, plus any extra keys). On import the underscore is
    stripped, so `_env` becomes `metadata["env"]`; on export it is re-added
    without doubling.
11. Port-specific namespaces (`channel`, `member`) are opaque to core:
    core never interprets their settings, only stores and round-trips them.
    The external system (Discord) is the source of authority for whether
    the entity exists; core data is Dronefly's preference for it. Callers
    must re-validate against the external system before acting on them.
    - `[channel.<channel id>]` keeps any per-channel setting verbatim.
    - `[member.<guild id>.<discord user id>]` keeps any per-member setting
      verbatim; the DB key is `"<guild id>:<discord user id>"` (the same
      composite convention as events).
    - A `member` scope is **not** a `["user", ...]` profile and **not** a
      `scope_memberships` row: it holds preferences for a member of a guild,
      whereas `("user", uid)` is the portable iNat-linked profile and
      memberships are Dronefly/event membership.
    - The exporter emits these sections by default (a dump is lossless);
      pass `include_channel_scopes=False` / `include_member_scopes=False`
      to omit them from portable TOML.

## Layout

```toml
_label = "global"          # root scope metadata (top level)
default_user = 1           # root scope setting -> ["user", "1"]
inat_place_id = 6712       # root ([defaults]) setting

[aliases.place]            # root scope aliases
can = 6712
ns = { id = 6853, slug = "nova-scotia-ca" }

[cli]                      # ("cli", "default") scope
per_page = 20
inat_place_id = 6712

[user.1]                  # ("user", "1"): profile columns + settings
inat_user_id = 424242
inat_place_id = 6789
lang = "en"
known_all = true

[workspace.1]              # ("workspace", "1")
_label = "Halifax"
member_event = 1           # -> ["event", "1:1"]

[workspace.1.defaults]     # merged as plain settings on the workspace scope
inat_place_id = 130864

[workspace.1.aliases.place]
hfx = 27573

[workspace.1.event.1]      # ("event", "1:1"): local event id is the key
alias = "ever"             # event alias -> target_id = inat_project_id
inat_project_id = 29487
main = true
emoji = ["😆"]
role = ""                  # Discord role binding (port-specific; kept lossless)
teams = []                 # Discord teams (port-specific; kept lossless)

[[workspace.1.event.1.membership]]
member = ["user", 1]       # dotted "user.1" is equivalent
role = "member"
active = true

[[link]]                   # non-structural links only, path form
source = "workspace.1"
target = "workspace.global"
relation = "review"
priority = 5

[channel.123456789]       # ("channel", "123456789"): Discord-owned, opaque to core
autoobs = true
dot_taxon = false

[member.111.222]           # ("member", "111:222"): Discord-owned, opaque to core
auto_respond = true
```

## Importer-specific notes

- `red_json_importer.py` builds event scopes from Red's `event_projects`,
  numbered sequentially per guild in Red's insertion order. The abbreviation
  becomes the `kind="event"` alias, and `inat_project_id`, `main`, `emoji`,
  `role`, `teams` become settings. A main `ever` event sets the workspace's
  `member_event`.
- `server` / `banned` have no `user_profiles` column in schema v5, so they
  are imported as settings on the user scope.
- `ReadOnlyTomlOverlay` is built on `build_from_toml`, so it reads exactly
  this layout (there is no second schema).

### Red section mapping (schema 4 -> schema 5)

Every Red section is imported, and every key the importer does not consume
structurally is stored as a scoped setting **verbatim** under its Red name,
so the import is lossless even for keys added later.

| Red section | Scope | Notes |
|---|---|---|
| `GLOBAL` | `("workspace", "global")` | `home` additionally lands as `inat_place_id`; `schema_version` is bot migration state and is skipped |
| `GUILD` | `("workspace", <gid>)` | `places`/`projects` become aliases, `event_projects` become event scopes, `home` becomes `inat_place_id`, `server` (hub) becomes `["workspace", id]`, everything else verbatim |
| `TEXTCHANNEL` | `("channel", <cid>)` | all keys verbatim (`autoobs`, `autoobs_preview`, `dot_taxon`) |
| `MEMBER` | `("member", "<gid>:<uid>")` | all keys verbatim (`auto_respond`) |
| `USER` | `("user", <uid>)` | `home`/`inat_user_id`/`lang`/`known_all` become profile columns; `server` becomes `["workspace", id]`, `known_in` becomes memberships, the DM marker `known_in: [0]` becomes `known_dm = true` on the user scope (not a fake `("workspace", "0")`), everything else verbatim |

- Users with no profile content (no `inat_user_id`, `home`, `lang` or
  `known_all`) are still imported when they carry any other setting, so a
  user with only `lang` set is not dropped.
- Role ids and message ids stored this way are Discord-owned identifiers:
  they are hints that must be checked against Discord at use time, not
  assertions about live Discord state.
- `manage_places_role`, `manage_projects_role`, `manage_users_role`,
  `active_role`, `inactive_role` and `beta_role` import verbatim as workspace
  settings. The three `manage_*` settings are capability grants
  (`dronefly.core.permissions`): in the bot the value is a Discord role id, and
  a configured id that no longer resolves denies; leaving
  `manage_places_role`/`manage_projects_role` unset grants places/projects to
  `known_in` users by design, while unset `manage_users_role` grants only the
  port's owner/mod permissions. In a non-Discord port the value is a
  membership role token resolved through `scope_memberships`.

### INatCog runtime adapter (schema v5)

The bot keeps the Red-style call surface for compatibility, but the storage
implementation is `inatcog.store.WorkspaceConfig`. Writers now all land in
SQLite:

- guild/channel/member/group values -> scoped settings
- `places`/`projects` -> scoped aliases
- `event_projects` -> `owns_event` scopes plus `kind="event"` aliases
- user `home`/`inat_user_id`/`lang`/`known_all` -> `user_profiles`
- user `known_in` -> workspace memberships; `known_in: [0]` -> `known_dm`
- `server` -> `["workspace", id]` scope reference; `banned` and other
  unrecognized user keys remain scoped settings on the user scope
- `member_event` is a workspace setting; a main `ever` event sets it

The historical schema 2→4 migration is the only operation that still runs
against Red Config, and it runs before the one-time Red JSON import.

### Runtime-only table: `menu_sessions`

Schema v5 also creates `menu_sessions` for posted Discord menu state that must
survive a process restart. It is **not** exported to TOML or to Red's
`settings.json` and is not part of the portable workspace schema: rows are
versioned, zlib-compressed JSON snapshots of `TaxonMenu`/`CountMenu` source
state, keyed by `message_key` with `menu_kind`, `expires_at`, and timestamps.
`WorkspaceController` owns the CRUD/prune methods
(`set_menu_session`, `get_menu_session`, `list_menu_sessions`,
`delete_menu_session`, `prune_menu_sessions`); expired or malformed rows are
discarded by readers. Snapshot format changes are refused by the state version
rather than migrated.

### Member badge resolution (bot)

`LayeredContextWorkspace.is_member()` delegates to `LayeredWorkspace.is_member()`
(`dronefly/core/models/workspace.py`), which computes - never stores - the
result from: the `("user", <discord id>)` profile's `inat_user_id`, a live
Discord guild member, an active `known_in` membership on this workspace scope,
and the iNat `observed_by_ids()` of the `member_event` project. The bot injects
the last two authorities; Core imports no Discord or iNat transport.

`project_observed_by_ids()` uses `cog.api` (`INatAPI.get_projects`), which owns
the only project cache - `cog.inat_client`/`ctx.inat_client` are pyinaturalist
clients with no cache, and reading `projects_cache` there was the missing-badge
bug fixed in `dronefly` `44ecbc6`. `build_user_profile()` ordering is
intentionally unchanged.

Quick live check (read-only) for a guild/user pair:

```python
# Standalone/CLI default; the Red bot resolves this per instance instead, with
# inatcog.workspace.cog_workspace_db_path(cog) ->
#   data/<instance>/cogs/INatCog/workspace.db
store = LayeredWorkspace.from_paths(WORKSPACE_DB_PATH)
# ctx.guild.get_member(<discord id>) -> Member, cog.api = INatAPI()
ws = LayeredContextWorkspace(ctx, layered_workspace=store, cog=cog)
assert await ws.is_member(<discord id>)
await ws.member_event_profile_kwargs()  # {"member_event_abbrev": "ever", ...}
```

Only guild `615263302485803019` currently has a `member_event`; other workspaces
need `[p]inat set event ever 48611 True` (a main `ever` event sets it
automatically).
