#!/usr/bin/env bash
# Remove only this checkout's user service. Preserve program/config/archive.
set -euo pipefail
app_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
unit="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/sportityscraper.service"
if [[ "${1:-}" == -h || "${1:-}" == --help ]]; then
    printf 'Usage: ./uninstall.sh\nStops, disables and removes this checkout\x27s user service. Keeps all program files, settings and archives.\n'
    exit 0
fi
(($# == 0)) || { echo "No arguments expected." >&2; exit 1; }
((EUID != 0)) || { echo "Run without sudo." >&2; exit 1; }
if [[ ! -f "$unit" ]]; then
    printf 'No user unit at %s; nothing removed.\n' "$unit"
    exit 0
fi
grep -Fxq "ExecStart=/usr/bin/python3 $app_dir/sportityscraper.py --config $app_dir/config.toml" "$unit" || {
    printf 'Refusing to remove service not pointing to this checkout: %s\n' "$unit" >&2; exit 1;
}
systemctl --user disable --now sportityscraper.service
rm -- "$unit"
systemctl --user daemon-reload
printf 'Service removed. Program, config, credentials, data and user linger setting retained.\n'
