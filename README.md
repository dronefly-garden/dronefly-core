# Dronefly core

Part of the [Dronefly Project](https://github.com/dronefly-garden), developed and
maintained by the Dronefly Project team.

Dronefly core provides the platform-agnostic domain models, iNaturalist services, and
persistence for the Dronefly Project. The 0.7 series is in development and is published as
pre-releases; there is no API or data compatibility promise until 0.7.1.

## Workspace storage (schema v5)

Runtime state lives in a SQLite workspace DB (`~/.local/share/dronefly-core/workspace.db` by
default, or `workspace-<instance>.db`), implemented by `dronefly/core/workspace/db.py` and
`WorkspaceController`. `config.toml` is a human-authored, read-only seed/overlay: runtime mutations
are never written back to it. `LayeredWorkspace` is the writable contract; `Workspace` /
`CoreConfigWorkspace` remain the read-only TOML model.

# Related packages

## Dronefly command-line client

The [dronefly-cli](https://github.com/dronefly-garden/dronefly-cli) command-line
client provides a standalone text user interface that can perform a usable
subset of Dronefly Discord bot's capabilities, built solely with Dronefly core.

## Dronefly Discord bot

Dronefly Discord bot brings [iNaturalist](https://www.inaturalist.org) taxa,
observations, and other data from the site into conversations on the
[Discord](https://discord.com) chat platform.
