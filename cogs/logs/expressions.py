# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Logs des expressions du serveur : emojis, stickers, soundboard."""

import asyncio

import discord
from discord.ext import commands

from settings import (
    CUSTOM_EMOJIS, TEXTS, GUILD_ID, EMOJI_COLORS, SOUNDBOARD_COLORS, STICKER_COLORS,
    AUDIT_LOG_DELAY_DEFAULT, AUDIT_LOG_DELAY_SLOW,
)


class ExpressionsMixin:
    """Mixin du cog Logs — voir cogs/logs/__init__.py pour le découpage."""

    @commands.Cog.listener()
    async def on_guild_emojis_update(self, guild, before, after):
        """Se déclenche quand des emojis sont ajoutés ou supprimés."""
        if guild.id != GUILD_ID:
            return
        channel = self._get_log_channel("action")
        if not channel:
            return

        before_ids = {e.id: e for e in before}
        after_ids = {e.id: e for e in after}

        # Emoji ajouté
        for emoji in after:
            if emoji.id not in before_ids:
                await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
                moderator = await self._get_moderator_from_audit_log(guild, emoji.id, [discord.AuditLogAction.emoji_create], limit=10)
                mod_name, mod_avatar, mod_mention = self._get_mod_info(moderator)

                embed = discord.Embed(color=EMOJI_COLORS["added"])
                embed.set_author(name=mod_name, icon_url=mod_avatar)
                embed.title = f'{CUSTOM_EMOJIS["emoji_added"]} **{TEXTS["emoji_added_title"]}**'
                embed.description = f'{str(emoji)} a été créé par {mod_mention}'

                embed.set_thumbnail(url=emoji.url)
                embed.add_field(name=TEXTS["emoji_name_field"], value=f"`{emoji.name}`", inline=False)

                if moderator:
                    embed.set_footer(text=self._footer("emoji_added", moderator.id))
                else:
                    embed.set_footer(text=self._footer_custom("emoji_added", "Emoji ID", emoji.id))

                await channel.send(embed=embed)

        # Emoji supprimé
        for emoji in before:
            if emoji.id not in after_ids:
                await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
                moderator = await self._get_moderator_from_audit_log(guild, emoji.id, [discord.AuditLogAction.emoji_delete], limit=10)
                mod_name, mod_avatar, mod_mention = self._get_mod_info(moderator)

                embed = discord.Embed(color=EMOJI_COLORS["removed"])
                embed.set_author(name=mod_name, icon_url=mod_avatar)
                embed.title = f'{CUSTOM_EMOJIS["emoji_removed"]} **{TEXTS["emoji_removed_title"]}**'
                embed.description = f'`{emoji.name}` a été supprimé par {mod_mention}'



                if moderator:
                    embed.set_footer(text=self._footer("emoji_removed", moderator.id))
                else:
                    embed.set_footer(text=self._footer_custom("emoji_removed", "Emoji ID", emoji.id))

                await channel.send(embed=embed)

        # Emoji modifié
        for emoji_id, after_emoji in after_ids.items():
            if emoji_id in before_ids:
                before_emoji = before_ids[emoji_id]
                name_changed = before_emoji.name != after_emoji.name

                if not name_changed:
                    continue

                await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
                moderator = await self._get_moderator_from_audit_log(guild, emoji_id, [discord.AuditLogAction.emoji_update], limit=10)
                mod_name, mod_avatar, mod_mention = self._get_mod_info(moderator)

                embed = discord.Embed(color=EMOJI_COLORS["edited"])
                embed.set_author(name=mod_name, icon_url=mod_avatar)
                embed.title = f'{CUSTOM_EMOJIS["emoji_edited"]} **{TEXTS["emoji_edited_title"]}**'
                embed.description = f'{str(after_emoji)} à été modifié par {mod_mention}\n\n**{TEXTS["new_name"]}**\n`{after_emoji.name}`'

                embed.set_thumbnail(url=after_emoji.url)

                if moderator:
                    embed.set_footer(text=self._footer("emoji_edited", moderator.id))
                else:
                    embed.set_footer(text=self._footer_custom("emoji_edited", "Emoji ID", after_emoji.id))

                await channel.send(embed=embed)

    @commands.Cog.listener()
    async def on_guild_stickers_update(self, guild, before, after):
        """Se déclenche quand des stickers sont ajoutés, supprimés ou modifiés."""
        if guild.id != GUILD_ID:
            return
        channel = self._get_log_channel("action")
        if not channel:
            return

        before_ids = {s.id: s for s in before}
        after_ids = {s.id: s for s in after}

        # Sticker créé
        for sticker in after:
            if sticker.id not in before_ids:
                await asyncio.sleep(AUDIT_LOG_DELAY_SLOW)

                moderator = await self._get_moderator_from_audit_log(guild, sticker.id, [discord.AuditLogAction.sticker_create], time_window=30, limit=10)
                mod_name, mod_avatar, mod_mention = self._get_mod_info(moderator)

                embed = discord.Embed(color=STICKER_COLORS["created"])
                embed.set_author(name=mod_name, icon_url=mod_avatar)
                embed.title = f'{CUSTOM_EMOJIS["sticker_created"]} **{TEXTS["sticker_created_title"]}**'
                embed.description = f'Le sticker `{sticker.name}` a été créé par {mod_mention}'

                embed.add_field(name=TEXTS["sticker_emoji_id_field"], value=f"`{sticker.emoji}`", inline=False)
                if sticker.description:
                    embed.add_field(name=TEXTS["sticker_description_field"], value=sticker.description, inline=False)
                embed.set_thumbnail(url=sticker.url)

                if moderator:
                    embed.set_footer(text=self._footer("sticker_created", moderator.id))
                else:
                    embed.set_footer(text=self._footer_custom("sticker_created", "Sticker ID", sticker.id))

                await channel.send(embed=embed)

        # Sticker supprimé
        for sticker in before:
            if sticker.id not in after_ids:
                await asyncio.sleep(AUDIT_LOG_DELAY_SLOW)

                moderator = await self._get_moderator_from_audit_log(guild, sticker.id, [discord.AuditLogAction.sticker_delete], time_window=30, limit=10)
                mod_name, mod_avatar, mod_mention = self._get_mod_info(moderator)

                embed = discord.Embed(color=STICKER_COLORS["deleted"])
                embed.set_author(name=mod_name, icon_url=mod_avatar)
                embed.title = f'{CUSTOM_EMOJIS["sticker_deleted"]} **{TEXTS["sticker_deleted_title"]}**'
                embed.description = f'Le sticker `{sticker.name}` a été supprimé par {mod_mention}'

                embed.add_field(name=TEXTS["sticker_emoji_id_field"], value=f"`{sticker.emoji}`", inline=False)

                if moderator:
                    embed.set_footer(text=self._footer("sticker_deleted", moderator.id))
                else:
                    embed.set_footer(text=self._footer_custom("sticker_deleted", "Sticker ID", sticker.id))

                await channel.send(embed=embed)

        # Sticker modifié
        for sticker_id, after_sticker in after_ids.items():
            if sticker_id in before_ids:
                before_sticker = before_ids[sticker_id]
                name_changed = before_sticker.name != after_sticker.name
                emoji_changed = before_sticker.emoji != after_sticker.emoji
                desc_changed = before_sticker.description != after_sticker.description

                if not (name_changed or emoji_changed or desc_changed):
                    continue

                await asyncio.sleep(AUDIT_LOG_DELAY_SLOW)

                moderator = await self._get_moderator_from_audit_log(guild, after_sticker.id, [discord.AuditLogAction.sticker_update], time_window=30, limit=10)
                mod_name, mod_avatar, mod_mention = self._get_mod_info(moderator)

                changes = []
                if name_changed:
                    changes.append(f"**{TEXTS['new_name']}**\n`{after_sticker.name}`")
                if emoji_changed:
                    changes.append(f"**{TEXTS['new_emoji_id']}**\n`{after_sticker.emoji}`")
                if desc_changed:
                    changes.append(f"**{TEXTS['new_description']}**\n{after_sticker.description or TEXTS['none']}")

                changes_text = "\n".join(changes)

                embed = discord.Embed(color=STICKER_COLORS["modified"])
                embed.set_author(name=mod_name, icon_url=mod_avatar)
                embed.title = f'{CUSTOM_EMOJIS["sticker_edited"]} **{TEXTS["sticker_modified_title"]}**'
                embed.description = f'{changes_text}\n\n**{TEXTS["sticker_modified_by"]}**\n{mod_mention}'

                if moderator:
                    embed.set_footer(text=self._footer("sticker_modified", moderator.id))
                else:
                    embed.set_footer(text=self._footer_custom("sticker_modified", "Sticker ID", after_sticker.id))

                await channel.send(embed=embed)

    @commands.Cog.listener()
    async def on_soundboard_sound_create(self, sound):
        """Se déclenche quand un son soundboard est ajouté."""
        if not sound.guild or sound.guild.id != GUILD_ID:
            return
        channel = self._get_log_channel("action")
        if not channel:
            return

        await asyncio.sleep(AUDIT_LOG_DELAY_SLOW)

        moderator = await self._get_moderator_from_audit_log(sound.guild, None, [discord.AuditLogAction.soundboard_sound_create], time_window=30, limit=10)
        mod_name, mod_avatar, mod_mention = self._get_mod_info(moderator)

        embed = discord.Embed(color=SOUNDBOARD_COLORS["added"])
        embed.set_author(name=mod_name, icon_url=mod_avatar)
        embed.title = f'{CUSTOM_EMOJIS["soundboard_added"]} **{TEXTS["soundboard_added_title"]}**'
        embed.description = f'La soundboard `{sound.name}` a été ajouté par {mod_mention}'



        if moderator:
            embed.set_footer(text=self._footer("soundboard_added", moderator.id))
        else:
            embed.set_footer(text=self._footer_custom("soundboard_added", "Sound ID", sound.id))

        await channel.send(embed=embed)

    @commands.Cog.listener()
    async def on_soundboard_sound_delete(self, sound):
        """Se déclenche quand un son soundboard est supprimé."""
        if not sound.guild or sound.guild.id != GUILD_ID:
            return
        channel = self._get_log_channel("action")
        if not channel:
            return

        await asyncio.sleep(AUDIT_LOG_DELAY_SLOW)

        moderator = await self._get_moderator_from_audit_log(sound.guild, None, [discord.AuditLogAction.soundboard_sound_delete], time_window=30, limit=10)
        mod_name, mod_avatar, mod_mention = self._get_mod_info(moderator)

        embed = discord.Embed(color=SOUNDBOARD_COLORS["removed"])
        embed.set_author(name=mod_name, icon_url=mod_avatar)
        embed.title = f'{CUSTOM_EMOJIS["soundboard_removed"]} **{TEXTS["soundboard_removed_title"]}**'
        embed.description = f'La soundboard `{sound.name}` a été retiré par {mod_mention}'



        if moderator:
            embed.set_footer(text=self._footer("soundboard_removed", moderator.id))
        else:
            embed.set_footer(text=self._footer_custom("soundboard_removed", "Sound ID", sound.id))

        await channel.send(embed=embed)

    @commands.Cog.listener()
    async def on_soundboard_sound_update(self, before, after):
        """Se déclenche quand un son soundboard est modifié."""
        if not after.guild or after.guild.id != GUILD_ID:
            return
        channel = self._get_log_channel("action")
        if not channel:
            return

        await asyncio.sleep(AUDIT_LOG_DELAY_SLOW)

        moderator = await self._get_moderator_from_audit_log(after.guild, None, [discord.AuditLogAction.soundboard_sound_update], time_window=30, limit=10)
        mod_name, mod_avatar, mod_mention = self._get_mod_info(moderator)

        changes = []
        if before.name != after.name:
            changes.append(f"**{TEXTS['new_name']}**\n`{after.name}`")
        if str(before.emoji) != str(after.emoji):
            changes.append(f"**{TEXTS['new_emoji']}**\n{str(after.emoji)}")

        if not changes:
            return

        changes_text = "\n".join(changes)

        embed = discord.Embed(color=SOUNDBOARD_COLORS["modified"])
        embed.set_author(name=mod_name, icon_url=mod_avatar)
        embed.title = f'{CUSTOM_EMOJIS["soundboard_edited"]} **{TEXTS["soundboard_modified_title"]}**'
        embed.description = f'{changes_text}\n\n**{TEXTS["soundboard_modified_by"]}**\n{mod_mention}'

        if moderator:
            embed.set_footer(text=self._footer("soundboard_modified", moderator.id))
        else:
            embed.set_footer(text=self._footer_custom("soundboard_modified", "Sound ID", after.id))

        await channel.send(embed=embed)
