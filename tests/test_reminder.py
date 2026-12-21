# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Rappels : cible @everyone refusée, permission revérifiée à la soumission, suppression totale confirmée.

Aucun réseau : formulaire soumis avec des objets factices, fichier de données isolé.
"""

import asyncio
import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import cogs.reminder as reminder
from cogs.reminder import Reminder, ReminderConfirmDeleteAllView, ReminderListView, ReminderModal
from settings import GUILD_ID, TEXTS

MOD_ID = 20
OTHER_ID = 21
TEAM_ROLE_ID = 1244739496751403008  # vrai format d'ID de rôle : le formulaire attend 15 à 25 chiffres


# --- objets factices ---

def role(rid):
    """Rôle factice : le formulaire ne consulte que `is_default`."""
    return SimpleNamespace(id=rid, mention=f"<@&{rid}>", is_default=lambda: rid == GUILD_ID)


class Guild:
    def __init__(self, roles=(), members=()):
        self.id = GUILD_ID
        self._roles = {r.id: r for r in roles}
        self._members = {m.id: m for m in members}

    def get_role(self, rid):
        return self._roles.get(rid)

    def get_member(self, uid):
        return self._members.get(uid)


def user(uid, name="Modo"):
    return SimpleNamespace(id=uid, display_name=name, mention=f"<@{uid}>",
                           display_avatar=SimpleNamespace(url=None))


def interaction(member, guild):
    return SimpleNamespace(
        user=member, guild=guild, client=None,
        channel=SimpleNamespace(guild=guild, id=9, send=AsyncMock()),
        response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), edit_message=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )


def bot_for(guild, *, allowed, logs=None):
    mod_cog = SimpleNamespace(member_has_permission=lambda g, m, command: allowed)
    cogs = {"Moderation": mod_cog, "Logs": logs}
    return SimpleNamespace(get_cog=lambda name: cogs.get(name), get_guild=lambda gid: guild,
                           user=SimpleNamespace(id=777), wait_until_ready=AsyncMock())


async def click(view, item_name, inter):
    """Déclenche un bouton d'une vue comme le ferait Discord (discord.py 2.7)."""
    await getattr(view, item_name).callback(inter)


# --- formulaire : cible et permission ---

def filled_modal(cog, authorized_id, *, role_text=str(TEAM_ROLE_ID)):
    modal = ReminderModal(cog, authorized_id)
    modal.interval_input._value = "1h"
    modal.role_input._value = role_text
    modal.name_input._value = "Réunion"
    return modal


def test_everyone_cannot_be_the_target_of_a_reminder():
    """Sans ce refus, un Modo ferait mentionner @everyone par le bot à chaque intervalle."""
    guild = Guild(roles=[role(GUILD_ID)])
    cog = SimpleNamespace(bot=bot_for(guild, allowed=True), create_reminder=AsyncMock(return_value="1"))
    inter = interaction(user(MOD_ID), guild)

    asyncio.run(filled_modal(cog, MOD_ID, role_text=str(GUILD_ID)).on_submit(inter))

    cog.create_reminder.assert_not_awaited()
    assert inter.response.send_message.await_args.args[0] == TEXTS["reminder_role_everyone"]


def test_ordinary_role_is_accepted():
    guild = Guild(roles=[role(TEAM_ROLE_ID), role(GUILD_ID)], members=[user(MOD_ID)])
    cog = SimpleNamespace(bot=bot_for(guild, allowed=True), create_reminder=AsyncMock(return_value="3"))
    inter = interaction(user(MOD_ID), guild)

    asyncio.run(filled_modal(cog, MOD_ID).on_submit(inter))

    cog.create_reminder.assert_awaited_once()
    args = cog.create_reminder.await_args.args  # (source, nom, description, rôle, intervalle)
    assert args[2:] == ("", TEAM_ROLE_ID, timedelta(hours=1))
    assert inter.followup.send.await_args.args[0] == TEXTS["reminder_created_ok"]


def test_modal_refuses_its_author_if_the_staff_role_was_removed():
    """Le formulaire est ouvert, le rôle staff disparaît, le formulaire est soumis : refus."""
    guild = Guild(roles=[role(TEAM_ROLE_ID)], members=[user(MOD_ID)])
    cog = SimpleNamespace(bot=bot_for(guild, allowed=False), create_reminder=AsyncMock(return_value="1"))
    inter = interaction(user(MOD_ID), guild)

    asyncio.run(filled_modal(cog, MOD_ID).on_submit(inter))

    cog.create_reminder.assert_not_awaited()
    assert inter.response.send_message.await_args.args[0] == TEXTS["permission_denied"]


