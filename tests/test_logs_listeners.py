# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Exécution réelle des listeners du cog Logs, hors ligne.

Pourquoi : en production discord.py avalit les exceptions des listeners (CLAUDE.md,
« Les exceptions de listeners sont INVISIBLES »). Chaque test déclenche un listener
avec des objets Discord factices et vérifie le log produit : une exception, un import
cassé ou un attribut oublié devient un échec visible au lieu d'une fonctionnalité
morte en silence.

Aucun réseau : l'audit log est stubbé (Harness.moderator / Harness.audit_entries),
les salons de log sont des fakes qui enregistrent ce qu'on leur envoie.
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import discord
import pytest

import cogs.logs
import cogs.logs.members
from settings import CUSTOM_EMOJIS, GUILD_ID, LOG_CHANNELS, TEXTS

REAL_WAIT = asyncio.wait  # sauvegardé avant que le fixture ne remplace asyncio.sleep


# --- objets Discord factices ---

AVATAR = SimpleNamespace(url="https://cdn.test/avatar.png")


def user(uid, name="Alice", **kw):
    d = dict(id=uid, name=name, display_name=name, global_name=name, bot=False,
             display_avatar=AVATAR, mention=f"<@{uid}>")
    d.update(kw)
    return SimpleNamespace(**d)


class Role:
    """Rôle factice : hachable (clé d'un PermissionOverwrite), égalité par ID."""

    def __init__(self, rid=1, name="Role", **kw):
        self.id, self.name = rid, name
        self.mention = f"<@&{rid}>"
        self.__dict__.update(kw)

    def is_default(self):
        return False

    def __eq__(self, other):
        return isinstance(other, Role) and other.id == self.id

    def __hash__(self):
        return hash(self.id)


def guild(gid=GUILD_ID, **kw):
    """Serveur factice : `me` est le bot, `get_channel` ne connaît rien par défaut."""
    d = dict(id=gid, me=user(99, "K4ZK-BOT", bot=True), premium_subscriber_role=None,
             get_member=lambda uid: None, get_channel=lambda cid: None)
    d.update(kw)
    return SimpleNamespace(**d)


def channel(cls, cid, name, **extra):
    """Vraie instance discord.py (TextChannel, VoiceChannel, CategoryChannel, StageChannel…).

    Construite sans passer par __init__ : seuls les slots fournis sont posés. Un
    VoiceChannel n'a ainsi pas d'attribut `topic`, comme en production.
    """
    ch = cls.__new__(cls)
    slots = {s for k in cls.__mro__ for s in getattr(k, "__slots__", ())}
    values = dict(id=cid, name=name, guild=guild(), _type=0, _overwrites={}, category_id=None)
    values.update(extra)
    for key, value in values.items():
        if key in slots:
            setattr(ch, key, value)
    return ch


def voice_state(channel_=None, **flags):
    return discord.VoiceState(data=flags, channel=channel_)


class LogChannel:
    """Salon factice : enregistre tout ce qu'on lui envoie."""

    def __init__(self, cid, name="salon"):
        self.id, self.name = cid, name
        self.mention = f"<#{cid}>"
        self.sent = []  # [(content, kwargs)]
        self.guild = guild()

    async def send(self, content=None, **kwargs):
        self.sent.append((content, kwargs))
        return SentMessage()


class SentMessage:
    def __init__(self):
        self.edits = []

    async def edit(self, **kwargs):
        self.edits.append(kwargs)


class Attachment:
    def __init__(self, filename="f.txt", content_type="text/plain", data=b"data", size=4):
        self.filename, self.content_type = filename, content_type
        self.url = f"https://cdn.test/{filename}"
        self.size, self._data = size, data

    async def read(self):
        return self._data


class RawOverwrite:
    """Surcharge brute telle que la stocke Discord (ce que lit la propriété Channel.overwrites)."""

    def __init__(self, target_id, allow, deny):
        self.id, self.allow, self.deny = target_id, allow, deny

    def is_role(self):
        return True

    def is_member(self):
        return False


class Emoji:
    def __init__(self, name, eid):
        self.name, self.id = name, eid
        self.url = f"https://cdn.discordapp.com/emojis/{eid}.png"

    def __str__(self):
        return f"<:{self.name}:{self.id}>"


def message(content="", author=None, guild_=None, **kw):
    d = dict(id=10, content=content, author=author or user(1), guild=guild_ or guild(),
             channel=LogChannel(500), jump_url="https://discord.com/channels/1/500/10",
             pinned=False, attachments=[], poll=None)
    d.update(kw)
    return SimpleNamespace(**d)


def entry(action, by, target_id=None, **kw):
    """Entry d'audit log telle que la renvoie Logs._fetch_audit_rest (REST direct)."""
    d = dict(action_type=action.value if hasattr(action, "value") else int(action), user=by,
             target_id=None if target_id is None else str(target_id),
             options_id=None, options_channel_id=None, changes=[], age=0.5)
    d.update(kw)
    return d


