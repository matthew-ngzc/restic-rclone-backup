# Restic and rclone backup image

Schedule a folder backup to Google Drive and restore a file to check it. The example uses the public
`ghcr.io/matthew-ngzc/restic-rclone-backup:0.1.1` image on Linux `amd64` or
`arm64`.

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
want to download the example. Check for Git, Docker Compose 2.24 or later,
and Python 3.9 or later.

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
  if `docker compose version` fails. Upgrade the plugin if it is below 2.24
  or you have only the legacy `docker-compose` command.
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
mkdir -p config credentials state restore repositories source-files
```

If `~/app-backup` already exists, choose a new directory. For Steps 2 through 8,
run commands from **`~/app-backup`, beside `docker-compose.yml`**, unless the step
names another computer. If you open a new terminal, run
`cd "$HOME/app-backup"` first. Keep the `state` directory between container
recreations.

<details>
<summary>Docker permissions and which files to edit</summary>

The container defaults to UID and GID 1000. Run `id -u` and `id -g` to see
your own IDs. If they differ, create the `.env` file beside `docker-compose.yml`
as the user who owns the backup files:

```sh
printf 'BACKUP_UID=%s\nBACKUP_GID=%s\n' "$(id -u)" "$(id -g)" > .env
```

The container needs read access to the source and write access to
`credentials/`, `state/`, `restore/`, and any local repository.

| File | Use |
| --- | --- |
| [`services.json`](examples/services.json) | Edit schedules, destinations, and the paths each job can access here. |
| [`docker-compose.yml`](examples/docker-compose.yml) | Starts the image and loads `mounts.yml`. |
| [`render-config.py`](examples/render-config.py) | Generates `mounts.yml` and `config/jobs.json`. |
| `config/jobs.json` | The generated job file the image reads. You can supply this file and your own mounts if you manage Compose separately. |

</details>

## Step 2. Save the Restic password

Follow these steps for file credentials, including with the pinned 0.1.1
image. To use one `.env` for the password and optional alerts, see the
section below.

**2a.** Create an empty password file and restrict access to its owner.

```sh
touch credentials/restic-password
chmod 600 credentials/restic-password
```

**2b.** Open the file in Nano or your usual editor. Paste the Restic password
on one line.

```sh
nano credentials/restic-password
```

In Nano, press **Ctrl+O**, **Enter**, then **Ctrl+X** to save and exit.
Use your password manager to create and save a password for a new repository.
For an existing repository, use its original Restic password.

**2c.** Check the permissions without displaying the password.

```sh
ls -l credentials/restic-password
```

The line should start with `-rw-------`. Keep the password available
separately from the backup so you can restore on a replacement host.

<details>
<summary>Why the password is in a separate file</summary>

Image 0.1.1 reads the password from `password_file`. Set that field to the
container path, such as `/credentials/restic-password`. The image has no
inline password field. A secret manager can also supply the file. Keep the
password out of `services.json` and the
generated files so you can share the configuration without sharing the
password. A private repository does not keep a password out of copies or Git
history. Mode 600 gives read and write access to the file's owner, so the
container UID must match that owner or otherwise have access.

</details>

<details>
<summary>Use one .env for the password and optional alerts</summary>

The example pins 0.1.1 for file credentials. Use an image that supports
`password_env` and `healthchecks_url_env` for this option. To try the source
version, build it from the cloned source repository:

```sh
docker build -t restic-rclone-backup:local .
```

Back in the backup directory beside `docker-compose.yml`, prepare `.env`:

```sh
if [ ! -f .env ]; then cp .env.example .env; fi
chmod 600 .env
nano .env
```

Set `BACKUP_IMAGE=restic-rclone-backup:local` if you built the image
above. Set `RESTIC_PASSWORD` to your password and add `HEALTHCHECKS_FILES_URL`
only if you have a check. Use single quotes for literal values with Compose.
For example, the [environment template](examples/.env.example) lists all
variables. A blank password uses the configured password file. A blank
Healthchecks URL leaves alerts off unless a URL file is configured.

The job config contains the variable names. The container environment holds
their values. Keep `.env` private and out of Git. Docker can show environment
values in inspection or resolved config output, so use file credentials if
you need the secrets outside of that output. [Docker Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/)

</details>

## Step 3. Set up the file job in services.json

**3a.** Put a sample file in the example source directory.

```sh
printf 'My first backup\n' > source-files/sample.txt
```

**3b.** Open the [example `services.json`](examples/services.json). Set
`timezone` to your timezone and `schedule` to a local time in `HH:MM`
format. For the first run, you can keep the other example values.

```sh
nano services.json
```

The example job is named `files`. Its source mount and schedule look like this:

```json
{
  "schedule": "03:00",
  "mounts": {
    "/sources/files": "./source-files"
  }
}
```

The **left side** is the path inside the container. The **right side** is the
folder on your host. The renderer mounts it read-only and uses the container
path as the backup source. Change the right side when you are ready to back
up a real folder.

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
| Common job settings | Under `defaults` | One `password_file` path shared by multiple jobs |
| Destination prefix | Top-level `repository_root` | `rclone:backup-drive:Backups/backup-host` |
| Destination override | On one job, as `repository` | `/repositories/files` for a local repository |
| Read-only sources | Under a job's `mounts` | `"/sources/files": "./source-files"` |

The renderer appends the job name to `repository_root` unless the job sets
`repository` itself. With the example values, the full destination is
`rclone:backup-drive:Backups/backup-host/files`.

The example includes `"initialize": true` so the first backup can create a
new repository. If you target an existing repository, remove `initialize`
and use that repository's password. Keep a separate destination per job.

</details>

## Step 4. Provide storage credentials

**Already have an authorized rclone config?** Copy it to
`credentials/rclone.conf` and continue to Step 5. Run `rclone config file`
on the computer where the remote is configured to find the file. Transfer it
privately to the backup host. On the backup host, replace the source path below
with the location of that copy.

```sh
install -m 600 /path/to/existing/rclone.conf credentials/rclone.conf
```

Keep an existing `credentials/rclone.conf` if it already has the remote you
need. The remote name must match the second part of `repository_root`.
For the example, `rclone:backup-drive:Backups/backup-host` uses `backup-drive`.
Change that name in `services.json` if your existing remote has a different
name. A usable config with an authorized remote skips the setup menu.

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
<summary>Create a Google Drive remote for the first time</summary>

1. [Create a Google OAuth client for rclone](https://rclone.org/drive/#making-your-own-client-id).
   On a computer with a browser, [install rclone](https://rclone.org/install/)
   if needed. Run these commands there:

   ```sh
   umask 077
   rclone --config "$HOME/backup-rclone.conf" config
   ```

2. Enter `n` for **New remote**. Use the name `backup-drive` and enter
   `drive` for Google Drive when asked for the storage type. Enter your
   OAuth client ID and secret, then complete authorization in the browser.
   Confirm the new remote and enter `q` to quit.
   [Google Drive configuration guide](https://rclone.org/drive/)
3. Transfer `backup-rclone.conf` privately to the backup host and install
   it as `credentials/rclone.conf` using the command above.

Google authorization is needed the first time you create that remote or if
Google revokes its access. Keep the credentials directory writable so rclone
can refresh its tokens.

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

## Step 7. Restore and check the sample file

**7a.** List the job's verified snapshots. If you changed the repository or
hostname in Step 3, use the new values here.

If you set `RESTIC_PASSWORD` in `.env` at Step 2, remove the
`--password-file` line from both commands. Restic reads that variable directly.

```sh
docker compose run --rm --entrypoint restic backup \
  --repo 'rclone:backup-drive:Backups/backup-host/files' \
  --password-file /credentials/restic-password \
  snapshots --host backup-host --tag backup-files-verified
