#!/usr/bin/env bash
# SystemPulse One-Time Linux Monitoring Agent Installer
# Works both inside a cloned repository and as a standalone downloaded script (e.g. ~/Downloads).
# Installs only the lightweight non-root agent and psutil dependency, preserves existing
# credentials during upgrades, registers once with explicit approval, and configures systemd.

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
AGENT_NAME="${SYSTEMPULSE_AGENT_NAME:-}"
INTERVAL="${SYSTEMPULSE_SAMPLE_INTERVAL:-15}"
REPO_ARCHIVE_URL="${SYSTEMPULSE_REPO_ARCHIVE_URL:-https://github.com/Johnwickx812/systempulse-system-monitor/archive/refs/heads/main.tar.gz}"
SKIP_SYSTEMD=0
FORCE_REGISTER=0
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
      BACKEND_URL="${2:-}"
      shift 2
      ;;
    --email)
      USER_EMAIL="${2:-}"
      shift 2
      ;;
    --agent-name)
      AGENT_NAME="${2:-}"
      shift 2
      ;;
    --interval)
      INTERVAL="${2:-}"
      shift 2
      ;;
    --force-register)
      FORCE_REGISTER=1
      shift
      ;;
    --no-systemd)
      SKIP_SYSTEMD=1
      shift
      ;;
    -h|--help)
      cat <<EOF
Usage: $0 [OPTIONS]
  --server URL         Backend API HTTPS URL (default: ${BACKEND_URL})
  --email EMAIL        SystemPulse account email
  --agent-name NAME    Optional display name for this machine
  --interval SEC       Reporting interval in seconds >= 5 (default: 15)
  --force-register     Re-register and replace existing saved credentials
  --no-systemd         Skip configuring the systemd user service
  -h, --help           Show this help text
EOF
      exit 0
      ;;
    *)
      echo "Error: Unknown option '$1'. Run '$0 --help' for usage." >&2
      exit 1
      ;;
  esac
done

if ! [[ "${INTERVAL}" =~ ^[0-9]+$ ]] || [[ "${INTERVAL}" -lt 5 ]]; then
  echo "Error: --interval must be an integer >= 5 (got '${INTERVAL}')." >&2
  exit 1
fi

echo "=== SystemPulse Linux Agent One-Time Installer ==="

if [[ "$(id -u)" -eq 0 ]]; then
  echo "Warning: Running as root is unnecessary; installing for current HOME (${HOME})." >&2
fi

# 1. Detect Linux distribution
DISTRO_NAME="Linux"
if [[ -f /etc/os-release ]]; then
  # shellcheck disable=SC1091
  source /etc/os-release
  DISTRO_NAME="${PRETTY_NAME:-${NAME:-Linux}}"
fi
echo "Detected OS: ${DISTRO_NAME} ($(uname -m))"

# 2. Check Python 3 (>= 3.10)
if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 (>= 3.10) is required." >&2
  echo "Install on Ubuntu/Debian: sudo apt update && sudo apt install -y python3 python3-venv" >&2
  exit 1
fi

if ! python3 - <<'PYEOF'
import sys
if sys.version_info < (3, 10):
    print(
        f"Error: Python 3.10+ is required by SystemPulse Agent (found {sys.version.split()[0]}).",
        file=sys.stderr,
    )
    sys.exit(1)
print(f"Python: {sys.version.split()[0]} (supported)")
PYEOF
then
  exit 1
fi

# 3. Locate local repository root or download GitHub archive
SOURCE_ROOT=""
if [[ -f "${SCRIPT_DIR}/../agent/remote_agent.py" && -f "${SCRIPT_DIR}/../config.py" && -f "${SCRIPT_DIR}/../agent/requirements.txt" ]]; then
  SOURCE_ROOT="${PROJECT_ROOT}"
elif [[ -f "${PWD}/agent/remote_agent.py" && -f "${PWD}/config.py" && -f "${PWD}/agent/requirements.txt" ]]; then
  SOURCE_ROOT="${PWD}"
else
  echo "Downloading SystemPulse agent source archive..."
  TEMP_FETCH_DIR="$(mktemp -d)"
  SOURCE_ROOT="$(
    python3 - "${REPO_ARCHIVE_URL}" "${TEMP_FETCH_DIR}" <<'PYEOF'
import inspect
import io
import os
import sys
import tarfile
import urllib.error
import urllib.request
from pathlib import Path

url, dest = sys.argv[1], sys.argv[2]
try:
    req = urllib.request.Request(url, headers={"User-Agent": "SystemPulse-Installer/1.1"})
    with urllib.request.urlopen(req, timeout=45) as resp:
        archive_bytes = resp.read()
