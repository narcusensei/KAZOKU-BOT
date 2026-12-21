# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Modération : traçabilité et intégrité du registre des sanctions.

- commande refusée → trace « qui / laquelle / pourquoi » (#L110)
- suppression totale → confirmation obligatoire ; suppression ciblée → la sanction
  visée doit toujours être celle affichée
- raison tronquée : l'historique d'un membre reste toujours affichable
- contournement 2FA → seule une restitution impossible est tracée (#L113) ; le retrait
  des rôles et leur restitution réussie n'ont pas de log propre (déjà dans d'autres logs)

Aucun réseau : guildes, membres et salon de log factices, fichiers de données isolés.
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

import cogs.moderation as moderation
from cogs.logs.helpers import _log_id_for, get_timestamp
from cogs.moderation import (
    ConfirmDeleteAllView, MainSanctionView, Moderation, SpecificSanctionView,
    add_sanction_data, sanction_key,
)
from settings import MAX_REASON_LENGTH, ROLE_ADMIN, TEXTS

TARGET_ID = 10
MOD_ID = 20
OWNER_ID = 1
CHANNEL_ID = 500


# --- objets factices ---

def role(rid, name="Rôle", position=1, **perms):
    return SimpleNamespace(
        id=rid, name=name, position=position, mention=f"<@&{rid}>",
        permissions=discord.Permissions(**perms), is_bot_managed=lambda: False,
    )


def member(uid, name="Quelqu'un", roles=(), top_role=1):
    return SimpleNamespace(
        id=uid, name=name, display_name=name, mention=f"<@{uid}>", bot=False,
        roles=list(roles), top_role=top_role, guild=None, timed_out_until=None,
        display_avatar=SimpleNamespace(url=None),
        add_roles=AsyncMock(), remove_roles=AsyncMock(), edit=AsyncMock(),
    )


class Guild:
    def __init__(self, members=(), roles=(), owner_id=OWNER_ID):
        self.id = 5
        self.owner_id = owner_id
        self._members = {m.id: m for m in members}
        self._roles = {r.id: r for r in roles}
        self.me = SimpleNamespace(top_role=role(99, "K4ZK-BOT", position=100))
        self.default_role = role(self.id, "@everyone", position=0)
        for m in members:
            m.guild = self

    def get_member(self, uid):
        return self._members.get(uid)

    async def fetch_member(self, uid):
        raise discord.NotFound.__new__(discord.NotFound)

    def get_role(self, rid):
        return self._roles.get(rid)


class LogChannel:
    def __init__(self):
        self.embeds = []

    async def send(self, content=None, *, embed=None, **kwargs):
        self.embeds.append(embed)


def logs_cog(channels):
    """Cog Logs factices : footers réels (logID + horodatage), salons observés."""
    return SimpleNamespace(
        _get_log_channel=lambda kind: channels.get(kind),
        _footer=lambda log_type, entity_id: f"{_log_id_for(log_type)} • ID: {entity_id} • {get_timestamp()}",
        _footer_custom=lambda log_type, label, entity_id: f"{_log_id_for(log_type)} • {label}: {entity_id} • {get_timestamp()}",
        log_command_use=AsyncMock(),
    )


class Bot:
    def __init__(self, guild, logs, mod_cog):
        self._guild = guild
        self._cogs = {"Logs": logs, "Moderation": mod_cog}

    def get_cog(self, name):
        return self._cogs.get(name)

    def get_guild(self, gid):
        return self._guild if gid == self._guild.id else None


def ctx_for(guild, author, *, interaction=None):
    async def send(content=None, **kwargs):
        sent = SimpleNamespace(content=content, kwargs=kwargs, delete=AsyncMock())
        channel.sent.append(sent)
        return sent

    channel = SimpleNamespace(id=CHANNEL_ID, mention=f"<#{CHANNEL_ID}>", sent=[])
    channel.send = send
    return SimpleNamespace(guild=guild, channel=channel, author=author, interaction=interaction, send=send)


def interaction(user, client):
    return SimpleNamespace(
        user=user, client=client, guild=None,
        response=SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock()),
    )


def fields(embed):
    return {f.name: f.value for f in embed.fields}


