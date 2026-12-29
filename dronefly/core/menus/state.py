"""Versioned snapshots of menu sources so posted menus survive a restart.

The Discord message keeps its components across a bot restart, but the
formatter/query state that button callbacks operate on lives only in memory.
This module captures just what the menu needs to render and handle its
buttons: the query response entities, formatter flags, and counts attached by
user/place toggles. It is per-instance runtime state, not workspace config.
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Optional

from pyinaturalist.models import (
    ControlledTerm,
    ControlledTermValue,
    IconPhoto,
    Place,
    Project,
    Taxon,
    User,
)
from pyinaturalist.models.base import BaseModel

from ..formatters.generic import (
    CountFormatter,
    CountsFormatter,
    QualifiedTaxonFormatter,
    TaxonFormatter,
)
from ..models import PlaceCount, UserCount
from ..models.project import UserProject
from ..query.query import DateSelector, QueryResponse
from .count import CountSource
from .counts import CountsSource
from .taxon import TaxonSource

STATE_VERSION = 1


class MenuStateError(ValueError):
    """Raised when persisted menu state cannot be decoded."""


_MODEL_CLASSES: dict[str, type[BaseModel]] = {
    "Taxon": Taxon,
    "User": User,
    "Place": Place,
    "Project": Project,
    "UserProject": UserProject,
    "ControlledTerm": ControlledTerm,
    "ControlledTermValue": ControlledTermValue,
    "UserCount": UserCount,
    "PlaceCount": PlaceCount,
}


def _jsonable(value: Any) -> Any:
    """Convert model/dict values into JSON-safe primitives."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _jsonable(val) for key, val in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if type(value).__name__ == "_NullModel":
        return None
    if isinstance(value, BaseModel):
        return _jsonable(value.to_dict(recurse=True))
    raise MenuStateError(f"Cannot serialize menu state value: {type(value)!r}")


def _encode_model(model: Optional[BaseModel]) -> Optional[dict]:
    if model is None:
        return None
    if not isinstance(model, BaseModel):
        raise MenuStateError(f"Not a pyinaturalist model: {type(model)!r}")
    try:
        data = model.to_dict(recurse=True)
    except Exception as exc:  # noqa: BLE001 - surface as state error
        raise MenuStateError(f"Cannot serialize {type(model).__name__}") from exc
    state = {"type": type(model).__name__, "data": _jsonable(data)}
    if isinstance(model, Taxon) and isinstance(model.default_photo, IconPhoto):
        # Taxon substitutes its iconic-taxon icon when it has no photo;
        # from_json would rebuild it as a plain Photo and lose the
        # square/thumbnail URL formatting.
        state["default_photo_icon"] = True
    return state


def _decode_model(state: Optional[dict]) -> Optional[BaseModel]:
    if state is None:
        return None
    try:
        cls_name = state["type"]
        data = state["data"]
    except (KeyError, TypeError) as exc:
        raise MenuStateError("Malformed model state") from exc
    cls = _MODEL_CLASSES.get(cls_name)
    if cls is None:
        raise MenuStateError(f"Unknown model type in menu state: {cls_name!r}")
    try:
        model = cls.from_json(data)
    except Exception as exc:  # noqa: BLE001 - surface as state error
        raise MenuStateError(f"Cannot rebuild {cls_name} from menu state") from exc
    if state.get("default_photo_icon") and isinstance(model, Taxon):
        model.default_photo = model.icon
    return model


def _encode_date_value(value: Any) -> Optional[dict]:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return {"type": "datetime", "value": value.isoformat()}
    if isinstance(value, dt.date):
        return {"type": "date", "value": value.isoformat()}
    if isinstance(value, str):
        return {"type": "str", "value": value}
    raise MenuStateError(f"Cannot serialize date value: {type(value)!r}")


def _decode_date_value(state: Optional[dict]) -> Any:
    if state is None:
        return None
    try:
        kind, value = state["type"], state["value"]
        if kind == "datetime":
            return dt.datetime.fromisoformat(value)
        if kind == "date":
            return dt.date.fromisoformat(value)
        if kind == "str":
            return value
    except (KeyError, TypeError, ValueError) as exc:
        raise MenuStateError("Malformed date value in menu state") from exc
    raise MenuStateError(f"Unknown date value type: {kind!r}")


def _encode_date_selector(selector: Optional[DateSelector]) -> Optional[dict]:
    if selector is None:
        return None
    return {
        "d1": _encode_date_value(selector.d1),
        "d2": _encode_date_value(selector.d2),
        "on": _encode_date_value(selector.on),
    }


