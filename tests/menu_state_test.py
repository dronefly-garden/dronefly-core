import json

import pytest
from pyinaturalist import Taxon

from dronefly.core.formatters import (
    CountFormatter,
    CountsFormatter,
    QualifiedTaxonFormatter,
)
from dronefly.core.menus.count import CountSource
from dronefly.core.menus.counts import CountsSource
from dronefly.core.menus.state import (
    MenuStateError,
    decode_count_source,
    decode_taxon_source,
    encode_count_source,
    encode_taxon_source,
)
from dronefly.core.menus.taxon import TaxonSource
from dronefly.core.models import UserCount
from dronefly.core.query import QueryResponse


class DummyPaginator:
    def __init__(self, count=42):
        self._count = count
        self.total_results = count

    def count(self):
        return self._count


class FakeObservations:
    def __init__(self):
        self.search_calls = []
        self.species_calls = []

    def search(self, **kwargs):
        self.search_calls.append(kwargs)
        return DummyPaginator()

    async def species_count(self, **kwargs):
        self.species_calls.append(kwargs)
        return 3


class FakeClient:
    def __init__(self):
        self.observations = FakeObservations()


def make_taxon():
    return Taxon(
        id=1,
        name="Aves",
        rank="class",
        preferred_common_name="Birds",
        ancestor_ids=[48460],
        parent_id=48460,
        observations_count=42,
        is_active=True,
    )


def make_user_count():
    return UserCount.from_json(
        {
            "id": 545640,
            "login": "benarmstrong",
            "name": "Ben Armstrong",
            "observation_count": 5,
            "species_count": 3,
        }
    )


def make_query_response():
    return QueryResponse(taxon=make_taxon(), options={"verifiable": "true"})


def make_taxon_source(client):
    query_response = make_query_response()
    counts_formatter = CountsFormatter()
    count = make_user_count()
    counts_source = CountsSource(
        entries=[count],
        inat_client=client,
        query_response=query_response,
        counts_formatter=counts_formatter,
        per_page=15,
    )
    counts_formatter.source = counts_source
    formatter = QualifiedTaxonFormatter(
        query_response,
        DummyPaginator(),
        taxon=query_response.taxon,
        with_url=False,
        max_len=100,
        counts_formatter=counts_formatter,
        counts_page=[count],
    )
    return TaxonSource(formatter, with_ancestors=False)


def make_count_source(client):
    query_response = make_query_response()
    count = make_user_count()
    counts_formatter = CountsFormatter()
    counts_source = CountsSource(
        entries=[count],
        inat_client=client,
        query_response=query_response,
        counts_formatter=counts_formatter,
        per_page=15,
    )
    counts_formatter.source = counts_source
    formatter = CountFormatter(
        query_response,
        counts_formatter=counts_formatter,
        counts_page=[count],
    )
    source = CountSource(count=count, formatter=formatter)
    formatter.source = source
    return source


def test_taxon_source_roundtrip_preserves_rendering():
    client = FakeClient()
    source = make_taxon_source(client)
    before = source.format_page()

    state = encode_taxon_source(source)
    # State must survive the JSON column roundtrip.
    decoded = decode_taxon_source(json.loads(json.dumps(state)), client)

    assert decoded.with_ancestors is False
    assert decoded.format_page() == before
    assert decoded.formatter.taxon.ancestor_ids == [48460]
    assert decoded.counts_source.entries[0].login == "benarmstrong"
    # The cached observation count is restored without an API call.
    assert client.observations.search_calls == []
    assert decoded.formatter.observations.count() == 42


def test_taxon_source_roundtrip_with_toggled_counts():
    client = FakeClient()
    source = make_taxon_source(client)
    source.counts_source.entries.append(
        UserCount.from_json(
            {
                "id": 1,
                "login": "other",
                "name": "Other",
                "observation_count": 9,
                "species_count": 4,
            }
        )
    )

    state = encode_taxon_source(source)
    decoded = decode_taxon_source(json.loads(json.dumps(state)), client)

    assert [entry.id for entry in decoded.counts_source.entries] == [545640, 1]


def test_count_source_roundtrip_preserves_rendering():
    client = FakeClient()
    source = make_count_source(client)
    before = source.format_page()

    state = encode_count_source(source)
    decoded = decode_count_source(json.loads(json.dumps(state)), client)

    assert decoded.format_page() == before
    assert decoded.count.id == 545640


def test_taxon_source_roundtrip_preserves_photos():
    client = FakeClient()
    taxon = Taxon.from_json(
        {
            "id": 1,
            "name": "Aves",
            "rank": "class",
            "preferred_common_name": "Birds",
            "ancestor_ids": [48460],
            "parent_id": 48460,
            "observations_count": 42,
            "is_active": True,
            "default_photo": {
                "id": 10,
                "url": "https://static.inaturalist.org/photos/10/square.jpg",
            },
            "taxon_photos": [
                {
                    "photo": {
                        "id": 10,
                        "url": "https://static.inaturalist.org/photos/10/square.jpg",
                    }
                }
            ],
        }
    )
    query_response = QueryResponse(taxon=taxon, options={"verifiable": "true"})
    formatter = QualifiedTaxonFormatter(
        query_response,
        DummyPaginator(),
        taxon=taxon,
        with_url=False,
        max_len=100,
        image_number=1,
    )
    source = TaxonSource(formatter, with_ancestors=False)

    decoded = decode_taxon_source(
        json.loads(json.dumps(encode_taxon_source(source))), client
    )

    assert decoded.formatter.image_number == 1
    assert decoded.query_response.taxon.default_photo.id == 10
    assert [photo.id for photo in decoded.query_response.taxon.taxon_photos] == [10]


def test_unknown_state_version_is_rejected():
    state = encode_taxon_source(make_taxon_source(FakeClient()))
    state["version"] = 999
    with pytest.raises(MenuStateError):
        decode_taxon_source(state, FakeClient())
