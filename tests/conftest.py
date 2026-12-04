from contextlib import contextmanager

MINIMAL_WORKSPACE_TOML = """
[places]
ns = 6853

[projects]
ever = 48611

[event_projects.ever]
main = true
project_id = 48611

[event_projects.2026]
main = true
project_id = 226845

[event_projects.2025]
project_id = 226845

[users.1]
inat_user_id = 545640
inat_place_id = 6853
is_member = true

[users.2]
inat_user_id = 555472
inat_place_id = 6712
"""


class FakePaginator:
    """Minimal async paginator exposing only async_count()."""

    def __init__(self, count):
        self._count = count

    async def async_count(self):
        return self._count


class FakeObservations:
    """Fake observations endpoint returning canned counts."""

    def __init__(self, search_count=0, species_count=0):
        self.search_total = search_count
        self.species_total = species_count
        self.search_calls = []
        self.species_calls = []

    def search(self, **kwargs):
        self.search_calls.append(kwargs)
        return FakePaginator(self.search_total)

    async def species_count(self, **kwargs):
        self.species_calls.append(kwargs)
        return self.species_total


class FakeUsers:
    """Fake users endpoint yielding a single canned user."""

    def __init__(self, user):
        self._user = user

    def from_ids(self, _user_id):
        async def gen():
            yield self._user

        return gen()


class FakeClient:
    """Fake iNat client with just the endpoints used by user queries."""

    def __init__(self, user=None, search_count=0, species_count=0):
        self.ctx = None
        self.users = FakeUsers(user)
        self.observations = FakeObservations(search_count, species_count)


class FakeINatClient:
    """Stand-in for iNatClient supporting set_ctx() as a context manager."""

    def __init__(self, client):
        self._client = client

    @contextmanager
    def set_ctx(self, ctx):
        self._client.ctx = ctx
        yield self._client
