"""Read-only audit of a trusted inventory of local consumer snapshots."""

import re
from pathlib import Path
import tomllib

from .policy import load, require
from .workflow import check_workflow

PUBLISHER = re.compile(
    r"gh-action-pypi-publish|\b(?:uv|npm|pnpm|yarn)\s+publish\b|\btwine\s+upload\b", re.I
)


def audit(root: Path, revision: str):
    errors = []
    workflows = root / ".github/workflows"
    canonical = workflows / "auto-release.yml"
    try:
        require((root / "release.toml").is_file(), "POLICY missing release.toml")
        rules = load(root / "release.toml")
        check_workflow(rules, revision, canonical.read_text())
        if (root / "ci.toml").exists():
            config = tomllib.loads((root / "ci.toml").read_text())
            release = config.get("publish", {}).get("release", {})
            if release:
                channels = release.get("channels", [])
                require(
                    "github-release" in channels and "pypi" in channels,
                    "CHANNEL ci.toml must declare GitHub and PyPI",
                )
                require(("npm" in channels) == bool(rules.npm), "CHANNEL npm differs from ci.toml")
        for hook in ("build_release.py", "smoke_release.py"):
            require((root / "ci" / hook).is_file(), f"HOOK missing ci/{hook}")
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        errors.append(str(exc))
        if canonical.is_file():
            errors.extend(diagnose(canonical.read_text()))
    for path in sorted(workflows.glob("*.y*ml")):
        if path != canonical:
            try:
                if PUBLISHER.search(path.read_text()):
                    errors.append(f"BYPASS extra publisher in {path.name}")
            except (OSError, ValueError) as exc:
                errors.append(str(exc))
    return errors


def diagnose(text):
    """Explain ordering hazards in legacy workflows. This never waives parity."""
    import yaml

    try:
        jobs = yaml.load(text, Loader=yaml.BaseLoader)["jobs"]
        require(isinstance(jobs, dict), "invalid jobs")
        parents = {}
        gh, pypi, npm, copied = set(), set(), set(), set()
        findings = []
        for key, job in jobs.items():
            needs = job.get("needs", [])
            parents[key] = set(needs if isinstance(needs, list) else [needs])
            steps = job.get("steps", [])
            runs = "\n".join(str(step.get("run", "")) for step in steps)
            uses = [step.get("uses", "") for step in steps]
            if (
                key in {"github", "github-release", "publish-release", "publish-github"}
                or "gh release create" in runs
                or any(step.get("name") == "Publish GitHub Release" for step in steps)
                or any("action-gh-release@" in ref for ref in uses)
            ):
                gh.add(key)
            if "gh release download" in runs and "sha256sum --check" in runs:
                copied.add(key)
            if (
                key in {"publish-pypi", "pypi"}
                or any("gh-action-pypi-publish@" in ref for ref in uses)
                or re.search(r"\b(twine upload|uv publish)\b", runs)
            ):
                pypi.add(key)
            if key in {"publish-npm", "npm"} or re.search(r"\bnpm publish\b", runs):
                npm.add(key)
            if key in pypi | npm:
                if job.get("permissions", {}).get("id-token") != "write":
                    findings.append(f"OIDC {key}: no job-scoped id-token write")
                for action in uses:
                    if action and not re.fullmatch(r"[^@]+@[0-9a-f]{40}", action):
                        findings.append(f"PIN {key}: unpinned publisher step")

        def upstream(key):
            seen = set()
            todo = list(parents[key])
            while todo:
                node = todo.pop()
                if node not in seen:
                    seen.add(node)
                    todo.extend(parents[node])
            return seen

        for key in sorted(pypi | npm):
            earlier = upstream(key)
            if not gh.intersection(earlier):
                findings.append(f"ORDER {key}: no proven GitHub Release predecessor")
            if not any(gh.intersection(upstream(step)) for step in earlier & copied):
                findings.append(f"COPY {key}: no proven GitHub asset download and hash gate")
            if key in npm and not pypi.intersection(earlier):
                findings.append(f"ORDER {key}: no proven PyPI predecessor")
        return list(dict.fromkeys(findings))
    except (KeyError, AttributeError, ValueError, TypeError, yaml.YAMLError, RecursionError):
        return ["GRAPH cannot statically resolve release jobs"]
