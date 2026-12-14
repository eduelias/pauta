# Running on du7

Pauta runs on du7 (192.168.2.68) as the systemd unit `pauta`, as its own user `pauta`, on
`127.0.0.1:8088` only. (The user and the `/var` paths below hold from the day the move in
"Production's own user" is run on du7; until then it runs as the owner's login user, with
the state in `~/.local/share/pauta` and the backups in `~/backups/pauta`.)
Caddy puts it on the internet at https://app.pauta.cc, next to dom.du7.dev. Acceptance is
https://acc.pauta.cc; https://www.pauta.cc is for the public site (a temporary redirect to the
app until it exists), and pauta.cc and pauta.team lead there. The old address,
https://pauta.genic.dev, serves the same app until everyone has moved (see "Moving to pauta.cc").

```
phone ──https──▶ home router :443 ──▶ du7 192.168.2.68:443 (Caddy, TLS) ──▶ 127.0.0.1:8088 (pauta)
```

| What | Where |
|---|---|
| DNS | `pauta.cc` and `pauta.team` (registered at Cloudflare, auto-renew and lock on): zones and records are code in `du7/dns-zone` (`pauta.tf`, OpenTofu). `pauta.cc`, `app.`, `acc.`, `www.` and `pauta.team`, `www.` are CNAMEs to `du7.sytes.net` (the No-IP name the router keeps on the home IP), DNS-only. The old `pauta.genic.dev` is a Squarespace record (`genic.dev` → DNS → `pauta` CNAME `du7.sytes.net`; editing it asks for the account passkey) |
| Router | the existing TCP 443 → 192.168.2.68:443 forward (shared with dom.du7.dev; nothing new) |
| Caddy | The `caddy` container's Caddyfile (`~/dns-stack/caddy/Caddyfile`, bind-mounted as a single file), the blocks from `deploy/Caddyfile.pauta`. Certificates via TLS-ALPN on 443 |
| Code | `/opt/pauta/releases/X.Y.Z/` (a venv per release, root's once built: the service reads it and can't change it), `/opt/pauta/current` → the live one |
| DB of record | `/var/lib/pauta/pauta.db` (`PAUTA_STATE_DIR`; the folder is `pauta`'s alone, 0700): accounts, passkeys, invites, clients, requests |
| Request files | In a OneDrive (`Apps/Pauta/<cliente>/Pedido <n>/`), not on du7; the DB keeps their ids. The OneDrive token is `/var/lib/pauta/pauta.db.onedrive-token`. See "Files and OneDrive" |
| Thumbnail cache | `/var/lib/pauta/pauta.db.thumbs/<file id>.<item digest>.<type>`: a file's OneDrive thumbnail, fetched once. A cache: not backed up, safe to delete wholesale (the next view fetches again); clear it when restoring a backup |
| Notifications | The key that signs pushes is `/var/lib/pauta/pauta.db.push-key` (mode 600, made the first time someone switches notifications on; never in the DB or its backups). du7 calls the browsers' push services over HTTPS (`web.push.apple.com`, `fcm.googleapis.com`, `updates.push.services.mozilla.com`, `*.notify.windows.com`); nothing to configure. Without the key file, or with a restored DB next to another key, pushes stop reaching the devices until each person switches notifications off and on again on Perfil |
| Backups | nightly 03:40 (`pauta-backup.timer`) → `/var/backups/pauta` (the `pauta` group, which the owner is in, may read these), then `pauta-backup-nas.service` copies the newest to `/media/nas/backups/pauta` as the drive's owner; 30 days each. Before every deploy → `/var/backups/pauta/pre-deploy` (`pauta` only), 90 days |
| Units | `/etc/systemd/system/pauta.service`, `pauta-backup.{service,timer}`, `pauta-backup-nas.service` (copies of `deploy/`), sandboxed: own user, read-only system, no `/home`, no other drives, writes only to the state and backup dirs |
| Deploys | `/usr/local/sbin/pauta-deploy` (copy of `deploy/pauta-deploy`), log in `/opt/pauta/deploy.log` |
| The owner's commands | `sudo pauta-cli …` (copy of `deploy/pauta-cli`): the live release's `pauta` command as the service user. See "People" |
| Runner | GitHub Actions self-hosted runner `du7` (labels `du7`, `pauta`) in `/opt/gh-runner`, user `gh-runner`, unit `actions.runner.eduelias-pauta.du7.service`; every job first passes `/usr/local/lib/pauta/runner-job-guard.sh` (drop-in `job-guard.conf`) |

## Releasing

Releases are the only way code reaches du7. On the Mac, with `main` clean and pushed and the
changes described under **Unreleased** in `CHANGELOG.md`:

```
make release V=1.2.0
```

That runs `scripts/release.py cut 1.2.0 --push`: it moves the Unreleased notes into 1.2.0,
bumps `pyproject.toml`, commits "Release 1.2.0", tags `v1.2.0` and pushes both. The tag
starts `.github/workflows/release.yml`:

1. **CI**: lint, tests on Python 3.11–3.13 with coverage, browser tests, dependency audit,
   then the wheel and `requirements.lock` (runtime dependencies pinned by hash) are built
   and their sha256 taken, before the wheel is installed in a clean venv and started
   (`/healthz` must answer). The files are the run's `dist` artifact; the two hashes are
   the run's outputs.
2. **Publish**: checks the tag, `pyproject.toml` and `CHANGELOG.md` agree and that the
   wheel and lockfile still have those two hashes, refuses if the tag already has a
   release, and creates the GitHub release with the CHANGELOG notes, the wheel, the sdist,
   `requirements.lock` and `SHA256SUMS`: as a draft first, then published, and the
   published files are compared with the build. The release page is for people; du7
   never reads it.
3. **Deploy** (`deploy.yml`): du7 asks its `pauta-deploy` what it can do (an older copy
   stops the job here), downloads this run's `dist` artifact and runs
   `sudo pauta-deploy 1.2.0 <wheel> requirements.lock <wheel sha256> <lockfile sha256>`,
   which
   - copies the wheel and the lockfile once into a folder only root can open and refuses
     them unless the copies hash to the two sha256s from step 1,
   - refuses unless the unit runs as `pauta` (asked of systemd),
   - builds `/opt/pauta/releases/1.2.0` as the service user (binary wheels only, every hash
     checked, PyPI only), then makes it root's and reads the version from the wheel's
     metadata: the release's own code first runs in the unit's sandbox, after the switch,
   - backs up the DB with the system Python (the new code never touches it before the switch),
   - points `/opt/pauta/current` at the new release and restarts `pauta`,
   - waits for `/healthz` to report 1.2.0, and **switches back to the old release** if it
     doesn't (the job then fails),
   - keeps the last 5 releases.
4. **Reachable from the internet**: a GitHub-hosted runner fetches
   https://app.pauta.cc/healthz and expects 1.2.0.

The `production` environment on GitHub only accepts deploys from `v*` tags and `main`, and
lists every deploy under the repo's *Deployments*.

What the two hashes are worth: they tie what du7 installs to what that run's CI built and
tested, so a file changed on the way (in the artifact, in the runner's folder) is refused.
They arrive from the workflow run, like the files, so root on du7 no longer checks against
anything outside the caller's reach: whoever can run `sudo pauta-deploy` can hand it their
own file with its own hash. Who that can be is the job guard's part (only the owner's release
and deploy runs reach the runner; "Setting up du7"). Until 2026-11-20 the script fetched
`SHA256SUMS` from the release page instead, which answers 404 without a login while the
repository is private (decision 2).

## Moving to pauta.cc

Decision 4. Passkeys belong to the domain they were made on, so everyone makes one new
passkey for `pauta.cc`, from inside their account on the old address. The app itself is on
`app.pauta.cc` (since 1.6.1; 1.6.0 had it on the apex): a passkey for `pauta.cc` works on
any address under it, and production only accepts the origin `https://app.pauta.cc`. In
order (steps 1–5 done 2026-10-31):

1. **DNS**: `cd ~/reps/du7/dns-zone && op-env run -- tofu plan`, then `apply` (`pauta.tf`).
2. **Caddy** on du7: add the blocks from `deploy/Caddyfile.pauta` to
   `~/dns-stack/caddy/Caddyfile` *in place* (same inode), then check the container sees them
   (`sudo docker exec caddy grep -c app.pauta.cc /etc/caddy/Caddyfile`; if 0, the mount is stale:
   `sudo docker restart caddy`) and `sudo docker exec caddy caddy reload --config
   /etc/caddy/Caddyfile --adapter caddyfile`. `curl -sI https://app.pauta.cc/healthz` answers
   (with the old release) once the certificate is issued.
3. **Unit**: install the new `deploy/pauta.service` (both domains), `sudo systemctl
   daemon-reload`.
4. **Release** the version with the move (`make release`). The deploy checks `app.pauta.cc`, so
   steps 2 and 3 come first.
5. **Move the team**: send each person their own link, which is one tap and Face ID. From
   the app: Equipe → *Link para mudar* next to the person → *Enviar no WhatsApp*. Or on du7
   (`sudo pauta-cli move-link NAME`).
   A link works once, for 3 days, for that account only: send it to that person only.
   Without a link, the bar on the old address does the same (*Mudar para app.pauta.cc*).
   Either way, afterwards add `app.pauta.cc` to the phone's home screen (the old icon keeps opening the
   old address). `pauta users` and the Equipe page show who has moved.