def test_modal_refuses_someone_else_even_with_the_permission():
    guild = Guild(roles=[role(TEAM_ROLE_ID)], members=[user(MOD_ID)])
    cog = SimpleNamespace(bot=bot_for(guild, allowed=True), create_reminder=AsyncMock(return_value="1"))
    inter = interaction(user(MOD_ID), guild)

    asyncio.run(filled_modal(cog, OTHER_ID).on_submit(inter))  # ouvert par un autre modérateur

    cog.create_reminder.assert_not_awaited()
    assert inter.response.send_message.await_args.args[0] == TEXTS["permission_denied"]


# --- suppression totale : confirmation obligatoire ---

@pytest.fixture
def world(tmp_path, monkeypatch):
    """Le vrai cog Reminder, son fichier isolé, sa boucle arrêtée en fin de test."""
    path = tmp_path / "reminders.json"
    monkeypatch.setattr(reminder, "REMINDERS_FILE", str(path))
    monkeypatch.setattr(reminder, "_reminders_lock", asyncio.Lock())
    guild = Guild(members=[user(MOD_ID), user(OTHER_ID)])
    logs = SimpleNamespace(_get_log_channel=lambda kind: None)
    w = SimpleNamespace(path=path, guild=guild)
    asyncio.run(_start(w, guild, logs))
    yield w
    w.cog.cog_unload()


async def _start(w, guild, logs):
    w.cog = Reminder(bot_for(guild, allowed=True, logs=logs))


def write(world, count):
    reminders = {str(i): {"name": f"Rappel {i}", "role_id": TEAM_ROLE_ID, "interval_seconds": 3600}
                 for i in range(1, count + 1)}
    world.path.write_text(json.dumps({"next_id": count + 1, "reminders": reminders}), encoding="utf-8")


def stored(world):
    return json.loads(world.path.read_text(encoding="utf-8"))["reminders"]


def test_purge_asks_for_confirmation_first(world):
    write(world, 2)
    inter = interaction(user(MOD_ID), world.guild)

    asyncio.run(click(world.cog._build_reminder_list_view(user(MOD_ID)), "delete_all", inter))

    assert len(stored(world)) == 2  # rien supprimé
    kwargs = inter.response.edit_message.await_args.kwargs
    assert isinstance(kwargs["view"], ReminderConfirmDeleteAllView)
    assert "2" in kwargs["embed"].description


def test_confirmed_purge_deletes_everything_and_says_how_many(world):
    write(world, 3)
    inter = interaction(user(MOD_ID), world.guild)

    asyncio.run(click(ReminderConfirmDeleteAllView(world.cog, MOD_ID), "confirm", inter))

    assert stored(world) == {}
    assert inter.response.edit_message.await_args.kwargs["content"] == TEXTS["reminder_deleted_count"].format(count=3)


def test_cancelled_purge_keeps_everything_and_returns_to_the_list(world):
    write(world, 2)
    inter = interaction(user(MOD_ID), world.guild)

    asyncio.run(click(ReminderConfirmDeleteAllView(world.cog, MOD_ID), "cancel", inter))

    assert len(stored(world)) == 2
    kwargs = inter.response.edit_message.await_args.kwargs
    assert isinstance(kwargs["view"], ReminderListView)
    assert "Rappel 1" in kwargs["embed"].description and "Rappel 2" in kwargs["embed"].description


def test_confirmation_buttons_refuse_another_member(world):
    """Discord appelle interaction_check avant tout bouton : un autre membre est refusé là."""
    write(world, 2)
    view = ReminderConfirmDeleteAllView(world.cog, MOD_ID)
    intruder = interaction(user(OTHER_ID), world.guild)

    assert asyncio.run(view.interaction_check(intruder)) is False

    assert len(stored(world)) == 2
    assert intruder.response.send_message.await_args.args[0] == TEXTS["permission_denied"]


def test_confirmation_view_refuses_a_member_who_is_not_its_author(world):
    write(world, 1)
    view = world.cog._build_reminder_list_view(user(MOD_ID))

    assert isinstance(view, ReminderListView)
    assert view.user_id == MOD_ID  # seules les vues de leur auteur mènent aux boutons de suppression


def test_purge_with_no_reminder_does_not_ask(world):
    write(world, 0)
    inter = interaction(user(MOD_ID), world.guild)

    asyncio.run(click(world.cog._build_reminder_list_view(user(MOD_ID)), "delete_all", inter))

    inter.response.edit_message.assert_not_awaited()
    assert inter.response.send_message.await_args.args[0] == TEXTS["reminder_list_empty"]
