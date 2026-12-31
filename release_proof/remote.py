"""Turn GitHub tree data into an isolated snapshot for the same gate as local CI."""

import json
from pathlib import Path
import sys
import tempfile

from .fleet import audit
from .policy import require, revision


def write(path, blob):
    require(not blob["isTruncated"] and isinstance(blob["text"], str), "FLEET incomplete snapshot")
    path.write_text(blob["text"], encoding="utf-8")


def check(repo, pin):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        for file, key in (("release.toml", "policy"), ("ci.toml", "config")):
            if repo[key] is not None:
                write(root / file, repo[key])
        workflows = root / ".github" / "workflows"
        workflows.mkdir(parents=True)
        for entry in (repo["workflows"] or {}).get("entries", []):
            name = entry["name"]
            if name.endswith((".yml", ".yaml")):
                require(
                    Path(name).name == name and "/" not in name and "\\" not in name,
                    "FLEET invalid path",
                )
                write(workflows / name, entry["object"])
        (root / "ci").mkdir()
        for entry in (repo["hooks"] or {}).get("entries", []):
            if (
                entry["name"] in {"build_release.py", "smoke_release.py"}
                and entry["type"] == "blob"
            ):
                (root / "ci" / entry["name"]).touch()
        errors = [error.replace(str(root), repo["nameWithOwner"]) for error in audit(root, pin)]
        return {
            "repo": repo["nameWithOwner"],
            "commit": revision(repo["commit"]["oid"]),
            "errors": errors,
        }


def main():
    data = json.load(sys.stdin)
    require(not data.get("errors"), "FLEET GitHub query failed")
    result = check(data["data"]["repository"], revision(sys.argv[1]))
    print(json.dumps(result))
    return int(bool(result["errors"]))


if __name__ == "__main__":
    sys.exit(main())