```

**7b.** Copy an ID from the snapshot list. Replace `SNAPSHOT_ID` in the
command below with that ID.

```sh
docker compose run --rm --entrypoint restic backup \
  --repo 'rclone:backup-drive:Backups/backup-host/files' \
  --password-file /credentials/restic-password \
  restore SNAPSHOT_ID --target /restore/first-check --verify
```

**7c.** Check that the restored sample matches the original.

```sh
cmp source-files/sample.txt restore/first-check/sources/files/sample.txt \
  && printf 'Restored file matches\n'
```

If you used a different source, inspect its files under `restore/first-check`
instead. On a replacement host, recover the original Restic password and
reauthorize the remote if needed before restoring.

## Step 8. Apply changes when you edit a job

Edit `services.json` and regenerate both outputs. Recreate the container so
it mounts the new `config/jobs.json`.

```sh
python3 render-config.py --jobs config/jobs.json &&
docker compose up -d --force-recreate backup
```

After the next run, look for `JOB: verified backup ID` in the logs. Jobs run
one at a time. The scheduler catches up after downtime.

## Add an export, retention, or alerts

<details>
<summary>Add an application export as another job</summary>

1. Copy the named entry from [`application-export.job.json`](examples/application-export.job.json)
   into the `jobs` object in `services.json`.
2. Place your app's export script at `./export-app`. It must generate an
   application-consistent export and write at least one file under the
   directory named by `BACKUP_EXPORT_DIR`. Run `chmod +x export-app` to make
   it executable.
3. Leave `HEALTHCHECKS_APPLICATION_EXPORT_URL` blank if you are leaving
   alerts off. The example writes to a local repository, so it omits
   `rclone_config`.
4. Run the renderer command in Step 8. For a new repository, run
   `docker compose run --rm backup init application-export` once. Apply the
   Compose command in Step 8 and check the logs after the backup runs.

An export-only job can omit `paths`. If you also want raw files in the same
snapshot, list their mounted container paths under `paths`. An exporter that
fetches data from an API may need no source mounts.

</details>

<details>
<summary>Keep all snapshots or set a retention policy</summary>

The `files` example omits `retention` and keeps every verified snapshot.
The export example keeps daily and weekly snapshots:

```json
"retention": { "daily": 7, "weekly": 4 }
```

Omit tiers you do not use. Their counts default to zero. The supported tiers
are `daily`, `weekly`, `fortnightly`, `monthly`, and `yearly`. An empty
object keeps everything and overrides a shared retention default. Apply
the change using Step 8.

</details>

<details>
<summary>Get backup alerts from Healthchecks.io</summary>

1. [Create a Healthchecks.io check](https://healthchecks.io/docs/configuring_checks/)
   for the job. Match its schedule and timezone. Allow grace time for both
   the backup and any jobs ahead of it.
2. Choose a notification channel. Copy the base HTTPS ping URL from the
   check, without appending `/start` or `/fail`.
3. For environment credentials, put the URL in `HEALTHCHECKS_FILES_URL` in
   `.env` for the `files` job. The example already sets
   `healthchecks_url_env` to that variable name. Recreate the backup container
   to read the updated environment:

   ```sh
   docker compose up -d --force-recreate backup
   ```

   For file credentials, create a private file and paste the URL on one line:

   ```sh
   touch credentials/application-healthchecks-url
   chmod 600 credentials/application-healthchecks-url
   nano credentials/application-healthchecks-url
   ```

   Set `"healthchecks_url_file": "/credentials/application-healthchecks-url"`
   on that job. Apply the change using Step 8.
4. After the backup finishes, confirm that the check shows a successful ping.

The base HTTPS ping URL is the only credential the runner needs. It already
contains the check's identifier or ping key. No management API key is needed.
Treat the URL as a secret because anyone with it can report success or failure.
Use one check per monitored job. To leave alerts off, use a blank or unset
URL variable and omit `healthchecks_url_file`.
[Healthchecks.io ping API](https://healthchecks.io/docs/http_api/)

</details>
