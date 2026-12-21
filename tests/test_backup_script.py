# Copyright (c) 2026 narcus
# SPDX-License-Identifier: AGPL-3.0-only

"""Sauvegarde des données (ops/backup_data.sh) : le script est réellement exécuté.

Ce script est le seul rempart contre la perte du dossier data/ du VPS : il doit
continuer de fonctionner après chaque mise en ligne. Exécuté sous Linux (la CI), comme
sur le VPS — les outils Git Bash sous Windows ne s'y prêtent pas.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops" / "backup_data.sh"
pytestmark = pytest.mark.skipif(os.name != "posix", reason="script bash du VPS : exécuté par la CI sous Linux")


def run_backup(app_dir, backup_dir, **env):
    return subprocess.run(
        ["bash", "ops/backup_data.sh"], cwd=ROOT,
        env={**os.environ, "APP_DIR": str(app_dir), "BACKUP_DIR": str(backup_dir), **env},
        capture_output=True, text=True,
    )


def make_app(tmp_path, files):
    app = tmp_path / "app"
    (app / "data").mkdir(parents=True)
    for name, content in files.items():
        (app / name).write_text(content, encoding="utf-8")
    return app


def archive_names(backup_dir, archive):
    listed = subprocess.run(["tar", "-tzf", archive.name], cwd=backup_dir, capture_output=True, text=True, check=True)
    return listed.stdout.split()


def test_backup_contains_the_data_and_never_the_token(tmp_path):
    app = make_app(tmp_path, {
        "data/warnings.json": '{"1": []}',                           # registre des sanctions
        "data/warnings.corrupt-2026-01-01_000000.json": '{"1": [',   # fichier mis de côté : à récupérer aussi
        "data/reminders.json.tmp": "écriture en cours",              # jamais une donnée complète
        ".env": "DISCORD_TOKEN=secret",                              # le jeton du bot
    })
    backups = tmp_path / "backups"

    result = run_backup(app, backups)

    assert result.returncode == 0, result.stderr
    (archive,) = backups.glob("*.tar.gz")
    names = archive_names(backups, archive)
    assert "data/warnings.json" in names
    assert "data/warnings.corrupt-2026-01-01_000000.json" in names
    assert not any(name.endswith(".tmp") for name in names)
    assert not any("env" in name for name in names)
    assert not list(backups.glob("*.part"))  # pas d'archive incomplète laissée derrière


def test_backup_checksum_verifies(tmp_path):
    app = make_app(tmp_path, {"data/warnings.json": '{"1": []}'})
    backups = tmp_path / "backups"
    run_backup(app, backups)
    (archive,) = backups.glob("*.tar.gz")

    check = subprocess.run(["sha256sum", "-c", archive.name + ".sha256"], cwd=backups, capture_output=True, text=True)

    assert check.returncode == 0, check.stderr


def test_backups_older_than_the_retention_are_purged(tmp_path):
    app = make_app(tmp_path, {"data/warnings.json": "{}"})
    backups = tmp_path / "backups"
    backups.mkdir()
    old = [backups / "k4zkbot-data-2000-01-01_000000.tar.gz", backups / "k4zkbot-data-2000-01-01_000000.tar.gz.sha256"]
    untouched = backups / "autre-chose.tar.gz"
    for path in [*old, untouched]:
        path.write_bytes(b"x")
        os.utime(path, (0, 0))  # 1er janvier 1970 : bien plus vieux que la rétention

    result = run_backup(app, backups, KEEP_DAYS="14")

    assert result.returncode == 0, result.stderr
    assert not any(path.exists() for path in old)  # purge, somme de contrôle comprise
    assert untouched.exists()                      # ne touche pas à ce qui n'est pas à lui
    assert len(list(backups.glob("*.tar.gz"))) == 2  # l'ancienne étrangère + la nouvelle


def test_missing_data_folder_is_not_an_error(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    backups = tmp_path / "backups"

    result = run_backup(app, backups)

    assert result.returncode == 0
    assert "Aucun dossier" in result.stdout
    assert not list(backups.glob("*.tar.gz"))


def test_remote_copy_is_reported_not_fatal(tmp_path):
    """Pas de rsync disponible, ou destination injoignable : la sauvegarde locale reste valide."""
    app = make_app(tmp_path, {"data/warnings.json": "{}"})
    backups = tmp_path / "backups"
    target = tmp_path / "copie-distante"   # un chemin local accepté par rsync -a, quand il est installé

    result = run_backup(app, backups, BACKUP_RSYNC_TARGET=str(target))

    assert result.returncode == 0, result.stderr
    assert list(backups.glob("*.tar.gz"))
    if shutil.which("rsync"):
        assert list(target.glob("*.tar.gz"))  # la copie a bien suivi
    else:
        assert "rsync n'est pas installé" in result.stdout
