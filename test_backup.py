import gzip
import hashlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backup import (
    BackupConfig,
    BackupError,
    backup_database,
    create_sqlite_snapshot,
    database_fingerprint,
    maintain_repository,
    pull_and_backup,
    pull_sprite_snapshot,
)
from weather_store import connect_database


class _FakeProcess:
    def __init__(self, stdout: bytes, stderr: bytes, returncode: int = 0) -> None:
        self.stdout = io.BytesIO(stdout)
        self.stderr = io.BytesIO(stderr)
        self._returncode = returncode

    def wait(self, timeout: int | None = None) -> int:
        return self._returncode

    def kill(self) -> None:
        self._returncode = -9


def _make_database(path: Path, observed_at: str = "2026-12-27T05:00:00+00:00") -> None:
    connection = connect_database(path)
    try:
        with connection:
            connection.execute(
                "INSERT INTO stations (source, station_key, name) "
                "VALUES ('eccc', 'whitehorse_a', 'WHITEHORSE A')"
            )
            connection.execute(
                "INSERT INTO observations "
                "(source, station_key, observed_at, interval, metric, value, unit, ingested_at) "
                "VALUES ('eccc', 'whitehorse_a', ?, 'daily', 'mean_temperature', -12.5, '°C', ?)",
                (observed_at, observed_at),
            )
    finally:
        connection.close()