6. **Close the old address** when everyone shows `pauta.cc`: in the unit, `PAUTA_RP_ID=pauta.cc`
   and `PAUTA_ORIGIN=https://app.pauta.cc`; in Caddy, the `pauta.genic.dev` block becomes
   `redir https://app.pauta.cc{uri} 301`. Keep the redirect (and the Squarespace record) for at
   least a year.
7. **Acceptance** (done 2026-10-31): `acc.pauta.cc` in Caddy (the old name redirects),
   `PAUTA_RP_ID=acc.pauta.cc` and `PAUTA_ORIGIN=https://acc.pauta.cc` in `pauta-acc.service`
   (now `deploy/pauta-acc.service`, see "Acceptance: trying a branch"), and an admin invite from its CLI because its old
   passkeys don't work there.
8. **Monitoring**: du7's watchdog `pauta*` checks and the repo's homepage link point at
   `app.pauta.cc`, as the GitHub uptime check does.

Until step 6 a rollback is the usual one: the release before the move runs on the new
database (the `passkey.rp_id` column is additive) and the old address still works.

## Rolling back

- An earlier release that is still on du7 (the newest 5 are kept, besides the live one and
  the one before): GitHub → Actions → **Deploy** → *Run workflow* → the version. It runs
  `sudo pauta-deploy --activate X.Y.Z`: a DB backup, the switch, the health check, and back
  again if it isn't healthy. A Deploy started by hand installs nothing: a version that is no
  longer on du7 is refused with the list of the ones that are, and the only way to put code
  on du7 is a release (to get older code back, release it again under a new version).
