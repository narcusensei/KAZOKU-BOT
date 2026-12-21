# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Invariants du cog Logs (package cogs/logs/, un cog composé de mixins).

Contexte (cf. CLAUDE.md) : discord.py avalit les exceptions des listeners sans rien
écrire dans les logs. Une régression est donc une fonctionnalité morte en silence.
Ces tests rendent visibles ce qui ne se voit pas en production : un listener perdu,
un attribut `self.` oublié, la garde de guilde absente, un appel à `guild.audit_logs()`.
"""

import ast
import asyncio
import importlib
import importlib.util
import pkgutil
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import discord
from discord.ext import commands

import cogs.logs
import main
from cogs.logs import Logs

# Un listener ajouté sans l'inscrire ici fait échouer la suite : c'est voulu,
# pour que le nombre de logs actifs reste un fait vérifié et non supposé.
EXPECTED_LISTENERS = {
    "on_ready",
    "on_member_join", "on_member_remove", "on_member_update",
    "on_message", "on_bulk_message_delete", "on_message_delete", "on_message_edit",
    "on_raw_reaction_remove",
    "on_guild_update",
    "on_thread_create", "on_thread_join", "on_thread_delete", "on_thread_update",
    "on_guild_channel_create", "on_guild_channel_delete", "on_guild_channel_update",
    "on_guild_role_create", "on_guild_role_delete", "on_guild_role_update",
    "on_invite_create", "on_invite_delete", "on_webhooks_update",
    "on_guild_emojis_update", "on_guild_stickers_update",
    "on_soundboard_sound_create", "on_soundboard_sound_delete", "on_soundboard_sound_update",
    "on_stage_instance_create", "on_stage_instance_delete",
    "on_voice_state_update", "on_audit_log_entry_create",
    "on_scheduled_event_create", "on_scheduled_event_delete", "on_scheduled_event_update",
}


def make_cog():
    """Un cog Logs hors ligne (faux bot, aucun appel réseau)."""
    bot = SimpleNamespace(_connection=SimpleNamespace(parsers={}))
    return cogs.logs.Logs(bot)


def parts():
    """Classes du package qui composent le cog (hors la classe finale `Logs`)."""
    return [k for k in Logs.__mro__ if k.__module__.startswith("cogs.logs.") and k is not Logs]


def listeners_of(klass):
    """{(méthode, événements)} — les listeners définis directement dans une classe."""
    found = {}
    for attr, fn in vars(klass).items():
        if isinstance(fn, types.FunctionType) and hasattr(fn, "__cog_listener__"):
            found[attr] = tuple(fn.__cog_listener_names__)
    return found


def class_ast(klass):
    source = Path(sys.modules[klass.__module__].__file__).read_text(encoding="utf-8")
    return next(n for n in ast.parse(source).body if isinstance(n, ast.ClassDef) and n.name == klass.__name__)


def class_functions(klass):
    """{nom de méthode -> nœud AST} pour les fonctions définies directement dans une classe."""
    node = class_ast(klass)
    return {f.name: f for f in node.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}


# --- composition ---

def test_all_listeners_are_registered():
    registered = {name for name, _ in make_cog().get_listeners()}
    assert registered == EXPECTED_LISTENERS
    assert len(EXPECTED_LISTENERS) == 35


def test_every_listener_of_the_package_is_registered_exactly_once():
    """Un listener écrit dans un mixin doit être actif, et n'être masqué par aucun autre."""
    registered = dict(make_cog().get_listeners())
    owners, events_seen = {}, set()
    for klass in parts():
        for method, events in listeners_of(klass).items():
            owners.setdefault(method, []).append(klass.__name__)
            for event in events:
                events_seen.add(event)
                assert registered[event].__func__ is vars(klass)[method], f"{event} : autre implémentation enregistrée"
    assert events_seen == EXPECTED_LISTENERS
    assert len(owners) == len(EXPECTED_LISTENERS)
    shadowed = {m: k for m, k in owners.items() if len(k) > 1}
    assert not shadowed, f"listeners définis dans plusieurs mixins : {shadowed}"


