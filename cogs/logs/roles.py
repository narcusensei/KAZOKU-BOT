# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Logs des rôles du serveur : création, suppression, icône, permissions."""

import asyncio

import discord
from discord.ext import commands

from cogs.logs.helpers import (
    _color_name_fr, _PERMISSION_EXCLUDED,
)
from settings import (
    CUSTOM_EMOJIS, TEXTS, GUILD_ID, ROLE_COLORS, truncate_text, AUDIT_LOG_DELAY_DEFAULT,
    PERMISSION_LABELS_FR, DANGEROUS_PERMISSIONS,
)


class RolesMixin:
    """Mixin du cog Logs — voir cogs/logs/__init__.py pour le découpage."""

    @commands.Cog.listener()
    async def on_guild_role_create(self, role):
        """Se déclenche quand un rôle est créé."""
        if not role.guild or role.guild.id != GUILD_ID:
            return

        log_channel = self._get_log_channel("roles")
        if not log_channel:
            return

        await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
        moderator = await self._get_moderator_from_audit_log(
            role.guild, role.id, [discord.AuditLogAction.role_create], limit=50
        )
        member = moderator or role.guild.me

        embed = discord.Embed(color=ROLE_COLORS["created"])
        embed.set_author(name=member.display_name, icon_url=member.display_avatar.url)
        embed.title = f'{CUSTOM_EMOJIS["role_created"]} **{TEXTS["role_created_title"]}**'
        embed.description = f'{TEXTS["role_created_desc"].format(name=role.name)}'
        embed.add_field(name=TEXTS["role_field"], value=f"`{role.name}`", inline=False)
        embed.add_field(name=TEXTS["member_by"], value=member.mention, inline=False)
        embed.set_footer(text=self._footer("role_create", member.id))
        await log_channel.send(embed=embed)

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role):
        """Se déclenche quand un rôle est supprimé."""
        if not role.guild or role.guild.id != GUILD_ID:
            return

        log_channel = self._get_log_channel("roles")
        if not log_channel:
            return

        await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
        moderator = await self._get_moderator_from_audit_log(
            role.guild, role.id, [discord.AuditLogAction.role_delete], limit=50
        )
        member = moderator or role.guild.me

        embed = discord.Embed(color=ROLE_COLORS["deleted"])
        embed.set_author(name=member.display_name, icon_url=member.display_avatar.url)
        embed.title = f'{CUSTOM_EMOJIS["role_deleted"]} **{TEXTS["role_deleted_title"]}**'
        embed.description = f'{TEXTS["role_deleted_desc"].format(name=role.name)}'
        embed.add_field(name=TEXTS["role_field"], value=f"`{role.name}`", inline=False)
        embed.add_field(name=TEXTS["member_by"], value=member.mention, inline=False)
        embed.set_footer(text=self._footer("role_delete", member.id))
        await log_channel.send(embed=embed)

    @commands.Cog.listener()
    async def on_guild_role_update(self, before, after):
        """Se déclenche quand un rôle est modifié."""
        if not after.guild or after.guild.id != GUILD_ID:
            return

        log_channel = self._get_log_channel("roles")
        if not log_channel:
            return

        # --- Cas spécial : changement d'icône (log dédié) ---
        before_icon = before.icon
        after_icon = after.icon
        icon_changed = str(before_icon) != str(after_icon)
        if icon_changed:
            await self._log_role_icon_change(before, after, before_icon, after_icon, log_channel)

        # --- Cas spécial : changement de permissions (log dédié) ---
        if before.permissions != after.permissions:
            await self._log_role_perms_change(before, after, log_channel)

        # --- Autres changements (nom, couleur, hoist, mentionable) ---
        changes = []

        # Changement de nom
        if before.name != after.name:
            changes.append((TEXTS["role_name_field"], f"`{before.name}` **-->** `{after.name}`"))

        # Changement de couleur
        if before.color != after.color:
            old_color = _color_name_fr(before.color.value)
            new_color = _color_name_fr(after.color.value)
            changes.append((TEXTS["role_color_field"], f"`{old_color}` **-->** `{new_color}`"))

        # Changement hoist (affiché séparément)
        if before.hoist != after.hoist:
            old_hoist = TEXTS["role_yes"] if before.hoist else TEXTS["role_no"]
            new_hoist = TEXTS["role_yes"] if after.hoist else TEXTS["role_no"]
            changes.append((TEXTS["role_hoist_field"], f"`{old_hoist}` **-->** `{new_hoist}`"))

        # Changement mentionable
        if before.mentionable != after.mentionable:
            old_ment = TEXTS["role_yes"] if before.mentionable else TEXTS["role_no"]
            new_ment = TEXTS["role_yes"] if after.mentionable else TEXTS["role_no"]
            changes.append((TEXTS["role_mentionable_field"], f"`{old_ment}` **-->** `{new_ment}`"))

        if not changes:
            return

        await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
        moderator = await self._get_moderator_from_audit_log(
            after.guild, after.id, [discord.AuditLogAction.role_update], limit=50
        )
        member = moderator or after.guild.me

        embed = discord.Embed(color=ROLE_COLORS["edited"])
        embed.set_author(name=member.display_name, icon_url=member.display_avatar.url)
        embed.title = f'{CUSTOM_EMOJIS["role_edited"]} **{TEXTS["role_edited_title"]}**'
        embed.description = f'{TEXTS["role_edited_desc"].format(name=after.name)}'

        for field_name, field_value in changes:
            embed.add_field(name=field_name, value=field_value, inline=False)

        embed.add_field(name=TEXTS["member_by"], value=member.mention, inline=False)
        embed.set_footer(text=self._footer("role_update", member.id))
        await log_channel.send(embed=embed)

    async def _log_role_icon_change(self, before, after, before_icon, after_icon, log_channel):
        """Génère un log dédié pour un changement d'icône de rôle."""
        await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
        moderator = await self._get_moderator_from_audit_log(
            after.guild, after.id, [discord.AuditLogAction.role_update], limit=50
        )
        member = moderator or after.guild.me

        # Déterminer le type de changement
        if after_icon is None:
            # Icône supprimée
            desc_template = TEXTS["role_icon_removed_desc"]
            log_type = "role_icon_removed"
            icon_to_show = before_icon  # afficher l'ancienne icône
        elif before_icon is None:
            # Icône ajoutée
            desc_template = TEXTS["role_icon_added_desc"]
            log_type = "role_icon_added"
            icon_to_show = after_icon
        else:
            # Icône modifiée
            desc_template = TEXTS["role_icon_updated_desc"]
            log_type = "role_icon_updated"
            icon_to_show = after_icon

        embed = discord.Embed(color=ROLE_COLORS["edited"])
        embed.set_author(name=member.display_name, icon_url=member.display_avatar.url)
        embed.title = f'{CUSTOM_EMOJIS["role_edited"]} **{TEXTS["role_icon_title"]}**'
        embed.description = f'{desc_template.format(role=after.mention)}'

        # Afficher l'icône concernée en thumbnail
        icon_url = str(icon_to_show) if icon_to_show else None
        if icon_url and icon_url.startswith('http'):
            embed.set_thumbnail(url=icon_url)

        embed.add_field(name=TEXTS["member_by"], value=member.mention, inline=False)
        embed.set_footer(text=self._footer(log_type, member.id))
        await log_channel.send(embed=embed)

    async def _log_role_perms_change(self, before, after, log_channel):
        """Génère un log dédié pour un changement de permissions de rôle."""
        await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
        moderator = await self._get_moderator_from_audit_log(
            after.guild, after.id, [discord.AuditLogAction.role_update], limit=50
        )
        member = moderator or after.guild.me

        # Comparer les permissions (booléens True/False) au format Ancien/Nouveau
        # En excluant les alias redondants (un seul nom par bit réel)
        old_lines = []
        new_lines = []
        dangerous_added = []  # permissions dangereuses passées à True
        for perm_name in discord.Permissions.VALID_FLAGS:
            if perm_name in _PERMISSION_EXCLUDED:
                continue
            old_val = getattr(before.permissions, perm_name, False)
            new_val = getattr(after.permissions, perm_name, False)
            if old_val == new_val:
                continue
            label = PERMISSION_LABELS_FR.get(perm_name, perm_name.replace('_', ' ').title())
            old_emoji = CUSTOM_EMOJIS["allow"] if old_val else CUSTOM_EMOJIS["deny"]
            new_emoji = CUSTOM_EMOJIS["allow"] if new_val else CUSTOM_EMOJIS["deny"]
            old_lines.append(f"{old_emoji} **{label}**")
            new_lines.append(f"{new_emoji} **{label}**")
            # Détecter les permissions dangereuses nouvellement accordées
            if new_val and not old_val and perm_name in DANGEROUS_PERMISSIONS:
                dangerous_added.append(label)

        embed = discord.Embed(color=ROLE_COLORS["edited"])
        embed.set_author(name=member.display_name, icon_url=member.display_avatar.url)
        embed.title = f'{CUSTOM_EMOJIS["role_permission_edited"]} **{TEXTS["role_perms_title"]}**'
        embed.description = f'{TEXTS["role_perms_desc"].format(role=after.mention)}'

        if old_lines:
            embed.add_field(name=TEXTS["channel_perm_old_field"], value=truncate_text("\n".join(old_lines), 1000), inline=False)
        if new_lines:
            embed.add_field(name=TEXTS["channel_perm_new_field"], value=truncate_text("\n".join(new_lines), 1000), inline=False)

        # Alerte DANGER si des permissions dangereuses ont été ajoutées
        if dangerous_added:
            danger_content = f"```diff\n- {TEXTS['role_perms_danger_desc']}\n" + "\n".join(f"- {p}" for p in dangerous_added) + "\n```"
            embed.add_field(name=TEXTS["role_perms_danger_title"], value=danger_content, inline=False)

        embed.add_field(name=TEXTS["member_by"], value=member.mention, inline=False)
        embed.set_footer(text=self._footer("role_perms", member.id))
        await log_channel.send(embed=embed)