def _decode_date_selector(state: Optional[dict]) -> Optional[DateSelector]:
    if state is None:
        return None
    if not isinstance(state, dict):
        raise MenuStateError("Malformed date selector in menu state")
    return DateSelector(
        d1=_decode_date_value(state.get("d1")),
        d2=_decode_date_value(state.get("d2")),
        on=_decode_date_value(state.get("on")),
    )


def encode_query_response(query_response: QueryResponse) -> dict:
    """Serialize the iNat entities and options of a QueryResponse."""
    if query_response is None:
        raise MenuStateError("Missing query response")
    controlled_term = getattr(query_response, "controlled_term", None)
    return {
        "taxon": _encode_model(query_response.taxon),
        "user": _encode_model(query_response.user),
        "place": _encode_model(query_response.place),
        "unobserved_by": _encode_model(query_response.unobserved_by),
        "except_by": _encode_model(query_response.except_by),
        "id_by": _encode_model(query_response.id_by),
        "project": _encode_model(query_response.project),
        "options": _jsonable(query_response.options),
        "controlled_term": (
            {
                "term": _encode_model(controlled_term.term),
                "value": _encode_model(controlled_term.value),
            }
            if controlled_term
            else None
        ),
        "observed": _encode_date_selector(query_response.observed),
        "added": _encode_date_selector(query_response.added),
        "sort_by": query_response.sort_by,
        "order": query_response.order,
        "per": query_response.per,
    }


def decode_query_response(state: dict) -> QueryResponse:
    """Rebuild a QueryResponse from a serialized state."""
    if not isinstance(state, dict):
        raise MenuStateError("Malformed query response state")
    controlled_term_state = state.get("controlled_term")
    controlled_term = None
    if controlled_term_state:
        term = _decode_model(controlled_term_state.get("term"))
        value = _decode_model(controlled_term_state.get("value"))
        if term is None or value is None:
            raise MenuStateError("Incomplete controlled term in menu state")
        from ..models.controlled_terms import ControlledTermSelector

        controlled_term = ControlledTermSelector(term=term, value=value)
    try:
        return QueryResponse(
            taxon=_decode_model(state.get("taxon")),
            user=_decode_model(state.get("user")),
            place=_decode_model(state.get("place")),
            unobserved_by=_decode_model(state.get("unobserved_by")),
            except_by=_decode_model(state.get("except_by")),
            id_by=_decode_model(state.get("id_by")),
            project=_decode_model(state.get("project")),
            options=state.get("options"),
            controlled_term=controlled_term,
            observed=_decode_date_selector(state.get("observed")),
            added=_decode_date_selector(state.get("added")),
            sort_by=state.get("sort_by"),
            order=state.get("order"),
            per=state.get("per"),
        )
    except MenuStateError:
        raise
    except Exception as exc:  # noqa: BLE001 - surface as state error
        raise MenuStateError("Cannot rebuild query response from menu state") from exc


def _encode_counts_formatter(formatter: Any) -> Optional[dict]:
    counts_formatter = getattr(formatter, "counts_formatter", None)
    if counts_formatter is None:
        return None
    source = getattr(counts_formatter, "source", None)
    if source is None:
        raise MenuStateError("CountsFormatter has no source")
    page = getattr(formatter, "counts_page", None) or []
    return {
        "query_response": encode_query_response(source.query_response),
        "entries": [_encode_model(entry) for entry in source.entries],
        "page": [_encode_model(entry) for entry in page],
        "per_page": getattr(source, "per_page", 15),
    }


def _decode_counts_formatter(
    state: Optional[dict], inat_client
) -> tuple[Optional[CountsFormatter], Optional[list]]:
    if not state:
        return None, None
    if not isinstance(state, dict):
        raise MenuStateError("Malformed counts state")
    query_response = decode_query_response(state.get("query_response"))
    entries = [_decode_model(entry) for entry in state.get("entries", [])]
    page = [_decode_model(entry) for entry in state.get("page", [])]
    counts_formatter = CountsFormatter()
    source = CountsSource(
        entries=entries,
        inat_client=inat_client,
        query_response=query_response,
        counts_formatter=counts_formatter,
        per_page=state.get("per_page", 15),
    )
    counts_formatter.source = source
    return counts_formatter, page


def _encode_taxon_formatter(formatter: TaxonFormatter) -> dict:
    state = {
        "formatter_type": type(formatter).__name__,
        "taxon": _encode_model(formatter.taxon),
        "lang": formatter.lang,
        "with_url": formatter.with_url,
        "matched_term": formatter.matched_term,
        "max_len": formatter.max_len,
        "image_number": formatter.image_number,
        "image_description": formatter.image_description,
        "counts": _encode_counts_formatter(formatter),
    }
    if isinstance(formatter, QualifiedTaxonFormatter):
        state["query_response"] = encode_query_response(formatter.query_response)
        observations = getattr(formatter, "observations", None)
        state["has_observations"] = observations is not None
        # The original page render already ran the count query; Paginator
        # caches total_results. Preserve it so a restored menu does not need
        # an API call just to re-render the same count.
        state["observations_count"] = (
            getattr(observations, "total_results", None)
            if observations is not None
            else None
        )
    return state


