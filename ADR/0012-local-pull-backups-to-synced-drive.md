# 0012: Pull encrypted backups locally into a synced cloud folder

Date: 2026-12-26

Status: Accepted

Supersedes: [ADR 0010](0010-encrypted-google-drive-backups.md)

## Context

The Sprite-side `rclone` + Restic backup path from ADR 0010 stopped working and
became too brittle to maintain:

1. Google retired rclone's shared OAuth client ID in 2026, so direct Google
   Drive API access now requires creating and managing a Google Cloud Console
   project and OAuth consent screen (with 7-day token expiry in Testing mode).
   Sprites' built-in API Gateway has no Google Drive or OneDrive connector.
2. The `/backup` HTTP endpoint ran `unlock`, `backup`, `forget --prune`,
   `check`, and a full restore verification synchronously inside a single
   300-second request. As the database grew past 160 MB, backups took 4 to 7
   minutes and intermittently timed out, causing GitHub Actions failures even
   when `/refresh` succeeded.
3. The backup workflow also reused one OIDC token across retries, risking 401
   rejections after long waits.

## Decision

Move off-site backups off the Sprite and make scheduled GitHub Actions CI
refresh-only:

1. `.github/workflows/refresh.yml` wakes the Sprite via `/health`, mints a
   fresh GitHub Actions OIDC token on each attempt, and calls `POST /refresh`
   only. Retire the `POST /backup` HTTP endpoint from `app.py`.
2. Run backups from the household computer using `backup.py`, pulling a
   consistent SQLite online backup from the Sprite over `sprite exec` (gzip
   streamed with SHA-256 checksum, `PRAGMA integrity_check`, and observation
   count/latest timestamp verification) into the existing local Restic
   repository inside a desktop-synced cloud folder.
3. Split maintenance by cadence:
   - Frequent scheduled `pull` runs execute `unlock`, `backup`, and `forget`
     (no `--prune` and no full restore) to keep runtime short and reduce cloud
     desktop sync churn.
   - Weekly `maintain` runs execute `unlock`, `forget --prune`, `check`, and
     restore verification (`PRAGMA integrity_check` plus observation
     count/latest timestamp).
4. Keep all real repository paths, Sprite CLI commands, log paths, and the
   Restic password file in private local configuration outside Git
   (`~/.config/k-weather/`). Never commit local synced-folder paths or secrets
   to this public repository.

## Consequences

- No Google Cloud Console project, OAuth client ID, rclone configuration, or
  cloud API refresh tokens are required for backups.
- The existing Restic snapshot history is reused in place without rewriting or
  re-initializing the repository.
- GitHub Actions CI only depends on Sprite wake-up and ECCC/MyAcuRite refresh,
  eliminating backup-induced CI timeouts and failures.
- Off-site backups run only while the household computer is awake and online;
  Task Scheduler catch-up runs missed backups after wake.
- Losing the local Restic password file still makes every backup unrecoverable,
  so keep a separate private household copy.
