#!/usr/bin/env bash
set -euo pipefail

VENV_PATH="${MARKET_PULSE_VENV_PATH:-/app/market_pulse/.venv_docker}"
REQUIREMENTS_FILE="${MARKET_PULSE_REQUIREMENTS_FILE:-/app/market_pulse/requirements.txt}"

clear_venv() {
  mkdir -p "${VENV_PATH}"
  find "${VENV_PATH}" -mindepth 1 -maxdepth 1 -exec rm -rf {} +
}

if [[ -e "${VENV_PATH}/bin/python" ]] && ! "${VENV_PATH}/bin/python" --version >/dev/null 2>&1; then
  echo "Existing virtual environment at ${VENV_PATH} is not compatible with this container"
  clear_venv
fi

if [[ ! -x "${VENV_PATH}/bin/python" ]]; then
  echo "Creating Python virtual environment at ${VENV_PATH}"
  clear_venv
  python -m venv "${VENV_PATH}"
fi

PYTHON="${VENV_PATH}/bin/python"
STAMP="${VENV_PATH}/.requirements.sha256"
export PIP_DISABLE_PIP_VERSION_CHECK=1

# This directory survives image rebuilds. Invalidate the stamp on runtime or dependency changes.
fingerprint="$("$PYTHON" -c '
import hashlib, pathlib, sys, sysconfig
digest = hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes())
digest.update(repr((sys.version, sysconfig.get_platform())).encode())
print(digest.hexdigest())
' "$REQUIREMENTS_FILE")"

if [[ ! -f "$STAMP" || "$(<"$STAMP")" != "$fingerprint" ]]; then
  echo "Installing Python dependencies from $REQUIREMENTS_FILE"
  # Invalidate the previous result even if pip only manages a partial install.
  : > "$STAMP"
  "$PYTHON" -m pip install --no-cache-dir -r "$REQUIREMENTS_FILE"
  printf '%s\n' "$fingerprint" > "$STAMP"
else
  echo "Reusing installed Python dependencies"
fi

# Always ask the package index for the newest compatible release on every start.
echo "Upgrading yfinance to the latest available version"
"$PYTHON" -m pip install --no-cache-dir --upgrade yfinance

export PATH="${VENV_PATH}/bin:${PATH}"
export VIRTUAL_ENV="${VENV_PATH}"

exec "$@"
