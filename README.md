# central-deploy

**Centralized GitLab CI/CD templates and a protected deploy receiver.**

App repositories do not own deploy jobs or SSH keys. They only `include` a
deployment file from this project. Tests and image builds run in the **app**
pipeline (definitions owned by DevOps). Production deploys **trigger** this
project, where secrets live and host targeting is resolved from an allowlist.

| | |
|---|---|
| **CI platform** | GitLab CI/CD |
| **Deploy modes** | Docker Compose (primary), Ansible (optional) |
| **Stacks** | FastAPI, Django, generic Python, Node, Go, Laravel |
| **Security gates** | Gitleaks → Semgrep → Trivy (filesystem + image) |
| **License** | MIT |

---

## Table of contents

1. [Why this exists](#why-this-exists)
2. [Architecture](#architecture)
3. [Repository layout](#repository-layout)
4. [End-to-end CI/CD](#end-to-end-cicd)
5. [Security scanning](#security-scanning)
6. [Server compose files](#server-compose-files)
7. [Inventory and trust boundary](#inventory-and-trust-boundary)
8. [Access model and variables](#access-model-and-variables)
9. [Onboarding a new app](#onboarding-a-new-app)
10. [Rollback](#rollback)
11. [Versioning](#versioning)
12. [Customization checklist](#customization-checklist)
13. [Scripts reference](#scripts-reference)

---

## Why this exists

Typical per-repo CI copies SSH keys, hostnames, and compose files into every
application project. That spreads blast radius: any Maintainer on an app can
redeploy anywhere the key reaches, and “temporary” compose edits on servers
drift from Git.

**central-deploy** flips that model:

1. **One include** — the app `.gitlab-ci.yml` is a thin pointer into `deployments/`.
2. **DevOps-owned pipeline** — stages, scanners, build, and deploy triggers live here.
3. **Secrets stay central** — `SSH_PRIVATE_KEY`, registry pull credentials, and
   per-app host/user variables exist only on this project (or its group).
4. **Untrusted trigger payload** — apps may send image tag and env name; the
   receiver refuses anything not registered in inventory and re-resolves host,
   user, path, and allowed image prefix from central data only.

Developers push application code. They do not need Maintainer on
`central-deploy`.

---

## Architecture

### Hybrid model (high level)

```mermaid
flowchart TB
  subgraph Dev["Developer"]
    Push["git push / merge request"]
  end

  subgraph AppRepo["Application repository"]
    CI[".gitlab-ci.yml<br/>include deployments/&lt;app&gt;.yml only"]
  end

  subgraph Central["central-deploy"]
    Dep["deployments/&lt;app&gt;.yml"]
    Tpl["templates/<br/>stack + security + pipelines"]
    Inv["inventory/apps.tsv"]
    Cmp["compose/&lt;app&gt;.yml"]
    Rec["Receiver pipeline<br/>SSH_PRIVATE_KEY"]
  end

  subgraph Target["Target host"]
    Srv["/srv/&lt;app&gt;<br/>docker compose up"]
  end

  Push --> CI
  CI -.->|include| Dep
  Dep --> Tpl
  Tpl -->|unit tests + build + scan| Build["Container image<br/>registry"]
  Tpl -->|trigger pipeline| Rec
  Rec --> Inv
  Rec --> Cmp
  Rec -->|scp + ssh| Srv
  Build -.->|pull APP_IMAGE| Srv
```

### Trust boundary on deploy

Anything passed via the trigger token is treated as **untrusted**. Host, SSH
user, deploy path, and allowed image repository come only from central sources.

```mermaid
flowchart LR
  subgraph Untrusted["From app trigger"]
    A1["UPSTREAM_APP_NAME"]
    A2["UPSTREAM_IMAGE_TAG"]
    A3["DEPLOY_ENV"]
    A4["ENV_CONTENT optional"]
    A5["UPSTREAM_SHA"]
  end

  subgraph Trusted["Resolved only in central-deploy"]
    B1["inventory/apps.tsv<br/>app_key · registry_path · deploy_path"]
    B2["CI variables<br/>APP_KEY_ENV_HOST / _USER"]
    B3["compose/app.yml"]
    B4["SSH_PRIVATE_KEY"]
  end

  subgraph Gate["resolve-compose-target.sh"]
    G["Validate app name<br/>Validate image prefix<br/>Validate SHA<br/>Load host/user"]
  end

  Untrusted --> G
  Trusted --> G
  G --> Deploy["deploy.sh / scripts/apps/&lt;app&gt;.sh"]
```

---

## Repository layout

```
central-deploy/
├── templates/
│   ├── common/
│   │   ├── stages.yml              # security → test → build → scan → deploy
│   │   ├── docker-build.yml        # .build_docker_image helper
│   │   ├── deploy-trigger.yml      # .trigger_central_compose / _ansible
│   │   ├── compose-pipeline.yml    # build + trigger + rollback (compose)
│   │   ├── ansible-pipeline.yml    # build + trigger (ansible)
│   │   └── rollback.yml            # manual rollback job
│   ├── security/
│   │   ├── gitleaks.yml
│   │   ├── semgrep.yml
│   │   ├── semgrep-rules-payload.yml   # vendored rules (gzip+base64)
│   │   └── trivy.yml
│   ├── python/                     # fastapi.yml, django.yml, service.yml
│   ├── node/default.yml
│   ├── go/default.yml
│   └── laravel/default.yml
├── assets/semgrep/p-default.yml    # Semgrep p/default source pack
├── deployments/                    # one file per app (what apps include)
│   └── YOUR_APP_DEPLOYMENT.yml     # sample — copy to <app-name>.yml
├── compose/                        # server-side docker-compose per app
│   └── YOUR_APP_COMPOSE.yml        # sample — copy to <app-name>.yml
├── inventory/
│   ├── apps.yml                    # human-readable catalog
│   ├── apps.tsv                    # allowlist read by the receiver
│   └── ONBOARDING.md               # short checklist
├── scripts/
│   ├── deploy.sh                   # generic remote compose deploy
│   ├── resolve-compose-target.sh   # validate trigger + resolve host
│   ├── generate-compose.py         # seed compose/<app>.yml from app repos
│   ├── generate-deployments.py     # generate deployments/*.yml + inventory
│   ├── update-vendored-semgrep-rules.sh
│   ├── lib/compose-sync.sh         # upload + validate compose on target
│   └── apps/                       # optional per-app deploy scripts
├── ssh/known_hosts                 # optional known_hosts for deploy SSH
└── .gitlab-ci.yml                  # protected deploy RECEIVER only
```

Sample files under `deployments/` and `compose/` are templates for documentation
and first-time setup. Rename them to match the real `APP_NAME` before use.

---

## End-to-end CI/CD

### 1. App repository entrypoint

Replace the application `.gitlab-ci.yml` with an include only:

```yaml
include:
  - project: 'your-group/central-deploy'   # your GitLab path to this repo
    ref: v1                                # prefer a tag after you cut releases
    file: '/deployments/<app-name>.yml'
```

Developers never edit stages, scanners, or deploy jobs in the app repo.

### 2. Deployment file (`deployments/<app>.yml`)

Each app has one file that:

- Includes a **stack** template (`templates/python/fastapi.yml`, …)
- Optionally includes **security** templates
- Includes **compose-pipeline** or **ansible-pipeline**
- Sets `APP_NAME`, `APP_KEY`, `REGISTRY_IMAGE_PATH`, `DEPLOY_PATH`
- Defines `unit_tests` (extends the stack helper)

See `deployments/YOUR_APP_DEPLOYMENT.yml` for a commented sample.

### 3. App pipeline stages

```mermaid
sequenceDiagram
  participant Dev as Developer
  participant App as App pipeline
  participant Reg as Container registry
  participant CD as central-deploy receiver
  participant Host as Target server

  Dev->>App: push / MR

  Note over App: stage: security
  App->>App: gitleaks
  App->>App: semgrep
  App->>App: trivy_fs

  Note over App: stage: test
  App->>App: unit_tests

  alt branch = staging or main
    Note over App: stage: build
    App->>Reg: docker build + push
    Note over App: stage: scan
    App->>App: trivy_image_*
    Note over App: stage: deploy
    App->>CD: trigger (image, env, sha)
    CD->>CD: resolve-compose-target.sh
    CD->>Host: login, pull, sync compose, up -d
  else merge request only
    App-->>Dev: security + tests (no deploy)
  end
```

Default branch mapping (overridable in the deployment file):

| Branch | Environment | Image tag pattern |
|--------|-------------|-------------------|
| `staging` | staging | `<registry>/<path>:staging-<full_sha>` |
| `main` | production | `<registry>/<path>:<full_sha>` |
| merge request | — | security + tests only |

Workflow rules in `compose-pipeline.yml` skip `develop` and run on MR, `main`,
and `staging`.

### 4. Deploy trigger (compose)

The app job extends `.trigger_central_compose` (`templates/common/deploy-trigger.yml`):

1. Reads `CENTRAL_DEPLOY_TRIGGER_TOKEN` (protected group/project variable).
2. `POST`s a pipeline trigger to this project with:
   - `DEPLOY_MODE=compose`
   - `UPSTREAM_APP_NAME`, `UPSTREAM_IMAGE_TAG`, `UPSTREAM_SHA`
   - `DEPLOY_ENV`, optional `ENV_CONTENT`
3. Prints the downstream pipeline URL. The job does **not** wait for deploy
   success (`strategy: depend` is used only for the ansible path).

> **Customize:** the default trigger URL encodes the project path
> `devops/central-deploy`. Change it in `deploy-trigger.yml` (and rollback) to
> match your GitLab group/project path.

### 5. Receiver pipeline (this repo)

`.gitlab-ci.yml` in **this** project is the deploy receiver only. It should:

1. Accept triggered pipelines with `DEPLOY_MODE=compose` (or ansible).
2. Load `SSH_PRIVATE_KEY` into the job environment.
3. Source `scripts/resolve-compose-target.sh` to validate and export host/user/path.
4. Optionally materialize `.env` from `ENV_CONTENT`.
5. Run `scripts/deploy.sh` (or `scripts/apps/<app>.sh` when present).

`deploy.sh` then:

1. Optionally `docker login` on the target (pull credentials).
2. `docker pull` the approved image.
3. Upload `.env` if present.
4. Call `sync_compose` — upload `compose/<app>.yml` as
   `docker-compose.yml`, validate with `docker compose config`, ensure the
   file actually references `APP_IMAGE` / the pushed tag, then atomically
   replace (previous file kept as `.bak`).
5. `docker compose up -d --force-recreate --remove-orphans --no-build`.
6. Simple health loop on `compose ps`.

### 6. Ansible mode (optional)

Apps that deploy via Ansible include `templates/common/ansible-pipeline.yml`
and use `.trigger_central_ansible` (GitLab `trigger:` keyword with
`strategy: depend`). The playbook lives in the **app** repo and is cloned by
central-deploy, so job-token allowlisting must permit this project to clone the
app. Prefer compose mode unless you already depend on Ansible.

---

## Security scanning

Include the security templates from each `deployments/*.yml` (see the sample).
Jobs share stage `security` and are ordered with `needs`:

```text
gitleaks → semgrep → trivy_fs → unit_tests → build → trivy_image_* → deploy
```

| Job | What it does | Fail condition | App-side ignore |
|-----|--------------|----------------|-----------------|
| `gitleaks` | Secret scan for this push/MR commit range (not full history). Log redacts secrets. | Any finding | `.gitleaks.toml`, `.gitleaksignore` |
| `semgrep` | Semgrep CE SAST with vendored `p/default` rules (no semgrep.dev, no cross-project fetch). | Severity ≥ `SEMGREP_SEVERITY_GATE` (default `ERROR`) | `.semgrepignore`, `SEMGREP_EXCLUDE` |
| `trivy_fs` | Filesystem: vulns, secrets, misconfig / IaC | Severities in `TRIVY_SEVERITY_GATE` (default `HIGH,CRITICAL`) | `.trivyignore` |
| `trivy_image_*` | Scans the pushed image before deploy | Same gate | `.trivyignore` |

Findings are printed in the job log. Reports are not uploaded as artifacts by
default.

**Vendored Semgrep rules:** source is `assets/semgrep/p-default.yml`. The CI job
materializes rules from `templates/security/semgrep-rules-payload.yml`
(gzip + base64 embedded in the job script to avoid `ARG_MAX`). Refresh with:

```bash
./scripts/update-vendored-semgrep-rules.sh
```

**Scanner images (defaults):** Docker Hub / GHCR upstream tags such as
`zricethezav/gitleaks:v8.30.1`, `semgrep/semgrep:1.183.0`,
`aquasec/trivy:0.76.1`, plus Trivy DB repositories on `ghcr.io/aquasecurity/...`.
If your runners cannot reach those registries, set the `*_IMAGE` /
`TRIVY_*_REPOSITORY` variables to your own mirror (placeholders are commented
in the security templates).

---

## Server compose files

`compose/<app>.yml` is the **only** source of truth for the compose file on
servers. On every deploy, `scripts/deploy.sh` uploads it to
`<deploy_path>/docker-compose.yml` (previous copy → `docker-compose.yml.bak`).
Nobody should edit compose on the host. The app repo’s `docker-compose.yml` is
for local development only.

Every service that runs the CI-built image **must** use:

```yaml
image: ${APP_IMAGE:?APP_IMAGE is required}
```

`deploy.sh` exports `APP_IMAGE=<UPSTREAM_IMAGE_TAG>` before `docker compose up`.
If the file is invalid or no service runs that image, sync fails **before** the
running stack is replaced.

Seed from an app repo (sibling checkout layout assumed by the generator):

```bash
python3 scripts/generate-compose.py <app-name>
# review compose/<app-name>.yml, then commit
```

Apps with `scripts/apps/<app>.sh` still use the same compose upload helper; keep
their `compose/<app>.yml` maintained by hand.

See `compose/YOUR_APP_COMPOSE.yml` for a commented example (app + Redis).

---

## Inventory and trust boundary

### `inventory/apps.tsv` (authoritative for the receiver)

Tab-separated allowlist read by `resolve-compose-target.sh`:

```text
# app_name	deploy_mode	app_key	registry_path	deploy_path
your-app-name	compose	YOUR_APP_NAME	backend/your-app-name	/srv/your-app-name
```

| Column | Purpose |
|--------|---------|
| `app_name` | Must match `UPSTREAM_APP_NAME` / `APP_NAME` |
| `deploy_mode` | `compose` or `ansible` |
| `app_key` | Uppercase key for CI variables (`YOUR_APP_NAME_STAGING_HOST`, …) |
| `registry_path` | Image must be `<REGISTRY_HOST>/<registry_path>:<tag>` |
| `deploy_path` | Must be under `/srv` |

### `inventory/apps.yml`

Human-readable catalog (also written by `generate-deployments.py`). Metadata
only — the receiver does **not** trust hostnames from here.

### Validation highlights

- App name: lowercase `[a-z0-9-]+`
- Image tag must match the registered registry path prefix
- `UPSTREAM_SHA` must be a 40-character lowercase hex SHA
- Host/user loaded from `<APP_KEY>_<ENV>_HOST` / `_USER` only

---

## Access model and variables

| Who | App repository | central-deploy |
|-----|----------------|----------------|
| App developer | Developer/Maintainer on code; cannot edit deploy secrets here | Reporter or none |
| DevOps / platform | May merge CI include changes | Maintainer; owns variables + templates |

### Required on `central-deploy`

| Variable | Type | Flags | Purpose |
|----------|------|-------|---------|
| `SSH_PRIVATE_KEY` | File | protected | SSH to target hosts |
| `REGISTRY_PULL_USER` / `REGISTRY_PULL_PASSWORD` | Variable | protected, masked | `docker login` on targets |
| `<APP_KEY>_<ENV>_HOST` | Variable | protected | Target hostname (`ENV` = `STAGING` / `PRODUCTION`) |
| `<APP_KEY>_<ENV>_USER` | Variable | protected | SSH user |

### Required for app groups / projects

| Variable | Where | Purpose |
|----------|-------|---------|
| `CENTRAL_DEPLOY_TRIGGER_TOKEN` | Group or app (protected) | Pipeline trigger token owned by a central-deploy Maintainer bot |
| `STAGING_ENV` / `PRODUCTION_ENV` | App (protected, optional) | `.env` payload forwarded as `ENV_CONTENT` |
| `REGISTRY_HOST` | Usually group | Registry hostname used in image tags |

### GitLab allowlists

- App groups may **trigger** the `central-deploy` project.
- For ansible: app projects allow `central-deploy` to **clone** via job token.
- Protect `staging` / `main` (or your production branch) so protected variables
  are available. Upstream branches that forward protected env vars must
  themselves be protected.
- Protect GitLab environments `staging` / `production` (Deploy = Maintainers)
  so only Maintainers can play rollback.

---

## Onboarding a new app

Short checklist (also in `inventory/ONBOARDING.md`):

1. Ensure shared `SSH_PRIVATE_KEY` exists on this project.
2. Create `deployments/<app-name>.yml` from the sample (stack, variables, tests).
3. Optional: `scripts/apps/<app-name>.sh` for custom remote steps.
4. Set `<APP_KEY>_STAGING_HOST` / `_USER` and production equivalents.
5. Add rows to `inventory/apps.tsv` and `inventory/apps.yml`.
6. Add `compose/<app-name>.yml` (`generate-compose.py` or the sample).
7. Point the app `.gitlab-ci.yml` at the new deployment file.
8. Configure trigger allowlists; remove SSH keys from the app project when migrated.
9. Prefer pinning `ref: v1` (or similar) once templates are stable.

Generators (optional helpers when many sibling app repos sit next to this one):

```bash
python3 scripts/generate-deployments.py
python3 scripts/generate-compose.py <app-name>
```

---

## Rollback

Redeploy a previous image without reverting Git locally:

1. In the **app** project: **Run pipeline** (web/API) with variables:
   - `ROLLBACK_SHA` — commit to redeploy (short or full)
   - `DEPLOY_ENV` — `staging` or `production`
2. Play the manual `rollback` job (from `templates/common/rollback.yml`).

If the registry tag is missing, the job rebuilds that SHA first, then triggers
central-deploy the same way as a normal deploy.

After an emergency rollback, still open a Revert or fix-forward MR so Git
matches what is running on the server.

```mermaid
flowchart LR
  A["Run pipeline<br/>ROLLBACK_SHA + DEPLOY_ENV"] --> B["Manual rollback job"]
  B --> C{"Image tag<br/>exists?"}
  C -->|yes| D["Trigger central-deploy"]
  C -->|no| E["Rebuild image at SHA"]
  E --> D
  D --> F["Receiver pulls + compose up"]
```

---

## Versioning

Cut annotated tags on this repository when templates are stable (`v1`, `v1.1`, …)
and pin apps to a tag:

```yaml
include:
  - project: 'your-group/central-deploy'
    ref: v1
    file: '/deployments/<app-name>.yml'
```

Pinning avoids unexpected pipeline changes when `main` moves.

---

## Customization checklist

Before using this repo in your own GitLab, search for placeholders and replace them:

| Placeholder | Where | Set to |
|-------------|-------|--------|
| `<YOUR_REGISTRY_HOST>` | `docker-build.yml`, `resolve-compose-target.sh`, rollback, deploy | Your container registry hostname |
| `<YOUR_RUNNER_TAG_NAME>` | security, build, trigger, rollback jobs | Your GitLab Runner tag |
| `devops/central-deploy` | `deploy-trigger.yml`, rollback curl URL | Your group/project path |
| `YOUR_APP_*` samples | `deployments/`, `compose/`, `inventory/` | Real app identifiers |

Optional: point scanner images and Trivy DB variables at an internal mirror if
runners cannot pull from Docker Hub / GHCR.

---

## Scripts reference

| Script | Role |
|--------|------|
| `scripts/resolve-compose-target.sh` | Validate trigger inputs; export host, user, path, compose source |
| `scripts/deploy.sh` | Registry login, pull, `.env`, compose sync, `up -d`, health check |
| `scripts/lib/compose-sync.sh` | Safe upload + validate of `docker-compose.yml` on the target |
| `scripts/generate-compose.py` | Seed `compose/<app>.yml` from sibling app compose files |
| `scripts/generate-deployments.py` | Generate `deployments/*.yml`, `apps.yml`, `apps.tsv` |
| `scripts/update-vendored-semgrep-rules.sh` | Refresh vendored Semgrep `p/default` payload |
| `scripts/apps/<app>.sh` | Optional per-app deploy override (auto-selected when present) |

---

## Contributing

Issues and pull requests are welcome. Keep deploy secrets out of the repository
(`.gitignore` already excludes `.env`, keys, and PEM files). Prefer small,
reviewed changes to templates — every app that pins `main` or a moving tag will
feel them immediately.

---

## License

MIT © Parham Mohtasham Far
