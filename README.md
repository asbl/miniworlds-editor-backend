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
The API names `/api/claim` and `/api/play/*` stay unchanged.

The teacher dashboard distinguishes pupil projects and teacher examples. A pupil workspace has a
stable pseudonym such as `BlauFuchs042`, shared by its projects and kept when a code is replaced.
Teachers can download a new batch of personal project codes or single-use copy codes as an Excel
name-mapping sheet or editable Word access cards. The dashboard reads completed name mappings
locally in the browser tab. Teacher examples have no class or pupil pseudonym.

The project list is sorted by the last save and shows that time relative (*vor 5 Min.*, *nie
gespeichert*), with the exact timestamp in the tooltip. *Klassenzettel* opens
`GET /teacher/zettel?course_id=<id|none|all>`, a printable sheet with pseudonym, access code and QR
code per pupil project and a blank line for the name, which stays in the browser. Teacher examples
and deleted pupil codes never appear on it. The dashboard's tabs are addressed by `#` in the URL,
so reloading and the back button keep the current area.

The project's row menu opens *Aktivität*: a contribution calendar of the last twelve months, one
field per day, coloured by the saves of that day (the changed source lines appear in the tooltip).
Its actions are grouped by purpose (*Zugang*, *Verlauf*, *Projekt*, *Öffentlich*), and
*Projekt löschen* stands alone at the end.
It reads the server-side git history (`GET /api/teacher/projects/{id}/activity`, API-key scope
`read`), so days without a commit stay empty and every save is a visible square. `days` counts
`Europe/Berlin` calendar days including today (7–730, dialog: 371 = the 53 drawn weeks); `tzdata`
is a dependency because slim images ship no `/usr/share/zoneinfo`, and a missing database falls
back to MEZ instead of stopping the backend. A failing or timed-out `git log` answers
`"available": false`, so the dialog can say *not readable* rather than *nothing saved*.

## Moodle-Link (LTI)

A teacher can create a **reusable** template code (`POST /api/teacher/projects` with
`access_mode: "moodle_link"`). The code goes into the custom parameters of an external-tool activity; the
LTI service (see `docs/lti.md` in `miniworlds-editor`) turns each launch into a pseudonymous assertion,
and `POST /api/play/lti-bind` exchanges it: a known pseudonym opens the existing project, a new one gets
a copy. Without `template_project_id` the link starts every pupil with an empty project in the class
given by `course_id` (or without a class). Answers are identical to `/api/claim`, so the editor follows
the same path. The external
LTI identifier is stored as a hash and the pupil workspace receives its own generated pseudonym.
Requires `LTI_BRIDGE_SECRET`, shared **only**
with the LTI service; without it the route answers 503. Capability: `lti-bind`.

Teacher, submitted-version and public previews embed the real editor with `?embed=1`.
Only a checked snapshot of project files is sent by `postMessage`, to the exact editor origin.
The frontend must declare `read-only-preview` (teacher and submission previews) or
`gallery-player` (public gallery player) before receiving files. Both are required frontend
capabilities in `app/compatibility.json`, so the editor has to be deployed first. Teacher cookies
and tokens are never transferred. Configure the backend origin in the editor's `embedOrigins` and CSP
`frame-ancestors`; configure `EDITOR_URL` and `FRONTEND_ORIGINS` on the backend.

## Classroom plugin