except (urllib.error.URLError, TimeoutError, OSError) as exc:
    print(f"Error: Unable to download source archive from {url}: {exc}", file=sys.stderr)
    sys.exit(1)

dest_path = Path(dest).resolve()
try:
    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as tf:
        if "filter" in inspect.signature(tf.extractall).parameters:
            tf.extractall(dest_path, filter="data")
        else:
            for member in tf.getmembers():
                member_path = (dest_path / member.name).resolve()
                if dest_path not in member_path.parents and member_path != dest_path:
                    raise RuntimeError(f"Unsafe archive member path: {member.name}")
            tf.extractall(dest_path)
except (tarfile.TarError, OSError, RuntimeError) as exc:
    print(f"Error: Failed to extract source archive: {exc}", file=sys.stderr)
    sys.exit(1)

candidates = []
for root, _dirs, files in os.walk(dest_path):
    root_p = Path(root)
    if (root_p / "agent" / "remote_agent.py").is_file() and (root_p / "config.py").is_file():
        candidates.append(root_p)

if not candidates:
    print("Error: Could not locate SystemPulse agent source root in downloaded archive.", file=sys.stderr)
    sys.exit(1)

# Pick shallowest valid root cleanly
candidates.sort(key=lambda p: len(p.parts))
print(str(candidates[0]))
PYEOF
  )"
fi

if [[ -z "${SOURCE_ROOT}" || ! -d "${SOURCE_ROOT}" ]]; then
  echo "Error: Failed to locate SystemPulse source directory." >&2
  exit 1
fi

# 4. Validate complete agent dependency file set BEFORE modifying INSTALL_DIR
REQUIRED_FILES=(
  "config.py"
  "backend_client.py"
  "device_info.py"
  "monitor.py"
  "services.py"
  "agent/__init__.py"
  "agent/remote_agent.py"
  "agent/requirements.txt"
)

MISSING_FILES=()
for rel in "${REQUIRED_FILES[@]}"; do
  if [[ ! -f "${SOURCE_ROOT}/${rel}" ]]; then
    MISSING_FILES+=("${rel}")
  fi
done

