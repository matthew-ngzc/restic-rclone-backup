# Restic and rclone backup image

Run one backup service in a Compose project to schedule several independent jobs. Each job has its own sources, repository, and retention policy. The runner executes jobs in sequence, retries failed jobs, and catches up once after downtime. It uses Restic to encrypt data and rclone for destinations such as Google Drive.

## Configure a deployment

Build the image with `docker build -t restic-rclone-backup:local .`. Add the image as a service in the consumer's Compose project.

```yaml
services:
  backup:
    image: restic-rclone-backup:local
    init: true
    restart: unless-stopped
    volumes:
      - backup-state:/state
      - ./jobs.json:/config/jobs.json:ro
      - ${BACKUP_CREDENTIALS_DIR:?set BACKUP_CREDENTIALS_DIR}:/credentials
      - ${APP_DATA_DIR:?set APP_DATA_DIR}:/sources/app:ro
volumes:
  backup-state:
```

The image runs as UID and GID 1000. Give that account access to the sources, credentials, and state volume. Mount a host path or share an app's named volume read-only to make it visible inside the container. Run an app-consistent export for live databases. An optional `export_command` array can write to `BACKUP_EXPORT_DIR`, which the runner includes in that job's backup. Supply any app-specific tools through a derived image or a mounted exporter.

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

Authorize the chosen Drive account with `rclone config` and place its config and the Restic password in the private credentials directory. rclone needs write access there to refresh its OAuth credentials. With the `drive.file` scope, let rclone create the new folders. Keep a recovery copy of the Restic password outside the host and Drive.

Set `initialize` only for a destination you intend to create. After a job has opened its repository, the state volume records that fact and the runner treats a missing repository as an error.

Use `docker compose run --rm backup check-config` to validate job settings, then `docker compose run --rm backup run app` for a first backup. Start the scheduler with `docker compose up -d`. Keep the named volume across recreations for the schedule and repository history.

## Retention

Retention is optional per job. Leave out `retention` to keep every snapshot.
Each count defaults to zero. Setting a positive count turns on expiration
according to the tiers you choose. The next successful backup applies the
policy to the job's existing snapshots. For a document archive with a
longer recovery window, use a policy such as this one.

```json
"retention": {
  "daily": 7,
  "weekly": 4,
  "monthly": 6,
  "yearly": 2
}
```

The runner keeps the latest verified snapshot per date in the daily window,
which ends on the latest verified backup's local date. It then selects one
snapshot per older period in order of increasing length. Each tier looks
before the oldest period selected by the previous tier. Empty periods have
no recovery point, so it can take time to fill every tier.

Weeks start on Monday. Fortnights are fixed 14-day periods starting from
Monday, January 5, 1970. Months and years follow the calendar. The job's
timezone defines date boundaries. Omit a tier or set it to zero to skip it.
For example, `"retention": {"monthly": 3}` keeps one verified backup per
calendar month for up to three months with snapshots. The job still makes
backups on its regular schedule.

## Healthchecks.io monitoring

Create one Healthchecks.io check per backup job. Use the job's schedule and
timezone. For a job scheduled at 03:00, enter `0 3 * * *` and allow enough
grace time for earlier jobs in the queue and for the backup to finish.

Save the check's private HTTPS ping URL as a single line in a file in the
mounted credentials directory. Add the file path to that job's config.

```json
"healthchecks_url_file": "/credentials/app-healthchecks-url"
```

The runner sends a start signal, then reports success after snapshot
verification and any configured cleanup. A failed backup sends a failure
signal. Healthchecks.io can also alert when the job never starts. Omit the
field to disable monitoring. If a ping fails, the backup proceeds and the
runner logs a warning without including the private URL. [Healthchecks.io ping API](https://healthchecks.io/docs/http_api/)

## Restore a snapshot

Configure Restic and rclone on a recovery machine. Set `RCLONE_CONFIG` to the authorized rclone config, `RESTIC_PASSWORD_FILE` to the recovered password file, and `RESTIC_REPOSITORY` to the job's repository. Select and restore a verified snapshot.

```sh
restic snapshots --tag backup-app-verified
restic restore SNAPSHOT_ID --target /path/to/private-restore --verify
```

After verifying the restored files, follow the application's recovery instructions for its export and files.

## Test locally

Build the image, then run the smoke test with Docker available.

```sh
docker build -t restic-rclone-backup:local .
python3 tests/smoke.py restic-rclone-backup:local
```

The test runs scheduled jobs against disposable local rclone repositories, verifies that a failed job leaves later jobs runnable, and restores backed-up files. It uses no Google Drive credentials.

## Release

Build for Linux ARM64 for the Pi and Linux AMD64 if x86 hosts will use the same tag. The consumer can pin a reviewed release tag or digest in Compose. [GitHub Container Registry](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)
