# Dronefly core

Part of the [Dronefly Project](https://github.com/dronefly-garden), developed and
maintained by the Dronefly Project team.

This is an incomplete rewrite of [Dronefly](https://dronefly.readthedocs.io)
Discord bot's core components. We're not yet making version guarantees until
it is more usable.

## Workspace storage (schema v5)

Runtime state lives in a SQLite workspace DB (`~/.local/share/dronefly-core/workspace.db` by
default, or `workspace-<instance>.db`), implemented by `dronefly/core/workspace/db.py` and
`WorkspaceController`. `config.toml` is a human-authored, read-only seed/overlay: runtime mutations
are never written back to it. `LayeredWorkspace` is the writable contract; `Workspace` /
`CoreConfigWorkspace` remain the read-only TOML model.

# Related packages

## Dronefly command-line client

The [dronefly-cli](https://github.com/dronefly-garden/dronefly-cli) command-line
client will provide a standalone text user interface that can perform a usable
subset of Dronefly Discord bot's capabilities, built solely with Dronefly core.

## Dronefly Discord bot

Dronefly Discord bot brings [iNaturalist](https://www.inaturalist.org) taxa,
observations, and other data from the site into conversations on the
[Discord](https://discord.com) chat platform.
