# personal-blog · Ghost on homelab1

Self-hosted [Ghost](https://ghost.org) (open-source CMS) for **Chris Tiquis**, published at **https://blog.christiquis.pw**. The Cloudflare tunnel already sends that hostname to homelab1 port **9106**. This repository is the Compose config, CI, and Hashnode import tooling — not a custom web app.

The previous Flask CMS (**Fieldnotes**) lives in [`legacy/fieldnotes/`](legacy/fieldnotes/README.md) so the old code stays recoverable. Ghost uses **new** named volumes. Deploy does **not** mount or delete Fieldnotes volumes `personal-blog-data` and `personal-blog-config`.

## Stack

- Official `ghost:6-alpine` (current Ghost 6 stable line)
- Production MySQL: shared instance on Docker network `shared-db` (host `mysql`, port 3306, database `ghost`). Credentials come from `/home/bst/infra/personal-blog/ghost-db.env` on homelab1 — not from git.
- Ghost content: Docker volume `personal-blog-ghost-content`
- Public URL used by Ghost: `https://blog.christiquis.pw`
- Public post URLs: `https://blog.christiquis.pw/{slug}/`

Mail is optional. Do not set `MAIL_*` until you have SMTP; Ghost will still serve the site.

## Local setup

```sh
cp .env.example .env
chmod 600 .env
# replace the MYSQL_* placeholders
docker compose up -d
```

Open [http://localhost:2368/ghost](http://localhost:2368/ghost) and create the first staff owner (this is a one-time Ghost setup wizard). The production bind is `0.0.0.0:9106`; local Compose binds `127.0.0.1:2368`.

To enable SMTP locally or in production, set `MAIL_HOST` and `MAIL_FROM` (see `.env.example`) and start Compose with the overlay:

```sh
docker compose -f compose.yaml -f compose.mail.yaml up -d
```

Production deploy enables the same overlay automatically when `MAIL_HOST` is present in the runner environment.

On homelab1 the **Deploy** workflow supplies these from GitHub settings (Settings → Secrets and variables → Actions):

| Setting | Where | Production value |
| --- | --- | --- |
| `MAIL_HOST` | repository variable | `smtp-relay.brevo.com` |
| `MAIL_PORT` | repository variable | `587` |
| `MAIL_FROM` | repository variable | `christiquis <ghost@christiquis.pw>` |
| `MAIL_USER` | repository secret | Brevo SMTP login |
| `MAIL_PASS` | repository secret | Brevo SMTP key |

Port 587 uses STARTTLS, so `MAIL_SECURE` stays at its default `false` (only port 465 needs `true`). Brevo needs both the SMTP login and the SMTP key, so if `MAIL_HOST` is set but `MAIL_USER` or `MAIL_PASS` is empty, deploy prints a warning (never the values) and Ghost email will fail. `scripts/deploy.sh` sources `/home/bst/infra/personal-blog/ghost-db.env` after the workflow sets these, so a `MAIL_*` entry in that file would override the GitHub value.

## Production (homelab1, port 9106)

CI on **public-builds** validates Compose and the importer. After a green `main` build, **Deploy** runs on the homelab1-labelled public-builds runner (`scripts/deploy.sh`):

1. Refuses `--volumes` and prints that Fieldnotes volumes are kept.
2. Loads `/home/bst/infra/personal-blog/ghost-db.env` (must exist and be readable by the Deploy runner user, typically mode 640). If the file is missing, prints `id` and parent-directory `ls` and exits unless `MYSQL_HOST` and `MYSQL_PASSWORD` are already in the runner environment.
3. Stops Fieldnotes containers `personal-blog-web-1` and `personal-blog-publisher-1` if they still hold port 9106. It does **not** `docker volume rm` and does **not** `compose down --volumes`.
4. Stops leftover bundled `personal-blog-db-1` if present. The old volume `personal-blog-ghost-mysql` is **not** deleted.
5. Queries the shared `ghost` database. If it looks half-initialized (tables present but knex lock held, or schema incomplete), deploy **exits** and asks an operator to reset that database. It does not `DROP` it.
6. `docker compose -f compose.production.yaml up -d` for Ghost on the `shared-db` network, then waits up to `GHOST_BOOT_TIMEOUT` seconds (default 1200) while logs show `Creating table` / migrations or the container is still starting. Fails only on crash/exit or that timeout.
7. Checks `http://127.0.0.1:9106/ghost/` and `/`.
8. On failure, stops Ghost (`restart=no`), reconnects Fieldnotes to `personal-blog_default`, publishes 9106, and requires `http://127.0.0.1:9106/` to return HTTP 200. If Fieldnotes does not come back, rollback fails loudly.

Pull requests never deploy. Manual deploy of a reviewed revision:

```sh
gh workflow run deploy.yml --repo candl-ph/personal-blog --ref <reviewed-branch-or-tag> -f deploy=true
```

Do not run `docker compose down --volumes` on this project.

### First-run admin

1. Visit **https://blog.christiquis.pw/ghost** (or `http://192.168.1.99:9106/ghost` on LAN).
2. Complete Ghost’s create-owner form (name, email, password, site title).
3. Sign in. This account is the only staff user until you invite others.

### Admin API integration key

Needed for the Hashnode importer and for Cursor/Codex/agents posting drafts.

1. In Ghost Admin: **Settings → Integrations**.
2. **Add custom integration** (name it e.g. `hashnode-import` or `cursor`).
3. Copy the **Admin API Key** (`id:hexsecret`). Treat it like a password.
4. Use it only as `GHOST_ADMIN_API_KEY` in your shell. Never commit it.

The Content API key is read-only for public posts; agents that **create** drafts need the Admin API key.

## Import Hashnode posts as drafts

The importer never publishes. It creates Ghost **drafts**, keeps title/slug/original date/tags, converts Markdown to HTML (`?source=html` so Ghost stores Lexical), and records the Hashnode URL as `canonical_url`. Re-runs skip slugs that already exist.

Posts are **not** vendored in git. Either pass a checkout of the private Hashnode backup (`christiantiquis/christiquis-blog`, CUID-named `.md` files at the repo root) or omit `--source` to pull Markdown from the public Hashnode GraphQL API for `christiquis.hashnode.dev`.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
export GHOST_URL=https://blog.christiquis.pw
export GHOST_ADMIN_API_KEY='id:hexsecret'

# Public API (no private repo needed):
.venv/bin/python -m scripts.import_hashnode

# Or a local folder of Hashnode-frontmatter Markdown files:
.venv/bin/python -m scripts.import_hashnode --source /path/to/christiquis-blog
```

Then in Ghost Admin → Posts, review each draft and publish only what should go live. Public URLs will be `https://blog.christiquis.pw/{slug}/` (same slugs as Hashnode, with Ghost’s trailing slash). That is the mapping for later Hashnode redirects.

Hashnode tags become Ghost tags. Known tags also get a broader label (React, JavaScript, Interview practice, Node.js, APIs, DevOps, AWS, Raspberry Pi, Learning).

## Agents posting via the Admin API

Cursor, Codex, or any script can create a **draft** the same way the importer does.

1. Create a dedicated custom integration (separate from the importer if you want to revoke it independently).
2. Base URL: `https://blog.christiquis.pw` (no path).
3. Mint a short-lived JWT from the Admin API key:

```text
HS256, aud=/admin/, kid=<key id>, secret=unhex(<key secret>), iat/exp in seconds
Authorization: Ghost <jwt>
```

4. `POST https://blog.christiquis.pw/ghost/api/admin/posts/?source=html` with JSON:

```json
{
  "posts": [
    {
      "title": "Working title",
      "slug": "working-title",
      "status": "draft",
      "html": "<p>Markdown converted to HTML, or HTML written directly.</p>",
      "tags": [{ "name": "Notes" }]
    }
  ]
}
```

Always send `"status": "draft"` unless a human has asked to publish. List existing slugs with `GET /ghost/api/admin/posts/?fields=slug&limit=100` so you do not overwrite. Do not put the Admin API key in repo files, agent transcripts, or CI logs.

## Backups

| Volume / data | What it is |
| --- | --- |
| Shared MySQL `ghost` database | Posts, members, settings (homelab1 `shared-db` network) |
| `personal-blog-ghost-content` | Images, themes, settings files |
| `personal-blog-ghost-mysql` | **Unused leftover** from the bundled MySQL; keep as backup, do not `volume rm` |
| `personal-blog-data` | **Fieldnotes SQLite (backup, unused by Ghost)** |
| `personal-blog-config` | **Fieldnotes app secrets (backup)** |

Copy Ghost content volumes and a `mysqldump` of the shared `ghost` database off-host. Dump from a client on `shared-db` using the `ghost` user (that user can only see the `ghost` database).

Ghost Admin → **Settings → Labs → Export** is a content-only JSON export, useful but not a full disaster-recovery image.

## Validation

```sh
bash -n scripts/deploy.sh
MYSQL_HOST=mysql MYSQL_PASSWORD=ci docker compose -f compose.production.yaml config --quiet
python3 -m pip install -r requirements.txt
python3 -m unittest discover -s tests -v
```

GitHub Actions runs those checks on `candl-ph` **public-builds**. Deploy stays on the homelab1-capable runner and is a separate workflow.

A passing PR, merge, and Deploy workflow success remain separate from owner signup and the Hashnode import. This repository does not restart production Docker until a maintainer merges and Deploy runs.
