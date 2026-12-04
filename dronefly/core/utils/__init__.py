from typing import TYPE_CHECKING
from itertools import zip_longest
import re
from time import time
from urllib.parse import urlencode

from pyinaturalist import COMMON_RANKS, RANK_LEVELS

from dronefly.core.constants import RANKS_FOR_LEVEL
from dronefly.core.formatters.constants import WWW_BASE_URL

if TYPE_CHECKING:
    from dronefly.core.query.query import QueryResponse

DEQUOTE = re.compile(r'^"?(.*?)"?$')


def dequote(value: str) -> str:
    """Remove a single pair of surrounding double-quotes, if present."""
    return re.sub(DEQUOTE, r"\1", value)


def grouper(iterable, n, fillvalue=None):
    """Collect data into fixed-length chunks or blocks.

    grouper('ABCDEFG', 3, 'x') --> ABC DEF Gxx
    """
    args = [iter(iterable)] * n
    return zip_longest(*args, fillvalue=fillvalue)


def cache_busting_id() -> str:
    """A unique id suitable to bust a cache of a URL preview (unfurl).

    Append this string to any URL that a chat platform previews to bust the
    platform's cache of the preview.
    """
    return str(int(time() % 10000)).zfill(4)


def included_ranks(per_rank: str):
    if per_rank == "main":
        ranks = []
        for rank in COMMON_RANKS:
            ranks += RANKS_FOR_LEVEL[RANK_LEVELS[rank]]
    else:
        ranks = [key for key in RANK_LEVELS.keys() if key != "stateofmatter"]
    return ranks


def lifelists_url_from_query_response(query_response: "QueryResponse"):
    """Lifelists url for a user from query_response."""
    user = query_response.user
    obs_args = query_response.obs_args()
    # TODO: use taxon_id common ancestor if multiple taxon_ids
    #       - see `,related`
    # TODO: use place_id smallest enclosing (major) place if multiple place_ids
    #       - no place hierarchy support yet in dronefly
    url = f"{WWW_BASE_URL}/lifelists/{user.login}"
    lifelists_obs_args = {
        key: val
        for key in ("taxon_id", "place_id")
        if (val := obs_args.get(key)) and "," not in str(val)
    }
    if lifelists_obs_args:
        url += f"?{urlencode(lifelists_obs_args)}"
    return url


def obs_url_from_v1(params: dict):
    """Observations query URL corresponding to /v1/observations API params."""
    url = WWW_BASE_URL + "/observations"
    if params:
        if "observed_on" in params:
            _params = params.copy()
            _params["on"] = params["observed_on"]
            del _params["observed_on"]
        else:
            _params = params
        url += "?" + urlencode(_params)
    return url
