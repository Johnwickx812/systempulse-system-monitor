#!/usr/bin/env bash
# SystemPulse Linux Monitoring Agent Uninstaller
# Stops the systemd user service and removes installed agent files and credentials.

set -euo pipefail

INSTALL_DIR="${SYSTEMPULSE_INSTALL_DIR:-$HOME/.local/share/systempulse-agent}"
CONFIG_FILE="${SYSTEMPULSE_CONFIG_DIR:-$HOME/.config/systempulse}/agent_credentials.json"
SERVICE_FILE="${HOME}/.config/systemd/user/systempulse-agent.service"

echo "=== SystemPulse Linux Agent Uninstaller ==="

if command -v systemctl >/dev/null 2>&1; then
  if systemctl --user list-unit-files systempulse-agent.service >/dev/null 2>&1; then
    systemctl --user disable --now systempulse-agent.service >/dev/null 2>&1 || true
  fi
  rm -f "${SERVICE_FILE}"
  systemctl --user daemon-reload >/dev/null 2>&1 || true
  echo "Stopped and removed systemd user service (if present)."
fi

if [[ -d "${INSTALL_DIR}" ]]; then
  rm -rf "${INSTALL_DIR}"
  echo "Removed agent installation directory: ${INSTALL_DIR}"
fi

if [[ -f "${CONFIG_FILE}" ]]; then
  rm -f "${CONFIG_FILE}"
  echo "Removed saved device credentials: ${CONFIG_FILE}"
fi

echo "Uninstall complete."
