#!/usr/bin/env bash
# Test the built artifacts from outside the source checkout.
set -euo pipefail
umask 077
unset DAILY_BOSCH_PROFILE PYTHONPATH
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
uv export --locked --no-dev --no-emit-project --output-file "$work/requirements.txt" >/dev/null
for package in "$PWD"/dist/*.whl "$PWD"/dist/*.tar.gz; do
  prefix="$work/$(basename "$package").env"
  uv venv "$prefix"
  uv pip install --python "$prefix/bin/python" --require-hashes -r "$work/requirements.txt"
  uv pip install --python "$prefix/bin/python" --no-deps "$package"
  (
    cd "$work"
    cli="$prefix/bin/daily-bosch"
    "$cli" --version
    test -s "$("$cli" skill)"
    "$cli" demo "$prefix/sample"
    test -s "$prefix/sample/preview.webp"
    test -s "$prefix/sample/eink.png"
    "$prefix/bin/python" -I -c 'from daily_bosch.config import SCRIPTS; assert all((SCRIPTS/f"{x}.sh").is_file() for x in ("run","resume","pending","archive"))'
  )
done
