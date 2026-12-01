#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
npm ls --depth=0 >/dev/null 2>&1 || npm ci
npm run local:build
if [ ! -x local-panel/.venv/bin/python ]; then
    python3 -m venv local-panel/.venv
fi
local-panel/.venv/bin/python -m pip install --disable-pip-version-check -q -r local-panel/requirements.txt
exec local-panel/.venv/bin/python local-panel/app.py "$@"
