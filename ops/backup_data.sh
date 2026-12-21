#!/usr/bin/env bash
# Sauvegarde des données du bot : sanctions, rappels, giveaways, rôles à réaction, rôles à restituer.
#
# Ces fichiers n'existent qu'en un seul exemplaire, sur le VPS. Les écritures du bot sont
# atomiques et un fichier illisible est mis de côté plutôt qu'écrasé (cogs/storage.py),
# mais rien ne protège d'une perte de disque ni d'une suppression accidentelle.
#
# Le fichier .env (jeton du bot) est EXCLU : il ne doit jamais figurer dans une sauvegarde.
#
# Installation, une seule fois, sur le VPS (cf. CLAUDE.md) :
#   sudo cp /home/ubuntu/KAZOKU-BOT/ops/k4zkbot-backup.service \
#           /home/ubuntu/KAZOKU-BOT/ops/k4zkbot-backup.timer /etc/systemd/system/
#   sudo systemctl daemon-reload
#   sudo systemctl enable --now k4zkbot-backup.timer    # chaque nuit
#   sudo systemctl start k4zkbot-backup.service          # essai immédiat
#
# Contrôle    : systemctl list-timers k4zkbot-backup.timer   |   ls -lh ~/backups
# Vérification: cd ~/backups && sha256sum -c k4zkbot-data-<date>.tar.gz.sha256
# Restauration: tar -xzf ~/backups/k4zkbot-data-<date>.tar.gz -C /home/ubuntu/KAZOKU-BOT
#               puis : sudo systemctl restart k4zkbot
#
# Copie hors du VPS — fortement recommandé : une archive sur le même disque ne survit
# pas à sa perte. Définir BACKUP_RSYNC_TARGET (ex. utilisateur@hote:/chemin), avec une
# clé SSH acceptée sans phrase secrète pour l'utilisateur du service, dans une surcharge :
#   sudo systemctl edit k4zkbot-backup.service
#     [Service]
#     Environment=BACKUP_RSYNC_TARGET=utilisateur@hote:/chemin
#
# Variables d'environnement (valeurs par défaut = le VPS) :
#   APP_DIR              répertoire du dépôt
#   BACKUP_DIR           où poser les archives
#   KEEP_DAYS            durée de conservation, en jours
#   BACKUP_RSYNC_TARGET  destination distante optionnelle

set -euo pipefail

APP_DIR="${APP_DIR:-/home/ubuntu/KAZOKU-BOT}"
BACKUP_DIR="${BACKUP_DIR:-/home/ubuntu/backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"

data_dir="$APP_DIR/data"
mkdir -p "$BACKUP_DIR"

if [ ! -d "$data_dir" ]; then
  echo "Aucun dossier de données à sauvegarder : $data_dir"
  exit 0
fi

name="k4zkbot-data-$(date +%Y-%m-%d_%H%M%S)"
archive="$BACKUP_DIR/$name.tar.gz"

# Une archive incomplète ne doit jamais passer pour une sauvegarde.
trap 'rm -f "$archive.part"' EXIT

# *.tmp : écriture en cours (le bot écrit dans un fichier temporaire puis remplace).
# Les fichiers mis de côté (*.corrupt-*.json) sont inclus : ce sont des données à récupérer.
tar -czf "$archive.part" -C "$APP_DIR" --exclude='*.tmp' data
tar -tzf "$archive.part" > /dev/null      # illisible → erreur → pas de sauvegarde
mv "$archive.part" "$archive"
( cd "$BACKUP_DIR" && sha256sum "$name.tar.gz" > "$name.tar.gz.sha256" )

files=$(tar -tzf "$archive" | grep -c '\.json$' || true)
echo "Sauvegarde créée : $archive ($files fichiers de données, $(du -h "$archive" | cut -f1))"

# Conservation : les archives (et leurs sommes de contrôle) plus vieilles que KEEP jours
find "$BACKUP_DIR" -maxdepth 1 -name 'k4zkbot-data-*' -mtime +"$KEEP_DAYS" -delete

# Copie distante optionnelle
if [ -n "${BACKUP_RSYNC_TARGET:-}" ]; then
  if command -v rsync > /dev/null 2>&1; then
    if rsync -a --delete "$BACKUP_DIR"/ "$BACKUP_RSYNC_TARGET"; then
      echo "Copie distante effectuée : $BACKUP_RSYNC_TARGET"
    else
      echo "⚠️ Copie distante impossible : $BACKUP_RSYNC_TARGET"
    fi
  else
    echo "⚠️ BACKUP_RSYNC_TARGET est défini mais rsync n'est pas installé"
  fi
fi
