# 👑 K4ZK-BOT

Bot Discord du serveur **K4ZOKU** — modération, logs avancés, giveaways et rappels.

## 🌐 Rejoindre le serveur

- **Lien principal :** [discord.gg/K4ZOKU](https://discord.gg/K4ZOKU)
- **Lien de secours :** [discord.gg/mrUvBUKC23](https://discord.gg/mrUvBUKC23) *(au cas où le premier ne fonctionne pas)*

## ✨ Fonctionnalités

| Cog | Description |
|---|---|
| 🤖 **Base** | Commandes générales (ping, profil, aide) |
| 🛡️ **Modération** | Sanctions avec historique persistant (mutes, kicks, bans, avertissements) |
| 📋 **Logs** | Journalisation ultra-complète du serveur en embeds enrichis |
| 🎁 **Giveaways** | Création, gestion et reroll de cadeaux avec boutons |
| ⏰ **Rappels** | Rappels automatiques personnalisés avec suivi persistant |
| 🎭 **Rôles à réaction** | Un émoji sur un message donne ou retire un rôle |
| 🚀 **Disboard** | Rappel automatique 2h après chaque bump réussi (`/bump`) |

### 📋 Logs couverts

Le cog de logs surveille la quasi-totalité des événements du serveur :

- **Membres** — arrivées/départs, changements de rôles, pseudos, boosts, avatar
- **Messages** — modifications, suppressions, suppressions en masse, réactions
- **Salons** — création/suppression/modification (texte, vocal, catégories, forums)
- **Rôles** — création, suppression, modifications de permissions
- **Fils (threads)** — création, archivage, suppression
- **Vocal** — connexions, déplacements, muets, caméra, streaming
- **Invitations** — création/suppression (avec traçabilité de l'inviteur)
- **Webhooks, emojis, stickers, soundboard**
- **Événements** — événements programmés, salons stage
- **Audit logs** — actions de modération avec auteur et raison

## 📜 Commandes

Préfixe : `+` (les commandes existent aussi en slash commands `/`)

### Général (`cogs/base.py`)
| Commande | Description |
|---|---|
| `+ping` | Affiche la latence du bot |
| `+profil [utilisateur]` | Profil détaillé (compatible par ID, même absent du serveur) |
| `+info` | Liste des commandes |
| `+sync` | Synchronise les commandes slash *(dev)* |

### Modération (`cogs/moderation.py`)
| Commande | Description |
|---|---|
| `+clear <nombre> [utilisateur]` | Supprime des messages (filtrable par utilisateur) |
| `+mute <utilisateur> [raison] [durée]` | Réduit au silence (durée en h/m/s) |
| `+unmute <utilisateur>` | Retire le mute |
| `+kick <utilisateur> [raison]` | Expulse un membre |
| `+ban <utilisateur> [raison]` | Bannit un utilisateur |
| `+unban <id> [raison]` | Débannit par ID |
| `+avert <utilisateur> <raison>` | Avertit un utilisateur |
| `+sanctionliste <utilisateur>` | Historique des sanctions |

### Giveaways (`cogs/giveaway.py`)
| Commande | Description |
|---|---|
| `+createg` | Créer un giveaway via formulaire |
| `+startg` | Créer un giveaway directement |
| `+endg` | Terminer un giveaway |
| `+deletedg` | Supprimer un giveaway |
| `+rerollg` | Tirer de nouveaux gagnants |

### Rappels (`cogs/reminder.py`)
| Commande | Description |
|---|---|
| `+reminder` | Créer un rappel via formulaire (message, salon, date/heure) |
| `+reminderlist` | Liste interactive des rappels |

> 💡 **Disboard** : quand le bot Disboard confirme un `/bump` réussi, un rappel de rebump est automatiquement programmé **2h plus tard** dans le même salon. Les bumps refusés (cooldown) ne déclenchent rien. Configurable dans `settings.py` (`BUMP_REMINDER_*`, `BUMP_REMINDER_ROLE_ID` pour mentionner un rôle).

### Rôles à réaction (`cogs/reactionrole.py`)
| Commande | Description |
|---|---|
| `+reactionrole add <messageID> <emoji rôleID>…` | Lie des émojis d'un message à des rôles *(Admin/Modo)* |
| `+reactionrole remove <messageID> <emoji rôleID>…` | Retire des liaisons d'un message |
| `+reactionrole removeall <messageID>` | Retire toutes les liaisons d'un message |

> 🛡️ Un rôle qui possède une permission sensible (Administrateur, Kick/Ban, Gérer les rôles…) est **refusé** : il ne peut pas être donné par réaction. Chaque tentative est journalisée.

## ⚙️ Installation

### Prérequis

- **Python 3.12+**
- Un [bot Discord](https://discord.com/developers/applications) avec les **intents privilégiés** activés :
  - ✅ Server Members Intent
  - ✅ Message Content Intent
  - ✅ Presence Intent

### Étapes

```bash
# 1. Cloner le dépôt
git clone https://github.com/narcusensei/KAZOKU-BOT.git
cd KAZOKU-BOT

# 2. Créer un environnement virtuel
python -m venv venv
venv/Scripts/activate        # Windows
# source venv/bin/activate   # Linux/Mac

# 3. Installer les dépendances
pip install -r requirements.txt

# 4. Configurer le token
cp .env.example .env
# puis éditer .env et y inscrire votre token :
# DISCORD_TOKEN=votre_token_ici

# 5. Lancer le bot
python main.py
```

## 🔧 Configuration

Tout est centralisé dans [`settings.py`](settings.py) :

- **Général** — préfixe, activité/statut du bot
- **Salons de logs** — `LOG_CHANNELS` (IDs des salons par catégorie)
- **Couleurs** — un embed coloré par type d'événement
- **Textes** — tous les libellés FR des embeds
- **Timezone** — fuseau horaire des timestamps

Les données d'exécution (`data/*.json`) sont générées automatiquement et **ignorées par git** (elles peuvent contenir des informations de membres).

## 📁 Structure

```
KAZOKU-BOT/
├── main.py              # Point d'entrée, chargement des cogs
├── settings.py          # Configuration centralisée
├── requirements.txt     # Dépendances Python
├── cogs/
│   ├── base.py          # Commandes générales
│   ├── storage.py       # Lecture des fichiers de données (un fichier illisible est mis de côté, jamais écrasé)
│   ├── moderation.py    # Sanctions + historique
│   ├── logs/            # Journalisation (un cog, un fichier par domaine)
│   │   ├── __init__.py  #   composition du cog Logs
│   │   ├── core.py      #   état partagé, audit log, API des autres cogs
│   │   ├── helpers.py   #   fonctions et mappings purs
│   │   └── …            #   members, messages, voice, channels, roles, server…
│   ├── giveaway.py      # Système de giveaways
│   ├── reminder.py      # Rappels automatiques
│   └── reactionrole.py  # Rôles à réaction
├── ops/                 # Sauvegarde des données (script + timer systemd)
├── tests/               # Tests pytest (en local et dans la CI)
└── data/                # Données runtime (auto-généré, ignoré)
```

## 🧪 Développement

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt -r requirements-dev.txt
.venv/Scripts/python -m pytest        # aucun réseau, aucune connexion Discord
.venv/Scripts/python -m ruff check .
```

Une CI exécute ce lint et ces tests sous Python 3.14 à chaque push sur `Dev` et avant chaque mise en production : un merge sur `main` ne déploie que s'ils passent, et le déploiement revient au commit précédent si le bot ne redémarre pas ou si l'un de ses modules ne se charge pas.

Les tests couvrent les parseurs, la matrice des permissions, le cog de journalisation (ses invariants — listeners déclarés, garde du serveur, pas d'appel à l'audit log interne de discord.py — et l'exécution réelle de ses listeners avec des objets Discord factices), les rôles à réaction (refus des rôles à permissions sensibles et trace de chaque tentative), le stockage des données (fichier illisible préservé), la modération (commandes refusées, confirmations de suppression, rôles staff) et le point d'entrée.

## 💾 Sauvegarde des données

Les fichiers de `data/` (sanctions, rappels, giveaways…) n'existent qu'en un seul exemplaire, sur le serveur. `ops/backup_data.sh` les archive avec une somme de contrôle, sans le jeton du bot ; `ops/k4zkbot-backup.timer` le lance chaque nuit. L'installation, la restauration et la copie hors du serveur sont décrites en tête de `ops/backup_data.sh`.

## 📜 Licence

Ce projet est distribué sous la licence **[AGPL-3.0](LICENSE)**.

```
Copyright (c) 2026 narcus
SPDX-License-Identifier: AGPL-3.0-only
```

### ⚠️ Marques et identité visuelle

La licence AGPL-3.0 couvre **le code uniquement**. Le nom « **K4ZOKU** », le logo, l'avatar du bot et l'ensemble des visuels du projet restent la **propriété exclusive** de leur auteur et **ne peuvent pas être réutilisés** pour d'autres instances publiques sans autorisation écrite préalable.
