# Task: Core writable workspace/config contract + Red Config migration + Bombus onboarding (Phase C)

Status: **Steps 1-3 are live: merged to `main` as `v0.7.0.dev1` and cut over to production on
2026-12-27 (`cutover-0.7.md` §6-§7); Step 4 (Bombus) and the follow-ups below remain.**
Updated 2026-12-27.

Cut over the same day: production's `redbot` checkouts and venv are on the 0.7 set (the Red
fork `dronefly/3.5`), **Dronefly and SeedWasp** imported their Red JSON into per-instance
schema-5 `workspace.db`s at restart, **Dumbo and Polistes** (no inatcog, so no workspace DB)
were restarted last and their cogs updated, and `check_standby` passes all 49 checks (see
`hosts.md` *After the cutover*). The `cogs.toml` checklist was walked on Apis before §7
(18 passed, 2 accepted soft failures, 2 skipped). One post-cutover regression was fixed the
same day: workspace place/project aliases were resolved only by iNat autocomplete in queries
(`dronefly 4943764`; `inatcog/tests/test_workspace_aliases.py`). Permissions landed on 12-26
(`dronefly/core/permissions.py`, see *Permissions & roles* below).

Related completed work:
- Phase 1/2 (user badge parity, shared `parse_user_reference`) — committed.
- Phase A+B (`dronefly-discord` `.config` → `.workspace` fixes, `dronefly.discord.users`,
  `dronefly.discord.members`, and `format_user_settings` extraction) — committed.

## Landed 2026-12-22 (verified)

| Repo | Commits | Result |
|---|---|---|
| `dronefly-core` | `5172cf4` `f4eee54` `cb3e72e` `bf29588` `bb5f21f` `cb82ca7` `970fcf8` `b442d80` | Schema v5 TOML/importer/exporter; stdlib-`sqlite3` store + `WorkspaceController`; DB-backed `LayeredWorkspace` lookups (user/place/project/event/membership); computed `is_member`; pseudo-project `ever` stats. Version `0.5.4.dev8`. |
| `dronefly-discord` | `8e11fe7` `e3d7feb` `e17360b` `7742534` | schema v5 `event_projects` shape; core `dev6` -> `dev8` pins. Version `0.2.4.dev8`. |
| `dronefly-cli` | `239e3ff` `4fa360c` `55cb9f7` `2b45dcf` `3ce447d` `6717eed` | `init`/import/export aligned to the canonical TOML; core `dev6`/`dev8` pins. |
| `dronefly` | `5c1d46b` `8a6b86b` `ec796ad` `d7d18bd` `3e2ad1c` `71ff31c` `03c618f` `e9d792d` `62d72d1` `44ecbc6` | `LayeredContextWorkspace` + one shared store; `WorkspaceConfig` writers; Red JSON migration; `resolve_user_context`; computed badge and member permissions; observed-by fetched via `INatAPI` (`44ecbc6`). |
| `dronefly-monorepo` | `f0c2e14` `ee0580d` `cc7ce8b` `d3abb94` `6d36156` | TOML schema, scope/channel/member mapping, DB-adapter cutover, member authority, `dev8` lock. |

Test state at hand-off: core **175**, discord **47**, bot **22**, CLI **15**, miner **1** passing.
Verified live against the standalone dev DB (`~/.local/share/dronefly-core/workspace.db` at the
time): the badge shows for a registered member of the `ever` project, disappears after `,user
remove`, and does not show for project members who are not registered on that server (all intended).

## Goal
Make `dronefly-core` the authoritative, frontend-agnostic persistence and domain layer
so Red `Config` is no longer the source of truth. This unblocks:
- sharing writable user/space/event settings (`user add/remove/set`, place/project
  aliases, defaults) across `dronefly` (Red), `bombus` (discord.py), and `dronefly-cli`;
- migrating off Red `Config` cleanly (one-way import + cutover) rather than maintaining
  two parallel authorities long-term;
- running the shared user command in **Bombus** without Red.

## Architectural Decisions (Locked In)
1. **Persistence backend (`dronefly-core`)** — *updated 2026-12-22: shipped as stdlib
   `sqlite3` behind `WorkspaceController`, not SQLAlchemy; same guarantees:*
   - Single writer, SQLite default for local CLI/bot deployments, clean path to PostgreSQL
     and/or a future private API service.
   - Keep `config.toml` strictly as a **human-authored, read-only** seed/overlay layer.
     Do **not** write runtime mutations back to `config.toml` or JSON files.
   - Schema versioning starts fresh at **Schema v5** in `dronefly-core` (informed by
     `INatCog` schema v4, dropping deprecated fields such as `user_projects` and
     `project_emojis`).