class Harness:
    """Un cog Logs hors ligne : salons de log factices, audit log stubbé."""

    def __init__(self):
        self.bot = SimpleNamespace(
            _connection=SimpleNamespace(parsers={}),
            user=user(99, "K4ZK-BOT", bot=True),
            get_channel=lambda cid: None,
            get_guild=lambda gid: None,
            get_user=lambda uid: None,
        )
        self.cog = cogs.logs.Logs(self.bot)
        self.channels = {name: LogChannel(1000 + i, name) for i, name in enumerate(LOG_CHANNELS)}
        self.cog._get_log_channel = self.channels.get
        self.moderator = None     # réponse de « un modérateur »
        self.audit_entries = []   # réponse de « entries brutes »
        self.audit_calls = []     # appels d'audit effectués par le listener

        async def get_moderator(guild_, target_id, action_types, time_window=120, limit=100):
            self.audit_calls.append(("moderator", target_id, [a.value for a in (action_types or [])]))
            return self.moderator

        async def fetch_rest(guild_, limit=50):
            self.audit_calls.append(("rest", limit))
            return self.audit_entries

        self.cog._get_moderator_from_audit_log = get_moderator
        self.cog._fetch_audit_rest = fetch_rest

    def embeds(self, kind):
        return [kw["embed"] for _, kw in self.channels[kind].sent if "embed" in kw]

    def files(self, kind):
        return [kw["file"] for _, kw in self.channels[kind].sent if "file" in kw]

    def sent_total(self):
        return sum(len(c.sent) for c in self.channels.values())

    @staticmethod
    def fields(embed):
        return {f.name: f.value for f in embed.fields}


@pytest.fixture
def h():
    return Harness()


@pytest.fixture
def instant_sleep(monkeypatch):
    """Les délais d'attente de l'audit log (0,5 s à 2 s) deviennent instantanés."""

    async def no_sleep(_delay):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_sleep)


async def settle():
    """Laisse terminer les tâches de fond créées par un listener."""
    await REAL_WAIT([t for t in asyncio.all_tasks() if t is not asyncio.current_task()])


# ======================================================================
# core.py — API appelée par les autres cogs
# ======================================================================

def test_core_logs_a_moderation_command_with_its_prefix(h):
    asyncio.run(h.cog.log_command_use("mute", user(7, "Modo"), "+"))
    embed = h.embeds("command")[0]
    assert TEXTS["command_used_title"] in embed.title
    assert h.fields(embed)[TEXTS["command_name_field"]] == "`+mute`"
    assert h.fields(embed)[TEXTS["member_by"]] == "<@7>"
    assert embed.footer.text.startswith("#L094 • ID: 7 • ")


def test_core_writes_a_sanction_log(h):
    end = datetime.now(timezone.utc) + timedelta(hours=2)
    asyncio.run(h.cog.send_log_sanction_channel("Mute", user(5, "Cible"), user(7, "Modo"), "spam", "2h", end))
    embed = h.embeds("sanction")[0]
    assert embed.title == f'{CUSTOM_EMOJIS["sanction_red"]} **MUTE**'
    fields = h.fields(embed)
    assert fields[TEXTS["user_field"]] == "<@5>"
    assert fields[TEXTS["moderator_field"]] == "<@7>"
    assert fields[TEXTS["reason_field"]] == "spam"
    assert "2h" in fields[TEXTS["mute_end_field"]]
    assert embed.footer.text.startswith("#L004 • ID: 5 • ")


def test_core_giveaway_log_is_a_live_message(h):
    end = datetime.now(timezone.utc) + timedelta(hours=1)
    creator = user(7, "Modo")
    log_message = asyncio.run(h.cog.send_giveaway_log("?", "Nitro", "desc", end, creator))
    assert h.fields(h.embeds("giveaway")[0])[TEXTS["giveaway_participants"]] == "`0`"

    winners = [user(1, "A"), user(2, "B")]
    asyncio.run(h.cog.update_giveaway_log(log_message, "3", "Nitro", "desc", end, creator, 12, winners))
    updated = h.fields(log_message.edits[0]["embed"])
    assert updated[TEXTS["giveaway_id_field"]] == "`3`"
    assert updated[TEXTS["giveaway_participants"]] == "`12`"
    assert updated[TEXTS["giveaway_winners"]] == "<@1> <@2>"


# ======================================================================
# members.py
# ======================================================================

@pytest.fixture
def members_file(tmp_path, monkeypatch):
    """members.json déplacé hors de data/ : les tests ne touchent pas aux vraies données."""
    path = tmp_path / "members.json"
    monkeypatch.setattr(cogs.logs.members, "MEMBERS_FILE", str(path))
    return path


def test_member_join_is_recorded_and_logged(h, members_file):
    member = user(1, "Alice", guild=guild(), avatar=object(),
                  created_at=datetime.now(timezone.utc) - timedelta(days=30))
    asyncio.run(h.cog.on_member_join(member))
    assert json.loads(members_file.read_text(encoding="utf-8"))["1"]["name"] == "Alice"

    asyncio.run(h.cog.on_member_join(member))  # seconde arrivée = retour
    assert list(json.loads(members_file.read_text(encoding="utf-8"))) == ["1"]
    arrivals = h.embeds("member")
    assert TEXTS["member_join_title"] in arrivals[0].title
    assert TEXTS["member_rejoin"] in h.fields(arrivals[1])[TEXTS["info_field"]]
    assert arrivals[1].footer.text.startswith("#L032 • ID: 1 • ")


def test_member_join_flags_a_brand_new_account(h, members_file):
    member = user(2, "Neuf", guild=guild(), avatar=object(), created_at=datetime.now(timezone.utc))
    asyncio.run(h.cog.on_member_join(member))
    assert TEXTS["member_new_account"] in h.fields(h.embeds("member")[0])[TEXTS["info_field"]]


