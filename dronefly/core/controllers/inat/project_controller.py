from pyinaturalist import Paginator
from pyinaturalist.controllers import ProjectController as pyiNatProjectController
from pyinaturalist.v1 import get_projects_by_id

from ...models.project import UserProject


class ProjectController(pyiNatProjectController):
    def user_projects_from_ids(self, project_ids, **params) -> Paginator[UserProject]:
        """Get user projects by ID."""
        return self.client.paginate(
            get_projects_by_id, UserProject, project_id=project_ids, **params
        )
