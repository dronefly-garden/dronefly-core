from pathlib import Path
from platformdirs import user_config_dir, user_data_dir

from pyinaturalist.constants import COMMON_RANKS, RANK_EQUIVALENTS, RANK_LEVELS

# Config & data files are primarily dronefly-core's responsibility:
# - runtime/workspace access should go through dronefly-core interfaces rather
#   than ad-hoc file reads across downstream packages, though setup helpers
#   like `init_cmd.py` may reference default paths directly when helpful.

# The user config dir is given the user-friendly name `dronefly` making it
# easily discoverable without knowing Dronefly's internal structure.
USER_CONFIG_DIR = Path(user_config_dir()) / "dronefly"
# Workspace config file for the whole dronefly suite:
WORKSPACE_TOML_PATH = USER_CONFIG_DIR / "workspace.toml"


# All data paths are in `dronefly-core` reflecting the component that is
# responsible for access.
USER_DATA_PATH = Path(user_data_dir()) / "dronefly-core"
# TODO: remove CONFIG_PATH once dronefly suite is wholly updated to use
# ~/.dronefly/workspace.toml instead. It is scaffolding we used in the
# early stages of development analagous to Red's JSON Config backing store
# but kept in a human-writable format for ease of use.
CONFIG_PATH = USER_DATA_PATH / "config.toml"

WORKSPACE_DB_NAME = "workspace.db"
# Standalone default, used by `dronefly-cli` and read-only tooling. The Red bot
# deliberately keeps its DB inside the cog's Red data dir instead
# (`data/<instance>/cogs/INatCog/workspace.db`) so that Red's own
# `redbot-setup backup` covers it and every instance owns a separate database.
WORKSPACE_DB_PATH = USER_DATA_PATH / WORKSPACE_DB_NAME
RATELIMIT_FILE = USER_DATA_PATH / "ratelimit.db"
RATELIMIT_LOCK_FILE = USER_DATA_PATH / "ratelimit.lock"
CACHE_FILE = USER_DATA_PATH / "api_requests.db"

# Map Dronefly User param names to iNat API param names:
INAT_USER_DEFAULT_PARAMS = {
    "inat_place_id": "preferred_place_id",
    "inat_lang": "locale",
}
# User-settable defaults:
INAT_USER_DEFAULTS = {"locale": None, "preferred_place_id": 1}
# All defaults:
INAT_DEFAULTS = {**INAT_USER_DEFAULTS, "all_names": True}

PLANTAE_ID = 47126
TRACHEOPHYTA_ID = 211194
RANK_KEYWORDS = tuple(RANK_LEVELS.keys()) + tuple(RANK_EQUIVALENTS.keys())
RANK_LEVEL_NAMES = {}
# TODO: import from pyinaturalist.constants instead of defining here:
# - see https://github.com/pyinat/pyinaturalist/commit/82cee9d642538a8afb3add8809cca161345bdc68
RANK_LEVEL_REPRESENTATIVE_RANKS = {
    5: "subspecies",
    10: "species",
    20: "genus",
}
RANKS_FOR_LEVEL = {}
for rank, level in RANK_LEVELS.items():
    RANK_LEVEL_NAMES[level] = RANK_LEVEL_REPRESENTATIVE_RANKS.get(level) or rank
    if level not in RANKS_FOR_LEVEL:
        RANKS_FOR_LEVEL[level] = [rank]
    else:
        RANKS_FOR_LEVEL[level].append(rank)

TAXON_PRIMARY_RANKS = COMMON_RANKS
TRINOMIAL_ABBR = {"variety": "var.", "subspecies": "ssp.", "form": "f."}
