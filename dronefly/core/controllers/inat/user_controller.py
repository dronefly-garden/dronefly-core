from typing import Iterable, Optional

from pyinaturalist.constants import MultiIntOrStr
from pyinaturalist.controllers import UserController as pyiNatUserController
from pyinaturalist.converters import ensure_list
from pyinaturalist.models import User
from pyinaturalist.v1 import get_user_by_id

from ...models import Context, StatCount
from ...paginator import Paginator, IDPaginator


class UserController(pyiNatUserController):
    def from_ids(self, user_ids: MultiIntOrStr, **params) -> Paginator[User]:
        """Return our paginator with async_one instead of pyiNat's"""
        return self.client.paginate(
            get_user_by_id, User, cls=IDPaginator, ids=ensure_list(user_ids), **params
        )

    async def from_dronefly_users(
        self, dronefly_users: Iterable, ctx: Context, **params
    ) -> Paginator[User]:
        """Get iNat users for list of dronefly users"""
        inat_user_ids = [
            inat_user_id
            for dronefly_user in dronefly_users
            if (inat_user_id := await ctx.workspace.inat_user_id(dronefly_user))
            is not None
        ]
        return self.client.paginate(
            get_user_by_id,
            User,
            cls=IDPaginator,
            ids=ensure_list(inat_user_ids),
            **params,
        )


async def get_user_project_stats(
    client,
    project_id: int,
    user: User,
    category: str = "obs",
    with_rank: bool = True,
) -> StatCount:
    """Fetch observation, species, or leaf-taxa counts (and optional rank) for a user."""

    async def get_unranked_count(*args, **kwargs) -> int:
        params = {"user_id": user.id, "per_page": 0, **kwargs}
        if project_id:
            params["project_id"] = project_id
        # Adapt to core client's async observation search / species_counts endpoint
        response = await client.observations.search(*args, **params)
        return response.total_results if response else 0

    if category == "taxa":
        count = await get_unranked_count(count_only=True, endpoint="species_counts")
        return StatCount(count=count, rank=None)

    rank: Optional[int] = None
    count: int = 0

    if with_rank:
        rank_params = {}
        if category == "spp":
            rank_params["order_by"] = "species_count"
        if project_id:
            rank_params["project_id"] = project_id

        # Fetches top 500 observers for the project/query
        observers = await client.observations.observers(**rank_params)
        for index, observer in enumerate(observers):
            if observer.user.id == user.id:
                rank = index + 1
                count = (
                    observer.species_count
                    if category == "spp"
                    else observer.observation_count
                )
                break

    if not (with_rank and rank):
        if category == "spp":
            count = await get_unranked_count(hrank="species", endpoint="species_counts")
        else:
            count = await get_unranked_count()

    return StatCount(count=count, rank=rank)
