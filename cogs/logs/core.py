# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Cœur du cog Logs : état partagé, accès aux audit logs et API transversale.

Un seul objet `Logs` instancie ce module avec tous les mixins de domaine :
les attributs posés dans `__init__` et les helpers d'ici sont donc accessibles
partout via `self.`.

RÈGLE ABSOLUE (cf. CLAUDE.md « Pièges rencontrés ») : ne JAMAIS utiliser
`guild.audit_logs()` de discord.py — il bloque en production. Passer par
`_get_moderator_from_audit_log` (un modérateur) ou `_fetch_audit_rest`
(entries brutes), tous deux en REST direct sur `_get_audit_session()`."""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import aiohttp
import discord
from discord.ext import commands

from cogs.logs.helpers import (
    SANCTION_EMOJIS_MAP, get_timestamp, _log_id_for, SANCTION_LOG_TYPES,
)
from settings import (
    CUSTOM_EMOJIS, TEXTS, GUILD_ID, LOG_CHANNELS, SANCTION_COLORS, DEFAULT_COLOR, AUDIT_LOG_LIMIT,
    truncate_text, AUDIT_LOG_CALL_TIMEOUT, GIVEAWAY_COLOR,
)


# Verrou protégeant members.json contre les read-modify-write concurrents
# (arrivées simultanées de plusieurs membres)
_members_lock = asyncio.Lock()


class LogsCore(commands.Cog):
    """Base du cog Logs : caches, audit log REST, helpers communs et API appelée par les autres cogs."""

    def __init__(self, bot):
        self.bot = bot
        self.poll_cache = {}
        self.pin_cache = {}
        self.voice_move_cache = {}  # Cache pour détecter les déplacements
        self.pending_leave_logs = {}  # Tâches en attente pour les logs de leave
        self.move_lock = asyncio.Lock()  # Verrou pour traiter les moves séquentiellement
        self.move_audit_cache = {}  # Cache temps réel des entries member_move
        self.disconnect_cache = {}  # Cache des member_disconnect (target_id -> {moderator, created_at})
        self.server_mute_cache = {}  # Cache des member_update mute/deafen (entry.id -> {moderator, target_id, created_at})
        self.invite_cache = {}  # Cache des invitations (code -> {inviter_id, inviter_name, inviter_avatar})
        self.vc_status_mod_cache = {}  # Cache modérateur statut vocal (channel_id -> {moderator, time})
        self._banner_cache = {}  # Cache bannière serveur (guild_id -> bytes)
        self._booster_cache = {}  # Cache boost récent (guild_id -> member) pour on_guild_update
        self._attachment_cache = {}  # message_id -> [(filename, bytes, content_type)] sauvegarde proactive des fichiers
        self._attachment_cache_order = []  # FIFO pour limiter la taille du cache
        self._audit_session = None  # Session REST dédiée aux audit logs (réutilisée)

        # Intercepter le gateway event VOICE_CHANNEL_STATUS_UPDATE (non supporté par discord.py)
        self.bot._connection.parsers['VOICE_CHANNEL_STATUS_UPDATE'] = lambda data: asyncio.ensure_future(
            self._parse_voice_channel_status_update(data)
        )

    @commands.Cog.listener()
    async def on_ready(self):
        """Se déclenche quand le bot est prêt."""
        print("📦 Cog 'Logs' chargé.")
        # Pré-charger les bannières actuelles des serveurs
        for guild in self.bot.guilds:
            if guild.id != GUILD_ID:
                continue
            if guild.banner:
                try:
                    self._banner_cache[guild.id] = await guild.banner.read()
                except Exception:
                    pass

    def _get_log_channel(self, channel_type: str):
        """Récupère le channel de logs correspondant."""
        channel_id = LOG_CHANNELS.get(channel_type)
        if not channel_id:
            return None

        channel = self.bot.get_channel(channel_id)
        return channel

    def _get_audit_session(self) -> aiohttp.ClientSession:
        """Session REST dédiée aux audit logs, créée une fois et réutilisée.

        Évite de recréer une session (contexte SSL notamment) à chaque appel.
        Le connecteur garde force_close (une connexion neuve par requête) :
        comportement éprouvé en production sur le VPS — cf. CLAUDE.md
        « Pièges rencontrés ». Ne PAS activer le keep-alive ici sans test VM.
        """
        if self._audit_session is None or self._audit_session.closed:
            self._audit_session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=AUDIT_LOG_CALL_TIMEOUT),
                headers={'Authorization': 'Bot ' + self.bot.http.token},
                connector=aiohttp.TCPConnector(force_close=True, enable_cleanup_closed=True),
            )
        return self._audit_session

    async def cog_unload(self):
        """Ferme la session REST des audit logs."""
        if self._audit_session and not self._audit_session.closed:
            await self._audit_session.close()

    async def _get_moderator_from_audit_log(self, guild, target_id, action_types, time_window: int = 120, limit: int = AUDIT_LOG_LIMIT):
        """Recherche un modérateur dans les audit logs (REST direct).

        Contournement : le client HTTP interne de discord.py peut bloquer
        indéfiniment sur ce bucket (2e appel) alors que tout le reste marche —
        voir CLAUDE.md « Pièges rencontrés ». Appel REST sur une session
        dédiée avec timeout dur, éprouvé fiable depuis la VM.
        """
        try:
            session = self._get_audit_session()
            params = {'limit': min(limit, 100)}
            async with session.get(
                f'https://discord.com/api/v10/guilds/{guild.id}/audit-logs',
                params=params
            ) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()
        except (aiohttp.ClientError, asyncio.TimeoutError, Exception):
            return None

        users = {u['id']: u for u in data.get('users', [])}
        actions_values = {a.value for a in action_types} if action_types else None
        now_ms = datetime.now(timezone.utc).timestamp() * 1000

        for entry in data.get('audit_log_entries', []):
            if actions_values is not None and entry.get('action_type') not in actions_values:
                continue
            if target_id is not None and str(entry.get('target_id')) != str(target_id):
                continue
            # snowflake -> timestamp (ms)
            ts_ms = (int(entry['id']) >> 22) + 1420070400000
            if (now_ms - ts_ms) / 1000 > time_window:
                continue
            user_id = entry.get('user_id')
            if not user_id:
                return None
            member = guild.get_member(int(user_id)) or self.bot.get_user(int(user_id))
            if member is not None:
                return member
            raw = users.get(user_id, {})
            import types as _types
            return _types.SimpleNamespace(
                id=int(user_id),
                mention=f'<@{user_id}>',
                display_name=raw.get('global_name') or raw.get('username') or str(user_id)
            )
        return None

    async def _fetch_audit_rest(self, guild, limit: int = 50) -> list:
        """Récupère les dernières entries d'audit log via REST direct.

        Même raison que _get_moderator_from_audit_log : le client HTTP interne
        de discord.py peut bloquer indéfiniment sur ce bucket (cf. CLAUDE.md
        « Pièges rencontrés ») — ne JAMAIS réintroduire `guild.audit_logs()`.

        Retourne les entries brutes, de la plus récente à la plus ancienne :
        {action_type, user, target_id, options_id, options_channel_id,
         changes, age} — `age` en secondes, `user` résolu du cache si possible.
        """
        try:
            session = self._get_audit_session()
            async with session.get(
                f'https://discord.com/api/v10/guilds/{guild.id}/audit-logs',
                params={'limit': min(limit, 100)}
            ) as resp:
                if resp.status != 200:
                    return []
                data = await resp.json()
        except (aiohttp.ClientError, asyncio.TimeoutError, Exception):
            return []

        users = {u['id']: u for u in data.get('users', [])}
        now = datetime.now(timezone.utc).timestamp()
        entries = []
        for e in data.get('audit_log_entries', []):
            user_id = e.get('user_id')
            user = guild.get_member(int(user_id)) if user_id else None
            if user is None and user_id:
                user = self.bot.get_user(int(user_id))
            if user is None and user_id:
                raw = users.get(user_id, {})
                user = SimpleNamespace(
                    id=int(user_id),
                    mention=f'<@{user_id}>',
                    display_name=raw.get('global_name') or raw.get('username') or user_id,
                    display_avatar=SimpleNamespace(url='')
                )
            try:
                ts = ((int(e['id']) >> 22) + 1420070400000) / 1000
                age = max(0.0, now - ts)
            except (KeyError, ValueError, TypeError):
                age = 1e9
            options = e.get('options') or {}
            entries.append({
                'action_type': e.get('action_type'),
                'user': user,
                'target_id': e.get('target_id'),
                'options_id': options.get('id'),
                'options_channel_id': options.get('channel_id'),
                'changes': e.get('changes') or [],
                'age': age,
            })
        return entries

    def _get_mod_info(self, moderator):
        """Retourne (name, avatar_url, mention) d'un modérateur."""
        return (
            moderator.display_name if moderator else TEXTS["unknown"],
            moderator.display_avatar.url if moderator else None,
            moderator.mention if moderator else TEXTS["unknown"]
        )

    def _footer(self, log_type, entity_id):
        """Footer standardisé : "#L001 • ID: {id} • {timestamp}".

        log_type correspond à une clé de LOG_TYPE_IDS (settings.py) : l'ID est fixe
        et identifie le TYPE de log (tous les "ban" = #L1, etc.).
        """
        return f"{_log_id_for(log_type)} • ID: {entity_id} • {get_timestamp()}"

    def _footer_custom(self, log_type, label, entity_id):
        """Footer avec label personnalisé : "#L001 • {label}: {id} • {timestamp}".

        Utilisé pour Emoji/Sound/Sticker/Code/Event (l'ID n'est pas un utilisateur).
        """
        return f"{_log_id_for(log_type)} • {label}: {entity_id} • {get_timestamp()}"

    def _create_sanction_embed(self, action_type, target, moderator, reason, end_time=None, duration_str=None):
        """Crée un embed de sanction."""
        color = SANCTION_COLORS.get(action_type, DEFAULT_COLOR)
        emoji = SANCTION_EMOJIS_MAP.get(action_type, CUSTOM_EMOJIS["sanction_yellow"])

        embed = discord.Embed(color=color)
        embed.set_author(name=target.global_name or target.name, icon_url=target.display_avatar.url)
        embed.title = f"{emoji} **{action_type.upper()}**"
        embed.add_field(name=TEXTS["user_field"], value=f"<@{target.id}>", inline=True)
        embed.add_field(name=TEXTS["moderator_field"], value=f"<@{moderator.id}>" if moderator else TEXTS["unknown_moderator"], inline=True)
        embed.add_field(name=TEXTS["reason_field"], value=truncate_text(reason or TEXTS["no_reason"], 1000), inline=False)

        if action_type == "Mute" and end_time:
            ts_end = int(end_time.timestamp())
            countdown = TEXTS["countdown_prefix"].format(ts=ts_end)
            if duration_str:
                countdown += f" ({duration_str})"
            embed.add_field(name=TEXTS["mute_end_field"], value=countdown, inline=False)

        return embed

    async def log_command_use(self, command_name, user, prefix="/"):
        """Log l'utilisation d'une commande de modération.

        À appeler APRÈS le check de permission (donc pas si accès refusé),
        mais avant/après l'action elle-même (même en cas d'erreur).
        Le prefix affiché est "+" (préfixe) ou "/" (slash) selon le mode utilisé.
        """
        channel = self._get_log_channel("command")
        if not channel:
            return

        embed = discord.Embed(color=discord.Color(int("FFD700", 16)))  # Jaune
        embed.set_author(name=user.display_name, icon_url=user.display_avatar.url)
        embed.title = f'{CUSTOM_EMOJIS["command_used"]} **{TEXTS["command_used_title"]}**'
        embed.description = f'{TEXTS["command_used_desc"]}'
        embed.add_field(name=TEXTS["command_name_field"], value=f'`{prefix}{command_name}`', inline=False)
        embed.add_field(name=TEXTS["member_by"], value=user.mention, inline=False)
        embed.set_footer(text=self._footer("command_used", user.id))
        await channel.send(embed=embed)

    def _build_giveaway_embed(self, giveaway_id, name, description, end_time, creator, participants_count, winners):
        """Construit l'embed vivant d'un giveaway (création, participations, gagnants)."""
        ts = int(end_time.timestamp())
        embed = discord.Embed(color=GIVEAWAY_COLOR)
        embed.set_author(name=creator.display_name, icon_url=creator.display_avatar.url)
        embed.title = f'{CUSTOM_EMOJIS["giveaway"]} **{name}**'
        embed.description = f'{description or ""}'
        embed.add_field(name=TEXTS["giveaway_id_field"], value=f"`{giveaway_id}`", inline=False)
        embed.add_field(name=TEXTS["giveaway_ends_log_field"], value=f"<t:{ts}:R> - <t:{ts}:F>", inline=False)
        embed.add_field(name=TEXTS["giveaway_created_by"], value=creator.mention, inline=False)
        embed.add_field(name=TEXTS["giveaway_participants"], value=f"`{participants_count}`", inline=False)
        winners_str = " ".join(w.mention for w in winners) if winners else f"`{TEXTS['giveaway_no_winners']}`"
        embed.add_field(name=TEXTS["giveaway_winners"], value=winners_str, inline=False)
        embed.set_footer(text=self._footer("giveaway", creator.id))
        return embed

    async def send_giveaway_log(self, giveaway_id, name, description, end_time, creator):
        """Crée le log d'un giveaway (embed vivant, 0 participation, aucun gagnant).

        Retourne le message du log pour édition future (participations/gagnants).
        """
        log_channel = self._get_log_channel("giveaway")
        if not log_channel:
            return None
        embed = self._build_giveaway_embed(giveaway_id, name, description, end_time, creator, 0, [])
        return await log_channel.send(embed=embed)

    async def update_giveaway_log(self, log_message, giveaway_id, name, description, end_time, creator, participants_count, winners):
        """Met à jour le log vivant d'un giveaway (compteur de participations / gagnants)."""
        if log_message is None:
            return
        embed = self._build_giveaway_embed(giveaway_id, name, description, end_time, creator, participants_count, winners)
        await log_message.edit(embed=embed)

    async def send_log(self, interaction, action_type, target, moderator, reason, duration_str=None, end_time=None):
        """Envoie un log de sanction via une interaction."""
        await self.send_log_sanction_channel(action_type, target, moderator, reason, duration_str, end_time)

    async def send_log_sanction_channel(self, action_type, target, moderator, reason, duration_str=None, end_time=None):
        """Envoie un log de sanction."""
        channel = self._get_log_channel("sanction")
        if not channel:
            return

        embed = self._create_sanction_embed(action_type, target, moderator, reason, end_time, duration_str)
        embed.set_footer(text=self._footer(SANCTION_LOG_TYPES.get(action_type, "sanction_ban"), target.id))
        await channel.send(embed=embed)