2. **Core domain vs. Port authority & policy:**
   - Push domain concepts and conceptual counterparts down into `dronefly-core`
     (`users`, `places`, `projects`, `events`, scope links, and abstract membership
     tokens/tags).
   - External systems remain authoritative for external state:
     - **iNaturalist** is authoritative for actual project membership.
     - **Discord** is authoritative for live Discord role membership (abstractly a
       read/write "membership token/tag" in Core; whether tokens are self-assigned,
       manager-granted, or unused is **port/event policy**, not a Core constraint).
   - Discord-only bot mechanics (`bot_prefixes`, `autoobs`, `dot_taxon`, `listen`,
     Discord role/channel ID bindings) stay out of portable Core entities (handled via
     port-specific settings/extensions in `dronefly-discord` / `dronefly`).
3. **Loose, cycle-safe Scopes & Links:**
   - Do **not** impose a rigid hierarchy (e.g., fixed `channel`/`role` levels or
     tree-only structures) in `dronefly-core`, as ports may use non-hierarchical or
     tag-based scoping (e.g., Discord forum tags).
   - Represent scopes in Core as loose/opaque identifiers/keys associated with settings
     and entities. Ports construct and order the scope chain per entity/command
     (e.g., `["user", "server", "hub_server", "global"]`).
   - Support directed links between scopes in Core with **cycle/loop detection** during
     traversal. Port-specific restrictions (such as Discord's policy that a server is
     either a *hub* or a *satellite*, never both) live in `dronefly-discord`, not Core.

## Current State (Verified)

- **Persistence:** `dronefly/core/workspace/db.py` (stdlib `sqlite3`) plus `WorkspaceController`
  (`controllers/workspace_controller.py`) implement schema v5: `scopes`, `scope_links`,
  `scoped_settings`, `scoped_aliases`, `user_profiles`, `scope_memberships`, `schema_meta`.
  *(Decision update: SQLAlchemy was dropped for this thin controller - see decision 1.)*
- **Contracts:** `LayeredWorkspace` (`models/workspace.py`) is the writable workspace;
  `Workspace`/`CoreConfigWorkspace` stay as the read-only TOML model used by the CLI, export and
  `ReadOnlyTomlOverlay`.
- **Bot storage:** `inatcog.store.WorkspaceConfig` keeps the Red-style call surface but reads and
  writes the DB; `LayeredContextWorkspace` adapts it to the `Workspace` contract and shares one
  `LayeredWorkspace` per cog (closed in `cog_unload`).
- **Red migration:** `inatcog/workspace_migrate.py` imports Red `settings.json` once, gated by the
  `red_import_done` setting; the schema 2->4 migration still runs against Red `Config` first. Red
  `Config` receives no runtime writes afterwards.
- **Member authority:** badges and full-member write permissions are computed at call time, never
  stored (see below).
- **Bombus is still stale:** imports `dronefly.core.models.config.Config`, calls
  `Context(config=...)`, uses `file:///` URLs, a `sys.path` hack, and `setuptools`, with only
  `taxon`/`image` commands implemented. Step 4 remains.

## Member authority & badge (verified 2026-12-22)

`is_member()` is True only when all of these hold:

1. the Discord id resolves to a `("user", <id>)` profile with an `inat_user_id`;
2. `guild.get_member(discord_id)` returns a live member (Discord authority);
3. an active `scope_memberships` row links that user to **this** workspace scope (`known_in`);
   `known_all` (self-set) never counts;
4. the workspace has `member_event` and the profile's iNat id is in that project's
   `observed_by_ids()` (iNat authority).

Ports inject (2) and (4), so Core stays free of Discord/iNat transport. Confirmed live:

- the badge appears for a registered member of the `ever` project and disappears immediately after
  `,user remove` in that server;
- there is no badge for iNat project members who are not registered/`known_in` on the server -
  correct by design: `is_member()` is one of the independent grants for shared place/project
  alias writes (see *Permissions & roles* below);
- a workspace with **no** `member_event` shows no badge for anyone. `member_event` is set
  automatically only by a **main** `ever` event (`WorkspaceConfig.set_events`); today only guild
  `615263302485803019` has one (`[p]inat set event ever 48611 True` configures another).