def test_member_join_preserves_an_unreadable_members_file(h, members_file):
    """members.json illisible : l'arrivée reste suivie et l'ancien fichier est préservé."""
    members_file.write_text('{"1": {"name": "Anc', encoding="utf-8")
    asyncio.run(h.cog.on_member_join(user(2, "Neuf", guild=guild(), avatar=object(), created_at=datetime.now(timezone.utc))))
    assert list(json.loads(members_file.read_text(encoding="utf-8"))) == ["2"]
    kept = list(members_file.parent.glob("members.corrupt-*.json"))
    assert len(kept) == 1 and kept[0].read_text(encoding="utf-8") == '{"1": {"name": "Anc'


def test_bot_addition_names_the_adder(h, instant_sleep):
    h.moderator = user(7, "Modo")
    asyncio.run(h.cog.on_member_join(user(55, "AutreBot", guild=guild(), bot=True)))
    embed = h.embeds("member")[0]
    assert TEXTS["member_bot_join_title"] in embed.title
    assert f"<@55> {TEXTS['member_bot_join_desc']} <@7>" == h.fields(embed)[TEXTS["voice_information"]]


def test_member_kicked_by_a_moderator_logs_a_sanction(h, instant_sleep):
    member = user(1, "Alice", guild=guild(), joined_at=datetime.now(timezone.utc) - timedelta(days=3),
                  roles=[Role(3, "Membre")])
    h.audit_entries = [entry(discord.AuditLogAction.kick, user(7, "Modo"), target_id=1)]
    asyncio.run(h.cog.on_member_remove(member))

    assert h.audit_calls == [("rest", 50)]
    sanction = h.embeds("sanction")[0]
    assert sanction.title == f'{CUSTOM_EMOJIS["sanction_red"]} **KICK**'
    assert h.fields(sanction)[TEXTS["moderator_field"]] == "<@7>"
    assert h.fields(sanction)[TEXTS["reason_field"]] == TEXTS["manual_action"]
    assert sanction.footer.text.startswith("#L003 • ID: 1 • ")

    leave = h.embeds("member")[0]
    assert TEXTS["member_leave_title"] in leave.title
    assert f"<@1> a été **{TEXTS['member_kick_reason']}** par <@7>" == h.fields(leave)[TEXTS["user_field"]]
    assert "<@&3>" in h.fields(leave)[TEXTS["member_roles"]]


def test_member_leaving_on_their_own_logs_no_sanction(h, instant_sleep):
    member = user(1, "Alice", guild=guild(), roles=[], joined_at=None)
    asyncio.run(h.cog.on_member_remove(member))
    assert h.embeds("sanction") == []
    assert f"<@1> {TEXTS['member_leave_desc']}" == h.fields(h.embeds("member")[0])[TEXTS["user_field"]]


def test_member_role_nickname_and_timeout_changes(h, instant_sleep):
    g = guild()
    h.moderator = user(7, "Modo")
    timeout_end = datetime.now(timezone.utc) + timedelta(minutes=10)
    before = user(1, "Alice", guild=g, nick=None, roles=[], timed_out_until=None)
    after = user(1, "Alice", guild=g, nick="Nouveau", roles=[Role(3, "Membre")], timed_out_until=timeout_end)

    asyncio.run(h.cog.on_member_update(before, after))

    role_log, nick_log = h.embeds("member")
    assert TEXTS["member_role_add_title"] in role_log.title
    assert h.fields(role_log)[TEXTS["member_role_field"]] == "<@&3>"
    assert h.fields(role_log)[TEXTS["member_by"]] == "<@7>"
    assert TEXTS["member_nick_title"] in nick_log.title
    assert h.fields(nick_log)[TEXTS["member_nick_old"]] == TEXTS["member_no_nick"]
    assert h.fields(nick_log)[TEXTS["member_nick_new"]] == "Nouveau"

    mute = h.embeds("sanction")[0]
    assert mute.title == f'{CUSTOM_EMOJIS["sanction_red"]} **MUTE**'
    assert h.fields(mute)[TEXTS["reason_field"]] == TEXTS["member_timeout_manual"]
    assert str(int(timeout_end.timestamp())) in h.fields(mute)[TEXTS["mute_end_field"]]


def test_self_assigned_role_is_attributed_to_the_member(h):
    g = guild()
    before = user(1, "Alice", guild=g, nick=None, roles=[], timed_out_until=None)
    after = user(1, "Alice", guild=g, nick=None, roles=[Role(3, "Couleur")], timed_out_until=None)
    asyncio.run(h.cog.on_member_update(before, after))
    assert h.fields(h.embeds("member")[0])[TEXTS["member_by"]] == "<@1>"


# ======================================================================
# messages.py
# ======================================================================

def test_edited_message_logs_before_and_after(h):
    author = user(1)
    asyncio.run(h.cog.on_message_edit(message("salut", author), message("salut tout le monde", author)))
    embed = h.embeds("message")[0]
    assert TEXTS["message_edited_title"] in embed.title
    assert h.fields(embed)[TEXTS["message_before"]] == "salut"
    assert h.fields(embed)[TEXTS["message_after"]] == "salut tout le monde"
    assert embed.footer.text.startswith("#L045 • ID: 1 • ")


