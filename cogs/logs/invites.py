# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Logs d'invitations."""

import asyncio

import discord
from discord.ext import commands

from cogs.logs.helpers import format_invite_duration
from settings import (
    CUSTOM_EMOJIS, TEXTS, GUILD_ID, INVITE_COLORS, AUDIT_LOG_DELAY_DEFAULT,
)


class InvitesMixin:
    """Mixin du cog Logs — voir cogs/logs/__init__.py pour le découpage."""

    @commands.Cog.listener()
    async def on_invite_create(self, invite):
        """Se déclenche quand une invitation est créée."""
        if not invite.guild or invite.guild.id != GUILD_ID:
            return

        channel = self._get_log_channel("action")
        if not channel:
            return

        inviter = invite.inviter
        inviter_name = inviter.display_name if inviter else TEXTS["invite_unknown_inviter"]
        inviter_avatar = inviter.display_avatar.url if inviter else None
        inviter_mention = inviter.mention if inviter else TEXTS["invite_unknown_inviter"]

        # Mettre en cache l'inviter pour on_invite_delete
        if inviter:
            self.invite_cache[invite.code] = {
                "id": inviter.id,
                "name": inviter.display_name,
                "mention": inviter.mention
            }

        embed = discord.Embed(color=INVITE_COLORS["created"])
        embed.set_author(name=inviter_name, icon_url=inviter_avatar)
        embed.title = f'{CUSTOM_EMOJIS["invite_created"]} **{TEXTS["invite_created_title"]}**'
        embed.description = f'{inviter_mention} {TEXTS["invite_created_desc"]}'

        embed.add_field(name=TEXTS["invite_link_field"], value=invite.url, inline=False)
        embed.add_field(name=TEXTS["invite_channel_field"], value=invite.channel.mention, inline=False)

        if invite.max_age == 0:
            expiry = TEXTS["invite_never_expires"]
        else:
            expiry = f"`{format_invite_duration(seconds=invite.max_age)}`"
        embed.add_field(name=TEXTS["invite_expiration_field"], value=expiry, inline=False)

        if inviter:
            embed.set_footer(text=self._footer("invite_create", inviter.id))
        else:
            embed.set_footer(text=self._footer_custom("invite_create", "Code", invite.code))

        await channel.send(embed=embed)

    @commands.Cog.listener()
    async def on_invite_delete(self, invite):
        """Se déclenche quand une invitation est supprimée."""
        if not invite.guild or invite.guild.id != GUILD_ID:
            return

        channel = self._get_log_channel("action")
        if not channel:
            return

        await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)

        # Chercher qui a supprimé l'invitation dans les audit logs (REST direct)
        moderator = None
        for entry in await self._fetch_audit_rest(invite.guild, limit=50):
            if entry['action_type'] != discord.AuditLogAction.invite_delete.value:
                continue
            codes = [str(c.get('new_value')) for c in entry['changes'] if c.get('key') == 'code']
            if invite.code not in codes:
                continue
            if entry['age'] < 120:
                moderator = entry['user']
                break

        mod_name, mod_avatar, mod_mention = self._get_mod_info(moderator)
        if not moderator:
            mod_name = TEXTS["invite_unknown_inviter"]
            mod_mention = TEXTS["invite_unknown_inviter"]

        inviter = invite.inviter
        # Utiliser le cache si inviter n'est pas disponible
        if not inviter and invite.code in self.invite_cache:
            cached = self.invite_cache.pop(invite.code)
            inviter_mention = cached["mention"]
        else:
            inviter_mention = inviter.mention if inviter else TEXTS["invite_unknown_inviter"]
            if invite.code in self.invite_cache:
                del self.invite_cache[invite.code]

        embed = discord.Embed(color=INVITE_COLORS["deleted"])
        embed.set_author(name=mod_name, icon_url=mod_avatar)
        embed.title = f'{CUSTOM_EMOJIS["invite_deleted"]} **{TEXTS["invite_deleted_title"]}**'
        embed.description = f'{mod_mention} {TEXTS["invite_deleted_desc"]}'

        embed.add_field(name=TEXTS["invite_link_field"], value=f"https://discord.gg/{invite.code}", inline=False)
        embed.add_field(name=TEXTS["invite_channel_field"], value=invite.channel.mention, inline=False)
        embed.add_field(name=TEXTS["invite_uses_field"], value=f"`{invite.uses}`", inline=False)
        embed.add_field(name=TEXTS["invite_created_by_field"], value=inviter_mention, inline=False)

        if moderator:
            embed.set_footer(text=self._footer("invite_delete", moderator.id))
        else:
            embed.set_footer(text=self._footer_custom("invite_delete", "Code", invite.code))

        await channel.send(embed=embed)