**Pitfall fixed in `dronefly` `44ecbc6`:** the iNat authority was read from `projects_cache` on
`cog.inat_client`/`ctx.inat_client` - pyinaturalist `iNatClient`s that have no such attribute - so
the badge always failed closed even with a correct DB. It now goes through
`LayeredContextWorkspace.project_observed_by_ids()`, which calls `cog.api.get_projects()` on demand
(`INatAPI` caches per id, so a cold cache still resolves) and fails closed on `LookupError`.
`build_user_profile()` ordering in Core was deliberately left unchanged.

## Permissions & roles (verified 2026-12-26)

`dronefly/core/permissions.py` owns the capability -> role-setting map and the grant policy.
Grants are independent:

| capability | role setting | full member | `known_in` when role unset |
|---|---|---|---|
| `manage_places` | `manage_places_role` | yes | yes |
| `manage_projects` | `manage_projects_role` | yes | yes |
| `manage_users` | `manage_users_role` | no | no |

- Port owner/mod (Discord: bot owner, guild owner, Red `admin_role` holder) is checked by the
  port before `check_capability()` and always grants.
- **Full membership** (`is_member()`) grants places/projects, never user management.
- A **configured** role grants to holders independently of membership and suppresses the
  known-in default. A configured role that no longer resolves (e.g. a deleted Discord role)
  **denies** instead of falling back to `known_in` (a latent widening fixed 2026-12-26).
- Leaving `manage_places_role` / `manage_projects_role` **unset** is how a server configures
  "trust users known in this server" - deliberate, not legacy; the `inat set` help says so.
  User management has no known-in default.
- Role authority is port policy: Discord resolves a role id against the live member
  (`guild.get_role(id) in member.roles`); non-Discord ports use `membership_role_holder()`,
  where the role value is a membership role token on `scope_memberships` (e.g.
  `MembershipRole.MANAGER`). `membership_known_in()` is the matching `known_in` predicate.
- Discord admin/mod-gated commands (`manage_roles`, `manage_messages`) stay port-level policy;
  there is no cross-port model for them yet.
- The bot keeps reading settings through `WorkspaceConfig` and passes
  `has_valid_user_config(..., anywhere=False)` as the `known_in` callback. Non-capability role
  settings (`active_role`, `inactive_role`, `beta_role`, event `role`/`teams`, membership
  `member`) grant no write permission.
- Tests: `dronefly-core/tests/permissions_test.py` and `dronefly/inatcog/tests/test_checks.py`.
  The 2026-12-26 `config-layer.toml` `permissions.denied` failure was a checklist defect: Apis's
  test guild had `manage_places_role` set to the Member role (an independent grant), and the
  step never cleared it or stated whether its account was `known_in`.

## DB placement & multi-bot topology (2026-12-23)

**Decision: each bot instance owns its own DB, colocated with the cog's Red data.**

`data/<instance>/cogs/INatCog/workspace.db`, resolved by
`inatcog.workspace.cog_workspace_db_path(cog)` via `data_manager.cog_data_path(cog)`.

Why this placement:
- Red's `create_backup` (behind `redbot-setup backup`, used by `dronefly-bots/bin/backup_redbot`
  and rsynced offsite) archives `data/<instance>/**`, excluding only downloader code
  (`CogManager/cogs`) and logs - so the DB is covered by existing machinery with no new hooks.
- It makes the `red_import_done` cookie per-instance, so every bot imports its own
  `settings.json`. With one shared DB the first instance to load imported and set the cookie, and
  the other instances silently never migrated.
- It removes cross-instance SQLite write contention: one writer per DB, as
  `WorkspaceController` assumes.

`bin/backup_redbot` now runs `PRAGMA wal_checkpoint(TRUNCATE)` per instance first, so the copied
file is self-contained. That narrows but does not eliminate the window while bots keep running; a
perfectly consistent snapshot needs the bot quiesced or the `sqlite3` online-backup API.

`WORKSPACE_DB_PATH` (`~/.local/share/dronefly-core/workspace.db`) remains the standalone/CLI default
(`dronefly-cli`, read-only tooling) and is **not** the bot's DB.

