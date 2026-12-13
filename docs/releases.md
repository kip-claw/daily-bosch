# Releases and upgrades

## Before merging

1. Confirm permission to contribute source and prompts under MIT. Preserve applicable notices and check dependency licenses.
2. Keep this repository independent of any deployment history. Review all tracked files, authors/emails, commit messages, refs, workflow permissions and example settings. Run the release gate and a separate secret scan. Never publish private history and then try to clean it up. Verify dependency provenance and security advisories.
3. Enable protected main, required CI, private vulnerability reporting and reviewed changes. CI has read access only and performs no publication. Do not give pull request builds production credentials.

## Prepare a release

Use semantic versions expressed as Python package versions, for example `0.1.0rc1` and then `0.1.0`. Change `pyproject.toml`, lockfile and changelog in one PR. Test a clean full checkout on supported Python versions. Build once with `uv build --no-sources`. Inspect the actual wheel and source archive with `tools/check_release.py` and `twine check --strict`. Install each into a fresh environment outside the source tree. Run `--version`, `demo`, `skill` and the offline integration suite. Confirm that the two packages implement the same CLI. Generate SHA-256 checksums, create an annotated version tag and sign when a verified signing identity is available. Publish only the reviewed bytes to GitHub Releases. Download and compare against the original hashes. Checksums alone do not authenticate the publisher.

For PyPI, register `kip-claw/daily-bosch`, workflow `publish.yml`, environment `pypi` as a trusted publisher for `daily-bosch`. Restrict the environment to main. Dispatch the workflow manually on main with the version (no v) and both SHA-256 values from the reviewed build. The job downloads those files without rebuilding and uses short-lived identity, not a stored token. Verify registry hashes after publication.

## Operate the same distribution

Use a dedicated directory per immutable release. Keep the private profile, credentials, state, storage transport, scheduler and pairing tokens outside it. Verify checksums against a trusted copy and check signatures when provided before installing a wheel. Pin runtime dependencies with hashes from the reviewed lock, not the latest unbounded index resolution.

```sh
uv export --locked --no-dev --no-emit-project -o requirements.txt
uv venv "$NEW_RELEASE"
uv pip install --python "$NEW_RELEASE/bin/python" --require-hashes -r requirements.txt
uv pip install --python "$NEW_RELEASE/bin/python" --no-deps "$WHEEL"
"$NEW_RELEASE/bin/daily-bosch" --version
"$NEW_RELEASE/bin/daily-bosch" doctor
"$NEW_RELEASE/bin/daily-bosch" archive --dry-run
```

Use a trusted external requirements file and clean output directory. Omit the archive check when not configured. Compare a current and archived report with the previous installation and inspect the packaged skill. Switch a single `current` symlink under the job lock only after checks pass. Preserve the previous target; reverse the switch to roll back. Never roll back the archive, credentials or published artwork with code. Never auto-pull main into a scheduled environment. For a failed morning job, inspect publication before retrying.
