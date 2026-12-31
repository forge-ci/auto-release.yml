# auto-release.yml

A release contract for fleets shipping native Python wheels, with optional npm
publication. Pull requests and merge groups lint policy and workflow drift. Nightly
and manual rehearsals run the same native builds and verification as a tag,
without publishing. Only tag pushes can publish (Forge CI GEN-047).

```text
lint → native build + size + install + smoke (in parallel) → verify
     ↳ optional npm pack ────────────────────────────────────┘
verify → GitHub prerelease → download from GitHub + verify hashes
       → PyPI via OIDC → optional npm via OIDC → promote on GitHub
```

A changed job dependency, a missing platform, a wheel at its size limit, or
a stale proof blocks the release. The registry jobs have no source checkout
or build step. They receive copies of the assets read back from GitHub.

## Try it locally

Use Python 3.11 or newer and uv. No registry credentials are needed.

```bash
./tools/test
uv run --frozen release-proof --policy examples/release.toml lint
uv run --frozen release-proof --policy examples/clud.toml lint --target linux --dist dist
```

The last command expects one existing Linux x64 wheel in `dist/`. It measures
the actual ZIP on disk. The [clud example](examples/clud.toml) models six
targets. Its Linux x64 limit is 20 MiB. The limits are repository budgets,
independent of the maximum size a registry might accept.

## Adopt in a consumer

1. Choose an approved full commit SHA of this project. Copy
   [examples/release.toml](examples/release.toml) to `release.toml`. Set the
   project, environment, Python and targets. Add a top-level
   `npm = "@org/package"` only for an npm release from the root package.json.
2. Implement two checked-in hooks. `python ci/build_release.py TARGET` must
   build **one ready-to-ship wheel** in a clean `dist/`. Do all payload
   transformations before measurement. For Rust, use Soldr. The workflow
   installs this exact file with pip offline and without dependencies.
   `python -I ci/smoke_release.py TARGET` must exercise the installed package,
   including the native executable or extension, and exit nonzero on failure.
   Provision runtime prerequisites in the build hook if needed.
3. From the consumer root, render and check the proposed graph. Use the same
   trusted SHA for the tool, generated graph and independent fleet gate.

   ```bash
   tool="git+https://github.com/forge-ci/auto-release.yml.git@${PIN:?set the approved SHA}"
   uvx --from "$tool" release-proof render --revision "$PIN" > auto-release.yml.review
   uvx --from "$tool" release-proof lint --revision "$PIN" --workflow auto-release.yml.review
   ```

4. Review the generated file before installing it as
   `.github/workflows/auto-release.yml`. Retire competing publishers.
   Configure the registry trusted publishers for the exact owner, repo,
   workflow filename and gated environments. Protect tags, hook changes,
   release.toml and workflow changes. Require the lint job on PRs and run a manual rehearsal before tagging.
   See [fleet enforcement](docs/enforcement.md).
5. Use a protected tag equal to the candidate version, optionally prefixed
   with `v`. A tag run builds fresh evidence for that commit. Never move a
   published tag. Keep a failed prerelease for diagnosis if publication stops.

## Scope

Schema 1 covers native wheels for one Python version across Linux, macOS
and Windows. It can also package a ready-to-pack npm project with lifecycle
scripts disabled. The npm package must share the Python version string.
The generated workflow promotes the successful candidate to latest. Use
stable release versions. There is no registry rollback or automatic retry.

Consumers with sdists, signing, notarization, custom hardware, installer
matrices, separate symbol archives or recovery workflows should retain those
gates and start with the measurement CLI and fleet report. Do not replace a
richer release workflow blindly. This checker complements
[ci.yml](https://github.com/forge-ci/ci.yml) and its artifact tests.
See [policy rules and trust boundaries](docs/policy.md).
