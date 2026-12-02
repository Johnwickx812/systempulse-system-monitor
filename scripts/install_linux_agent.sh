#!/usr/bin/env bash
# SystemPulse One-Time Linux Monitoring Agent Installer
# Works both inside a cloned repository and as a standalone downloaded script.
# Installs the non-root monitoring agent, registers this Linux host once with
# your SystemPulse account, saves 0600 credentials, and configures systemd.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." 2>/dev/null && pwd || pwd)"

INSTALL_DIR="${SYSTEMPULSE_INSTALL_DIR:-$HOME/.local/share/systempulse-agent}"
CONFIG_DIR="${SYSTEMPULSE_CONFIG_DIR:-$HOME/.config/systempulse}"
CONFIG_FILE="${CONFIG_DIR}/agent_credentials.json"
SYSTEMD_USER_DIR="${HOME}/.config/systemd/user"
SERVICE_FILE="${SYSTEMD_USER_DIR}/systempulse-agent.service"
BACKEND_URL="${SYSTEMPULSE_BACKEND_URL:-https://systempulse-system-monitor.onrender.com}"
USER_EMAIL="${SYSTEMPULSE_USER_EMAIL:-}"
INTERVAL="${SYSTEMPULSE_SAMPLE_INTERVAL:-15}"
REPO_ARCHIVE_URL="${SYSTEMPULSE_REPO_ARCHIVE_URL:-https://github.com/Johnwickx812/systempulse-system-monitor/archive/refs/heads/main.tar.gz}"
SKIP_SYSTEMD=0
TEMP_FETCH_DIR=""

cleanup_temp() {
  if [[ -n "${TEMP_FETCH_DIR}" && -d "${TEMP_FETCH_DIR}" ]]; then
    rm -rf "${TEMP_FETCH_DIR}"
  fi
}
trap cleanup_temp EXIT

while [[ $# -gt 0 ]]; do
  case "$1" in
    --server)
      BACKEND_URL="$2"
      shift 2
      ;;
    --email)
      USER_EMAIL="$2"
      shift 2
      ;;
    --interval)
      INTERVAL="$2"
      shift 2
      ;;
    --no-systemd)
      SKIP_SYSTEMD=1
      shift
      ;;
    -h|--help)
      echo "Usage: $0 [--server URL] [--email EMAIL] [--interval 15] [--no-systemd]"
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

echo "=== SystemPulse Linux Agent One-Time Installer ==="

# 1. Detect Linux distribution
DISTRO_NAME="Linux"
if [[ -f /etc/os-release ]]; then
  # shellcheck disable=SC1091
  source /etc/os-release
  DISTRO_NAME="${PRETTY_NAME:-${NAME:-Linux}}"
fi
echo "Detected OS: ${DISTRO_NAME} ($(uname -m))"

# 2. Check Python 3
if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 is required. Install it first (e.g. sudo apt update && sudo apt install -y python3 python3-venv)." >&2
  exit 1
fi
echo "Python: $(python3 --version)"

# 3. Locate agent source files locally or download official repository archive
SOURCE_ROOT=""
if [[ -f "${SCRIPT_DIR}/../agent/remote_agent.py" ]]; then
  SOURCE_ROOT="${PROJECT_ROOT}"
elif [[ -f "${PWD}/agent/remote_agent.py" ]]; then
  SOURCE_ROOT="${PWD}"
else
  echo "Downloading SystemPulse agent files from GitHub..."
  TEMP_FETCH_DIR="$(mktemp -d)"
  python3 - "${REPO_ARCHIVE_URL}" "${TEMP_FETCH_DIR}" <<'PYEOF'
import io
import sys
import tarfile
import urllib.request

url, dest = sys.argv[1], sys.argv[2]
with urllib.request.urlopen(url, timeout=30) as resp:
    data = resp.read()
with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
    tf.extractall(dest, filter="data")
PYEOF
  SOURCE_ROOT="$(find "${TEMP_FETCH_DIR}" -maxdepth 2 -name "remote_agent.py" -exec dirname {} \; | head -n 1)"
  SOURCE_ROOT="$(cd "${SOURCE_ROOT}/.." && pwd)"
fi