### Deferred: one shared config across bots
The long-term goal is a unified config that could be shared between multiple bots. It is blocked on
backup: Red has no hook that knows what to do with material outside an instance's data dir, so a
shared DB would have no restore story. Revisit once there is a backup path for shared state (ours or
Red's); until then, per-instance DBs are the pragmatic compromise.

### Deferred: multiple bots on one DB
Three independent hazards, all needing design work before sharing:
- **Locking:** SQLite (WAL) with several writers breaks `WorkspaceController`'s single-writer
  assumption - `database is locked` under load. Needs at least a busy/retry policy.
- **Lifecycle:** bots start and stop independently, so there is no quiescent moment for maintenance
  (backups, migrations) on a shared DB.
- **Staggered upgrades:** an old and a new build pointed at one DB means schema skew between
  concurrent readers and writers. Needs a forward/backward compatibility window; today's guard only
  refuses a *newer* schema (`SchemaVersionError`).

### End state: API-mediated writes
The intended end state is to mediate database writes through an API service (single writer,
PostgreSQL behind it), with bots as clients. Per-instance SQLite DBs are the interim and do not
prejudice that move: `WorkspaceController` is the seam a client would slot into.

## Proposed Design & Phased Execution

### Step 1: Persistence & Loose Scope Model (`dronefly-core`) - LANDED
- As built: `dronefly/core/workspace/db.py` (stdlib `sqlite3`) + `WorkspaceController` async
  wrappers. The bot keeps its DB per instance inside the Red data dir (see *DB placement* below);
  `WORKSPACE_DB_PATH` (`~/.local/share/dronefly-core/workspace.db`) is the standalone/CLI default.
- Core tables / entities (Schema v5):
  - **Scopes & ScopeLinks:** opaque `(scope_type, scope_id)` keys + directed
    parent/linked edges with cycle-safe graph traversal.
  - **Scoped Settings / Aliases:** key-value settings (`home`, `lang`, etc.), place
    aliases (`places`), project aliases (`projects`), and event definitions
    (`events` / `event_projects` portable metadata).
  - **Users & Scope Memberships:** user records (`inat_user_id`, `inat_login`,
    `lang`, `home`, `known_all`) and per-scope user associations (`known_in` / space
    membership, local aliases).
- Implement `CompositeWorkspace` / `LayeredWorkspace` combining:
  1. Writable SQLite store (`WorkspaceController`) as primary authority, and
  2. Read-only `TomlOverlay` (`config.toml` for human-curated overrides/defaults).
- Keep `CoreConfigWorkspace` / `load_workspace` as backwards-compatible shims during
  transition.

### Step 2: Writable `Workspace` API & Real `user_add` (`dronefly-core` + `dronefly-cli`) - LANDED for the bot
- Extend `BaseWorkspace` / `Workspace` with explicit read/write contract:
  - Scope resolution: `resolve(entity_type, key, scope_chain)` (cycle-safe, supporting
    reserved aliases like `me` and `home` via the same underlying alias mechanism).
  - User CRUD: `user`, `set_user`, `clear_user`, `all_users`, `find_users_by_inat_id`.
  - Space/domain CRUD: `get_scope`, `set_scope_value`, `get_places`, `get_projects`,
    `get_events`, plus domain **import/export** (JSON/TOML dump & load for instance/server
    bootstrapping).
- Update `user_add` (and add `user_remove` / `user_set`) in `dronefly-core` to persist
  directly via `Workspace` instead of instructing users to hand-edit `config.toml` and
  restart `dronefly-cli`.
- Clarify `is_member` contract: Core checks scope membership records (used by CLI and
  non-guild contexts), while Discord ports may combine or override with live guild
  membership resolution.
  *As built (bot):* `WorkspaceConfig` is the writer surface; `user add`/`remove`/`set` persist via
  the store. The CLI half (`user add` still prints config.toml instructions) is pending.

### Step 3: Red `Config` Migration & Cutover (`dronefly` + `dronefly-discord`) - LANDED
- Build a one-time migration utility/command in `dronefly` to export Red `Config`
  schema v4 data (`GLOBAL`, `GUILD`, `USER`, `MEMBER`) into the `dronefly-core`
  store (as built: `inatcog/workspace_migrate.py`, cookie-gated by `red_import_done`; Red
  `settings.json` is left in place but is no longer written):
  - Portable domain data (`inat_user_id`, `home`, `lang`, `known_in`, `known_all`,
    `places`, `projects`, portable `event_projects`, hub/satellite `server` links) →
    migrated into the `dronefly-core` DB.
  - Discord-only bot settings (`bot_prefixes`, `autoobs`, `dot_taxon`, `listen`,
    `manage_*_role`, `active_role`, `beta_role`, `inactive_role`, event Discord role
    bindings) → remain in a slim Discord-only Red `Config` or Discord port extension
    store, decoupled from `Workspace`.
- Cut `dronefly`'s `ContextWorkspace` over to read/write the `dronefly-core` store
  directly (retiring Red `Config` as authority for iNat entities).
  *As built:* replaced by `LayeredContextWorkspace` (one shared store per cog) and then deleted in
  `44ecbc6`; `ContextWorkspace` no longer exists.
- Move `format_user_settings` (or a core plain-text/data formatter counterpart) into
  `dronefly-core` so CLI and Discord share formatting logic while `dronefly-discord`
  handles embed rendering.

### Step 4: Shared Command Services & Bombus Onboarding
- Extract framework-agnostic command services in `dronefly-core/dronefly/core/commands/user.py`
  (`show_user`, `add_user`, `remove_user`, `show_settings`, `set_setting`, `list_users`).
- Modernize **Bombus**:
  - Add `bombus` to `dronefly-monorepo` `[tool.uv.sources]`/members; drop `file:///`
    URLs and `sys.path` hacks; migrate `setuptools` → `uv_build`.
  - Replace `Config` / `Context(config=...)` with `Workspace` / `Context(workspace=...)`
    backed by the `dronefly-core` SQLite store.
  - Wire `user` / `me` app commands onto the shared core services + `dronefly-discord`
    helpers/embeds.

## Follow-ups (next)

- **Step 4 / Bombus** onboarding against `LayeredWorkspace` (`Context(workspace=...)`), dropping
  `Config`, `file:///` URLs, the `sys.path` hack and `setuptools`.
- **CLI writable commands (narrowed 2026-12-27):** the CLI now dispatches `user add` to
  `dronefly.core.commands.cli.CLICommands.user_add` and nothing prints config.toml
  instructions any more, but only `user add me <user-id>` exists - there is no
  `user remove` or `user set` on the command line. Wire the rest of the user surface
  (and, when aliases are writable from the CLI, `check_capability()` with the membership
  resolvers - see the `backlog.md` item on non-Discord permission enforcement).
- **Badge cache TTL:** the bot uses `INatAPI`'s per-id project cache; approvals appear after any
  project command refreshes it. Add a TTL if instant approval feedback is needed.
- **Satellites / extra workspaces:** decide whether a satellite workspace should inherit the hub's
  `member_event` (today badges are strictly per workspace and only one workspace has one).
- **Optional participant indicator:** a badge meaning "in the member-event iNat project" without the
  Discord/`known_in` gates, kept separate from `is_member` (which grants write permissions).
- **Tooling (narrowed 2026-12-27):** the `pre-commit` wrapper shebang is fine now (hooks run).
  Still left: the stale per-repo `.venv` directories (`dronefly/.venv` 715M, plus `cli`,
  `core`, `discord`, `miner`, `doc`) and the loose `~/work/dronefly.db*` files - the
  monorepo `.venv` is the only environment in use.

## Risks / Open Questions
- ~~Async vs. Sync SQLAlchemy~~ **Resolved 2026-12-22:** stdlib `sqlite3` behind
  `WorkspaceController`, which offloads blocking work with `asyncio.to_thread`. Revisit only if the
  store outgrows SQLite.
- **Event ids are local and renumbered:** event scopes are `("event", "<gid>:<n>")`; deleting and
  recreating events assigns new ids, so `member_event` must be re-pointed (only the main `ever` case
  is automatic).
- **One store per process:** any new per-command workspace must come from `build_child`; opening a
  second `LayeredWorkspace` per command was a real bug (`probe_workspace`, fixed in `44ecbc6`).
- **ID mapping across ports:** Discord uses integer snowflakes (`discord:<id>`), while
  CLI uses local profile keys (`cli:<name>` or `#<id>`). Prefixing or namespacing
  scope/actor identifiers in Core avoids collisions if a single DB is shared across
  ports.
- **Interaction context protocol:** Red `Context` vs. `discord.py` `Interaction`
  (`send`, `typing`, `clean_prefix`) needs a clean protocol in `dronefly-discord`
  (expanding `InteractionContext`) and a pagination/menu replacement for Red menus in
  `dronefly-discord/menus.py`.
- **Cross-repo release coordination:** practised cascade (see `.clinerules`): bump
  `dronefly-core` (version + lock), then `dronefly-discord` (own version **and** core pin), then the
  `dronefly-cli` core pin and the bot's discord pin, then the monorepo lock. Steps 1–3 landed this
  way at core `0.5.4.dev8` / discord `0.2.4.dev8`.
