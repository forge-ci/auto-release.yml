# Release contract v1

The policy language is closed TOML. It has no shell interpolation, arbitrary
conditions or user-defined edges. Unknown keys and unsupported runners fail
before the first build. Each target names a hosted runner, one exact platform
tag and an integer exclusive size limit between 1 and 90 MiB. At least one
target in each of the three OS families is required. The selected runner
architecture must agree with the tag. See [policy.py](../release_proof/policy.py).

| Rule | Failure detected | Evidence or enforcement |
| --- | --- | --- |
| POLICY, COVERAGE, RUNNER | Misspelled key, absent Windows/macOS/Linux lane or architecture mismatch | Parse the complete policy before generating jobs |
| DRIFT, BYPASS | Weakened graph, unpinned steps, skip conditions or another recognizable publisher | Rendered workflow parity plus a separate-workflow scan |
| SIZE | Wheel equals or exceeds the project limit | Actual compressed bytes and the three largest ZIP members |
| SYMBOL | PDB, dSYM, DWP or debug sidecar shipped in a wheel | Archive member inspection. Native section checks belong in the producer hook |
| NAME, TAG, METADATA | Wrong package, incompatible wheel or inconsistent metadata | Compare filename with METADATA and WHEEL |
| NATIVE, INSTALL | Cross-host result or installation from different bytes | Host compatibility tags and pip direct URL archive hash |
| SET, PROOF, VERSION | Missing lane, changed artifact, mixed versions or stale receipt | Exact set, remeasurement and equality on schema, SHA, policy digest, target, version, size, filename and SHA-256 |
| ORDER, COPY | Registry before GitHub, or bytes bypass GitHub | Fixed dependencies and readback of the GitHub asset manifest and files |
| OIDC, PIN | Authority exposed in build jobs or a mutable publisher step | Pinned actions and job-local permissions |
| NPM | Wrong npm package or version | Inspect package/package.json inside the exact tarball |

## Evidence flow

`measure TARGET dist` writes a measurement. The native job installs the
wheel and runs the smoke hook before `prove TARGET dist --sha SHA` verifies
the measurement and installed archive hash and emits proof.json.
`verify evidence --sha SHA --out candidate [--tag VERSION]` takes one
subdirectory per target containing only its wheel and proof. For npm add
`pack/` containing one tarball. The verifier stages the files once with
SHA256SUMS and exports the digest of that manifest as a separate job output.

The GitHub job checks the manifest against the job output and verifies every
file. It creates a prerelease on the existing tag. A read-only job downloads
SHA256SUMS from that prerelease, checks it against the original digest
**before using any filename**, downloads the listed assets and checks each
digest. Only those copies reach PyPI and then npm. Promotion waits for the
last configured registry. Failure leaves the candidate unpromoted. A successful
registry upload cannot be undone by a later failed job.

## Authority and limitations

Proofs are consistency records within one trusted Actions run. SHA-256 binds
bytes. It does not authenticate whoever produced the record. A repository
hook can lie about a smoke test. Review hooks and require an independently
controlled policy check. Treat untrusted PR artifacts as untrusted data.
The tag run never downloads a PR artifact. Protect the tag source itself.

GitHub write jobs receive only contents write. PyPI and npm jobs alone have
id-token write, each in its configured environment. Only the official registry
clients request identity tokens. Never put long-lived registry tokens in the
policy, hooks or build jobs.

- [GitHub OIDC reference](https://docs.github.com/en/actions/reference/security/oidc)
- [PyPI trusted publication](https://docs.pypi.org/trusted-publishers/using-a-publisher/)
- [npm trusted publishers](https://docs.npmjs.com/trusted-publishers/)