class BackupTest(unittest.TestCase):
    def test_snapshot_is_consistent_and_independent_of_live_database(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "live.sqlite3"
            snapshot = Path(directory) / "snapshot.sqlite3"
            connection = connect_database(source)
            with connection:
                connection.execute(
                    "INSERT INTO refresh_runs (started_at, status) VALUES ('now', 'running')"
                )

            create_sqlite_snapshot(source, snapshot)
            with connection:
                connection.execute("DELETE FROM refresh_runs")
            connection.close()

            copied = sqlite3.connect(snapshot)
            self.assertEqual(
                copied.execute("SELECT count(*) FROM refresh_runs").fetchone()[0], 1
            )
            copied.close()
            if os.name != "nt":
                self.assertEqual(snapshot.stat().st_mode & 0o777, 0o600)

    def test_fingerprint_rejects_a_non_database(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            invalid = Path(directory) / "invalid.sqlite3"
            invalid.write_text("not sqlite", encoding="utf-8")
            with self.assertRaisesRegex(BackupError, "verified"):
                database_fingerprint(invalid)

    def test_configuration_does_not_accept_missing_secrets(self) -> None:
        with (
            patch.dict(os.environ, {}, clear=True),
            self.assertRaisesRegex(BackupError, "incomplete"),
        ):
            BackupConfig.from_environment(use_default_env_file=False)

    def test_configuration_loads_env_file_and_respects_process_env_precedence(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / "backup.env"
            env_file.write_text(
                "\n".join(
                    [
                        "# private backup config",
                        "K_WEATHER_BACKUP_REPOSITORY=/path/from/file",
                        'K_WEATHER_RESTIC_PASSWORD_FILE="/path/to/password"',
                        "K_WEATHER_SPRITE_CMD=wsl -d Ubuntu -- /usr/local/bin/sprite",
                        "K_WEATHER_BACKUP_LOG=/path/to/backup.log",
                    ]
                ),
                encoding="utf-8",
            )
            with patch.dict(
                os.environ,
                {"K_WEATHER_BACKUP_REPOSITORY": "/path/from/env"},
                clear=True,
            ):
                config = BackupConfig.from_environment(env_file=env_file)

        self.assertEqual(config.repository, "/path/from/env")
        self.assertEqual(config.password_file, Path("/path/to/password"))
        self.assertEqual(
            config.sprite_command,
            ("wsl", "-d", "Ubuntu", "--", "/usr/local/bin/sprite"),
        )
        self.assertEqual(config.log_file, Path("/path/to/backup.log"))

    def test_pull_sprite_snapshot_verifies_sha256_and_fingerprint(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "remote.sqlite3"
            destination = root / "pulled.sqlite3"
            _make_database(source)
            raw = source.read_bytes()
            payload = gzip.compress(raw)
            sha256 = hashlib.sha256(raw).hexdigest()
            stderr = (
                json.dumps(
                    {
                        "sha256": sha256,
                        "count": 1,
                        "latest": "2026-12-27T05:00:00+00:00",
                    }
                )
                + "\n"
            ).encode("utf-8")
            config = BackupConfig(
                repository="repository",
                password_file=root / "restic-password",
            )

            with patch(
                "backup.subprocess.Popen",
                return_value=_FakeProcess(payload, stderr),
            ):
                actual = pull_sprite_snapshot(config, destination)
            self.assertEqual(actual, (1, "2026-12-27T05:00:00+00:00"))
            self.assertEqual(destination.read_bytes(), raw)

            bad_stderr = (
                json.dumps(
                    {
                        "sha256": "0" * 64,
                        "count": 1,
                        "latest": "2026-12-27T05:00:00+00:00",
                    }
                )
                + "\n"
            ).encode("utf-8")
            with (
                patch(
                    "backup.subprocess.Popen",
                    return_value=_FakeProcess(payload, bad_stderr),
                ),
                self.assertRaisesRegex(BackupError, "checksum mismatch"),
            ):
                pull_sprite_snapshot(config, destination)

    def test_pull_and_backup_runs_fast_forget_by_default_and_optional_prune_verify(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "live.sqlite3"
            password = root / "restic-password"
            _make_database(database)
            password.write_text("synthetic-secret", encoding="utf-8")
            if os.name != "nt":
                password.chmod(0o600)
            config = BackupConfig(
                repository="repository",
                password_file=password,
                database=database,
            )

            def fake_pull(_config: BackupConfig, destination: Path):
                create_sqlite_snapshot(database, destination)
                return database_fingerprint(destination)

            calls: list[tuple[str, ...]] = []

            def fake_restic(
                _config: BackupConfig, *arguments: str, cwd: Path | None = None
            ) -> None:
                calls.append(arguments)
                if arguments[0] == "restore":
                    nested = (
                        Path(arguments[arguments.index("--target") + 1])
                        / "tmp"
                        / "old-layout"
                    )
                    nested.mkdir(parents=True)
                    create_sqlite_snapshot(database, nested / "k-weather.sqlite3")

            with (
                patch("backup.pull_sprite_snapshot", side_effect=fake_pull),
                patch("backup.run_restic", side_effect=fake_restic),
            ):
                result = pull_and_backup(config)

            self.assertEqual(result, (1, "2026-12-27T05:00:00+00:00"))
            self.assertEqual([call[0] for call in calls], ["unlock", "backup", "forget"])
            forget = calls[2]
            self.assertEqual(forget[forget.index("--group-by") + 1], "host,tags")
            self.assertNotIn("--prune", forget)

            calls.clear()
            with (
                patch("backup.pull_sprite_snapshot", side_effect=fake_pull),
                patch("backup.run_restic", side_effect=fake_restic),
            ):
                result = pull_and_backup(config, prune=True, verify=True)

            self.assertEqual(result, (1, "2026-12-27T05:00:00+00:00"))
            self.assertEqual(
                [call[0] for call in calls],
                ["unlock", "backup", "forget", "check", "restore"],
            )
            self.assertIn("--prune", calls[2])

    def test_backup_database_snapshots_local_db(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "live.sqlite3"
            password = root / "restic-password"
            _make_database(database)
            password.write_text("synthetic-secret", encoding="utf-8")
            if os.name != "nt":
                password.chmod(0o600)
            config = BackupConfig(
                repository="repository",
                password_file=password,
                database=database,
            )
            calls: list[tuple[str, ...]] = []

            def fake_restic(
                _config: BackupConfig, *arguments: str, cwd: Path | None = None
            ) -> None:
                calls.append(arguments)

            with patch("backup.run_restic", side_effect=fake_restic):
                result = backup_database(config)

            self.assertEqual(result, (1, "2026-12-27T05:00:00+00:00"))
            self.assertEqual([call[0] for call in calls], ["unlock", "backup", "forget"])

    def test_maintain_repository_prunes_checks_and_verifies_restore(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "live.sqlite3"
            password = root / "restic-password"
            _make_database(database)
            password.write_text("synthetic-secret", encoding="utf-8")
            if os.name != "nt":
                password.chmod(0o600)
            config = BackupConfig(
                repository="repository",
                password_file=password,
                database=database,
            )
            calls: list[tuple[str, ...]] = []

            def fake_restic(
                _config: BackupConfig, *arguments: str, cwd: Path | None = None
            ) -> None:
                calls.append(arguments)
                if arguments[0] == "restore":
                    target = (
                        Path(arguments[arguments.index("--target") + 1])
                        / "sub"
                        / "dir"
                    )
                    target.mkdir(parents=True)
                    create_sqlite_snapshot(database, target / "k-weather.sqlite3")

            with patch("backup.run_restic", side_effect=fake_restic):
                result = maintain_repository(config)

            self.assertEqual(result, (1, "2026-12-27T05:00:00+00:00"))
            self.assertEqual(
                [call[0] for call in calls], ["unlock", "forget", "check", "restore"]
            )
            self.assertIn("--prune", calls[1])


if __name__ == "__main__":
    unittest.main()
