# Personal blog · Fieldnotes

An independent blogging platform for **Chris Tiquis**. Write your own Markdown articles, shape an AI-assisted draft, and publish under your own brand. The main repository is [candl-ph/personal-blog](https://github.com/candl-ph/personal-blog). Hashnode is not required.

## What works

- Public journal with article pages, text search, niche filtering, RSS, sitemap, canonical URLs, and article social metadata.
- Password-protected writing studio with Markdown editing, safe preview, author/source notes, manual drafts, and publication settings.
- Approval before publishing; scheduled posts run through a separate publisher. Editing clears approval and scheduling. A live article's previous approved version stays public while its next revision is private.
- Optimistic concurrency: stale browser tabs cannot silently overwrite newer writing.
- Independent niche and audience dropdowns with presets and custom entries, plus settings for tone, exclusions, trusted RSS/Atom sources, and opt-in draft intervals. Existing custom choices are preserved; saved niche and audience values guide each assisted draft.
- New draft jobs through Codex or Cursor CLI, with job history, worker heartbeats, a four-minute provider deadline, and at most three attempts. Generation never edits existing articles or publishes them.
- Wording-overlap reports against all working articles and saved source excerpts. Significant overlap requires an acknowledgment and a written original contribution before approval.
- Markdown/metadata export, consistent SQLite backup, and a Docker deployment configuration.

There are no demo posts or automatic AI calls on a fresh installation. Browser-test fixtures are separate and disposable. Settings start with one editable technical niche; choose your own focus in the studio.

## Architecture

Python 3.13+, Flask, SQLite with WAL and transactions, and server-rendered public pages. The studio uses plain JavaScript and CSS. Gunicorn serves the production application. Node.js is needed only for browser tests and whichever AI CLI requires it.

```text
Trusted RSS/Atom feeds + niche settings
               │
        Durable draft queue
               │
     Codex / Cursor CLI worker
               │
       Private review draft ← Your own writing and edits
               │
   Sources + contribution + overlap review
               │
         Approve revision
               │
      Publish now / schedule
               │
      Public blog + RSS + sitemap
```

## Start locally

Use Linux/macOS with Python 3.13+ and venv support. The AI worker requires Linux because it uses process groups, output resource limits, and signal-based source deadlines.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m blog setup
set -a
. ./.env
set +a
.venv/bin/python -m blog serve
```

Open [localhost:8080](http://localhost:8080); go to `/studio` and sign in with username `bst` and the password you chose. Set `ADMIN_USERNAME` to change the local username. The setup command creates a mode-600 `.env` with a random session secret and a password hash. It will not overwrite an existing environment file. Neither the password nor credentials are saved in the repository.

In a second terminal, load the same `.env` and start the publisher:

```sh
.venv/bin/python -m blog worker
```

With `AI_PROVIDER=disabled` (the default), it only publishes approved posts whose scheduled time has arrived. `python -m blog tick` runs one iteration, suitable for cron. A publisher checks every 30 seconds; an AI-enabled worker may spend several minutes generating a draft, so keep the separate publisher running for timely scheduled posts. All stored times are UTC; the studio accepts/displays your browser's local time.

## Docker

Generate `.env` with the setup command above first. It also creates `var/` and records your UID/GID so the containers and an optional host AI worker can share the same database without running as root.

```sh
docker compose up -d --build
docker compose ps
docker compose logs --tail=50 publisher
```

The web service binds **127.0.0.1:8080**. Put your HTTPS reverse proxy or tunnel in front of that address. Before making the site public, set `SITE_URL=https://your-domain.example` and `COOKIE_SECURE=true` in `.env`, then recreate the services. The public URL must not include a trailing path. Keep the studio behind the password; an additional private network or proxy access policy is optional.

`var/` is a persistent bind mount containing the database. `BLOG_DATA_DIR`, `BLOG_UID`, `BLOG_GID`, and `BLOG_PORT` can override the directory, runtime ownership, and host port. The chosen data directory must already exist and be writable by that UID/GID. The images use a non-root user, read-only root filesystem, a temporary `/tmp`, no extra capabilities, and no privilege escalation. Do not put the SQLite database on an NFS/SMB share; back it up to external storage instead.

The bundled publisher container intentionally has AI disabled and does not include either agent CLI. It still processes scheduled publication. A host AI worker can use `DATABASE_PATH=var/blog.sqlite3` against the same bind-mounted database; this keeps subscription authentication out of the web container. If `BLOG_DATA_DIR` changes, point the host worker's `DATABASE_PATH` at the matching absolute database path.

## Enable assisted drafts

1. Install the selected official CLI on the worker host: [Codex](https://learn.chatgpt.com/docs/non-interactive-mode) or [Cursor](https://cursor.com/docs/cli/headless). Check the provider's current supported Node/runtime requirements.
2. Use a dedicated agent home outside this repository and the blog data directory. Set `AI_HOME` to its absolute path. Authenticate the chosen CLI in that home, under the same OS account that will run the worker. For Codex, set both `HOME="$AI_HOME"` and `CODEX_HOME="$AI_HOME/.codex"` during login; for Cursor use `HOME="$AI_HOME"` during `agent login`, or supply `CURSOR_API_KEY` securely to the worker.
3. Set `AI_PROVIDER=codex` or `AI_PROVIDER=cursor` and `AI_HOME` in the host environment. Load `.env` first, then override those values for the worker, or update `.env` and reload it. Restart/recreate the web service with the chosen `AI_PROVIDER` as well so its Queue a draft button is enabled. The Compose publisher retains its `disabled` override.
4. Start the host worker with the virtualenv Python. Keep it supervised with your preferred service manager. Do not run it as root or give its agent account access to unrelated repositories/secrets. Worker startup also requires the application environment; the subprocess adapter forwards only provider credentials and a small runtime environment, never the app's admin/session secrets.
5. In **Niches & sources**, add public RSS/Atom feed URLs. Queue one draft and inspect **Activity**, or opt into a recurring interval (minimum 24 hours). The initial window starts on the next worker tick. One active job per niche prevents duplicate queue entries.
6. Review the draft, verify its claims and citations, add your own contribution, run the overlap check, and approve. Then publish or schedule it.

Codex runs with a fresh temporary working directory, read-only sandbox, ignored user config, and structured JSON requested in the prompt. Cursor runs in Ask/print mode without `--force`. Both use your dedicated agent home, receive bounded source excerpts and an archive of recent titles, and have no blog API tools or publishing credentials. The worker validates returned article fields and source links before inserting a **new review draft**. Draft output is limited to 512 KiB and runtime to four minutes; feed ingestion is limited to 1 MiB and 20 seconds per feed, with a maximum of ten feeds. DNS addresses are checked and pinned, redirects are revalidated, and private/loopback/link-local destinations are rejected.

Run agents only in an account/container whose accessible files you are comfortable exposing to that coding agent. Read-only mode still permits reads. Authentication availability, CLI behavior, and usage limits depend on your actual Codex/Cursor plan. **Subscriptions do not provide an unlimited generation allowance.** This implementation does not pool subscriptions or bypass provider limits. A live paid-provider run is a separate acceptance step; automated tests use deterministic adapters and do not spend subscription usage.

Retries wait 15 then 30 minutes. A third failure is terminal; fix the source/provider configuration and queue a new job. A running job abandoned for 20 minutes can be reclaimed, and attempt fencing prevents the old worker from inserting a second result.

## Editorial boundaries

- Feed excerpts are research input, not evidence that the full linked page was read. Use feeds you trust and have permission to consume. Sources that lack enough information can produce a skipped/failed draft rather than fabricated detail.
- The local overlap check uses token frequency and shared five-word sequences, with an extra title check. It is **not an embeddings-based semantic check or a web-wide plagiarism scan**. It can miss paraphrases and flag legitimate shared terminology. The UI describes this limit. Reports compare working articles, which may differ from their live snapshots.
- Returned citations must be from the supplied feed material; that alone does not prove factual correctness. AI articles need human source verification and an original contribution. No automatic claim to personal testing or experience is allowed in the generation prompt.
- Existing articles are never automatically regenerated. To turn personal notes into an assisted draft, write them as a manual draft and use your coding assistant interactively; the unattended pipeline currently creates drafts from configured feeds.
- This release has one admin account. It does not include multi-author roles, newsletters, analytics, media uploads, embedding search, cross-posting, a full revision-history browser, or automatic web research beyond feeds.
- Approval binds the current content hash; any content edit cancels approval and scheduling. Publishing freezes a public snapshot. Published URLs are stable. A scheduled article edited afterward must be approved and scheduled again.

## Backup and restore

The studio's **Export your writing** downloads Markdown, article metadata (including public snapshots), publication settings, and niches. It is portable content export, not a full database restore file. It excludes authentication secrets.

For a full consistent backup, use SQLite's online backup API through the CLI:

```sh
# With the local app environment loaded:
.venv/bin/python -m blog backup --output var/backups/blog-2026-11-30.sqlite3
# Or against the running container's database:
docker compose exec web python -m blog backup --output /app/var/backups/blog-2026-11-30.sqlite3
```

Use a new filename each time. Store the backup and a separately protected copy of `.env` outside the machine. Copying only `blog.sqlite3` while WAL is active is not a reliable backup.

To restore, stop **every** publisher/AI worker and web process using that database, save the current `var/` directory, replace the database with a verified online-backup file, and remove only the old database's `-wal` and `-shm` sidecars. Keep the runtime UID/GID and data-directory permissions correct. Start the app, check `/health`, sign in, and verify an article and a draft before reopening access. A database restore also restores scheduled posts and jobs; review their state before starting workers.

To reset the admin password, stop the app, generate a new Werkzeug password hash using a local `getpass` prompt, and update `ADMIN_PASSWORD_HASH` in the restricted `.env`. Rotate `APP_SECRET` at the same time to invalidate all old signed sessions, then restart all app/worker processes.

## Validation

```sh
.venv/bin/python -m pip check
.venv/bin/python -m unittest discover -s tests -v
npm ci
npm run check:js
npx playwright install --with-deps chromium
npm run test:browser
docker build -t personal-blog:local .
```

Browser tests start a disposable fixture database on port 8787 and cover public reading/search plus writing, previewing, approving, publishing, and private revisions on desktop and mobile. They also exercise all studio views and check page overflow and JavaScript errors. Backend tests cover authentication/CSRF, rate limiting, safe rendering, approval/scheduling, archive privacy, concurrency, feed safety, citations, queue ownership, retries, and generation that never overwrites human work.

GitHub Actions runs image/backend checks and desktop/mobile browser tests on the `candl-ph` **public-builds** group. Every CI job requires `[self-hosted, Linux, X64, docker, public-builds]`, so those jobs use the Candl public-builds runners rather than a GitHub-hosted runner. The repository must be allowed in that runner group. The Deploy job uses the same **public-builds** group with `[self-hosted, Linux, X64, docker, public-builds, homelab1]`, so it runs on homelab1 where CI stores the validated image. Keep this public repository in the group's selected-repository allowlist and retain the `public-builds` and `homelab1` labels when re-registering these runners. The **Default** group blocks public repositories, so targeting it leaves deployments queued even when its runners are online.

The production image runs the backend tests on Python 3.13. Browser validation runs in the matching Playwright image against a disposable fixture container on a randomly allocated loopback port. Checkouts are mounted at their actual host-visible path, and the browser process uses the runner's UID/GID so subsequent jobs can clean up normally. The application images are tagged and labelled with the full validated commit SHA; the public-builds runners and the Deploy runner must share one Docker daemon, so jobs can use that exact image without a registry.

## Homelab production deployment (9106)

The production configuration is **separate from the local `.env`/bind-mount setup** above. `compose.production.yaml` runs the journal and publisher on homelab1 at **http://192.168.1.99:9106**, with port 9106 published on all IPv4 host interfaces (`0.0.0.0`). This preserves LAN access and lets the Cloudflare tunnel connect through the Docker gateway at **http://172.17.0.1:9106**. Keep the `blog.christiquis.pw` tunnel service URL pointed at that Docker gateway address. `BLOG_BIND_ADDRESS` can override the binding; `BLOG_SITE_URL` is independently configurable and defaults to the LAN URL used by deployment verification. Ports 9101–9105 are assigned to other apps (including the bstclips reservation on 9104); 9110 is already assigned to StreamKeep.

The workflow deploys **after both validation jobs succeed** on pushes to `main`. Pull requests never deploy. An authorized maintainer can explicitly select a revision and deploy it using the existing CI workflow's manual trigger:

```sh
gh workflow run ci.yml --repo candl-ph/personal-blog --ref <reviewed-branch-or-tag> -f deploy=true
```

The manual path permits the initial deployment before merging the deployment configuration PR. It does not merge that PR or bypass any tests. Production deployments share a concurrency group and are not canceled midway by a newer run.

`scripts/deploy.sh` refuses images whose commit label differs from their full-SHA tag. It checks the port on the first deployment, preserves runtime secrets, makes an online database backup before subsequent updates, starts both services, verifies the running image ID, checks the publisher heartbeat, and tests the public health/page plus the private studio/login boundary. A failed update attempts to restart the previous image without restoring or deleting user data. Review the saved backup separately before any database rollback.

Persistent, explicitly named Docker volumes survive runner cleanup and Compose recreation:

| Volume | Contents |
| --- | --- |
| `personal-blog-data` | SQLite database, WAL files, and pre-update backups |
| `personal-blog-config` | Session secret, admin password hash, and the initial admin password |

The first deployment creates random credentials inside the configuration volume with mode 600 under UID 10001. No secret values are logged, stored in Git, or passed as workflow arguments. Application configuration accepts `APP_SECRET_FILE` and `ADMIN_PASSWORD_HASH_FILE` to read those files. Subsequent deployments preserve them. Do not run `docker compose down --volumes` on production.

**Get the initial studio password locally on homelab1** (this command intentionally displays it only in your terminal):

```sh
docker exec personal-blog-web-1 cat /run/blog-config/initial-admin-password
```

Sign in at **https://blog.christiquis.pw/studio** with username **bst** and your configured password. Set `BLOG_ADMIN_USERNAME` when deploying to override the production username. For password rotation, replace `admin-password-hash` and `app-secret` securely inside the config volume, remove the obsolete `initial-admin-password` file, and recreate both services. The bootstrap never overwrites existing credentials; the HTTP verifier skips its initial-password login probe after that password is removed/rotated, while still checking public health and anonymous access protection.

For local operations from a checkout of the deployed revision, set `BLOG_IMAGE=personal-blog:<full-deployed-SHA>` before using `docker compose -f compose.production.yaml ...`. For a consistent production backup:

```sh
docker exec personal-blog-web-1 python -m blog backup --output /app/var/backups/manual-2026-11-30.sqlite3
```

Copy backups and separately encrypted configuration-volume backups off-host. Restore requires stopping both services and every additional worker, retaining the existing data volume, replacing the database from a verified online backup, and handling its old WAL/SHM files as described above. Never delete a volume to roll back an application image.

AI generation is still disabled in production. This deploy runs the scheduled-post publisher, which reports a database heartbeat every 30 seconds. Provider authentication and trusted feeds are a separate setup step. To expose a public HTTPS domain later, set the production `BLOG_SITE_URL`, `BLOG_COOKIE_SECURE=true`, and reverse-proxy configuration together; the initial LAN address deliberately uses HTTP without Secure-only cookies.

A passing PR, merge, deployment workflow success, live domain health, and authenticated AI generation remain separate delivery states.
