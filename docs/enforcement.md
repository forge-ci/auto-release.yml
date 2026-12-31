# Fleet enforcement

## Inventory and evaluation

Run from an approved, clean checkout of this repository. Authenticate gh
with read access to the consumers. Pass an explicit inventory. One failure
sets a nonzero exit status, including a missing contract or unreadable repo.

```bash
tools/fleet forge-ci/zccache forge-ci/soldr forge-ci/bosn forge-ci/kernal-api talos-hq/clud
uv run --frozen release-proof fleet --revision "$(git rev-parse HEAD)" ../consumer-a ../consumer-b
```

The first command reads default-branch snapshots through GitHub GraphQL.
It reports JSON Lines with the repository, commit and findings. It never
checks out or executes consumer code. The second checks local roots.
A repository with an existing ci.toml release declaration must declare
GitHub and PyPI, and agree about npm. Extra registry publishing steps in
other workflows are flagged by pattern. Custom scripts and delegated
publishers require review.

A legacy workflow gets best-effort diagnostics for transitive job ordering,
GitHub download and digest verification, publisher permissions and pinning.
Failure to prove a custom command is an investigation lead. Only parity
with the compiled policy passes the strict gate.

## Rollout

1. Start with the read-only inventory. Group results by release product.
   A Rust-only package or a multi-stage native installer may need a future
   profile. Keep its current protections during migration.
2. Run the size check immediately after packaging each platform in pre-tag rehearsals.
   Test a deliberately oversized fixture so the build fails *before* a tag.
3. For compatible consumers, install the generated graph. In a separately
   managed required check, check out the proposed tree with persisted
   credentials disabled and invoke the root composite action pinned to the
   **same full SHA** as the renderer. The action reads its own GitHub action
   ref and uses its frozen environment. Do not let the proposed tree choose
   the trusted pin. The gate needs only contents read.

   ```yaml
   - uses: actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803
     with:
       persist-credentials: false
   - uses: forge-ci/auto-release.yml@APPROVED_FULL_COMMIT_SHA
   ```

4. Require the independent check and the generated lint job for protected
   branches and merge queues. Review the list of allowed publishers in each
   registry. Restrict environment access to protected tags, require review
   for changes to budgets and target coverage, and disallow bypass lanes.
5. Dispatch the workflow on the candidate SHA’s branch and confirm verify
   passes on that exact commit before creating a tag. A PR lint result alone
   does not prove native execution.
6. Promote cohorts only after the first successful native verification and
   a release inspection. Inventory reports alone do not change rulesets,
   permissions, workflow files or registry settings.

## Incidents

Inspect the earliest failed job and its annotations. If a runner disappears,
first check the uploaded artifacts and fleet health. Preserve the candidate
SHA, verified manifest and registry state. If a release already exists, do
not create it again or move its tag. Reconcile exact uploaded filenames and
digests before any separately authorized recovery. A failed PyPI job blocks
npm. A failed npm job leaves PyPI published and GitHub unpromoted.
