"""Tests for escaping iNat data: plain text is escaped, link text is plain.

Discord renders an embed's masked-link text literally (no escapes, no
italics), so data is escaped only outside links; select option text is plain.
"""

from pyinaturalist import (
    ConservationStatus,
    EstablishmentMeans,
    Observation,
    Place,
    Project,
    Taxon,
    User,
)

from dronefly.core.formatters.generic import (
    ObservationFormatter,
    format_taxon_conservation_status,
    format_taxon_establishment_means,
)
from dronefly.core.query import QueryResponse


def make_observation():
    taxon = Taxon(
        id=4,
        name="Corvus corax",
        rank="species",
        rank_level=10,
        is_active=True,
        preferred_common_name="Common_Raven",
    )
    user = User(id=1, login="john_doe", name="John Doe")
    return Observation(id=9, taxon=taxon, user=user, place_guess="Some_Place")


def test_conservation_status_escapes_plain_text_only():
    status = ConservationStatus(
        id=1,
        status="endangered",
        status_name="Endangered_Name",
        authority="IUCN_Red List",
    )
    # The status name is plain text; the authority is link text.
    assert format_taxon_conservation_status(status) == (
        "Endangered\\_Name (ENDANGERED) (IUCN_Red List)"
    )
    assert (
        format_taxon_conservation_status(status, brief=True)
        == "Endangered_Name (ENDANGERED)"
    )


def test_establishment_means_link_text_is_plain():
    means = EstablishmentMeans(
        id=2,
        establishment_means="endemic",
        place=Place(id=3, display_name="Some_Place"),
    )
    assert "endemic to Some_Place" in format_taxon_establishment_means(means)


def test_observation_escapes_plain_text_but_link_text_is_plain():
    obs = make_observation()
    formatter = ObservationFormatter(obs, with_link=False)
    title, summary = formatter.format_title_summary(with_link=False)
    assert title.startswith("*Corvus corax* by john\\_doe")
    assert (
        "Observed by [John Doe (john_doe)]"
        "(https://www.inaturalist.org/people/john_doe) at Some\\_Place"
    ) in summary


def test_observation_taxon_link_text_plain_common_name_escaped():
    obs = make_observation()
    formatter = ObservationFormatter(obs, with_link=True)
    summary = formatter.format_summary(obs.taxon, None)
    assert (
        "[Corvus corax](https://www.inaturalist.org/taxa/4) (Common\\_Raven)" in summary
    )


def test_observation_compact_select_text_is_plain():
    obs = make_observation()
    formatter = ObservationFormatter(
        obs,
        with_link=False,
        compact=True,
        with_description=False,
        with_escapes=False,
    )
    label, description = formatter.format_title_summary(
        with_link=False, with_italics=False
    )
    assert label == "Corvus corax"
    assert "john_doe" in description
    assert "Some_Place" in description
    assert "\\" not in label
    assert "\\" not in description


def test_query_description_escapes_project_and_place_names():
    query_response = QueryResponse(
        project=Project(id=7, title="Some_Project"),
        place=Place(id=5, display_name="Some_Place"),
    )
    response = query_response.obs_query_description()
    assert "in Some\\_Project" in response
    assert "from Some\\_Place" in response


def test_query_description_plain_for_link_text():
    query_response = QueryResponse(
        taxon=Taxon(
            id=4,
            name="Corvus corax",
            rank="species",
            rank_level=10,
            is_active=True,
            preferred_common_name="Common_Raven",
        ),
        project=Project(id=7, title="Some_Project"),
        place=Place(id=5, display_name="Some_Place"),
    )
    response = query_response.obs_query_description(with_markdown=False)
    assert "Corvus corax (Common_Raven)" in response
    assert "in Some_Project" in response
    assert "from Some_Place" in response
    assert "*" not in response
    assert "\\" not in response
