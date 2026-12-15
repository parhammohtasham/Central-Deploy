#!/usr/bin/env python3
"""Scan sibling projects under ../ and generate deployments/*.yml + inventory.

Keeps hand-tuned files listed in KEEP. Run from repo root:
  python3 scripts/generate-deployments.py
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SIBLINGS = ROOT.parent
OUT = ROOT / "deployments"
INVENTORY = ROOT / "inventory" / "apps.yml"
TARGETS = ROOT / "inventory" / "apps.tsv"
INDEX = ROOT / "docs" / "DEPLOYMENTS.md"

KEEP = {
    "your-app-name.yml",
}

TEST_EXTENDS = {
    "python/fastapi.yml": ".fastapi_unit_tests",
    "python/service.yml": ".python_service_test",
    "python/django.yml": None,
    "node/default.yml": ".node_test",
    "laravel/default.yml": ".laravel_test",
    "go/default.yml": ".go_test",
}


def classify(d: Path) -> dict:
    name = d.name
    text = (d / ".gitlab-ci.yml").read_text(errors="ignore") if (d / ".gitlab-ci.yml").exists() else ""
    stack = "unknown"
    if (d / "composer.json").exists():
        stack = "laravel"
    if (d / "go.mod").exists():
        stack = "go"
    if (d / "manage.py").exists():
        stack = "django"
    elif (d / "requirements.txt").exists() or (d / "pyproject.toml").exists():
        stack = "python"
        req = "".join(p.read_text(errors="ignore") for p in d.glob("requirements*.txt"))
        pyproject = (d / "pyproject.toml").read_text(errors="ignore") if (d / "pyproject.toml").exists() else ""
        blob = (req + pyproject + text).lower()
        if "fastapi" in blob:
            stack = "fastapi"
        if "django" in blob or (d / "manage.py").exists():
            stack = "django"
    if (d / "package.json").exists():
        if stack == "laravel":
            stack = "laravel+node"
        elif stack == "unknown":
            stack = "node"
    if "datacollector" in name and stack in ("unknown", "node"):
        stack = "python"

    mode = "compose"
    if re.search(r"ansible|playbook", text, re.I):
        mode = "ansible"

    imgs = re.findall(r"<YOUR_REGISTRY_HOST>/[A-Za-z0-9_./-]+", text)
    img = imgs[0].replace("<YOUR_REGISTRY_HOST>/", "").split(":")[0] if imgs else ""
    paths = re.findall(r"/srv/[A-Za-z0-9_./-]+", text)
    deploy_path = paths[0] if paths else f"/srv/{name}"

    if img:
        registry_path = img
    elif stack == "node" and any(x in name for x in ("front", "admin", "landing")):
        registry_path = f"frontend/{name}"
    else:
        registry_path = f"backend/{name}"

    if stack == "fastapi":
        tmpl = "python/fastapi.yml"
    elif stack == "django":
        tmpl = "python/django.yml"
    elif stack == "python":
        tmpl = "python/service.yml"
    elif stack == "go":
        tmpl = "go/default.yml"
    elif stack in ("laravel", "laravel+node"):
        tmpl = "laravel/default.yml"
    else:
        tmpl = "node/default.yml"

    host_port = "8080"
    m = re.search(r'HOST_PORT:\s*"?(\d+)"?', text)
    if m:
        host_port = m.group(1)

    files = [p.name for p in d.iterdir() if p.name != ".git"] if d.exists() else []
    stub = set(files) <= {"README.md", ".gitlab-ci.yml"} and name.endswith(("-front", "-admin"))

    return {
        "name": name,
        "dir": str(d.relative_to(SIBLINGS)),
        "stack": stack,
        "mode": mode,
        "template": tmpl,
        "registry_path": registry_path,
        "deploy_path": deploy_path,
        "app_key": re.sub(r"[^A-Za-z0-9]+", "_", name).upper().strip("_"),
        "host_port": host_port,
        "stub": stub,
    }


def main() -> None:
    OUT.mkdir(exist_ok=True)
    apps: list[dict] = []
    for ci in sorted(SIBLINGS.glob("*/*/.gitlab-ci.yml")) + sorted(SIBLINGS.glob("*/.gitlab-ci.yml")):
        if "central-deploy" in str(ci):
            continue
        apps.append(classify(ci.parent))

    generated = []
    for a in sorted(apps, key=lambda x: x["name"]):
        fname = f"{a['name']}.yml"
        if fname in KEEP:
            generated.append({**a, "file": fname, "kept": True})
            continue

        if a["mode"] == "ansible":
            body = f"""# Auto-generated Hybrid deployment for {a['dir']}
# App .gitlab-ci.yml:
#   include:
#     - project: 'devops/central-deploy'
#       ref: main
#       file: '/deployments/{fname}'

