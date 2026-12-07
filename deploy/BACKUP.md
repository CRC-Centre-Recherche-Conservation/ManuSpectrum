# Backups and restore

How the stack is backed up, how a backup is proven, and how to come back from a
lost file, a lost database or a lost host. Commands run as the service account
from the repository root, as `make -C deploy <target>`. The scripts are in
`scripts/`, the timers in `systemd/`; this page is the runbook the alerts point
to.

## What is kept where

| Copy | Where | What | Kept |
| --- | --- | --- | --- |
| A | `BACKUP_DUMP_DIR`, local disk of the service account (under `/home`) | `latest/` and `previous/`, each with `db.dump`, `globals.sql`, `manifest.json`, `env` | The last two nightly dumps |
| B | `RESTIC_REPOSITORY_DIR`, a restic repository on the network filesystem, encrypted | Copy A `latest/`, the whole `MEDIA_HOST_DIR`, `SECRETS_DIR` | 7 daily, 4 weekly, 6 monthly snapshots |
| C | The hosting provider's TSM backup, once it is activated for the VM | The daily incremental backup of the VM's default TSM domain (`/home` included) holds copy A in clear; `SECRETS_DIR` is kept under `/srv` on purpose, and `/data` is covered only if the provider adds it | The provider's policy |
| D | Snapshots of the VM disks, by the hosting provider | The virtual disks | The provider's policy (frequent for a week, then weekly for a month) |