async def click(view, item_name, inter, *, select=None):
    """Déclenche un bouton ou une liste d'une vue comme le ferait Discord (discord.py 2.7).

    `select` : valeur que le modérateur choisit dans la liste.
    """
    item = getattr(view, item_name)
    if select is not None:
        item._values = [select]  # attribut relu par Select.values (propriété sans setter)
    await item.callback(inter)


def sanction(kind="Ban", reason="spam", date="01/01/2026 12:00", moderator="Modo"):
    return {"type": kind, "reason": reason, "duration": "", "date": date, "moderator": moderator}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Un cog Moderation, son registre isolé, ses deux salons de log."""
    channels = {"command": LogChannel(), "sanction": LogChannel()}
    w = SimpleNamespace(channels=channels, command=channels["command"], sanction_log=channels["sanction"])
    w.bot = SimpleNamespace(_cogs={"Logs": logs_cog(channels)})
    w.bot.get_cog = lambda name: w.bot._cogs.get(name)
    w.bot.get_guild = lambda gid: None
    w.cog = Moderation(w.bot)
    w.bot._cogs["Moderation"] = w.cog
    w.warnings = tmp_path / "warnings.json"
    w.restores = tmp_path / "role_restore.json"
    monkeypatch.setattr(moderation, "WARNINGS_FILE", str(w.warnings))
    monkeypatch.setattr(Moderation, "ROLE_RESTORE_FILE", str(w.restores))
    monkeypatch.setattr(moderation, "_role_restore_lock", asyncio.Lock())
    return w


def registry(w):
    return json.loads(w.warnings.read_text(encoding="utf-8")) if w.warnings.exists() else {}


def write_registry(w, data):
    w.warnings.write_text(json.dumps(data), encoding="utf-8")


# --- commandes refusées (#L110) ---

def test_denied_command_is_traced_with_who_and_which(world):
    intruder = member(7, "Intrus")
    guild = Guild(members=[intruder])
    ctx = ctx_for(guild, intruder)

    assert asyncio.run(world.cog.check_permission(ctx, "ban")) is False

    log = world.command.embeds[0]
    assert log.author.name == "Intrus"  # qui
    assert TEXTS["command_denied_title"] in log.title
    f = fields(log)
    assert f["Commande"] == "`+ban`"  # laquelle
    assert f["Motif du refus"] == TEXTS["command_denied_no_permission"]  # pourquoi
    assert f["Par"] == "<@7>"
    assert f["Salon"] == f"<#{CHANNEL_ID}>"
    assert log.footer.text.startswith("#L110 • ID: 7 • ")


def test_denied_slash_command_shows_the_slash_form(world):
    intruder = member(7, "Intrus")
    ctx = ctx_for(Guild(members=[intruder]), intruder, interaction=object())

    assert asyncio.run(world.cog.check_permission(ctx, "clear")) is False
    assert fields(world.command.embeds[0])["Commande"] == "`/clear`"


def test_authorized_command_leaves_no_denial_trace(world):
    staff = member(7, "Staff", roles=[SimpleNamespace(id=ROLE_ADMIN)])
    ctx = ctx_for(Guild(members=[staff]), staff)

    assert asyncio.run(world.cog.check_permission(ctx, "ban")) is True
    assert world.command.embeds == []


def test_repeated_denials_are_traced_once_per_window(world):
    intruder = member(7, "Intrus")
    ctx = ctx_for(Guild(members=[intruder]), intruder)

    for _ in range(5):
        assert asyncio.run(world.cog.check_permission(ctx, "ban")) is False
    assert len(world.command.embeds) == 1  # le spam ne noie pas le salon de log

    # Une autre commande, elle, est bien tracée
    assert asyncio.run(world.cog.check_permission(ctx, "kick")) is False
    assert len(world.command.embeds) == 2


def test_denial_is_traced_again_after_the_window(world):
    intruder = member(7, "Intrus")
    ctx = ctx_for(Guild(members=[intruder]), intruder)
    asyncio.run(world.cog.check_permission(ctx, "ban"))

    world.cog._denied_logged[(7, "ban")] -= timedelta(minutes=11)
    asyncio.run(world.cog.check_permission(ctx, "ban"))
    assert len(world.command.embeds) == 2


def test_denied_sanction_names_the_target(world):
    """Hiérarchie refusée : la trace dit bien QUI a tenté de sanctionner QUI."""
    author = member(MOD_ID, "Modo", top_role=5)
    author.roles = [SimpleNamespace(id=ROLE_ADMIN)]
    target = member(TARGET_ID, "Cible", top_role=9)  # au-dessus de l'auteur
    ctx = ctx_for(Guild(members=[author, target]), author)

    allowed, error = asyncio.run(world.cog.check_sanction_possible(ctx, target, "ban"))

    assert allowed is False
    assert TEXTS["cannot_sanction_higher"].format(target="Cible") == error
    f = fields(world.command.embeds[0])
    assert f["Cible"] == f"<@{TARGET_ID}>"
    assert f["Motif du refus"] == TEXTS["command_denied_hierarchy"]


def test_denied_sanction_of_the_owner_is_traced(world):
    author = member(MOD_ID, "Modo", top_role=50)
    author.roles = [SimpleNamespace(id=ROLE_ADMIN)]
    owner = member(OWNER_ID, "Owner", top_role=1)
    ctx = ctx_for(Guild(members=[author, owner]), author)

    allowed, _ = asyncio.run(world.cog.check_sanction_possible(ctx, owner, "kick"))

    assert allowed is False
    assert fields(world.command.embeds[0])["Motif du refus"] == TEXTS["command_denied_owner"]


def test_denied_command_in_dm_is_traced_without_a_guild(world):
    stranger = SimpleNamespace(
        id=7, display_name="Intrus", mention="<@7>", display_avatar=SimpleNamespace(url=None),
    )
    ctx = ctx_for(None, stranger)
    ctx.channel = SimpleNamespace(id=99)  # salon privé : pas de mention

    assert asyncio.run(world.cog.check_permission(ctx, "ban")) is False

    f = fields(world.command.embeds[0])
    assert f["Motif du refus"] == f["Salon"] == TEXTS["command_denied_outside"]
    assert f["Par"] == "<@7>"


# --- suppression totale : confirmation obligatoire ---

def test_delete_all_no_longer_erases_in_one_click(world):
    write_registry(world, {"42": [sanction(), sanction("Kick", "insultes")]})
    mod = member(MOD_ID, "Modo")
    inter = interaction(mod, SimpleNamespace(get_cog=lambda name: None))

    asyncio.run(click(MainSanctionView("42"), "delete_all_button", inter))

    assert len(registry(world)["42"]) == 2  # rien d'effacé : on demande confirmation
    inter.response.edit_message.assert_awaited_once()
    kwargs = inter.response.edit_message.await_args.kwargs
    assert isinstance(kwargs["view"], ConfirmDeleteAllView)
    assert "2" in kwargs["embed"].description and "<@42>" in kwargs["embed"].description


def test_cancelled_confirmation_deletes_nothing(world):
    write_registry(world, {"42": [sanction()]})
    inter = interaction(member(MOD_ID, "Modo"), SimpleNamespace(get_cog=lambda name: None))
    view = ConfirmDeleteAllView("42")

    asyncio.run(click(view, "cancel", inter))

    assert registry(world)["42"]  # historique intact
    assert inter.response.edit_message.await_args.kwargs["content"] == TEXTS["select_delete_all_cancelled"]


def test_confirmed_deletion_erases_the_history_and_is_logged(world):
    write_registry(world, {"42": [sanction(), sanction()], "43": [sanction()]})
    mod_cog = SimpleNamespace(_log_sanction_deleted=AsyncMock())
    inter = interaction(member(MOD_ID, "Modo"), SimpleNamespace(get_cog=lambda name: mod_cog))
    view = ConfirmDeleteAllView("42")

    async def scenario():
        await click(view, "confirm", inter)
        await asyncio.sleep(0)  # laisse tourner la tâche de log

    asyncio.run(scenario())

    assert list(registry(world)) == ["43"]  # seul l'historique visé est effacé
    mod_cog._log_sanction_deleted.assert_awaited_once()
    assert mod_cog._log_sanction_deleted.await_args.kwargs["count"] == 2


def test_delete_all_with_nothing_to_delete_does_not_ask(world):
    write_registry(world, {})
    inter = interaction(member(MOD_ID, "Modo"), SimpleNamespace(get_cog=lambda name: None))

    asyncio.run(click(MainSanctionView("42"), "delete_all_button", inter))

    inter.response.edit_message.assert_not_awaited()
    assert inter.response.send_message.await_args.args[0] == TEXTS["nothing_to_delete"]


# --- suppression ciblée : la sanction visée doit être celle affichée ---

def test_select_deletes_the_sanction_shown_in_the_list(world):
    data = {"42": [sanction("Ban", "a", "01/01/2026 12:00"), sanction("Kick", "b", "02/01/2026 12:00"),
                   sanction("Mute", "c", "03/01/2026 12:00")]}
    write_registry(world, data)
    shown = sanction_key(1, data["42"][1])  # le modérateur a vu « Kick du 02/01 »
    inter = interaction(member(MOD_ID, "Modo"), SimpleNamespace(get_cog=lambda name: None))
    view = SpecificSanctionView("42")

    asyncio.run(click(view, "select_callback", inter, select=shown))

    remaining = registry(world)["42"]
    assert [s["type"] for s in remaining] == ["Ban", "Mute"]  # c'est bien le Kick qui est parti


def test_select_refuses_when_the_list_moved_meanwhile(world):
    data = {"42": [sanction("Ban", "a", "01/01/2026 12:00"), sanction("Kick", "b", "02/01/2026 12:00"),
                   sanction("Mute", "c", "03/01/2026 12:00")]}
    write_registry(world, data)
    shown = sanction_key(1, data["42"][1])  # « Kick du 02/01 » affiché
    # Pendant ce temps, un autre modérateur efface le premier Ban : la position 1 est maintenant le Mute
    write_registry(world, {"42": [data["42"][1], data["42"][2]]})
    del data["42"][0]
    inter = interaction(member(MOD_ID, "Modo"), SimpleNamespace(get_cog=lambda name: None))
    view = SpecificSanctionView("42")

    asyncio.run(click(view, "select_callback", inter, select=shown))

    assert [s["type"] for s in registry(world)["42"]] == ["Kick", "Mute"]  # rien effacé
    assert inter.response.send_message.await_args.args[0] == TEXTS["sanction_list_changed"]


# --- raison tronquée : l'historique reste affichable ---

def test_long_reason_is_truncated_at_storage(world):
    add_sanction_data(42, "Avertissement", "x" * 3000, "Modo")

    stored = registry(world)["42"][0]["reason"]
    assert len(stored) == MAX_REASON_LENGTH and stored.endswith("...")


def test_sanctionliste_still_fits_in_an_embed_with_old_long_reasons(world):
    """Anciens enregistrements non tronqués : 10 raisons de 1500 caractères."""
    write_registry(world, {"42": [sanction("Avertissement", "x" * 1500, f"01/0{i}-/2026 12:00") for i in range(10)]})
    owner = member(OWNER_ID, "Owner")  # l'owner passe toujours le check de permission
    ctx = ctx_for(Guild(members=[owner]), owner)
    target = SimpleNamespace(id=42, name="Cible")

    asyncio.run(Moderation.sanctionliste_slash.callback(world.cog, ctx, target))

    embed = ctx.channel.sent[0].kwargs["embed"]
    assert max(len(f.value) for f in embed.fields) <= 1024
    assert len(embed) <= 6000


# --- contournement 2FA : seule une restitution impossible est tracée (#L113) ---

@pytest.fixture
def fast(monkeypatch):
    """asyncio.sleep instantané, mais qui laisse toujours la main à la boucle."""
    real_sleep = asyncio.sleep

    async def instant(delay, *args, **kwargs):
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", instant)


def staff_member(uid=TARGET_ID):
    target = member(uid, "StaffMuté", roles=[role(10, "Modo", kick_members=True), role(11, "Admin", administrator=True)])
    Guild(members=[target])
    return target


def test_strip_is_not_logged(world, fast):
    """Le retrait figure déjà dans le log de la sanction et dans celui des rôles du membre."""
    target = staff_member()
    target.edit.side_effect = [discord.Forbidden.__new__(discord.Forbidden), None]  # refusé tant que les rôles sont là
    world.cog._schedule_role_restore = AsyncMock()
    mod = member(MOD_ID, "Modo", top_role=50)
    mute_end = datetime.now(timezone.utc) + timedelta(hours=2)

    async def scenario():
        applied = await world.cog._apply_sanction_with_role_strip(ctx_for(target.guild, mod), target, "mute", mute_end=mute_end)
        await asyncio.sleep(0)
        return applied

    assert asyncio.run(scenario()) is True
    target.remove_roles.assert_awaited_once()
    world.cog._schedule_role_restore.assert_awaited_once()
    assert world.sanction_log.embeds == []  # la sanction et le retrait ont déjà leur log


def test_restoration_is_not_logged(world, fast):
    """Les rôles rendus apparaissent dans le log « RÔLES AJOUTÉS » du membre."""
    guild = Guild(members=[staff_member()], roles=[role(10, "Modo"), role(11, "Admin")])
    world.bot.get_guild = lambda gid: guild
    world.restores.write_text(json.dumps({str(TARGET_ID): {
        "guild_id": 5, "role_ids": [10, 11, 77],  # 77 : rôle supprimé depuis
        "restore_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
    }}), encoding="utf-8")

    asyncio.run(world.cog._restore_roles_now(TARGET_ID))
    asyncio.run(asyncio.sleep(0))

    guild.get_member(TARGET_ID).add_roles.assert_awaited_once_with(
        guild.get_role(10), guild.get_role(11), reason="Fin de mute — restauration des rôles de modération")
    assert world.sanction_log.embeds == []


def test_member_gone_for_a_day_is_traced(world, fast):
    """Membre introuvable pendant 24 h : restitution abandonnée, le personnel doit le savoir."""
    guild = Guild(roles=[role(10, "Modo"), role(11, "Admin")])
    world.bot.get_guild = lambda gid: guild
    world.restores.write_text(json.dumps({str(TARGET_ID): {
        "guild_id": 5, "role_ids": [10, 77],  # 77 : rôle supprimé depuis
        "miss_count": 23,
        "restore_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
    }}), encoding="utf-8")

    asyncio.run(world.cog._restore_roles_now(TARGET_ID))
    asyncio.run(asyncio.sleep(0))

    assert json.loads(world.restores.read_text(encoding="utf-8")) == {}  # abandonné
    log = world.sanction_log.embeds[0]
    assert TEXTS["mod_roles_restore_failed_title"] in log.title
    assert fields(log)["Utilisateur"] == f"<@{TARGET_ID}>"
    assert fields(log)["Rôles staff"] == "<@&10>"  # le rôle supprimé depuis n'est plus cité
    assert fields(log)["Détail"] == TEXTS["mod_roles_restore_failed_left"]
    assert log.footer.text.startswith("#L113 • Membre: 10 • ")


def test_abandoned_restoration_is_traced(world, fast):
    """5 échecs de restitution : le personnel doit le savoir (ce n'était qu'en console)."""
    guild = Guild(members=[staff_member()], roles=[role(10, "Modo")])
    world.bot.get_guild = lambda gid: guild
    guild.get_member(TARGET_ID).add_roles.side_effect = discord.Forbidden.__new__(discord.Forbidden)
    world.restores.write_text(json.dumps({str(TARGET_ID): {
        "guild_id": 5, "role_ids": [10], "retry_count": 4,
        "restore_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
    }}), encoding="utf-8")

    asyncio.run(world.cog._restore_roles_now(TARGET_ID))
    asyncio.run(asyncio.sleep(0))

    assert json.loads(world.restores.read_text(encoding="utf-8")) == {}  # abandonné
    log = world.sanction_log.embeds[0]
    assert TEXTS["mod_roles_restore_failed_title"] in log.title
    assert fields(log)["Détail"] == TEXTS["mod_roles_restore_failed_retries"]
    assert log.footer.text.startswith("#L113 • Membre: 10 • ")


def test_double_failure_after_a_strip_is_traced(world, fast):
    target = staff_member()
    target.edit.side_effect = discord.Forbidden.__new__(discord.Forbidden)  # la sanction échoue toujours
    target.add_roles.side_effect = discord.Forbidden.__new__(discord.Forbidden)  # … et la restitution aussi
    mod = member(MOD_ID, "Modo", top_role=50)
    mute_end = datetime.now(timezone.utc) + timedelta(hours=2)

    async def scenario():
        applied = await world.cog._apply_sanction_with_role_strip(ctx_for(target.guild, mod), target, "mute", mute_end=mute_end)
        return applied

    assert asyncio.run(scenario()) is False
    log = world.sanction_log.embeds[0]
    assert TEXTS["mod_roles_restore_failed_title"] in log.title
    assert fields(log)["Détail"].startswith("La sanction a échoué")
