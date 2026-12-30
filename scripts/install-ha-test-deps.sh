#!/usr/bin/env bash
set -euo pipefail

work_dir=$(mktemp -d)
trap 'rm -rf "$work_dir"' EXIT

python -m pip download --no-deps --only-binary=:all: --dest "$work_dir" homeassistant==2026.12.2
wheel=("$work_dir"/homeassistant-*.whl)
python - "${wheel[0]}" "$work_dir" <<'PY'
import sys
from zipfile import ZipFile

with ZipFile(sys.argv[1]) as archive:
    archive.extract("homeassistant/package_constraints.txt", sys.argv[2])
PY
python -m pip install --constraint "$work_dir/homeassistant/package_constraints.txt" \
    "${wheel[0]}" -r requirements-ha-test.txt "$@"
python -m pip check