def test_pin_names_the_moderator_and_unpin_stays_quiet(h, instant_sleep):
    h.moderator = user(7, "Modo")
    asyncio.run(h.cog.on_message_edit(message("règles", pinned=False), message("règles", pinned=True)))
    pinned = h.embeds("message")[0]
    assert TEXTS["pin_action"] in pinned.title
    assert h.fields(pinned)[TEXTS["pinned_by"]] == "<@7>"
    assert pinned.footer.text.startswith("#L046 • ")

    # la même personne désépine : pas besoin de la nommer à nouveau
    asyncio.run(h.cog.on_message_edit(message("règles", pinned=True), message("règles", pinned=False)))
    unpinned = h.embeds("message")[1]
    assert TEXTS["unpin_action"] in unpinned.title
    assert TEXTS["unpinned_by"] not in h.fields(unpinned)


def test_deleted_message_logs_content_and_who_deleted_it(h):
    h.moderator = user(7, "Modo")
    asyncio.run(h.cog.on_message_delete(message("salut")))
    embed = h.embeds("message")[0]
    assert TEXTS["message_deleted_title"] in embed.title
    assert h.fields(embed)[TEXTS["message_field"]] == "salut"
    assert h.fields(embed)[TEXTS["message_deleted_by"]] == "<@7>"
    assert embed.footer.text.startswith("#L042 • ID: 1 • ")


def test_author_deleting_their_own_message_names_no_moderator(h):
    h.moderator = user(1)  # c'est l'auteur lui-même
    asyncio.run(h.cog.on_message_delete(message("oups")))
    assert TEXTS["message_deleted_by"] not in h.fields(h.embeds("message")[0])


def test_deleted_attachment_is_restored_from_the_cache(h):
    msg = message("", attachments=[Attachment("image.png", "image/png")])
    asyncio.run(h.cog.on_message(msg))
    assert msg.id in h.cog._attachment_cache

    asyncio.run(h.cog.on_message_delete(msg))
    assert h.files("file")[0].filename == "image.png"
    assert h.fields(h.embeds("file")[0])[TEXTS["file_deleted_from_field"]] == "<@1>"
    assert msg.id not in h.cog._attachment_cache


def test_too_big_attachment_is_never_downloaded(h):
    msg = message("", attachments=[Attachment("gros.zip", size=10 ** 12)])
    asyncio.run(h.cog.on_message(msg))
    assert h.cog._attachment_cache == {}


def test_bulk_delete_logs_one_entry_per_message(h):
    asyncio.run(h.cog.on_bulk_message_delete([message(f"m{i}", user(i + 1)) for i in range(3)]))
    logs = h.embeds("message")
    assert [h.fields(e)[TEXTS["message_field"]] for e in logs] == ["m0", "m1", "m2"]
    assert all(TEXTS["message_clear_command"] in h.fields(e)[TEXTS["method_field"]] for e in logs)


def test_removed_reaction_logs_the_custom_emoji(h):
    h.bot.get_guild = lambda gid: guild(get_member=lambda uid: user(1, "Alice")) if gid == GUILD_ID else None
    payload = SimpleNamespace(guild_id=GUILD_ID, user_id=1, channel_id=500, message_id=10,
                              emoji=discord.PartialEmoji(name="smile", id=827923754283075584))
    asyncio.run(h.cog.on_raw_reaction_remove(payload))
    embed = h.embeds("message")[0]
    assert TEXTS["reaction_removed"] in embed.title
    assert "[smile]" in h.fields(embed)[TEXTS["reaction_emoji"]]
    assert embed.footer.text.startswith("#L049 • ID: 1 • ")


# ======================================================================
# server.py
# ======================================================================

def two_guilds(**differences):
    common = dict(id=GUILD_ID, name="Serveur", verification_level=0, explicit_content_filter=0, default_notifications=0,
                  afk_timeout=300, afk_channel=None, system_channel=None, system_channel_flags=0,
                  banner=None, description=None, premium_subscription_count=3)
    after = dict(common, **differences)
    return SimpleNamespace(**common), SimpleNamespace(**after)


def test_guild_update_logs_the_new_name(h, instant_sleep):
    h.moderator = user(7, "Modo")
    before, after = two_guilds(name="Après")
    before.name = "Avant"
    asyncio.run(h.cog.on_guild_update(before, after))
    embed = h.embeds("server")[0]
    assert TEXTS["server_edited_title"] in embed.title
    assert h.fields(embed)[TEXTS["server_name_field"]] == "`Avant` **-->** `Après`"
    assert embed.footer.text.startswith("#L050 • ID: 7 • ")


def test_guild_update_logs_a_new_system_channel(h, instant_sleep):
    before, after = two_guilds()
    before.system_channel = SimpleNamespace(mention="<#5>")
    after.system_channel = SimpleNamespace(mention="<#7>")
    asyncio.run(h.cog.on_guild_update(before, after))
    field = h.fields(h.embeds("server")[0])[TEXTS["server_system_channel_field"]]
    assert "<#5> **-->** <#7>" in field


