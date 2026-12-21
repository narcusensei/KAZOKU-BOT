# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Logs de messages : contenu, pièces jointes, épinglage, réactions."""

import asyncio
import io
from datetime import datetime, timezone

import discord
from discord.ext import commands

from cogs.logs.helpers import (
    create_fake_user, truncate_content,
)
from settings import (
    CUSTOM_EMOJIS, TEXTS, GUILD_ID, MESSAGE_COLORS, AUDIT_LOG_DELAY_SHORT,
    MAX_ATTACHMENT_CACHE_SIZE, ATTACHMENT_CACHE_TTL, MAX_ATTACHMENT_FILE_SIZE,
    ATTACHMENT_CACHE_MAX_BYTES,
)


class MessagesMixin:
    """Mixin du cog Logs — voir cogs/logs/__init__.py pour le découpage."""

    def _attachment_cache_bytes(self) -> int:
        """Poids total actuel du cache pièces jointes (octets)."""
        return sum(
            len(fbytes)
            for data in self._attachment_cache.values()
            for _fname, fbytes, _ctype in data['files']
        )

    def _cache_attachment_cleanup(self):
        """Nettoie le cache des pièces jointes (TTL + FIFO + plafond octets)."""
        if not self._attachment_cache:
            return
        now = datetime.now(timezone.utc).timestamp()
        # Supprimer les entrées expirées (TTL)
        expired = [mid for mid, data in self._attachment_cache.items() if now - data['time'] > ATTACHMENT_CACHE_TTL]
        for mid in expired:
            self._attachment_cache.pop(mid, None)
            if mid in self._attachment_cache_order:
                self._attachment_cache_order.remove(mid)
        # Si toujours trop grand : évacuer les plus anciens (FIFO), en nombre de
        # messages ET en octets (plafond mémoire ATTACHMENT_CACHE_MAX_BYTES)
        while self._attachment_cache_order and (
            len(self._attachment_cache) > MAX_ATTACHMENT_CACHE_SIZE
            or self._attachment_cache_bytes() > ATTACHMENT_CACHE_MAX_BYTES
        ):
            oldest = self._attachment_cache_order.pop(0)
            self._attachment_cache.pop(oldest, None)

    async def _cache_attachments(self, message):
        """Sauvegarde proactivement les pièces jointes d'un message dans le cache.

        Permet de restaurer les fichiers après suppression (individuelle ou bulk).
        Ignore les fichiers trop volumineux (> MAX_ATTACHMENT_FILE_SIZE) et les
        messages dont les pièces jointes dépasseraient le plafond mémoire.
        """
        if not message.attachments:
            return
        # Ne rien télécharger si le message seul dépasserait le plafond mémoire
        if sum(att.size or 0 for att in message.attachments) > ATTACHMENT_CACHE_MAX_BYTES:
            return
        files_data = []
        for att in message.attachments:
            if att.size and att.size > MAX_ATTACHMENT_FILE_SIZE:
                continue  # Trop gros, on ignore
            try:
                file_bytes = await att.read()
                files_data.append((att.filename, file_bytes, att.content_type))
            except Exception:
                continue
        if files_data:
            self._attachment_cache[message.id] = {
                'files': files_data,
                'time': datetime.now(timezone.utc).timestamp()
            }
            self._attachment_cache_order.append(message.id)
            self._cache_attachment_cleanup()

    @commands.Cog.listener()
    async def on_message(self, message):
        if not message.guild or message.guild.id != GUILD_ID or message.author.bot:
            return

        if message.poll:
            self.poll_cache[message.id] = message
            # Borner le cache (FIFO : supprimer les plus anciens au-delà de 100)
            while len(self.poll_cache) > 100:
                oldest = next(iter(self.poll_cache))
                del self.poll_cache[oldest]

        # Sauvegarde proactive des pièces jointes (pour restauration après suppression)
        if message.attachments:
            await self._cache_attachments(message)

    @commands.Cog.listener()
    async def on_bulk_message_delete(self, messages):
        """Se déclenche lors d'un /clear (purge) ou d'un ban avec suppression de messages."""
        if not messages or not messages[0].guild or messages[0].guild.id != GUILD_ID:
            return
        channel = self._get_log_channel("message")
        file_channel = self._get_log_channel("file")

        for message in messages:
            if not message.content and not message.attachments:
                continue

            discord_file = None  # fichier à attacher (si récupéré du cache)
            # Récupérer les fichiers en cache (les URLs sont mortes après bulk delete)
            cached = self._attachment_cache.pop(message.id, None) if message.attachments else None
            if cached and message.id in self._attachment_cache_order:
                self._attachment_cache_order.remove(message.id)

            embed = discord.Embed(title=f'{CUSTOM_EMOJIS["message_deleted"]} **{TEXTS["message_bulk_delete_title"]}**', color=MESSAGE_COLORS["bulk_delete"])
            embed.set_author(name=message.author.display_name, icon_url=message.author.display_avatar.url)

            if message.attachments:
                att = message.attachments[0]
                if att.content_type and att.content_type.startswith('image/'):
                    # Image : essayer l'URL, sinon le cache
                    if cached:
                        for fname, fbytes, _ in cached['files']:
                            if fname == att.filename:
                                discord_file = discord.File(io.BytesIO(fbytes), filename=att.filename)
                                embed.set_image(url=f"attachment://{att.filename}")
                                break
                    else:
                        embed.set_image(url=att.url)
                    embed.add_field(name=TEXTS["message_file"], value=f"{TEXTS['message_image']} {att.filename}", inline=False)
                else:
                    embed.add_field(name=TEXTS["message_file"], value=f"{TEXTS['message_attachment']} {att.filename}", inline=False)
            elif message.content:
                content_show = truncate_content(message.content)
                embed.add_field(name=TEXTS["message_field"], value=f"{content_show}", inline=False)

            embed.add_field(name=TEXTS["message_author_field"], value=message.author.mention, inline=True)
            embed.add_field(name=TEXTS["message_channel_field"], value=message.channel.mention, inline=True)
            embed.add_field(name=TEXTS["method_field"], value=TEXTS["message_clear_command"], inline=False)
            embed.set_footer(text=self._footer("bulk_message_delete", message.author.id))

            # Envoyer le log message (avec le fichier attaché si récupéré du cache)
            if channel:
                if discord_file:
                    await channel.send(file=discord_file, embed=embed)
                else:
                    await channel.send(embed=embed)

            # Log dédié dans le channel fichier (comme on_message_delete)
            if message.attachments and file_channel and cached:
                for att in message.attachments:
                    for fname, fbytes, ftype in cached['files']:
                        if fname != att.filename:
                            continue
                        is_image = ftype and ftype.startswith('image/')
                        dfile = discord.File(io.BytesIO(fbytes), filename=att.filename)

                        fembed = discord.Embed(color=MESSAGE_COLORS["file_deleted"])
                        fembed.set_author(name=message.author.display_name, icon_url=message.author.display_avatar.url)
                        fembed.title = f'{CUSTOM_EMOJIS["attachment_deleted"]} **{TEXTS["file_deleted_title"]}**'
                        if is_image:
                            fembed.set_image(url=f"attachment://{att.filename}")
                        fembed.add_field(name=TEXTS["file_deleted_name_field"], value=att.filename, inline=False)
                        fembed.add_field(name=TEXTS["file_deleted_from_field"], value=message.author.mention, inline=False)
                        fembed.add_field(name=TEXTS["file_deleted_channel_field"], value=message.channel.mention, inline=False)
                        fembed.set_footer(text=self._footer("file_deleted", message.author.id))
                        await file_channel.send(file=dfile, embed=fembed)

    @commands.Cog.listener()
    async def on_message_delete(self, message):
        """Se déclenche lors d'une suppression manuelle."""
        if not message.guild or message.guild.id != GUILD_ID:
            return
        channel = self._get_log_channel("message")
        if not channel:
            return

        # Log sondage supprimé
        poll_message = None
        if message.poll:
            poll_message = message
        elif message.id in self.poll_cache:
            poll_message = self.poll_cache[message.id]

        if poll_message:
            try:
                poll = poll_message.poll

                deleted_by = await self._get_moderator_from_audit_log(
                    message.guild, poll_message.author.id,
                    [discord.AuditLogAction.message_delete]
                )

                if deleted_by and deleted_by.id == poll_message.author.id:
                    deleted_by = None

                embed = discord.Embed(color=MESSAGE_COLORS["poll_deleted"])
                embed.set_author(name=f"{poll_message.author.global_name or poll_message.author.name}", icon_url=poll_message.author.display_avatar.url)
                embed.title = f'{CUSTOM_EMOJIS["message_deleted"]} **{TEXTS["poll_deleted"]}**'

                question_text = poll.question if poll.question else TEXTS["poll_unknown_question"]
                embed.add_field(name=TEXTS["poll_name_field"], value=question_text, inline=False)

                multi = TEXTS["poll_enabled"] if poll.multiple else TEXTS["poll_disabled"]
                embed.add_field(name=TEXTS["poll_multichoice"], value=multi, inline=True)

                if poll.expires_at:
                    ts = int(poll.expires_at.timestamp())
                    embed.add_field(name=TEXTS["poll_end_field"], value=f"{poll.expires_at.strftime('%d/%m/%Y %H:%M')} (<t:{ts}:R>)", inline=True)
                else:
                    embed.add_field(name=TEXTS["poll_end_field"], value=TEXTS["poll_no_expiry"], inline=True)

                embed.add_field(name=TEXTS["poll_author"], value=poll_message.author.mention, inline=False)

                rep_names = []
                rep_votes = []
                if poll.answers:
                    for answer in poll.answers:
                        emoji_str = f"{str(answer.emoji)} " if answer.emoji else ""
                        rep_names.append(f"{emoji_str}{answer.text}")
                        rep_votes.append(f"`{answer.vote_count}` {TEXTS['poll_votes_unit']}")

                if rep_names:
                    embed.add_field(name=TEXTS["poll_answers"], value="\n".join(rep_names), inline=True)
                    embed.add_field(name=TEXTS["poll_votes"], value="\n".join(rep_votes), inline=True)
                    embed.add_field(name="\u200b", value="\u200b", inline=True)

                if deleted_by:
                    embed.add_field(name=TEXTS["poll_deleted_by"], value=deleted_by.mention, inline=False)

                embed.set_footer(text=self._footer("poll_deleted", poll_message.author.id))
                await channel.send(embed=embed)

                if message.id in self.poll_cache:
                    del self.poll_cache[message.id]
                return
            except Exception:
                return

        # Log message classique supprimé
        if not message.content and not message.attachments:
            return

        deleted_by = await self._get_moderator_from_audit_log(
            message.guild, message.author.id,
            [discord.AuditLogAction.message_delete]
        )
        if deleted_by and deleted_by.id == message.author.id:
            deleted_by = None

        embed = discord.Embed(title=f'{CUSTOM_EMOJIS["message_deleted"]} **{TEXTS["message_deleted_title"]}**', color=MESSAGE_COLORS["deleted"])
        embed.set_author(name=message.author.display_name, icon_url=message.author.display_avatar.url)

        if message.attachments:
            att = message.attachments[0]
            if att.content_type and att.content_type.startswith('image/'):
                embed.set_image(url=att.url)
                embed.add_field(name=TEXTS["message_file"], value=f"{TEXTS['message_image']} {att.filename}", inline=False)
            else:
                embed.add_field(name=TEXTS["message_file"], value=f"{TEXTS['message_attachment']} {att.filename}", inline=False)
        elif message.content:
            content_show = truncate_content(message.content)
            embed.add_field(name=TEXTS["message_field"], value=f"{content_show}", inline=False)

        embed.add_field(name=TEXTS["message_author_field"], value=message.author.mention, inline=True)
        embed.add_field(name=TEXTS["message_channel_field"], value=message.channel.mention, inline=True)
        if deleted_by:
            embed.add_field(name=TEXTS["message_deleted_by"], value=deleted_by.mention, inline=False)
        embed.set_footer(text=self._footer("message_delete", message.author.id))
        await channel.send(embed=embed)

        # Log pièces jointes supprimées dans le channel fichier
        if message.attachments:
            file_channel = self._get_log_channel("file")
            if file_channel:
                # Récupérer les fichiers en cache (au cas où l'URL serait déjà morte)
                cached = self._attachment_cache.pop(message.id, None)
                if cached and message.id in self._attachment_cache_order:
                    self._attachment_cache_order.remove(message.id)

                for att in message.attachments:
                    is_image = att.content_type and att.content_type.startswith('image/')
                    discord_file = None
                    image_bytes = None  # bytes si on doit uploader l'image via attachment

                    if not is_image:
                        # Pour les autres fichiers : récupérer le contenu (URL ou cache)
                        try:
                            file_bytes = await att.read()
                        except Exception:
                            # URL morte, on cherche dans le cache
                            file_bytes = None
                            if cached:
                                for fname, fbytes, _ in cached['files']:
                                    if fname == att.filename:
                                        file_bytes = fbytes
                                        break
                        if file_bytes:
                            discord_file = discord.File(io.BytesIO(file_bytes), filename=att.filename)
                    else:
                        # Pour les images : récupérer les bytes pour set_image via upload
                        try:
                            image_bytes = await att.read()
                        except Exception:
                            if cached:
                                for fname, fbytes, _ in cached['files']:
                                    if fname == att.filename:
                                        image_bytes = fbytes
                                        break

                    embed = discord.Embed(color=MESSAGE_COLORS["file_deleted"])
                    embed.set_author(name=message.author.display_name, icon_url=message.author.display_avatar.url)
                    embed.title = f'{CUSTOM_EMOJIS["attachment_deleted"]} **{TEXTS["file_deleted_title"]}**'

                    # Image : afficher en haut de l'embed (via attachment si URL morte)
                    if is_image:
                        if image_bytes:
                            discord_file = discord.File(io.BytesIO(image_bytes), filename=att.filename)
                            embed.set_image(url=f"attachment://{att.filename}")
                        else:
                            embed.set_image(url=att.url)

                    embed.add_field(name=TEXTS["file_deleted_name_field"], value=att.filename, inline=False)
                    embed.add_field(name=TEXTS["file_deleted_from_field"], value=message.author.mention, inline=False)
                    embed.add_field(name=TEXTS["file_deleted_channel_field"], value=message.channel.mention, inline=False)
                    embed.set_footer(text=self._footer("file_deleted", message.author.id))

                    if discord_file:
                        await file_channel.send(file=discord_file, embed=embed)
                    else:
                        await file_channel.send(embed=embed)

    # NOTE: on_raw_message_edit était utilisé pour les logs pin/unpin, mais le bloc
    # était inaccessible (payload.data est un dict, donc hasattr(payload.data, 'pinned')
    # était toujours False). Le pin/unpin est déjà géré dans on_message_edit.
    @commands.Cog.listener()
    async def on_message_edit(self, before, after):
        if not after.guild or after.guild.id != GUILD_ID or after.author.bot:
            return

        channel = self._get_log_channel("message")
        if not channel:
            return

        # Log épinglage / désépinglage
        if before.pinned != after.pinned:
            is_pin = after.pinned
            action_text = TEXTS["pin_action"] if is_pin else TEXTS["unpin_action"]
            emoji = CUSTOM_EMOJIS["message_pin"] if is_pin else CUSTOM_EMOJIS["message_unpin"]
            color = MESSAGE_COLORS["pin"] if is_pin else MESSAGE_COLORS["unpin"]

            moderator = None
            action_type = discord.AuditLogAction.message_pin if is_pin else discord.AuditLogAction.message_unpin
            await asyncio.sleep(AUDIT_LOG_DELAY_SHORT)

            moderator = await self._get_moderator_from_audit_log(
                after.guild, after.author.id, [action_type]
            )

            embed = discord.Embed(color=color)
            embed.set_author(name=after.author.display_name, icon_url=after.author.display_avatar.url)
            embed.title = f"{emoji} **{action_text}**"

            content = after.content or TEXTS["empty_content"]
            content = truncate_content(content)
            embed.add_field(name=TEXTS["message_field"], value=f"{content}", inline=False)
            embed.add_field(name=TEXTS["message_author"], value=after.author.mention, inline=True)

            if is_pin and moderator:
                embed.add_field(name=TEXTS["pinned_by"], value=moderator.mention, inline=True)
                self.pin_cache[after.id] = moderator.id
                # Borner le cache (FIFO : supprimer les plus anciens au-delà de 200)
                while len(self.pin_cache) > 200:
                    oldest = next(iter(self.pin_cache))
                    del self.pin_cache[oldest]
            elif not is_pin:
                pinner_id = self.pin_cache.pop(after.id, None)
                if moderator and moderator.id != pinner_id:
                    embed.add_field(name=TEXTS["unpinned_by"], value=moderator.mention, inline=True)

            embed.set_footer(text=self._footer("message_pin" if is_pin else "message_unpin", after.author.id))
            if after.channel:
                embed.add_field(name=TEXTS["link_field"], value=f"[{TEXTS['jump_to_message']}]({after.jump_url})", inline=False)
            await channel.send(embed=embed)
            return

        # Log édition de texte
        if before.content == after.content:
            return

        embed = discord.Embed(title=f'{CUSTOM_EMOJIS["message_edited"]} **{TEXTS["message_edited_title"]}**', color=MESSAGE_COLORS["edited"])
        embed.set_author(name=after.author.display_name, icon_url=after.author.display_avatar.url)

        old_c = truncate_content(before.content)
        new_c = truncate_content(after.content)

        embed.add_field(name=TEXTS["message_before"], value=f"{old_c}", inline=False)
        embed.add_field(name=TEXTS["message_after"], value=f"{new_c}", inline=False)
        embed.add_field(name=TEXTS["message_channel"], value=after.channel.mention, inline=True)
        embed.add_field(name=TEXTS["link_field"], value=f"[{TEXTS['message_go']}]({after.jump_url})", inline=True)
        embed.set_footer(text=self._footer("message_edit", after.author.id))
        await channel.send(embed=embed)

    @commands.Cog.listener()
    async def on_raw_reaction_remove(self, payload):
        """Se déclenche quand une réaction est retirée."""
        if not payload.guild_id or payload.guild_id != GUILD_ID:
            return

        guild = self.bot.get_guild(payload.guild_id)
        if not guild:
            return

        channel = self._get_log_channel("message")
        if not channel:
            return

        user_id = payload.user_id
        user = guild.get_member(user_id)

        if not user:
            user_obj = create_fake_user(user_id, f"ID: {user_id}")
        else:
            user_obj = user

        # Gestion emoji
        emoji = payload.emoji
        emoji_display = ""
        emoji_image_url = None

        if emoji.id:
            ext = "gif" if emoji.animated else "png"
            emoji_image_url = f"https://cdn.discordapp.com/emojis/{emoji.id}.{ext}?size=64"
            emoji_display = f"[{emoji.name}]({emoji_image_url})"
        else:
            emoji_display = str(emoji)

        embed = discord.Embed(color=MESSAGE_COLORS["reaction"])
        embed.set_author(name=user_obj.display_name, icon_url=user_obj.display_avatar.url)

        embed.title = f'{CUSTOM_EMOJIS["reaction_remove"]} **{TEXTS["reaction_removed"]}**'
        embed.add_field(name=TEXTS["action_field"], value=f"{user_obj.mention} {TEXTS['reaction_removed_desc']}", inline=False)
        embed.add_field(name=TEXTS["reaction_emoji"], value=emoji_display, inline=True)

        jump_url = f"https://discord.com/channels/{guild.id}/{payload.channel_id}/{payload.message_id}"
        embed.add_field(name=TEXTS["link_field"], value=f"[{TEXTS['jump_to_message']}]({jump_url})", inline=True)
        embed.set_footer(text=self._footer("reaction_remove", user_id))
        await channel.send(embed=embed)
