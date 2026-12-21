# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Logs de webhooks : création, suppression, modification, avatar."""

import asyncio

import discord
from discord.ext import commands

from settings import (
    CUSTOM_EMOJIS, TEXTS, GUILD_ID, WEBHOOK_COLORS, AUDIT_LOG_DELAY_DEFAULT,
)


class WebhooksMixin:
    """Mixin du cog Logs — voir cogs/logs/__init__.py pour le découpage."""

    @commands.Cog.listener()
    async def on_webhooks_update(self, channel):
        """Se déclenche quand un webhook est créé/modifié/supprimé dans un channel.

        L'événement gateway WEBHOOKS_UPDATE ne fournit que guild_id + channel_id.
        On croise avec l'audit log pour déterminer l'action et le webhook ciblé.
        """
        if not channel.guild or channel.guild.id != GUILD_ID:
            return

        log_channel = self._get_log_channel("channel")
        if not log_channel:
            return

        await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)

        # Chercher l'entry audit log webhook la plus récente sur ce channel
        # (REST direct — le client interne de discord.py bloque sur ce bucket)
        webhook_actions = {
            discord.AuditLogAction.webhook_create.value,
            discord.AuditLogAction.webhook_update.value,
            discord.AuditLogAction.webhook_delete.value,
        }
        webhook_entry = None
        for entry in await self._fetch_audit_rest(channel.guild, limit=30):
            if entry['action_type'] not in webhook_actions:
                continue
            # Filtrer par fraîcheur (< 120s)
            if entry['age'] >= 120:
                continue
            # Vérifier que l'entry concerne bien ce channel
            entry_channel = entry['options_channel_id']
            if entry_channel is not None and entry_channel != str(channel.id):
                continue
            webhook_entry = entry
            break

        if not webhook_entry:
            return

        webhook_action = discord.AuditLogAction(webhook_entry['action_type'])
        moderator = webhook_entry['user']
        member = moderator or channel.guild.me

        # Nom du webhook : depuis les changes (new_value à la création, old_value à la suppression)
        changes_by_key = {c.get('key'): c for c in webhook_entry['changes'] if c.get('key')}
        name_change = changes_by_key.get('name') or {}
        webhook_name = name_change.get('new_value') or name_change.get('old_value') or TEXTS["unknown"]

        # Déterminer le type d'action
        if webhook_action == discord.AuditLogAction.webhook_create:
            color = WEBHOOK_COLORS["created"]
            emoji = CUSTOM_EMOJIS["webhook_created"]
            title = TEXTS["webhook_created_title"]
            desc_template = TEXTS["webhook_created_desc"]
            log_type = "webhook_create"
        elif webhook_action == discord.AuditLogAction.webhook_delete:
            color = WEBHOOK_COLORS["deleted"]
            emoji = CUSTOM_EMOJIS["webhook_deleted"]
            title = TEXTS["webhook_deleted_title"]
            desc_template = TEXTS["webhook_deleted_desc"]
            log_type = "webhook_delete"
        else:  # webhook_update
            # Discord ne peuple les changes qu'avec les attributs modifiés.
            channel_changed = 'channel_id' in changes_by_key
            name_changed = 'name' in changes_by_key
            avatar_changed = 'avatar' in changes_by_key
            old_avatar = (changes_by_key.get('avatar') or {}).get('old_value') if avatar_changed else None
            new_avatar = (changes_by_key.get('avatar') or {}).get('new_value') if avatar_changed else None

            # Cas spécial : changement d'avatar uniquement (log dédié)
            if avatar_changed and not name_changed and not channel_changed:
                emoji = CUSTOM_EMOJIS["webhook_updated"]
                if new_avatar is None:
                    # Avatar supprimé/retiré
                    color = WEBHOOK_COLORS["deleted"]
                    title = TEXTS["webhook_avatar_removed_title"]
                    desc_template = TEXTS["webhook_avatar_removed_desc"]
                    log_type = "webhook_avatar_removed"
                elif old_avatar is None:
                    # Avatar ajouté
                    color = WEBHOOK_COLORS["created"]
                    title = TEXTS["webhook_avatar_added_title"]
                    desc_template = TEXTS["webhook_avatar_added_desc"]
                    log_type = "webhook_avatar_added"
                else:
                    # Avatar modifié
                    color = WEBHOOK_COLORS["edited"]
                    title = TEXTS["webhook_avatar_updated_title"]
                    desc_template = TEXTS["webhook_avatar_updated_desc"]
                    log_type = "webhook_avatar_updated"
            elif channel_changed:
                # Déplacement de webhook
                color = WEBHOOK_COLORS["edited"]
                emoji = CUSTOM_EMOJIS["webhook_edited"]
                title = TEXTS["webhook_updated_title"]
                desc_template = TEXTS["webhook_moved_desc"]
                log_type = "webhook_update"
            else:
                # Modification classique (nom, etc.)
                color = WEBHOOK_COLORS["edited"]
                emoji = CUSTOM_EMOJIS["webhook_edited"]
                title = TEXTS["webhook_updated_title"]
                desc_template = TEXTS["webhook_updated_desc"]
                log_type = "webhook_update"

        embed = discord.Embed(color=color)
        embed.set_author(name=member.display_name, icon_url=member.display_avatar.url)
        embed.title = f'{emoji} **{title}**'
        embed.description = f'{desc_template.format(name=webhook_name)}'

        # Cas spécial : changement d'avatar uniquement
        if log_type.startswith("webhook_avatar"):
            # Avatar ajouté/modifié : afficher le nouvel avatar en thumbnail
            if new_avatar is not None:
                # new_avatar peut être un hash (string) ou un Asset
                avatar_url = str(new_avatar) if not hasattr(new_avatar, 'url') else new_avatar.url
                # Si c'est un hash, construire l'URL CDN
                if avatar_url and not avatar_url.startswith('http'):
                    ext = 'gif' if avatar_url.startswith('a_') else 'png'
                    avatar_url = f"https://cdn.discordapp.com/icons/{channel.guild.id}/{avatar_url}.{ext}?size=128"
                if avatar_url:
                    embed.set_thumbnail(url=avatar_url)
            else:
                # Avatar supprimé : afficher l'ancien avatar
                if old_avatar is not None:
                    avatar_url = str(old_avatar) if not hasattr(old_avatar, 'url') else old_avatar.url
                    if avatar_url and not avatar_url.startswith('http'):
                        ext = 'gif' if avatar_url.startswith('a_') else 'png'
                        avatar_url = f"https://cdn.discordapp.com/icons/{channel.guild.id}/{avatar_url}.{ext}?size=128"
                    if avatar_url:
                        embed.set_thumbnail(url=avatar_url)
        elif webhook_action == discord.AuditLogAction.webhook_update:
            # Modification classique : afficher nom et channel si modifiés
            if name_changed:
                old_name = (changes_by_key.get('name') or {}).get('old_value')
                new_name = (changes_by_key.get('name') or {}).get('new_value')
                embed.add_field(
                    name=TEXTS["webhook_name_field"],
                    value=f"`{old_name or TEXTS['none']}` **-->** `{new_name}`",
                    inline=False
                )

            if channel_changed:
                old_cid = (changes_by_key.get('channel_id') or {}).get('old_value')
                new_cid = (changes_by_key.get('channel_id') or {}).get('new_value')
                old_ch_display = f"<#{old_cid}>" if old_cid else f"`{TEXTS['none']}`"
                new_ch_display = f"<#{new_cid}>" if new_cid else f"`{TEXTS['none']}`"
                embed.add_field(
                    name=TEXTS["webhook_channel_field"],
                    value=f"{old_ch_display} **-->** {new_ch_display}",
                    inline=False
                )
            else:
                embed.add_field(name=TEXTS["webhook_channel_field"], value=channel.mention, inline=False)
        else:
            # Création / Suppression : afficher le channel où l'action a eu lieu
            embed.add_field(name=TEXTS["webhook_channel_field"], value=channel.mention, inline=False)

        embed.add_field(name=TEXTS["webhook_by_field"], value=member.mention, inline=False)
        embed.set_footer(text=self._footer(log_type, member.id))

        await log_channel.send(embed=embed)
