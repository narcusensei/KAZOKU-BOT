# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Point d'entrée : rythme des commandes publiques, handler d'erreurs, verrou d'instance.

Aucun réseau, aucune connexion Discord.
"""

import asyncio
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from discord.ext import commands

import cogs.base as base
import main
from settings import TEXTS

PUBLIC_COMMANDS = ("ping", "profil", "info")


def context(*, interaction=None):
    sent = SimpleNamespace(delete=AsyncMock())
    ctx = SimpleNamespace(interaction=interaction, command=SimpleNamespace(name="ping"),
                          send=AsyncMock(return_value=sent))
    return ctx, sent


def cooldown_error(retry_after=4.2):
    return commands.CommandOnCooldown(commands.Cooldown(3, 15), retry_after, commands.BucketType.user)


# --- rythme des commandes publiques ---

def test_public_commands_are_rate_limited_per_member():
    cog = base.Base(SimpleNamespace())
    by_name = {c.name: c for c in cog.get_commands()}

    for name, (rate, per) in (("ping", base.PUBLIC_COOLDOWN), ("info", base.PUBLIC_COOLDOWN), ("profil", base.PROFIL_COOLDOWN)):
        cooldown = by_name[name]._buckets._cooldown
        assert (cooldown.rate, cooldown.per) == (rate, per), name
        assert by_name[name]._buckets.type is commands.BucketType.user, name


def test_every_public_command_is_covered():
    """Une nouvelle commande publique doit passer par un cooldown."""
    cog = base.Base(SimpleNamespace())
    staff_only = {"sync", "roleids", "embed"}
    assert {c.name for c in cog.get_commands()} - staff_only == set(PUBLIC_COMMANDS)


# --- handler d'erreurs ---

def test_error_handler_is_registered_on_the_bot():
    assert main.create_bot().on_command_error is main.on_command_error


def test_cooldown_message_says_when_to_retry():
    ctx, sent = context()

    asyncio.run(main.on_command_error(ctx, cooldown_error(4.2)))

    assert ctx.send.await_args.args[0] == TEXTS["command_cooldown"].format(seconds=5)
    assert ctx.send.await_args.kwargs["ephemeral"] is True
    sent.delete.assert_awaited_once_with(delay=15)  # en préfixe, la réponse s'efface


def test_cooldown_message_is_not_deleted_in_slash():
    ctx, sent = context(interaction=object())

    asyncio.run(main.on_command_error(ctx, cooldown_error(0.2)))

    assert ctx.send.await_args.args[0] == TEXTS["command_cooldown"].format(seconds=1)
    sent.delete.assert_not_awaited()


def test_unexpected_error_never_shows_its_detail():
    ctx, _ = context()

    asyncio.run(main.on_command_error(ctx, commands.CommandInvokeError(RuntimeError("jeton secret 123"))))

    message = ctx.send.await_args.args[0]
    assert message == "❌ Une erreur est survenue lors de l'exécution de la commande."
    assert "secret" not in message


def test_unknown_command_is_ignored():
    ctx, _ = context()

    asyncio.run(main.on_command_error(ctx, commands.CommandNotFound("zzz")))

    ctx.send.assert_not_awaited()


# --- verrou d'instance ---

def test_instance_lock_never_truncates_an_existing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "O_NOFOLLOW", 0, raising=False)  # drapeau absent sous Windows, présent sur le VPS
    path = tmp_path / "k4zkbot.lock"
    path.write_text("à ne pas vider", encoding="utf-8")

    with main.open_instance_lock(str(path)):
        pass

    assert path.read_text(encoding="utf-8") == "à ne pas vider"


@pytest.mark.skipif(os.name != "posix", reason="création de liens symboliques : Linux/macOS uniquement")
def test_instance_lock_refuses_a_symlink(tmp_path):
    """/tmp est en écriture pour tous : un lien posé là ne doit pas faire vider un autre fichier."""
    target = tmp_path / "cible.txt"
    target.write_text("secret", encoding="utf-8")
    link = tmp_path / "k4zkbot.lock"
    os.symlink(target, link)

    with pytest.raises(OSError):
        main.open_instance_lock(str(link))

    assert target.read_text(encoding="utf-8") == "secret"
