# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Logs de conférences (salons stage)."""

import asyncio

import discord
from discord.ext import commands

from cogs.logs.helpers import (
    STAGE_EMOJIS, get_voice_state_status, STAGE_LOG_TYPES,
)
from settings import (
    CUSTOM_EMOJIS, TEXTS, GUILD_ID, STAGE_COLORS, DEFAULT_COLOR, AUDIT_LOG_DELAY_DEFAULT,
)


class StageMixin:
    """Mixin du cog Logs — voir cogs/logs/__init__.py pour le découpage."""

    def _create_stage_embed(self, member, action_type, stage_channel, topic=None, invited_member=None):
        """Crée un embed pour les événements de conférence."""
        color = STAGE_COLORS.get(action_type, DEFAULT_COLOR)
        emoji = STAGE_EMOJIS.get(action_type, CUSTOM_EMOJIS["stage_created"])

        embed = discord.Embed(color=color)

        # Déterminer l'auteur à afficher
        if action_type in ["speaker_added", "speaker_invited", "speaker_self"] and invited_member:
            embed.set_author(name=invited_member.display_name, icon_url=invited_member.display_avatar.url)
        else:
            embed.set_author(name=member.display_name, icon_url=member.display_avatar.url)

        if action_type == "created":
            status = get_voice_state_status(member.voice)
            embed.title = f"{emoji} **{TEXTS['stage_created_title']}** | {status}"
            embed.description = f"{member.mention} {TEXTS['stage_created_desc']} dans {stage_channel.mention}"
            if topic:
                embed.add_field(name=TEXTS["topic_field"], value=topic, inline=False)
            embed.add_field(name=TEXTS["voice_channel"], value=stage_channel.mention, inline=False)
            embed.set_footer(text=self._footer(STAGE_LOG_TYPES[action_type], member.id))

        elif action_type == "speaker_added":
            embed.title = f"{emoji} **{TEXTS['stage_speaker_added_title']}**"
            embed.description = f"{invited_member.mention} à accepté de devenir intervenant dans {stage_channel.mention}"

            embed.set_footer(text=self._footer(STAGE_LOG_TYPES[action_type], invited_member.id))

        elif action_type == "speaker_invited":
            embed.title = f"{emoji} **{TEXTS['stage_speaker_invited_title']}**"
            embed.description = f"{invited_member.mention} à été invité à devenir intervenant dans {stage_channel.mention}"

            embed.set_footer(text=self._footer(STAGE_LOG_TYPES[action_type], invited_member.id))

        elif action_type == "speaker_self":
            embed.title = f"{emoji} **{TEXTS['stage_speaker_self_title']}**"
            embed.description = f"{member.mention} {TEXTS['stage_speaker_self_desc']} {stage_channel.mention}"
            embed.set_footer(text=self._footer(STAGE_LOG_TYPES[action_type], member.id))

        elif action_type == "deleted":
            embed.title = f"{emoji} **{TEXTS['stage_deleted_title']}**"
            embed.description = f"La conférence {stage_channel.mention} {TEXTS['stage_deleted_desc']} {member.mention}"

            embed.add_field(name=TEXTS["voice_channel"], value=stage_channel.mention, inline=False)
            embed.set_footer(text=self._footer(STAGE_LOG_TYPES[action_type], member.id))

        elif action_type == "speaker_removed":
            embed.title = f"{emoji} **{TEXTS['stage_speaker_removed_title']}**"
            embed.description = f"{member.mention} {TEXTS['stage_speaker_removed_desc']} dans {stage_channel.mention}"
            embed.add_field(name=TEXTS["voice_channel"], value=stage_channel.mention, inline=False)
            embed.set_footer(text=self._footer(STAGE_LOG_TYPES[action_type], member.id))

        return embed

    @commands.Cog.listener()
    async def on_stage_instance_create(self, stage_instance):
        """Se déclenche lors de la création d'une instance de scène (conférence lancée)."""
        if not stage_instance.guild or stage_instance.guild.id != GUILD_ID:
            return
        channel = self._get_log_channel("stage")
        if not channel:
            return

        # Récupérer le créateur depuis les logs d'audit
        await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
        moderator = await self._get_moderator_from_audit_log(
            stage_instance.guild, None, [discord.AuditLogAction.stage_instance_create], time_window=10, limit=10
        )

        member = moderator or stage_instance.guild.me

        stage_channel = self.bot.get_channel(stage_instance.channel_id)
        if not stage_channel:
            return

        embed = self._create_stage_embed(member, "created", stage_channel, stage_instance.topic)
        await channel.send(embed=embed)

    @commands.Cog.listener()
    async def on_stage_instance_delete(self, stage_instance):
        """Se déclenche lors de la suppression d'une instance de scène (conférence finie)."""
        if not stage_instance.guild or stage_instance.guild.id != GUILD_ID:
            return
        log_channel = self._get_log_channel("stage")
        if not log_channel:
            return

        # Récupérer celui qui a arrêté la conférence depuis les logs d'audit
        await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
        moderator = await self._get_moderator_from_audit_log(
            stage_instance.guild, None, [discord.AuditLogAction.stage_instance_delete], time_window=10, limit=10
        )

        member = moderator or stage_instance.guild.me

        stage_channel = self.bot.get_channel(stage_instance.channel_id)
        if not stage_channel:
            return

        # Logger les intervenants qui quittent (speaker_removed)
        if isinstance(stage_channel, discord.StageChannel):
            for m in stage_channel.members:
                if not m.bot and m.voice and not m.voice.suppress:
                    embed = self._create_stage_embed(m, "speaker_removed", stage_channel)
                    await log_channel.send(embed=embed)

        embed = self._create_stage_embed(member, "deleted", stage_channel)
        await log_channel.send(embed=embed)
