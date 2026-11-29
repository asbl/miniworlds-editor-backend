# miniworlds-editor-backend

Optional classroom storage for [miniworlds-editor](https://github.com/asbl/miniworlds-editor).
The editor works as a static application without cloning, installing or running this repository.
The [miniworlds engine](https://github.com/asbl/miniworlds) is released independently on PyPI.

This repository owns project codes, optional passwords, courses, tasks, submissions,
media, server-side Git history, publication, backups and teacher/admin dashboards.
All pupil editing and execution use **https://editor.opencoding.de**.
There is no Python engine source, wheel build, pupil editor or Pyodide runtime here.

## Local development

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt pytest
# Configure a persistent SECRET_KEY and optional ADMIN_EMAIL / ADMIN_PASSWORD in the environment.
EDITOR_URL=http://localhost:5173 FRONTEND_ORIGINS=http://localhost:5173 \
  uvicorn app.main:create_app --factory --port 8000
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q
```

`SECRET_KEY` is required and must be kept with the backups. No credentials are tracked.
Teacher/admin pages remain on the backend origin. Pupil Bearer tokens remain in the editor tab;
the editor never sends teacher cookies. `/play` redirects to the configured `EDITOR_URL`.
Old tab-local unsaved drafts can be exported at `/recover` (linked from the editor code dialog); they are never deleted or sent with access tokens.
The API names `/api/claim` and `/api/play/*` stay unchanged, as do the database and storage formats.

Teacher, submitted-version and public previews embed the real editor with `?embed=1`.
Only a checked snapshot of project files is sent by `postMessage`, to the exact editor origin.
The frontend must declare `read-only-preview` before receiving files. Teacher cookies and tokens
are never transferred. Configure the backend origin in the editor's `embedOrigins` and CSP
`frame-ancestors`; configure `EDITOR_URL` and `FRONTEND_ORIGINS` on the backend.

## Rate limits and passwords

A whole school often shares one IP address. Only failed attempts are limited per IP (300 unknown
codes per minute), a valid code is never refused because of the IP, and wrong project passwords
are counted per code. The compose file trusts `X-Forwarded-For` from private networks only
(`FORWARDED_ALLOW_IPS`). With rootless Docker the proxy may still see one address for everybody;
the limits are chosen so that this does not block lessons.

Teachers and admins change their password on their dashboard. For a forgotten teacher password,
the admin creates a one-time code (valid 24 hours) which is redeemed at `/teacher/reset`.

Git remotes (push/pull) have been removed. Starting this release drops the stored remote tokens;
the backup taken by the rollout still contains them.

## API keys for AI tools

Teachers create a key in the *KI-Zugang* tab of their dashboard: a label, the scopes it may
use, and an expiry date (required, at most `API_KEY_MAX_DAYS`, 90 days by default). The key is
shown once and can be revoked at any time. Managing keys, changing the password and the own
data export always stay with the signed-in browser session — a key can never create another key.

Scopes: `read` (projects, courses, tasks, submissions, downloads), `codes` (read the pupils'
access codes in plain text — each code opens one pupil project), `projects` (create, change,
delete courses, projects, templates and codes), `tasks` (tasks, assignments and reviews),
`shares` (publication and gallery). A call without the matching scope is refused, and endpoints
without an assigned scope (for example `/api/teacher/export`) stay closed to keys. Bulk exports
of all access codes (`projects.xlsx`, `projects.csv`) are only available in the signed-in session.
Tools do not need compatibility headers; the key alone is enough.

Tools send the key in the `Authorization` header:

```sh
curl -H "Authorization: Bearer mwkey_…" -H "Content-Type: application/json" \
  -d '{"count":5,"course_id":3}' https://backend.editor.opencoding.de/api/teacher/projects
```

Every action appears in the teacher's own audit trail (`api_key_created`, `api_key_revoked`) and
carries the key's number, so tool actions stay distinguishable from human ones. Keys are hashed
with the server secret, so a database dump alone cannot verify a guessed key, and each key is
limited to `API_KEY_RATE_PER_MINUTE` requests (120 per minute) for its own protection.

Admins see how many keys a teacher account has and can revoke all of them at once from the
teacher list — useful if a key leaked. Deleting a teacher account removes its keys with it.
Expired keys stay in the list marked *abgelaufen* for `API_KEY_RETENTION_DAYS` (30 days) so the
teacher can see what ran out; the maintenance job then deletes them (`api_keys_purged`).
## Sharing examples and tasks publicly

A teacher publishes one of their own projects as a public example with one click
("Als Beispiel öffentlich teilen" in the project's menu): the teacher confirms the rights
declaration, optionally picks a slug, and the current state is frozen as a snapshot
(save + media + licenses). The result is the public page `/p/<slug>` and the runnable
preview `/player?public=<slug>` — these are the stable links to list next to the examples
on GitHub. Revoking in the "Freigaben" tab deactivates the link (404). Student projects
keep the two-step flow (student requests sharing, teacher approves) for minor protection.

With the option "publish assigned tasks" the tasks assigned to that project are published
to the task gallery in the same step; each task page `/t/<slug>` links back to the example
(`example_slug`), so example and task list can be added to GitHub together. Other teachers
can copy published tasks from the gallery. Media licenses are frozen into the snapshot and
the ZIP export (`licenses.json`).

For a class, a one-time template code (`access_mode=template_once`) creates an own copy of
the example project — including its assigned tasks — when redeemed at `/api/claim`.

Teachers can also publish straight from the editor: the editor menu "Als Beispiel in die
Galerie stellen" opens `/teacher/offer` in a popup. That page checks the teacher session
cookie and confirms the role to the editor via `postMessage` (`ready`/`offer` handshake,
origins limited to `EDITOR_URL`/`FRONTEND_ORIGINS`); the editor then sends the current
project files, and the popup creates project + task via `POST /api/teacher/offers` and
optionally publishes both (`/p/<slug>`, `/t/<slug>`). The editor itself never receives
teacher cookies or tokens.

## Compatibility and updates

`GET /api/compatibility` reports API ranges, required frontend capabilities and the built revision.
The frontend publishes `/compatibility.json` and sends `X-Miniworlds-API: 1` with requests.
Unsupported versions receive HTTP 426 before any database write. Compatible updates can be
released independently. A breaking protocol change must change the declared ranges and provide
an overlap/migration period; a newer commit alone does not imply a required counterpart update.

```sh
python scripts/check_compatibility.py \
  --frontend https://editor.opencoding.de/compatibility.json \
  --backend https://backend.editor.opencoding.de/api/compatibility
```

The checker exits nonzero and names the component requiring an update. Both repositories run
real cross-origin editor/backend tests on pushes/PRs and daily against the other repository's
`main`. Workflow dispatch accepts a tag or exact commit to test a planned release pair.
No cross-repository write token or mandatory backend clone is needed for normal editor use.

## Deployment and migration

### Deploy through GitHub (production)

From any computer, without SSH access: *Actions → Deploy → Run workflow* on `main`, or `gh workflow run deploy.yml`.
The workflow runs the tests and the compatibility check, then asks the server to deploy this commit. The server fetches
it from the public repository (only commits on `main` are accepted), builds the image, makes a verified backup, switches
`compose.json` to the new image and goes back to the previous one if it does not become healthy
(`compose.previous.json` is kept). Other changes to `deploy/compose.yml` are not applied to the server.

Setup (once): install `deploy/server/receive-backend.py` root-owned in `/usr/local/lib/miniworlds-deploy/`; give a dedicated
user the public key with
`restrict,command="sudo -n -H -u <docker user> /usr/local/lib/miniworlds-deploy/receive-backend.py <project folder> https://github.com/asbl/miniworlds-editor-backend.git"`,
a sudo rule for exactly that command and, if `AllowUsers` is set, an entry there. In the GitHub environment `production`
(branch `main` only) set `DEPLOY_SSH_KEY`, `DEPLOY_USER`, `DEPLOY_HOST`, `DEPLOY_PORT` and `DEPLOY_KNOWN_HOSTS`.

### By hand over SSH (hosts with `release.env`/`compose.yml`)

```sh
docker build -t miniworlds-backend:tested .
DEPLOY_TARGET=user@host:/existing/backend/path scripts/deploy.sh
```

The Docker build needs only this checkout and does not download/build miniworlds. Runtime
execution and engine version selection belong to the frontend. The image runs as UID 10001.
`deploy/compose.yml` keeps the existing `miniworlds-backend` container and volume names
`miniworlds-backend-data` / `miniworlds-backend-backups`. Keep `backend.env`, `SECRET_KEY`,
database/media/Git storage, backup timer location, domain, CORS origins and TLS settings.
Do not create new volumes or reset credentials for the repository migration.

The deployment helper checks frontend compatibility, requires a committed release, builds a
revision-labelled image, and invokes `scripts/rollout.sh` on the existing host. The rollout first
creates and verifies a backup with the old image, retains the previous Compose configuration and
image reference, then starts the new image and checks its API. A failure restores the old
configuration. `BACKEND_RUNTIME` in the existing release environment remains supported.
For a coordinated first rollout, `FRONTEND_MANIFEST=/path/to/tested/frontend/compatibility.json`
checks the planned frontend artifact; deploy the backend first and the frontend immediately after,
then check both live manifests. Older preview frontends are refused rather than shown editable.

Rollback: restore `release.previous.env` and `compose.previous.yml` and run Compose again.
Backups: `docker compose --env-file release.env -f compose.yml run --rm backup`.
The existing systemd timer in `deploy/` continues to use `~/projects/miniworlds-backend`.

## Origin

Extracted with `git subtree split --prefix=backend` from `asbl/miniworlds`, source commit
`32ec5c0d983c463f1bfe3be7be40451aebd06928`. The six original backend commits and their authors
are retained in this repository. No existing repository history was rewritten.
