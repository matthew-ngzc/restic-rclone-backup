# Restic and rclone backup image

Run multiple scheduled backup jobs in one container. Jobs run serially, retry
after failures, and catch up after downtime. The runner reads back the backup
manifest before tagging a snapshot as verified. Restore and verify a snapshot
to check the actual backup contents.

The public image is `ghcr.io/matthew-ngzc/restic-rclone-backup:0.1.1` for Linux
`amd64` and `arm64`. Pin a version for scheduled backups.

## Set up a host

Use Docker Compose and Python 3.9 or later on the host. Copy the
[example directory](examples/) into your backup directory. The image reads the
generated `jobs.json` directly, so you can also supply your own job JSON and
mounts if you already manage them elsewhere.

| File | What it does |
| --- | --- |
| `services.json` | Edit this. Each job declares its sources, schedule, destination, and optional settings. |
| `compose.yaml` | Runs the image and references the generated mount file. |
| `render-config.py` | Generates the two files below on the host. |
| `mounts.yml` | Generated for Compose from shared mounts and job sources. |
| `config/jobs.json` | Generated for the runner from job settings. |

From that directory, create the private host directories. Compose defaults to
UID and GID 1000. Set `BACKUP_UID` and `BACKUP_GID` in `.env` if the files
belong to a different user.

```sh
umask 077
mkdir -p config credentials state restore repositories
```

Save the Restic password in `credentials/restic-password` as one line with
mode `0600`. For an existing repository, use its existing password. Keep
credentials and generated state out of Git.

## Configure and start jobs

Edit the hostname, timezone, `HH:MM` schedule, and source mount in `services.json`.
The `files` example maps host `./source-files` to container `/sources/files`.
Replace the host path with the existing directory you want backed up. Job
mounts are read-only. File jobs back up their mount targets by default.
A job's `repository` overrides the default destination, which is
`repository_root` followed by the job name.

Keep the `application-export` example only if you have an executable at
`./export-app` that creates an application-consistent export. It must write at
least one file under `BACKUP_EXPORT_DIR`. An export-only job can omit `paths`
and can have no source mounts if it fetches an export over an API. To include
raw files as well, list their mounted container paths in `paths`. For a local
repository, use a writable container path and omit `rclone_config`.

Generate the files, then validate the Compose and runner configurations.

```sh
python3 render-config.py --jobs config/jobs.json
docker compose config --quiet
docker compose run --rm backup check-config
```

For Google Drive, create the `backup-drive` remote in the mounted credentials
directory and authorize it. Follow the rclone prompts for headless
authorization if needed. [Google Drive setup](https://rclone.org/drive/) ·
[Headless authorization](https://rclone.org/remote_setup/)

```sh
docker compose run --rm --entrypoint rclone backup config
```

The `files` example sets `initialize: true` so its first run can create a
new repository. Omit that setting for an existing repository. For a new
destination without auto-initialization, run
`docker compose run --rm backup init JOB` once. Preserve the host `state`
directory so the runner can track schedule and repository history.

```sh
docker compose run --rm backup run files
docker compose up -d
docker compose logs --tail 50 backup
```

Look for `files: verified backup <id>`. To change a job, edit `services.json`,
rerun the generator and both config checks, then run
`docker compose up -d --force-recreate backup` to mount the new jobs file.

### Retention and alerts

Omit `retention` to keep all verified snapshots. List only the tiers you use.
For example, `"retention": {"daily": 7, "weekly": 4}` keeps daily and weekly
restore points. Omitted counts are zero. The supported tiers are `daily`,
`weekly`, `fortnightly`, `monthly`, and `yearly`. An empty object also keeps
everything and overrides a shared retention default.

For backup alerts, create a [Healthchecks.io check](https://healthchecks.io/docs/configuring_checks/)
for each job you want monitored. Match the schedule and timezone, allow grace
time for jobs ahead of it, and choose a notification channel. Save the base
ping URL as one line in a private file under `credentials/` and set
`healthchecks_url_file` to its container path. Omit that setting for jobs
without alerts. The runner reports start, verified success, and failure.

## Restore

Use your job's repository, password file, hostname, and verified tag. For the
example file job:

```sh
docker compose run --rm --entrypoint restic backup \
  --repo 'rclone:backup-drive:Backups/backup-host/files' \
  --password-file /credentials/restic-password \
  snapshots --host backup-host --tag backup-files-verified

docker compose run --rm --entrypoint restic backup \
  --repo 'rclone:backup-drive:Backups/backup-host/files' \
  --password-file /credentials/restic-password \
  restore SNAPSHOT_ID --target /restore --verify
```

Choose a snapshot ID from the first command and inspect the files under
`restore/` before putting them back into service. On a replacement host,
recover the Restic password, reauthorize the rclone remote if needed, and
reuse the existing repository.

## Releases

Pull requests run unit and local backup/restore checks. Merges to main publish
`latest`; version tags publish the matching image and GitHub release.
