# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

import os
import asyncio
from typing import List
from dotenv import load_dotenv
import discord
from discord.ext import commands
from settings import BOT_PREFIX, BOT_ACTIVITY_TYPE, BOT_ACTIVITY_NAME, TOKEN_ENV_VAR, GUILD_ID, TEXTS

# --- ROBUSTESSE HTTP (crucial sur le VPS) ---
# discord.py réutilise les connexions TCP de son pool (keep-alive). Quand Discord
# ou le NAT du cloud clôt une connexion devenue inactive, la requête REST suivante
# part sur ce socket mort et attend indéfiniment une réponse qui n'arrivera
# jamais : la log pend alors que le websocket (connexion séparée, vivante)
# continue de fonctionner — le bot paraît opérationnel mais ne logge plus rien.
# On force donc une connexion neuve par requête REST (force_close) et le
# nettoyage des sockets SSL fermées (enable_cleanup_closed). Le coût (~100ms de
# poignée de main TLS par appel) est négligeable pour un bot de logging.
# Le websocket de la gateway est une connexion dédiée, non concernée.
import aiohttp as _aiohttp

_orig_tcp_connector_init = _aiohttp.TCPConnector.__init__

def _tcp_connector_force_close(self, *args, **kwargs):
    kwargs.setdefault('force_close', True)
    kwargs.setdefault('enable_cleanup_closed', True)
    _orig_tcp_connector_init(self, *args, **kwargs)

_aiohttp.TCPConnector.__init__ = _tcp_connector_force_close

# --- CONSTANTES LOCALES ---
DEFAULT_TOKEN_ERROR = "❌ Token manquant dans le fichier .env"

# Liste des cogs à charger
# Le déploiement (.github/workflows/deploy.yml) compte ces lignes et vérifie, après un
# redémarrage, que chacune a été chargée : garder un module par ligne, sous la forme "cogs.nom".
COGS_EXTENSIONS: List[str] = [
    "cogs.base",
    "cogs.moderation",
    "cogs.logs",
    "cogs.giveaway",
    "cogs.reminder",
    "cogs.reactionrole"
]

# --- CONFIGURATION ---

load_dotenv()


def configure_intents() -> discord.Intents:
    """Configure les intents nécessaires pour le bot."""
    intents = discord.Intents.default()
    intents.members = True
    intents.message_content = True
    intents.voice_states = True
    intents.guilds = True
    intents.messages = True
    intents.reactions = True
    intents.moderation = True
    return intents


async def on_command_error(ctx, error) -> None:
    """Handler d'erreurs global (commandes préfixe et hybrides slash) : informe l'utilisateur au lieu d'un silence total."""
    if isinstance(error, commands.CommandNotFound):
        return  # Ignorer les commandes inconnues (évite le spam)

    message = None
    if isinstance(error, commands.CheckFailure):
        # Refus d'un check global (guilde non autorisée) ou de permission
        message = "❌ Commande indisponible ici (serveur non autorisé ou permission manquante)."
    elif isinstance(error, commands.MissingRequiredArgument):
        message = f"❌ Argument manquant : `{error.param.name}`"
    elif isinstance(error, commands.BadArgument):
        message = "❌ Argument invalide. Vérifie le format (mention, nombre...)."
    elif isinstance(error, commands.CommandOnCooldown):
        # Rythme trop soutenu d'une commande publique : dire quand réessayer
        message = TEXTS["command_cooldown"].format(seconds=int(error.retry_after) + 1)
    elif isinstance(error, commands.CommandInvokeError):
        print(f"❌ Erreur commande '{ctx.command.name}' : {error.original}")
        message = "❌ Une erreur est survenue lors de l'exécution de la commande."
    else:
        print(f"❌ Erreur commande : {error}")

    if message:
        try:
            sent = await ctx.send(message, ephemeral=True)
            # Auto-suppression en préfixe (comme les autres réponses éphémères)
            if ctx.interaction is None:
                await sent.delete(delay=15)
        except (discord.Forbidden, discord.HTTPException, AttributeError):
            pass


