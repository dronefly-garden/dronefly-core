from __future__ import annotations

import asyncio
from inspect import signature
import re
from requests.exceptions import HTTPError
from typing import Any, Optional, Union

import attrs
from rich.markdown import Markdown

from ..parsers import NaturalParser
from .constants import (
    Format,
    RICH_BQ_END_PAT,
    RICH_BQ_NEWLINE_PAT,
    RICH_NO_BQ_NEWLINE_PAT,
)
from .exceptions import ArgumentError

from ..clients.inat import iNatClient
from ..models.stats import UserProfile
from ..models import BaseFormatter, load_workspace, ListFormatter, Workspace
from ..models.workspace_db import ScopeKey, UserProfileRecord
from ..query import build_user_profile, match_user, parse_user_reference


class Command:
    def execute():
        pass


class CommandResponse:
    def format_message():
        pass

    def start_menu():
        pass


class Commands:
    """A Dronefly command processor."""

    def __init__(
        self,
        loop: asyncio.BaseEventLoop,
        format: Format = Format.discord_markdown,
        workspace: Optional[Workspace] = None,
    ):
        self.loop = loop
        # TODO: platform: dronefly.Platform
        # - e.g. discord, commandline, web
        self.format = format
        self.inat_client = iNatClient(loop=loop)
        self.parser = NaturalParser()
        self.workspace = workspace if workspace is not None else load_workspace()

    def _parse(self, query_str):
        return self.parser.parse(query_str)

    async def _get_formatted_page(
        self,
        formatter: Union[ListFormatter, BaseFormatter],
        page_number: int = 0,
        selected: int = 0,
        header: str = None,
        footer: str = None,
    ):
        source = getattr(formatter, "source", None)
        if getattr(formatter, "format_page", None):
            if source:
                page = await source.get_page(page_number)
                sig = signature(formatter.format_page)
                if len(sig.parameters) == 3:
                    markdown_text = formatter.format_page(page, page_number, selected)
                    last_page = formatter.last_page()
                else:
                    markdown_text = formatter.format_page(page)
                    last_page = 0
            else:
                markdown_text = formatter.format_page(page_number, selected)
                last_page = formatter.last_page()
            if last_page > 0:
                markdown_text = "\n\n".join(
                    [markdown_text, f"Page {page_number + 1}/{last_page + 1}"]
                )
        else:
            markdown_text = formatter.format()
        if header or footer:
            markdown_text = "\n\n".join(
                [item for item in (header, markdown_text, footer) if item is not None]
            )
        return markdown_text

    def _format_markdown(self, markdown_text: str):
        """Format Rich vs. Discord markdown."""
        if self.format == Format.rich:
            # Richify the markdown:
            # - In Discord markdown, all newlines are rendered as line breaks
            # - In Rich:
            #   - Before every newline, emit " \" to force a line break, except
            #     for these exceptions to handle blockquotes:
            #     - Don't do this for a line preceding a blockquote
            #     - Also don't do this on the last line of a blockquote
            #     - Ensure the last line of each blockquote has two newlines to
            #       end it

            # Replace all but last newline of blockquote with line break sequence:
            rich_markdown = re.sub(RICH_BQ_NEWLINE_PAT, r"\1 \\\n", markdown_text)
            # Add extra newline at end of blockquote so following text won't be
            # tacked on:
            rich_markdown = re.sub(RICH_BQ_END_PAT, r"\1\n\n", rich_markdown)
            # Finally, on any line that isn't part of a blockquote, isn't empty,
            # and isn't at the end of the string, emit a line break:
            rich_markdown = re.sub(RICH_NO_BQ_NEWLINE_PAT, r"\1 \\\n", rich_markdown)
            response = Markdown(rich_markdown)
        else:
            # Return the literal markdown for Discord to render
            response = markdown_text
        return response

    def _simple_format_markdown(self, markdown_text: str):
        """Simplified formatter for Rich vs. Discord markdown.

        Discord vs. Rich linebreak rendering is harder than we thought, e.g.
        `_format_markdown()` doesn't give correct results with point-form
        or numbered lists. If special handling of newlines isn't needed, then
        use this helper instead.
        """
        if self.format == Format.rich:
            # Richify the markdown
            response = Markdown(markdown_text)
        else:
            # Return the literal markdown for Discord to render
            response = markdown_text
        return response

    async def run_user(
        self,
        ctx: Any,
        user_str: str,
        *,
        default_user_ref: Optional[str] = None,
    ) -> UserShowResult:
        """Resolve and build a user profile without port-specific formatting."""
        with self.inat_client.set_ctx(ctx) as client:
            reference = parse_user_reference(
                user_str,
                default_user_ref=default_user_ref,
            )
            matched_user = await match_user(client, reference.match_value)
            if not matched_user:
                return UserShowResult(matched_user=None, profile=None)

            profile = await build_user_profile(
                client,
                matched_user,
                self.workspace,
                user_ref=reference.local_ref,
            )
            return UserShowResult(
                matched_user=matched_user,
                profile=profile,
                local_ref=reference.local_ref,
            )

    async def run_user_add(
        self,
        ctx: Any,
        user_scope: ScopeKey,
        inat_user_ref: int | str,
        *,
        allow_redefine: bool = True,
    ) -> UserAddResult:
        """Validate an iNat user via the API and persist the link to SQLite."""
        existing = await self.workspace.get_user_profile(user_scope)
        previous_id = existing.inat_user_id if existing else None

        with self.inat_client.set_ctx(ctx) as client:
            try:
                inat_user = await anext(
                    aiter(client.users.from_ids(inat_user_ref)), None
                )
            except HTTPError as err:
                if err.response is None or err.response.status_code != 404:
                    raise err from None
                inat_user = None

            if inat_user is None:
                raise LookupError("User not found.")

            if previous_id is not None:
                if previous_id == inat_user.id:
                    raise ArgumentError("User already added.")
                if not allow_redefine:
                    raise ArgumentError(
                        f"User scope already linked to iNaturalist user {previous_id}."
                    )

            previous_user = None
            if previous_id is not None and previous_id != inat_user.id:
                try:
                    previous_user = await anext(
                        aiter(client.users.from_ids(previous_id)),
                        None,
                    )
                except HTTPError as err:
                    if err.response is None or err.response.status_code != 404:
                        raise err from None

        record = await self.workspace.upsert_user_profile(
            user_scope,
            inat_user_id=inat_user.id,
        )
        return UserAddResult(
            user_scope=user_scope,
            inat_user=inat_user,
            profile=record,
            previous_inat_user_id=previous_id,
            previous_inat_user=previous_user,
        )

    async def run_user_set(
        self,
        user_scope: ScopeKey,
        *,
        inat_place_id: Optional[int] = None,
        lang: Optional[str] = None,
        known_all: Optional[bool] = None,
    ) -> UserSetResult:
        """Update stored user preferences in SQLite."""
        existing = await self.workspace.get_user_profile(user_scope)
        if existing is None:
            raise LookupError("User profile is not registered yet.")

        record = await self.workspace.upsert_user_profile(
            user_scope,
            inat_place_id=inat_place_id,
            lang=lang,
            known_all=known_all,
        )
        return UserSetResult(user_scope=user_scope, profile=record)

    async def run_user_remove(
        self,
        user_scope: ScopeKey,
    ) -> UserRemoveResult:
        """Remove a stored user profile from SQLite."""
        existing = await self.workspace.get_user_profile(user_scope)
        if existing is None:
            return UserRemoveResult(
                user_scope=user_scope,
                removed=False,
                previous_profile=None,
            )

        removed = await self.workspace.delete_user_profile(user_scope)
        return UserRemoveResult(
            user_scope=user_scope,
            removed=removed,
            previous_profile=existing,
        )


@attrs.define(frozen=True)
class UserShowResult:
    """Port-neutral result for showing a resolved user profile."""

    matched_user: Optional[Any]
    profile: Optional[UserProfile]
    local_ref: Optional[str] = None


@attrs.define(frozen=True)
class UserAddResult:
    """Port-neutral result of linking/updating a user scope to an iNat account."""

    user_scope: ScopeKey
    inat_user: Any
    profile: UserProfileRecord
    previous_inat_user_id: Optional[int] = None
    previous_inat_user: Optional[Any] = None


@attrs.define(frozen=True)
class UserSetResult:
    """Port-neutral result of updating user profile preferences."""

    user_scope: ScopeKey
    profile: UserProfileRecord


@attrs.define(frozen=True)
class UserRemoveResult:
    """Port-neutral result of unlinking/removing a user profile."""

    user_scope: ScopeKey
    removed: bool
    previous_profile: Optional[UserProfileRecord] = None
