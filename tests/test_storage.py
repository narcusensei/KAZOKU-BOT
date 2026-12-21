# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Chargement des fichiers de données : un fichier illisible est préservé, jamais écrasé.

Avant : tout chargeur renvoyait un registre vide sur erreur de lecture, et l'écriture
suivante remplaçait le fichier — un seul fichier corrompu effaçait tout un registre.
"""

import json

import pytest

import cogs.giveaway as giveaway
import cogs.moderation as moderation
import cogs.reactionrole as reactionrole
import cogs.reminder as reminder
from cogs import storage
from cogs.storage import load_json

CORRUPT = '{"111": [{"type": "Ban", "reason": "spa'  # JSON tronqué : écriture interrompue, édition manuelle…


def quarantined(path):
    """Fichiers mis de côté à côté de `path`."""
    return sorted(path.parent.glob(path.stem + ".corrupt-*.json"))


# --- cogs/storage.py ---

def test_missing_file_is_a_first_run(tmp_path):
    path = tmp_path / "data.json"
    assert load_json(str(path), lambda: {"new": True}) == {"new": True}


def test_valid_file_is_returned(tmp_path):
    path = tmp_path / "data.json"
    path.write_text('{"a": 1}', encoding="utf-8")
    assert load_json(str(path), dict) == {"a": 1}


def test_unreadable_file_is_preserved_not_replaced(tmp_path):
    path = tmp_path / "data.json"
    path.write_text(CORRUPT, encoding="utf-8")

    assert load_json(str(path), dict, label="data.json") == {}

    kept = quarantined(path)
    assert len(kept) == 1 and kept[0].name.startswith("data.corrupt-")
    assert kept[0].read_text(encoding="utf-8") == CORRUPT  # les données d'origine sont intactes
    assert not path.exists()                                 # la place est libre pour un registre neuf

    path.write_text('{"neuf": 1}', encoding="utf-8")         # l'écriture suivante n'écrase rien
    assert kept[0].read_text(encoding="utf-8") == CORRUPT


def test_unexpected_shape_is_preserved_too(tmp_path):
    path = tmp_path / "data.json"
    path.write_text('{"next_id": 4}', encoding="utf-8")  # JSON valide, mais sans la clé attendue

    def valid(data):
        return isinstance(data, dict) and isinstance(data.get("reminders"), dict)

    assert load_json(str(path), dict, valid=valid) == {}
    assert len(quarantined(path)) == 1


def test_quarantine_failure_raises_so_nothing_can_be_written(tmp_path, monkeypatch):
    """Si le fichier ne peut pas être mis de côté, l'erreur remonte : l'appelant ne doit pas
    recevoir un registre vide qu'il sauverait par-dessus les données."""
    path = tmp_path / "data.json"
    path.write_text(CORRUPT, encoding="utf-8")

    def cannot_move(src, dst):
        raise PermissionError("lecture seule")

    monkeypatch.setattr(storage.os, "replace", cannot_move)
    with pytest.raises(PermissionError):
        load_json(str(path), dict)
    assert path.read_text(encoding="utf-8") == CORRUPT  # rien n'a bougé


# --- la panne d'origine, de bout en bout ---

def test_one_corrupted_file_no_longer_wipes_the_sanction_registry(tmp_path, monkeypatch):
    """Registre sain → fichier illisible → un simple avertissement.

    Avant : il ne restait que le nouvel avertissement, sans aucune copie de l'ancien registre.
    """
    path = tmp_path / "warnings.json"
    monkeypatch.setattr(moderation, "WARNINGS_FILE", str(path))
    moderation.save_warnings_data({"111": [{"type": "Ban"}], "222": [{"type": "Kick"}]})
    path.write_text(CORRUPT, encoding="utf-8")

    moderation.add_sanction_data(333, "Avertissement", "test", "helper")

    assert set(json.loads(path.read_text(encoding="utf-8"))) == {"333"}  # le bot continue de fonctionner
    assert quarantined(path)[0].read_text(encoding="utf-8") == CORRUPT   # l'ancien registre est préservé


# --- aucun chargeur ne doit rester sur l'ancien comportement ---

LOADERS = [
    ("sanctions", moderation, "WARNINGS_FILE", "load_warnings_data", {"1": []}, {}),
    ("giveaways", giveaway, "GIVEAWAYS_FILE", "load_giveaways", {"next_id": 1, "giveaways": {}}, {"next_id": 1, "giveaways": {}}),
    ("rappels", reminder, "REMINDERS_FILE", "load_reminders", {"next_id": 1, "reminders": {}}, {"next_id": 1, "reminders": {}}),
    ("rappels-de-bump", reminder, "BUMP_REMINDERS_FILE", "load_bump_reminders", {"1": "2026-01-01"}, {}),
    ("rôles-à-réaction", reactionrole, "REACTION_ROLES_FILE", "load_rr", {"1": {}}, {}),
]


@pytest.mark.parametrize("nom, module, attr, loader, contenu, vide", LOADERS, ids=[entry[0] for entry in LOADERS])
def test_every_loader_preserves_an_unreadable_file(tmp_path, monkeypatch, nom, module, attr, loader, contenu, vide):
    path = tmp_path / "data.json"
    monkeypatch.setattr(module, attr, str(path))
    path.write_text(json.dumps(contenu), encoding="utf-8")
    assert getattr(module, loader)() == contenu  # lecture nominale inchangée

    path.write_text(CORRUPT, encoding="utf-8")
    assert getattr(module, loader)() == vide     # registre neuf…
    kept = quarantined(path)
    assert len(kept) == 1 and kept[0].read_text(encoding="utf-8") == CORRUPT  # …sans rien écraser