def create_bot() -> commands.Bot:
    """Crée et configure l'instance du bot."""
    intents = configure_intents()
    bot = commands.Bot(command_prefix=BOT_PREFIX, intents=intents)

    # Barrière globale : toute commande utilisée hors du serveur autorisé
    # (GUILD_ID) est refusée — même si le bot est ajouté ailleurs. Les DM restent
    # autorisés (aucune commande de modération n'y fonctionne de toute façon).
    @bot.check
    async def require_main_guild(ctx: commands.Context) -> bool:
        return ctx.guild is None or ctx.guild.id == GUILD_ID

    # Attacher l'événement on_ready
    @bot.event
    async def on_ready():
        print(f'✅ Connecté en tant que {bot.user.name}')
        print(f'📌 Préfixe : {BOT_PREFIX}')
        print('----------------------')
        await setup_bot_activity(bot)

    bot.event(on_command_error)

    return bot


async def setup_bot_activity(bot: commands.Bot) -> None:
    """Configure l'activité du bot."""
    await bot.change_presence(
        activity=discord.Activity(
            type=BOT_ACTIVITY_TYPE,
            name=BOT_ACTIVITY_NAME
        )
    )


async def load_cogs(bot: commands.Bot) -> None:
    """Charge tous les cogs listés."""
    for cog in COGS_EXTENSIONS:
        try:
            await bot.load_extension(cog)
            print(f"📦 Extension '{cog}' chargée.")
        except commands.ExtensionNotFound:
            print(f"❌ Extension '{cog}' introuvable.")
        except commands.ExtensionAlreadyLoaded:
            print(f"⚠️ Extension '{cog}' déjà chargée.")
        except commands.NoEntryPointError:
            print(f"❌ Extension '{cog}' : pas de fonction setup.")
        except Exception as e:
            print(f"❌ Erreur lors du chargement de '{cog}' : {e}")


# Référence globale : si le fichier est fermé (garbage collector), le verrou saute
_INSTANCE_LOCK_FILE = None


def open_instance_lock(lock_path: str):
    """Ouvre le fichier du verrou d'instance sans suivre un lien symbolique.

    /tmp est accessible en écriture à tous : un fichier de verrou ouvert bêtement avec
    troncature peut être un lien posé par un autre utilisateur local vers un fichier de
    notre compte, qui serait alors vidé. O_NOFOLLOW refuse le lien, et on ne tronque pas.
    """
    return os.fdopen(os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+")


def acquire_single_instance_lock() -> None:
    """Empêche deux instances du bot sur la même machine.

    Un verrou fichier est posé au démarrage (Linux uniquement, via fcntl).
    Si une autre instance tourne déjà, celle-ci refuse de démarrer :
    évite les doublons de logs / commandes exécutées deux fois (le service
    systemd est la seule façon normale de lancer le bot).
    """
    global _INSTANCE_LOCK_FILE
    if os.name != "posix":
        return
    import fcntl
    import sys

    lock_path = "/tmp/k4zkbot.lock"
    try:
        _INSTANCE_LOCK_FILE = open_instance_lock(lock_path)
    except OSError as e:
        sys.exit(f"🛑 Impossible de poser le verrou d'instance ({lock_path}) : {e}")
    try:
        fcntl.flock(_INSTANCE_LOCK_FILE, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit(
            "🛑 Une autre instance du bot tourne déjà sur cette machine.\n"
            "   Utilisez : sudo systemctl restart k4zkbot"
        )


async def main() -> None:
    """Fonction principale de démarrage du bot."""
    acquire_single_instance_lock()

    token = os.getenv(TOKEN_ENV_VAR)
    if not token:
        raise ValueError(DEFAULT_TOKEN_ERROR)

    bot = create_bot()
    await load_cogs(bot)

    async with bot:
        await bot.start(token)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n👋 Arrêt du bot...")
    except Exception as e:
        print(f"❌ Erreur critique : {e}")
