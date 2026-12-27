"""Encrypted, versioned backups for K-Weather via local pull and Restic."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DATABASE = Path("yukon_weather/k-weather.sqlite3")
DEFAULT_ENV_FILE = Path.home() / ".config" / "k-weather" / "backup.env"
DEFAULT_SPRITE = "k-weather"
DEFAULT_REMOTE_DATABASE = "/home/sprite/k-weather/yukon_weather/k-weather.sqlite3"
SNAPSHOT_FILENAME = "k-weather.sqlite3"
RETENTION_ARGS = (
    "--host",
    "k-weather-sprite",
    "--tag",
    "k-weather",
    "--group-by",
    "host,tags",
    "--keep-last",
    "14",
    "--keep-daily",
    "30",
    "--keep-weekly",
    "52",
    "--keep-monthly",
    "1200",
)

REMOTE_SNAPSHOT_SCRIPT = """
import gzip
import hashlib
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

source = Path(sys.argv[1])
if not source.is_file():
    raise SystemExit("remote database is unavailable")

with tempfile.TemporaryDirectory(prefix="k-weather-snap-") as directory:
    snapshot = Path(directory) / "k-weather.sqlite3"
    src = sqlite3.connect(f"file:{source.resolve()}?mode=ro", uri=True)
    dst = sqlite3.connect(snapshot)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    check = sqlite3.connect(f"file:{snapshot.resolve()}?mode=ro", uri=True)
    try:
        integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise SystemExit("remote snapshot failed integrity check")
        count, latest = check.execute(
            "SELECT count(*), max(observed_at) FROM observations"
        ).fetchone()
    finally:
        check.close()

    digest = hashlib.sha256()
    with snapshot.open("rb") as handle:
        with gzip.GzipFile(
            fileobj=sys.stdout.buffer, mode="wb", compresslevel=1
        ) as compressed:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
                compressed.write(chunk)
    sys.stdout.buffer.flush()
    sys.stderr.write(
        json.dumps({"sha256": digest.hexdigest(), "count": count, "latest": latest})
        + "\\n"
    )
    sys.stderr.flush()
""".strip()


class BackupError(RuntimeError):
    """A privacy-safe backup failure."""


def _subprocess_kwargs() -> dict[str, object]:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def load_env_file(path: Path) -> dict[str, str]:
    """Parse simple KEY=VALUE lines from a local private env file."""
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def verify_private_file(path: Path) -> None:
    if not path.is_file():
        raise BackupError("backup secret files are missing or not private")
    if os.name != "nt" and (path.stat().st_mode & 0o077):
        raise BackupError("backup secret files are missing or not private")


def _summarize_stderr(text: str | None) -> str:
    if not text:
        return ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return ""
    if len(lines) == 1:
        summary = lines[0]
    else:
        summary = f"{lines[0]} | {lines[-1]}"
    summary = " ".join(summary.split())
    return summary[:200]


@dataclass(frozen=True)
class BackupConfig:
    repository: str
    password_file: Path
    database: Path = DEFAULT_DATABASE
    sprite: str = DEFAULT_SPRITE
    remote_database: str = DEFAULT_REMOTE_DATABASE
    sprite_command: tuple[str, ...] = ("sprite",)
    restic_command: str = "restic"
    log_file: Path | None = None

    @classmethod
    def from_environment(
        cls,
        env_file: Path | None = None,
        *,
        use_default_env_file: bool = True,
    ) -> BackupConfig:
        merged: dict[str, str] = {}
        selected_env_file = env_file
        if selected_env_file is None:
            env_override = os.environ.get("K_WEATHER_BACKUP_ENV")
            if env_override:
                selected_env_file = Path(env_override)
            elif use_default_env_file and DEFAULT_ENV_FILE.is_file():
                selected_env_file = DEFAULT_ENV_FILE
        if selected_env_file is not None:
            if not selected_env_file.is_file():
                raise BackupError("backup configuration file is missing")
            merged.update(load_env_file(selected_env_file))
        merged.update(os.environ)

        repository = merged.get("K_WEATHER_BACKUP_REPOSITORY")
        password_file = merged.get("K_WEATHER_RESTIC_PASSWORD_FILE")
        if not repository or not password_file:
            raise BackupError("backup configuration is incomplete")

        sprite_cmd_raw = merged.get("K_WEATHER_SPRITE_CMD")
        sprite_command = (
            tuple(shlex.split(sprite_cmd_raw, posix=True))
            if sprite_cmd_raw
            else ("sprite",)
        )
        if not sprite_command:
            raise BackupError("backup configuration is incomplete")

        log_raw = merged.get("K_WEATHER_BACKUP_LOG")
        return cls(
            repository=repository,
            password_file=Path(password_file),
            database=Path(merged.get("K_WEATHER_DB", str(DEFAULT_DATABASE))),
            sprite=merged.get("K_WEATHER_SPRITE", DEFAULT_SPRITE),
            remote_database=merged.get(
                "K_WEATHER_REMOTE_DB", DEFAULT_REMOTE_DATABASE
            ),
            sprite_command=sprite_command,
            restic_command=merged.get("K_WEATHER_RESTIC_CMD", "restic"),
            log_file=Path(log_raw) if log_raw else None,
        )

    def environment(self) -> dict[str, str]:
        environment = os.environ.copy()
        environment.update(
            RESTIC_REPOSITORY=self.repository,
            RESTIC_PASSWORD_FILE=str(self.password_file),
        )
        return environment


def create_sqlite_snapshot(source: Path, destination: Path) -> None:
    """Use SQLite's online backup API rather than copying live DB/WAL files."""
    if not source.is_file():
        raise BackupError("weather database is unavailable")
    source_connection = sqlite3.connect(f"file:{source.resolve()}?mode=ro", uri=True)
    destination_connection = sqlite3.connect(destination)
    try:
        source_connection.backup(destination_connection)
    except sqlite3.Error as error:
        raise BackupError("could not create a consistent database snapshot") from error
    finally:
        destination_connection.close()
        source_connection.close()
    if os.name != "nt":
        destination.chmod(0o600)