- A release whose du7 job failed (an older `pauta-deploy` there, PyPI not answering): *Re-run
  failed jobs* on that release run. It installs the same build (the artifact is kept 30 days).
- Straight on du7, to the release before the current one: `sudo pauta-deploy --rollback`;
  to another installed one: `sudo pauta-deploy --activate X.Y.Z`.
- What's live and what's installed: `sudo pauta-deploy --status`.

Schema changes are additive (new tables and columns), so an older release runs on a newer
database. If one ever isn't, restore the matching file from `/var/backups/pauta/pre-deploy`
(as root: stop `pauta`, copy it over `/var/lib/pauta/pauta.db`, `chown pauta:pauta` it, remove
`pauta.db.thumbs/`, start `pauta`).

## Acceptance: trying a branch

https://acc.pauta.cc is a second copy of Pauta on du7 (unit `pauta-acc`, `127.0.0.1:8089`,
user `pauta-acc`, demo data, its own accounts). It takes builds of any branch before they are
merged or released; decision 9 says why and what that exposes. https://dev.pauta.cc is a
second, identical copy (unit and user `pauta-dev`, `127.0.0.1:8091`, its own data and
accounts) for a branch that stays on a server for weeks; everything below holds for it
with `dev` in place of `acc` (`-f environment=dev`, `make dev`).

```
gh workflow run deploy-branch.yml -f ref=feat/meta-connect     # or Actions → Deploy branch to acceptance
gh workflow run deploy-branch.yml -f rollback=true             # back to the build before
```