The backend can be installed in a [Classroom](https://github.com/asbl/classroom_core) server's
plugin marketplace (protocol `classroom.plugin/1`, see `docs/plugins.md` there). Without
`CLASSROOM_PLUGIN_TOKEN` none of the addresses below exist (404).

| Variable | Meaning |
|---|---|
| `CLASSROOM_PLUGIN_TOKEN` | random secret, at least 32 characters (`openssl rand -hex 32`) |
| `CLASSROOM_PLUGIN_TEACHERS` | `classroom-user=teacher@school.de`, comma separated |

Set both in `backend.env`, restart, then a Classroom admin enters
`<BASE_URL>/.well-known/classroom-plugin.json` and the token under `/classroom/plugins`.

* **Öffnen** leads pupils to `<BASE_URL>/play`, which redirects to the editor.
* **Starten** gives a signed-in Classroom teacher a single-use link (60 seconds). A teacher listed
  in `CLASSROOM_PLUGIN_TEACHERS` arrives signed in on the teacher dashboard; everyone else sees the
  normal login. Admin accounts can never be reached this way.
* The status shows only the number of classes and projects.

The token allows the Classroom server to sign in as every listed teacher, so list only accounts
whose owners use that Classroom, and rotate the token if the Classroom server is compromised.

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

Teachers create a key on the *Konto* page (`/teacher/konto`): a label, the scopes it may
use, and an expiry date (required, at most `API_KEY_MAX_DAYS`, 90 days by default). The key is
shown once and can be revoked at any time. Managing keys, changing the password and the own
data export always stay with the signed-in browser session — a key can never create another key.
The same page holds the password form and the last 100 audit entries of the account, so the
classroom dashboard keeps only classes, tasks, shares and the gallery (`teacher.js` and
`konto.js` are separate scripts).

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

## Launch page and gallery subdomain

`miniworlds.opencoding.de` serves a launch page with links to the editor, gallery, documentation
(`DOCS_URL`), GitHub repository and teacher area. `GET /` on the backend host (`BASE_URL`)
redirects to the launch host (`LAUNCH_HOST`). On the gallery hosts
`GET /` shows the gallery directly (no redirect to the editor); the canonical host comes from
`GALLERY_URL`, aliases are listed in `GALLERY_HOST_ALIASES` (default
`gallerie.miniworlds.opencoding.de`). The canonical host serves the public gallery at `/gallery` plus
`GET /api/gallery` (search, category/source filters, sort, pagination; published entries only,
`Cache-Control: public, max-age=60`). All hosts are routed to the same container via Traefik
labels in `deploy/compose.yml` — add the DNS records (`miniworlds`, `gallery`, `gallerie` under
`miniworlds.opencoding.de`) to the same server.

Gallery entries (`gallery_entries`) reference either a frozen snapshot (student share approved by
a teacher via `POST /api/teacher/share-requests/{id}/feature`, shown with an alias only — revoking
the share hides the entry) or a GitHub example. GitHub examples come in two modes: `link` (only the
repo link is shown) or `import` (default: shallow clone, converted into the editor project format,
frozen as a snapshot — playable at `/player?public=<slug>`, licensed media frozen with it). Player
links (`player_url` in the gallery API, `/p/<slug>`, `/t/<slug>`) are absolute on `BASE_URL` and open
in a new tab: the editor only allows `frame-ancestors` from the backend host, so `/player` on a
gallery host 307-redirects to `BASE_URL`. Repo
URLs must be `https://github.com/<owner>/<repo>` with the owner on `GALLERY_REPO_ALLOWLIST`
(default `asbl/`); `file://` is only accepted with `GALLERY_ALLOW_FILE_URLS=1` (tests). Limits:
`GALLERY_MAX_FILES`, `GALLERY_MAX_TOTAL_BYTES`, `GALLERY_CLONE_TIMEOUT`,
`GALLERY_IMPORTS_PER_HOUR` per teacher; symlinks in the repo are rejected. `POST …/refresh`
re-imports the current HEAD and answers with the changed-file diff; the pinned `commit_sha` is
stored per entry.

Gallery cards use the teacher's own upload (`POST …/cover`, image magic-byte checked,
`GALLERY_COVER_MAX_BYTES`), a screenshot of the running program (`POST …/screenshot`, PNG; dropped
when a refresh changes files), the repository's `cover.png`, or the first snapshot image as a fallback,
in that order. The backend never runs gallery
code itself: `scripts/gallery_screenshots.py` runs it in a sandboxed browser on a trusted machine
(e.g. as a cron job) and uploads the image.

```bash
pip install playwright && playwright install chromium
MINIWORLDS_API_KEY=… python scripts/gallery_screenshots.py https://miniworlds.opencoding.de
```

It handles the key owner's playable entries without cover or screenshot (`--force` redoes
screenshots). The card text is `short_description` (editable, `PATCH`); if empty it is derived from
the description or README plus the detected keyboard/mouse controls.

The catalog for one-click imports is `gallery.json` in the meta repository
`asbl/miniworlds_gallery` (`GALLERY_CATALOG_URL`). The release workflow in
`asbl/miniworlds_examples` mirrors the example directories to the corresponding GitHub
repositories, updates the submodule pins and writes `gallery.json`. Teachers pick entries from the catalog (`GET /api/teacher/gallery-entries/catalog`,
`POST …/from-catalog`) or paste any allowed repo URL. `scripts/backfill_gallery.py` creates hidden
entries for pre-existing active snapshots. Teacher endpoints live under
`/api/teacher/gallery-entries` and need the `shares` API-key scope; admins moderate under
`/api/admin/gallery-entries`. Public reports (`POST /api/gallery/{slug}/report`) are rate limited
and land in the audit log. Each published snapshot in the gallery offers "Starten" (the player)
and "Bearbeiten": the latter links to the standalone editor with `?zip=/api/public/<slug>/zip&name=…`,
so the example is imported as a local, editable project there. `GET /api/public/{slug}/zip` is
public, CORS-enabled for the configured editor origins and rate limited per IP; link-only entries
have no snapshot and therefore no play/edit buttons.