def database_fingerprint(path: Path) -> tuple[int, str | None]:
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    try:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise BackupError("restored database failed its integrity check")
        return connection.execute(
            "SELECT count(*), max(observed_at) FROM observations"
        ).fetchone()
    except sqlite3.Error as error:
        raise BackupError("restored database could not be verified") from error
    finally:
        connection.close()


def pull_sprite_snapshot(
    config: BackupConfig, destination: Path
) -> tuple[int, str | None]:
    """Stream a consistent gzipped SQLite snapshot from the Sprite and verify it."""
    command = (
        *config.sprite_command,
        "exec",
        "--no-stdin",
        "-s",
        config.sprite,
        "--",
        "python3",
        "-c",
        REMOTE_SNAPSHOT_SCRIPT,
        config.remote_database,
    )
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            **_subprocess_kwargs(),
        )
    except OSError as error:
        raise BackupError(f"could not start sprite snapshot command: {error}") from error

    digest = hashlib.sha256()
    assert process.stdout is not None
    assert process.stderr is not None
    decompress_error: Exception | None = None
    try:
        with gzip.GzipFile(fileobj=process.stdout, mode="rb") as compressed:
            with destination.open("wb") as output:
                while True:
                    chunk = compressed.read(1024 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
                    output.write(chunk)
    except (OSError, EOFError) as error:
        decompress_error = error
    finally:
        process.stdout.close()

    stderr_bytes = process.stderr.read()
    process.stderr.close()
    try:
        returncode = process.wait(timeout=600)
    except subprocess.TimeoutExpired as error:
        process.kill()
        process.wait()
        raise BackupError("sprite snapshot command timed out") from error

    stderr_text = stderr_bytes.decode("utf-8", errors="replace")
    if returncode != 0:
        detail = _summarize_stderr(stderr_text)
        message = "sprite snapshot command failed"
        if detail:
            message = f"{message}: {detail}"
        raise BackupError(message)
    if decompress_error is not None:
        raise BackupError("could not decompress sprite snapshot stream") from decompress_error

    stderr_lines = [line.strip() for line in stderr_text.splitlines() if line.strip()]
    if not stderr_lines:
        raise BackupError("sprite snapshot metadata is missing")
    try:
        metadata = json.loads(stderr_lines[-1])
        expected_sha256 = metadata["sha256"]
        expected = (int(metadata["count"]), metadata["latest"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        raise BackupError("sprite snapshot metadata is invalid") from error

    if digest.hexdigest() != expected_sha256:
        raise BackupError("sprite snapshot checksum mismatch")

    actual = database_fingerprint(destination)
    if actual != expected:
        raise BackupError("sprite snapshot fingerprint mismatch")

    if os.name != "nt":
        destination.chmod(0o600)
    return actual


def run_restic(
    config: BackupConfig,
    *arguments: str,
    cwd: Path | None = None,
    timeout: int = 600,
) -> None:
    try:
        subprocess.run(
            (config.restic_command, *arguments),
            cwd=cwd,
            env=config.environment(),
            capture_output=True,
            text=True,
            check=True,
            timeout=timeout,
            **_subprocess_kwargs(),
        )
    except subprocess.CalledProcessError as error:
        detail = _summarize_stderr(error.stderr)
        message = f"encrypted backup operation failed ({arguments[0]})"
        if detail:
            message = f"{message}: {detail}"
        raise BackupError(message) from error
    except (OSError, subprocess.SubprocessError) as error:
        raise BackupError(
            f"encrypted backup operation failed ({arguments[0]})"
        ) from error


def _find_restored_database(restore_directory: Path) -> Path | None:
    return next(restore_directory.rglob(SNAPSHOT_FILENAME), None)


def _backup_snapshot_file(
    config: BackupConfig,
    snapshot: Path,
    expected: tuple[int, str | None],
    *,
    prune: bool = False,
    verify: bool = False,
) -> tuple[int, str | None]:
    verify_private_file(config.password_file)

    # Interrupted operations can leave a stale repository lock behind. Restic
    # removes only locks it can prove are stale unless --remove-all is passed.
    run_restic(config, "unlock")
    run_restic(
        config,
        "backup",
        snapshot.name,
        "--host",
        "k-weather-sprite",
        "--tag",
        "k-weather",
        cwd=snapshot.parent,
    )
    forget_arguments = ["forget", *RETENTION_ARGS]
    if prune:
        forget_arguments.append("--prune")
    run_restic(config, *forget_arguments)

    if verify:
        run_restic(config, "check")
        restore_directory = snapshot.parent / "restore"
        run_restic(
            config,
            "restore",
            "latest",
            "--host",
            "k-weather-sprite",
            "--tag",
            "k-weather",
            "--target",
            str(restore_directory),
        )
        restored = _find_restored_database(restore_directory)
        if restored is None or database_fingerprint(restored) != expected:
            raise BackupError("restored database does not match its snapshot")
        shutil.rmtree(restore_directory, ignore_errors=True)

    return expected


def initialize_repository(config: BackupConfig) -> None:
    verify_private_file(config.password_file)
    run_restic(config, "init")


def pull_and_backup(
    config: BackupConfig,
    *,
    prune: bool = False,
    verify: bool = False,
) -> tuple[int, str | None]:
    """Pull a consistent snapshot from the Sprite and store it in Restic."""
    with tempfile.TemporaryDirectory(prefix="k-weather-backup-") as directory:
        snapshot = Path(directory) / SNAPSHOT_FILENAME
        expected = pull_sprite_snapshot(config, snapshot)
        return _backup_snapshot_file(
            config, snapshot, expected, prune=prune, verify=verify
        )


def backup_database(
    config: BackupConfig,
    *,
    prune: bool = False,
    verify: bool = False,
) -> tuple[int, str | None]:
    """Snapshot and back up a local K-Weather database."""
    with tempfile.TemporaryDirectory(prefix="k-weather-backup-") as directory:
        snapshot = Path(directory) / SNAPSHOT_FILENAME
        create_sqlite_snapshot(config.database, snapshot)
        expected = database_fingerprint(snapshot)
        return _backup_snapshot_file(
            config, snapshot, expected, prune=prune, verify=verify
        )


def maintain_repository(config: BackupConfig) -> tuple[int, str | None]:
    """Prune, check, and restore-verify the latest snapshot in Restic."""
    verify_private_file(config.password_file)
    run_restic(config, "unlock")
    run_restic(config, "forget", *RETENTION_ARGS, "--prune")
    run_restic(config, "check")
    with tempfile.TemporaryDirectory(prefix="k-weather-maintain-") as directory:
        restore_directory = Path(directory) / "restore"
        run_restic(
            config,
            "restore",
            "latest",
            "--host",
            "k-weather-sprite",
            "--tag",
            "k-weather",
            "--target",
            str(restore_directory),
        )
        restored = _find_restored_database(restore_directory)
        if restored is None:
            raise BackupError("restored database is missing from latest snapshot")
        return database_fingerprint(restored)


def _write_log(log_file: Path | None, line: str) -> None:
    if log_file is None:
        return
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with log_file.open("a", encoding="utf-8") as handle:
        handle.write(f"{line}\n")


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("pull", "backup", "maintain", "init"))
    parser.add_argument("--env-file", type=Path, default=None)
    parser.add_argument("--log-file", type=Path, default=None)
    parser.add_argument("--prune", action="store_true")
    parser.add_argument("--verify", action="store_true")
    arguments = parser.parse_args()

    log_file = arguments.log_file
    try:
        config = BackupConfig.from_environment(env_file=arguments.env_file)
        if log_file is None:
            log_file = config.log_file
        if arguments.operation == "init":
            initialize_repository(config)
            line = f"{_timestamp()} ok init"
        elif arguments.operation == "pull":
            count, latest = pull_and_backup(
                config, prune=arguments.prune, verify=arguments.verify
            )
            line = (
                f"{_timestamp()} ok pull observations={count} latest={latest or 'none'}"
            )
        elif arguments.operation == "backup":
            count, latest = backup_database(
                config, prune=arguments.prune, verify=arguments.verify
            )
            line = (
                f"{_timestamp()} ok backup observations={count} "
                f"latest={latest or 'none'}"
            )
        else:
            count, latest = maintain_repository(config)
            line = (
                f"{_timestamp()} ok maintain observations={count} "
                f"latest={latest or 'none'}"
            )
    except BackupError as error:
        line = f"{_timestamp()} error {arguments.operation} {error}"
        _write_log(log_file, line)
        sys.stderr.write(f"{line}\n")
        return 1

    _write_log(log_file, line)
    sys.stdout.write(f"{line}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
