"""Measure archives without installing or executing them in the fan-in job."""

import hashlib
from importlib import metadata
import json
import re
import shutil
import tarfile
import zipfile
from email.parser import BytesParser
from pathlib import Path
from packaging.tags import sys_tags, parse_tag
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version

from .policy import Contract, require, revision


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def one(folder, pattern):
    files = list(folder.glob(pattern))
    require(
        len(files) == 1 and files[0].is_file() and not files[0].is_symlink(),
        f"SET expected one {pattern} under {folder}",
    )
    return files[0]


def measure(policy: Contract, name: str, wheel: Path):
    require(name in policy.targets, f"TARGET unknown {name}")
    rule = policy.targets[name]
    require(
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*\.whl", wheel.name), "NAME unsafe wheel filename"
    )
    project, version, _, tags = parse_wheel_filename(wheel.name)
    require(project == canonicalize_name(policy.project), "NAME unexpected package")
    require(rule.platform in {t.platform for t in tags}, f"TAG expected {rule.platform}")
    require(not version.local, "VERSION local builds cannot publish")
    size = wheel.stat().st_size
    with zipfile.ZipFile(wheel) as archive:
        entries = archive.infolist()
        biggest = sorted(entries, key=lambda e: -e.compress_size)[:3]
        require(
            size < rule.max_mib * 1024**2,
            f"SIZE {name}: {size} bytes reaches {rule.max_mib} MiB. Largest compressed: "
            + ", ".join(f"{x.filename!r} ({x.compress_size})" for x in biggest),
        )
        require(len(set(archive.namelist())) == len(entries), "ZIP duplicate members")
        for item in entries:
            path = item.filename.lower()
            require(
                not path.endswith((".debug", ".pdb", ".dwp", ".dsym")) and ".dsym/" not in path,
                f"SYMBOL separate debug sidecar {item.filename!r}",
            )
        stem = "-".join(wheel.name.split("-")[:2]) + ".dist-info/"

        def headers(file):
            key = stem + file
            require(
                key in archive.namelist() and archive.getinfo(key).file_size < 2**22,
                f"METADATA missing or oversized {key}",
            )
            return BytesParser().parsebytes(archive.read(key), headersonly=True)

        metadata = headers("METADATA")
        require(
            canonicalize_name(metadata.get("Name", "")) == project
            and Version(metadata.get("Version", "")) == version,
            "METADATA wrong name/version",
        )
        actual = {t for v in headers("WHEEL").get_all("Tag", []) for t in parse_tag(v)}
        require(actual == tags, "TAG filename and WHEEL disagree")
    return {
        "target": name,
        "version": str(version),
        "bytes": size,
        "wheel": wheel.name,
        "sha256": digest(wheel),
        "policy": policy.digest,
    }


def prove(policy, target, wheel, sha):
    proof = measure(policy, target, wheel)
    tags = parse_wheel_filename(wheel.name)[-1]
    require(tags.intersection(sys_tags()), "NATIVE wheel incompatible with this Python host")
    try:
        installed = metadata.distribution(policy.project)
        origin = json.loads(installed.read_text("direct_url.json") or "{}")
        installed_hash = origin["archive_info"]["hashes"]["sha256"]
    except (metadata.PackageNotFoundError, KeyError, TypeError) as exc:
        raise ValueError("INSTALL missing direct wheel installation") from exc
    require(installed_hash == proof["sha256"], "INSTALL installed bytes differ from wheel")
    return {**proof, "commit": revision(sha), "schema": 1}


def npm_metadata(path, package, version):
    require(path.stat().st_size < 90 * 1024**2, "SIZE npm archive reaches 90 MiB")
    with tarfile.open(path, "r:gz") as archive:
        members = [m for m in archive if m.name == "package/package.json"]
        require(
            len(members) == 1 and members[0].isfile() and members[0].size < 2**20,
            "NPM missing or ambiguous package.json",
        )
        meta = json.load(archive.extractfile(members[0]))
        require(
            isinstance(meta, dict)
            and meta.get("name") == package
            and meta.get("version") == version,
            "NPM wrong name/version",
        )


def verify(policy, root, sha, tag=None, output=None):
    revision(sha)
    expected = set(policy.targets) | ({"pack"} if policy.npm else set())
    require({p.name for p in root.iterdir()} == expected, "SET missing or unexpected evidence")
    files = []
    versions = set()
    for target in policy.targets:
        folder = root / target
        wheel = one(folder, "*.whl")
        record = one(folder, "proof.json")
        require(set(folder.iterdir()) == {wheel, record}, f"SET unexpected files in {target}")
        observed = measure(policy, target, wheel)
        expected_record = {**observed, "commit": sha, "schema": 1}
        require(
            json.loads(record.read_text()) == expected_record, f"PROOF stale or altered {target}"
        )
        versions.add(observed["version"])
        files.append(wheel)
    require(len(versions) == 1, "VERSION mixed candidate versions")
    version = versions.pop()
    if tag is not None:
        require(
            not Version(version).is_prerelease, "VERSION only stable releases can become latest"
        )
        require(tag in {version, "v" + version}, "VERSION tag mismatch")
    if policy.npm:
        package = one(root / "pack", "*.tgz")
        require(set((root / "pack").iterdir()) == {package}, "SET unexpected npm artifacts")
        require(
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*\.tgz", package.name), "NPM unsafe filename"
        )
        npm_metadata(package, policy.npm, version)
        files.append(package)
    require(len({x.name for x in files}) == len(files), "SET duplicate filenames")
    manifest = "".join(f"{digest(p)}  {p.name}\n" for p in sorted(files))
    if output:
        output.mkdir()
        for path in files:
            shutil.copyfile(path, output / path.name)
        (output / "SHA256SUMS").write_bytes(manifest.encode())
    return hashlib.sha256(manifest.encode()).hexdigest()
