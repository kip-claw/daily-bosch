# Contributing

Use a short-lived branch and small pull requests. Explain what changes for operators, how to revert, and which failure case a test covers. Include synthetic tests only. Never copy a deployed skill, a log, a private profile, or a whole working tree into this repository.

## Local checks

```sh
uv sync --locked
uv run --locked pre-commit install
uv run --locked ruff format --check .
uv run --locked ruff check .
uv run --locked ty check src tests tools
uv run --locked shellcheck src/daily_bosch/scripts/*.sh
uv run --locked pytest -q
uv build --no-sources
uv run --locked twine check --strict dist/*
uv run --locked python tools/check_release.py dist/*
```

Use a full Git checkout. The release gate reads tracked paths, staged content, the working copies of tracked files, reachable commit messages and snapshots, and the supplied distributions. Review untracked files before staging. Use a disposable environment with no provider, Git hosting or household credentials. The Python socket guard is not a firewall for subprocesses. Local integration tests must use a temporary Git remote and stub services; never use an operator’s site.

Update `uv.lock` deliberately with `uv lock --upgrade-package NAME` and review dependencies, licenses and diffs. Keep CLI/profile changes and migration notes together. Contribution of code does not grant access to any production system.
