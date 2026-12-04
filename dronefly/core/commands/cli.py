from requests import HTTPError

from rich.console import Console
from typing import Optional

from ..constants import (
    CONFIG_PATH,
    RANK_EQUIVALENTS,
    RANKS_FOR_LEVEL,
    RANK_KEYWORDS,
    RANK_LEVELS,
)
from ..parsers.constants import VALID_OBS_SORT_BY
from ..query import (
    build_user_profile,
    get_place_count,
    get_user_count,
    get_user_count_total,
    match_place,
    match_user,
    prepare_query,
    prepare_query_for_search_obs,
    QueryResponse,
    QueryValueError,
)
from ..query.formatters import get_query_taxon_formatter
from ..formatters.generic import (
    format_obs_spp_count,
    ObservationFormatter,
    ObservationSearchFormatter,
    TaxonListFormatter,
    CountsFormatter,
    UserFormatter,
    p,
)
from ..menus.counts import CountsSource
from ..menus.taxon_list import TaxonListSource
from ..menus.observation_search import ObservationSearchSource
from ..models import Context, UserCount

from .base import Commands
from .constants import Format
from .exceptions import ArgumentError, CommandError


def _check_obs_query_fields(query_response):
    sort_by = query_response.sort_by
    if sort_by is not None and sort_by not in VALID_OBS_SORT_BY:
        raise ArgumentError(
            f"Invalid `sort by`. Must be one of: `{', '.join(VALID_OBS_SORT_BY.keys())}`"
        )


def _normalize_user_ref(raw_ref: Optional[object]) -> Optional[str]:
    if raw_ref is None:
        return None
    val = str(raw_ref).strip()
    if not val:
        return None
    return val if val.startswith("#") else f"#{val}"


