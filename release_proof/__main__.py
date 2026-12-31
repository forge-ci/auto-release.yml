"""One entry point for local checks, trusted fleet gates and workflow jobs."""

import argparse
import json
from pathlib import Path
import sys
import tarfile
import zipfile

from . import load, measure, prove, verify, render, check_workflow
from .policy import require
from .evidence import one
from .fleet import audit


def parser():
    p = argparse.ArgumentParser(prog="release-proof")
    p.add_argument("--policy", type=Path, default=Path("release.toml"))
    commands = p.add_subparsers(dest="command", required=True)
    for name in ("render", "lint", "fleet"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--revision", required=name != "lint")
        if name == "lint":
            cmd.add_argument("--workflow", type=Path)
            cmd.add_argument("--dist", type=Path)
            cmd.add_argument("--target")
        if name == "fleet":
            cmd.add_argument("roots", nargs="+", type=Path)
    for name in ("measure", "prove", "verify"):
        cmd = commands.add_parser(name)
        if name != "verify":
            cmd.add_argument("target")
        cmd.add_argument("directory", type=Path)
        if name != "measure":
            cmd.add_argument("--sha", required=True)
        if name == "verify":
            cmd.add_argument("--tag")
            cmd.add_argument("--out", required=True, type=Path)
    return p


ERRORS = (OSError, ValueError, zipfile.BadZipFile, tarfile.TarError)


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "fleet":
            failures = 0
            for root in args.roots:
                errors = audit(root, args.revision)
                print(json.dumps({"root": str(root), "errors": errors}, sort_keys=True))
                failures += bool(errors)
            return int(failures > 0)
        rules = load(args.policy)
        if args.command == "render":
            print(render(rules, args.revision), end="")
        elif args.command == "lint":
            require(
                bool(args.workflow) == bool(args.revision),
                "DRIFT supply --workflow and --revision together",
            )
            require((args.target is None) == (args.dist is None), "SIZE use --target with --dist")
            if args.dist is not None:
                print(
                    json.dumps(measure(rules, args.target, one(args.dist, "*.whl")), sort_keys=True)
                )
            if args.workflow:
                check_workflow(rules, args.revision, args.workflow.read_text())
            print(f"OK {rules.project}: {len(rules.targets)} targets")
        elif args.command == "verify":
            print(verify(rules, args.directory, args.sha, args.tag, args.out))
        else:
            wheel = one(args.directory, "*.whl")
            receipt = args.directory / "measurement.json"
            if args.command == "measure":
                report = measure(rules, args.target, wheel)
                print(json.dumps(report, sort_keys=True))
                receipt.write_text(json.dumps(report, sort_keys=True))
            else:
                proof = prove(rules, args.target, wheel, args.sha)
                original = json.loads(receipt.read_text())
                require(
                    original == {k: v for k, v in proof.items() if k not in ("commit", "schema")},
                    "PROOF wheel changed during smoke test",
                )
                with (args.directory / "proof.json").open("x") as f:
                    json.dump(proof, f, sort_keys=True)
        return 0
    except ERRORS as exc:
        print(f"release-proof: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
