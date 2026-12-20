# Restic and rclone backup image

Schedule a folder backup to Google Drive and restore a file to check it. The example uses the public
`ghcr.io/matthew-ngzc/restic-rclone-backup:latest` image on Linux `amd64` or
`arm64`.

## Setup outline

1. [Install the tools and create the backup directory](#step-1-create-the-backup-directory).
2. [Fill in `.env`](#step-2-set-the-restic-password-in-env).
3. [Set up the backup job](#step-3-set-up-the-file-job-in-servicesjson).
4. [Connect Google Drive or choose local storage](#step-4-connect-google-drive).
5. [Generate the config and start Compose](#step-5-generate-the-config-and-start-the-backup-service).
6. [Confirm the first backup](#step-6-confirm-the-first-backup).

- [Restore a backup](#restore-a-backup)
- [Update backup jobs](#update-backup-jobs)
- [Retention](#retention)
- [Application exports](#application-exports)
- [Backup alerts](#backup-alerts)

Edit `services.json` when you add or change a job. The renderer creates the
files that Compose and the image read.

```mermaid
flowchart LR
    A["Edit services.json<br/>Jobs and source mounts"] --> B["Run render-config.py"]
    B --> C["mounts.yml<br/>Compose reads the mounts"]
    B --> D["config/jobs.json<br/>The backup image reads the jobs"]
    C --> E["Backup container"]
    D --> E
    E --> F["Restic repository"]
```

## Step 1. Create the backup directory

**1a.** On the Linux backup host, open a terminal in the directory where you
want to download the example. Check for Git, Docker Compose, and Python 3.9
or later.

```sh
git --version
docker compose version
python3 --version
```

If a command is missing or its version is too old, install or update that
tool, then rerun the checks.

<details>
<summary>Install or update the tools</summary>

- **Git.** Install or update your distribution's `git` package.
  [Git installation guide](https://git-scm.com/install/linux)
- **Docker Compose.** Install Docker Engine and the current Compose plugin
  if `docker compose version` fails or you only have the legacy
  `docker-compose` command.
  [Docker Engine install guide](https://docs.docker.com/engine/install/) ·
  [Install or update the Compose plugin](https://docs.docker.com/compose/install/linux/)
- **Python.** Install a supported Python 3 release from your distribution.
  If your current `python3` is below 3.9, install a newer Python and use its
  command in Step 5. [Python releases](https://www.python.org/downloads/)

On Debian or Ubuntu, this installs Git or Python if they are missing and
updates them to the versions offered by your configured repositories:

```sh
sudo apt update
sudo apt install git python3
```

</details>

**1b.** Download the [example files](examples/) and copy them to a new
directory. This step moves your terminal into `~/app-backup`.

```sh
git clone https://github.com/matthew-ngzc/restic-rclone-backup.git &&
mkdir -m 700 "$HOME/app-backup" &&
cp -R restic-rclone-backup/examples/. "$HOME/app-backup/" &&
cd "$HOME/app-backup" &&
umask 077 &&
mkdir -p config credentials state restore repositories
```

If `~/app-backup` already exists, choose a new directory. For the rest of this
guide, run commands from **`~/app-backup`, beside `docker-compose.yml`**, unless the step
names another computer. If you open a new terminal, run
`cd "$HOME/app-backup"` first. Keep the `state` directory between container
recreations.

<details>
<summary>Which files to edit</summary>

| File | Use |
| --- | --- |
| [`services.json`](examples/services.json) | Edit schedules, destinations, and the paths each job can access here. |
| [`docker-compose.yml`](examples/docker-compose.yml) | Starts the image and loads `mounts.yml`. |
| [`render-config.py`](examples/render-config.py) | Generates `mounts.yml` and `config/jobs.json`. |
| `config/jobs.json` | The generated job file the image reads. You can supply this file and your own mounts if you manage Compose separately. |

</details>

## Step 2. Set the Restic password in .env

> [!IMPORTANT]
> **Save the repository password somewhere you can reach if this host is lost.**
> Use a password manager or another secure place separate from the backup host.
> You cannot restore the backups without a working password for the repository.

**2a.** Copy the [environment template](examples/.env.example) to `.env` and
set its permissions to mode 600. If you already have the file, keep it.

```sh
if [ ! -f .env ]; then cp .env.example .env; fi
chmod 600 .env
```

**2b.** Open `.env` in Nano or your usual editor.

```sh
nano .env
```

Set `RESTIC_PASSWORD` to the password you saved. For an existing repository,
use its existing password.
Leave the Healthchecks URL lines blank if you do not use alerts.

```dotenv
RESTIC_PASSWORD='your-restic-password'
HEALTHCHECKS_URL=
```

In Nano, press **Ctrl+O**, **Enter**, then **Ctrl+X** to save and exit.

**2c.** Confirm the permissions without printing the password.

```sh
ls -l .env
```

The line should start with `-rw-------`.

### Values to put in .env

The [environment template](examples/.env.example) lists the example's
variables. Fill in the required password and leave optional values blank
or commented out unless you use them.

| Variable | What to enter |
| --- | --- |
| `RESTIC_PASSWORD` | **Required.** The password for the Restic repository. Jobs use this by default. |
| `HEALTHCHECKS_URL` | Base ping URL for the example file job. Leave blank to skip its alerts. |
| `HEALTHCHECKS_APPLICATION_EXPORT_URL` | Base ping URL for the optional application export job. Leave blank to skip its alerts. |
| `BACKUP_UID`, `BACKUP_GID` | Container user and group IDs. Each defaults to `1000`. |
| `BACKUP_IMAGE` | Image override for a specific build, tag, or digest. Leave blank to use the example's default image. |

<details>
<summary>File permissions, user IDs, and passwords per job</summary>

Compose passes the values from `.env` to the backup container. Keep the
file out of Git and avoid sharing Docker inspection or resolved config
output, which can show the values. Use single quotes for literal values.

Run `id -u` and `id -g` as the user who owns the backup files. If either
differs from `1000`, set the corresponding variable above. The container
needs read access to sources and write access to `credentials/`, `state/`,
`restore/`, and any local repository.

To give one job a different password, set its `password_env` in
`services.json` to another variable name and add that variable to `.env`.
For a direct Restic restore, provide that job's password as `RESTIC_PASSWORD`.

</details>

### Backup alerts

<details>
<summary>Get backup alerts from Healthchecks.io</summary>

1. [Create a Healthchecks.io check](https://healthchecks.io/docs/configuring_checks/)
   for the job. Match its schedule and timezone. Allow grace time for both
   the backup and any jobs ahead of it.
2. Choose a notification channel. Copy the base HTTPS ping URL from the
   check, without appending `/start` or `/fail`.
3. Put the URL in `HEALTHCHECKS_URL` in `.env` for the `files` job.
   The example already points `healthchecks_url_env` to that variable.
   If the service is already running, recreate the container after changing
   `.env`:

   ```sh
   docker compose up -d --force-recreate backup
   ```

4. After the backup finishes, confirm that the check shows a successful ping.

Use one check and variable per monitored job. The base HTTPS ping URL is the
only credential needed. A blank or unset URL leaves alerts off.
[Healthchecks.io ping API](https://healthchecks.io/docs/http_api/)

</details>

## Step 3. Set up the file job in services.json

**3a.** Choose the files or folders you want to back up. The container user
needs permission to read them.

**3b.** Open `services.json` in your backup directory.

```sh
nano services.json
```

The [example file](examples/services.json) contains one job named `files`.

```json
{
  "hostname": "backup-host",
  "timezone": "UTC",
  "repository_root": "rclone:backup-drive:Backups/backup-host",
  "shared_mounts": [
    { "source": "./config/jobs.json", "target": "/config/jobs.json" },
    { "source": "./credentials", "target": "/credentials", "writable": true },
    { "source": "./state", "target": "/state", "writable": true },
    { "source": "./restore", "target": "/restore", "writable": true },
    { "source": "./repositories", "target": "/repositories", "writable": true }
  ],
  "jobs": {
    "files": {
      "schedule": "03:00",
      "rclone_config": "/credentials/rclone.conf",
      "healthchecks_url_env": "HEALTHCHECKS_URL",
      "mounts": { "/sources/files": "/srv/documents" },
      "initialize": true
    }
  }
}
```

Change the settings that apply to you:

- **Backup source.** In `mounts`, the left side is the path inside the
  container and the right side is the path on your host. Replace the example
  `/srv/documents` with a path you chose, such as
  `"/sources/files": "/mnt/data/photos"`. Add a mount for each source, or
  [list selected paths inside a folder](#choose-specific-files-and-folders).
- **Time and timezone.** Set `timezone` to your timezone, such as
  `"Europe/Berlin"`. Set `schedule` to the local time you want, such as
  `"22:30"` for 10:30 p.m.
- **Host and destination.** Set `hostname` to a name you recognize in the
  snapshot list. Change `repository_root` to pick the remote and folder.
  The example appends the job name to that root, so `files` writes to
  `rclone:backup-drive:Backups/backup-host/files`.
- **Existing repository.** Remove `"initialize": true` and use the
  repository’s original password in `.env`. Keep the setting for a new
  repository that you want the job to create.
- **Retention.** The example keeps all verified snapshots. To keep a limited
  history, add one of the [retention settings](#retention) below to the job.

Leave `shared_mounts` as shown for this setup. The entries give the
container access to its config, credentials, state, restores, and local
repositories.

### Choose specific files and folders

<details>
<summary>Back up a list of paths or a whole folder</summary>

By default, the job backs up each source in `mounts`. Set `paths` to select
specific files or folders inside those mounts. For example, to back up
`Testing/Files/` and `Testing/Box.txt`, use these settings on the job:

```json
{
  "mounts": {
    "/sources/Testing": "./Testing"
  },
  "paths": [
    "/sources/Testing/Files",
    "/sources/Testing/Box.txt"
  ]
}
```

`./Testing` is on the host, beside `docker-compose.yml`. The container can
read that folder. The paths in the list are inside the container and must
exist when the job runs. Restic backs up the contents of `Files/` and the
single file `Box.txt`. It skips other items in `Testing/`. To limit what the
container can read, mount each source individually and omit `paths`.

Use literal paths in the job's `paths` list. Restic itself also supports
pattern filters such as `--exclude '*.tmp'`. Those flags are available when
running [Restic directly](https://restic.readthedocs.io/en/stable/040_backup.html#excluding-files).

</details>

<details>
<summary>How to write another job and choose a repository</summary>

Each entry inside `jobs` has a unique name. To add a job, copy the `files`
entry, give the new entry a different name, and put a comma between the two
entries. Give the second job its own `schedule` and container mount paths.
Use double quotes around keys and paths. JSON does not allow comments or a
trailing comma after the last entry.

| Setting | Where it goes | Example |
| --- | --- | --- |
| Hostname and timezone | Top level | `"hostname": "backup-host"`, `"timezone": "UTC"` |
| Common job settings | Under `defaults` | `"retention": {"daily": 7}` |
| Destination prefix | Top-level `repository_root` | `rclone:backup-drive:Backups/backup-host` |
| Destination override | On one job, as `repository` | `/repositories/files` for a local repository |
| Read-only sources | Under a job's `mounts` | `"/sources/files": "/srv/documents"` |

The renderer appends the job name to `repository_root` unless the job sets
`repository` itself. With the example values, the full destination is
`rclone:backup-drive:Backups/backup-host/files`.

Use a separate repository for each job.

</details>

### Retention

Omit `retention` to keep every verified snapshot. The `files` example uses this default.

<details>
<summary>See examples for three daily backups or daily and weekly backups</summary>

> [!CAUTION]
> Retention can permanently delete existing snapshots after the next verified
> backup. Check which restore points you need before you enable or shorten it.

Add the `retention` property inside `jobs.files`, beside `schedule` and
`mounts`. If you add it after `initialize`, put a comma after `true`.
Each snippet below shows the retention property inside a JSON object.

**Keep the last three days of backups.**

```json
{
  "retention": { "daily": 3 }
}
```

This keeps the newest verified snapshot per calendar day for three days,
counting from the date of the latest verified snapshot. If your latest
backup is Thursday, it keeps Thursday, Wednesday, and Tuesday when there
is a snapshot for each day. It does not fill a missed day with an older one.

**Keep four daily snapshots and two weekly snapshots.**

```json
{
  "retention": { "daily": 4, "weekly": 2 }
}
```

This keeps one snapshot per day for the latest four calendar days. It then
keeps the newest eligible snapshot from each of the two most recent
Monday–Sunday weeks with backups outside those four days. With a backup
every day through Thursday, that means Monday through Thursday plus the
previous two Sundays. In this example the weekly snapshots are four and
eleven days old. Their age depends on when the backups ran.

Retention uses the timezone in `services.json`. Omit tiers you do not use.
Their counts default to zero. The supported tiers are `daily`, `weekly`,
`fortnightly`, `monthly`, and `yearly`. Use `"retention": {}` to override
a shared retention default and keep everything. Apply the change using
[Update backup jobs](#update-backup-jobs).

</details>

### Application exports

<details>
<summary>Add an application export as another job</summary>

Once the first backup is working, you can add an application export.

1. Copy the named entry from [`application-export.job.json`](examples/application-export.job.json)
   into the `jobs` object in `services.json`.
2. Place your app's export script at `./export-app`. It must generate an
   application-consistent export and write at least one file under the
   directory named by `BACKUP_EXPORT_DIR`. Run `chmod +x export-app` to make
   it executable.
3. Leave `HEALTHCHECKS_APPLICATION_EXPORT_URL` blank if you are leaving
   alerts off. The example writes to a local repository, so it omits
   `rclone_config`.
4. Run the renderer command under [Update backup jobs](#update-backup-jobs).
   For a new repository, run
   `docker compose run --rm backup init application-export` once. Apply the
   Compose command in that section and check the logs after the backup runs.

An export-only job can omit `paths`. If you also want raw files in the same
snapshot, list their mounted container paths under `paths`. An exporter that
fetches data from an API may need no source mounts.

</details>

## Step 4. Connect Google Drive

**4a.** [Create a Google OAuth client for rclone](https://rclone.org/drive/#making-your-own-client-id).
On a computer with a browser, [install rclone](https://rclone.org/install/) if
needed.

**4b.** Start rclone's setup on that computer.

```sh
umask 077
rclone --config "$HOME/backup-rclone.conf" config
```

1. Enter `n` for **New remote** and name it `backup-drive`.
2. Enter `drive` for Google Drive. Provide the OAuth client ID and secret,
   then follow the browser prompts to authorize access.
3. Confirm the new remote and enter `q` to quit. [Google Drive configuration guide](https://rclone.org/drive/)

**4c.** Install the config on the backup host. If you authorized rclone on
another computer, transfer the file privately to the backup host first.
From `~/app-backup`, run this command. Adjust the source path if you
transferred the file to a different location.

```sh
install -m 600 "$HOME/backup-rclone.conf" credentials/rclone.conf
```

Keep `credentials/` writable so rclone can refresh its tokens.

<details>
<summary>Reuse an authorized rclone config</summary>

Run `rclone config file` on the computer with the existing remote to find
its config. Copy it privately to the backup host. From `~/app-backup`, replace
the source path below with that file's location:

```sh
install -m 600 /path/to/existing/rclone.conf credentials/rclone.conf
```

If `credentials/rclone.conf` already contains the remote you need, skip the
copy. The example's `repository_root` uses the remote name `backup-drive`.
If your remote uses a different name, update `repository_root` in
`services.json`. Continue to Step 5.

</details>

<details>
<summary>Write rclone.conf from Google Drive credentials you already have</summary>

If you have an authorized OAuth token but no rclone config, create the file
directly. Run these commands from the backup directory:

```sh
touch credentials/rclone.conf
chmod 600 credentials/rclone.conf
nano credentials/rclone.conf
```

Add a section like this. Replace the placeholders with the OAuth client and
token values that Google issued. Use the same client and scope that authorized
the token.

```ini
[backup-drive]
type = drive
client_id = YOUR_OAUTH_CLIENT_ID
client_secret = YOUR_OAUTH_CLIENT_SECRET
scope = drive.file
token = {"access_token":"YOUR_ACCESS_TOKEN","token_type":"Bearer","refresh_token":"YOUR_REFRESH_TOKEN","expiry":"ACTUAL_RFC3339_EXPIRY"}
```

The refresh token lets scheduled backups continue after the access token
expires. A client ID and secret alone identify the app. Google still needs to
authorize that app to access your Drive. If you already have a service account
with access to the target, you can instead put its credentials JSON in
`credentials/` and set `service_account_file` to its container path. See
[rclone's Google Drive configuration options](https://rclone.org/drive/).

With complete credentials, continue to Step 5. The image reads this file
directly. [rclone's noninteractive setup command](https://rclone.org/commands/rclone_config_create/)
also accepts options, but it still needs valid authorization. Use the file
to keep tokens out of command arguments and shell history.

</details>

<details>
<summary>Use a local repository and skip rclone</summary>

1. Set `"repository": "/repositories/files"` on the `files` job.
2. Remove `rclone_config` from that job. The example mounts the writable
   host directory `./repositories` at `/repositories`.
3. Skip the rclone instructions and continue to Step 5. Use
   `/repositories/files` in the restore commands.

</details>

## Step 5. Generate the config and start the backup service

From the directory containing `docker-compose.yml`, run these two commands:

```sh
python3 render-config.py --jobs config/jobs.json &&
docker compose up -d
```

The first command generates `mounts.yml` and `config/jobs.json`. Compose
needs the mount file before it can start the scheduler. On the first scheduled
run, the example's
`initialize: true` creates the repository if it is missing. For an existing
repository, omit `initialize` and use its original password.

<details>
<summary>Check the files or troubleshoot startup</summary>

After rendering, run these checks separately if you need to troubleshoot:

```sh
docker compose config --quiet
docker compose run --rm backup check-config
docker compose logs --tail 50 backup
```

If you use rclone, check that the expected remote appears:

```sh
docker compose run --rm --entrypoint rclone backup listremotes
```

</details>

## Step 6. Confirm the first backup

```sh
docker compose logs --tail 50 backup
```

Look for `files: verified backup` followed by a snapshot ID. On a fresh setup,
the scheduler waits until today's scheduled time if it is still ahead.
If that time has passed, the scheduler runs the backup when it starts.
Once you see a verified snapshot, [try a restore](#restore-a-backup) to check
that you can recover your files.

<details>
<summary>Run a backup now or initialize a repository manually</summary>

If the scheduler is idle and you want to try a backup before its scheduled
time, run:

```sh
docker compose run --rm backup run files
```

A manual run does not record the scheduled run as complete. The regular
backup still runs when it becomes due.

For a new repository without `initialize: true`, run
`docker compose run --rm backup init files` once before the first backup.

</details>

## Restore a backup

These are standard Restic backups. You can restore from any machine that
has Restic, access to the repository, and its password. The backup image,
Compose files, and scheduler are optional. [Restic restore guide](https://restic.readthedocs.io/en/stable/050_restore.html)

### Restore with Restic directly

Replace the example URL in both commands with your repository's path or URL.
For an `rclone:` repository, install rclone on the restore machine and
configure an authorized remote. Use its name in the repository URL. For a
local repository, use its filesystem path.

```sh
restic --repo 'rclone:backup-drive:Backups/backup-host/files' snapshots
```

Restic prompts for the repository password. Choose a snapshot ID from the
list, then restore it to a new directory. Replace `SNAPSHOT_ID` with that ID.

```sh
restic --repo 'rclone:backup-drive:Backups/backup-host/files' \
  restore SNAPSHOT_ID --target ./restored-backup --verify
```

Inspect the restored files before copying them back into place.

<details>
<summary>Run Restic through the backup image instead</summary>

From your existing backup directory beside `docker-compose.yml`, run:

```sh
docker compose run --rm --entrypoint restic backup \
  --repo 'rclone:backup-drive:Backups/backup-host/files' \
  snapshots --host backup-host --tag backup-files-verified
```

Replace the repository, hostname, and tag with your own values. The
snapshot tag is `backup-<job-name>-verified`. Pick a snapshot ID and restore:

```sh
docker compose run --rm --entrypoint restic backup \
  --repo 'rclone:backup-drive:Backups/backup-host/files' \
  restore SNAPSHOT_ID --target /restore/first-check --verify
```

Compose supplies the example job's password from `.env`. Find the restored
files in `restore/first-check` on the host.

</details>

## Update backup jobs

Edit `services.json` and regenerate both outputs. Recreate the container so
it mounts the new `config/jobs.json`.

```sh
python3 render-config.py --jobs config/jobs.json &&
docker compose up -d --force-recreate backup
```

After the next run, look for `JOB: verified backup ID` in the logs. Jobs run
one at a time. The scheduler catches up after downtime.
