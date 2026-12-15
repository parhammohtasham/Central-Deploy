# Onboarding a new app (~5 minutes)

1. Shared `SSH_PRIVATE_KEY` (File, protected) must already exist in this project.

2. Create `deployments/<app-name>.yml`:
   - `include` the right stack template under `templates/`
   - set `APP_NAME`, `APP_KEY`, image path, `DEPLOY_PATH`
   - define test/build jobs (or extend template jobs)
   - add `trigger_*` jobs extending `.trigger_central_compose` or `.trigger_central_ansible`

3. Optional app-specific remote steps: add `scripts/apps/<APP_NAME>.sh`
   (auto-selected by the compose receiver when present).

4. Add central host/user variables:
   `<APP_KEY>_<ENV>_HOST`, `<APP_KEY>_<ENV>_USER`
   (`ENV` uppercased: `production` → `PRODUCTION`).

5. Allowlists:
   - App group may trigger `devops/central-deploy`
   - For ansible: app project allows `devops/central-deploy` to clone via job token

6. Replace app `.gitlab-ci.yml` with:

   ```yaml
   include:
     - project: 'devops/central-deploy'
       ref: main
       file: '/deployments/<app-name>.yml'
   ```

7. Add the app+env to `inventory/apps.yml` (metadata only).

Notes:
- Upstream branches that forward protected env vars must themselves be protected.
- Developers must not get Maintainer on `central-deploy`.
- Prefer tagging releases (`v1`) and pinning `ref` in apps.