Processing shares a single source repository. Each catalog entry selects one sketch with
`repo_path` and is shown under both Processing and Objects First. A complete bulk import
hides the previous collection entry owned by the importing teacher once its replacement
sketches are published. Imported projects use `cover.png` when provided, and
Processing sketches import the matching image from `covers/`.

### Published style comparisons

`GET /api/gallery/compare/flappy` returns the editorial questions and the two approved
Python excerpts per question (`file`, one-based `line`, `code`). Run the catalog sync
for both entries even when their commits are unchanged. Each entry stores the same
pair definition and both pins in `catalog_data`. A partial sync, hidden or revoked
partner, mismatched source or ambiguous anchor returns 404. Responses are not cached.
Only frozen snapshot files are parsed; no code runs and no client path is accepted.

### Catalog sync and editor tasks

After deploying the backend and releasing the examples, use **Galerie → Katalog abgleichen**
as the original publisher. `POST /api/teacher/gallery-entries/from-catalog-all` with
`{"preview":true}` returns a read-only plan and a revision. Submit `{"revision":"…"}` to
apply it; HTTP 409 means the plan is stale. Without either field the API remains create-only.
The sync uses catalog commits, not the current branch head. The separate Refresh action
still follows HEAD. Each successful import is committed separately; retry partial failures
with a new preview. The normal per-teacher import limit applies.

`catalog_data` stores the last imported metadata. Sync updates fields that still match
that baseline. Legacy entries are only adopted when their repository, path, owner, slug,
category and generated placeholder match. Custom short descriptions, cover uploads,
moderation, sort order and featured flags are not replaced. Hidden, unrelated, link-only
and community entries are skipped; removing an item from the catalog does not delete it.

`GET /api/gallery?discover=true` adds curated groups and topics. `level`, `topic`,
`kind` and `control` combine with the existing search parameters. Tasks appear only
in the editor, not in the gallery or player. To supply tasks, include a root-level
`miniworlds.json` such as `{"journal":[],"tasks":["Ändere die Farbe."],"tasksDone":{}}`.
Editor ZIPs preserve the example's own metadata; old catalog fields (`challenges`,
`trail`, `step`) are ignored and never turned into tasks.

## Datenbank und Sperren

Die komplette Backend-Datenbank ist eine einzelne dateibasierte SQLite-Datenbank
(`DATABASE_URL`, in Produktion `sqlite:////data/app.db`); Medien und Git-Verläufe
liegen daneben im Dateisystem. SQLite läuft im WAL-Modus mit `busy_timeout` und
`synchronous=NORMAL` — ein fsync beim Checkpoint statt bei jedem Commit; ein
Prozessabsturz bleibt damit konsistent, nur ein Stromausfall kann den letzten
Commit kosten, und der aktuelle Stand liegt zusätzlich im Git-Verlauf des Projekts.
Der Verbindungspool ist für eine Klasse ausgelegt (10 + 20), weil eine Anfrage ihre
Verbindung auch während des Git-Commits hält.
Die Hot-Path-Fremdschlüssel sind indiziert — auch in bestehenden Datenbanken über
die idempotenten Migrationen. Teacher-Listen, Klassenlisten und der Projektabruf
des Editors laden Projekte, Arbeitsbereiche, Abgaben und Versionen gebündelt statt
mit einer Query je Zeile.

Der globale Exklusiv-Lock bleibt Sicherungen, Wartung und klassenweiten Aktionen
vorbehalten. GitHub-Imports laufen unter einem eigenen Import-Lock (nur unter
shared Lock), und die Sicherung kopiert unter dem Lock nur Datenbank und Dateien;
Hashing, ZIP und Wiederherstellungsprüfung folgen danach. Uploads laufen im
Threadpool und blockieren den Eventloop nicht. Eine Anfrage, die auf eine Sperre
wartet, wartet höchstens `LOCK_TIMEOUT_SECONDS` (30 s) und antwortet danach mit
`503` und `Retry-After: 5` statt zu hängen; lesende Anfragen bleiben frei.

JS und CSS ändern sich nur mit einem Deployment. Das HTML verlinkt sie deshalb mit
der gebauten Revision (`BACKEND_REVISION`) als `?v=…`, und die Dateien dürfen ein
Jahr lang als `immutable` im Browser bleiben. Ohne Revision (lokale Entwicklung)
bleibt es beim bisherigen `no-cache`.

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
