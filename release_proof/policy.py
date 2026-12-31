"""Strict, versioned release contract. No user-supplied shell fragments."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
import tomllib

RUNNERS = {
    "ubuntu-24.04": ("linux", "x86_64"),
    "ubuntu-24.04-arm": ("linux", "aarch64"),
    "windows-2025": ("win", "amd64"),
    "windows-11-arm": ("win", "arm64"),
    "macos-15": ("macosx", "arm64"),
    "macos-15-intel": ("macosx", "x86_64"),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def keys(data, required, optional=()):
    require(isinstance(data, dict), "POLICY expected table")
    missing = set(required) - data.keys()
    unknown = data.keys() - set(required) - set(optional)
    require(
        not missing and not unknown, f"POLICY missing={sorted(missing)} unknown={sorted(unknown)}"
    )


def token(text, pattern, name):
    require(isinstance(text, str) and re.fullmatch(pattern, text), f"POLICY invalid {name}")
    return text


def revision(text):
    return token(text, "[0-9a-f]{40}", "full commit SHA")


@dataclass(frozen=True)
class Target:
    runner: str
    platform: str
    max_mib: int


@dataclass(frozen=True)
class Contract:
    project: str
    environment: str
    python: str
    targets: dict[str, Target]
    digest: str
    npm: str | None


def load(path: Path) -> Contract:
    raw = path.read_bytes()
    data = tomllib.loads(raw.decode())
    keys(data, ("schema", "project", "environment", "python", "targets"), ("npm",))
    require(type(data["schema"]) is int and data["schema"] == 1, "POLICY unsupported schema")
    project = token(data["project"], r"[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?", "project")
    environment = token(data["environment"], "[a-z][a-z0-9-]{0,47}", "environment")
    python = token(data["python"], r"3\.1[1-4]", "python")
    npm = None
    if "npm" in data:
        npm = token(data["npm"], r"(?:@[a-z0-9-]+/)?[a-z0-9][a-z0-9._-]*", "npm")
    require(isinstance(data["targets"], dict) and data["targets"], "POLICY targets required")
    targets = {}
    for name, row in data["targets"].items():
        token(name, "[a-z][a-z0-9_]{0,39}", "target")
        require(
            name
            not in {
                "publish",
                "candidate",
                "github",
                "verify",
                "copy",
                "npm",
                "lint",
                "pypi",
                "pack",
                "promote",
            },
            "POLICY reserved job",
        )
        keys(row, ("runner", "platform", "max_mib"))
        t = Target(**row)
        require(isinstance(t.runner, str) and t.runner in RUNNERS, f"RUNNER {name}")
        os, arch = RUNNERS[t.runner]
        prefix = {
            "linux": r"(?:manylinux|musllinux)_\d+_\d+",
            "macosx": r"macosx_\d+_\d+",
            "win": "win",
        }[os]
        token(t.platform, f"{prefix}_{arch}", f"{name} platform on {t.runner}")
        require(type(t.max_mib) is int and 0 < t.max_mib <= 90, f"SIZE {name} requires 1..90 MiB")
        require(
            all(x.platform != t.platform for x in targets.values()), "POLICY duplicate platform"
        )
        targets[name] = t
    families = {RUNNERS[t.runner][0] for t in targets.values()}
    require(families == {"win", "linux", "macosx"}, "COVERAGE require Linux, macOS and Windows")
    return Contract(project, environment, python, targets, sha256(raw).hexdigest(), npm)
