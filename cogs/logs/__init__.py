# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Cog Logs : journalisation du serveur, découpé par domaine.

`Logs` est un seul cog — une seule instance, donc un seul état partagé — composé
de mixins, un par domaine. discord.py enregistre nativement les listeners
définis dans les classes mères (CogMeta parcourt tout le __mro__) : un listener
écrit dans un mixin est actif sans rien déclarer ici.

    core.py         état partagé, audit log (REST direct), API appelée par les autres cogs
    helpers.py      fonctions et mappings purs, sans état
    members.py      arrivées, départs, rôles membres, pseudos, timeout, boost
    messages.py     messages, pièces jointes, épinglage, réactions
    voice.py        vocal, déplacements, mute/deafen serveur, statut de salon vocal
    stage.py        conférences (salons stage)
    threads.py      fils
    channels.py     salons et catégories, permissions de salon
    server.py       paramètres du serveur
    roles.py        rôles du serveur, permissions de rôle
    invites.py      invitations
    webhooks.py     webhooks
    expressions.py  emojis, stickers, soundboard
    events.py       événements programmés

Règles (cf. CLAUDE.md) : tout listener commence par la garde `GUILD_ID` ; ne
JAMAIS utiliser `guild.audit_logs()` (passer par core.py) ; une exception dans
un listener est INVISIBLE en production → `pytest` avant tout déploiement.
"""

from cogs.logs.core import LogsCore
from cogs.logs.members import MembersMixin
from cogs.logs.messages import MessagesMixin
from cogs.logs.server import ServerMixin
from cogs.logs.threads import ThreadsMixin
from cogs.logs.channels import ChannelsMixin
from cogs.logs.roles import RolesMixin
from cogs.logs.invites import InvitesMixin
from cogs.logs.webhooks import WebhooksMixin
from cogs.logs.expressions import ExpressionsMixin
from cogs.logs.stage import StageMixin
from cogs.logs.voice import VoiceMixin
from cogs.logs.events import EventsMixin


class Logs(
    LogsCore,
    MembersMixin,
    MessagesMixin,
    ServerMixin,
    ThreadsMixin,
    ChannelsMixin,
    RolesMixin,
    InvitesMixin,
    WebhooksMixin,
    ExpressionsMixin,
    StageMixin,
    VoiceMixin,
    EventsMixin,
):
    """Journalisation du serveur K4ZOKU — découpage détaillé dans la docstring du package."""


async def setup(bot):
    """Setup du cog Logs."""
    await bot.add_cog(Logs(bot))