class _CachedCountPaginator:
    """Restored stand-in for a Paginator whose count was already fetched."""

    def __init__(self, count: int):
        self.total_results = count

    def count(self) -> int:
        return self.total_results


def _decode_taxon_formatter(state: dict, inat_client) -> TaxonFormatter:
    if not isinstance(state, dict):
        raise MenuStateError("Malformed taxon formatter state")
    formatter_type = state.get("formatter_type")
    counts_formatter, counts_page = _decode_counts_formatter(
        state.get("counts"), inat_client
    )
    common = {
        "taxon": _decode_model(state.get("taxon")),
        "lang": state.get("lang"),
        "with_url": state.get("with_url", True),
        "matched_term": state.get("matched_term"),
        "max_len": state.get("max_len", 0),
        "counts_formatter": counts_formatter,
        "counts_page": counts_page,
        "image_number": state.get("image_number"),
        "image_description": state.get("image_description"),
    }
    if formatter_type == "QualifiedTaxonFormatter":
        query_response = decode_query_response(state.get("query_response"))
        observations = None
        if state.get("has_observations", True):
            cached_count = state.get("observations_count")
            if cached_count is not None:
                observations = _CachedCountPaginator(cached_count)
            else:
                try:
                    observations = inat_client.observations.search(
                        per_page=0, **query_response.obs_args()
                    )
                except Exception as exc:  # noqa: BLE001 - surface as state error
                    raise MenuStateError(
                        "Cannot rebuild observation paginator for menu state"
                    ) from exc
        return QualifiedTaxonFormatter(query_response, observations, **common)
    if formatter_type == "TaxonFormatter":
        return TaxonFormatter(**common)
    raise MenuStateError(f"Unknown taxon formatter type: {formatter_type!r}")


def _encode_count_formatter(formatter: CountFormatter) -> dict:
    return {
        "query_response": encode_query_response(formatter.query_response),
        "counts": _encode_counts_formatter(formatter),
    }


def _decode_count_formatter(state: dict, inat_client) -> CountFormatter:
    if not isinstance(state, dict):
        raise MenuStateError("Malformed count formatter state")
    query_response = decode_query_response(state.get("query_response"))
    counts_formatter, counts_page = _decode_counts_formatter(
        state.get("counts"), inat_client
    )
    return CountFormatter(
        query_response,
        counts_formatter=counts_formatter,
        counts_page=counts_page,
    )


def encode_taxon_source(source: TaxonSource) -> dict:
    """Serialize a TaxonSource for restoration after a restart."""
    return {
        "version": STATE_VERSION,
        "source_type": "TaxonSource",
        "with_ancestors": bool(source.with_ancestors),
        "formatter": _encode_taxon_formatter(source.formatter),
    }


def decode_taxon_source(state: dict, inat_client) -> TaxonSource:
    """Rebuild a TaxonSource from a persisted state."""
    if (
        not isinstance(state, dict)
        or state.get("version") != STATE_VERSION
        or state.get("source_type") != "TaxonSource"
    ):
        raise MenuStateError("Unsupported TaxonSource menu state")
    formatter = _decode_taxon_formatter(state.get("formatter"), inat_client)
    try:
        return TaxonSource(formatter, with_ancestors=state.get("with_ancestors", True))
    except Exception as exc:  # noqa: BLE001 - surface as state error
        raise MenuStateError("Cannot rebuild TaxonSource from menu state") from exc


def encode_count_source(source: CountSource) -> dict:
    """Serialize a CountSource for restoration after a restart."""
    return {
        "version": STATE_VERSION,
        "source_type": "CountSource",
        "count": _encode_model(source.count),
        "formatter": _encode_count_formatter(source.formatter),
    }


def decode_count_source(state: dict, inat_client) -> CountSource:
    """Rebuild a CountSource from a persisted state."""
    if (
        not isinstance(state, dict)
        or state.get("version") != STATE_VERSION
        or state.get("source_type") != "CountSource"
    ):
        raise MenuStateError("Unsupported CountSource menu state")
    formatter = _decode_count_formatter(state.get("formatter"), inat_client)
    count = _decode_model(state.get("count"))
    source = CountSource(count=count, formatter=formatter)
    formatter.source = source
    return source
