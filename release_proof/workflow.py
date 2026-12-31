"""Compile the contract to a fixed GitHub Actions graph. No expression DSL."""

import yaml

from .policy import require, revision

CHECKOUT = "actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803"
PYTHON = "actions/setup-python@ece7cb06caefa5fff74198d8649806c4678c61a1"
UPLOAD = "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9"
DOWNLOAD = "actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333"
NODE = "actions/setup-node@249970729cb0ef3589644e2896645e5dc5ba9c38"
PYPI = "pypa/gh-action-pypi-publish@7245906fb61fa33a13554f9d5fb856fe61758086"
TAG = "github.event_name == 'push' && startsWith(github.ref, 'refs/tags/')"
REHEARSAL = (
    f"github.event_name == 'schedule' || github.event_name == 'workflow_dispatch' || ({TAG})"
)
UBUNTU = "ubuntu-24.04"
CHECK_HASH = """set -euo pipefail
echo "$EXPECTED  SHA256SUMS" | sha256sum --check --strict
sha256sum --check --strict SHA256SUMS
"""
# Download only names in the verified manifest. Never glob arbitrary release assets
# into an OIDC-enabled publisher.
COPY = """set -euo pipefail
mkdir fetched
cd fetched
gh release download "$GITHUB_REF_NAME" --repo "$GITHUB_REPOSITORY" -p SHA256SUMS
echo "$EXPECTED  SHA256SUMS" | sha256sum --check --strict
while read -r digest file; do
  gh release download "$GITHUB_REF_NAME" --repo "$GITHUB_REPOSITORY" -p "$file"
done < SHA256SUMS
sha256sum --check --strict SHA256SUMS
"""


def action(uses, **inputs):
    return {"uses": uses, "with": inputs}


def upload(name, path):
    return action(UPLOAD, name=name, path=path, **{"if-no-files-found": "error"})


def base(contract, pin):
    return [
        action(CHECKOUT, **{"persist-credentials": False}),
        action(PYTHON, **{"python-version": contract.python}),
        {
            "run": f'python -I -m pip install "git+https://github.com/forge-ci/auto-release.yml.git@{pin}"'
        },
    ]


def render(contract, pin):
    revision(pin)
    jobs = {
        "lint": {
            "runs-on": UBUNTU,
            "steps": [*base(contract, pin), {"run": f"release-proof fleet --revision {pin} ."}],
        }
    }
    for target, rule in contract.targets.items():
        jobs[target] = {
            "needs": "lint",
            "if": REHEARSAL,
            "runs-on": rule.runner,
            "steps": [
                *base(contract, pin),
                {"run": f"python ci/build_release.py {target}"},
                {"run": f"release-proof measure {target} dist"},
                {
                    "shell": "bash",
                    "run": "python -I -m pip install --no-deps --no-index --force-reinstall ./dist/*.whl",
                },
                {"run": f"python -I ci/smoke_release.py {target}"},
                {"run": f"release-proof prove {target} dist --sha ${{{{ github.sha }}}}"},
                upload(target, "dist/*.whl\ndist/proof.json"),
            ],
        }
    producers = list(contract.targets)
    if contract.npm:
        jobs["pack"] = {
            "needs": "lint",
            "if": REHEARSAL,
            "runs-on": UBUNTU,
            "steps": [
                action(CHECKOUT, **{"persist-credentials": False}),
                action(NODE, **{"node-version": "24", "package-manager-cache": False}),
                {"run": "mkdir packed && npm pack --ignore-scripts --pack-destination packed"},
                upload("pack", "packed/*.tgz"),
            ],
        }
        producers.append("pack")
    jobs["verify"] = {
        "needs": producers,
        "runs-on": UBUNTU,
        "outputs": {"digest": "${{ steps.gate.outputs.digest }}"},
        "steps": [
            *base(contract, pin),
            *(action(DOWNLOAD, name=n, path=f"evidence/{n}") for n in producers),
            {
                "id": "gate",
                "shell": "bash",
                "run": """set -euo pipefail
args=()
if [[ "$GITHUB_REF_TYPE" == tag ]]; then args+=(--tag "$GITHUB_REF_NAME"); fi
digest=$(release-proof verify evidence --sha "$GITHUB_SHA" --out candidate "${args[@]}")
echo "digest=$digest" >> "$GITHUB_OUTPUT"
""",
            },
            upload("candidate", "candidate/"),
        ],
    }
    env = {"GH_TOKEN": "${{ github.token }}", "EXPECTED": "${{ needs.verify.outputs.digest }}"}
    jobs["github"] = {
        "if": TAG,
        "needs": "verify",
        "runs-on": UBUNTU,
        "permissions": {"contents": "write"},
        "steps": [
            action(DOWNLOAD, name="candidate", path="candidate"),
            {
                "working-directory": "candidate",
                "env": env.copy(),
                "run": CHECK_HASH
                + 'test "$(gh api "repos/$GITHUB_REPOSITORY/commits/$GITHUB_REF_NAME" --jq .sha)" = "$GITHUB_SHA"\n'
                'gh release create "$GITHUB_REF_NAME" --repo "$GITHUB_REPOSITORY" --verify-tag --prerelease --generate-notes SHA256SUMS *.whl'
                + (" *.tgz" if contract.npm else ""),
            },
        ],
    }
    jobs["copy"] = {
        "needs": ["verify", "github"],
        "runs-on": UBUNTU,
        "steps": [{"env": env.copy(), "run": COPY}, upload("from-github", "fetched/*.whl")],
    }
    jobs["pypi"] = {
        "needs": "copy",
        "runs-on": UBUNTU,
        "environment": contract.environment,
        "permissions": {"id-token": "write"},
        "steps": [action(DOWNLOAD, name="from-github", path="dist"), {"uses": PYPI}],
    }
    if contract.npm:
        jobs["copy"]["steps"].append(upload("npm-from-github", "fetched/*.tgz"))
        jobs["npm"] = {
            "needs": "pypi",
            "runs-on": UBUNTU,
            "environment": "npm",
            "permissions": {"id-token": "write"},
            "steps": [
                action(DOWNLOAD, name="npm-from-github", path="dist"),
                action(NODE, **{"node-version": "24", "package-manager-cache": False}),
                {"run": "npm publish ./dist/*.tgz --ignore-scripts --access public --provenance"},
            ],
        }
    jobs["promote"] = {
        "needs": "npm" if contract.npm else "pypi",
        "runs-on": UBUNTU,
        "permissions": {"contents": "write"},
        "steps": [
            {
                "env": {"GH_TOKEN": "${{ github.token }}"},
                "run": 'gh release edit "$GITHUB_REF_NAME" --repo "$GITHUB_REPOSITORY" --prerelease=false --latest',
            }
        ],
    }
    plan = {
        "name": "Release proof",
        "on": {
            "pull_request": {},
            "merge_group": {},
            "workflow_dispatch": {},
            "schedule": [{"cron": "17 3 * * *"}],
            "push": {"tags": ["*"]},
        },
        "permissions": {"contents": "read"},
        "jobs": jobs,
    }
    return yaml.safe_dump(plan, sort_keys=False, width=4096)


def check_workflow(contract, pin, text):
    expected = render(contract, pin)
    # Byte parity also disallows duplicate YAML keys, hidden jobs and skip conditions.
    require(
        text == expected, "DRIFT unexpected release graph. Regenerate with release-proof render"
    )