class CLICommands(Commands):
    def __init__(self, console: Console = Console(), **kwargs):
        super().__init__(**kwargs)
        self.console = console

    async def life(self, ctx: Context, *args):
        """List lifelist of taxa"""
        _args = " ".join(args) or "by me"
        query = self._parse(_args)
        per_rank = query.per or "main"
        if per_rank not in [*RANK_KEYWORDS, "leaf", "child", "main", "any"]:
            raise ArgumentError("Specify `per <rank-or-keyword>`")
        sort_by = query.sort_by or None
        if sort_by not in [None, "obs", "name"]:
            raise ArgumentError("Specify `sort by obs` or `sort by name` (default)")
        order = query.order or None
        if order not in [None, "asc", "desc"]:
            raise ArgumentError("Specify `order asc` or `order desc`")

        with self.inat_client.set_ctx(ctx) as client:
            try:
                query_response = await prepare_query(client, query)
            except QueryValueError as err:
                raise (ArgumentError(err))
            obs_args = query_response.obs_args()
            life_list = await client.observations.life_list(**obs_args)

        if not life_list:
            raise LookupError(f"No life list {query_response.obs_query_description()}")

        per_page = ctx.per_page
        with_index = self.format in (Format.markdown, Format.rich)
        taxon_list = life_list.data
        formatter = TaxonListFormatter(
            with_indent=True,
            with_index=with_index,
        )
        source = TaxonListSource(
            entries=taxon_list,
            query_response=query_response,
            formatter=formatter,
            per_page=per_page,
            per_rank=per_rank,
            sort_by=sort_by,
            order=order,
        )
        formatter.source = source
        ctx.page_formatter = formatter
        ctx.page_number = 0
        ctx.selected = 0
        title = formatter.format_title() if source.meta.taxon_count > 0 else None
        formatted_page = await self._get_formatted_page(
            ctx.page_formatter, ctx.page_number, ctx.selected, header=title
        )
        return self._format_markdown(formatted_page)

    async def taxon_list(self, ctx: Context, *args):
        """List child taxa"""
        query = self._parse(" ".join(args))
        per_rank = query.per or "child"
        if per_rank not in [*RANK_KEYWORDS, "child"]:
            raise ArgumentError("Specify `per <rank>` or `per child` (default)")
        _per_rank = per_rank
        rank_level = None
        sort_by = query.sort_by or None
        if sort_by not in [None, "obs", "name"]:
            raise ArgumentError("Specify `sort by obs` or `sort by name` (default)")
        order = query.order or None
        if order not in [None, "asc", "desc"]:
            raise ArgumentError("Specify `order asc` or `order desc`")

        taxon = None
        taxon_list = []
        short_description = ""
        msg = None
        with self.inat_client.set_ctx(ctx) as client:
            try:
                query_response = await prepare_query(client, query)
            except QueryValueError as err:
                raise (ArgumentError(err))
            taxon = query_response.taxon
            if not taxon:
                raise LookupError(f"No taxon {query_response.obs_query_description()}")

            taxon = await client.taxa.populate(taxon)
            _taxon_list = [
                taxon,
                *[_taxon for _taxon in taxon.children if _taxon.is_active],
            ]
            if per_rank == "child":
                short_description = "Children"
                taxon_list = _taxon_list
            else:
                _per_rank = RANK_EQUIVALENTS.get(per_rank) or per_rank
                rank_level = RANK_LEVELS[_per_rank]
                if rank_level >= taxon.rank_level:
                    raise ArgumentError(
                        "\N{WARNING SIGN}  "
                        f"**The rank `{per_rank}` is not lower than "
                        f"the taxon rank: `{taxon.rank}`.**"
                    )
                short_description = p.plural(_per_rank).capitalize()
                _children = [
                    child for child in _taxon_list if child.rank_level == rank_level
                ]
                _without_rank_ids = [
                    child.id for child in _taxon_list if child not in _children
                ]
                if len(_without_rank_ids) > 0:
                    # One chance at retrieving the remaining children, i.e. if the
                    # remainder (direct children - those at the specified rank level)
                    # don't constitute a single page of results, then show children
                    # instead.
                    descendants_paginator = client.taxa.search(
                        taxon_id=_without_rank_ids,
                        rank_level=rank_level,
                        is_active=True,
                        per_page=500,
                    )
                    descendants_aiter = aiter(descendants_paginator)
                    # The choice of 2500 as our limit is arbitrary:
                    # - will take 5 more API calls to satisfy
                    # - encompasses the largest genera (e.g. Astragalus)
                    # - meant to limit unreasonable sized queries so they don't make
                    #   excessive API demands
                    # - TODO: switch to using a local DB built from full taxonomy dump
                    #   so we can lift this restriction
                    first_descendant = await anext(descendants_aiter, None)
                    if descendants_paginator.count() > 2500:
                        short_description = "Children"
                        msg = (
                            f"\N{WARNING SIGN}  **Too many {p.plural(_per_rank)}. "
                            "Listing children instead:**"
                        )
                        _per_rank = "child"
                        taxon_list = _taxon_list
                    else:
                        # Now we can get the remaining descendants:
                        taxon_list = [*_children, first_descendant]
                        async for taxon in descendants_aiter:
                            taxon_list.append(taxon)
                else:
                    taxon_list = _children
                # List all ranks at the same level, not just the specified rank
                if _per_rank != "child":
                    _per_rank = RANKS_FOR_LEVEL[rank_level]

        per_page = ctx.per_page
        with_index = self.format in (Format.markdown, Format.rich)
        formatter = TaxonListFormatter(
            with_indent=True,
            with_index=with_index,
            short_description=short_description,
        )
        source = TaxonListSource(
            entries=taxon_list,
            query_response=query_response,
            formatter=formatter,
            per_page=per_page,
            per_rank=_per_rank,
            sort_by=sort_by,
            order=order,
        )
        formatter.source = source
        title = formatter.format_title() if source.meta.taxon_count > 0 else None
        ctx.page_formatter = formatter
        ctx.page_number = 0
        ctx.selected = 0
        title_lines = [msg] if msg else []
        if title:
            title_lines.append(title)
        title = "\n".join(title_lines)
        formatted_page = await self._get_formatted_page(
            ctx.page_formatter, ctx.page_number, ctx.selected, header=title
        )
        return self._format_markdown(formatted_page)

    async def next(self, ctx: Context):
        """Go to next page"""
        if not ctx.page_formatter:
            raise CommandError("Type a command that has pages first")
        ctx.page_number += 1
        if ctx.page_number > ctx.page_formatter.last_page():
            ctx.page_number = 0
        ctx.selected = 0
        formatted_page = await self._get_formatted_page(
            ctx.page_formatter, ctx.page_number, ctx.selected
        )
        return self._format_markdown(formatted_page)

    async def page(self, ctx: Context, page_number: int = 1):
        """Go to specified page"""
        if not ctx.page_formatter:
            raise CommandError("Type a command that has pages first")
        last_page = ctx.page_formatter.last_page() + 1
        if page_number > last_page or page_number < 1:
            msg = "Specify page 1"
            if last_page > 1:
                msg += f" through {last_page}"
            raise ArgumentError(msg)
        ctx.page_number = page_number - 1
        ctx.selected = 0
        formatted_page = await self._get_formatted_page(
            ctx.page_formatter, ctx.page_number, ctx.selected
        )
        return self._format_markdown(formatted_page)

    async def sel(self, ctx: Context, sel: int = 1):
        """Select entry on current page"""
        if not ctx.page_formatter:
            raise CommandError("Type a command that has pages first")
        _page = await ctx.page_formatter.source.get_page(ctx.page_number)
        page_len = len(_page)
        if sel > page_len or sel < 1:
            msg = "Specify entry 1"
            if page_len > 1:
                msg += f" through {page_len}"
            raise ArgumentError(msg)
        ctx.selected = sel - 1
        formatted_page = await self._get_formatted_page(
            ctx.page_formatter, ctx.page_number, ctx.selected
        )
        return self._format_markdown(formatted_page)

    async def prev(self, ctx: Context):
        """Go to previous page"""
        if not ctx.page_formatter:
            raise CommandError("Type a command that has pages first")
        ctx.page_number -= 1
        if ctx.page_number < 0:
            ctx.page_number = ctx.page_formatter.last_page()
        ctx.selected = 0
        formatted_page = await self._get_formatted_page(
            ctx.page_formatter, ctx.page_number, ctx.selected
        )
        return self._format_markdown(formatted_page)

    async def _get_taxon_query(self, client, *args):
        """Prepare a query with taxon required."""
        query_response = None
        query = self._parse(" ".join(args))
        if not query.main or not query.main.terms:
            raise ArgumentError("Not a taxon")
        try:
            query_response = await prepare_query(client, query)
        except QueryValueError as err:
            raise (ArgumentError(err))
        if not query_response.taxon:
            raise LookupError("Nothing found")
        query_response.taxon = await client.taxa.populate(query_response.taxon)
        return query_response

    async def _get_selected_taxon(self, client):
        """Get the currently selected taxon."""
        ctx = client.ctx
        formatter = ctx.page_formatter
        if formatter and getattr(formatter, "source", None):
            page = await formatter.source.get_page(ctx.page_number)
            taxon = await client.taxa.populate(page[ctx.selected])
        else:
            raise CommandError("Select a taxon first")
        return taxon

    def _get_counts_formatter(self, client, query_response, count):
        counts_formatter = CountsFormatter()
        ctx = client.ctx
        counts_source = CountsSource(
            entries=[count],
            query_response=query_response,
            counts_formatter=counts_formatter,
            per_page=ctx.per_page,
        )
        counts_formatter.source = counts_source
        return counts_formatter

    async def _get_query_response_from_args(self, client, *args):
        taxon = None
        if len(args) == 0 or args[0] == "sel":
            taxon = await self._get_selected_taxon(client)
            query_response = QueryResponse(taxon=taxon)
        else:
            query_response = await self._get_taxon_query(client, *args)
        return query_response

    async def taxon(self, ctx: Context, *args):
        """Show taxon"""
        with self.inat_client.set_ctx(ctx) as client:
            query_response = await self._get_query_response_from_args(client, *args)
            taxon_formatter = await get_query_taxon_formatter(
                client,
                query_response,
                lang=ctx.get_inat_user_default("inat_lang"),
                with_url=True,
            )
        response = await self._get_formatted_page(taxon_formatter)
        return self._format_markdown(response)

    async def add(self, ctx: Context, *args):
        """Add user or place to page"""
        if not (ctx.counts_formatter and ctx.counts_formatter.writable):
            return "Type a command that has writable pages first"
        user_or_place_str = " ".join(args)
        with self.inat_client.set_ctx(ctx) as client:
            add_user = isinstance(ctx.counts_formatter.source.entries[0], UserCount)
            if add_user:
                user_or_place = await match_user(client, user_or_place_str)
            else:
                user_or_place = await match_place(client, user_or_place_str)
            # TODO: update_source with added user or place and (if user) new
            # total and output updated page (advancing to next page if needed)
            formatter = ctx.counts_formatter
            source = formatter.source
            query_response = source.query_response
            if add_user:
                count = await get_user_count(client, query_response, user_or_place)
            else:
                count = await get_place_count(client, query_response, user_or_place)
            source.entries.append(count)
            formatted_counts_page = await self._get_formatted_page(formatter)
            if add_user and len(source.entries) > 1:
                total_user_count = await get_user_count_total(
                    client, query_response, source.entries
                )
                formatted_total = format_obs_spp_count(total_user_count, query_response)
                formatted_counts_page += f"\n{formatted_total}"
            return self._format_markdown(formatted_counts_page)

    async def obs(self, ctx: Context, *args):
        """Show observation"""
        query = self._parse(" ".join(args))

        with self.inat_client.set_ctx(ctx) as client:
            try:
                query_response = await prepare_query(client, query)
            except QueryValueError as err:
                raise (ArgumentError(err))
            _check_obs_query_fields(query_response)
            if query_response.taxon:
                query_response.taxon = await client.taxa.populate(query_response.taxon)
            obs_args = query_response.obs_args()
            obs_args["reverse"] = True
            obs_args["limit"] = 1
            obs = await anext(aiter(client.observations.search(**obs_args)), None)
            if not obs:
                raise LookupError(
                    f"No observation found {query_response.obs_query_description()}"
                )

            taxon_summary = await client.observations.taxon_summary(obs.id)
            if obs.community_taxon_id and obs.community_taxon_id != obs.taxon.id:
                community_taxon = await anext(
                    aiter(client.taxa.from_ids(obs.community_taxon_id)), None
                )
                community_taxon_summary = await client.observations.taxon_summary(
                    obs.id, community=1
                )
            else:
                community_taxon = query_response.taxon
                community_taxon_summary = taxon_summary

        formatter = ObservationFormatter(
            obs,
            taxon_summary=taxon_summary,
            community_taxon=community_taxon,
            community_taxon_summary=community_taxon_summary,
            with_link=True,
        )
        response = await self._get_formatted_page(formatter)

        return self._format_markdown(response)

    async def obs_search(self, ctx: Context, *args):
        """Search for observations"""
        _args = " ".join(args) or "by me"
        query = self._parse(_args)

        with self.inat_client.set_ctx(ctx) as client:
            try:
                query_response = await prepare_query_for_search_obs(client, query)
            except QueryValueError as err:
                raise (ArgumentError(err))
            obs_args = query_response.obs_args()
            observations = client.observations.search(**obs_args)
        if not observations.count():
            raise LookupError(
                f"No observations {query_response.obs_query_description()}"
            )

        per_page = ctx.per_page
        with_index = self.format in (Format.markdown, Format.rich)
        formatter = ObservationSearchFormatter(
            with_index=with_index,
            with_links=True,
            with_summaries=True,
        )
        source = ObservationSearchSource(
            iterator=observations,
            query_response=query_response,
            formatter=formatter,
            per_page=per_page,
        )
        formatter.source = source
        ctx.page_formatter = formatter
        ctx.page_number = 0
        ctx.selected = 0
        title = formatter.format_title()
        formatted_page = await self._get_formatted_page(
            ctx.page_formatter, ctx.page_number, ctx.selected, header=title
        )
        return self._format_markdown(formatted_page)

    async def user(self, ctx: Context, user_str: str):
        """Show user"""
        with self.inat_client.set_ctx(ctx) as client:
            try:
                cleaned = user_str.strip()
                if not cleaned or cleaned.lower() == "me":
                    user_ref = _normalize_user_ref(ctx.workspace.default_user)
                elif cleaned.startswith("#"):
                    user_ref = _normalize_user_ref(cleaned)
                else:
                    user_ref = None

                matched_user = await match_user(client, cleaned)
                if not matched_user:
                    return "Any user."
                profile = await build_user_profile(
                    client,
                    matched_user,
                    ctx.workspace,
                    user_ref=user_ref,
                )
                formatter = UserFormatter(profile, with_link=True)
            except (ArgumentError, LookupError) as err:
                return str(err)
            return await self._format_user_profile(formatter)

    async def user_add(self, ctx: Context, user_abbrev: str, user_id: str):
        """Add user to user table"""
        if user_abbrev != "me":
            raise ArgumentError(
                "Only `user add me <user-id>` is supported at this time."
            )
        user_config = await self.workspace.user(ctx.author.id)
        configured_user_id = None
        if user_config:
            configured_user_id = user_config.get("inat_user_id")

        with self.inat_client.set_ctx(ctx) as client:
            user = None
            try:
                user = await anext(aiter(client.users.from_ids(user_id)), None)
            except HTTPError as err:
                if err.response.status_code == 404:
                    pass
            if not user:
                raise LookupError("User not found.")

            response = ""
            redefining = False
            if configured_user_id:
                if configured_user_id == user.id:
                    raise ArgumentError("User already added.")
                configured_user = None
                try:
                    configured_user = await anext(
                        aiter(client.users.from_ids(configured_user_id)), None
                    )
                except HTTPError as err:
                    if err.response.status_code == 404:
                        pass
                if configured_user:
                    configured_user_str = UserFormatter(configured_user).format()
                else:
                    configured_user_str = f"User id not found: {configured_user_id}"
                    raise LookupError(configured_user_str)
                redefining = True
                response += (
                    f"- Already defined as another user: {configured_user_str}\n"
                )
                response += "- To change to the specified user:\n"

            response += f"1. Confirm this is you: {UserFormatter(user).format()}\n"
            add_or_mod = "modify" if redefining else "add"
            response += f"2. Edit `{CONFIG_PATH}` and {add_or_mod}:\n"
            response += (
                f"```toml\n[users.{ctx.author.id}]\ninat_user_id = {user.id}\n```\n"
            )
            response += "3. Restart dronefly-cli."

            return self._simple_format_markdown(response)

    async def _format_user_profile(
        self,
        formatter: UserFormatter,
    ):
        if self.format == Format.rich and hasattr(formatter, "format_rich"):
            return formatter.format_rich(console=self.console)

        markdown_text = await self._get_formatted_page(formatter)
        return self._simple_format_markdown(markdown_text)