if [[ ${#MISSING_FILES[@]} -gt 0 ]]; then
  echo "Error: Missing required agent source file(s) in '${SOURCE_ROOT}':" >&2
  for missing in "${MISSING_FILES[@]}"; do
    echo "  - ${missing}" >&2
  done
  exit 1
fi

# 5. Copy verified lightweight agent files cleanly (never touching saved credentials)
mkdir -p "${INSTALL_DIR}/agent" "${INSTALL_DIR}/scripts" "${CONFIG_DIR}"
chmod 700 "${CONFIG_DIR}"

# Clean stale top-level/agent Python files left by prior failed versions without touching CONFIG_DIR or .venv
rm -f "${INSTALL_DIR}"/*.py "${INSTALL_DIR}/agent"/*.py "${INSTALL_DIR}/agent/requirements.txt"

for rel in "${REQUIRED_FILES[@]}"; do
  cp "${SOURCE_ROOT}/${rel}" "${INSTALL_DIR}/${rel}"
done

if [[ -f "${SOURCE_ROOT}/scripts/uninstall_linux_agent.sh" ]]; then
  cp "${SOURCE_ROOT}/scripts/uninstall_linux_agent.sh" "${INSTALL_DIR}/scripts/uninstall_linux_agent.sh"
  chmod +x "${INSTALL_DIR}/scripts/uninstall_linux_agent.sh"
fi

# 6. Create isolated virtual environment & install minimal agent dependencies
VENV_DIR="${INSTALL_DIR}/.venv"
if [[ ! -x "${VENV_DIR}/bin/python" || ! -x "${VENV_DIR}/bin/pip" ]]; then
  rm -rf "${VENV_DIR}"
  if ! python3 -m venv "${VENV_DIR}" >/dev/null 2>&1; then
    rm -rf "${VENV_DIR}"
    echo "Error: Python virtual environment creation failed (python3-venv may be missing)." >&2
    echo "Fix on Ubuntu/Debian: sudo apt update && sudo apt install -y python3-venv" >&2
    exit 1
  fi
fi

"${VENV_DIR}/bin/pip" install --quiet --upgrade pip >/dev/null 2>&1 || true

if ! "${VENV_DIR}/bin/pip" install --quiet -r "${INSTALL_DIR}/agent/requirements.txt"; then
  echo "Error: Failed to install agent runtime dependencies from ${INSTALL_DIR}/agent/requirements.txt." >&2
  exit 1
fi

# 7. Import & CLI smoke test inside isolated venv before registration or systemd setup
if ! PYTHONPATH="${INSTALL_DIR}" "${VENV_DIR}/bin/python" - <<'PYEOF'
import psutil  # noqa: F401
import config
import backend_client  # noqa: F401
import device_info  # noqa: F401
import monitor  # noqa: F401
import services  # noqa: F401
import agent.remote_agent  # noqa: F401

svcs = config.default_services_for_os()
assert isinstance(svcs, list), "default_services_for_os() must return a list"
PYEOF
then
  echo "Error: Agent Python import verification failed in ${VENV_DIR}." >&2
  exit 1
fi

"${VENV_DIR}/bin/python" "${INSTALL_DIR}/agent/remote_agent.py" --help >/dev/null

# 8. Safe credential handling & device registration
HAS_VALID_CREDS=0
if PYTHONPATH="${INSTALL_DIR}" "${VENV_DIR}/bin/python" - "${CONFIG_FILE}" <<'PYEOF'
import sys
from pathlib import Path
from agent.remote_agent import load_agent_credentials

creds = load_agent_credentials(Path(sys.argv[1]))
sys.exit(0 if creds is not None else 1)
PYEOF
then
  HAS_VALID_CREDS=1
fi

DO_REGISTER=1
if [[ "${HAS_VALID_CREDS}" -eq 1 && "${FORCE_REGISTER}" -eq 0 ]]; then
  echo ""
  echo "Existing agent credentials detected at ${CONFIG_FILE}."
  DO_REGISTER=0
  if [[ -t 0 ]]; then
    read -r -p "Overwrite existing credentials and re-register this device? [y/N]: " REPLY
    if [[ "${REPLY}" =~ ^[Yy]([Ee][Ss])?$ ]]; then
      DO_REGISTER=1
    else
      echo "Preserving existing device credentials."
    fi
  else
    echo "Preserving existing device credentials (pass --force-register to re-register)."
  fi
fi

if [[ "${DO_REGISTER}" -eq 1 ]]; then
  echo ""
  echo "Signing into SystemPulse (${BACKEND_URL}) to register '$(hostname)'..."
  if [[ -n "${USER_EMAIL}" ]]; then
    export SYSTEMPULSE_USER_EMAIL="${USER_EMAIL}"
  fi
  REG_ARGS=(--register --server "${BACKEND_URL}" --config "${CONFIG_FILE}")
  if [[ -n "${AGENT_NAME}" ]]; then
    REG_ARGS+=(--agent-name "${AGENT_NAME}")
  fi
  if ! "${VENV_DIR}/bin/python" "${INSTALL_DIR}/agent/remote_agent.py" "${REG_ARGS[@]}"; then
    echo "" >&2
    echo "Error: Device registration failed. systemd service was NOT configured." >&2
    echo "Verify your backend URL (${BACKEND_URL}), email, and password, then re-run this installer." >&2
    exit 1
  fi
fi

# Verify valid credentials exist with 0600 permissions before configuring systemd
if ! PYTHONPATH="${INSTALL_DIR}" "${VENV_DIR}/bin/python" - "${CONFIG_FILE}" <<'PYEOF'
import os
import sys
from pathlib import Path
from agent.remote_agent import load_agent_credentials

cfg = Path(sys.argv[1])
creds = load_agent_credentials(cfg)
if creds is None:
    print("Error: Valid credentials not found after registration.", file=sys.stderr)
    sys.exit(1)
try:
    os.chmod(cfg, 0o600)
except OSError:
    pass
PYEOF
then
  exit 1
fi

# 9. Send immediate initial telemetry snapshot (non-fatal if backend briefly sleeping)
"${VENV_DIR}/bin/python" "${INSTALL_DIR}/agent/remote_agent.py" \
  --config "${CONFIG_FILE}" \
  --once || echo "Note: Initial snapshot retry will happen automatically in background service."

# 10. Configure non-root systemd user service ONLY after verified registration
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
ExecStart=${VENV_DIR}/bin/python ${INSTALL_DIR}/agent/remote_agent.py --config ${CONFIG_FILE} --interval ${INTERVAL}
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
    echo "Warning: systemd --user session is unavailable here. Start manually or enable once a user session is active:"
    echo "  ${VENV_DIR}/bin/python ${INSTALL_DIR}/agent/remote_agent.py --config ${CONFIG_FILE} --interval ${INTERVAL}"
  fi
else
  echo "Skipped systemd setup (--no-systemd or systemctl unavailable)."
fi

echo ""
echo "Installation complete! Return to your SystemPulse dashboard to view this machine automatically."