include:
  - local: '/templates/{a['template']}'
  - local: '/templates/common/ansible-pipeline.yml'

variables:
  APP_NAME: "{a['name']}"
  APP_KEY: "{a['app_key']}"
  HOST_PORT: "{a['host_port']}"
  REGISTRY_DOCKER_REPO: "docker-hosted"
"""
        else:
            test_ext = TEST_EXTENDS.get(a["template"])
            if test_ext:
                test_block = f"""
unit_tests:
  extends: {test_ext}
  rules:
    - if: $CI_PIPELINE_SOURCE == "merge_request_event"
    - if: $CI_COMMIT_BRANCH == $PRODUCTION_BRANCH
    - if: $CI_COMMIT_BRANCH == $STAGING_BRANCH
"""
            else:
                test_block = """
unit_tests:
  stage: test
  image: alpine:latest
  script:
    - echo "No stack test template — placeholder"
  rules:
    - if: $CI_PIPELINE_SOURCE == "merge_request_event"
    - if: $CI_COMMIT_BRANCH == $PRODUCTION_BRANCH
    - if: $CI_COMMIT_BRANCH == $STAGING_BRANCH
"""
            stub_note = (
                "\n# NOTE: source tree looks incomplete in local checkout; verify paths before rollout.\n"
                if a.get("stub")
                else "\n"
            )
            body = f"""# Auto-generated Hybrid deployment for {a['dir']}
# App .gitlab-ci.yml:
#   include:
#     - project: 'devops/central-deploy'
#       ref: main
#       file: '/deployments/{fname}'
{stub_note}include:
  - local: '/templates/{a['template']}'
#   - local: '/templates/security/trivy.yml'
#   - local: '/templates/security/gitleaks.yml'
#   - local: '/templates/security/semgrep.yml'
  - local: '/templates/common/compose-pipeline.yml'

variables:
  APP_NAME: "{a['name']}"
  APP_KEY: "{a['app_key']}"
  REGISTRY_IMAGE_PATH: "{a['registry_path']}"
  DEPLOY_PATH: "{a['deploy_path']}"
{test_block}"""

        (OUT / fname).write_text(body)
        generated.append({**a, "file": fname, "kept": False})

    inv = [
        "# Auto-generated inventory — host secrets live in CI variables.",
        "# mode: hybrid_include → app includes deployments/<file>.yml; deploy triggers central-deploy",
        "apps:",
    ]
    for a in sorted(generated, key=lambda x: x["dir"]):
        mode = "compose" if a["mode"] == "legacy_include" else a["mode"]
        tmpl = a["template"]
        if a["file"] == "prices-api.yml":
            tmpl = "python/django.yml"
        inv += [
            f"  {a['dir']}:",
            f"    deployment_file: deployments/{a['file']}",
            f"    template: templates/{tmpl}",
            f"    stack: {a['stack']}",
            f"    staging:",
            f"      mode: hybrid_include",
            f"      deploy_mode: {mode}",
            f"      app_key: {a['app_key']}",
            f"      deploy_path: {a['deploy_path']}",
            f"    production:",
            f"      mode: hybrid_include",
            f"      deploy_mode: {mode}",
            f"      app_key: {a['app_key']}",
            f"      deploy_path: {a['deploy_path']}",
            "",
        ]
    INVENTORY.write_text("\n".join(inv) + "\n")

    # Receiver allowlist (read with awk by scripts/resolve-compose-target.sh).
    targets = ["# app_name\tdeploy_mode\tapp_key\tregistry_path\tdeploy_path"]
    for a in sorted(generated, key=lambda x: x["name"]):
        mode = "compose" if a["mode"] == "legacy_include" else a["mode"]
        targets.append("\t".join([a["name"], mode, a["app_key"], a["registry_path"], a["deploy_path"]]))
    TARGETS.write_text("\n".join(targets) + "\n")

    summary = [
        "# Generated deployments",
        "",
        f"Total: {len(generated)}",
        "",
        "| App | Stack | Mode | File |",
        "|-----|-------|------|------|",
    ]
    for a in sorted(generated, key=lambda x: x["name"]):
        flag = " (kept custom)" if a.get("kept") else ""
        summary.append(f"| `{a['dir']}` | {a['stack']} | {a['mode']} | `{a['file']}`{flag} |")
    INDEX.write_text("\n".join(summary) + "\n")

    wrote = sum(1 for a in generated if not a.get("kept"))
    kept = sum(1 for a in generated if a.get("kept"))
    print(f"wrote {wrote} deployments, kept {kept}, total files={len(list(OUT.glob('*.yml')))}")


if __name__ == "__main__":
    main()
