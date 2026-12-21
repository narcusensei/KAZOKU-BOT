# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Lecture des fichiers JSON de données sans jamais en écraser un illisible.

Règle : un fichier absent est un premier démarrage (registre vide). En revanche,
un fichier présent mais illisible, corrompu ou de forme inattendue est une donnée
à préserver : il est renommé en `<nom>.corrupt-<date>.json` avant qu'un registre
vide ne prenne sa place. Sans cela, la première écriture suivante remplaçait
définitivement tout le registre.
"""

import json
import os
from datetime import datetime
from typing import Callable, Optional


def load_json(
    path: str,
    default: Callable[[], dict],
    *,
    label: str = "",
    valid: Optional[Callable[[object], bool]] = None,
) -> dict:
    """Charge `path`. Fichier absent → `default()`.

    Fichier illisible, corrompu, ou que `valid` juge inattendu : le fichier est
    mis de côté (renommé, donc préservé) et `default()` est renvoyé. Si la mise
    de côté échoue, l'erreur est propagée : tant que les données n'ont pas été
    préservées, l'appelant ne doit rien écrire à leur place.
    """
    if not os.path.exists(path):
        return default()
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:  # JSONDecodeError et UnicodeDecodeError héritent de ValueError
        return _quarantine(path, e, label, default)
    if valid is not None and not valid(data):
        return _quarantine(path, "structure inattendue", label, default)
    return data


def _quarantine(path: str, error, label: str, default: Callable[[], dict]) -> dict:
    root, ext = os.path.splitext(path)
    kept = f"{root}.corrupt-{datetime.now().strftime('%Y%m%d-%H%M%S')}{ext}"
    os.replace(path, kept)  # Échec → OSError propagée : on ne renvoie PAS un registre vide
    print(f"🚨 DONNÉES ILLISIBLES ({label or path}) : {error}. "
          f"Fichier préservé sous {kept} — un registre vide démarre à sa place.")
    return default()
