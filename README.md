# Restic and rclone backup image

This image runs several independent Restic backup jobs on a schedule. Each job has its own sources, repository, password, and optional retention policy. The runner verifies each snapshot before marking it complete, retries failed jobs, and catches up once after downtime.

## Public image

The reviewed image is published for both Linux `amd64` and `arm64`:

```text
ghcr.io/matthew-ngzc/restic-rclone-backup:0.1.1
```

Docker can pull this image without a registry login. Pin a version or digest
for scheduled backups. The `latest` tag follows the main branch.

## Set up a host

Create the configuration, credentials, and restore directories on the host.

```sh
umask 077
mkdir -p "$HOME/app-backup/config" "$HOME/app-backup/credentials" "$HOME/app-backup/restore"
cd "$HOME/app-backup"
```

The container runs as UID:GID `1000:1000` by default. If your Linux user has
different IDs, put `BACKUP_UID` and `BACKUP_GID` in the Compose `.env` file
using the values from `id -u` and `id -g`. For example:

```dotenv
BACKUP_UID=1001
BACKUP_GID=1001
```

With an override, create a `state` directory owned by that user and change
`backup-state:/state` to `./state:/state`. The container needs read access
to source files and write access to its state, credentials, and restore
directories.

Save a unique Restic password in your password manager and as one line in
`credentials/restic-password`. Set the file to mode `0600`. If you're using an
existing repository, use its existing password.

Create `config/jobs.json` with your host name, timezone, schedule, and Drive path. This file-only job keeps all verified snapshots.

```json
{
  "hostname": "backup-host",
  "timezone": "UTC",
  "jobs": {
    "files": {
      "schedule": "03:00",
      "repository": "rclone:backup-drive:Backups/backup-host/files",
      "rclone_config": "/credentials/rclone.conf",
      "password_file": "/credentials/restic-password",
      "paths": ["/sources/files"],
      "initialize": true
    }
  }
}
```

Create `compose.yaml` in the same directory. Replace `/path/to/your/app-data`
with the existing host directory you want to back up.

```yaml
services:
  backup:
    image: ghcr.io/matthew-ngzc/restic-rclone-backup:0.1.1
    user: "${BACKUP_UID:-1000}:${BACKUP_GID:-1000}"
    init: true
    restart: unless-stopped
    environment:
      RCLONE_CONFIG: /credentials/rclone.conf
    volumes:
      - backup-state:/state
      - type: bind
        source: ./config/jobs.json
        target: /config/jobs.json
        read_only: true
        bind:
          create_host_path: false
      - type: bind
        source: ./credentials
        target: /credentials
        bind:
          create_host_path: false
      - type: bind
        source: /path/to/your/app-data
        target: /sources/files
        read_only: true
        bind:
          create_host_path: false
      - type: bind
        source: ./restore
        target: /restore
        bind:
          create_host_path: false

volumes:
  backup-state:
```

Run rclone's setup. Name the remote `backup-drive`, choose Google Drive,
and authorize your backup account. rclone saves and refreshes its OAuth
credentials in the mounted `credentials` directory.

```sh
docker compose run --rm --entrypoint rclone backup \
  --config /credentials/rclone.conf config
```

For a headless host, follow the displayed `rclone authorize` instructions on
a machine with a browser. Use `drive.file` for new folders that rclone will
create. [rclone Google Drive setup](https://rclone.org/drive/) · [Headless authorization](https://rclone.org/remote_setup/)

Validate the config, initialize the repository with the first backup, and start the scheduler:

```sh
docker compose run --rm backup check-config
docker compose run --rm backup run files
docker compose up -d
```

`initialize: true` allows that first run to create the repository. Set it only for a destination you intend to create. Once opened, the state volume records the repository and a missing repository is treated as an error. Keep `backup-state` across container recreations.

To use an existing repository, omit `initialize`. Add more jobs under `jobs`
with their own repository, source mounts, and credentials as needed. See the
[two-job example](examples/jobs.json) for a file backup to Google Drive and an
application export to a local repository.

The export example needs a writable repository mount at `/repositories` and
an executable mounted at `/collectors/export-app` or supplied by a derived
image. Provide an app-specific exporter that writes at least one file into
`BACKUP_EXPORT_DIR`. Run `docker compose run --rm backup init application-export`
once if the local destination is new. For a local repository, omit
`rclone_config`. For an export-only job, omit `paths`. A job can also include
both `paths` and `export_command`.

## Restore with Compose

The restore directory is mounted at `/restore` by the example Compose file. After checking the available snapshots, restore a verified snapshot into it:

```sh
docker compose run --rm --entrypoint restic backup \
  --repo 'rclone:backup-drive:Backups/backup-host/files' \
  --password-file /credentials/restic-password \
  snapshots --host backup-host --tag backup-files-verified

docker compose run --rm --entrypoint restic backup \
  --repo 'rclone:backup-drive:Backups/backup-host/files' \
  --password-file /credentials/restic-password \
  restore SNAPSHOT_ID \
  --target /restore --verify
```

Replace `SNAPSHOT_ID` with a verified ID from the first command. Inspect the
`restore` directory before putting files back into service. On a replacement
machine, reauthorize rclone and recover the existing Restic password. Use the
same repository and host/tag filters to find your snapshots.

## Optional retention

Omit `retention` to keep all verified snapshots. An empty object or all-zero
counts also keep everything. To prune, list only the tiers you want. Omitted
tiers count as zero, so the application export example keeps daily and weekly
snapshots with no monthly, yearly, or fortnightly rule.

| Goal | Job setting |
| --- | --- |
| Keep all verified snapshots | Omit `retention` |
| Keep seven daily restore points | `"retention": {"daily": 7}` |
| Keep daily and longer history | `"retention": {"daily": 7, "weekly": 4, "monthly": 6}` |

The available tiers are `daily`, `weekly`, `fortnightly`, `monthly`, and
`yearly`. Periods use the configured timezone. The next successful backup
applies the policy to verified snapshots for that job.

## Optional Healthchecks.io monitoring

In Healthchecks.io, create a separate check for each backup you want to monitor.
Choose the job's timezone and schedule (for example, `0 4 * * *` for `04:00`).
Set grace time to cover time spent waiting behind other jobs as well as the
backup itself, and choose where Healthchecks.io should send alerts. Copy the
base HTTPS ping URL from the check into a private file, one URL per file, and
mount the file in the container. Add the mounted path to the job:

```json
"healthchecks_url_file": "/credentials/app-healthchecks-url"
```

The runner reports start, success after verification/cleanup, and failure. Jobs without a check can omit the field. A ping failure logs a warning and does not cancel the backup. See the [Healthchecks.io ping API](https://healthchecks.io/docs/http_api/).

## Maintainer CI and releases

- Pull requests run unit tests and a backup-and-restore smoke test in CI.
- A push to `main` publishes the multi-architecture image as `latest`.
- A `vX.Y.Z` tag publishes that version tag and creates the matching GitHub release.

To run the same smoke test locally:

```sh
docker build -t restic-rclone-backup:local .
python3 tests/smoke.py restic-rclone-backup:local
```

The test uses disposable local repositories and no cloud credentials.
