"""Tests that iNat data is escaped before the Markdown markup we add."""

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


def test_conservation_status_display_name_and_authority_are_escaped():
    status = ConservationStatus(
        id=1,
        status="endangered",
        status_name="Endangered_Name",
        authority="IUCN_Red List",
    )
    assert format_taxon_conservation_status(status) == (
        "Endangered\\_Name (ENDANGERED) (IUCN\\_Red List)"
    )
    assert (
        format_taxon_conservation_status(status, brief=True)
        == "Endangered\\_Name (ENDANGERED)"
    )


def test_establishment_means_place_name_is_escaped():
    means = EstablishmentMeans(
        id=2,
        establishment_means="endemic",
        place=Place(id=3, display_name="Some_Place"),
    )
    assert "endemic to Some\\_Place" in format_taxon_establishment_means(means)


def test_observation_title_and_summary_escape_data():
    obs = make_observation()
    formatter = ObservationFormatter(obs, with_link=False)
    title, summary = formatter.format_title_summary(with_link=False)
    assert title.startswith("*Corvus corax* by john\\_doe")
    assert (
        "Observed by [John Doe (john\\_doe)]"
        "(https://www.inaturalist.org/people/john_doe) at Some\\_Place"
    ) in summary


def test_observation_taxon_link_common_name_is_escaped():
    obs = make_observation()
    formatter = ObservationFormatter(obs, with_link=True)
    summary = formatter.format_summary(obs.taxon, None)
    assert (
        "[*Corvus corax*](https://www.inaturalist.org/taxa/4) (Common\\_Raven)"
        in summary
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
