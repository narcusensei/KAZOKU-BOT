# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Formulaires : la permission est revérifiée à la soumission, et l'embed publié est journalisé avec son contenu.

Un formulaire ne vérifiait que l'identité de son auteur : le rôle staff pouvait être
retiré entre l'ouverture et la soumission. Et `/embed` publie sous l'identité du bot :
la trace doit dire quoi a été publié, pas seulement par qui.

Aucun réseau : interactions factices.
"""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

from cogs.base import EmbedModal, modal_allowed
from cogs.giveaway import GiveawayModal
from settings import TEXTS

MOD_ID = 20
OTHER_ID = 21


# --- objets factices ---

class Guild:
    def __init__(self, members=()):
        self.id = 5
        self.emojis = []
        self._members = {m.id: m for m in members}

    def get_member(self, uid):
        return self._members.get(uid)


def user(uid, name="Modo"):
    return SimpleNamespace(id=uid, display_name=name, mention=f"<@{uid}>",
                           display_avatar=SimpleNamespace(url=None))


class LogChannel:
    def __init__(self):
        self.embeds = []

    async def send(self, content=None, *, embed=None, **kwargs):
        self.embeds.append(embed)


def cog_for(guild, *, allowed, logs=None):
    """Cog factice : cog Moderation qui autorise ou non (jamais de membre introuvable), cog Logs optionnel."""
    mod_cog = SimpleNamespace(member_has_permission=lambda g, m, command: allowed and m is not None)
    cogs = {"Moderation": mod_cog, "Logs": logs}
    bot = SimpleNamespace(get_cog=lambda name: cogs.get(name),
                          user=SimpleNamespace(display_name="K4ZK", display_avatar=SimpleNamespace(url=None)))
    return SimpleNamespace(bot=bot)


def interaction(guild, uid, *, channel=None, as_user=None):
    return SimpleNamespace(
        user=as_user or guild.get_member(uid), guild=guild, channel=channel,
        response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )


def fields(embed):
    return {f.name: f.value for f in embed.fields}


def submit(modal, inter):
    asyncio.run(modal.on_submit(inter))


# --- cogs/base.py : modal_allowed ---

def test_modal_allowed_requires_identity_guild_and_permission():
    guild = Guild(members=[user(MOD_ID)])
    allowed = cog_for(guild, allowed=True)
    assert modal_allowed(allowed, interaction(guild, MOD_ID), "embed", MOD_ID) is True

    assert modal_allowed(allowed, interaction(guild, MOD_ID), "embed", OTHER_ID) is False  # autre membre que l'auteur
    assert modal_allowed(cog_for(guild, allowed=False), interaction(guild, MOD_ID), "embed", MOD_ID) is False  # rôle retiré
    assert modal_allowed(allowed, interaction(guild, MOD_ID, as_user=user(OTHER_ID)), "embed", OTHER_ID) is False  # hors cache
    in_dm = interaction(guild, MOD_ID)
    in_dm.guild = None
    assert modal_allowed(allowed, in_dm, "embed", MOD_ID) is False  # en MP
    no_mod_cog = SimpleNamespace(bot=SimpleNamespace(get_cog=lambda name: None))
    assert modal_allowed(no_mod_cog, interaction(guild, MOD_ID), "embed", MOD_ID) is False  # cog Moderation absent


# --- /embed ---

def filled_embed_modal(cog):
    modal = EmbedModal(cog, MOD_ID)
    modal.title_input._value = "Annonce importante"
    modal.desc_input._value = "Soirée samedi :tada:"
    modal.image_input._value = "https://exemple.com/image.png"
    return modal


def test_embed_modal_refuses_its_author_if_the_staff_role_was_removed():
    guild = Guild(members=[user(MOD_ID)])
    cog = cog_for(guild, allowed=False)
    channel = SimpleNamespace(send=AsyncMock())
    inter = interaction(guild, MOD_ID, channel=channel)

    submit(filled_embed_modal(cog), inter)

    channel.send.assert_not_awaited()  # rien de publié sous l'identité du bot
    assert inter.response.send_message.await_args.args[0] == TEXTS["permission_denied"]


def test_embed_modal_refuses_someone_else_even_with_the_permission():
    guild = Guild(members=[user(MOD_ID)])
    cog = cog_for(guild, allowed=True)
    channel = SimpleNamespace(send=AsyncMock())
    inter = interaction(guild, MOD_ID, channel=channel, as_user=user(OTHER_ID))

    submit(filled_embed_modal(cog), inter)

    channel.send.assert_not_awaited()
    assert inter.response.send_message.await_args.args[0] == TEXTS["permission_denied"]


def test_embed_is_published_and_logged_with_its_content():
    """L'embed paraît sous l'identité du bot : la trace montre le titre, la description,
    l'image et le message publié."""
    guild = Guild(members=[user(MOD_ID)])
    log_channel = LogChannel()
    logs = SimpleNamespace(_get_log_channel=lambda kind: log_channel if kind == "action" else None,
                           _footer=lambda log_type, entity_id: f"#L105 • ID: {entity_id}")
    cog = cog_for(guild, allowed=True, logs=logs)
    published = SimpleNamespace(jump_url="https://discord.com/channels/5/9/100")
    channel = SimpleNamespace(send=AsyncMock(return_value=published))
    inter = interaction(guild, MOD_ID, channel=channel)

    submit(filled_embed_modal(cog), inter)

    sent = channel.send.await_args.kwargs["embed"]
    assert sent.title == "Annonce importante" and "🎉" in sent.description
    assert sent.image.url == "https://exemple.com/image.png"
    assert inter.followup.send.await_args.args[0] == TEXTS["embed_sent_ok"]

    log = log_channel.embeds[0]
    f = fields(log)
    assert f["Titre"] == "Annonce importante"
    assert f["Description"].startswith("Soirée samedi")
    assert f["Image"] == "https://exemple.com/image.png"
    assert f["Message publié"] == published.jump_url
    assert f["Par"] == f"<@{MOD_ID}>"