def test_guild_update_falls_back_to_the_audit_log_for_hidden_settings(h, instant_sleep):
    """Le niveau de notification n'arrive pas dans l'événement : lu dans l'audit log (REST)."""
    before, after = two_guilds()  # identiques côté événement
    h.audit_entries = [entry(
        discord.AuditLogAction.guild_update, user(7, "Modo"),
        changes=[{"key": "default_notifications", "old_value": 0, "new_value": 1}],
    )]
    asyncio.run(h.cog.on_guild_update(before, after))
    assert h.audit_calls[0] == ("rest", 5)  # lecture de l'audit, puis recherche du modérateur
    field = h.fields(h.embeds("server")[0])[TEXTS["server_notifications_field"]]
    assert TEXTS["server_notif_mentions"] in field


def test_guild_update_restores_the_previous_banner(h, instant_sleep):
    h.cog._banner_cache[GUILD_ID] = b"GIF89a-ancienne"
    before, after = two_guilds()
    before.banner = SimpleNamespace(is_animated=lambda: False)
    after.banner = SimpleNamespace(url="https://cdn.test/banniere.png", read=lambda: _read(b"GIF89a-nouvelle"))
    asyncio.run(h.cog.on_guild_update(before, after))
    assert h.files("server")[0].filename == "old_banner.png"
    assert h.cog._banner_cache[GUILD_ID] == b"GIF89a-nouvelle"  # cache rafraîchi


async def _read(data):
    return data


# ======================================================================
# threads.py
# ======================================================================

def thread(**kw):
    d = dict(id=20, name="Mon fil", owner_id=1, guild=guild(), parent=SimpleNamespace(mention="<#500>"),
             mention="<#20>", jump_url="https://discord.com/channels/1/500/20", locked=False, archived=False,
             slowmode_delay=0, auto_archive_duration=1440)
    d.update(kw)
    return SimpleNamespace(**d)


def test_thread_creation_names_its_creator(h):
    asyncio.run(h.cog.on_thread_create(thread(guild=guild(get_member=lambda uid: user(1, "Alice")))))
    embed = h.embeds("message")[0]
    assert TEXTS["thread_created_desc"] in embed.title
    assert "**Mon fil**" in h.fields(embed)[TEXTS["voice_information"]]
    assert embed.footer.text.startswith("#L051 • ID: 1 • ")


def test_thread_lock_is_a_log_of_its_own(h, instant_sleep):
    before = thread()
    asyncio.run(h.cog.on_thread_update(before, thread(locked=True)))
    embed = h.embeds("message")[0]
    assert TEXTS["thread_locked_title"] in embed.title
    assert embed.footer.text.startswith("#L083 • ")


def test_thread_with_several_changes_groups_them(h, instant_sleep):
    before = thread()
    asyncio.run(h.cog.on_thread_update(before, thread(name="Nouveau nom", locked=True)))
    embed = h.embeds("message")[0]
    assert TEXTS["thread_modified_title"] in embed.title
    assert TEXTS["multiple_modifications_desc"] in embed.description
    assert len(embed.fields) == 5  # 2 modifications + salon parent + fil + lien


# ======================================================================
# channels.py
# ======================================================================

def test_text_channel_creation_names_the_category_and_the_creator(h, instant_sleep):
    h.moderator = user(7, "Modo")
    category = channel(discord.CategoryChannel, 7, "Catégorie")
    text = channel(discord.TextChannel, 600, "général", category_id=7)
    text.guild = guild(get_channel=lambda cid: category if cid == 7 else None)
    asyncio.run(h.cog.on_guild_channel_create(text))
    embed = h.embeds("channel")[0]
    assert embed.title == f'{CUSTOM_EMOJIS["channel_created"]} **CHANNEL TEXTE CRÉÉ**'
    info = h.fields(embed)[TEXTS["voice_information"]]
    assert "<#600>" in info and "<@7>" in info and "<#7>" in info
    assert embed.footer.text.startswith("#L054 • ID: 7 • ")

    asyncio.run(h.cog.on_guild_channel_delete(text))
    assert "**CHANNEL TEXTE SUPPRIMÉ**" in h.embeds("channel")[1].title


def test_editing_a_voice_channel_or_a_category_does_not_crash(h, instant_sleep):
    """Régression du 2026-11-16 : `before.topic` levait AttributeError sur les vocaux et
    les catégories, tuant silencieusement toutes leurs logs, permissions comprises."""
    voice = dict(bitrate=64000, user_limit=0)
    asyncio.run(h.cog.on_guild_channel_update(
        channel(discord.VoiceChannel, 601, "Vocal", **voice),
        channel(discord.VoiceChannel, 601, "Vocal refait", **voice),
    ))
    asyncio.run(h.cog.on_guild_channel_update(
        channel(discord.CategoryChannel, 602, "Cat"),
        channel(discord.CategoryChannel, 602, "Cat refaite"),
    ))
    voice_log, category_log = h.embeds("channel")
    assert "**CHANNEL VOCAL MODIFIÉ**" in voice_log.title
    assert h.fields(voice_log)[TEXTS["channel_prop_name"]] == "`Vocal` **-->** `Vocal refait`"
    assert "**CATÉGORIE MODIFIÉE**" in category_log.title


