# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Logs des paramètres du serveur : nom, vérification, notifications, bannière, boost."""

import asyncio
import io
from types import SimpleNamespace

import discord
from discord.ext import commands

from cogs.logs.helpers import VERIFICATION_LEVEL_NAMES
from settings import (
    CUSTOM_EMOJIS, TEXTS, GUILD_ID, SERVER_COLORS, AUDIT_LOG_DELAY_LONG,
)


class ServerMixin:
    """Mixin du cog Logs — voir cogs/logs/__init__.py pour le découpage."""

    @commands.Cog.listener()
    async def on_guild_update(self, before, after):
        """Se déclenche quand les paramètres du serveur sont modifiés."""
        if after.id != GUILD_ID:
            return
        channel = self._get_log_channel("server")
        if not channel:
            return

        # Vérifier qu'au moins une propriété a changé
        changes = []

        if before.name != after.name:
            changes.append(("name", before.name, after.name))

        if before.verification_level != after.verification_level:
            changes.append(("verification", before.verification_level, after.verification_level))

        if before.explicit_content_filter != after.explicit_content_filter:
            changes.append(("content_filter", before.explicit_content_filter, after.explicit_content_filter))

        if before.default_notifications != after.default_notifications:
            changes.append(("notifications", before.default_notifications, after.default_notifications))

        if before.afk_timeout != after.afk_timeout:
            changes.append(("afk_timeout", before.afk_timeout, after.afk_timeout))

        if before.afk_channel != after.afk_channel:
            changes.append(("afk_channel", before.afk_channel, after.afk_channel))

        if before.system_channel != after.system_channel:
            changes.append(("system_channel", before.system_channel, after.system_channel))

        if before.system_channel_flags != after.system_channel_flags:
            changes.append(("system_channel_flags", before.system_channel_flags, after.system_channel_flags))

        if before.banner != after.banner:
            changes.append(("banner", before.banner, after.banner))

        if before.description != after.description:
            changes.append(("description", before.description, after.description))

        # --- Détection boost ---
        if before.premium_subscription_count != after.premium_subscription_count:
            boost_diff = after.premium_subscription_count - before.premium_subscription_count
            booster = self._booster_cache.pop(after.id, None)

            server_channel = self._get_log_channel("server")
            if server_channel:
                if boost_diff > 0:
                    color = SERVER_COLORS["boost_add"]
                    title = TEXTS["boost_add_title"]
                    emoji = CUSTOM_EMOJIS["boost_added"]
                    count_field = TEXTS["boost_count_added_field"]
                    count_val = boost_diff
                else:
                    color = SERVER_COLORS["boost_remove"]
                    title = TEXTS["boost_remove_title"]
                    emoji = CUSTOM_EMOJIS["boost_removed"]
                    count_field = TEXTS["boost_count_removed_field"]
                    count_val = abs(boost_diff)

                embed = discord.Embed(color=color)
                if booster:
                    embed.set_author(name=booster.display_name, icon_url=booster.display_avatar.url)
                embed.title = f'{emoji} **{title}**'
                embed.add_field(name=count_field, value=f"`{count_val}`", inline=False)
                embed.add_field(name=TEXTS["boost_level_field"], value=f"`{after.premium_tier}`", inline=True)
                embed.add_field(name=TEXTS["boost_total_field"], value=f"`{after.premium_subscription_count}`", inline=True)
                embed.set_footer(text=self._footer("boost_add" if boost_diff > 0 else "boost_remove", booster.id if booster else '?'))
                await server_channel.send(embed=embed)

        # Fallback audit log : Discord peut ne pas mettre à jour certains champs
        # (ex: default_notifications deprecated, afk_channel, system_channel)
        # dans le GUILD_UPDATE event, on vérifie via l'audit log
        detected_types = {ct for ct, _, _ in changes}
        fallback_types = {"notifications", "afk_channel", "system_channel"} - detected_types
        if fallback_types:
            await asyncio.sleep(AUDIT_LOG_DELAY_LONG)  # Attendre la création de l'entry audit log
            # REST direct (le client interne de discord.py bloque sur ce bucket — cf. CLAUDE.md)
            for entry in await self._fetch_audit_rest(after, limit=5):
                if entry['action_type'] != discord.AuditLogAction.guild_update.value:
                    continue
                if entry['age'] < 30:
                    raw_changes = {c.get('key'): c for c in entry['changes'] if c.get('key')}

                    def _old(key):
                        return (raw_changes.get(key) or {}).get('old_value')

                    def _new(key):
                        return (raw_changes.get(key) or {}).get('new_value')

                    def _ch(val):
                        # ID brut -> objet avec .mention pour le rendu (None = Aucune)
                        return SimpleNamespace(mention=f"<#{val}>") if val else None

                    if "notifications" in fallback_types:
                        before_notif, after_notif = _old('default_notifications'), _new('default_notifications')
                        if before_notif is not None and after_notif is not None and before_notif != after_notif:
                            changes.append(("notifications", before_notif, after_notif))
                    if "system_channel" in fallback_types:
                        before_sys, after_sys = _old('system_channel_id'), _new('system_channel_id')
                        if before_sys != after_sys:
                            changes.append(("system_channel", before_sys, after_sys))
                    if "afk_channel" in fallback_types:
                        before_afk, after_afk = _old('afk_channel_id'), _new('afk_channel_id')
                        if before_afk != after_afk:
                            changes.append(("afk_channel_fallback", _ch(before_afk), _ch(after_afk)))
                    break

        if not changes:
            return

        # Préparer l'ancienne bannière depuis le cache (CDN déjà supprimé)
        banner_file = None
        banner_filename = None
        for ct, old_v, new_v in changes:
            if ct == "banner" and old_v:
                cached_bytes = self._banner_cache.get(before.id)
                if cached_bytes:
                    ext = "gif" if old_v.is_animated() else "png"
                    banner_filename = f"old_banner.{ext}"
                    banner_file = discord.File(io.BytesIO(cached_bytes), filename=banner_filename)
                break

        moderator = await self._get_moderator_from_audit_log(
            after, None, [discord.AuditLogAction.guild_update]
        )

        mod_name = moderator.display_name if moderator else TEXTS["unknown"]
        mod_avatar = moderator.display_avatar.url if moderator else None

        embed = discord.Embed(color=SERVER_COLORS["edited"])
        embed.set_author(name=mod_name, icon_url=mod_avatar)
        embed.title = f'{CUSTOM_EMOJIS["server_edited"]} **{TEXTS["server_edited_title"]}**'

        for change_type, old_val, new_val in changes:
            if change_type == "name":
                embed.add_field(
                    name=TEXTS["server_name_field"],
                    value=f"`{old_val}` **-->** `{new_val}`",
                    inline=False
                )

            elif change_type == "description":
                embed.add_field(
                    name=TEXTS["server_description_field"],
                    value=new_val or f"`{TEXTS['none_value_f']}`",
                    inline=False
                )

            elif change_type == "verification":
                embed.add_field(
                    name=TEXTS["server_verification_field"],
                    value=VERIFICATION_LEVEL_NAMES.get(new_val, str(new_val)),
                    inline=False
                )

            elif change_type == "content_filter":
                filter_state = TEXTS["state_enabled"] if new_val != discord.ContentFilter.disabled else TEXTS["state_disabled"]
                embed.add_field(
                    name=TEXTS["server_content_filter_field"],
                    value=filter_state,
                    inline=False
                )

            elif change_type == "notifications":
                notif_state = (
                    f"`{TEXTS['server_notif_all']}`"
                    if new_val == discord.NotificationLevel.all_messages
                    else f"`{TEXTS['server_notif_mentions']}`"
                )
                embed.add_field(
                    name=TEXTS["server_notifications_field"],
                    value=notif_state,
                    inline=False
                )

            elif change_type == "afk_timeout" or change_type == "afk_channel":
                # Éviter les doublons si les deux changent en même temps
                already_afk = any(
                    f.name == TEXTS["server_afk_field"]
                    for f in embed.fields
                )
                if already_afk:
                    continue

                afk_lines = []
                if before.afk_timeout != after.afk_timeout:
                    old_fmt = f"{before.afk_timeout // 60} min" if before.afk_timeout < 3600 else f"{before.afk_timeout // 3600}h"
                    new_fmt = f"{after.afk_timeout // 60} min" if after.afk_timeout < 3600 else f"{after.afk_timeout // 3600}h"
                    afk_lines.append(f'{TEXTS["server_afk_timeout_change"]} | `{old_fmt}` **-->** `{new_fmt}`')

                if before.afk_channel != after.afk_channel:
                    old_ch = before.afk_channel.mention if before.afk_channel else f"`{TEXTS['none_value']}`"
                    new_ch = after.afk_channel.mention if after.afk_channel else f"`{TEXTS['none_value']}`"
                    afk_lines.append(f'{TEXTS["server_afk_channel_change"]} | {old_ch} **-->** {new_ch}')

                embed.add_field(
                    name=TEXTS["server_afk_field"],
                    value="\n".join(afk_lines),
                    inline=False
                )

            elif change_type == "system_channel" or change_type == "system_channel_flags":
                # Éviter les doublons si les deux changent en même temps
                already_sys = any(
                    f.name == TEXTS["server_system_channel_field"]
                    for f in embed.fields
                )
                if already_sys:
                    continue

                lines = []

                # Channel système (si modifié)
                if before.system_channel != after.system_channel:
                    old_ch = before.system_channel.mention if before.system_channel else f"`{TEXTS['none_value']}`"
                    new_ch = after.system_channel.mention if after.system_channel else f"`{TEXTS['none_value']}`"
                    lines.append(f'**{TEXTS["server_system_channel_change"]}** | {old_ch} **-->** {new_ch}')

                # Flags (uniquement ceux qui ont changé)
                if before.system_channel_flags != after.system_channel_flags:
                    flag_checks = [
                        ("join_notifications", TEXTS["server_system_flag_join_notif"]),
                        ("join_notification_replies", TEXTS["server_system_flag_join_reply"]),
                        ("premium_subscriptions", TEXTS["server_system_flag_premium"]),
                        ("guild_reminder_notifications", TEXTS["server_system_flag_reminder"]),
                    ]
                    for flag_attr, flag_label in flag_checks:
                        old_flag = getattr(before.system_channel_flags, flag_attr)
                        new_flag = getattr(after.system_channel_flags, flag_attr)
                        if old_flag != new_flag:
                            state = TEXTS["server_system_enabled"] if new_flag else TEXTS["server_system_disabled"]
                            lines.append(f'{flag_label} - `{state}`')

                embed.add_field(
                    name=TEXTS["server_system_channel_field"],
                    value="\n".join(lines),
                    inline=False
                )

            elif change_type == "afk_channel_fallback":
                old_ch = old_val.mention if old_val and hasattr(old_val, 'mention') else f"`{TEXTS['none_value']}`"
                new_ch = new_val.mention if new_val and hasattr(new_val, 'mention') else f"`{TEXTS['none_value']}`"
                embed.add_field(
                    name=TEXTS["server_afk_field"],
                    value=f'{TEXTS["server_afk_channel_change"]} | {old_ch} **-->** {new_ch}',
                    inline=False
                )

            elif change_type == "banner":
                if old_val and banner_file and banner_filename:
                    embed.set_thumbnail(url=f"attachment://{banner_filename}")
                if new_val:
                    embed.set_image(url=new_val.url)
                    if old_val:
                        embed.add_field(
                            name=TEXTS["server_banner_changed"],
                            value="",
                            inline=False
                        )
                    else:
                        embed.add_field(
                            name=TEXTS["server_banner_added"],
                            value="",
                            inline=False
                        )
                else:
                    embed.add_field(
                        name=TEXTS["server_banner_removed"],
                        value="",
                        inline=False
                    )

        embed.set_footer(text=self._footer("server_edited", moderator.id if moderator else '?'))
        if banner_file:
            await channel.send(embed=embed, file=banner_file)
        else:
            await channel.send(embed=embed)

        # Mettre à jour le cache de la bannière
        has_banner_change = any(ct == "banner" for ct, _, _ in changes)
        if has_banner_change:
            after_banner = after.banner
            if after_banner:
                try:
                    self._banner_cache[after.id] = await after_banner.read()
                except Exception:
                    self._banner_cache.pop(after.id, None)
            else:
                self._banner_cache.pop(after.id, None)
