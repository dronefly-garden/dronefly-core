# dronefly/core/models/user_profile.py (or split between user_profile.py & project_stats.py)
from typing import Optional
from attrs import define, field
from pyinaturalist.models import User, Project


@define
class StatCount:
    """Count and optional leaderboard rank for a single metric."""

    count: int = 0
    rank: Optional[int] = None


@define
class ProjectUserStats:
    """Focused view of a user's contributions (and optional ranks) for one project."""

    project_id: int
    project: Project
    main: bool = False
    abbrev: Optional[str] = None
    emoji: Optional[str] = None
    obs: StatCount = field(factory=StatCount)
    spp: StatCount = field(factory=StatCount)
    taxa: StatCount = field(factory=StatCount)


@define
class UserProfile:
    """Workspace-scoped profile summary for a user."""

    user: User
    identifications_count: int = 0
    annotations_count: int = 0
    project_stats: list[ProjectUserStats] = field(factory=list)
    is_member: bool = False
    # Badge for full membership, resolved from the workspace's configured
    # member_event (schema v5) rather than a hardwired "ever" project.
    member_event_abbrev: Optional[str] = None
    member_event_emoji: Optional[str] = None


__all__ = [
    "StatCount",
    "ProjectUserStats",
    "UserProfile",
]
