# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Rôles à réaction : un rôle à permissions sensibles n'est jamais lié ni donné.

Deux gardes sont vérifiées, chacune avec sa trace (#L109) « qui / quel rôle » :
à la liaison (/reactionrole add) et à la distribution (on_raw_reaction_add).
Aucun réseau, aucun bot requis — les rôles sont de vrais discord.Role.
"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

import cogs.reactionrole as rr
from cogs.logs.helpers import _log_id_for
from cogs.reactionrole import ReactionRole, sensitive_permissions_of
from settings import DANGEROUS_PERMISSIONS, GUILD_ID, LOG_TYPE_IDS, PERMISSION_LABELS_FR, TEXTS

MSG_ID = 900
CHAN_ID = 901
BOT_ID = 777
OWNER_ID = 42  # auteur des commandes

GAMER = dict(rid=111, name="Gamer", send_messages=True, view_channel=True)   # sans permission sensible
HELPER = dict(rid=222, name="Helper", manage_messages=True)                  # sensible : Gérer les messages
MODO = dict(rid=333, name="Modo", kick_members=True, ban_members=True)       # sensible : kick + ban
ADMIN = dict(rid=444, name="Admin", administrator=True)                      # sensible : Administrateur
ABOVE_BOT = 200  # au-dessus du plus haut rôle du bot (position 100)


# --- objets Discord factices ---

def role(rid, name, position=1, **perms) -> discord.Role:
    """Vrai discord.Role (slots honorés) : mention, permissions et hiérarchie réelles."""
    r = discord.Role.__new__(discord.Role)
    r.id = rid
    r.name = name
    r.position = position
    r._permissions = discord.Permissions(**perms).value
    r._flags = 0
    r.managed = False
    r.mentionable = False
    r._colour = 0
    r._secondary_colour = None
    r._tertiary_colour = None
    r._icon = None
    r.unicode_emoji = None
    r.tags = None
    r._state = None
    r.guild = None
    return r


def user(uid, name="Quelqu'un"):
    """Membre factice : les appels add_roles sont observables."""
    return SimpleNamespace(
        id=uid, name=name, display_name=name, mention=f"<@{uid}>", bot=False, roles=[],
        display_avatar=SimpleNamespace(url=None), add_roles=AsyncMock(), remove_roles=AsyncMock(),
    )


class Guild:
    def __init__(self, roles):
        self.id = GUILD_ID
        self._roles = {r.id: r for r in roles}
        for r in roles:
            r.guild = self
        self.me = SimpleNamespace(top_role=role(3, "K4ZK-BOT", position=100))
        self.me.top_role.guild = self  # discord.py refuse de comparer des rôles de guildes différentes

    def get_role(self, rid):
        return self._roles.get(rid)

    @property
    def text_channels(self):
        return []  # _find_message ne cherchera pas dans un autre salon


class Channel:
    """Salon de la commande : porte le message, enregistre les réponses."""

    def __init__(self, message):
        self.id = CHAN_ID
        self._message = message
        self.sent = []

    async def fetch_message(self, message_id):
        if self._message is not None and self._message.id == message_id:
            return self._message
        raise discord.NotFound.__new__(discord.NotFound)  # aucune réponse HTTP à émuler


class LogChannel:
    """Salon « action » : les embeds envoyés y sont observables."""

    def __init__(self):
        self.embeds = []

    async def send(self, content=None, *, embed=None, **kwargs):
        self.embeds.append(embed)


class Bot:
    def __init__(self, guild, logs):
        self.user = SimpleNamespace(id=BOT_ID)
        self._guild = guild
        self._cogs = {
            "Moderation": SimpleNamespace(check_permission=AsyncMock(return_value=True)),
            "Logs": logs,
        }

    def get_cog(self, name):
        return self._cogs.get(name)

    def get_guild(self, guild_id):
        return self._guild if guild_id == self._guild.id else None


def logs_cog(log_channel):
    """Cog Logs factice : footer réel (logID), salon « action » observé."""
    return SimpleNamespace(
        _get_log_channel=lambda kind: log_channel if kind == "action" else None,
        _footer=lambda log_type, entity_id: f"{_log_id_for(log_type)} • ID: {entity_id}",
        log_command_use=AsyncMock(),
    )


def message():
    return SimpleNamespace(
        id=MSG_ID, channel=SimpleNamespace(id=CHAN_ID),
        jump_url=f"https://discord.com/channels/{GUILD_ID}/{CHAN_ID}/{MSG_ID}",
        add_reaction=AsyncMock(), remove_reaction=AsyncMock(),
    )


def ctx_for(guild, channel, author):
    async def send(content=None, **kwargs):
        sent = SimpleNamespace(content=content, ephemeral=kwargs.get("ephemeral"), delete=AsyncMock())
        channel.sent.append(sent)
        return sent
    return SimpleNamespace(guild=guild, channel=channel, author=author, interaction=None, send=send)


def payload(emoji_key, member, message_id=MSG_ID):
    """Événement de réaction tel que discord.py le construit."""
    name, _, emoji_id = emoji_key.partition(":")
    emoji = discord.PartialEmoji(name=name, id=int(emoji_id) if emoji_id else None)
    data = {"message_id": message_id, "channel_id": CHAN_ID, "user_id": member.id, "guild_id": GUILD_ID, "type": 0}
    event = discord.RawReactionActionEvent(data, emoji, "REACTION_ADD")
    event.member = member
    return event


def fields(embed):
    return {f.name: f.value for f in embed.fields}


class World:
    """Un serveur, un cog, un salon de log — et un fichier de config isolé."""

    def __init__(self, tmp_path, monkeypatch, roles):
        self.path = tmp_path / "reaction_roles.json"
        monkeypatch.setattr(rr, "REACTION_ROLES_FILE", str(self.path))
        monkeypatch.setattr(rr, "_rr_lock", asyncio.Lock())
        self.guild = Guild(roles)
        self.author = user(OWNER_ID, "Narcu")
        self.message = message()
        self.channel = Channel(self.message)
        self.log_channel = LogChannel()
        self.cog = ReactionRole(Bot(self.guild, logs_cog(self.log_channel)))

    def run_add(self, pairs):
        """La commande add, comme discord.py l'invoque (callback direct, sans checks de framework)."""
        ctx = ctx_for(self.guild, self.channel, self.author)
        return asyncio.run(ReactionRole.add.callback(self.cog, ctx, str(MSG_ID), pairs=pairs))

    def react(self, emoji_key, member):
        return asyncio.run(self.cog.on_raw_reaction_add(payload(emoji_key, member)))

    def link(self, emoji_key, role_id):
        """Liaison déjà en place dans la config (antérieure à la commande) — les liaisons s'ajoutent."""
        data = self.cog._get_rr_config()
        entry = data.setdefault(str(MSG_ID), {"guild_id": GUILD_ID, "channel_id": CHAN_ID, "pairs": {}})
        entry["pairs"][emoji_key] = str(role_id)
        self.cog._save_rr_config(data)

    def saved(self):
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def refusal_logs(self):
        return [e for e in self.log_channel.embeds if e is not None and TEXTS["rr_log_refused_title"] in e.title]


# --- détection ---

def test_every_dangerous_permission_is_detected():
    """Chaque permission de DANGEROUS_PERMISSIONS est un drapeau discord.py valide.

    Un nom mal orthographié dans la liste serait ignoré en silence : le rôle passerait.
    """
    for name in DANGEROUS_PERMISSIONS:
        assert sensitive_permissions_of(role(1, "X", **{name: True})) == [PERMISSION_LABELS_FR[name]], name


def test_sensitive_permissions_labels():
    assert sensitive_permissions_of(role(1, "Admin", administrator=True)) == ["Administrateur"]
    assert sensitive_permissions_of(role(2, "Modo", ban_members=True, kick_members=True)) == [
        "Bannir des membres", "Expulser des membres",
    ]
    assert sensitive_permissions_of(role(3, "Gamer", send_messages=True, view_channel=True)) == []
    assert sensitive_permissions_of(role(4, "Vide")) == []


def test_voice_moderation_and_nicknames_are_sensitive():
    """Un rôle obtenu en cliquant ne doit permettre ni d'agir sur les membres en vocal, ni de les renommer."""
    assert sensitive_permissions_of(role(1, "Dj", move_members=True, mute_members=True)) == [
        "Déplacer des membres", "Rendre muet (voix)",
    ]
    assert sensitive_permissions_of(role(2, "Pseudo", manage_nicknames=True)) == ["Gérer les pseudos"]


def test_log_type_registered():
    assert LOG_TYPE_IDS["reaction_role_refused"] == 109
    assert _log_id_for("reaction_role_refused") == "#L109"
    assert len(set(LOG_TYPE_IDS.values())) == len(LOG_TYPE_IDS)  # 109 n'écrase aucun type existant


# --- garde à la liaison (/reactionrole add) ---

def test_add_refuses_sensitive_role_and_logs_who_and_which(tmp_path, monkeypatch):
    """Un rôle capable de kick/ban ne se lie pas : rien n'est écrit, l'auteur est prévenu,
    et la trace dit qui a tenté et sur quel rôle."""
    w = World(tmp_path, monkeypatch, [role(**MODO), role(**GAMER)])
    w.run_add(f"🎮 {MODO['rid']}")

    assert w.saved() == {}  # rien lié
    w.message.add_reaction.assert_not_awaited()  # aucune réaction posée sur le message
    assert len(w.channel.sent) == 1
    assert w.channel.sent[0].ephemeral is True
    assert f"<@&{MODO['rid']}>" in w.channel.sent[0].content
    assert "Expulser des membres" in w.channel.sent[0].content

    logs = w.refusal_logs()
    assert len(logs) == 1
    log = logs[0]
    assert log.author.name == "Narcu"  # qui
    assert "Tentative de liaison refusée" in log.description
    f = fields(log)
    assert f["Rôle"] == f'<@&{MODO["rid"]}>\n`Modo` • ID `{MODO["rid"]}`'  # quel rôle
    assert f["Permission(s) sensible(s)"] == "Bannir des membres, Expulser des membres"
    assert f["Par"] == f"<@{OWNER_ID}>"
    assert f["Message"] == w.message.jump_url
    assert log.footer.text.startswith("#L109")
    assert str(OWNER_ID) in log.footer.text


def test_add_refuses_the_whole_command_even_if_the_sensitive_role_comes_last(tmp_path, monkeypatch):
    """Tout ou rien : le rôle sûr de la même commande n'est pas lié non plus."""
    w = World(tmp_path, monkeypatch, [role(**ADMIN), role(**GAMER)])
    w.run_add(f"🎮 {GAMER['rid']} 🔧 {ADMIN['rid']}")

    assert w.saved() == {}
    w.message.add_reaction.assert_not_awaited()
    assert f"<@&{ADMIN['rid']}>" in w.channel.sent[0].content
    assert f"<@&{GAMER['rid']}>" not in w.channel.sent[0].content  # seul le rôle refusé est nommé
    assert len(w.refusal_logs()) == 1


def test_add_still_links_a_harmless_role(tmp_path, monkeypatch):
    """Non-régression : un rôle sans permission sensible se lie normalement, sans trace de refus."""
    w = World(tmp_path, monkeypatch, [role(**GAMER)])
    w.run_add(f"🎮 {GAMER['rid']}")

    assert w.saved() == {
        str(MSG_ID): {"guild_id": GUILD_ID, "channel_id": CHAN_ID, "pairs": {"🎮": str(GAMER["rid"])}}
    }
    w.message.add_reaction.assert_awaited_once_with("🎮")
    assert w.refusal_logs() == []
    assert w.channel.sent[0].content == TEXTS["rr_added_ok"]


def test_add_traces_a_sensitive_role_even_above_the_bot(tmp_path, monkeypatch):
    """Les permissions sensibles sont vérifiées AVANT la hiérarchie : un rôle sensible placé
    au-dessus du bot est refusé et tracé, et non renvoyé comme « trop haut » sans trace."""
    w = World(tmp_path, monkeypatch, [role(**ADMIN, position=ABOVE_BOT)])
    w.run_add(f"🎮 {ADMIN['rid']}")

    assert w.saved() == {}
    assert w.channel.sent[0].content.startswith("❌ Refusé : un rôle donné par réaction")
    assert "au-dessus" not in w.channel.sent[0].content
    logs = w.refusal_logs()
    assert len(logs) == 1
    assert fields(logs[0])["Permission(s) sensible(s)"] == "Administrateur"
    assert fields(logs[0])["Par"] == f"<@{OWNER_ID}>"


def test_add_still_refuses_a_harmless_role_above_the_bot_without_trace(tmp_path, monkeypatch):
    """Non-régression de la hiérarchie : un rôle sans risque au-dessus du bot reste refusé
    (« trop haut »), et ce n'est pas une tentative sur un rôle sensible : pas de trace."""
    w = World(tmp_path, monkeypatch, [role(**GAMER, position=ABOVE_BOT)])
    w.run_add(f"🎮 {GAMER['rid']}")

    assert w.saved() == {}
    assert w.channel.sent[0].content == TEXTS["rr_err_role_too_high"].format(role=f"<@&{GAMER['rid']}>")
    assert w.refusal_logs() == []


def test_add_refuses_the_everyone_role(tmp_path, monkeypatch):
    """@everyone est déjà le rôle de tous les membres : le lier ne sert à rien."""
    w = World(tmp_path, monkeypatch, [role(GUILD_ID, "@everyone", position=0)])
    w.run_add(f"🎮 {GUILD_ID}")

    assert w.saved() == {}
    assert w.channel.sent[0].content == TEXTS["rr_err_role_everyone"]
    assert w.refusal_logs() == []  # ce n'est pas une tentative sur un rôle sensible


@pytest.mark.parametrize("tags", [discord.RoleTags({"bot_id": "123"}), discord.RoleTags({"integration_id": "123"})],
                         ids=["rôle-de-bot", "rôle-d-intégration"])
def test_add_refuses_a_managed_role(tmp_path, monkeypatch, tags):
    """Rôle géré par un bot ou une intégration : Discord interdit de l'attribuer à la main."""
    managed = role(1244739496751403008, "Rôle géré")
    managed.tags = tags
    w = World(tmp_path, monkeypatch, [managed])
    w.run_add(f"🎮 {managed.id}")

    assert w.saved() == {}
    assert w.channel.sent[0].content == TEXTS["rr_err_role_managed"].format(role=f"<@&{managed.id}>")
    assert w.refusal_logs() == []


# --- garde à la distribution (on_raw_reaction_add) ---

def test_reaction_never_gives_a_sensitive_role_even_if_it_was_linked_before(tmp_path, monkeypatch):
    """Liaison déjà en place sur un rôle sensible (antérieure à l'interdiction, ou rôle
    modifié depuis) : le rôle n'est pas donné, et une trace par rôle dit lequel."""
    w = World(tmp_path, monkeypatch, [role(**HELPER), role(**GAMER)])
    w.link("🛠", HELPER["rid"])
    w.link("🎮", GAMER["rid"])
    alice, bob = user(1, "Alice"), user(2, "Bob")

    w.react("🛠", alice)
    alice.add_roles.assert_not_awaited()

    logs = w.refusal_logs()
    assert len(logs) == 1
    assert logs[0].author.name == "Alice"
    assert "Rôle non donné par réaction" in logs[0].description
    f = fields(logs[0])
    assert f["Rôle"].startswith(f'<@&{HELPER["rid"]}>')
    assert f["Permission(s) sensible(s)"] == "Gérer les messages"
    assert f["Membre qui a réagi"] == "<@1>"
    assert f["Message"] == f"https://discord.com/channels/{GUILD_ID}/{CHAN_ID}/{MSG_ID}"
    assert str(1) in logs[0].footer.text

    w.react("🛠", bob)  # toujours refusé, mais pas de seconde trace pour le même rôle
    bob.add_roles.assert_not_awaited()
    assert len(w.refusal_logs()) == 1

    w.react("🎮", alice)  # le rôle sûr, lui, continue d'être donné
    alice.add_roles.assert_awaited_once_with(w.guild.get_role(GAMER["rid"]), reason="Rôle à réaction")
