#!/bin/bash
set -euo pipefail
UNIT=linux-socket-collector.service
if [ -d /run/systemd/system ] && [ -f "/etc/systemd/system/$UNIT" ]; then
    systemctl stop "$UNIT"
    systemctl disable "$UNIT"
fi
rm -f /usr/local/bin/linux-socket-collector "/etc/systemd/system/$UNIT"
if [ -d /run/systemd/system ]; then
    systemctl daemon-reload
fi
echo "Uninstalled; configuration and persistent data retained."