def test_embed_log_truncates_a_long_description():
    guild = Guild(members=[user(MOD_ID)])
    log_channel = LogChannel()
    logs = SimpleNamespace(_get_log_channel=lambda kind: log_channel, _footer=lambda log_type, entity_id: "#L105")
    cog = cog_for(guild, allowed=True, logs=logs)
    channel = SimpleNamespace(send=AsyncMock(return_value=SimpleNamespace(jump_url="url")))
    modal = filled_embed_modal(cog)
    modal.desc_input._value = "x" * 4000

    submit(modal, interaction(guild, MOD_ID, channel=channel))

    assert len(fields(log_channel.embeds[0])["Description"]) <= 1000  # un champ d'embed ne dépasse pas 1024


# --- /gcreate ---

def filled_giveaway_modal(cog, authorized_id=MOD_ID):
    modal = GiveawayModal(cog, authorized_id)
    modal.time_input._value = "10min"
    modal.winners_input._value = "2"
    modal.prize_input._value = "Nitro"
    return modal


def test_giveaway_modal_refuses_its_author_if_the_staff_role_was_removed():
    guild = Guild(members=[user(MOD_ID)])
    cog = SimpleNamespace(bot=cog_for(guild, allowed=False).bot, create_giveaway=AsyncMock(return_value="1"))

    submit(filled_giveaway_modal(cog), interaction(guild, MOD_ID))

    cog.create_giveaway.assert_not_awaited()


def test_giveaway_modal_refuses_someone_else():
    guild = Guild(members=[user(MOD_ID)])
    cog = SimpleNamespace(bot=cog_for(guild, allowed=True).bot, create_giveaway=AsyncMock(return_value="1"))

    submit(filled_giveaway_modal(cog, OTHER_ID), interaction(guild, MOD_ID))  # ouvert par un autre modérateur

    cog.create_giveaway.assert_not_awaited()


def test_giveaway_modal_creates_when_allowed():
    guild = Guild(members=[user(MOD_ID)])
    cog = SimpleNamespace(bot=cog_for(guild, allowed=True).bot, create_giveaway=AsyncMock(return_value="7"))
    inter = interaction(guild, MOD_ID)

    submit(filled_giveaway_modal(cog), inter)

    cog.create_giveaway.assert_awaited_once()
    assert cog.create_giveaway.await_args.args[1:] == ("Nitro", "", 2, timedelta(minutes=10))
    assert inter.followup.send.await_args.args[0] == TEXTS["giveaway_created_ok"].format(gid="7")