Only the owner can start it (the job guard refuses anyone else's run on du7). GitHub builds the
branch as `X.Y.Z.devN+gSHA` (the next patch, the run number, the commit), checks it installs
and answers `/healthz`, and du7 runs `sudo pauta-deploy-branch acc VERSION WHEEL LOCK SOURCE`:

- refuses unless the unit runs as `pauta-acc`, in no other group, with `ProtectHome=yes`, from
  `/opt/pauta-acc/current`; it has no way to name production's `/opt/pauta`, unit or data,
- builds `/opt/pauta-acc/releases/VERSION` as `pauta-acc` (binary wheels, hashes required, and
  a `requirements.lock` with nothing but pinned names and their hashes, as `uv export` writes
  it), then makes it root's; the build's code first runs in the unit's sandbox, after the switch,
- backs up the DB read-only to `/var/backups/pauta-acc` (30 days), never writing
  `/var/lib/pauta-acc` (the DB, `pauta.db.meta-secret`, the OneDrive token, the session key),
- switches `/opt/pauta-acc/current`, restarts `pauta-acc`, waits for `/healthz` to report the
  version, and switches back if it doesn't; keeps 5 builds.

On du7: `sudo pauta-deploy-branch acc --status` (log in `/opt/pauta-acc/deploy.log` and
`journalctl -t pauta-deploy-acc`), `sudo pauta-deploy-branch acc --rollback`. The DB is
acceptance's own: if a branch's schema change breaks the build before, restore the newest
`/var/backups/pauta-acc/pauta-*-before-<version>.db` (stop `pauta-acc`, copy it over
`/var/lib/pauta-acc/pauta.db` as `pauta-acc`, start it).

**Setting it up** (re-runnable; it never starts, restarts or reads into acceptance's state):
from a fresh copy of `deploy/` on du7, `sudo deploy/provision-branch-env.sh acc` (or `dev`). A
changed unit file takes effect at the next deploy or `sudo systemctl restart pauta-acc`. It installs
`pauta-deploy-branch`, the sudo rule `/etc/sudoers.d/gh-runner-pauta-branch`, the
`pauta-acc` user and unit (`deploy/pauta-acc.service`; settings for one environment, like the
Meta app, stay in drop-ins under `pauta-acc.service.d/`), `/var/backups/pauta-acc`, and the
runner's job guard, which a sudo rule for unreleased code must never be without.

**Acceptance's Meta app** (since 2026-11-02): acceptance talks to its own Meta app, the test
app **Pauta (acc)** (App ID `1438754228470933`, login configuration `1631138148751190`,
callback `https://acc.pauta.cc/api/meta/callback`; decision 8, "Whose Meta app"), never to
production's. The ids are the drop-in `/etc/systemd/system/pauta-acc.service.d/meta.conf`
(`Environment=PAUTA_META_APP_ID=…` and `PAUTA_META_CONFIG_ID=…`); its App Secret is
`/var/lib/pauta-acc/pauta.db.meta-secret` (owner `pauta-acc`, mode 600), rendered from the
1Password item "pauta-acc meta app secret" (Du7 Tech) and pushed, never typed or committed.
A portfolio connected there is a system user of the test app: the token files
`/var/lib/pauta-acc/pauta.db.meta-token.<business_id>` and the `meta_connection` rows only
mean something to that app, so switching apps means deleting them and connecting again.
Check: `curl -s 127.0.0.1:8089/metrics` shows `"meta": {"enabled": true, …}` after
`sudo systemctl restart pauta-acc`.

**Acceptance's publishing app** (Publicações, beta, `docs/publishing-spec.md`): its own Meta
app, **Pauta Publicações (acc)** (App ID `29400025989594205`, login configuration
`1692317655580950`, callback `https://acc.pauta.cc/api/instagram/callback`), never the ads
app. The ids are the drop-in `/etc/systemd/system/pauta-acc.service.d/instagram.conf`
(`Environment=PAUTA_IG_APP_ID=…` and `PAUTA_IG_CONFIG_ID=…`); its App Secret is
`/var/lib/pauta-acc/pauta.db.ig-secret` (owner `pauta-acc`, mode 600), rendered from the
1Password item "pauta-acc instagram app secret" (Du7 Tech) and pushed, never typed or
committed. The connections' tokens (one per portfolio) are
`/var/lib/pauta-acc/pauta.db.ig-tokens` and the posts'
images `/var/lib/pauta-acc/pauta.db.media/`. Without the drop-in or the secret the module
is off. Check: the journal says `publisher_started` after a restart.

**Production's publishing app** (since 2026-12-11, after Meta approved App Review): the same
app as acceptance, because a second app would need a review of its own. Its Facebook Login
for Business settings list both callbacks, `https://acc.pauta.cc/api/instagram/callback`
and `https://app.pauta.cc/api/instagram/callback`. The ids are the drop-in
`/etc/systemd/system/pauta.service.d/instagram.conf`, the same two lines as acceptance's;
the App Secret is `pauta.db.ig-secret` next to production's database (mode 600), rendered
from the same 1Password item. Since both environments talk to the same app and the same
Instagram accounts, a post scheduled on acceptance is published for real: schedule real
posts only on production.

**Another environment** (`dev`): a line in `env_config` in `pauta-deploy-branch` (its port),
`deploy/pauta-dev.service`, a Caddy block, `dev` in the workflow's `environment` choices, then
`sudo deploy/provision-branch-env.sh dev`.

## Setting up du7 (once)

Done on 2026-10-28; repeat only to rebuild du7. From the Mac, copy `deploy/` to du7, then on
du7 (the runner version and sha256 are on https://github.com/actions/runner/releases):

```
gh api -X POST repos/eduelias/pauta/actions/runners/registration-token --jq .token > token   # on the Mac, then copy it over
sudo deploy/provision-du7.sh 2.338.2 <sha256 of actions-runner-linux-arm64-2.338.2.tar.gz> token
```

It makes the `pauta` user with `/var/lib/pauta` and `/var/backups/pauta`, installs
`pauta-deploy`, `pauta-cli`, the units, a sudo rule letting `gh-runner` run
`/usr/local/sbin/pauta-deploy` (and nothing else) as root, and registers the runner as a
systemd service. Then put a first release in place by hand (`sudo pauta-deploy X.Y.Z
pauta-X.Y.Z-py3-none-any.whl requirements.lock <wheel sha256> <lockfile sha256>` with the
assets of a GitHub release and their two lines of its `SHA256SUMS`),
`systemctl enable --now pauta pauta-backup.timer`, append `Caddyfile.pauta` to the Caddyfile
and `systemctl reload caddy`.

The runner only takes jobs for this repo (labels `du7`, `pauta`), runs as a user with no
shell and no groups, and keeps itself updated. Its job-started hook,
`/usr/local/lib/pauta/runner-job-guard.sh`, refuses every job except `du7` of `release.yml` on a
`vX.Y.Z` tag, and `du7` of `deploy.yml` (a switch to an installed release) or
`deploy-branch.yml` run by hand on `main`, each only
when the owner started the run and, for a run started again, did that too; refusals are in
`journalctl -t pauta-runner-guard`. The hook and its systemd drop-in are root-owned, outside
the runner's own directory, so no job can switch it off.

## Production's own user

Decision 1 gave acceptance a user of its own and planned the same for production. Until this
is run on du7, production runs as the owner's login user with its state in that user's home:
the unit could read (not write) everything that user can. From then on it runs as `pauta`,
a system user with no shell, no other group and nothing of anyone else's in reach: state in
`/var/lib/pauta`, backups in `/var/backups/pauta`, no `/home`, `/media` or `/mnt` in its
sandbox, and releases it can read and not change. **State on 2026-11-20: in the repository,
not yet run on du7.**

Merging and releasing this changes nothing on du7 by itself: releases keep deploying through
the `pauta-deploy` installed there. The move happens when `provision-du7.sh` is run.

**The move** (once; offline between the stop and the start: a second or two expected for
the 26 MB there, 0.1 s in a rehearsal with a small database, not measured on du7). From a
fresh copy of `deploy/` on du7:

```
sudo deploy/provision-du7.sh 2.338.2 <sha256 of the runner tarball>     # no token: the runner stays
```

In this order it: checks every file it will install is there; makes the user `pauta` and
puts the owner in the `pauta` group; refuses, before anything is stopped or copied, if
`/var/lib/pauta` or `/var/backups/pauta` already hold anything while `~/.local/share/pauta`
still has a database; stops `pauta` and the backup timer; copies `~/.local/share/pauta` (the DB, the session key,
the Meta secret and tokens, the OneDrive token, the push key, the Instagram secret, tokens
and media, the thumbnails) and `~/backups/pauta` with
modes and times kept, compares each copy with its original byte for byte, and hands the
copies to `pauta`; renames the old folders to `~/.local/share/pauta.moved-YYYYMMDD` and
`~/backups/pauta.moved-YYYYMMDD`; installs the units, `pauta-deploy` and `pauta-cli`; makes
the installed releases root's; starts `pauta` and the timer; and waits for `/healthz`. If a
copy fails or differs, the new folders are removed and the old unit is started on the old
state: nothing has changed. Nobody is signed out (the session key moves too). A second run
finds nothing to move and stops nothing.

**What else changes at that moment**, outside this repository:

- `~/du7-watchdog.py`, the `pauta-backup` check: `HOME / "backups/pauta"` becomes
  `"/var/backups/pauta"` (the owner can list it through the `pauta` group; cron picks the
  group up at its next run). The other `pauta*` checks stay as they are: `pauta-backup-nas`
  reads the same NAS folder, and the heal still starts `pauta-backup.service`.
- The NAS copy: the drive is exFAT, mounted for the owner's uid, so `pauta` can't write
  there. `pauta backup` no longer gets `--copy-to`; `pauta-backup-nas.service` (installed by
  the same run) copies the last two nights' files as the owner after each backup.
- Anything that wrote into the state folder by hand: the Meta App Secret is now pushed to
  `/var/lib/pauta/pauta.db.meta-secret` (owner `pauta`, mode 600; see "Meta in production").
- The drop-in `/etc/systemd/system/pauta.service.d/meta.conf` holds two ids and no path:
  unchanged.

**Check afterwards:**

```
systemctl show pauta -p User -p ProtectHome            # User=pauta, ProtectHome=yes
sudo pauta-deploy --status                             # live X.Y.Z (healthz: X.Y.Z)
curl -s 127.0.0.1:8088/metrics                         # backup.dir /var/backups/pauta, onedrive and meta connected
sudo pauta-cli users                                   # the accounts, read as pauta
sudo systemctl start pauta-backup && ls -l /var/backups/pauta /media/nas/backups/pauta | tail -4
python3 ~/du7-watchdog.py --status | grep pauta        # after the watchdog edit
```

and sign in at https://app.pauta.cc on a phone that was signed in before.

**Rolling it back** (the old state is whole until you delete it). With `DATE` the day of the
move, and `OLD` a copy of `deploy/` from release 1.16.1 (on du7:
`~/pauta-provision-2778380/deploy`):

```
sudo systemctl stop pauta pauta-backup.timer
# only if the team worked in the meantime and that work must be kept: take the new DB along
#   sudo cp -a /var/lib/pauta/. ~/.local/share/pauta.moved-DATE/ && sudo chown -R esaleh: ~/.local/share/pauta.moved-DATE
mv ~/.local/share/pauta.moved-DATE ~/.local/share/pauta
mv ~/backups/pauta.moved-DATE ~/backups/pauta
sudo install -m 0644 OLD/pauta.service OLD/pauta-backup.service /etc/systemd/system/
sudo install -m 0755 OLD/pauta-deploy /usr/local/sbin/pauta-deploy
sudo rm /etc/systemd/system/pauta-backup-nas.service
sudo systemctl daemon-reload && sudo systemctl start pauta pauta-backup.timer
sudo pauta-deploy --status
```

and the watchdog line back. `/var/lib/pauta` and `/var/backups/pauta` stay where they are;
move them aside (`sudo mv /var/lib/pauta /var/lib/pauta.aside`, the same for the backups)
before running the move a second time, which otherwise refuses. The new `pauta-deploy`
refuses to deploy while the unit runs as anyone but `pauta`, and the old one knows nothing
of `/var/lib/pauta`, so the two must be put back together, as above.

**The old copies** stay for 14 days, then go by hand:
`rm -rf ~/.local/share/pauta.moved-DATE ~/backups/pauta.moved-DATE`. Every file in them is
also in the new place, and the new place has had 14 nightly backups by then.

**Not in this step** (the third stage of the same plan): the runner's own user and a
root-owned runner install with self-update off, and narrowing what the service can reach on
the network (what decision 9 lists for acceptance holds for `pauta` too).

## Collaborators

Maintainers work through pull requests (`CONTRIBUTING.md`); what they may and may not do, and
why, is decision 2. The GitHub side is `scripts/repo-settings.sh`. In this order:

1. Merge the change that brought this section (CODEOWNERS, the guard, the release check).
2. On du7, from a fresh copy of `deploy/`: `sudo deploy/provision-du7.sh <runner version>
   <sha256>` (no token: the runner stays registered). It installs the new `pauta-deploy`, the
   job guard and its drop-in, and restarts the runner. Check: `systemctl show
   actions.runner.eduelias-pauta.du7.service -p Environment` names the guard,
   `sudo pauta-deploy --capabilities` answers `pinned activate`, and Actions → Deploy → Run
   workflow (the live version, on `main`) passes: it restarts the live release and checks it.
3. The next release (`make release`) is the first one installed by the new `pauta-deploy`.
   A release cut before step 2 stops at the du7 job's first step ("du7 runs an older
   pauta-deploy") and installs nothing.
4. While the repo is private, `apply` already sets what it can (forks run no workflows at all)
   and lists the rest as `later`; it was run on 2026-10-29. Make the repository public
   (Settings → General → Danger Zone), then on the Mac:
   `scripts/repo-settings.sh apply` (rulesets, Actions, environments, security features) and
   `scripts/repo-settings.sh secrets` (the WhatsApp secrets into the `alerts` environment;
   1Password asks for Touch ID). `scripts/repo-settings.sh show` checks it.
5. Invite: `scripts/repo-settings.sh invite <github login>` (maintain). Ask him to open a
   small PR that touches `Makefile`: it must wait for the owner's review.

du7 no longer needs the repository public: since 2026-11-20 `pauta-deploy` fetches nothing
from the release page, so steps 2 and 3 work while it is private. Keep step 2 before step 4
all the same: a public repository with a du7 that was never provisioned has an unguarded
runner. Approve no fork runs and invite nobody until both are done.

## Monitoring and alarms

| What | Where | Alerts |
|---|---|---|
| Logs | `journalctl -u pauta` (one JSON line per request; `-p err` for errors with tracebacks), `journalctl -t pauta-deploy` | |
| Numbers | `curl -s 127.0.0.1:8088/metrics` on du7 (refused through Caddy): request and 5xx counts, the last 15 min's latency and failing routes, DB size, newest backup age | |
| Watchdog | `~/du7-watchdog.py` (cron, every 5 min; `--status` for the table): `pauta` (unit + `/healthz`, restarts it after 2 strikes, never during a deploy), `pauta-5xx` (3+ in 15 min), `pauta-backup` (newest in `/var/backups/pauta` under 26 h, else runs `pauta-backup` once), `pauta-backup-nas`, `pauta-tls` (over 14 days left), `pauta-runner` (restarts it), `pauta-deploy` (last line of `deploy.log` is `FAILED`) | IRC #du7; WhatsApp when a heal didn't help or there is none (at most once per check per 6 h) |
| From outside | `.github/workflows/uptime.yml`, hourly on GitHub's machines | an issue labelled `uptime` (GitHub email and app push) and WhatsApp; closed with one more WhatsApp when it's back |
| Releases and deploys | the `alert` jobs in `release.yml` and `deploy.yml` | WhatsApp with the failed stages and the run link |

WhatsApp alerts use the approved **utility** template `du7_service_status` ({{1}} source,
{{2}} detail) on the famulus number, so they arrive even when nobody has written to famulus in
24 hours (plain text is silently dropped then). From GitHub they go straight to the Meta Cloud
API (`scripts/alert.py`, repository secrets `WA_TOKEN`, `WA_PHONE_ID`, `WA_TO`; optional
variable `WA_TEMPLATE`). On du7 the watchdog posts `{"text", "alert"}` to wa-notify
(`~/wa-notify/notify.py`, :8095), which sends the same template.

To try the alarm: pause healing (`echo $(( $(date +%s) + 1800 )) > ~/.du7-watchdog-off`),
`sudo systemctl stop pauta`, run `python3 ~/du7-watchdog.py` four times (strikes, then the
escalation), and `sudo systemctl start pauta`; the next run posts "recovered" to IRC.

## People

- On du7 the `pauta` command is `sudo pauta-cli …` (`invite`, `move-link`, `users`, `usage`,
  `reload`, `onedrive …`, `meta …`): the live release's command as the user `pauta`, on its
  database, with the unit's own environment and a sandbox like the unit's. Never
  `sudo -u pauta /opt/pauta/current/bin/pauta` from a terminal (`deploy/pauta-cli` says
  why), and running it as yourself no longer finds the database. A backup by hand is
  `sudo systemctl start pauta-backup` (the NAS copy follows).
- The first admin: on du7, `sudo pauta-cli invite --admin` prints a link (7 days, one
  person). The first account is always an admin.
- After that, admins invite from the app: Equipe → Convidar alguém (QR code, link, WhatsApp).
- `sudo pauta-cli users` lists accounts. Admins disable people or make them admin on the Equipe page.
- Make every open tab reload itself (a fix people must get now): on du7,
  `sudo pauta-cli reload`. Each tab
  reloads at its next change of screen, never under a form being filled, and the running
  server needs no restart. After an ordinary release tabs only show "A Pauta foi
  atualizada" and wait for the person. Tabs loaded before 1.15.0 know neither.
- A lost phone: sign in on another device that has a passkey (iCloud/Google sync them), or
  an admin sends a fresh link to the same account (Equipe → *Link para mudar* while moving,
  or `sudo pauta-cli move-link <name>` on du7). Disabling ends every session
  the account had; "Sair em todos os aparelhos" does the same for your own account.
- Sign everyone out (a leaked cookie, a suspicion): `sudo rm
  /var/lib/pauta/pauta.db.session-key` and `sudo systemctl restart pauta`. The key is
  never in the DB or its backups; a missing key file is simply made again.
- The team always keeps one active admin. If the only admin loses access, make a new admin
  invite with the CLI command above.

## Files and OneDrive

Files attached to requests live in one OneDrive (a personal Microsoft account); Pauta passes
uploads through to it and hands out short-lived download links. Why and how:
`docs/decisions/0003-request-files-in-onedrive.md`.

| Setting | Where | Notes |
|---|---|---|
| `PAUTA_ONEDRIVE_CLIENT_ID` | `Environment=` in `pauta.service` | The app registration's client id (public). Unset: no Arquivos panel, uploads off |
| `PAUTA_ONEDRIVE_ROOT` | `Environment=`, optional | A folder in the drive, e.g. `/Clientes/Pauta`. Unset keeps Pauta inside `Apps/Pauta` with `Files.ReadWrite.AppFolder`; set asks for the whole drive (`Files.ReadWrite`) when connecting |
| `PAUTA_UPLOAD_MAX_MB` | `Environment=`, optional | Largest file, default 200 |
| The token | `pauta.db.onedrive-token` next to the DB, mode 600 | Written by the app when someone connects, renewed on use (Microsoft rotates it). Never in the DB or its backups. Nobody edits it by hand |

**The app registration** (done 2026-10-29; repeat only to start over): sign in to
https://entra.microsoft.com as du7@msn.com, in its own "Default Directory"
(du7msn.onmicrosoft.com), never a work directory.

1. App registrations → New registration: name `Pauta` (it becomes the `Apps/Pauta` folder),
   supported accounts **Personal Microsoft accounts only**, no redirect URI. Register.
2. Authentication → Settings: **Allow public client flows** on, Save. There is no client
   secret: sign-in is the device code flow.
3. API permissions → Add a permission → Microsoft Graph → Delegated: `offline_access`,
   `Files.ReadWrite.AppFolder` (`User.Read` is there already). Add `Files.ReadWrite` only if
   you set `PAUTA_ONEDRIVE_ROOT`.
4. Copy the Application (client) ID into `pauta.service`, reinstall the unit
   (`sudo cp deploy/pauta.service /etc/systemd/system/ && sudo systemctl daemon-reload &&
   sudo systemctl restart pauta`).

**Connecting** (once, and again if the connection breaks): an admin opens Equipe → OneDrive
→ Conectar OneDrive. The page shows a code; the owner of the OneDrive opens
microsoft.com/link, signs in, types the code and approves. The page notices within seconds.
From du7 instead (`pauta-cli` takes the unit's environment):

```
sudo pauta-cli onedrive connect
```

**Checking**: `sudo pauta-cli onedrive status` prints the account, folder, space
used and when the token was last renewed, and exits non-zero on a problem. `/metrics` has
`onedrive.{enabled,connected,error}` for the watchdog: alert when `enabled` and (`connected`
is false or `error` is set). A token unused for 90 days expires; any upload or download
renews it.

**Disconnecting**: Equipe → OneDrive → Desconectar, or `sudo pauta-cli onedrive disconnect`. The
files stay in OneDrive; the owner can also revoke Pauta at
https://account.live.com/consent/Manage.

**What's where**: OneDrive keeps `<cliente>/Pedido <n>/<arquivo>` (a clash gets a numbered
name). Removing a file in Pauta sends it to OneDrive's recycle bin (30 days). Deleting a
request or a client in Pauta leaves its files in OneDrive. "Link para o cliente" makes a
view-only link to the request's folder that anyone with it can open; it lasts until it is
removed in OneDrive (folder → Compartilhar → Gerenciar acesso).

## Meta in production

Campaign numbers come from Meta's Marketing API through Facebook Login for Business (decision
8): each team connects its own business portfolio, Meta mints a system-user token for Pauta,
and Pauta keeps it in a file next to the DB. Production has been switched on since
2026-11-01, with Du7's Meta app **Pauta** (App ID `1767206382079558`).

| Setting | Where | Notes |
|---|---|---|
| `PAUTA_META_APP_ID`, `PAUTA_META_CONFIG_ID` | the drop-in `/etc/systemd/system/pauta.service.d/meta.conf` (`[Service]` + two `Environment=` lines), not `pauta.service` itself | The app id and the Facebook Login for Business configuration id (`1649862390172470`, "Pauta - leitura de anuncios"). Both public. Unset: no Meta card on Configurações, no sync. `sudo systemctl daemon-reload && sudo systemctl restart pauta` after editing |
| The App Secret | `/var/lib/pauta/pauta.db.meta-secret` next to the DB, owner `pauta`, mode 600, one line | Rendered from the 1Password item "Pauta Meta app" (Du7 Tech) on the Mac and pushed; never in the repo, the unit, a chat or a log. Rotating it in the Meta dashboard means rewriting this file and restarting |
| The tokens | `/var/lib/pauta/pauta.db.meta-token.<business_id>`, mode 600, one per connected portfolio | Written by the app when an admin connects a portfolio. Never in the DB or its backups. A portfolio disconnected in the UI (Desconectar) or revoked in the team's Business Settings loses its file |
| The callback | Meta dashboard → Pauta → Facebook Login for Business → Settings → Valid OAuth Redirect URIs | **`https://app.pauta.cc/api/meta/callback` only**, strict mode, HTTPS enforced. Acceptance uses its own app (see "Acceptance: trying a branch"), so its callback is not listed here |

Check: `curl -s 127.0.0.1:8088/metrics` → `"meta": {"enabled": true, "connected": …}`.
The Meta card on Configurações shows each connected portfolio and its token's state.

## Taking it offline

`sudo systemctl stop pauta` takes it offline; remove the Caddy block and the `pauta` DNS
record to undo it completely. The DB stays in `/var/lib/pauta`. To retire the runner:
`cd /opt/gh-runner/actions-runner && sudo ./svc.sh uninstall`, remove it under the repo's
Settings → Actions → Runners, and delete `/etc/sudoers.d/gh-runner-pauta`.
# Postgres cutover (2026-12-14)

Production previously still ran as `esaleh` from `/home/esaleh/.local/share/pauta`.
Check installed units, not only this repository, before a migration. Preserve a stopped,
matched copy of that entire directory and the old units before moving to `/var/lib/pauta`.

Postgres 17.12 uses the pinned image in `postgres/compose.yml`, loopback port 55432 and
local-disk data. The dedicated container is `pauta-postgres`; its protected environment
file is `/opt/pauta-postgres/postgres.env`. Credentials are in the **Du7 Tech** vault,
item **pauta-postgres .env**, with separate `pauta` and `pauta_dev` system/app passwords.
The service-user passfiles are `/etc/pauta/pgpass` and `/etc/pauta-dev/pgpass` (0600).
PostgreSQL 17 client tools must be installed for `psql`, `pg_dump` and `pg_restore`.

Each converted unit has a root-owned drop-in setting `PAUTA_DB` to
`postgresql://127.0.0.1:55432/<database>`, `PGPASSFILE`, `PAUTA_BIN` to that environment's
`current/bin/pauta`, and `PAUTA_IMPORT_HOSTS` to its approved hosts. Install
`pauta-prepare-postgres` as `/usr/local/lib/pauta/prepare-postgres` and use it as
`ExecStartPre` under the service sandbox. It imports the retained `pauta.db` only into
an empty database, migrates on later starts and writes `.postgres-active` to prevent
automatic fallback to SQLite. Failed PostgreSQL backups must stop deployment.

For rehearsal and cutover, stop external jobs (`PAUTA_META_SYNC=off`, `PAUTA_PUBLISH=off`)
and block public access before starting the candidate. Verify import counts/checksums
and restored data before reopening. `PAUTA_PUBLISH=off` pauses the scheduler only;
public access must stay blocked to prevent manual publication and writes.

`pauta backup` now publishes an atomic, mode-0600 custom-format whole-database dump.
Restore requires the matching roles, shared objects and a protected state-directory
snapshot; a dump alone does not include credentials or media. Run `pg_restore --exit-on-error`
against a separate empty database and compare data before trusting a backup. The backup
unit must permit loopback networking and read the appropriate passfile. NAS replication
must include `.dump` files and preserve restrictive permissions.

The owner approved same-window cutover instead of a week on dev, conditional on successful
CI, dev rehearsal and restore/import checks. Simple rollback ends when writes and external
jobs resume. After that, fix forward: restoring SQLite could lose writes and republish posts.
