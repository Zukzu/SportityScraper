#!/usr/bin/env bash
# Install the user service for this existing checkout. No sudo needed.
set -euo pipefail

app_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
unit="$unit_dir/sportityscraper.service"
mount_path=""
mount_selected=false
replace_service=false
start=false
usage() {
    cat <<'HELP'
Usage: ./install.sh [--mount-point /absolute/mount] [--no-mount-check]
                    [--replace-service] [--start]

Installs the systemd user unit for this checkout, preserves config.toml.
If config.toml is missing, creates it from config.example.toml and asks you
to edit it before starting. --start enables and starts an existing config.
--replace-service explicitly permits replacing a different installed unit,
saving a backup. --mount-point adds a storage safety check.
Run as the normal service user, not root.
HELP
}
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
while (($#)); do
    case "$1" in
        --mount-point) (($# >= 2)) || die "Missing mount point"
            ! "$mount_selected" || die "Choose only one mount option"
            mount_path="$2"; mount_selected=true; shift 2 ;;
        --no-mount-check) ! "$mount_selected" || die "Choose only one mount option"
            mount_selected=true; shift ;;
        --replace-service) replace_service=true; shift ;;
        --start) start=true; shift ;;
        -h|--help) usage; exit 0 ;;
        *) die "Unknown option: $1" ;;
    esac
done
((EUID != 0)) || die "Run as your normal user, without sudo."
# Deliberately restrict generated unit paths to easily portable characters.
[[ "$app_dir" =~ ^/[a-zA-Z0-9._/-]+$ ]] || die "Unsupported installation path (use letters, numbers, dots, underscores or hyphens)."
if [[ -n "$mount_path" ]]; then
    [[ "$mount_path" =~ ^/[a-zA-Z0-9._/-]+$ && "$mount_path" != / ]] || die "Use a valid absolute mount path, not /"
fi
command -v systemctl >/dev/null || die "systemctl not found"
[[ -x /usr/bin/python3 ]] || die "/usr/bin/python3 not available"
/usr/bin/python3 -c 'import sys; assert sys.version_info >= (3, 11), "Python 3.11+ required"'
[[ -r "$app_dir/sportityscraper.py" && -r "$app_dir/config.example.toml" ]] || die "Incomplete checkout"

# Refuse to silently discard a previously installed storage check.
if [[ -f "$unit" ]] && grep -q '^ExecStartPre=' "$unit" && ! "$mount_selected"; then
    die "Existing pre-start check detected. Specify --mount-point PATH or explicitly --no-mount-check."
fi
mkdir -p -- "$unit_dir"
tmp="$(mktemp "$unit_dir/.sportityscraper.XXXXXX")"
trap 'rm -f -- "$tmp"' EXIT
sed "s|/opt/SportityScraper|$app_dir|g" "$app_dir/systemd/sportityscraper.service" > "$tmp"
if [[ -n "$mount_path" ]]; then
    sed -i "/^ExecStart=/i ExecStartPre=/usr/bin/mountpoint -q $mount_path" "$tmp"
fi
chmod 644 "$tmp"
if [[ -e "$unit" ]] && ! cmp -s -- "$tmp" "$unit"; then
    "$replace_service" || die "A different unit already exists. Review it and use --replace-service."
    backup="$(mktemp "$unit.backup.XXXXXX")"
    cp -p -- "$unit" "$backup"
    printf 'Service backup: %s\n' "$backup"
fi
new_config=false
if [[ ! -e "$app_dir/config.toml" && ! -L "$app_dir/config.toml" ]]; then
    (umask 077; set -o noclobber; cat "$app_dir/config.example.toml" > "$app_dir/config.toml")
    new_config=true
    printf 'Created %s/config.toml (edit before starting).\n' "$app_dir"
fi
# Validate before touching the installed service.
(
    cd -- "$app_dir"
    /usr/bin/python3 -c 'from pathlib import Path; from sportityscraper import load_config; load_config(Path("config.toml"))'
)
if ! cmp -s -- "$tmp" "$unit"; then
    mv -f -- "$tmp" "$unit"
fi
systemctl --user daemon-reload
printf 'Installed user service: %s\n' "$unit"

if "$start" && ! "$new_config"; then
    if [[ -n "$mount_path" ]]; then
        /usr/bin/mountpoint -q "$mount_path" || die "Archive mount is not mounted: $mount_path"
    fi
    systemctl --user enable --now sportityscraper.service
    printf 'For changes to an already-running service, run: systemctl --user restart sportityscraper\n'
else
    printf 'After checking config.toml, run: systemctl --user enable --now sportityscraper.service\n'
fi
printf 'For automatic startup without login (once): sudo loginctl enable-linger %s\n' "$(id -un)"
