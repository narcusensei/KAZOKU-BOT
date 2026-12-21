# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Logs des événements programmés."""

import asyncio

import discord
from discord.ext import commands

from cogs.logs.helpers import (
    EVENT_EMOJIS, truncate_content, get_event_location_str,
)
from settings import (
    TEXTS, GUILD_ID, EVENT_COLORS, AUDIT_LOG_DELAY_DEFAULT,
)


class EventsMixin:
    """Mixin du cog Logs — voir cogs/logs/__init__.py pour le découpage."""

    def _build_event_embed(self, color, description, event=None, user=None, log_type="event_edited", title=None):
        """Construit un embed standard pour les logs d'événements."""
        embed = discord.Embed(color=color)
        embed.set_author(
            name=user.display_name if user else TEXTS["unknown"],
            icon_url=user.display_avatar.url if user else None
        )
        if title:
            embed.title = title
        embed.description = description
        if event and event.cover_image:
            embed.set_thumbnail(url=event.cover_image.url)
        if user:
            embed.set_footer(text=self._footer(log_type, user.id))
        elif event:
            embed.set_footer(text=self._footer_custom(log_type, "Event ID", event.id))
        return embed

    @commands.Cog.listener()
    async def on_scheduled_event_create(self, event):
        """Se déclenche quand un événement est créé."""
        if not event.guild or event.guild.id != GUILD_ID:
            return

        channel = self._get_log_channel("action")
        if not channel:
            return

        await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
        moderator = await self._get_moderator_from_audit_log(event.guild, event.id, [discord.AuditLogAction.scheduled_event_create], limit=50)
        user = moderator or event.creator

        embed = self._build_event_embed(
            EVENT_COLORS["created"],
            f"L'évènement [{event.name}]({event.url}) a été créé par {user.mention if user else TEXTS['unknown']}",
            event=event, user=user, log_type="event_created",
            title=f'{EVENT_EMOJIS["created"]} **{TEXTS["event_created_title"]}**'
        )

        description = event.description or TEXTS["event_no_description"]
        embed.add_field(name=TEXTS["event_description_field"], value=truncate_content(description), inline=False)
        embed.add_field(name=TEXTS["event_location_field"], value=get_event_location_str(event), inline=False)
        start_ts = int(event.start_time.timestamp())
        embed.add_field(name=TEXTS["event_start_field"], value=f"<t:{start_ts}:F> | **<t:{start_ts}:R>**", inline=False)

        await channel.send(embed=embed)

    @commands.Cog.listener()
    async def on_scheduled_event_delete(self, event):
        """Se déclenche quand un événement est supprimé."""
        if not event.guild or event.guild.id != GUILD_ID:
            return

        channel = self._get_log_channel("action")
        if not channel:
            return

        await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
        moderator = await self._get_moderator_from_audit_log(event.guild, event.id, [discord.AuditLogAction.scheduled_event_delete], limit=50)

        embed = self._build_event_embed(
            EVENT_COLORS["deleted"],
            f"L'évènement `{event.name}` a été supprimé par {moderator.mention if moderator else TEXTS['unknown']}",
            user=moderator, log_type="event_deleted",
            title=f'{EVENT_EMOJIS["deleted"]} **{TEXTS["event_deleted_title"]}**'
        )

        await channel.send(embed=embed)

    @commands.Cog.listener()
    async def on_scheduled_event_update(self, before, after):
        """Se déclenche quand un événement est modifié."""
        if not after.guild or after.guild.id != GUILD_ID:
            return

        channel = self._get_log_channel("action")
        if not channel:
            return

        has_name = before.name != after.name
        has_desc = (before.description or "") != (after.description or "")
        has_start = before.start_time != after.start_time
        has_end = before.end_time != after.end_time
        has_loc = get_event_location_str(before) != get_event_location_str(after)
        has_type = before.entity_type != after.entity_type
        has_cover = before._cover_image != after._cover_image
        has_status_start = before.status != after.status and after.status == discord.EventStatus.active
        has_status_stop = before.status != after.status and after.status in (discord.EventStatus.completed, discord.EventStatus.canceled)

        if not (has_name or has_desc or has_start or has_end or has_loc or has_type or has_cover or has_status_start or has_status_stop):
            return

        await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
        moderator = await self._get_moderator_from_audit_log(after.guild, after.id, [discord.AuditLogAction.scheduled_event_update], limit=50)
        mod_mention = moderator.mention if moderator else TEXTS["unknown"]

        if has_status_start:
            await channel.send(embed=self._build_event_embed(
                EVENT_COLORS["created"],
                f'{EVENT_EMOJIS["created"]} L\'évènement **[{after.name}]({after.url})** a été lancé par {mod_mention}',
                event=after, user=moderator, log_type="event_started"
            ))

        if has_status_stop:
            await channel.send(embed=self._build_event_embed(
                EVENT_COLORS["deleted"],
                f'{EVENT_EMOJIS["deleted"]} L\'évènement **[{after.name}]({after.url})** a été arrêté par {mod_mention}',
                event=after, user=moderator, log_type="event_stopped"
            ))

        if has_cover:
            action = TEXTS["event_cover_removed"] if after._cover_image is None else TEXTS["event_cover_added"]
            await channel.send(embed=self._build_event_embed(
                EVENT_COLORS["edited"],
                f'{EVENT_EMOJIS["edited"]} L\'image de l\'évènement **[{after.name}]({after.url})** a été {action} par {mod_mention}',
                event=after, user=moderator,
                log_type="event_cover_removed" if after._cover_image is None else "event_cover_added"
            ))

        has_content = has_name or has_desc or has_start or has_end or has_loc or has_type
        if not has_content:
            return

        desc = f"L'évènement [{after.name}]({after.url}) a été modifié par {mod_mention}"

        embed = self._build_event_embed(
            EVENT_COLORS["edited"], desc, event=after, user=moderator,
            title=f'{EVENT_EMOJIS["edited"]} **{TEXTS["event_edited_title"]}**'
        )

        if has_name:
            embed.add_field(name=TEXTS["event_new_name_field"], value=f"`{after.name}`", inline=False)
        if has_desc:
            description = after.description or TEXTS["event_no_description"]
            embed.add_field(name=TEXTS["event_new_description_field"], value=truncate_content(description), inline=False)
        if has_loc:
            embed.add_field(name=TEXTS["event_new_location_field"], value=get_event_location_str(after), inline=False)
        if has_start:
            start_ts = int(after.start_time.timestamp())
            embed.add_field(name=TEXTS["event_new_start_field"], value=f"<t:{start_ts}:F> | **<t:{start_ts}:R>**", inline=False)

        await channel.send(embed=embed)