Copy B is the one this repository controls, and the only one restored by the
commands below. Copy C is not an independent site: TSM runs in the same computing
centre as the VM, its storage and its snapshots, so a loss of that centre takes
every copy. A second restic repository on another site is a later decision; until
then the honest summary is that copies A to D protect against a mistake, a
corrupted database, a lost VM and a lost disk, not against the loss of the site.
On a host with the provider's job, a guard checks copy B just before each nightly
copy C ([The repository guard](#the-repository-guard)).

### What the backups hold

- **The whole PostgreSQL database**, one `pg_dump -Fc`: the thesauri and
  controlled lists, the graphs and every designer edit, resources and tiles,
  annotations, IIIF manifests, resource relations, accounts and permissions,
  the summary and map-layer configurations, the login records (the `axes_*`
  tables of django-axes: successes, failures and locks, kept six months in the
  live database by the daily `manuspectrum.prune_login_records` task).
- **The media directory** (`MEDIA_HOST_DIR`): uploaded files served by
  Cantaloupe and the concept images. Excluded inside it: `previous-*` (the data
  a restore put aside), `.restore-*` (restore staging), `archestemp/`,
  `export_deliverables/` (rebuilt on demand) and `measurement-staging/` (bytes of
  a measurement-files run in progress, purged after `MEASUREMENT_STAGING_DAYS`).
- **The secrets** (`SECRETS_DIR`, without `*.new`, `aside` and `restic_password`)
  and a copy of `.env` (it holds no secret by rule). `restic_password` is left
  out on purpose: the vault is its source of truth, and a copy beside the data
  it protects would add nothing a lost VM could use.
- **`manifest.json`**: the row count of every table of the `public` schema taken
  in the dump's own snapshot, the latest migration of every app, the Arches and
  `pg_dump` versions, a summary of the uploads, and the checksum and size of each
  file. The restore test compares against it.

The excludes are the `RESTIC_EXCLUDES` list in `scripts/lib-backup.sh`.

### What is never backed up

| Not backed up | Why, and how it comes back |
| --- | --- |
| Elasticsearch | Derived from the database: `es reindex_database` (a restore runs it) |
| Redis | Broker and cache, rebuilt |
| Cantaloupe cache | Derived from the uploads (a restore clears it) |
| `static` | Republished from the image at each `web` start |
| TLS certificates | `make cert-init` issues them again, and a new host has a new address |
| nginx logs | About one month on the host; not in restic (the hosting provider's TSM backup copies them daily and keeps them one year, « Logs ») |

### Database and files are not taken atomically

The dump comes first and the files second. A file uploaded in between is an
orphan after a restore (harmless); a file deleted in between comes back. At 02:00
the window is seconds.

## Setup on a host

1. In `compose/.env` set `BACKUP_DUMP_DIR` (local disk, under the service
   account's home), `RESTIC_REPOSITORY_DIR` (the network filesystem) and
   `METRICS_TEXTFILE_DIR` (local disk). Create the three directories as the
   service account: the first two `0700`, the metrics directory `0755`.
   `make -C deploy backup-init` then creates `BACKUP_DUMP_DIR/latest` and
   `BACKUP_DUMP_DIR/tmp` (`0700`), which the `restic` service binds.
2. `make -C deploy secrets` creates `restic_password`. **Put it in the vault item
   now** (`SECRETS.md`, section 3), before the first backup: without it no backup
   can ever be read.
3. `make -C deploy backup-init` creates the repository, or checks that an
   existing one opens with this password. Run it again at any time.
4. Install the timers. The configuration management does it in production; by
   hand, substitute the placeholders and enable them:

   ```bash
   for unit in backup restore-test; do
     for kind in service timer; do
       sed -e "s|@APP_USER@|$(id -un)|" -e "s|@DEPLOY_DIR@|$PWD/deploy|" -e "s|@APP_DIR@|$PWD|" \
         deploy/systemd/manuspectrum-$unit.$kind.in |
         sudo tee /etc/systemd/system/manuspectrum-$unit.$kind >/dev/null
     done
   done
   sudo systemctl daemon-reload
   sudo systemctl enable --now manuspectrum-backup.timer manuspectrum-restore-test.timer
   ```

## Daily operation

| Unit | When | Runs | Limit |
| --- | --- | --- | --- |
| `manuspectrum-backup.timer` | Every day at 02:00 | `make -C deploy backup TAG=nightly` | `TimeoutStartSec=2h30min`: it ends before the unattended reboot at 04:50 |
| `manuspectrum-restore-test.timer` | Every Sunday at 05:30 | `make -C deploy restore-test` | `TimeoutStartSec=2h` |

Both timers are `Persistent=true`: a night missed because the host was off runs at
the next boot.

- `make -C deploy backup TAG=nightly|manual|pre-update` logs nine numbered steps.
  Only `nightly` then applies the retention (7 daily, 4 weekly, 6 monthly,
  `forget --prune`) and runs `restic check`; `manual` and `pre-update` stay short.
  It exits 0 only when the dump is verified and the restic snapshot is saved: the
  update procedure runs `make -C deploy backup TAG=pre-update` and stops on any
  other status.

  **Exit statuses.** The script exits 0 on success, 1 on a failed step (a
  configuration found wrong once Compose is read, such as a missing
  `BACKUP_DUMP_DIR`, is a failed step), 2 on a wrong invocation or on a
  `METRICS_TEXTFILE_DIR` found wrong before any command ran, and 143, 130 or 129
  when it is stopped by `SIGTERM`, `SIGINT` or `SIGHUP`: a stopped run records
  `failed 1` like any other failure. Through `make` the status you get is
  make's own, always 2 for a failed recipe: the script's message (`backup: FAIL:
  ...`) is the last line before make's `*** [...] Error N` line, where `N` is the
  script's status. systemd records make's status too (`ExecMainStatus=2`); read
  the cause in `journalctl -u manuspectrum-backup.service`. The same holds for
  the restore test and the restore.
- **The `pre-update` backup** is taken by the update command
  (`ADMIN.md`, « Updating the application ») before it touches the running
  version, from the version that is still running. It is blocking: if the backup
  fails, nothing is changed and the update is refused (reason `backup`). It
  follows the normal retention and gets no protection of its own: it is kept for
  at least 7 days, but `forget` keeps the newest snapshot of each day, so a
  nightly snapshot taken later the same day replaces it. Find it with

  ```bash
  make -C deploy restic ARGS="snapshots --tag pre-update"
  ```

  A rollback does not use it (the data are left as the update left them).
  Restoring it is a human decision: read « Restore the stack » and « Personal
  data » first, because it replaces the database and the uploads and drops
  everything written since.
- **One lock** (`BACKUP_DUMP_DIR/.lock`) serialises backup, restore test and
  restore. A backup or a restore test waits up to an hour for it
  (`BACKUP_LOCK_WAIT`); a restore refuses at once.
- **The retention** is the constants `RETENTION_KEEP_DAILY=7`,
  `RETENTION_KEEP_WEEKLY=4` and `RETENTION_KEEP_MONTHLY=6` in
  `scripts/lib-backup.sh`: 7 daily, 4 weekly, 6 monthly. "Personal data" gives the
  reason for six months.
- Look at the repository with restic itself (interactive, one-off container):

  ```bash
  make -C deploy restic ARGS="snapshots"
  make -C deploy restic ARGS="stats"
  ```

  Snapshots carry the fixed host name `manuspectrum` (one group across a move to
  a new VM) and the tag given to `make backup`.
- **Waiting for PostgreSQL.** A backup or a restore test started at boot by the
  `Persistent` timer waits up to `POSTGRES_WAIT` seconds (default 600) for the
  `postgres` service to be running and healthy before it refuses.
- **The restic temporary directory.** restic writes the packs it is building to
  `TMPDIR`; the `restic` service points it at `BACKUP_DUMP_DIR/tmp` (a bind
  mount, `0700`, created by `make backup-init`) because they reach the size of
  the data in flight and its own `/tmp` is a 16 MiB tmpfs. It is emptied by
  restic when a run ends; room for a few hundred megabytes is needed on the
  disk of `BACKUP_DUMP_DIR`.
- **Metrics**, in `METRICS_TEXTFILE_DIR`, written atomically for the node_exporter
  textfile collector:

  | File | Written | Gauges |
  | --- | --- | --- |
  | `manuspectrum_backup.prom` | Every run | `manuspectrum_backup_last_attempt_timestamp_seconds`, `manuspectrum_backup_failed` (0 or 1) |
  | `manuspectrum_backup_success.prom` | Success only | `manuspectrum_backup_last_success_timestamp_seconds`, `manuspectrum_backup_duration_seconds`, `manuspectrum_backup_dump_bytes` |
  | `manuspectrum_restore_test.prom` | Every run | `manuspectrum_restore_test_last_attempt_timestamp_seconds`, `manuspectrum_restore_test_failed` |
  | `manuspectrum_restore_test_success.prom` | Success only | `manuspectrum_restore_test_last_success_timestamp_seconds`, `manuspectrum_restore_test_duration_seconds` |

  The monitoring alerts are `BackupFailed` (`failed == 1`), `BackupMissing` (no
  success for 26 hours, also when the timer never ran), `RestoreTestFailed` and
  `RestoreTestMissing` (no success for 8 days). Each points here.

  The monitoring state itself (Prometheus data, Alertmanager silences, Grafana's database) is
  not backed up: it is rebuilt from the configuration in Git (`OBSERVABILITY.md`).

## The restore test

```bash
make -C deploy restore-test                      # the latest snapshot
make -C deploy restore-test RESTIC_SNAPSHOT=<id>
```

It restores `/backup/db` of the snapshot into a staging directory, checks the
checksums of `manifest.json`, restores the dump into the scratch database
`<PGDBNAME>_restoretest` (created from `template_postgis`, dropped on exit
whatever happens, refused when the name equals the live database), requires the
row count of **every table** to equal the manifest, then runs
`restic check --read-data-subset=10%` (a random tenth of the repository's data is
read and verified). The live database, the uploads and the services are never
touched.

A failure is a line `FAIL:` in the log (`journalctl -u manuspectrum-restore-test`
under the timer) naming the step: a checksum or size mismatch (the snapshot or
copy A is damaged: run `make -C deploy backup` for a new one and look at the
repository, "When things go wrong"), a table whose count differs (the dump and its manifest
disagree: do not trust that snapshot), or `restic check` errors ("When things go wrong").
Until the test passes on a recent snapshot, treat the backups as unproven.

## Restore one file

A deleted upload, a secret, the `.env` copy: pull it into a separate directory,
look, and copy what you need. The running stack is not touched.

```bash
make -C deploy restore-files RESTIC_SNAPSHOT=<id|latest> \
  INCLUDE=/backup/media/uploadedfiles/<path> TARGET=/path/to/empty-dir
```

`INCLUDE` is a path inside the snapshot under `/backup/` (`/backup/db`,
`/backup/media/...`, `/backup/secrets/<name>`), without `..`. `TARGET` must be
absolute, not exist or be empty, and neither inside nor equal to the live uploads,
`SECRETS_DIR`, `RESTIC_REPOSITORY_DIR` or `BACKUP_DUMP_DIR` (the whole directory).
The file lands under `TARGET/backup/...`, verified.
Copy an upload back as the service account with mode `0640`, in its original
directory; for a secret, use `make -C deploy secret-set NAME=<name>`.

For the last hours, the hosting provider's `.snapshot/` directories of the
network filesystem are quicker (look for the directory by name; never `du` the
mount root).

## Restore the stack

Replaces the database and the uploads. It needs both confirmations:

```bash
make -C deploy restore RESTIC_SNAPSHOT=<id|latest> CONFIRM=yes ERASURES_CHECKED=yes
```

`ERASURES_CHECKED=yes` says you have the list of erasure requests received since
the date of the snapshot and will replay them before the site reopens: read
"Personal data" below. Without it the command refuses.

What it does: resolves `latest` once to a snapshot id (logged, and used for every
restic call of the run), restores the dump and the uploads into staging, checks the
checksums, the migrations and the Arches version against the manifest and the free
space (nothing is changed before this passes), stops the application, dumps the
current database aside, recreates the database from `template_postgis` and
restores the dump, flushes Redis, moves the previous uploads aside and the new
ones in, clears Cantaloupe, runs `migrate`, sets the `admin` password from its
secret, refreshes the map geometries, reindexes Elasticsearch, compares the
counts with the manifest (warnings only; the strict check is the restore test),
starts the stack and smoke-tests it. The stack is down for minutes, plus the
reindex; the rehearsal figures are in `ACCEPTANCE.md`.

- **Never restored automatically:** `SECRETS_DIR` and `.env`. On the same host they
  are current; on a new host an automatic overwrite would lock the stack out of its
  own PostgreSQL. Bring them back by hand ("Moving to a new host"). The media directories other
  than `uploadedfiles/` are listed, not restored: `restore-files` pulls them.
- **Undo.** The run keeps what it replaced in
  `<MEDIA_HOST_DIR>/previous-<stamp>-<id>` (the previous uploads and
  `before-restore.dump`) and its last log line prints the command that undoes it:

  ```bash
  make -C deploy restore ASIDE=<MEDIA_HOST_DIR>/previous-<stamp>-<id> CONFIRM=yes ERASURES_CHECKED=yes
  ```

  The two newest aside directories are kept.
- After the restore, replay the erasure requests ("Personal data"), then reopen.

## Moving to a new host

1. Install the host as for a first installation (`make volumes`, directories of
   "Setup on a host", `.env`), with `RESTIC_REPOSITORY_DIR` pointing at the
   repository (copy it first when the network filesystem is not shared), but
   **before `make secrets`**: `make -C deploy secret-set NAME=restic_password`,
   typing the value from the vault item. `make secrets` never overwrites a file,
   so the order matters.
2. `make -C deploy backup-init`: it checks that the repository opens and creates
   `BACKUP_DUMP_DIR/latest` and `BACKUP_DUMP_DIR/tmp`, which every `restic`
   service run (`restore-files` included) binds and which only this command
   creates. It needs nothing but the repository path and `restic_password`. On a
   host with the provider's job, delete
   `/var/lib/manuspectrum/repo-guard/config.sha256` if the repository is a restored or
   new one (it holds another `config` than the recorded reference).
3. `make -C deploy secrets` creates the other files; set the ones you want to keep
   from the vault (`SECRETS.md`, section 5). To read an old value that is not in
   the vault, pull it from the backup:

   ```bash
   make -C deploy restore-files INCLUDE=/backup/secrets/django_secret_key TARGET=/path/to/empty-dir
   ```

   and the old `.env` the same way with `INCLUDE=/backup/db/env`.
4. `make -C deploy restore RESTIC_SNAPSHOT=latest CONFIRM=yes ERASURES_CHECKED=yes`.
   No `make init`: the restore recreates the database from `template_postgis`,
   which the postgres image creates in a new cluster.
5. When the public address changed, run `rewrite_dev_origin` and
   `es reindex_database` (README, rule on snapshots from another host).
6. Replay the erasure requests ("Personal data"), run `make -C deploy backup-init`, then
   `make -C deploy backup` once, then reopen.
7. The first daily passes after the restore only send notices (its step 10 voids the pending
   ones): nobody is cleaned, anonymised or made public before a new notice from this site and its
   full delay (README, « Rules »). The dry runs (`prune_workflow_history`,
   `anonymise_inactive_accounts`, `release_expired_embargoes`) show who will be warned.

## When things go wrong

- **"another backup or restore is running"**: wait; the lock is released when
  the process ends. A stale restic lock in the repository (a container killed in
  the middle) is cleared with `make -C deploy restic ARGS="unlock"`, after
  checking that no `restic` container runs (`docker ps`). Calls already wait up
  to 30 minutes for a held lock.
- **The repository is full or the network filesystem is down**: the run fails and
  `BackupFailed` fires. Free space or restore the mount, run `make -C deploy
  backup`. Copy A on the local disk still holds the last two dumps meanwhile.
- **Wrong password** (`backup-init` says the repository does not open): the file
  in `SECRETS_DIR` is not the one the repository was created with. Take it from
  the vault item.
- **The restic password is lost**: the backups are unreadable, all of them, and
  nothing can recover them. This is why `restic_password` goes in the vault before
  the first backup. Recover the stack from copy A or the provider's copies,
  create a new repository and start again. Delete
  `/var/lib/manuspectrum/repo-guard/config.sha256` too (root), or the next
  morning's guard reports an alteration and the TSM copy does not run.
- **`restic check` fails**: read the errors with
  `make -C deploy restic ARGS="check --read-data"`. Take a copy of the whole
  repository directory before trying `repair index`, then
  `make -C deploy restic ARGS="repair index"`; a damaged pack is repaired by the
  next `backup` re-uploading what is missing.
- **`ResticRepoAltered`** (the TSM copy did not run today): a file of the
  repository no longer has the SHA-256 in its name, `config` changed or is gone,
  or a hash-named entry is not a regular file. See
  [The repository guard](#the-repository-guard) and
  [runbooks/backup.md](runbooks/backup.md#resticrepoaltered).
- **A suspected compromise**: freeze the backups before anything else, as the first
  step of [INCIDENT.md](INCIDENT.md#suspected-compromise).

## Logs

The server logs stay about one month on the host: the nginx access and error logs
(logrotate, 30 days), the container logs and the system journal (journald, 30 days,
one file per day, at most 2 GB), the rsyslog, ufw and fail2ban files of `/var/log`,
`wtmp` and `btmp` (weekly, 4 rotations); other packages' own log files keep their
own rotation. The logs are not in restic.

The hosting provider's TSM backup (`/etc/cron.daily/tsm`, 06:25) copies `/data`,
`/etc`, `/home`, `/root` and `/var/log` daily. The Ansible `host` role writes two
include lines in the provider's include file (`/var/spool/tsm/etc/inclexcl.def`):

```
include /var/log/.../* LOG_ROTATED_FILES_MG
include <nginx log directory>/.../* LOG_ROTATED_FILES_MG
```

They bind every file under `/var/log` and the nginx log directory
(`NGINX_LOG_HOST_DIR`) to the provider's class for rotated logs: one version per
file name, a file deleted from the host kept 365 days, and the VM cannot delete
backups. A log therefore exists at least one year and at most about thirteen
months, from the day it was written. The class keeps one version per name, so
rotated logs must carry dated names: the role refuses to run when
`/etc/logrotate.conf` has no `dateext`.

Where the provider's client is installed, the role also adds `/var/log` to the
`DOMAIN` of `/var/spool/tsm/etc/dsm.sys` (with its `VirtualMountpoint`), drops the
job's `-se` option (`dsm.opt` names the server) and runs the job in the `C.UTF-8`
locale: without a UTF-8 locale `dsmc` refuses every file name holding a non-ASCII
character (`ANS4042E`). The job's report is
`/var/spool/tsm/log/dsmc.incremental.local.log`.

**Order on a TSM host.** The shorter retention is applied only when the
include lines are in the include file and the provider's last report shows a
successful backup of `/var/log` and the data mount, written at least an hour
after those lines. The first Ansible run writes the include lines and leaves the
retention unchanged (it says so). Run Ansible again after the next 06:25 backup:
it then applies the retention. A run limited to the `app` role obeys the same
rule for the nginx rotation rule. Run the playbook outside 05:00–08:00, while
the provider's job and the daily check are not running. A host without the
provider's files gets the retention at once. A new host with the provider's
files gets its journald settings and its nginx rotation rule at that second run.

**Limits.**

- After a month the TSM copy is the only copy.
- The class keeps one version per file: a log overwritten in place on the host,
  by root or, for the nginx logs, by the service account, is copied as
  overwritten by the next backup.
- The daily check sees that the include lines are there, not that TSM applies
  them: `sudo dsmc query inclexcl` shows the statements in force, and a
  statement added below ours takes precedence over them.
- TSM is in the same computing centre as the VM.

**Reading an old log.** On the host, from a directory root can write, into a
directory outside the backup domain (a restored log under `/root` or `/home`
would be backed up again, with a new retention), deleted once read:

```bash
sudo mkdir -m 0700 /var/tmp/restored-logs
sudo dsmc query backup -inactive "/var/log/auth.log*"
sudo dsmc restore -inactive -pick "<file>" /var/tmp/restored-logs/
sudo rm -r /var/tmp/restored-logs
```

**Daily check.** `manuspectrum-tsm-check.timer` (07:30, root,
`scripts/tsm-check.sh`, installed root-owned under
`/usr/local/lib/manuspectrum/tsm-check/`) never calls `dsmc`. It reads the
provider's report and checks that it is from today and holds
`Successful incremental backup of` for `/data` and `/var/log`, and that the
include lines are still in the include file. It writes
`manuspectrum_tsm_backup_last_success_timestamp_seconds`,
`manuspectrum_tsm_log_include_ok` and `manuspectrum_tsm_check_enabled` to the
node exporter's textfile directory. A host without the provider's TSM options file writes
`manuspectrum_tsm_check_enabled 0` and exits successfully. Two warnings read
these metrics: `TsmBackupStale` (no successful backup for two days) and
`TsmLogIncludeMissing` (the include lines are gone); their runbook is
`runbooks/backup.md`.

## The repository guard

On a host with the provider's nightly job, `scripts/restic-repo-guard.sh` runs as
root just before `dsmc`, from one line the Ansible `host` role adds to
`/etc/cron.daily/tsm`. It is installed root-owned under
`/usr/local/lib/manuspectrum/repo-guard/`; its state (reference of `config`, pass
stamps) is in `/var/lib/manuspectrum/repo-guard/` (root, `0700`). A host without
the provider's job has neither.

**What it checks.** A restic file never changes once written, and its name is the
SHA-256 of its content. The guard checks that every repository file named by a
SHA-256 still has it, and that `config` equals the SHA-256 recorded at the first
run. A hash-named entry that is not a regular file is an alteration, so is one of
`data`, `index`, `snapshots` and `keys` replaced by a symlink, and so is a
missing `config` while repository files remain (whether or not a reference was
recorded); a truly absent or empty
repository is not. It needs no restic password and no Docker (`sha256sum`, `find`,
`stat`).

**When.** The daily pass hashes the files changed since one hour before the previous
pass (a file written in place moves its ctime, which user tools cannot set back);
a full pass hashes everything every 3 days, or when a stamp is missing or later
than now.

**Exit codes.** Exit 1 means an alteration, and only that: the provider's job then
stops before its copy of every filespace, logs included, so the good versions TSM
holds are not replaced, and `ResticRepoAltered` fires. Anything that prevents the
guard from judging (an unreadable file, a full disk, an unexpected error) is exit 2
and never stops the copy, except after a pass that found an alteration: the verdict
stays « altered » until a pass finds the repository intact.
`ResticRepoGuardStale` covers the guard not running or not passing.
`manuspectrum_restic_repo_guard_last_success_timestamp_seconds` says when it last
passed. Neither guard alert is hidden by a critical backup alert (the Alertmanager
routing exempts them).

**Where to read it.** The guard writes its messages to the system log under the tag
`restic-repo-guard`: `sudo journalctl -t restic-repo-guard --since today`. It holds
`ALTERED: <path>` for the first 100 altered files, then a total. After an
alteration, follow [INCIDENT.md](INCIDENT.md#suspected-compromise).

**The verdict file.** A pass that finds an alteration writes
`/var/lib/manuspectrum/repo-guard/altered`; the first pass that finds the repository
intact removes it. While it exists every pass is a full pass, and a run that cannot
judge also stops the copy. Never delete it by hand to make the copy run.

**Metrics.** The verdict does not depend on them: when the metrics directory is
unusable the guard logs a WARNING and still gives its verdict. The journal
(`journalctl -t restic-repo-guard`) is the reference.

**Limits.** The guard stops ransomware that overwrites the repository without
knowing the guard. An attacker who knows the setup and controls the service account
(which owns the repository and is in the `docker` group, so root-equivalent), or
root, can defeat it. Deleted files are not an alteration (the nightly backup raises
`BackupFailed`).

**A `config` changed on purpose** (a repository restored or created again). Delete
`/var/lib/manuspectrum/repo-guard/config.sha256`: the next run records the new one.

## Personal data

This section is the reference the scripts point to: `restore.sh` refuses without
`ERASURES_CHECKED=yes` and names it.

**What the backups hold.** The whole database, therefore everything personal in it:
accounts (names, e-mail addresses, password hashes, group memberships), the
records of who signed in and when (the `axes_*` tables), and any personal data in the scientific
records. The uploaded files and the secrets are in the repository too. nginx logs
are not: they stay about one month on the host, and the hosting provider's TSM backup keeps them one year (« Logs »).

**Retention, and why.** Snapshots follow the retention above: 7 daily, 4 weekly,
6 monthly, so the oldest backup is about six months old. The login records are
kept six months in the database. The longest a login record can exist is therefore
under twelve months: six months in the live database, then at most six months
more in the monthly snapshots of copy B. Copy A rotates in two days and adds
nothing to that bound. Copy C (TSM) follows the hosting provider's retention,
which this repository does not control: the twelve-month bound holds only once
that retention is known and recorded (`ACCEPTANCE.md` 6.12). The bound is inside the "six months to one year" the
CNIL recommends for traces of operations
([Guide de la sécurité des données personnelles, fiche 16](https://www.cnil.fr/sites/default/files/2026-05/cnil_guide_securite_personnelle.pdf)).
The purpose of the long tail is to recover an earlier state of the scientific data
after a silent corruption found late. The retention and the encrypted copies must
appear in the register of processing and in the privacy notice.

**Encryption.** Every restic snapshot is encrypted and authenticated with the
repository key (`restic_password`); copy A and the VM copies sit on the hosting
provider's disks, as the live database does. The password is held in the vault,
never in the repository. This follows the CNIL's "back up, and protect the
backups at the same level as the servers"
([fiche 17, Sauvegarder](https://www.cnil.fr/fr/securite-sauvegarder)).

**Erasure requests are not purged from the backups.** Rewriting every snapshot to
remove one person is not reasonable. The copy is encrypted, nobody reads it
except during a restore, and the monthly rotation destroys it within six months;
the answer to the person says so. The UK regulator accepts this under conditions
that apply here too: the data is put "beyond use" and disappears on an
established schedule
([ICO, right to erasure](https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/individual-rights/individual-rights/right-to-erasure/)).
The CNIL has not published a position on backups; it notes the difficulty
([bilan des contrôles, 18/02/2026](https://www.cnil.fr/fr/droit-effacement-bilan-cnil-action-europeenne)).

**After any restore, the erasures are replayed before the site reopens.** A restore
brings back people who asked to be erased since the snapshot. Keep a register of
erasure requests (date, internal identifier, what was removed or anonymised, no
more personal data than needed) outside the backed-up database, and keep each entry
as long as a snapshot older than the erasure exists (six months and a day, then
purge it). Before `make restore`:

1. list the requests dated after the snapshot you restore;
2. run the restore with `ERASURES_CHECKED=yes`;
3. replay each request on the restored database;
4. only then reopen the site.

**Breach register.** Every loss of availability, integrity or confidentiality of
personal data is recorded in the internal breach register, including a restore
after a loss: date, what was lost, snapshot used, data window lost, decision on
notification (GDPR art. 33.5;
[CNIL, fiche 19](https://www.cnil.fr/fr/securite-gerer-les-incidents-et-les-violations)).

**Notification to the CNIL within 72 hours, only when there is a risk.** A breach
is notified within 72 hours of discovery unless it is unlikely to create a risk for
people (GDPR art. 33.1). The CNIL lists as not notifiable the deletion of data that
was backed up and immediately restored, and the loss of data protected by
state-of-the-art encryption whose key is safe and of which a copy remains
([Les violations de données personnelles](https://www.cnil.fr/fr/les-violations-de-donnees-personnelles)).
A restore that returns the site to the last night's state with nothing personal
lost beyond the day's activity is recorded, not notified. A loss of the only copy
of accounts, or a leak of the repository together with its password, is assessed
for risk at once and notified when there is one.

## Limits

- Copy B is on the same infrastructure as the VM; copy C is in the same computing
  centre ("What is kept where"). There is no second site yet.
- The media directory has no off-site copy until TSM covers it or a second
  repository is chosen.
- Restores are logical: minutes of downtime and an Elasticsearch reindex, not a
  hot failover.
- The guard protects copy C from an altered copy B; it does not protect copy B
  from a root attacker on the VM.
- The backup is as old as its last night: up to a day of edits is lost.
