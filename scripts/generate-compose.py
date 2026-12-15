#!/usr/bin/env python3
"""Seed compose/<app>.yml from each sibling app repo's docker-compose file.

compose/<app>.yml is the server-side compose file: scripts/deploy.sh uploads it
to <deploy_path>/docker-compose.yml on every deploy. Every service that runs the
image built by the app pipeline is rewritten to ${APP_IMAGE} (and its `build:`
dropped); third-party images are left untouched.

Existing files are never overwritten (pass --force to regenerate). Apps with a
custom scripts/apps/<app>.sh are skipped: write their compose/<app>.yml by hand.

Run from repo root:
  python3 scripts/generate-compose.py [--force] [app ...]
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SIBLINGS = ROOT.parent
OUT = ROOT / "compose"
INVENTORY = ROOT / "inventory" / "apps.yml"
TARGETS = ROOT / "inventory" / "apps.tsv"
APP_IMAGE = "${APP_IMAGE:?APP_IMAGE is required}"

HEADER = """\
# Server compose for {app} — uploaded by central-deploy to {path}/docker-compose.yml
# on every deploy. Edit HERE, not on the server and not in the app repo.
# {source}
"""


def build_key(build) -> tuple[str, str]:
    if isinstance(build, str):
        return os.path.normpath(build), "Dockerfile"
    build = build or {}
    return os.path.normpath(build.get("context") or "."), build.get("dockerfile") or "Dockerfile"


def is_overlay(doc: dict) -> bool:
    services = doc.get("services") or {}
    return bool(services) and all(set(s or {}) <= {"image", "pull_policy"} for s in services.values())


def merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_source(repo: Path) -> tuple[dict, str] | None:
    base_f, prod_f = repo / "docker-compose.yml", repo / "docker-compose.prod.yml"
    base = yaml.safe_load(base_f.read_text()) if base_f.exists() else None
    prod = yaml.safe_load(prod_f.read_text()) if prod_f.exists() else None
    if prod and base and is_overlay(prod):
        return merge(base, prod), "docker-compose.yml + docker-compose.prod.yml"
    if prod:
        return prod, "docker-compose.prod.yml"
    if base:
        return base, "docker-compose.yml"
    return None


def rewrite(doc: dict) -> tuple[dict, list[str]]:
    services = doc.get("services") or {}
    notes: list[str] = []

    built = {n: build_key(s["build"]) for n, s in services.items() if s and "build" in s}
    primary = next((k for k in built.values() if k[0] == "."), None) or next(iter(built.values()), None)

    if primary:
        app_services = {n for n, k in built.items() if k == primary}
        app_images = {services[n].get("image") for n in app_services} - {None}
    else:
        candidates = {s.get("image") for s in services.values() if s and "${" in str(s.get("image", ""))}
        app_images = candidates if len(candidates) == 1 else set()
        app_services = set()

    app_services |= {n for n, s in services.items() if s and s.get("image") in app_images}
    if not app_services:
        raise ValueError("cannot tell which service runs the CI-built image")

    new_services = {}
    for name, svc in services.items():
        svc = dict(svc or {})
        if name in app_services:
            svc.pop("build", None)
            svc = {"image": APP_IMAGE, **{k: v for k, v in svc.items() if k != "image"}}
        elif "build" in svc:
            notes.append(f"service '{name}' builds a different image that CI does not produce: {svc.get('image')}")
        new_services[name] = svc

    return {**doc, "services": new_services}, notes


def main(argv: list[str]) -> int:
    force = "--force" in argv
    only = {a for a in argv if not a.startswith("--")}

    paths = {}
    for line in TARGETS.read_text().splitlines():
        if line and not line.startswith("#"):
            cols = line.split("\t")
            if cols[1] == "compose":
                paths[cols[0]] = cols[4]

    repos = {}
    for repo_dir, entry in (yaml.safe_load(INVENTORY.read_text())["apps"] or {}).items():
        repos[Path(entry["deployment_file"]).stem] = SIBLINGS / repo_dir

    OUT.mkdir(exist_ok=True)
    wrote, skipped, missing, failed = [], [], [], []
    for app in sorted(paths):
        if only and app not in only:
            continue
        dest = OUT / f"{app}.yml"
        if (ROOT / "scripts" / "apps" / f"{app}.sh").exists():
            skipped.append(f"{app} (custom deploy script, maintain compose/{app}.yml by hand)")
            continue
        if dest.exists() and not force:
            skipped.append(f"{app} (exists)")
            continue
        repo = repos.get(app)
        src = load_source(repo) if repo and repo.exists() else None
        if not src:
            missing.append(app)
            continue
        doc, source = src
        try:
            out, notes = rewrite(doc)
        except ValueError as e:
            failed.append(f"{app}: {e}")
            continue
        body = HEADER.format(app=app, path=paths[app], source=f"Seeded from {repo.relative_to(SIBLINGS)}/{source}")
        body += "".join(f"# NOTE: {n}\n" for n in notes)
        body += "\n" + yaml.safe_dump(out, sort_keys=False, allow_unicode=True, width=120)
        dest.write_text(body)
        wrote.append(app + (f"  [{len(notes)} note(s)]" if notes else ""))

    for title, items in (("wrote", wrote), ("skipped", skipped), ("no compose in repo", missing), ("failed", failed)):
        if items:
            print(f"{title} ({len(items)}):")
            for i in items:
                print(f"  {i}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
