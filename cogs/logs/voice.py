# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Logs vocaux : connexions, déplacements, mute/deafen, caméra, stream, statut de salon."""

import asyncio
from datetime import datetime, timezone

import discord
from discord.ext import commands

from cogs.logs.helpers import (
    VOICE_EMOJIS_MAP, get_voice_state_status, get_channel_type, VOICE_LOG_TYPES,
)
from settings import (
    CUSTOM_EMOJIS, TEXTS, GUILD_ID, VOICE_COLORS, DEFAULT_COLOR, AUDIT_LOG_DELAY_SHORT,
)


class VoiceMixin:
    """Mixin du cog Logs — voir cogs/logs/__init__.py pour le découpage."""

    def _create_voice_embed(self, member, action_type, voice_channel=None, voice_state=None, channel_before=None, channel_after=None, moved_by=None, action_by=None):
        """Crée un embed pour les événements vocaux."""
        color = VOICE_COLORS.get(action_type, DEFAULT_COLOR)
        emoji = VOICE_EMOJIS_MAP.get(action_type, CUSTOM_EMOJIS["voc_join"])

        embed = discord.Embed(color=color)

        # Author avec l'avatar
        embed.set_author(name=member.display_name, icon_url=member.display_avatar.url)

        # Utiliser voice_state si fourni, sinon member.voice
        vs = voice_state if voice_state is not None else member.voice
        # État actuel complet calculé une seule fois
        status = get_voice_state_status(vs)

        # Description principale avec état actuel complet
        if action_type == "stream_start":
            embed.title = f"{emoji} **{TEXTS['voice_stream_start_title']}** | {status}"
            embed.add_field(name=TEXTS["voice_information"], value=f"{member.mention} {TEXTS['voice_stream_start_desc']}", inline=False)
        elif action_type == "stream_end":
            embed.title = f"{emoji} **{TEXTS['voice_stream_end_title']}** | {status}"
            embed.add_field(name=TEXTS["voice_information"], value=f"{member.mention} {TEXTS['voice_stream_end_desc']}", inline=False)
        elif action_type == "join":
            embed.title = f"{emoji} **{TEXTS['voice_join_title']}** | {status}"
            embed.add_field(name=TEXTS["voice_information"], value=f"{member.mention} {TEXTS['voice_join_desc']}", inline=False)
        elif action_type == "leave":
            embed.title = f"{emoji} **{TEXTS['voice_leave_title']}** | {status}"
            if action_by:
                embed.add_field(name=TEXTS["voice_information"], value=f"{member.mention} {TEXTS['voice_kicked_desc']}", inline=False)
            else:
                embed.add_field(name=TEXTS["voice_information"], value=f"{member.mention} {TEXTS['voice_leave_desc']}", inline=False)
        elif action_type == "mute":
            embed.title = f"{emoji} **{TEXTS['voice_mute_title']}** | {status}"
            if action_by:
                embed.add_field(name=TEXTS["voice_information"], value=f"{member.mention} {TEXTS['voice_mute_server_desc']}", inline=False)
            else:
                embed.add_field(name=TEXTS["voice_information"], value=f"{member.mention} {TEXTS['voice_mute_self_desc']}", inline=False)
        elif action_type == "unmute":
            embed.title = f"{emoji} **{TEXTS['voice_unmute_title']}** | {status}"
            if action_by:
                embed.add_field(name=TEXTS["voice_information"], value=f"{member.mention} {TEXTS['voice_unmute_server_desc']}", inline=False)
            else:
                embed.add_field(name=TEXTS["voice_information"], value=f"{member.mention} {TEXTS['voice_unmute_self_desc']}", inline=False)
        elif action_type == "deafen":
            embed.title = f"{emoji} **{TEXTS['voice_deafen_title']}** | {status}"
            if action_by:
                embed.add_field(name=TEXTS["voice_information"], value=f"{member.mention} {TEXTS['voice_deafen_server_desc']}", inline=False)
            else:
                embed.add_field(name=TEXTS["voice_information"], value=f"{member.mention} {TEXTS['voice_deafen_self_desc']}", inline=False)
        elif action_type == "undeafen":
            embed.title = f"{emoji} **{TEXTS['voice_undeafen_title']}** | {status}"
            if action_by:
                embed.add_field(name=TEXTS["voice_information"], value=f"{member.mention} {TEXTS['voice_undeafen_server_desc']}", inline=False)
            else:
                embed.add_field(name=TEXTS["voice_information"], value=f"{member.mention} {TEXTS['voice_undeafen_self_desc']}", inline=False)
        elif action_type == "video":
            embed.title = f"{emoji} **{TEXTS['voice_video_on_title']}** | {status}"
            embed.add_field(name=TEXTS["voice_information"], value=f"{member.mention} {TEXTS['voice_video_on_desc']}", inline=False)
        elif action_type == "no_video":
            embed.title = f"{emoji} **{TEXTS['voice_video_off_title']}** | {status}"
            embed.add_field(name=TEXTS["voice_information"], value=f"{member.mention} {TEXTS['voice_video_off_desc']}", inline=False)
        elif action_type == "move":
            channel_before_type = get_channel_type(channel_before) if channel_before else TEXTS["unknown"]
            channel_after_type = get_channel_type(channel_after) if channel_after else TEXTS["unknown"]
            embed.title = f"{emoji} **{TEXTS['voice_move_title']}** | {status}"
            embed.add_field(name=TEXTS["voice_information"], value=f"{member.mention} {TEXTS['voice_move_desc']} {channel_before.mention if channel_before else TEXTS['unknown']} ({channel_before_type}) {TEXTS['voice_move_to']} {channel_after.mention if channel_after else TEXTS['unknown']} ({channel_after_type})", inline=False)
            if moved_by:
                embed.add_field(name=TEXTS["voice_moved_by"], value=moved_by.mention, inline=False)

        # Channel info (sauf pour les moves, déjà dans le champ Information)
        if action_type != "move":
            if voice_channel:
                channel_type = get_channel_type(voice_channel)
                embed.add_field(name=TEXTS["voice_channel"], value=f"{voice_channel.mention} ({channel_type})", inline=False)
            elif vs and vs.channel:
                channel_type = get_channel_type(vs.channel)
                embed.add_field(name=TEXTS["voice_channel"], value=f"{vs.channel.mention} ({channel_type})", inline=False)

        # Action par (après Channel) - admin qui a effectué l'action
        if action_by:
            labels = {
                "leave": TEXTS["voice_disconnected_by"],
                "mute": TEXTS["voice_muted_by"],
                "unmute": TEXTS["voice_unmuted_by"],
                "deafen": TEXTS["voice_deafened_by"],
                "undeafen": TEXTS["voice_undeafened_by"],
            }
            label = labels.get(action_type, TEXTS["voice_action_by"])
            embed.add_field(name=label, value=action_by.mention, inline=False)

        # Footer : log_type dépend de l'action et de la variante self/server (action_by)
        if action_type in ("mute", "unmute", "deafen", "undeafen"):
            log_type = f"voice_{action_type}_{'server' if action_by else 'self'}"
        elif action_type == "leave" and action_by:
            log_type = "voice_kick"
        else:
            log_type = VOICE_LOG_TYPES.get(action_type, "voice_join")
        embed.set_footer(text=self._footer(log_type, member.id))

        return embed

    async def _process_move(self, member, channel_before, channel_after, voice_state, guild, log_channel):
        """Traite un déplacement vocal.

        Discord cumule les moves en une seule audit log entry (ex: "X moved 3 users to Channel").
        Le created_at de l'entry reste celui du PREMIER move de la cumulation.
        Strategy:
        1. Cache temps réel: match par proximité de timestamp (pour différencier les admins)
        2. API fallback: entry member_move la plus récente avec age < 120s
           (gère le cumul car l'entry reste valide pendant toute la session de cumulation)
        """
        moderator = None
        move_time = datetime.now(timezone.utc)

        for delay in [0.1, 0.3, 0.5, 1.0, 1.5, 2.0, 3.0, 5.0]:
            await asyncio.sleep(delay)

            async with self.move_lock:
                # 1. Cache temps réel (pour différencier les admins)
                best_diff = float('inf')
                best_mod = None
                for data in self.move_audit_cache.values():
                    diff = abs((data['created_at'] - move_time).total_seconds())
                    if diff < best_diff:
                        best_diff = diff
                        best_mod = data['moderator']

                if best_mod and best_diff < 10:
                    moderator = best_mod
                    break

                # 2. API: entry member_move la plus récente (< 120s)
                # Discord cumule les moves: l'entry reste valide tant que le cumul continue
                # (REST direct — cf. CLAUDE.md)
                moderator = await self._get_moderator_from_audit_log(
                    guild, None, [discord.AuditLogAction.member_move], time_window=120, limit=10
                )

            if moderator:
                break

        embed = self._create_voice_embed(
            member, "move",
            voice_channel=channel_after, voice_state=voice_state,
            channel_before=channel_before, channel_after=channel_after,
            moved_by=moderator
        )
        await log_channel.send(embed=embed)

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        """Se déclenche lors d'un changement d'état vocal."""
        if member.guild.id != GUILD_ID:
            return
        log_channel = self._get_log_channel("voice")
        if not log_channel:
            return

        # Ignorer les bots
        if member.bot:
            return

        current_time = datetime.now(timezone.utc)
        MOVE_TIMEOUT = 2

        # Connexion à un channel vocal
        if before.channel is None and after.channel is not None:
            # Annuler la tâche de leave en attente si elle existe
            if member.id in self.pending_leave_logs:
                self.pending_leave_logs[member.id].cancel()
                del self.pending_leave_logs[member.id]

            # Vérifier si c'est un déplacement (leave + join rapide)
            if member.id in self.voice_move_cache:
                move_data = self.voice_move_cache[member.id]
                del self.voice_move_cache[member.id]

                if (current_time - move_data["time"]).total_seconds() < MOVE_TIMEOUT:
                    asyncio.create_task(self._process_move(
                        member, move_data["channel"], after.channel, after,
                        member.guild, log_channel
                    ))
                    return

            # Connexion normale
            embed = self._create_voice_embed(member, "join", after.channel)
            await log_channel.send(embed=embed)
            return

        # Déconnexion d'un channel vocal
        if before.channel is not None and after.channel is None:
            # Si le membre était intervenant dans un stage, log "speaker_removed"
            if isinstance(before.channel, discord.StageChannel) and not before.suppress:
                stage_channel = self._get_log_channel("stage")
                if stage_channel:
                    embed = self._create_stage_embed(member, "speaker_removed", before.channel)
                    await stage_channel.send(embed=embed)

            self.voice_move_cache[member.id] = {
                "channel": before.channel,
                "time": current_time
            }

            async def log_leave_after_delay(m=member, b=before, lc=log_channel):
                try:
                    await asyncio.sleep(MOVE_TIMEOUT)
                    if m.id in self.voice_move_cache:
                        del self.voice_move_cache[m.id]
                        if m.id in self.pending_leave_logs:
                            del self.pending_leave_logs[m.id]

                        # Vérifier si c'est une déconnexion forcée (admin)
                        disconnected_by = None
                        leave_time = datetime.now(timezone.utc)

                        for delay in [0, 0.5, 1.0, 1.5, 2.0]:
                            await asyncio.sleep(delay)
                            # Chercher l'entry member_disconnect la plus proche du leave
                            best_diff = float('inf')
                            best_mod = None
                            best_key = None
                            for key, data in self.disconnect_cache.items():
                                diff = abs((data['created_at'] - leave_time).total_seconds())
                                if diff < best_diff:
                                    best_diff = diff
                                    best_mod = data['moderator']
                                    best_key = key

                            if best_mod and best_diff < 10:
                                disconnected_by = best_mod
                                del self.disconnect_cache[best_key]
                                break

                        # Fallback API si pas trouvé via le cache (REST direct)
                        if not disconnected_by:
                            disconnected_by = await self._get_moderator_from_audit_log(
                                m.guild, None, [discord.AuditLogAction.member_disconnect],
                                time_window=15, limit=5
                            )

                        embed = self._create_voice_embed(m, "leave", voice_state=b, action_by=disconnected_by)
                        await lc.send(embed=embed)
                except asyncio.CancelledError:
                    pass

            task = asyncio.create_task(log_leave_after_delay())
            self.pending_leave_logs[member.id] = task
            return

        # Déplacement direct (quand le channel change dans le même événement)
        if before.channel is not None and after.channel is not None and before.channel.id != after.channel.id:
            asyncio.create_task(self._process_move(
                member, before.channel, after.channel, after,
                member.guild, log_channel
            ))
            return

        # Stream lancé
        if not before.self_stream and after.self_stream:
            voice_channel = after.channel or before.channel
            embed = self._create_voice_embed(member, "stream_start", voice_channel)
            await log_channel.send(embed=embed)
            return

        # Stream terminé
        if before.self_stream and not after.self_stream:
            embed = self._create_voice_embed(member, "stream_end")
            await log_channel.send(embed=embed)
            return

        # --- GESTION DES CONFÉRENCIERS (STAGE CHANNEL) ---
        current_channel = after.channel or before.channel
        if current_channel and isinstance(current_channel, discord.StageChannel):
            suppress_changed = before.suppress != after.suppress
            hand_cleared = (
                before.requested_to_speak_at is not None
                and after.requested_to_speak_at is None
            )

            # Étape 1 : Admin invite (main levée effacée, suppress inchangé)
            if hand_cleared and not suppress_changed:
                stage_channel = self._get_log_channel("stage")
                if stage_channel:
                    embed = self._create_stage_embed(member, "speaker_added", current_channel, invited_member=member)
                    await stage_channel.send(embed=embed)
                    return

            # Étape 2 : Suppress change
            if suppress_changed:
                stage_channel = self._get_log_channel("stage")
                if stage_channel:
                    if before.suppress and not after.suppress:
                        if hand_cleared:
                            # Admin a invité/déplacé le user (même event)
                            embed = self._create_stage_embed(member, "speaker_invited", current_channel, invited_member=member)
                        elif member.guild_permissions.administrator or member.guild_permissions.move_members:
                            # Admin/mod s'est mis intervenant lui-même
                            embed = self._create_stage_embed(member, "speaker_self", current_channel)
                        else:
                            # User normal a accepté l'invitation
                            embed = self._create_stage_embed(member, "speaker_invited", current_channel, invited_member=member)
                        await stage_channel.send(embed=embed)
                        return
                    elif not before.suppress and after.suppress:
                        embed = self._create_stage_embed(member, "speaker_removed", current_channel)
                        await stage_channel.send(embed=embed)
                        return

        # Server mute/deafen (par un admin)
        server_mute_changed = before.mute != after.mute
        server_deaf_changed = before.deaf != after.deaf

        if server_mute_changed or server_deaf_changed:
            # Trouver l'admin via le cache puis l'API
            moderator = None
            for delay in [0.5, 1.0, 1.5]:
                await asyncio.sleep(delay)
                best_diff = float('inf')
                best_mod = None
                best_key = None
                for key, data in self.server_mute_cache.items():
                    if data['target_id'] == member.id:
                        diff = abs((data['created_at'] - datetime.now(timezone.utc)).total_seconds())
                        if diff < best_diff:
                            best_diff = diff
                            best_mod = data['moderator']
                            best_key = key
                if best_mod and best_diff < 10:
                    moderator = best_mod
                    del self.server_mute_cache[best_key]
                    break

            # Fallback API (REST direct — cf. CLAUDE.md)
            if not moderator:
                moderator = await self._get_moderator_from_audit_log(
                    member.guild, member.id, [discord.AuditLogAction.member_update],
                    time_window=15, limit=10
                )

            voice_channel = after.channel or before.channel
            if server_deaf_changed:
                action = "deafen" if after.deaf else "undeafen"
                embed = self._create_voice_embed(member, action, voice_channel=voice_channel, action_by=moderator)
                await log_channel.send(embed=embed)
            if server_mute_changed:
                action = "mute" if after.mute else "unmute"
                embed = self._create_voice_embed(member, action, voice_channel=voice_channel, action_by=moderator)
                await log_channel.send(embed=embed)
            return

        # Changements d'état (mute, deaf, video) - self actions
        mute_changed = before.self_mute != after.self_mute
        deaf_changed = before.self_deaf != after.self_deaf
        video_changed = before.self_video != after.self_video

        if deaf_changed and mute_changed:
            mute_action = "mute" if after.self_mute else "unmute"
            deaf_action = "deafen" if after.self_deaf else "undeafen"
            embed = self._create_voice_embed(member, deaf_action)
            await log_channel.send(embed=embed)
            embed = self._create_voice_embed(member, mute_action)
            await log_channel.send(embed=embed)
            return

        if mute_changed:
            action = "mute" if after.self_mute else "unmute"
            embed = self._create_voice_embed(member, action)
            await log_channel.send(embed=embed)
            return

        if deaf_changed:
            action = "deafen" if after.self_deaf else "undeafen"
            embed = self._create_voice_embed(member, action)
            await log_channel.send(embed=embed)
            return

        if video_changed:
            action = "video" if after.self_video else "no_video"
            embed = self._create_voice_embed(member, action)
            await log_channel.send(embed=embed)
            return

    @commands.Cog.listener()
    async def on_audit_log_entry_create(self, entry):
        """Cache en temps réel les entries member_move et member_disconnect."""
        if not entry.guild or entry.guild.id != GUILD_ID:
            return
        if not entry.user:
            return

        if entry.action == discord.AuditLogAction.member_move:
            self.move_audit_cache[entry.id] = {
                'moderator': entry.user,
                'created_at': entry.created_at
            }
            # Nettoyer le cache (garder les 50 derniers)
            if len(self.move_audit_cache) > 50:
                keys = sorted(self.move_audit_cache.keys())
                for k in keys[:25]:
                    del self.move_audit_cache[k]

        elif entry.action == discord.AuditLogAction.member_disconnect:
            # member_disconnect n'a pas toujours entry.target, on stocke par entry.id
            self.disconnect_cache[entry.id] = {
                'moderator': entry.user,
                'created_at': entry.created_at
            }
            # Nettoyer le cache (supprimer les entrées de plus de 5 minutes)
            now = datetime.now(timezone.utc)
            to_remove = [k for k, v in self.disconnect_cache.items()
                         if (now - v['created_at']).total_seconds() > 300]
            for k in to_remove:
                del self.disconnect_cache[k]

        elif entry.action == discord.AuditLogAction.member_update:
            # Cache les member_update pour server mute/deafen
            if entry.target:
                self.server_mute_cache[entry.id] = {
                    'moderator': entry.user,
                    'target_id': entry.target.id,
                    'created_at': entry.created_at
                }
                # Nettoyer le cache (supprimer les entrées de plus de 5 minutes)
                now = datetime.now(timezone.utc)
                to_remove = [k for k, v in self.server_mute_cache.items()
                             if (now - v['created_at']).total_seconds() > 300]
                for k in to_remove:
                    del self.server_mute_cache[k]

        # Voice channel status — cacher l'auteur de l'action.
        # Action 192 = set/update du statut, action 193 = suppression/effacement du statut.
        # NOTE: en streaming temps réel, entry.user est fréquemment None (Discord ne
        # peuple pas les users comme en REST). On stocke donc user_id (toujours présent)
        # et on résout l'utilisateur plus tard via bot.get_user()/fetch_user().
        elif entry.action.value in (192, 193):
            target_id = getattr(entry, '_target_id', None)
            if target_id and entry.user_id:
                self.vc_status_mod_cache[target_id] = {
                    'user_id': entry.user_id,
                    'created_at': entry.created_at
                }
                # Nettoyer le cache (supprimer les entrées de plus de 5 minutes)
                now = datetime.now(timezone.utc)
                to_remove = [k for k, v in self.vc_status_mod_cache.items()
                             if (now - v['created_at']).total_seconds() > 300]
                for k in to_remove:
                    del self.vc_status_mod_cache[k]

    async def _parse_voice_channel_status_update(self, data):
        """Intercepte VOICE_CHANNEL_STATUS_UPDATE — déclencheur principal."""
        channel_id = int(data['id'])
        guild_id = int(data['guild_id'])
        status = data.get('status') or None

        guild = self.bot.get_guild(guild_id)
        if not guild or guild.id != GUILD_ID:
            return

        channel = guild.get_channel(channel_id)
        if not channel or not isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
            return

        # Auto-suppression Discord (channel vide), ignorer
        if not status and not channel.members:
            return

        # Modérateur : cache temps réel (rempli par on_audit_log_entry_create) puis
        # fallback API. On détecte l'action 192 (set/update) ET 193 (remove).
        # Le filtre created_at >= event_time exclut l'entry PRÉCÉDENTE (qui serait
        # sinon réutilisée à tort), car elle est antérieure à l'instant de détection.
        event_time = datetime.now(timezone.utc)
        mod_user_id = None
        for delay in [AUDIT_LOG_DELAY_SHORT, 0.3, 0.5, 1.0, 1.5, 2.0]:
            await asyncio.sleep(delay)

            # 1. Cache temps réel (rempli par on_audit_log_entry_create, stocke user_id)
            mod_info = self.vc_status_mod_cache.pop(channel_id, None)
            if mod_info:
                mod_user_id = mod_info['user_id']
                break

            # 2. Fallback API : entry créée APRÈS event_time, du bon channel.
            # On attend un peu plus avant de requêter l'API car Discord met du temps
            # à créer l'entry ; les premiers tours reposent sur le cache temps réel.
            # (REST direct — cf. CLAUDE.md)
            max_age = (datetime.now(timezone.utc) - event_time).total_seconds()
            for entry in await self._fetch_audit_rest(guild, limit=10):
                if entry['action_type'] not in (192, 193):
                    continue
                if entry['target_id'] != str(channel_id):
                    continue
                # N'accepter que l'entry de CETTE action (postérieure à event_time)
                if entry['age'] <= max_age and entry['user'] is not None:
                    mod_user_id = entry['user'].id
                    break

            if mod_user_id:
                break

        if not mod_user_id:
            return

        # Résoudre l'utilisateur depuis user_id (cache bot puis API en fallback)
        moderator = self.bot.get_user(mod_user_id)
        if not moderator:
            try:
                moderator = await self.bot.fetch_user(mod_user_id)
            except discord.HTTPException:
                return

        if not moderator:
            return

        is_set = bool(status)
        action_key = "status_set" if is_set else "status_remove"
        log_channel = self._get_log_channel("voice")
        if not log_channel:
            return

        embed = discord.Embed(color=VOICE_COLORS[action_key])
        embed.set_author(name=moderator.display_name, icon_url=moderator.display_avatar.url)
        embed.title = f'{CUSTOM_EMOJIS["vocstatutchannel"]} **{TEXTS[f"voice_{action_key}_title"]}**'
        embed.description = f'{moderator.mention} {TEXTS[f"voice_{action_key}_desc"]} {channel.mention}'

        if is_set:
            embed.add_field(name=TEXTS["voice_status_label"], value=str(status), inline=False)

        embed.set_footer(text=self._footer(f"voice_{action_key}", moderator.id))

        await log_channel.send(embed=embed)