def test_channel_permission_change_lists_what_changed(h, instant_sleep):
    before = channel(discord.TextChannel, 600, "général")
    after = channel(discord.TextChannel, 600, "général", guild=guild(get_role=lambda rid: Role(9, "Membre")))
    # « Membre » perd « Envoyer des messages » sur ce salon
    no_send = discord.Permissions(send_messages=True).value
    after._overwrites = [RawOverwrite(9, 0, no_send)]
    h.audit_entries = [entry(discord.AuditLogAction.overwrite_create, user(7, "Modo"), target_id=600, options_id=9)]

    asyncio.run(h.cog.on_guild_channel_update(before, after))
    embed = h.embeds("channel")[0]
    assert TEXTS["channel_perm_created_title"] in embed.title
    new_perms = h.fields(embed)[TEXTS["channel_perm_new_field"]]
    assert CUSTOM_EMOJIS["deny"] in new_perms and "Envoyer des messages" in new_perms
    assert "<@&9>" in embed.description
    assert embed.footer.text.startswith("#L074 • ID: 7 • ")


def test_text_channel_edit_slowmode_and_topic(h, instant_sleep):
    before = channel(discord.TextChannel, 600, "général")
    after = channel(discord.TextChannel, 600, "général")
    before.topic, after.topic = None, "Nouvelle description"
    before.slowmode_delay, after.slowmode_delay = 0, 30
    asyncio.run(h.cog.on_guild_channel_update(before, after))
    fields = h.fields(h.embeds("channel")[0])
    assert fields[TEXTS["channel_prop_topic"]].endswith("`Nouvelle description`")
    assert f"`{TEXTS['slowmode_disabled']}` **-->** `30s`" == fields[TEXTS["channel_prop_slowmode"]]


# ======================================================================
# roles.py
# ======================================================================

def staff_role(**kw):
    d = dict(rid=9, name="Staff", guild=guild(), permissions=discord.Permissions.none(), icon=None,
             color=0, hoist=False, mentionable=False)
    d.update(kw)
    return Role(**d)


def test_dangerous_role_permission_triggers_the_alert(h, instant_sleep):
    h.moderator = user(7, "Modo")
    asyncio.run(h.cog.on_guild_role_update(
        staff_role(), staff_role(permissions=discord.Permissions(administrator=True)),
    ))
    embed = h.embeds("roles")[0]
    assert TEXTS["role_perms_title"] in embed.title
    assert "Administrateur" in h.fields(embed)[TEXTS["role_perms_danger_title"]]
    assert embed.footer.text.startswith("#L093 • ID: 7 • ")


def test_harmless_role_permission_change_has_no_alert(h, instant_sleep):
    h.moderator = user(7, "Modo")
    asyncio.run(h.cog.on_guild_role_update(
        staff_role(), staff_role(permissions=discord.Permissions(send_messages=True)),
    ))
    assert TEXTS["role_perms_danger_title"] not in h.fields(h.embeds("roles")[0])


def test_role_creation_and_rename(h, instant_sleep):
    h.moderator = user(7, "Modo")
    asyncio.run(h.cog.on_guild_role_create(staff_role()))
    assert TEXTS["role_created_title"] in h.embeds("roles")[0].title

    asyncio.run(h.cog.on_guild_role_update(staff_role(), staff_role(name="Staff ++")))
    rename = h.embeds("roles")[1]
    assert TEXTS["role_edited_title"] in rename.title
    assert h.fields(rename)[TEXTS["role_name_field"]] == "`Staff` **-->** `Staff ++`"


# ======================================================================
# invites.py
# ======================================================================

def invite(**kw):
    d = dict(code="abc", guild=guild(), inviter=user(7, "Modo"), url="https://discord.gg/abc",
             channel=LogChannel(600), max_age=86400, uses=3)
    d.update(kw)
    return SimpleNamespace(**d)


def test_invite_creation_and_deletion(h, instant_sleep):
    asyncio.run(h.cog.on_invite_create(invite()))
    created = h.embeds("action")[0]
    assert TEXTS["invite_created_title"] in created.title
    assert h.fields(created)[TEXTS["invite_link_field"]] == "https://discord.gg/abc"
    assert "`1j`" == h.fields(created)[TEXTS["invite_expiration_field"]]

    # à la suppression, l'inviteur n'est plus fourni : retrouvé via le cache
    h.audit_entries = [entry(discord.AuditLogAction.invite_delete, user(8, "Admin"),
                             changes=[{"key": "code", "new_value": "abc"}])]
    asyncio.run(h.cog.on_invite_delete(invite(inviter=None)))
    deleted = h.embeds("action")[1]
    assert TEXTS["invite_deleted_title"] in deleted.title
    assert h.fields(deleted)[TEXTS["invite_created_by_field"]] == "<@7>"
    assert deleted.footer.text.startswith("#L057 • ID: 8 • ")


def test_never_expiring_invite(h):
    asyncio.run(h.cog.on_invite_create(invite(max_age=0)))
    assert TEXTS["invite_never_expires"] == h.fields(h.embeds("action")[0])[TEXTS["invite_expiration_field"]]


# ======================================================================
# webhooks.py
# ======================================================================

def test_webhook_creation_names_it(h, instant_sleep):
    target = LogChannel(600)
    h.audit_entries = [entry(discord.AuditLogAction.webhook_create, user(7, "Modo"), options_channel_id="600",
                             changes=[{"key": "name", "new_value": "Hook de prod"}])]
    asyncio.run(h.cog.on_webhooks_update(target))
    embed = h.embeds("channel")[0]
    assert TEXTS["webhook_created_title"] in embed.title
    assert "**Hook de prod**" in embed.description
    assert h.fields(embed)[TEXTS["webhook_by_field"]] == "<@7>"
    assert embed.footer.text.startswith("#L077 • ID: 7 • ")


