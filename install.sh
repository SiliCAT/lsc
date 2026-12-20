#!/bin/bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))'
install -m 0755 linux-socket-collector /usr/local/bin/linux-socket-collector
install -d -m 0700 /etc/linux-socket-collector
if [ ! -e /etc/linux-socket-collector/config.toml ]; then
    install -m 0600 config.toml /etc/linux-socket-collector/config.toml
fi
install -m 0644 linux-socket-collector.service /etc/systemd/system/linux-socket-collector.service
# The core also runs without systemd. Only reload an available system manager.
if [ -d /run/systemd/system ]; then
    systemctl daemon-reload
fi
echo "Installed; no service started or enabled."
