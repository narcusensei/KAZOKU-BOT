# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Logs de fils (threads) : création, suppression, modifications, verrouillage."""

import asyncio
from datetime import datetime, timezone

import discord
from discord.ext import commands

from cogs.logs.helpers import (
    create_fake_user, format_slowmode, format_archive,
)
from settings import (
    CUSTOM_EMOJIS, TEXTS, GUILD_ID, THREAD_COLORS, AUDIT_LOG_DELAY_DEFAULT,
)


class ThreadsMixin:
    """Mixin du cog Logs — voir cogs/logs/__init__.py pour le découpage."""

    @commands.Cog.listener()
    async def on_thread_create(self, thread):
        """Se déclenche lors de la création d'un fil."""
        if not thread.guild or thread.guild.id != GUILD_ID:
            return

        channel = self._get_log_channel("message")
        if not channel:
            return

        # Vrai nouveau fil
        creator = thread.guild.get_member(thread.owner_id)
        if not creator:
            try:
                creator = await thread.guild.fetch_member(thread.owner_id)
            except discord.NotFound:
                creator = create_fake_user(thread.owner_id, f"ID: {thread.owner_id}")

        embed = discord.Embed(color=THREAD_COLORS["created"])
        embed.set_author(name=creator.display_name, icon_url=creator.display_avatar.url)
        embed.title = f'{CUSTOM_EMOJIS["thread_created"]} **{TEXTS["thread_created_desc"]}**'
        embed.add_field(name=TEXTS["voice_information"], value=f"{creator.mention} {TEXTS['thread_created_text']} **{thread.name}**", inline=False)

        parent_channel = thread.parent
        embed.add_field(name=TEXTS["voice_channel"], value=parent_channel.mention if parent_channel else TEXTS["unknown"], inline=True)
        embed.add_field(name=TEXTS["thread_field"], value=thread.mention, inline=True)
        embed.add_field(name=TEXTS["link_field"], value=f"[{TEXTS['jump_to_message']}]({thread.jump_url})", inline=False)
        embed.set_footer(text=self._footer("thread_create", creator.id))
        await channel.send(embed=embed)

    @commands.Cog.listener()
    async def on_thread_join(self, thread):
        """Se déclenche quand le bot rejoint un fil.

        Discord dispatche cet événement (et non on_thread_update) quand un fil archivé
        est rouvert : le fil ayant été retiré du cache à l'archivage, sa réouverture est
        vue comme un "join". On détecte ce cas via l'âge du fil (récent = vrai join, ancien = réouverture).
        """
        if not thread.guild or thread.guild.id != GUILD_ID:
            return

        channel = self._get_log_channel("message")
        if not channel:
            return

        # Un fil rouvert existe depuis longtemps (> 30s), contrairement à un fil qu'on rejoint récemment
        age_seconds = (datetime.now(timezone.utc) - thread.created_at).total_seconds()
        if age_seconds <= 30:
            return  # Vrai join récent, pas une réouverture

        # C'est une réouverture de fil archivé
        await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
        moderator = await self._get_moderator_from_audit_log(
            thread.guild, thread.id, [discord.AuditLogAction.thread_update]
        )
        member = moderator or thread.guild.get_member(thread.owner_id) or thread.guild.me

        embed = discord.Embed(color=THREAD_COLORS["reopened"])
        embed.set_author(name=member.display_name, icon_url=member.display_avatar.url)
        embed.title = f'{CUSTOM_EMOJIS["thread_unlock"]} **{TEXTS["thread_reopened_title"]}**'
        embed.description = f'{member.mention} a `rouvert` un fil'

        parent_channel = thread.parent
        embed.add_field(name=TEXTS["voice_channel"], value=parent_channel.mention if parent_channel else TEXTS["unknown"], inline=True)
        embed.add_field(name=TEXTS["thread_field"], value=thread.mention, inline=True)
        embed.add_field(name=TEXTS["link_field"], value=f"[{TEXTS['jump_to_message']}]({thread.jump_url})", inline=False)
        embed.set_footer(text=self._footer("thread_reopened", member.id))
        await channel.send(embed=embed)

    @commands.Cog.listener()
    async def on_thread_delete(self, thread):
        """Se déclenche lors de la suppression d'un fil."""
        if not thread.guild or thread.guild.id != GUILD_ID:
            return

        await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)

        moderator = await self._get_moderator_from_audit_log(
            thread.guild, thread.id, [discord.AuditLogAction.thread_delete]
        )

        channel = self._get_log_channel("message")
        if not channel:
            return

        embed = discord.Embed(color=THREAD_COLORS["deleted"])
        embed.set_author(name=moderator.display_name if moderator else TEXTS["unknown"], icon_url=moderator.display_avatar.url if moderator else None)

        if moderator:
            embed.title = f'{CUSTOM_EMOJIS["thread_deleted"]} **{TEXTS["thread_deleted_title"]}**'
            embed.description = f'{moderator.mention} {TEXTS["thread_deleted_text"]}'
        else:
            embed.title = f'{CUSTOM_EMOJIS["thread_deleted"]} **{TEXTS["thread_deleted_title"]}**'
            embed.description = f'{TEXTS["thread_deleted_unknown"]}'

        parent_channel = thread.parent
        embed.add_field(name=TEXTS["voice_channel"], value=parent_channel.mention if parent_channel else TEXTS["unknown"], inline=True)
        embed.add_field(name=TEXTS["thread_field"], value=f"**{thread.name}**", inline=True)

        if moderator:
            embed.set_footer(text=self._footer("thread_delete", moderator.id))
        else:
            embed.set_footer(text=self._footer("thread_delete", thread.owner_id))
        await channel.send(embed=embed)

    @commands.Cog.listener()
    async def on_thread_update(self, before, after):
        """Se déclenche lors de la modification d'un fil."""
        if not after.guild or after.guild.id != GUILD_ID:
            return

        channel = self._get_log_channel("message")
        if not channel:
            return

        moderator = await self._get_moderator_from_audit_log(
            after.guild, after.id, [discord.AuditLogAction.thread_update]
        )

        if not moderator:
            moderator = after.guild.get_member(after.owner_id) or create_fake_user(after.owner_id)

        # Collecter toutes les modifications
        modifications = []
        primary_action = None  # type d'action dominant si modification unique

        # Changement de nom
        if before.name != after.name:
            modifications.append(f'a changé le nom du fil | **{before.name}** >>> **{after.name}**')

        # Changement mode lent
        if before.slowmode_delay != after.slowmode_delay:
            modifications.append(f'a changé le mode lent | `{format_slowmode(before.slowmode_delay)}` >>> `{format_slowmode(after.slowmode_delay)}`')

        # Changement période d'inactivité
        if before.auto_archive_duration != after.auto_archive_duration:
            modifications.append(f"a changé la période d'inactivité | `{format_archive(before.auto_archive_duration)}` >>> `{format_archive(after.auto_archive_duration)}`")

        # Verrouillage / Déverrouillage
        if before.locked != after.locked:
            if after.locked:
                modifications.append('a `verrouillé` un fil')
                primary_action = "locked"
            else:
                modifications.append('a `déverrouillé` un fil')
                primary_action = "unlocked"

        # Fermeture / Ouverture
        if not before.archived and after.archived:
            modifications.append('a `fermé` un fil')
            primary_action = "closed"
        elif before.archived and not after.archived:
            modifications.append('a `rouvert` un fil')
            primary_action = "reopened"

        if not modifications:
            return

        # Déterminer l'emoji, le titre et le log_type en fonction du type de modification
        emoji = CUSTOM_EMOJIS["thread_edited"]
        title = TEXTS['thread_modified_title']
        log_type = "thread_update"
        color = THREAD_COLORS["updated"]

        # Si une seule modification, spécialiser l'emoji/titre/log_type/couleur selon l'action
        if len(modifications) == 1 and primary_action:
            if primary_action == "locked":
                emoji = CUSTOM_EMOJIS["thread_lock"]
                title = TEXTS['thread_locked_title']
                log_type = "thread_locked"
                color = THREAD_COLORS["locked"]
            elif primary_action == "unlocked":
                emoji = CUSTOM_EMOJIS["thread_unlock"]
                title = TEXTS['thread_unlocked_title']
                log_type = "thread_unlocked"
                color = THREAD_COLORS["unlocked"]
            elif primary_action == "closed":
                emoji = CUSTOM_EMOJIS["thread_close"]
                title = TEXTS['thread_closed_title']
                log_type = "thread_closed"
                color = THREAD_COLORS["closed"]
            elif primary_action == "reopened":
                emoji = CUSTOM_EMOJIS["thread_unlock"]
                title = TEXTS['thread_reopened_title']
                log_type = "thread_reopened"
                color = THREAD_COLORS["reopened"]

        # Créer l'embed avec toutes les modifications
        embed = discord.Embed(color=color)
        embed.set_author(name=moderator.display_name, icon_url=moderator.display_avatar.url)

        if len(modifications) == 1:
            # Une seule modification : format simple
            embed.title = f"{emoji} **{title}**"
            embed.description = f"{moderator.mention} {modifications[0]}"
        else:
            # Plusieurs modifications : regrouper
            embed.title = f"{emoji} **{title}**"
            embed.description = f"{moderator.mention} {TEXTS['multiple_modifications_desc']}"
            for i, mod in enumerate(modifications, 1):
                embed.add_field(name=f"{TEXTS['modification_field']} {i}", value=mod, inline=False)

        parent_channel = after.parent
        embed.add_field(name=TEXTS["voice_channel"], value=parent_channel.mention if parent_channel else TEXTS["unknown"], inline=True)
        embed.add_field(name=TEXTS["thread_field"], value=after.mention, inline=True)
        embed.add_field(name=TEXTS["link_field"], value=f"[{TEXTS['jump_to_message']}]({after.jump_url})", inline=False)
        embed.set_footer(text=self._footer(log_type, moderator.id))
        await channel.send(embed=embed)
