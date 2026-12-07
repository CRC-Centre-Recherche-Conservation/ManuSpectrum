# Ansible: install and verify a ManuSpectrum host

One `ansible-playbook site.yml`, run from the administrator's laptop, brings an
Ubuntu or Debian host to the state `deploy/` expects, verifying what the
host's system administrator already set and applying the rest, then proves it.

Roles, played in order:

| Role | What it does |
|---|---|
| `preflight` | Assertions only: OS, memory, CPUs, free space, Docker version, `vm.max_map_count`, clock, ports 80/443, DNS (warning), SMTP relay. |
| `baseline` | `baseline_mode: apply` sets the system baseline (accounts, sshd, UFW, fail2ban, Docker CE, data mount, unattended-upgrades, postfix); both modes then run the same assertion list on the host's effective state (`sshd -T`, `ufw status`, `apt-config dump`, `findmnt`...). |
| `host` | `/etc/docker/daemon.json` (validated by `dockerd --validate`), the hosting provider's TSM client where it is installed (`/var/log` in the backup domain; the nightly job without `-se` and in a UTF-8 locale; two `include <dir>/.../* LOG_ROTATED_FILES_MG` lines in its include file, for `/var/log` and the nginx log directory), then, on a host with the provider's nightly job, the restic repository guard (`restic-repo-guard.sh` and `lib-metrics.sh`, root-owned in `/usr/local/lib/manuspectrum/repo-guard`, state in `/var/lib/manuspectrum/repo-guard`, `0700`) and the one line that runs it in the provider's job before `dsmc` (the job stops there only when the guard exits 1; the two inventory paths are shell-quoted), then the journald drop-in and the one-month rotation of the system logs (`rotate 4` weekly, journald 30 days). Those retention tasks, and the app role's nginx logrotate rule, obey one gate (`roles/host/tasks/log_retention_gate.yml`): on a TSM host they run only when both include lines are in the include file and the provider's report is at least an hour newer than that file and shows `/var/log` and the data mount done; a host without the provider's files passes at once. The first run writes the include lines and says the retention was skipped; a later run after a successful nightly backup applies it; once it is applied, a run the gate holds back (the include block rewritten after a hand edit, for example) says the one-month retention was left as it is; an app-only run (`--tags app`) renders only the nginx rule, under the same gate. The role also installs the `docker-.scope.d` drop-in that keeps `MemorySwapMax=0` for every container across a systemd reload (reloads systemd, never restarts Docker). It refuses to overwrite a `daemon.json` that holds other keys, and, when containers run and the file would change, needs `-e docker_restart_ok=true` (Docker restarts). |
| `app` | `make`, `git`, `openssl`, `python3`, `curl`, `tzdata` and `util-linux` (both modes), directories (and the parent of `SECRETS_DIR`), checkout, `.env`, logrotate and systemd units, the release programs and access rule (below), then the gates, `make up`, the checks and the timers (not `manuspectrum-backup` and `manuspectrum-restore-test` while the operator's marker `/etc/manuspectrum/backups-frozen` exists). |

It never runs `make init`, `make restore`, `make cert-init` or `make secrets`,
never moves an existing checkout (it clones only when `app_dir/.git` is
absent) and never writes a secret.

## Prerequisites

- A controller with **Python 3.12 or later** and **ansible-core 2.20**: Ubuntu
  26.04 runs Python 3.14 and only ansible-core 2.20 and later manage a 3.14
  target (the reasoning is in `requirements-dev.txt`). Install the pinned tools
  in a virtual environment, never system-wide:

  ```bash
  python3.12 -m venv ~/.venvs/ansible
  ~/.venvs/ansible/bin/pip install -r deploy/ansible/requirements-dev.txt
  ~/.venvs/ansible/bin/ansible-galaxy collection install -r deploy/ansible/requirements.yml
  ```

- A checkout on a world-writable filesystem (NTFS, mounted with mode 777) makes
  Ansible ignore `ansible.cfg`: run `export ANSIBLE_CONFIG=$PWD/ansible.cfg` from
  `deploy/ansible/` first.

- Ubuntu 26.04 ships sudo-rs as `sudo`, whose prompt Ansible cannot answer
  (`--ask-become-pass` times out). The first play of `site.yml` and `audit.yml`
  makes Ansible use the classic sudo (`/usr/bin/sudo.ws`) on a host that has it
  and leaves `sudo` elsewhere (Ubuntu 24.04, Debian); an inventory that sets
  `ansible_become_exe` keeps its value. Not exercised on a real 26.04 host by CI.

- A personal SSH account on the host with a key and `sudo`. The account is one
  of `admin_users` (with its `pubkey`) and the port is 22: apply mode refuses
  otherwise, because it rewrites sshd and the firewall. An account the playbook
  creates has a locked password: set one once with `sudo passwd <name>` as the
  first administrator, or `sudo` asks for a password nobody knows. The playbook asks
  for the sudo password at every run (`--ask-become-pass`): there is no
  `deploy` user and no `NOPASSWD`. Nothing is installed on the host besides
  what the playbook sets.

## Inventory

`inventories/example/` holds fake values only. A real inventory is a copy of
that directory named after the host (`inventories/<host>/`). Git ignores
everything under `inventories/` except `example/`, so keep a copy in the
host's password-manager item (Bitwarden). No secret belongs in an inventory:
secrets stay in `SECRETS_DIR` on the host (`deploy/SECRETS.md`). Every
variable is explained in `inventories/example/group_vars/all.yml`; the
`env_<key>` variables are the keys of `deploy/compose/.env.example`.

## First installation

1. `ansible-playbook -i inventories/<host> site.yml --ask-become-pass`. The
   play prepares the host, then lists every closed gate together with the
   commands to type and ends for that host (exit code 0): nothing runs after
   the summary.
2. On the host, as the service account: `make -C deploy secrets`, then copy
   the secrets into the password-manager item.
3. `make -C deploy cert-init` (`CERT_MODE=acme`) or `make -C deploy certs-local`
   (`local`); with `provided`, put `fullchain.pem` and `privkey.pem` in
   `CERTS_DIR/live`.
4. `make -C deploy build` if the image is not in a registry, then
   `make -C deploy init`.
5. Run the playbook again: it goes to the end (stack up, ports and `/readyz`
   checked, timers enabled). It reminds you to run
   `make -C deploy silence-fresh-install`.

## Changing hosts

Copy the inventory directory, adjust it (`ansible_host`, domain, paths), then
run the playbook: it stops at the secrets gate. `make -C deploy secret-set
NAME=<secret>` for each secret from the password manager, restore the
certificate, `make -C deploy restore RESTIC_SNAPSHOT=<id> CONFIRM=yes
ERASURES_CHECKED=yes` (`deploy/BACKUP.md`), run the playbook again, switch the
DNS, and with `CERT_MODE=acme` run `make -C deploy cert-init`.

## Verifying a host the system administrator set up

`baseline_mode: verify` (the default of the example) asserts the baseline
without touching it; only the effective state counts, never our files.
To check the baseline alone:

```bash
ansible-playbook -i inventories/<host> site.yml --ask-become-pass --tags preflight,baseline
```

`baseline_mode: apply` sets everything, then runs the same assertions. On
Ubuntu 26.04 the Docker repository must have a suite for the release; if it
has none, apply stops and names `docker_apt_codename` (set it to a suite that
exists, for example `noble`); it never installs from another suite silently.
The Docker repository key is checked against the fingerprint published by
Docker (`baseline_docker_key_fingerprint`) before it is installed.
`ssh_permit_root_login` (`no` or `prohibit-password`, required) is both what
apply writes and what verify expects from `sshd -T`: use `prohibit-password` on
a host whose administrator keeps a root key.
`ssh_password_authentication` works the same way; keep it at `no`. Apply installs
the keys of `admin_users` before it sets sshd and creates those accounts without a
password, so `yes` would open no way in. On a host in `verify` mode where
cloud-init allows passwords (`50-cloud-init.conf`), keep a session open, write
`PasswordAuthentication no` to `/etc/ssh/sshd_config.d/00-no-password.conf` (sshd
keeps the first value it reads), run `sshd -t`, reload ssh and test a new sign-in.
`vm.max_map_count` is only verified, never written. sshd is checked with
`sshd -t` and reloaded, never restarted.

A second run on an installed host reports only the run marker tasks as changed:
the marker is touched and removed on every run (`changed=2`; three when `/run/manuspectrum`
does not exist yet). Nothing else changes.

## How the `app` role decides

Four gates, each a fact: `app_gate_secrets` (`make secrets-check`),
`app_gate_image` (`docker image inspect`, and `docker pull` when the image
name carries a registry host), `app_gate_cert` (`fullchain.pem` and
`privkey.pem` in `CERTS_DIR/live`) and `app_gate_db`.

The database gate must answer while the stack is down and without writing.
When the postgres container runs, it waits for `pg_isready` (up to a minute),
then reads the database, the Arches tables and the system settings row
(`SELECT` through `docker exec ... psql`, the row the web entrypoint demands).
Only a query that succeeds and finds nothing counts as "not initialised"
(`init` or `restore`); a failed call is "unreachable": wait and run again.
When it does not run the gate stays closed, and the `PG_VERSION` file of the
`ms_pg_data` volume (a `stat`, no container started) only decides which hint
is printed: never initialised (`make -C deploy init` or `restore`) or stopped
(start postgres, then run again). `make -C deploy init` leaves postgres up, so
the second pass finds it.

`changed` reporting relies on documented output (every `make` call runs with
`--no-print-directory`, so the "Entering directory" lines never count):
`make volumes` prints `<volume> exists` for an existing volume; `make up` changes when Docker
Compose prints `Container <name> Created|Recreated|Started` (checked against
Compose v2.32; `Running` and `Healthy` are not changes). With the
`observability` profile, `make monitoring-init` runs before `make up`
(the exporters' health checks need its role); it reports no change and is
safe to repeat. The role never runs `make observability-on`.

## The running version

Ansible never changes the running version; the update command does. The
rendered `.env` takes `MANUSPECTRUM_IMAGE` from the inventory
(`env_manuspectrum_image`) only while no `.env` exists (first installation);
afterwards the value already in `.env` is kept, and the image gate checks that
one.

## Releases: watch and update

The `app` role installs what `deploy/RELEASES.md` describes on the host:

- the root-owned programs under `/usr/local/lib/manuspectrum/release/` and the
  command `/usr/local/sbin/manuspectrum-update`, copied from the checkout the
  playbook runs from (the list is `app_release_program_files`; a test keeps it
  equal to the managed list of `deploy/scripts/release-managed.sh`);
- `/etc/manuspectrum/release.conf` (service account, checkout, public host) and
  `/etc/manuspectrum/managed-sources`, the hash of every file Ansible manages,
  computed from the laptop checkout with `release-managed.sh --worktree`;
- the state directory `/var/lib/manuspectrum/release` (service account, 0750);
- the group `manuspectrum-ops` and `/etc/sudoers.d/manuspectrum-update`
  (validated by `visudo -cf`, password required, never `NOPASSWD`);
- the units; `manuspectrum-watch.timer` is enabled with the other timers.
  `manuspectrum-update@.service` and `manuspectrum-update-at.service/.timer`
  are installed and never enabled or started: the update command starts them,
  and writes and removes the slot drop-in of the `-at` timer itself.

Inventory variables:

- `env_release_channel` (`RELEASE_CHANNEL`): `prod` offers final tags only, `rc`
  release candidates too. `env_release_ready_wait_seconds` is how long an update
  waits for `/readyz` before rolling back.
- `release_operators`: the accounts that may run `sudo manuspectrum-update`;
  default every account of `admin_users`. A subset of `admin_users`, never the
  service account. An account removed from the list leaves the group at the next run.

`site.yml` holds the marker `/run/manuspectrum/ansible-running` for the whole
run, every role included (taken first, then the play checks that no update unit
is active; the marker is removed whatever the outcome, a failed run too). The
`app` role takes it itself only when it runs without that play. The marker file
is touched again at each run, and the release watch raises the `state` failure
(`ReleaseWatchFailing`) when its modification time is older than 2 hours: a run
was interrupted (a Ctrl-C of the controller leaves the file: Ansible runs no cleanup then), remove the file if no playbook is running
(`pgrep -a ansible` empty on both sides, then `sudo rm /run/manuspectrum/ansible-running`); the next run replaces it. While it exists, `manuspectrum-update`,
a scheduled slot and the release engine refuse to start an update, and the role
refuses to run while an update unit is active or activating: an Ansible run and
an update never overlap. Before `make up` the role also checks that the image in
`.env` and the checked-out commit are the ones it prepared. Everything that can
be refused (the operators, the paths, a checkout of the laptop with uncommitted
changes in a managed path: the host would then compare the tag with files no tag
holds) is refused before the first change.

The baseline sets the host time zone to `Europe/Paris` (`baseline_timezone`,
`community.general.timezone`) and verifies it: the reboot time of
unattended-upgrades and the backup timers are wall-clock times, and
`manuspectrum-update --at` refuses on another zone. `env_release_ready_wait_seconds`
is at most 1800 (preflight refuses more).

The first installation takes `env_manuspectrum_image` as a release image
digest (`registry/name@sha256:...`) and `app_git_ref` as the matching tag
(the example inventory holds placeholders: replace both).
When the update refuses with "re-run Ansible at <tag>", a file Ansible manages
differs in that tag: check out the tag on the laptop, run the playbook, then run
the update again. A laptop clone that held a release before the package's
line-ending fix needs `git submodule update --init --force` once, or the
CIDOC-CRM ontology of `pkg/` looks modified. After the playbook, check that
`sudo manuspectrum-update --status` on the host shows `needs_ansible=0` before
installing: no mail announces the release a second time.

## Audit and checks without a host

`ansible-playbook -i inventories/<host> audit.yml --ask-become-pass` installs
lynis, runs it and fails under `lynis_min_index`; it is on demand, never
scheduled.

CI (and you, before a push) runs, from `deploy/ansible/`:

```bash
ansible-lint --profile production
ansible-playbook --syntax-check -i inventories/example site.yml audit.yml
python3 -m unittest discover -s tests
ansible-playbook -i inventories/example render.yml -e render_dir=/tmp/rendered
RENDERED_UNITS_DIR=/tmp/rendered/units bash ../systemd/tests/test_units.sh
```

`render.yml` renders `.env`, the nineteen units and the logrotate rule from the
example inventory into a scratch directory, without privileges.