# 4. Copy lightweight agent & core telemetry modules (non-root user directory)
mkdir -p "${INSTALL_DIR}/agent" "${INSTALL_DIR}/scripts" "${CONFIG_DIR}"
chmod 700 "${CONFIG_DIR}"

cp "${SOURCE_ROOT}/config.py" "${INSTALL_DIR}/"
cp "${SOURCE_ROOT}/database.py" "${INSTALL_DIR}/"
cp "${SOURCE_ROOT}/device_info.py" "${INSTALL_DIR}/"
cp "${SOURCE_ROOT}/monitor.py" "${INSTALL_DIR}/"
cp "${SOURCE_ROOT}/services.py" "${INSTALL_DIR}/"
cp "${SOURCE_ROOT}/backend_client.py" "${INSTALL_DIR}/"
cp "${SOURCE_ROOT}/agent/__init__.py" "${INSTALL_DIR}/agent/"
cp "${SOURCE_ROOT}/agent/remote_agent.py" "${INSTALL_DIR}/agent/"
if [[ -f "${SOURCE_ROOT}/scripts/uninstall_linux_agent.sh" ]]; then
  cp "${SOURCE_ROOT}/scripts/uninstall_linux_agent.sh" "${INSTALL_DIR}/scripts/"
  chmod +x "${INSTALL_DIR}/scripts/uninstall_linux_agent.sh"
fi

# 5. Create isolated virtual environment and install minimal runtime dependency (psutil)
if ! python3 -m venv "${INSTALL_DIR}/.venv" >/dev/null 2>&1; then
  echo "Error: python3-venv is missing. Install it with: sudo apt update && sudo apt install -y python3-venv" >&2
  exit 1
fi

"${INSTALL_DIR}/.venv/bin/pip" install --quiet --upgrade pip
"${INSTALL_DIR}/.venv/bin/pip" install --quiet "psutil>=5.9.8"

# 6. Register device automatically (prompts once for SystemPulse credentials)
echo ""
echo "Signing into SystemPulse (${BACKEND_URL}) to register '$(hostname)'..."
if [[ -n "${USER_EMAIL}" ]]; then
  export SYSTEMPULSE_USER_EMAIL="${USER_EMAIL}"
fi
"${INSTALL_DIR}/.venv/bin/python" "${INSTALL_DIR}/agent/remote_agent.py" \
  --register \
  --server "${BACKEND_URL}" \
  --config "${CONFIG_FILE}"

# Send one immediate initial snapshot so the dashboard updates right away
"${INSTALL_DIR}/.venv/bin/python" "${INSTALL_DIR}/agent/remote_agent.py" \
  --config "${CONFIG_FILE}" \
  --once || echo "Note: Initial snapshot retry will happen automatically in background service."

# 7. Configure non-root systemd user service for automatic startup & restart
if [[ "${SKIP_SYSTEMD}" -eq 0 ]] && command -v systemctl >/dev/null 2>&1; then
  mkdir -p "${SYSTEMD_USER_DIR}"
  cat > "${SERVICE_FILE}" <<EOF
[Unit]
Description=SystemPulse Local Linux Monitoring Agent
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=${INSTALL_DIR}
ExecStart=${INSTALL_DIR}/.venv/bin/python ${INSTALL_DIR}/agent/remote_agent.py --config ${CONFIG_FILE} --interval ${INTERVAL}
Restart=always
RestartSec=10
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=default.target
EOF

  if systemctl --user daemon-reload >/dev/null 2>&1; then
    systemctl --user enable --now systempulse-agent.service
    echo ""
    echo "systemd user service enabled and started: systempulse-agent.service"
    systemctl --user status systempulse-agent.service --no-pager -n 5 || true
    if command -v loginctl >/dev/null 2>&1; then
      loginctl enable-linger "$USER" >/dev/null 2>&1 || true
    fi
  else
    echo "Warning: systemd --user session is unavailable here. You can start the agent manually with:"
    echo "  ${INSTALL_DIR}/.venv/bin/python ${INSTALL_DIR}/agent/remote_agent.py --config ${CONFIG_FILE}"
  fi
else
  echo "Skipped systemd setup (--no-systemd or systemctl unavailable)."
fi

echo ""
echo "Installation complete! Return to your SystemPulse dashboard to view this machine automatically."
