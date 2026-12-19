# Restic and rclone backup image

This image runs several independent Restic backup jobs on a schedule. Each job has its own sources, repository, password, and optional retention policy. The runner verifies each snapshot before marking it complete, retries failed jobs, and catches up once after downtime.

## Public image

The reviewed image is published for both Linux `amd64` and `arm64`:

```text
ghcr.io/matthew-ngzc/restic-rclone-backup:0.1.0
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

Create `config/jobs.json` and edit the host name, timezone, schedule, and Drive path.

```json
{
  "hostname": "my-host",
  "timezone": "Asia/Singapore",
  "jobs": {
    "app": {
      "schedule": "03:00",
      "repository": "rclone:backup-drive:Backups/my-host/app",
      "rclone_config": "/credentials/rclone.conf",
      "password_file": "/credentials/restic-password",
      "paths": ["/sources/app"],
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
    image: ghcr.io/matthew-ngzc/restic-rclone-backup:0.1.0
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
        target: /sources/app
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
docker compose run --rm backup run app
docker compose up -d
```

`initialize: true` allows that first run to create the repository. Set it only for a destination you intend to create. Once opened, the state volume records the repository and a missing repository is treated as an error. Keep `backup-state` across container recreations.

Add more jobs under `jobs` with separate repository paths, source bindings, and (if needed) credentials. A source can be an application volume or host directory mounted read-only. For live databases, use an app-consistent export: `export_command` may write files below `BACKUP_EXPORT_DIR`, and those files are included in that job's snapshot. Supply the exporter through a derived image or another mounted executable.

## Restore with Compose

The restore directory is mounted at `/restore` by the example Compose file. After checking the available snapshots, restore a verified snapshot into it:

```sh
docker compose run --rm --entrypoint restic backup \
  --repo 'rclone:backup-drive:Backups/my-host/app' \
  --password-file /credentials/restic-password \
  snapshots --host my-host --tag backup-app-verified

docker compose run --rm --entrypoint restic backup \
  --repo 'rclone:backup-drive:Backups/my-host/app' \
  --password-file /credentials/restic-password \
  restore SNAPSHOT_ID \
  --target /restore --verify
```

Replace `SNAPSHOT_ID` with a verified ID from the first command. Inspect the
`restore` directory before putting files back into service. On a replacement
machine, reauthorize rclone and recover the existing Restic password. Use the
same repository and host/tag filters to find your snapshots.

## Optional retention

Omit `retention` to keep every verified snapshot. To enable cleanup, add only the tiers you need; counts default to zero:

```json
"retention": {
  "daily": 7,
  "weekly": 4,
  "fortnightly": 0,
  "monthly": 6,
  "yearly": 2
}
```

Daily counts use dates in the job's timezone. Weekly, fortnightly, monthly, and
yearly counts keep one verified snapshot per older period. The next successful
backup applies the policy to existing snapshots.

## Optional Healthchecks.io monitoring

Create one Healthchecks.io check per job, using the job's timezone and schedule (for example, `0 3 * * *` for `03:00`). Put the private ping URL on one line in the credentials directory and add this field to the job:

```json
"healthchecks_url_file": "/credentials/app-healthchecks-url"
```

The runner reports start, success after verification/cleanup, and failure. Omit the field to disable monitoring. A ping failure logs a warning and does not cancel the backup. See the [Healthchecks.io ping API](https://healthchecks.io/docs/http_api/).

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
