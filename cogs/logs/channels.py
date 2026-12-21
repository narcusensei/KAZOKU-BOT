# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Logs de salons et catégories : création, suppression, propriétés, permissions."""

import asyncio

import discord
from discord.ext import commands

from cogs.logs.helpers import (
    format_slowmode, format_archive, get_channel_log_title,
)
from settings import (
    CUSTOM_EMOJIS, TEXTS, GUILD_ID, CHANNEL_COLORS, truncate_text, AUDIT_LOG_DELAY_DEFAULT,
    PERMISSION_LABELS_FR,
)


class ChannelsMixin:
    """Mixin du cog Logs — voir cogs/logs/__init__.py pour le découpage."""

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel):
        """Se déclenche quand un channel est créé."""
        if not channel.guild or channel.guild.id != GUILD_ID:
            return

        log_channel = self._get_log_channel("channel")
        if not log_channel:
            return

        await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
        moderator = await self._get_moderator_from_audit_log(
            channel.guild, channel.id, [discord.AuditLogAction.channel_create], limit=50
        )

        member = moderator or channel.guild.me
        is_category = isinstance(channel, discord.CategoryChannel)

        embed = discord.Embed(color=CHANNEL_COLORS["created"])
        embed.set_author(name=member.display_name, icon_url=member.display_avatar.url)
        embed.title = f'{CUSTOM_EMOJIS["channel_created"]} **{get_channel_log_title(channel, "created")}**'

        # Description : mention du channel + admin (+ catégorie parente si applicable)
        if is_category:
            channel_display = f"`{channel.name}`"
            desc = TEXTS["category_created_desc"].format(channel=channel_display, moderator=member.mention)
        else:
            channel_display = channel.mention
            desc = TEXTS["channel_created_desc"].format(channel=channel_display, moderator=member.mention)
            if channel.category:
                desc += TEXTS["channel_created_in_category"].format(category=channel.category.mention)
        embed.add_field(name=TEXTS["voice_information"], value=desc, inline=False)

        embed.set_footer(text=self._footer("channel_create", member.id))
        await log_channel.send(embed=embed)

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel):
        """Se déclenche quand un channel est supprimé."""
        if not channel.guild or channel.guild.id != GUILD_ID:
            return

        log_channel = self._get_log_channel("channel")
        if not log_channel:
            return

        await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
        moderator = await self._get_moderator_from_audit_log(
            channel.guild, channel.id, [discord.AuditLogAction.channel_delete], limit=50
        )

        member = moderator or channel.guild.me
        is_category = isinstance(channel, discord.CategoryChannel)
        # Channel supprimé : la mention afficherait #deleted-channel, on utilise le nom
        channel_display = f"`{channel.name}`"
        category_display = channel.category.name if channel.category else None

        embed = discord.Embed(color=CHANNEL_COLORS["deleted"])
        embed.set_author(name=member.display_name, icon_url=member.display_avatar.url)
        embed.title = f'{CUSTOM_EMOJIS["channel_deleted"]} **{get_channel_log_title(channel, "deleted")}**'

        if is_category:
            desc = TEXTS["category_deleted_desc"].format(channel=channel_display, moderator=member.mention)
        else:
            desc = TEXTS["channel_deleted_desc"].format(channel=channel_display, moderator=member.mention)
            if category_display:
                desc += TEXTS["channel_deleted_in_category"].format(category=category_display)
        embed.add_field(name=TEXTS["voice_information"], value=desc, inline=False)

        embed.set_footer(text=self._footer("channel_delete", member.id))
        await log_channel.send(embed=embed)

    @commands.Cog.listener()
    async def on_guild_channel_update(self, before, after):
        """Se déclenche quand un channel est modifié (propriétés et/ou permissions)."""
        if not after.guild or after.guild.id != GUILD_ID:
            return

        log_channel = self._get_log_channel("channel")
        if not log_channel:
            return

        # --- 1. Changements de propriétés (nom, description, mode lent, etc.) ---
        prop_changes = self._collect_channel_prop_changes(before, after)
        if prop_changes:
            await self._log_channel_props_change(before, after, prop_changes, log_channel)

        # --- 2. Changements d'overwrites (permissions) ---
        if before.overwrites == after.overwrites:
            return

        # Identifier les cibles (roles/members) dont les overwrites ont changé.
        before_ow = {t.id: ow for t, ow in before.overwrites.items()}
        after_ow = {t.id: (t, ow) for t, ow in after.overwrites.items()}

        changes = []  # [(action_key, target, old_ow, new_ow)]
        for target_id, (target, new_overwrite) in after_ow.items():
            if target_id not in before_ow:
                # Nouvel overwrite -> permission créée
                changes.append(("created", target, None, new_overwrite))
            elif before_ow[target_id] != new_overwrite:
                # Overwrite existant modifié -> permission mise à jour
                changes.append(("updated", target, before_ow[target_id], new_overwrite))
        for target_id, old_overwrite in before_ow.items():
            if target_id not in after_ow:
                # Overwrite supprimé -> permission retirée
                # On reconstruit un pseudo-target depuis l'id (déjà supprimé du cache)
                target = after.guild.get_role(target_id) or after.guild.get_member(target_id) or target_id
                changes.append(("deleted", target, old_overwrite, None))

        if not changes:
            return

        # Récupérer les entries audit log overwrite récentes pour identifier modérateur + cible.
        # REST direct (le client interne de discord.py bloque sur ce bucket — cf. CLAUDE.md).
        await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
        overwrite_actions = (
            discord.AuditLogAction.overwrite_create.value,
            discord.AuditLogAction.overwrite_update.value,
            discord.AuditLogAction.overwrite_delete.value,
        )
        audit_entries = []  # [{action, user, extra_id}]
        for entry in await self._fetch_audit_rest(after.guild, limit=50):
            if entry['action_type'] not in overwrite_actions:
                continue
            if entry['target_id'] != str(after.id):
                continue
            if entry['age'] < 120:
                audit_entries.append({
                    'action': entry['action_type'],
                    'user': entry['user'],
                    'extra_id': entry['options_id'],
                })

        for action_key, target, old_ow, new_ow in changes:
            # Le target peut être un Role, un Member, un Object ou un int (id brute)
            target_id = target if isinstance(target, int) else target.id
            # Cas spécial : le rôle @everyone (rôle par défaut du serveur).
            # role.mention retourne <@&{id}> mais Discord le rend en ajoutant "@" + "@everyone"
            # (car le nom interne du rôle est "@everyone"), ce qui donne "@@everyone".
            # Solution : utiliser role.name qui vaut déjà "@everyone" (avec un seul @).
            if isinstance(target, discord.Role) and target.is_default():
                target_mention = target.name  # "@everyone"
            else:
                target_mention = getattr(target, 'mention', f"<@&{target_id}>")

            # Associer l'entry audit log correspondante (par extra_id == target_id)
            moderator = None
            for ae in audit_entries:
                if ae['extra_id'] == target_id:
                    moderator = ae['user']
                    break
            # Fallback : premier modérateur trouvé si pas de match précis
            if not moderator and audit_entries:
                moderator = audit_entries[0]['user']

            member = moderator or after.guild.me

            # Emoji + couleur + titre selon l'action
            if action_key == "created":
                color = CHANNEL_COLORS["permission_created"]
                emoji = CUSTOM_EMOJIS["channel_permission_created"]
                title = TEXTS["channel_perm_created_title"]
                log_type = "channel_permission_create"
            elif action_key == "deleted":
                color = CHANNEL_COLORS["permission_deleted"]
                emoji = CUSTOM_EMOJIS["channel_permission_deleted"]
                title = TEXTS["channel_perm_deleted_title"]
                log_type = "channel_permission_delete"
            else:
                color = CHANNEL_COLORS["permission_edited"]
                emoji = CUSTOM_EMOJIS["channel_permission_edited"]
                title = TEXTS["channel_perm_updated_title"]
                log_type = "channel_permission_update"

            # Nom du channel : "de la catégorie `name`" ou "du channel #mention"
            if isinstance(after, discord.CategoryChannel):
                channel_text = f"de la catégorie `{after.name}`"
            else:
                channel_text = f"du channel {after.mention}"

            embed = discord.Embed(color=color)
            embed.set_author(name=member.display_name, icon_url=member.display_avatar.url)
            embed.title = f'{emoji} **{title}**'
            embed.description = f'{member.mention} a modifié les permissions {channel_text} {TEXTS["channel_perm_for_role"]} {target_mention}'

            # Afficher les permissions old / new (uniquement les différences)
            if action_key == "created":
                # Nouvel overwrite : tout est nouveau, afficher la nouvelle version
                perm_lines = self._format_perms(new_ow)
                embed.add_field(name=TEXTS["channel_perm_new_field"], value=perm_lines, inline=False)
            elif action_key == "deleted":
                # Overwrite supprimé : afficher l'ancienne version
                perm_lines = self._format_perms(old_ow)
                embed.add_field(name=TEXTS["channel_perm_old_field"], value=perm_lines, inline=False)
            else:
                # Update : comparer old/new et n'afficher QUE les permissions modifiées
                old_lines, new_lines = self._format_perms_diff(old_ow, new_ow)
                if old_lines:
                    embed.add_field(name=TEXTS["channel_perm_old_field"], value=old_lines, inline=False)
                if new_lines:
                    embed.add_field(name=TEXTS["channel_perm_new_field"], value=new_lines, inline=False)

            embed.set_footer(text=self._footer(log_type, member.id))
            await log_channel.send(embed=embed)

    def _collect_channel_prop_changes(self, before, after) -> list:
        """Détecte les changements de propriétés d'un channel (nom, description, etc.).

        Retourne une liste de tuples (label, valeur_avant --> valeur_après).
        Seuls les champs réellement modifiés sont inclus.
        """
        changes = []

        # Nom (tous types de channel)
        if before.name != after.name:
            changes.append((TEXTS["channel_prop_name"], f"`{before.name}` **-->** `{after.name}`"))

        # Description / topic (texte, forum, stage — ABSENT des vocaux et catégories :
        # AttributeError si accès direct, qui tuerait tout le listener)
        old_topic = getattr(before, 'topic', None) or ""
        new_topic = getattr(after, 'topic', None) or ""
        if old_topic != new_topic:
            old_display = truncate_text(old_topic, 200) if old_topic else TEXTS["none"]
            new_display = truncate_text(new_topic, 200) if new_topic else TEXTS["none"]
            changes.append((TEXTS["channel_prop_topic"], f"`{old_display}` **-->** `{new_display}`"))

        # Mode lent (texte, vocal, forum)
        old_slow = getattr(before, 'slowmode_delay', 0)
        new_slow = getattr(after, 'slowmode_delay', 0)
        if old_slow != new_slow:
            changes.append((TEXTS["channel_prop_slowmode"], f"`{format_slowmode(old_slow)}` **-->** `{format_slowmode(new_slow)}`"))

        # Masquer après une période d'inactivité / auto-archive (texte, forum)
        old_archive = getattr(before, 'default_auto_archive_duration', None)
        new_archive = getattr(after, 'default_auto_archive_duration', None)
        if old_archive is not None and new_archive is not None and old_archive != new_archive:
            changes.append((TEXTS["channel_prop_archive"], f"`{format_archive(old_archive)}` **-->** `{format_archive(new_archive)}`"))

        # Catégorie parente (déplacement du channel)
        if before.category_id != after.category_id:
            old_cat = before.category.mention if before.category else f"`{TEXTS['channel_no_category']}`"
            new_cat = after.category.mention if after.category else f"`{TEXTS['channel_no_category']}`"
            changes.append((TEXTS["channel_prop_category"], f"{old_cat} **-->** {new_cat}"))

        # NSFW (texte uniquement)
        if getattr(before, 'nsfw', False) != getattr(after, 'nsfw', False):
            old_nsfw = TEXTS["role_yes"] if getattr(before, 'nsfw', False) else TEXTS["role_no"]
            new_nsfw = TEXTS["role_yes"] if getattr(after, 'nsfw', False) else TEXTS["role_no"]
            changes.append((TEXTS["channel_prop_nsfw"], f"`{old_nsfw}` **-->** `{new_nsfw}`"))

        # Débit audio (vocal uniquement)
        old_bitrate = getattr(before, 'bitrate', None)
        new_bitrate = getattr(after, 'bitrate', None)
        if old_bitrate and new_bitrate and old_bitrate != new_bitrate:
            changes.append((TEXTS["channel_prop_bitrate"], f"`{old_bitrate // 1000} kbps` **-->** `{new_bitrate // 1000} kbps`"))

        # Limite utilisateurs (vocal uniquement, 0 = illimité)
        old_limit = getattr(before, 'user_limit', None)
        new_limit = getattr(after, 'user_limit', None)
        if old_limit is not None and new_limit is not None and old_limit != new_limit:
            old_l = str(old_limit) if old_limit else TEXTS["channel_unlimited"]
            new_l = str(new_limit) if new_limit else TEXTS["channel_unlimited"]
            changes.append((TEXTS["channel_prop_userlimit"], f"`{old_l}` **-->** `{new_l}`"))

        return changes

    async def _log_channel_props_change(self, before, after, changes, log_channel):
        """Génère un log pour les changements de propriétés d'un channel."""
        await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
        moderator = await self._get_moderator_from_audit_log(
            after.guild, after.id, [discord.AuditLogAction.channel_update], limit=50
        )
        member = moderator or after.guild.me

        is_category = isinstance(after, discord.CategoryChannel)
        channel_display = f"`{after.name}`" if is_category else after.mention
        desc_template = TEXTS["category_edited_desc"] if is_category else TEXTS["channel_edited_desc"]

        embed = discord.Embed(color=CHANNEL_COLORS["edited"])
        embed.set_author(name=member.display_name, icon_url=member.display_avatar.url)
        embed.title = f'{CUSTOM_EMOJIS["channel_edited"]} **{get_channel_log_title(after, "edited")}**'
        embed.description = f'{desc_template.format(channel=channel_display)}'

        for field_name, field_value in changes:
            embed.add_field(name=field_name, value=field_value, inline=False)

        embed.add_field(name=TEXTS["member_by"], value=member.mention, inline=False)
        embed.set_footer(text=self._footer("channel_edit", member.id))
        await log_channel.send(embed=embed)

    def _perm_label_fr(self, perm_name) -> str:
        """Retourne le label français d'une permission."""
        return PERMISSION_LABELS_FR.get(perm_name, perm_name.replace('_', ' ').title())

    def _perm_emoji(self, val) -> str:
        """Retourne l'emoji correspondant à l'état d'une permission."""
        if val is True:
            return CUSTOM_EMOJIS["allow"]
        elif val is False:
            return CUSTOM_EMOJIS["deny"]
        return CUSTOM_EMOJIS["neutral"]

    def _format_perms(self, overwrite) -> str:
        """Formate un PermissionOverwrite en liste lisible avec emojis allow/deny (FR).

        Borné à 1000 caractères (limite Discord : 1024 par field).
        """
        if overwrite is None:
            return TEXTS["none"]
        lines = []
        for perm_name in discord.PermissionOverwrite.VALID_NAMES:
            val = getattr(overwrite, perm_name, None)
            if val is True or val is False:
                lines.append(f'{self._perm_emoji(val)} **{self._perm_label_fr(perm_name)}**')
        return truncate_text("\n".join(lines), 1000) if lines else TEXTS["none"]

    def _format_perms_diff(self, old_ow, new_ow) -> tuple:
        """Compare deux PermissionOverwrite et retourne (lignes_old, lignes_new).

        N'inclut QUE les permissions dont la valeur a changé entre old et new.
        Borné à 1000 caractères par liste (limite Discord).
        """
        old_lines = []
        new_lines = []
        for perm_name in discord.PermissionOverwrite.VALID_NAMES:
            old_val = getattr(old_ow, perm_name, None) if old_ow else None
            new_val = getattr(new_ow, perm_name, None) if new_ow else None
            if old_val != new_val:
                old_lines.append(f'{self._perm_emoji(old_val)} **{self._perm_label_fr(perm_name)}**')
                new_lines.append(f'{self._perm_emoji(new_val)} **{self._perm_label_fr(perm_name)}**')
        return (
            truncate_text("\n".join(old_lines), 1000) if old_lines else TEXTS["none"],
            truncate_text("\n".join(new_lines), 1000) if new_lines else TEXTS["none"],
        )