def test_webhook_event_without_audit_entry_is_ignored(h, instant_sleep):
    asyncio.run(h.cog.on_webhooks_update(LogChannel(600)))
    assert h.sent_total() == 0


# ======================================================================
# expressions.py — emojis, stickers, soundboard
# ======================================================================

def test_added_emoji_sticker_and_sound_are_logged(h, instant_sleep):
    h.moderator = user(7, "Modo")
    g = guild()
    asyncio.run(h.cog.on_guild_emojis_update(g, [], [Emoji("wave", 111)]))
    asyncio.run(h.cog.on_guild_stickers_update(g, [], [
        SimpleNamespace(id=222, name="sticker", emoji="😀", description="desc", url="https://cdn.test/s.png"),
    ]))
    asyncio.run(h.cog.on_soundboard_sound_create(SimpleNamespace(id=333, name="boom", guild=g, emoji="💥")))

    emoji_log, sticker_log, sound_log = h.embeds("action")
    assert TEXTS["emoji_added_title"] in emoji_log.title
    assert "<:wave:111>" in emoji_log.description
    assert TEXTS["sticker_created_title"] in sticker_log.title
    assert "sticker" in sticker_log.description
    assert TEXTS["soundboard_added_title"] in sound_log.title
    assert [e.footer.text[:5] for e in (emoji_log, sticker_log, sound_log)] == ["#L058", "#L061", "#L064"]


def test_removed_emoji(h, instant_sleep):
    asyncio.run(h.cog.on_guild_emojis_update(guild(), [Emoji("wave", 111)], []))
    assert TEXTS["emoji_removed_title"] in h.embeds("action")[0].title


# ======================================================================
# stage.py — conférences
# ======================================================================

def test_stage_instance_creation(h, instant_sleep):
    stage = channel(discord.StageChannel, 700, "Conférence")
    h.bot.get_channel = lambda cid: stage if cid == 700 else None
    h.moderator = user(7, "Modo", voice=None)
    asyncio.run(h.cog.on_stage_instance_create(SimpleNamespace(guild=guild(), channel_id=700, topic="Sujet")))
    embed = h.embeds("stage")[0]
    assert TEXTS["stage_created_title"] in embed.title
    assert h.fields(embed)[TEXTS["topic_field"]] == "Sujet"
    assert h.fields(embed)[TEXTS["voice_channel"]] == "<#700>"
    assert embed.footer.text.startswith("#L023 • ID: 7 • ")


# ======================================================================
# voice.py
# ======================================================================

def voice_member(**kw):
    d = dict(name="Alice", guild=guild(), voice=None)
    d.update(kw)
    return user(1, **d)


def test_voice_join_self_mute_and_stream(h):
    member = voice_member()
    vocal = channel(discord.VoiceChannel, 600, "Vocal")

    asyncio.run(h.cog.on_voice_state_update(member, voice_state(None), voice_state(vocal)))
    joined = h.embeds("voice")[0]
    assert TEXTS["voice_join_title"] in joined.title
    assert "Channel Vocal" in h.fields(joined)[TEXTS["voice_channel"]]
    assert joined.footer.text.startswith("#L007 • ID: 1 • ")

    asyncio.run(h.cog.on_voice_state_update(member, voice_state(vocal), voice_state(vocal, self_mute=True)))
    muted = h.embeds("voice")[1]
    assert TEXTS["voice_mute_title"] in muted.title
    assert f"<@1> {TEXTS['voice_mute_self_desc']}" == h.fields(muted)[TEXTS["voice_information"]]
    assert muted.footer.text.startswith("#L012 • ")

    asyncio.run(h.cog.on_voice_state_update(member, voice_state(vocal), voice_state(vocal, self_stream=True)))
    assert TEXTS["voice_stream_start_title"] in h.embeds("voice")[2].title


def test_server_mute_is_attributed_through_the_realtime_audit_cache(h, instant_sleep):
    """Le modérateur vient du cache rempli par on_audit_log_entry_create : zéro appel REST."""
    vocal = channel(discord.VoiceChannel, 600, "Vocal")
    asyncio.run(h.cog.on_audit_log_entry_create(SimpleNamespace(
        guild=guild(), user=user(7, "Modo"), action=discord.AuditLogAction.member_update,
        id=777, created_at=datetime.now(timezone.utc), target=user(1, "Alice"),
    )))
    member = voice_member(voice=voice_state(vocal, mute=True))
    asyncio.run(h.cog.on_voice_state_update(member, voice_state(vocal), voice_state(vocal, mute=True)))

    embed = h.embeds("voice")[0]
    assert TEXTS["voice_mute_title"] in embed.title
    assert f"<@1> {TEXTS['voice_mute_server_desc']}" == h.fields(embed)[TEXTS["voice_information"]]
    assert h.fields(embed)[TEXTS["voice_muted_by"]] == "<@7>"
    assert embed.footer.text.startswith("#L013 • ")
    assert h.audit_calls == []


def test_leaving_a_voice_channel_is_logged(h, instant_sleep):
    vocal = channel(discord.VoiceChannel, 600, "Vocal")
    member = voice_member()

    async def scenario():
        await h.cog.on_voice_state_update(member, voice_state(vocal), voice_state(None))
        await settle()

    asyncio.run(scenario())
    embed = h.embeds("voice")[0]
    assert TEXTS["voice_leave_title"] in embed.title
    assert embed.footer.text.startswith("#L008 • ID: 1 • ")


