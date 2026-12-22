# dronefly/core/query/stats.py
import inspect
from typing import Optional, Union

from pyinaturalist.models import Project, User

from ..models.stats import ProjectUserStats, StatCount, UserProfile
from ..models.workspace import Workspace


def _obs_filter_kwargs(user_id: int, project_id: int, **extra) -> dict:
    params = {"user_id": user_id, **extra}
    if project_id:
        params["project_id"] = project_id
    return params


async def _fetch_search_count(client, user_id: int, project_id: int, **extra) -> int:
    params = _obs_filter_kwargs(user_id, project_id, per_page=0, **extra)
    paginator = client.observations.search(**params)
    if hasattr(paginator, "async_count"):
        return await paginator.async_count()
    count = paginator.count()
    return await count if inspect.isawaitable(count) else count


async def _fetch_species_count(client, user_id: int, project_id: int, **extra) -> int:
    params = _obs_filter_kwargs(user_id, project_id, **extra)
    return await client.observations.species_count(**params)


async def _fetch_observer_rank_and_count(
    client,
    user_id: int,
    project_id: int,
    category: str,
) -> tuple[Optional[int], Optional[int]]:
    params = {"per_page": 0}
    if project_id:
        params["project_id"] = project_id
    if category == "spp":
        params["order_by"] = "species_count"

    paginator = client.observations.observers(**params)
    observers = await paginator.async_all()
    for index, user_count in enumerate(observers):
        if user_count.id == user_id:
            count = (
                user_count.species_count
                if category == "spp"
                else user_count.observation_count
            )
            return index + 1, count
    return None, None


async def get_user_project_stats(
    client,
    project_id: int,
    user: User,
    category: str = "obs",
    with_rank: bool = True,
) -> StatCount:
    """Return a StatCount for observations ('obs'), species ('spp'), or leaf taxa ('taxa')."""
    rank: Optional[int] = None
    count: Optional[int] = None

    if with_rank and category in ("obs", "spp"):
        rank, count = await _fetch_observer_rank_and_count(
            client, user.id, project_id, category
        )

    if count is None:
        if category == "obs":
            count = await _fetch_search_count(client, user.id, project_id)
        elif category == "spp":
            count = await _fetch_species_count(
                client, user.id, project_id, hrank="species"
            )
        elif category == "taxa":
            count = await _fetch_species_count(client, user.id, project_id)
        else:
            raise ValueError(f"Unsupported stats category: {category}")

    return StatCount(count=count or 0, rank=rank)


async def get_project_user_stats(
    client,
    project: Optional[Project],
    user: User,
    *,
    abbrev: Optional[str] = None,
    emoji: Optional[str] = None,
    with_rank: bool = True,
    workspace: Optional[Workspace] = None,
) -> ProjectUserStats:
    """Build ProjectUserStats for a single project or pseudo-project 0 when project is None."""
    project_id = project.id if project else 0
    obs = await get_user_project_stats(
        client, project_id, user, category="obs", with_rank=with_rank
    )
    main = False
    if workspace and abbrev:
        event_projects = await workspace.get_event_projects()
        event_project = event_projects.get(abbrev)
        if event_project:
            main = bool(event_project.get("main", False))
    if obs.count == 0:
        zero = StatCount(count=0, rank=None)
        return ProjectUserStats(
            project_id=project_id,
            project=project,
            main=main,
            abbrev=abbrev,
            emoji=emoji,
            obs=obs,
            spp=zero,
            taxa=zero,
        )

    spp = await get_user_project_stats(
        client, project_id, user, category="spp", with_rank=with_rank
    )
    taxa = await get_user_project_stats(
        client, project_id, user, category="taxa", with_rank=False
    )
    return ProjectUserStats(
        project_id=project_id,
        project=project,
        main=main,
        abbrev=abbrev,
        emoji=emoji,
        obs=obs,
        spp=spp,
        taxa=taxa,
    )


async def build_user_profile(
    client,
    user: User,
    workspace: Optional[Workspace] = None,
    user_ref: Optional[Union[str, int]] = None,
    *,
    member_event_abbrev: Optional[str] = None,
    member_event_emoji: Optional[str] = None,
    discord_guild_member=None,
    project_observed_by_ids=None,
    projects=None,
) -> UserProfile:
    """Build a workspace-scoped UserProfile for the given user.

    ``projects`` may carry already-fetched iNat projects, e.g.
    ``{project_id: Project}``; otherwise main project ids are fetched
    here. Passing pre-fetched projects lets the computed member check
    reuse the project already loaded for stats.
    """
    event_projects = await workspace.get_event_projects() if workspace else {}
    if workspace is not None and user_ref is not None:
        member_kw = {}
        if discord_guild_member is not None:
            member_kw["discord_guild_member"] = discord_guild_member
        if project_observed_by_ids is not None:
            member_kw["project_observed_by_ids"] = project_observed_by_ids
        is_member = await workspace.is_member(user_ref, **member_kw)
    else:
        is_member = False

    main_projects = {
        int(cfg.get("project_id", 0)): (abbrev, cfg)
        for abbrev, cfg in event_projects.items()
        if cfg.get("main")
    }
    # Project 0 is the pseudo-project ("ever"): no iNat authority, so it is
    # never dropped by the observed-by filter below.
    if not main_projects and "ever" in event_projects:
        main_projects = {0: ("ever", event_projects["ever"])}
    real_project_ids = [pid for pid in main_projects if pid]

    fetched_projects: dict[int, Project] = {}
    if projects:
        fetched_projects = {int(pid): p for pid, p in projects.items()}
    elif real_project_ids:
        fetched_projects_list = await client.projects.user_projects_from_ids(
            real_project_ids
        ).async_all()
        fetched_projects = {p.id: p for p in fetched_projects_list}

    project_stats: list[ProjectUserStats] = []
    for project_id, (abbrev, cfg) in main_projects.items():
        project = fetched_projects.get(project_id)
        if project_id and not project:
            continue
        if project and user.id not in project.observed_by_ids():
            continue
        stats = await get_project_user_stats(
            client,
            project,
            user,
            abbrev=abbrev,
            emoji=cfg.get("emoji"),
            with_rank=False,
            workspace=workspace,
        )
        project_stats.append(stats)

    return UserProfile(
        user=user,
        identifications_count=getattr(user, "identifications_count", 0) or 0,
        annotations_count=getattr(user, "annotated_observations_count", 0) or 0,
        project_stats=project_stats,
        is_member=is_member,
        member_event_abbrev=member_event_abbrev,
        member_event_emoji=member_event_emoji,
    )
