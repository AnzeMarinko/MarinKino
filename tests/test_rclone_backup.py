"""Exercise backup orchestration with fake commands and private temp paths."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "scripts/rclone/rclone-sync-gdrive.sh"


@pytest.fixture
def backup(tmp_path):
    project = tmp_path / "Project with spaces"
    filters = project / "scripts/rclone/rclone-ignore.txt"
    filters.parent.mkdir(parents=True)
    filters.write_text((ROOT / "scripts/rclone/rclone-ignore.txt").read_text())
    filters.with_name("rclone-sensitive.txt").write_text(
        (ROOT / "scripts/rclone/rclone-sensitive.txt").read_text()
    )
    (project / ".env").write_text("PRIVATE_SETTING=not-for-logs\n")
    for folder in ("movies", "music", "radio-stories", "memes", "blog_images"):
        media = project / "data" / folder / "collection"
        media.mkdir(parents=True)
        (media / "item.mp4").write_bytes(b"sample")
    (project / "data/users.json").write_text("{}")
    config = tmp_path / "private rclone.conf"
    config.write_text(
        "[gdrive]\ntype=drive\n\n[marinkino_secure]\ntype=crypt\n"
        "remote=gdrive:MarinKino-encrypted\nfilename_encryption=standard\n"
        "directory_name_encryption=true\nno_data_encryption=false\n"
        f"password={'A' * 64}\npassword2={'B' * 64}\n"
    )
    config.chmod(0o600)
    archives = tmp_path / "archives"
    archives.mkdir()
    (archives / "finished.tar.age").write_bytes(b"encrypted")
    cache = tmp_path / "cache"
    calls = tmp_path / "calls.jsonl"
    # Simulate root/Linux without privileges, writes to /var, network or Drive.
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_rclone = fake_bin / "rclone"
    fake_rclone.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "if any(k.startswith('RCLONE_') for k in os.environ): sys.exit(99)\n"
        "if '--filter-from' in sys.argv:\n"
        "    source = Path(sys.argv[sys.argv.index('--filter-from') + 1])\n"
        "    target = Path(os.environ['TEST_BACKUP_CALLS'] + '.'\n"
        "                  + source.name)\n"
        "    target.write_text(source.read_text())\n"
        "with open(os.environ['TEST_BACKUP_CALLS'], 'a') as out:\n"
        "    out.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "if sys.argv[1] == os.environ.get('TEST_LOSE_AFTER'):\n"
        "    root = Path(os.environ['TEST_BACKUP_CALLS']).parent\n"
        "    (root / 'Project with spaces/data').rename(root / 'lost')\n"
        "sys.exit(int(os.environ.get('TEST_BACKUP_FAILURE', '0')))\n"
    )
    fake_rclone.chmod(0o755)
    fake_flock = fake_bin / "flock"
    fake_flock.write_text("#!/bin/sh\nexit 0\n")
    fake_flock.chmod(0o755)
    fake_docker = fake_bin / "docker"
    fake_docker.write_text(
        "#!/usr/bin/env python3\n"
        "import os, sys\n"
        "from pathlib import Path\n"
        "if sys.argv[1] == 'exec':\n"
        "    Path(os.environ['TEST_BACKUP_CALLS'] + '.save').touch()\n"
        "    sys.exit(int(os.environ.get('TEST_SAVE_FAILURE', '0')))\n"
        "if sys.argv[1] == 'inspect':\n"
        "    print(os.environ.get('TEST_REDIS_RUNNING', 'false'))\n"
        "elif sys.argv[1] == 'cp':\n"
        "    Path(sys.argv[-1]).write_bytes(\n"
        "        b'' if os.getenv('TEST_EMPTY_RDB') else b'REDIS-sample')\n"
    )
    fake_docker.chmod(0o755)
    fake_timeout = fake_bin / "timeout"
    fake_timeout.write_text('#!/bin/sh\nshift\nexec "$@"\n')
    fake_timeout.chmod(0o755)
    harness = tmp_path / "backup.sh"
    for name in ("secure_backup.py", "security_config.py"):
        shutil.copyfile(ROOT / "scripts" / name, tmp_path / name)
    subprocess.run(
        [
            "python3",
            str(tmp_path / "secure_backup.py"),
            "init",
            "--config",
            str(config),
        ],
        check=True,
        capture_output=True,
    )
    code = SOURCE.read_text()
    code = code.replace(
        "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        f"PATH='{fake_bin}':" + os.environ["PATH"],
    ).replace("[[ $EUID == 0 ]]", "[[ 1 == 1 ]]")
    code = code.replace(
        "cache=/var/cache/marinkino-rclone", f"cache='{cache}'"
    ).replace("/var/backups/marinkino", str(archives))
    harness.write_text(code)

    def run(*extra, failure=0, redis_running=True, extra_env=None):
        result = subprocess.run(
            [
                "bash",
                str(harness),
                "--project",
                str(project),
                "--config",
                str(config),
                *extra,
            ],
            env={
                **os.environ,
                "TEST_BACKUP_CALLS": str(calls),
                "TEST_BACKUP_FAILURE": str(failure),
                "TEST_REDIS_RUNNING": str(redis_running).lower(),
                **(extra_env or {}),
            },
            capture_output=True,
            text=True,
            timeout=5,
        )
        return result, (
            [json.loads(line) for line in calls.read_text().splitlines()]
            if calls.exists()
            else []
        )

    return project, run


@pytest.mark.parametrize(
    "missing", ["data", "data/users.json", "data/music", "../archives"]
)
def test_missing_source_stops_before_transfers(backup, missing):
    project, run = backup
    (project / missing).rename(project.parent / "unavailable")
    result, calls = run()
    assert result.returncode != 0
    assert not calls
    assert not (project.parent / "calls.jsonl.save").exists()


@pytest.mark.parametrize(
    "scenario",
    ["empty", "symlink", "empty-archive", "stale-archive", "no-archive"],
)
def test_unusable_source_stops_even_during_preview(backup, scenario):
    project, run = backup
    media = project / "data/movies"
    archive = project.parent / "archives/finished.tar.age"
    if scenario == "empty":
        (media / "collection/item.mp4").unlink()
        (media / "readme.json").write_text("{}")
    elif scenario == "symlink":
        media.rename(project.parent / "other")
        media.symlink_to(project.parent / "other", target_is_directory=True)
    elif scenario == "empty-archive":
        archive.write_bytes(b"")
    elif scenario == "stale-archive":
        os.utime(archive, (1, 1))
    else:
        archive.unlink()
    result, calls = run("--dry-run")
    assert result.returncode != 0
    assert not calls


@pytest.mark.parametrize(
    "opts",
    [
        {"redis_running": False},
        {"extra_env": {"TEST_SAVE_FAILURE": "1"}},
        {"extra_env": {"TEST_EMPTY_RDB": "1"}},
    ],
)
def test_unavailable_redis_snapshot_prevents_uploads(backup, opts):
    project, run = backup
    result, calls = run(**opts)
    assert result.returncode != 0
    assert not calls
    assert not list((project.parent / "cache").glob("redis.*"))
    log = next((project / "cache/logs/rclone").glob("*.log"))
    assert "exit=0" not in log.read_text()


@pytest.mark.parametrize("stage, mirrors", [("copyto", 0), ("sync", 1)])
def test_media_loss_stops_the_next_mirror(backup, stage, mirrors):
    _, run = backup
    result, calls = run(extra_env={"TEST_LOSE_AFTER": stage})
    assert result.returncode != 0
    assert sum(call[0] == "sync" for call in calls) == mirrors


def test_archives_copy_first_and_mirror_preserves_history_and_symlinks(backup):
    project, run = backup
    result, calls = run()
    assert result.returncode == 0, result.stderr
    assert [call[0] for call in calls] == ["copy", "copyto", "sync", "sync"]
    assert calls[0][2] == "marinkino_secure:archives"
    assert calls[0][calls[0].index("--include") + 1] == "*.tar.age"
    assert calls[2][1:3] == [str(project), "marinkino_secure:project"]
    assert "--links" in calls[2] and "--copy-links" not in calls[2]
    assert calls[2][calls[2].index("--backup-dir") + 1].startswith(
        "marinkino_secure:history/"
    )
    assert calls[3][1:3] == [str(project), "gdrive:MarinKino"]
    assert calls[3][calls[3].index("--backup-dir") + 1].startswith(
        "gdrive:MarinKino-history/"
    )
    assert all("--delete-excluded" not in call for call in calls)
    log = next((project / "cache/logs/rclone").glob("*.log"))
    assert "exit=0" in log.read_text()
    assert "not-for-logs" not in log.read_text()


def test_dry_run_applies_to_all_transfers(backup):
    project, run = backup
    result, calls = run("--dry-run")
    assert not (project.parent / "calls.jsonl.save").exists()
    assert result.returncode == 0
    assert len(calls) == 3 and all("--dry-run=true" in call for call in calls)


def test_redis_snapshot_is_dated_uploaded_and_private_staging_removed(backup):
    _, run = backup
    result, calls = run(redis_running=True)
    assert result.returncode == 0, result.stderr
    assert [call[0] for call in calls] == ["copy", "copyto", "sync", "sync"]
    assert calls[1][2].startswith("marinkino_secure:redis/")
    assert calls[1][2].endswith(".rdb")
    assert not Path(calls[1][1]).exists()


def test_failure_is_logged_and_stops_following_transfers(backup):
    project, run = backup
    result, calls = run(failure=7)
    assert result.returncode == 7
    assert len(calls) == 1 and calls[0][0] == "copy"
    log = next((project / "cache/logs/rclone").glob("*.log"))
    assert "exit=7" in log.read_text()


def test_environment_cannot_disable_encryption(backup):
    _, run = backup
    result, calls = run(
        extra_env={
            "RCLONE_CONFIG_MARINKINO_SECURE_TYPE": "drive",
            "RCLONE_CRYPT_NO_DATA_ENCRYPTION": "true",
            "RCLONE_CONFIG": "/bad/config",
        }
    )
    assert result.returncode == 0, result.stderr
    assert len(calls) == 4


def test_missing_sensitive_manifest_prevents_every_upload(backup):
    project, run = backup
    (project / "scripts/rclone/rclone-sensitive.txt").unlink()
    result, calls = run()
    assert result.returncode == 2
    assert calls == []


def test_real_filters_keep_media_plain_and_personal_data_private(
    backup, tmp_path
):
    binary = shutil.which("rclone")
    if not binary:
        pytest.skip("Needs local rclone executable; no network used")
    project, run = backup
    private = {
        ".env",
        "nested/.env.production",
        "credentials/account.json",
        "nested/credentials/key.json",
        "data/users.json",
        "data/test_users.json",
        "data/blog_subscribers.json",
        "nested/fitness.sqlite3",
        "nested/fitness.sqlite3-wal",
        "data/state.db",
        "data/state.db-shm",
        "configuration/certbot/conf/accounts/account.json",
        "configuration/certbot/conf/archive/site/privkey.pem",
        "data/movies/Film/readme.json",
        "data/movies/users_comments.json",
        "data/users-music-albums/user.json",
        "nested/server.key",
    }
    ordinary = {
        "data/movies/Film/movie.mp4",
        "data/movies/Film/poster.jpg",
        "data/music/album/song.flac",
        "data/blog_posts.json",
        "src/app.py",
        "docs/example.md",
        "tests/example.py",
        "scripts/example.sh",
    }
    excluded = {
        "rclone.conf",
        "backup.agekey",
        "cache/private.log",
        ".git/config",
    }
    for relative in private | ordinary | excluded:
        target = project / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("DISPOSABLE-TEST-DATA")
    result, _ = run()
    assert result.returncode == 0, result.stderr

    def selected(name):
        result = subprocess.run(
            [
                binary,
                "lsf",
                str(project),
                "--recursive",
                "--files-only",
                "--links",
                "--config",
                os.devnull,
                "--filter-from",
                str(project.parent / f"calls.jsonl.{name}.filter"),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        return set(result.stdout.splitlines())

    encrypted = selected("private")
    plain = selected("ordinary")
    assert private <= encrypted
    assert ordinary <= plain
    assert not encrypted & plain
    assert not excluded & (encrypted | plain)
    assert not list((project.parent / "cache").glob("filters.*"))


def test_plaintext_configuration_prevents_every_upload(backup):
    project, run = backup
    config = project.parent / "private rclone.conf"
    config.write_text("[gdrive]\ntype=drive\n")
    result, calls = run()
    assert result.returncode == 2
    assert calls == []
    assert not list((project.parent / "cache").glob("rclone.*.conf"))


def test_full_backup_requires_privileges_before_reading_private_files():
    if os.geteuid() == 0:
        pytest.skip("Checks the unprivileged invocation")
    result = subprocess.run(
        ["bash", str(SOURCE)], capture_output=True, text=True, timeout=5
    )
    assert result.returncode == 2
    assert "Run with sudo" in result.stderr


@pytest.mark.parametrize("failure", [0, 7])
def test_archive_becomes_uploadable_only_after_encryption_success(
    tmp_path, failure
):
    backup = tmp_path / "work/backup"
    backup.mkdir(parents=True)
    (backup / ".env").write_text("DISPOSABLE_TEST_DATA=yes\n")
    archives = tmp_path / "archives"
    archives.mkdir()
    binaries = tmp_path / "bin"
    binaries.mkdir()
    age = binaries / "age"
    age.write_text(f"#!/bin/sh\ncat\nexit {failure}\n")
    age.chmod(0o755)
    source = (ROOT / "scripts/security-update.sh").read_text()
    fragment = source.split("encrypted_temporary=$(mktemp", 1)[1].split(
        'rm -rf -- "$work/backup"', 1
    )[0]
    fragment = "encrypted_temporary=$(mktemp" + fragment
    fragment = fragment.replace("/var/backups/marinkino", str(archives))
    result = subprocess.run(
        ["bash", "-c", "set -Eeuo pipefail\n" + fragment],
        env={
            **os.environ,
            "PATH": str(binaries) + ":" + os.environ["PATH"],
            "work": str(backup.parent),
            "stamp": "test-run",
            "recipient": "fake",
        },
        capture_output=True,
        timeout=5,
    )
    assert result.returncode == failure
    assert bool(list(archives.glob("*.tar.age"))) == (failure == 0)
