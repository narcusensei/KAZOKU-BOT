# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Logs membres : arrivées, départs, rôles membres, pseudos, timeout, boost."""

import asyncio
import json
import os
from datetime import datetime, timezone

import discord
from discord.ext import commands

from settings import (
    CUSTOM_EMOJIS, TEXTS, GUILD_ID, MEMBER_COLORS, SERVER_COLORS, MEMBERS_FILE, DATA_DIR,
    truncate_text, AUDIT_LOG_DELAY_DEFAULT,
)
from cogs.logs.core import _members_lock
from cogs.storage import load_json


class MembersMixin:
    """Mixin du cog Logs — voir cogs/logs/__init__.py pour le découpage."""

    @commands.Cog.listener()
    async def on_member_join(self, member):
        if member.guild.id != GUILD_ID:
            return
        channel = self._get_log_channel("member")
        if not channel:
            return

        if member.bot:
            await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
            moderator = await self._get_moderator_from_audit_log(
                member.guild, member.id, [discord.AuditLogAction.bot_add]
            )

            embed = discord.Embed(color=MEMBER_COLORS["bot_join"])
            embed.set_author(name=f"{member.global_name or member.name}", icon_url=member.display_avatar.url)
            embed.title = f'{CUSTOM_EMOJIS["bot_join"]} **{TEXTS["member_bot_join_title"]}**'
            embed.add_field(name=TEXTS["voice_information"], value=f"{member.mention} {TEXTS['member_bot_join_desc']} {moderator.mention if moderator else TEXTS['unknown']}", inline=False)
            embed.set_footer(text=self._footer("member_bot_join", member.id))
            await channel.send(embed=embed)
            return

        # Gestion des membres (lock + écriture atomique : joins simultanés sans perte)
        members_file = MEMBERS_FILE
        is_rejoin = False

        async with _members_lock:
            try:
                os.makedirs(DATA_DIR, exist_ok=True)
                # Fichier illisible : mis de côté plutôt que remplacé (cf. cogs/storage.py)
                members_data = load_json(members_file, dict, label="members.json", valid=lambda d: isinstance(d, dict))

                uid = str(member.id)
                if uid in members_data:
                    is_rejoin = True
                members_data[uid] = {
                    "name": member.name,
                    "last_join": datetime.now(timezone.utc).isoformat()
                }
                tmp = members_file + ".tmp"
                with open(tmp, 'w', encoding='utf-8') as f:
                    json.dump(members_data, f, indent=4, ensure_ascii=False)
                os.replace(tmp, members_file)
            except (IOError, ValueError):
                # UnicodeEncodeError (pseudos non-cp1252) hérite de ValueError
                pass

        embed = discord.Embed(color=MEMBER_COLORS["join"])
        embed.set_author(name=f"{member.global_name or member.name}", icon_url=member.display_avatar.url)
        embed.title = f'{CUSTOM_EMOJIS["member_join"]} **{TEXTS["member_join_title"]}**'
        embed.add_field(name=TEXTS["user_field"], value=f"{member.mention} {TEXTS['member_join_desc']}", inline=False)

        if not member.avatar:
            embed.add_field(name=TEXTS["member_no_avatar_warning"], value=f"```diff\n- {TEXTS['member_no_avatar']}\n```", inline=False)

        info = []
        if is_rejoin:
            info.append(f"+ {TEXTS['member_rejoin']}")
        if (datetime.now(timezone.utc) - member.created_at).days < 1:
            info.append(f"+ {TEXTS['member_new_account']}")
        if info:
            embed.add_field(name=TEXTS["info_field"], value="```diff\n" + "\n".join(info) + "\n```", inline=False)

        embed.add_field(name=TEXTS["member_account_created"], value=f"<t:{int(member.created_at.timestamp())}:F>", inline=False)
        embed.set_footer(text=self._footer("member_join", member.id))
        await channel.send(embed=embed)

    @commands.Cog.listener()
    async def on_member_remove(self, member):
        if member.guild.id != GUILD_ID:
            return
        channel = self._get_log_channel("member")
        if not channel:
            return

        if member.bot:
            await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
            moderator = await self._get_moderator_from_audit_log(
                member.guild, member.id,
                [discord.AuditLogAction.member_kick, discord.AuditLogAction.member_ban_add],
                time_window=60
            )

            embed = discord.Embed(color=MEMBER_COLORS["bot_leave"])
            embed.set_author(name=f"{member.global_name or member.name}", icon_url=member.display_avatar.url)
            embed.title = f'{CUSTOM_EMOJIS["bot_leave"]} **{TEXTS["member_bot_leave_title"]}**'
            embed.add_field(name=TEXTS["info_field"], value=f"{member.mention} retiré par {moderator.mention if moderator else TEXTS['unknown']}", inline=False)
            embed.set_footer(text=self._footer("member_bot_leave", member.id))
            await channel.send(embed=embed)
            return

        await asyncio.sleep(AUDIT_LOG_DELAY_DEFAULT)
        reason_leave = TEXTS["member_leave_normal_reason"]
        moderator = None

        # REST direct (le client interne de discord.py bloque sur ce bucket)
        for entry in await self._fetch_audit_rest(member.guild, limit=50):
            if entry['target_id'] != str(member.id) or entry['age'] >= 60:
                continue
            if entry['action_type'] == discord.AuditLogAction.kick.value:
                reason_leave = TEXTS["member_kick_reason"]
                moderator = entry['user']
                break
            if entry['action_type'] == discord.AuditLogAction.ban.value:
                reason_leave = TEXTS["member_ban_reason"]
                moderator = entry['user']
                break

        if reason_leave in [TEXTS["member_kick_reason"], TEXTS["member_ban_reason"]]:
            # Ignore si le bot est le modérateur (déjà loggé par le cog moderation)
            if not moderator or moderator.id != self.bot.user.id:
                await self.send_log_sanction_channel(reason_leave, member, moderator, TEXTS["manual_action"])

        embed = discord.Embed(color=MEMBER_COLORS["leave"])
        embed.set_author(name=f"{member.global_name or member.name}", icon_url=member.display_avatar.url)
        embed.title = f'{CUSTOM_EMOJIS["member_leave"]} **{TEXTS["member_leave_title"]}**'

        txt = f"{member.mention} a été **{reason_leave}** par {moderator.mention if moderator else TEXTS['system_fallback']}" if reason_leave != TEXTS["member_leave_normal_reason"] else f"{member.mention} {TEXTS['member_leave_desc']}"
        embed.add_field(name=TEXTS["user_field"], value=txt, inline=False)

        if member.joined_at:
            embed.add_field(name=TEXTS["member_joined_at"], value=f"<t:{int(member.joined_at.timestamp())}:R>", inline=False)

        roles = [r.mention for r in member.roles if not r.is_default()]
        if roles:
            embed.add_field(name=TEXTS["member_roles"], value=" ".join(roles[:10]), inline=False)

        embed.set_footer(text=self._footer("member_leave", member.id))
        await channel.send(embed=embed)

    @commands.Cog.listener()
    async def on_member_update(self, before, after):
        if after.guild.id != GUILD_ID:
            return
        channel = self._get_log_channel("member")
        if not channel:
            return

        if before.roles != after.roles:
            added = [r for r in after.roles if r not in before.roles and not r.is_default()]
            removed = [r for r in before.roles if r not in after.roles and not r.is_default()]

            # --- Détection boost (rôle premium_subscriber) ---
            premium_role = after.guild.premium_subscriber_role
            booster_added = premium_role and premium_role in added
            booster_removed = premium_role and premium_role in removed

            if booster_added or booster_removed:
                server_channel = self._get_log_channel("server")
                if server_channel:
                    if booster_added:
                        self._booster_cache[after.guild.id] = after
                        color = SERVER_COLORS["booster_add"]
                        field_name = TEXTS["boost_add_field"]
                        field_value = f"{after.mention} {TEXTS['boost_add_desc']}"
                    else:
                        self._booster_cache[after.guild.id] = after
                        color = SERVER_COLORS["booster_remove"]
                        field_name = TEXTS["boost_remove_field"]
                        field_value = f"{after.mention} {TEXTS['boost_remove_desc']}"

                    embed = discord.Embed(color=color)
                    embed.set_author(name=after.display_name, icon_url=after.display_avatar.url)
                    embed.title = f'{CUSTOM_EMOJIS["booster"]} **{TEXTS["booster_title"]}**'
                    embed.add_field(name=field_name, value=field_value, inline=False)
                    embed.set_footer(text=self._footer("booster_add" if booster_added else "booster_remove", after.id))
                    await server_channel.send(embed=embed)

                # Exclure le rôle booster du log rôle générique
                if premium_role:
                    added = [r for r in added if r.id != premium_role.id]
                    removed = [r for r in removed if r.id != premium_role.id]

            mod = await self._get_moderator_from_audit_log(
                after.guild, after.id, [discord.AuditLogAction.member_role_update]
            )

            # Si aucun modérateur trouvé via l'audit log, c'est probablement
            # l'utilisateur lui-même via un sélecteur de rôle (self-assign).
            by_member = mod or after

            if added:
                emoji = CUSTOM_EMOJIS["role_added"]
                desc_key = "member_role_add_one_desc" if len(added) == 1 else "member_role_add_many_desc"
                embed = discord.Embed(color=MEMBER_COLORS["role_add"])
                embed.set_author(name=after.display_name, icon_url=after.display_avatar.url)
                embed.title = f'{emoji} **{TEXTS["member_role_add_title"]}**'
                embed.description = f'{TEXTS[desc_key].format(user=after.mention)}'
                embed.add_field(name=TEXTS["member_role_field"], value=truncate_text(", ".join([r.mention for r in added]), 1000), inline=False)
                embed.add_field(name=TEXTS["member_by"], value=by_member.mention, inline=True)
                embed.set_footer(text=self._footer("member_role_add", after.id))
                await channel.send(embed=embed)

            if removed:
                emoji = CUSTOM_EMOJIS["role_removed"]
                desc_key = "member_role_remove_one_desc" if len(removed) == 1 else "member_role_remove_many_desc"
                embed = discord.Embed(color=MEMBER_COLORS["role_remove"])
                embed.set_author(name=after.display_name, icon_url=after.display_avatar.url)
                embed.title = f'{emoji} **{TEXTS["member_role_remove_title"]}**'
                embed.description = f'{TEXTS[desc_key].format(user=after.mention)}'
                embed.add_field(name=TEXTS["member_role_field"], value=truncate_text(", ".join([r.mention for r in removed]), 1000), inline=False)
                embed.add_field(name=TEXTS["member_by"], value=by_member.mention, inline=True)
                embed.set_footer(text=self._footer("member_role_remove", after.id))
                await channel.send(embed=embed)

        if before.nick != after.nick:
            mod = await self._get_moderator_from_audit_log(
                after.guild, after.id, [discord.AuditLogAction.member_update]
            )

            if mod and mod.id == after.id:
                mod = None

            embed = discord.Embed(title=f'{CUSTOM_EMOJIS["member_edited"]} **{TEXTS["member_nick_title"]}**', color=MEMBER_COLORS["nick_change"])
            embed.set_author(name=after.display_name, icon_url=after.display_avatar.url)
            embed.add_field(name=TEXTS["member_nick_old"], value=before.nick or TEXTS["member_no_nick"], inline=True)
            embed.add_field(name=TEXTS["member_nick_new"], value=after.nick or TEXTS["member_no_nick"], inline=True)
            if mod:
                embed.add_field(name=TEXTS["member_by"], value=mod.mention, inline=False)
            embed.set_footer(text=self._footer("member_nick_change", after.id))
            await channel.send(embed=embed)

        if before.timed_out_until != after.timed_out_until:
            mod = await self._get_moderator_from_audit_log(
                after.guild, after.id, [discord.AuditLogAction.member_update]
            )

            # Ignore si le bot est le modérateur (déjà loggé par le cog moderation)
            if mod and mod.id == self.bot.user.id:
                pass
            elif after.timed_out_until:
                dur = after.timed_out_until - datetime.now(timezone.utc)
                s = int(dur.total_seconds())
                d_str = f"{s//3600}h {(s%3600)//60}m"
                await self.send_log_sanction_channel("Mute", after, mod, TEXTS["member_timeout_manual"], d_str, after.timed_out_until)
            elif before.timed_out_until:
                await self.send_log_sanction_channel("Unmute", after, mod, TEXTS["member_timeout_removed"])
