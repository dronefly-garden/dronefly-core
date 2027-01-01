"""Tests for format_taxon_name rank and italics rendering."""

from pyinaturalist import Taxon

from dronefly.core.formatters.generic import format_taxon_name


def make_taxon(name, rank, common_name=None):
    return Taxon(
        id=1,
        name=name,
        rank=rank,
        is_active=True,
        preferred_common_name=common_name,
    )


def test_species_name_is_italicized_only_with_italics():
    taxon = make_taxon("Corvus corax", "species", "Common Raven")
    assert format_taxon_name(taxon) == "*Corvus corax* (Common Raven)"
    assert format_taxon_name(taxon, with_italics=False) == "Corvus corax (Common Raven)"


def test_rank_prefix_is_kept_without_italics():
    taxon = make_taxon("Aves", "class", "Birds")
    assert format_taxon_name(taxon) == "Class Aves (Birds)"
    assert format_taxon_name(taxon, with_italics=False) == "Class Aves (Birds)"


def test_same_name_taxa_at_different_ranks_stay_distinct_without_italics():
    genus = make_taxon("Taraxacum", "genus", "Dandelions")
    section = make_taxon("Taraxacum", "section", "Dandelions")
    assert (
        format_taxon_name(genus, with_italics=False) == "Genus Taraxacum (Dandelions)"
    )
    assert (
        format_taxon_name(section, with_italics=False)
        == "Section Taraxacum (Dandelions)"
    )
    assert format_taxon_name(genus) == "Genus *Taraxacum* (Dandelions)"
    assert format_taxon_name(section) == "Section Taraxacum (Dandelions)"


def test_trinomial_abbreviation_is_kept_without_italics():
    taxon = make_taxon("Anser anser domesticus", "subspecies", "Domestic Goose")
    assert (
        format_taxon_name(taxon) == "*Anser anser* ssp. *domesticus* (Domestic Goose)"
    )
    assert (
        format_taxon_name(taxon, with_italics=False)
        == "Anser anser ssp. domesticus (Domestic Goose)"
    )


def test_taxon_name_and_common_name_are_escaped():
    taxon = make_taxon("Corvus corax", "species", "Common_Raven")
    assert format_taxon_name(taxon) == "*Corvus corax* (Common\\_Raven)"
    assert (
        format_taxon_name(taxon, with_italics=False, with_escapes=False)
        == "Corvus corax (Common_Raven)"
    )


def test_matched_term_is_escaped():
    taxon = Taxon(
        id=1,
        name="Corvus corax",
        rank="species",
        is_active=True,
        preferred_common_name="Common Raven",
        matched_term="ra_ven",
    )
    assert format_taxon_name(taxon, with_term=True) == "*Corvus corax* (ra\\_ven)"
    assert (
        format_taxon_name(taxon, with_term=True, with_escapes=False)
        == "*Corvus corax* (ra_ven)"
    )


def test_hierarchy_bolding_is_markdown_only():
    taxon = make_taxon("Taraxacum", "genus")
    assert (
        format_taxon_name(taxon, hierarchy=True, with_common=False)
        == "\n> ***Taraxacum***"
    )
    assert (
        format_taxon_name(taxon, hierarchy=True, with_common=False, with_italics=False)
        == "Taraxacum"
    )