def test_quick_channel_switch_is_a_move_not_a_leave(h, instant_sleep):
    vocal, other = channel(discord.VoiceChannel, 600, "Vocal"), channel(discord.VoiceChannel, 601, "Autre")
    member = voice_member()

    async def scenario():
        await h.cog.on_voice_state_update(member, voice_state(vocal), voice_state(None))
        await h.cog.on_voice_state_update(member, voice_state(None), voice_state(other))
        await settle()

    asyncio.run(scenario())
    logs = h.embeds("voice")
    assert len(logs) == 1  # le « départ » en attente a été annulé
    assert TEXTS["voice_move_title"] in logs[0].title
    assert f"<@1> {TEXTS['voice_move_desc']} <#600> (Channel Vocal)" in h.fields(logs[0])[TEXTS["voice_information"]]
    assert logs[0].footer.text.startswith("#L022 • ID: 1 • ")


def test_voice_channel_status_update_names_the_moderator(h, instant_sleep):
    """Événement gateway non géré par discord.py : intercepté dans __init__ du cog."""
    vocal = channel(discord.VoiceChannel, 700, "Vocal")
    h.bot.get_guild = lambda gid: guild(get_channel=lambda cid: vocal if cid == 700 else None) if gid == GUILD_ID else None
    h.bot.get_user = lambda uid: user(7, "Modo") if uid == 7 else None
    h.audit_entries = [entry(192, user(7, "Modo"), target_id=700, age=0.0)]

    async def scenario():
        hook = h.bot._connection.parsers["VOICE_CHANNEL_STATUS_UPDATE"]
        await hook({"id": "700", "guild_id": str(GUILD_ID), "status": "soirée jeu"})

    asyncio.run(scenario())
    embed = h.embeds("voice")[0]
    assert TEXTS["voice_status_set_title"] in embed.title
    assert h.fields(embed)[TEXTS["voice_status_label"]] == "soirée jeu"


# ======================================================================
# events.py — événements programmés
# ======================================================================

def scheduled_event(**kw):
    start = datetime.now(timezone.utc) + timedelta(days=2)
    d = dict(id=30, guild=guild(), creator=user(1, "Alice"), name="Soirée", description="Desc",
             url="https://discord.com/events/30", channel=None, location="En ligne", start_time=start,
             end_time=start + timedelta(hours=2), cover_image=None, status=discord.EventStatus.scheduled,
             entity_type=1, _cover_image=None)
    d.update(kw)
    return SimpleNamespace(**d)


def test_scheduled_event_creation_rename_and_deletion(h, instant_sleep):
    h.moderator = user(7, "Modo")
    asyncio.run(h.cog.on_scheduled_event_create(scheduled_event()))
    created = h.embeds("action")[0]
    assert TEXTS["event_created_title"] in created.title
    assert created.footer.text.startswith("#L067 • ID: 7 • ")

    asyncio.run(h.cog.on_scheduled_event_update(scheduled_event(), scheduled_event(name="Soirée jeu")))
    renamed = h.embeds("action")[1]
    assert TEXTS["event_edited_title"] in renamed.title
    assert h.fields(renamed)[TEXTS["event_new_name_field"]] == "`Soirée jeu`"

    asyncio.run(h.cog.on_scheduled_event_delete(scheduled_event()))
    assert TEXTS["event_deleted_title"] in h.embeds("action")[2].title


def test_scheduled_event_started(h, instant_sleep):
    h.moderator = user(7, "Modo")
    asyncio.run(h.cog.on_scheduled_event_update(
        scheduled_event(), scheduled_event(status=discord.EventStatus.active),
    ))
    assert h.embeds("action")[0].footer.text.startswith("#L069 • ID: 7 • ")


# ======================================================================
# barrière serveur
# ======================================================================

def test_events_from_another_guild_are_ignored(h, members_file, instant_sleep):
    other = guild(42)
    asyncio.run(h.cog.on_message_edit(message("a", guild_=other), message("b", guild_=other)))
    asyncio.run(h.cog.on_message_delete(message("a", guild_=other)))
    asyncio.run(h.cog.on_member_join(user(1, guild=other, avatar=object())))
    asyncio.run(h.cog.on_member_remove(user(1, guild=other, roles=[], joined_at=None)))
    asyncio.run(h.cog.on_voice_state_update(user(1, guild=other), voice_state(None), voice_state(None, self_mute=True)))
    asyncio.run(h.cog.on_raw_reaction_remove(SimpleNamespace(guild_id=42, user_id=1, channel_id=5, message_id=10, emoji=None)))
    asyncio.run(h.cog.on_audit_log_entry_create(SimpleNamespace(guild=other, user=user(7), action=discord.AuditLogAction.member_move, id=1, created_at=datetime.now(timezone.utc))))
    foreign = channel(discord.TextChannel, 9, "ailleurs")
    foreign.guild = other
    asyncio.run(h.cog.on_guild_channel_create(foreign))
    asyncio.run(h.cog.on_guild_role_create(staff_role(guild=other)))
    asyncio.run(h.cog.on_guild_update(SimpleNamespace(id=42), SimpleNamespace(id=42)))

    assert h.sent_total() == 0
    assert not members_file.exists()
    assert h.cog.poll_cache == {} and h.cog.move_audit_cache == {}