def test_every_self_attribute_resolves_on_the_composed_cog():
    """Chaque `self.x` lu doit être posé par __init__ ou être une méthode d'un mixin."""
    assigned, loaded = set(), set()
    for klass in parts():
        for fn in class_functions(klass).values():
            for node in ast.walk(fn):
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self":
                    (assigned if isinstance(node.ctx, ast.Store) else loaded).add(node.attr)
    missing = sorted(a for a in loaded if a not in assigned and not hasattr(Logs, a))
    assert not missing, f"attributs self.* sans définition : {missing}"


def test_every_listener_starts_with_the_guild_guard():
    """Règle CLAUDE.md : tout listener de log commence par la garde GUILD_ID."""
    without_guard = []
    for klass in parts():
        functions = class_functions(klass)
        for method in listeners_of(klass):
            if method == "on_ready":
                continue  # pas d'événement de guilde : la garde est dans sa boucle
            body = functions[method].body
            if isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                body = body[1:]  # docstring
            first = body[0]
            names = {n.id for n in ast.walk(first.test) if isinstance(n, ast.Name)} if isinstance(first, ast.If) else set()
            if "GUILD_ID" not in names:
                without_guard.append(f"{klass.__name__}.{method}")
    assert not without_guard, f"listeners sans garde GUILD_ID en première instruction : {without_guard}"


def test_never_call_discord_py_audit_logs():
    """RÈGLE ABSOLUE CLAUDE.md : `guild.audit_logs()` bloque en production dès le 2e appel.

    Passer par `_get_moderator_from_audit_log` / `_fetch_audit_rest` (REST direct).
    Contrôle sur l'AST : la mention dans une docstring ne compte pas.
    """
    offenders = []
    for info in pkgutil.iter_modules(cogs.logs.__path__):
        module = importlib.import_module(f"cogs.logs.{info.name}")
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "audit_logs":
                offenders.append(f"{module.__name__}:{node.lineno}")
    assert offenders == [], f"appels interdits à .audit_logs() : {offenders}"


def test_both_audit_helpers_share_the_one_rest_session():
    """Les deux helpers d'audit doivent passer par la session unique (timeout dur, force_close)."""
    functions = class_functions(sys.modules["cogs.logs.core"].LogsCore)
    for name in ("_get_moderator_from_audit_log", "_fetch_audit_rest"):
        calls = (c for c in ast.walk(functions[name]) if isinstance(c, ast.Call))
        assert any(isinstance(c.func, ast.Attribute) and c.func.attr == "_get_audit_session" for c in calls), name


# --- API appelée par les autres cogs ---

def test_api_used_by_other_cogs_is_exposed():
    cog = make_cog()
    assert cog.__cog_name__ == "Logs"  # bot.get_cog('Logs') chez moderation, giveaway, reminder…
    for name in (
        "send_log", "send_log_sanction_channel", "log_command_use",
        "send_giveaway_log", "update_giveaway_log",
        "_get_log_channel", "_footer",
    ):
        assert callable(getattr(cog, name)), name


def test_extension_entry_point_registers_the_composed_cog():
    """« cogs.logs » est un package : son point d'entrée extension doit charger le cog."""
    spec = importlib.util.find_spec("cogs.logs")
    assert spec is not None and spec.submodule_search_locations is not None
    assert Path(spec.origin).name == "__init__.py"
    assert "cogs.logs" in main.COGS_EXTENSIONS

    async def scenario():
        bot = commands.Bot(command_prefix="+", intents=discord.Intents.default())
        async with bot:
            await cogs.logs.setup(bot)
            cog = bot.get_cog("Logs")
            assert type(cog) is cogs.logs.Logs
            assert {name for name, _ in cog.get_listeners()} == EXPECTED_LISTENERS
            # le hook du statut de salon vocal (événement gateway non supporté par discord.py)
            assert "VOICE_CHANNEL_STATUS_UPDATE" in bot._connection.parsers
            await bot.remove_cog("Logs")

    asyncio.run(scenario())
