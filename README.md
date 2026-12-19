# Restic and rclone backup image

Back up a folder to Google Drive, restore a file to check it, then schedule the
backup. The example uses the public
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

**1a.** In a Linux terminal, check that Git, [Docker Compose](https://docs.docker.com/compose/install/),
and Python 3.9 or later are available.

```sh
git --version
docker compose version
python3 --version
```

**1b.** Download the [example files](examples/) and copy them to a new
directory. Run the rest of the commands from `~/app-backup`.

```sh
git clone https://github.com/matthew-ngzc/restic-rclone-backup.git &&
mkdir -m 700 "$HOME/app-backup" &&
cp -R restic-rclone-backup/examples/. "$HOME/app-backup/" &&
cd "$HOME/app-backup" &&
umask 077 &&
mkdir -p config credentials state restore repositories source-files
```

If `~/app-backup` already exists, choose a new directory. Keep the `state`
directory between container recreations.

<details>
<summary>Docker permissions and which files to edit</summary>

The container defaults to UID and GID 1000. Run `id -u` and `id -g` to see
your own IDs. If they differ, create the `.env` file beside `compose.yaml`
as the user who owns the backup files:

```sh
printf 'BACKUP_UID=%s\nBACKUP_GID=%s\n' "$(id -u)" "$(id -g)" > .env
```

The container needs read access to the source and write access to
`credentials/`, `state/`, `restore/`, and any local repository.

| File | Use |
| --- | --- |
| [`services.json`](examples/services.json) | Edit schedules, destinations, and the paths each job can access here. |
| [`compose.yaml`](examples/compose.yaml) | Starts the image and loads `mounts.yml`. |
| [`render-config.py`](examples/render-config.py) | Generates `mounts.yml` and `config/jobs.json`. |
| `config/jobs.json` | The generated job file the image reads. You can supply this file and your own mounts if you manage Compose separately. |

</details>

## Step 2. Save the Restic password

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
<summary>What mode 600 means</summary>

The owner can read and write the file. Other users have no access through
the file's permission bits. Keep the password file and rclone credentials
out of Git.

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

## Step 4. Generate and check the config

**4a.** Generate both files from your service definitions.

```sh
python3 render-config.py --jobs config/jobs.json
ls mounts.yml config/jobs.json
```

**4b.** Check that Compose can read the mounts and that the image accepts the
job.

```sh
docker compose config --quiet
docker compose run --rm backup check-config
```

Look for `Configuration is valid for 1 backup jobs`. Repeat this step every
time you edit `services.json`. Make edits in `services.json` so the next
render keeps them.

## Step 5. Connect Google Drive

**5a.** Open rclone's setup menu inside the container.

```sh
docker compose run --rm --entrypoint rclone backup config
```

**5b.** Enter `n` for **New remote**. Name it `backup-drive`. At the
`Storage` prompt, enter `drive` for Google Drive. Follow the prompts until
rclone asks whether to use a browser on this machine.

**5c.** Answer **No**. On a computer with rclone and a browser, run the
`rclone authorize` command printed by the setup. Sign in to Google Drive
and paste the resulting token back into the setup prompt. Confirm the new
remote, then enter `q` to quit. See [rclone's remote setup guide](https://rclone.org/remote_setup/).

**5d.** Check that the saved remote appears.

```sh
docker compose run --rm --entrypoint rclone backup listremotes
```

Look for `backup-drive:`.

<details>
<summary>Configure Drive directly on the host or use a local repository</summary>

**Host with a browser.** If rclone is already installed on your backup host,
run `rclone --config credentials/rclone.conf config` there. You can answer
**Yes** to the browser prompt. Use the same remote name, `backup-drive`.
See [Google Drive options](https://rclone.org/drive/) for the rclone prompts.

**Local repository.** To try the guide without Drive:

1. Set `"repository": "/repositories/files"` on the `files` job.
2. Remove `rclone_config` from that job. The example's writable
   `./repositories` mount holds the local repository.
3. Repeat Step 4, skip the rclone commands in Step 5, and use
   `/repositories/files` in the restore commands.

</details>

## Step 6. Run the first backup

```sh
docker compose run --rm backup run files
```

Wait for `files: verified backup` followed by a snapshot ID. The runner
reads back the saved manifest before marking a snapshot verified.

<details>
<summary>Initialize a new repository manually</summary>

If you left out `initialize` but still want a new repository, run
`docker compose run --rm backup init files` once, then rerun Step 6.
Use this only for a new destination.

</details>

## Step 7. Restore and check the sample file

**7a.** List the job's verified snapshots. If you changed the repository or
hostname in Step 3, use the new values here.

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

## Step 8. Start the scheduler

```sh
docker compose up -d
docker compose ps
docker compose logs --tail 50 backup
```

The backup container should be running. Jobs run one at a time. The scheduler
can catch up after downtime. When you edit a job, repeat Step 4 and apply it:

```sh
docker compose up -d --force-recreate backup
```

Look for `JOB: verified backup ID` in the logs after the job runs.

<details>
<summary>Why a second backup may start right away</summary>

The manual run in Step 6 checks that the backup works. If today's scheduled
time has passed when the scheduler starts, the scheduler runs that backup
once to catch up.

</details>

## Add an export, retention, or alerts

<details>
<summary>Add an application export as another job</summary>

1. Copy the named entry from [`application-export.job.json`](examples/application-export.job.json)
   into the `jobs` object in `services.json`.
2. Place your app's export script at `./export-app`. It must generate an
   application-consistent export and write at least one file under the
   directory named by `BACKUP_EXPORT_DIR`. Run `chmod +x export-app` to make
   it executable.
3. Remove `healthchecks_url_file` if you are leaving alerts off. The example
   writes to a local repository, so it omits `rclone_config`.
4. Repeat Step 4. For a new repository, run
   `docker compose run --rm backup init application-export` once. Run
   `docker compose run --rm backup run application-export` to check the
   backup before recreating the scheduler as shown in Step 8.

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
object keeps everything and overrides a shared retention default. Repeat
Step 4 and recreate the scheduler after changing the policy.

</details>

<details>
<summary>Get backup alerts from Healthchecks.io</summary>

1. [Create a Healthchecks.io check](https://healthchecks.io/docs/configuring_checks/)
   for the job. Match its schedule and timezone. Allow grace time for both
   the backup and any jobs ahead of it.
2. Choose a notification channel. Copy the base HTTPS ping URL from the
   check. Create the private file below, then paste the URL on one line.

   ```sh
   touch credentials/application-healthchecks-url
   chmod 600 credentials/application-healthchecks-url
   nano credentials/application-healthchecks-url
   ```

3. Set `"healthchecks_url_file": "/credentials/application-healthchecks-url"`
   on that job. Repeat Step 4 and recreate the scheduler.
4. Run the job once and confirm the check shows a successful ping after the
   backup finishes.

Use one check and URL file per monitored job. The runner sends start, success,
and failure signals. Omit `healthchecks_url_file` on jobs without alerts.

</details>
